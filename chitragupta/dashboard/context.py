"""Read the model ledger and bounded, content-free context samples. Never scan work records."""
import datetime as dt
import json
import os
import stat
import threading
from collections import Counter, defaultdict, deque
from functools import lru_cache

from .. import common, contextbudget, modelbudget
from . import api

RECENT = 20
MAX_DAY_BYTES = 2 * 1024 * 1024
MODEL_FIELDS = ("calls", "input", "output", "tokens")
RECALL_FIELDS = ("calls", "tokens", "compared", "full", "matched")


def _count(n):
    return type(n) is int and 0 <= n <= 2**40


def _sample(line):
    at, op, first, second = json.loads(line)
    if not isinstance(at, str) or len(at) != 25 or not _count(first):
        raise ValueError
    stamp = dt.datetime.fromisoformat(at)
    if stamp.isoformat(timespec="seconds") != at or stamp.tzinfo is None:
        raise ValueError
    if op in contextbudget.MODEL and _count(second):
        return {"at": at, "operation": op, "input": first, "output": second, "tokens": first + second}
    if op in contextbudget.RETRIEVAL and first and (second is None or _count(second) and second):
        return {"at": at, "operation": op, "tokens": first, "full": second,
                "saved": second - first if second else None}
    raise ValueError


@lru_cache(maxsize=64)
class _Day:
    """Concurrent dashboard clients share one snapshot per day."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.path_signature = self.handle_signature = self.snapshot = None
        self.tail = b""

    @staticmethod
    def _signature(st):
        return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns

    def read(self):
        with self.lock:
            st = os.stat(self.path, follow_symlinks=False)
            if not stat.S_ISREG(st.st_mode):
                raise OSError("unavailable context measurements")
            # On Windows stat(path) and fstat(fd) can describe the same file
            # differently. Compare paths for cache hits and handles for appends.
            path_signature = self._signature(st)
            if path_signature == self.path_signature:
                return self.snapshot
            with open(self.path, "rb") as stream:
                current = self._signature(os.fstat(stream.fileno()))
                size = current[2]
                start = max(0, size - MAX_DAY_BYTES)
                # Rebuild after a replacement, truncation, incomplete line or changed boundary.
                old = self.handle_signature
                if (not start and old and old[:2] == current[:2] and old[2] < size and self.tail.endswith(b"\n")):
                    stream.seek(old[2] - len(self.tail))
                    if stream.read(len(self.tail)) == self.tail:
                        start = old[2]
                stream.seek(start)
                data = stream.read(size - start)
            if start and size <= MAX_DAY_BYTES:  # validated append
                previous, jobs, last, partial = self.snapshot
                rows = defaultdict(Counter, {op: counts.copy() for op, counts in previous.items()})
                jobs = defaultdict(Counter, {op: counts.copy() for op, counts in jobs.items()})
                recent = deque(last, maxlen=RECENT)
            else:
                rows, jobs = defaultdict(Counter), defaultdict(Counter)
                recent, partial = deque(maxlen=RECENT), size > MAX_DAY_BYTES
            # A concurrent append can put the file boundary inside a record.
            # Commit only newline-terminated samples. Keep the raw tail so the
            # next append re-reads this unfinished line instead of skipping it.
            self.tail = data[-96:]
            if data and not data.endswith(b"\n"):
                data = data[:data.rfind(b"\n") + 1]
            for line in data.splitlines():
                try:
                    result = _sample(line)
                except (TypeError, ValueError, RecursionError, OverflowError):
                    partial = True
                    continue
                recent.appendleft(result)
                if "full" in result:
                    row = rows[result["operation"]]
                    row.update(calls=1, tokens=result["tokens"])
                    if result["full"]:
                        row.update(compared=1, full=result["full"], matched=result["tokens"])
                elif result["operation"] in contextbudget.MCP_JOBS:
                    jobs[result["operation"]].update(calls=1, tokens=result["tokens"],
                                                     input=result["input"], output=result["output"])
            self.path_signature = path_signature
            self.handle_signature = current
            self.snapshot = rows, jobs, list(recent), partial
            return self.snapshot


def _models(rows, day, jobs):
    """Only model_usage counts. Briefs, job snapshots and samples can describe the very same calls."""
    if not isinstance(day, dict):
        return False
    purposes = day.get("by_purpose") or {}
    if not isinstance(purposes, dict):
        return False
    # Older ledgers can have totals without a purpose split.
    valid = True
    for op, counts in (purposes or {"other": day}).items():
        if not isinstance(counts, dict) or not all(_count(counts.get(k, 0)) for k in ("calls", "in", "out")):
            valid = False
            continue
        calls, tin, tout = (counts.get(k, 0) for k in ("calls", "in", "out"))
        if op == "mcp" and jobs:
            # Use more specific names only for a completely reconciled day.
            # A partial cache or an in-flight job must never inflate totals.
            totals = tuple(sum(v[k] for v in jobs.values()) for k in ("calls", "input", "output"))
            if totals == (calls, tin, tout):
                for name, detail in jobs.items():
                    rows[name].update(detail)
                continue
        if calls or tin or tout:
            row = rows[op if op in contextbudget.MODEL else "other"]
            row.update(calls=calls, input=tin, output=tout, tokens=tin + tout)
    return valid


def _summary(rows, fields):
    def metrics(row):
        result = {k: row[k] for k in fields}
        if "compared" in result:
            result["saved"] = row["full"] - row["matched"] if row["compared"] else None
        return result

    total = Counter()
    for row in rows.values():
        total.update(row)
    ordered = sorted(rows, key=lambda op: (-rows[op]["tokens"], op))
    return dict(metrics(total), operations=[dict(operation=op, **metrics(rows[op])) for op in ordered])


def report(cfg, days=7):
    if days not in (1, 7, modelbudget.KEEP_DAYS):
        raise ValueError("Choose 1, 7 or 30 days.")
    today = dt.date.fromisoformat(common.workday(common.now(), cfg))
    health = api.read_json_cached(common.wl("health.json"))
    usage = health.get("model_usage", {}) if isinstance(health, dict) else None
    partial = not isinstance(usage, dict)
    if partial:
        usage = {}
    # An installation with no samples needs one directory check, even for
    # 30 days. Distinguish that case from a broken or redirected cache.
    try:
        have_samples = stat.S_ISDIR(os.stat(contextbudget.folder(), follow_symlinks=False).st_mode)
        partial |= not have_samples
    except FileNotFoundError:
        have_samples = False
    except OSError:
        have_samples = False
        partial = True
    models, recall = defaultdict(Counter), defaultdict(Counter)
    recent = []
    for offset in range(days):
        day = (today - dt.timedelta(days=offset)).isoformat()
        jobs = {}
        if have_samples:
            try:
                rows, jobs, last, damaged = _Day(contextbudget.path(day)).read()
            except FileNotFoundError:
                pass
            except OSError:
                partial = True
            else:
                partial |= damaged
                for op, row in rows.items():
                    recall[op].update(row)
                recent.extend(last[:RECENT - len(recent)])
        if not _models(models, usage.get(day, {}), jobs):
            partial = True
    return {"from": day, "to": today.isoformat(), "days": days, "partial": partial,
            "bytes_per_token": contextbudget.BYTES_PER_TOKEN, "models": _summary(models, MODEL_FIELDS),
            "retrieval": _summary(recall, RECALL_FIELDS), "recent": recent}
