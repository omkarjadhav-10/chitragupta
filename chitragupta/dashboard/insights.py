"""Read-only engineering insights. The disposable index holds ticket keys, dates and fingerprints only."""
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
from functools import lru_cache

from .. import brief, bugmatch, common, kbnorm, profile, relevance, store

LIMIT = 10
EXAMPLES = 4
MAX_RECORD = 2 * 1024 * 1024
PERIODS = ("7", "30", "90", "all")
_KINDS = ("bugs", "files", "folders", "investigations")
_TICKET = re.compile(r"\b(?!ORA-)[A-Z][A-Z0-9]{1,9}-\d{1,6}\b", re.I)
_NEGATED = re.compile(r"\b(?:no|not|never|without)\b|n['’]t\b", re.I)
_PATH = re.compile(r"(?<!\w)(?:[a-zA-Z]:[\\/]|/|\\\\|~/)\S+")
_UNSAFE = re.compile(r"[\x00-\x1f\x7f<>:\u202a-\u202e\u2066-\u2069]")


def _current(row):
    return (brief.is_current(row) and not row.get("superseded_by") and not row.get("variant_of")
            and row.get("relevance") != "noise")


def _day(value):
    if isinstance(value, str) and len(value) == 10:
        try:
            return dt.date.fromisoformat(value).toordinal()
        except ValueError:
            pass
    return 0


def _display(text):
    return _PATH.sub("[path]", bugmatch.display_text(text)).encode("utf-8", "replace").decode("utf-8")


def _topic(text):
    label = _display(_TICKET.sub(" ", text))
    # Masked paths, links and generic diagnostics alone are insufficient evidence.
    sig = bugmatch.signature(label.replace("[path]", " ").replace("[link]", " "))
    if len(sig.words) >= 2 or (sig.codes and sig.words):
        # The diagnostic tokenizer drops "not". Keep opposing findings separate.
        return (tuple(sorted(sig.codes)), tuple(sorted(sig.words)), bool(_NEGATED.search(label))), label
    return None


def _items(tk, topic):
    for row in (tk.get("items") or {}).values():
        if not _current(row):
            continue
        kind = row.get("kind")
        if kind not in ("error", "root_cause", "finding", "question", "repro_test"):
            continue
        # Prefer the heading. A generic heading needs more detail to be useful.
        match = topic(row.get("title")) or topic(row.get("detail"))
        if match:
            signature, label = match
            bug = kind in ("error", "root_cause") or (kind == "finding" and signature[0])
            yield ("bugs" if bug else "investigations", signature, row.get("date"), label, kind, row.get("id"))
    if str((tk.get("jira") or {}).get("type", "")).casefold() in ("bug", "defect"):
        match = topic(tk.get("title")) or topic(tk.get("problem"))
        if match:
            yield "bugs", match[0], tk.get("first") or tk.get("last"), match[1], "bug", None


def _queries(tk, today):
    for qid, row in (tk.get("queries") or {}).items():
        if not _current(row) or row.get("sent") is not True:
            continue
        text = row.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 8192:
            continue
        shape = relevance.sql_shape(kbnorm.sql_key(text))
        if not shape or shape in ("select ?", "select now()") or relevance.CATALOG.search(text):
            continue
        # Only the purpose or table names can become the label. Never return the statement.
        purpose = row.get("purpose")
        if not isinstance(purpose, str) or not purpose.strip() or len(purpose) > 512:
            tables = [t for t in (row.get("tables") or [])[:3] if isinstance(t, str) and re.fullmatch(r"[\w.]{1,80}", t)]
            purpose = "Query on " + ", ".join(tables) if tables else "Recorded query"
        dates = row.get("days") or [row.get("date") or tk.get("last")]
        day = max((d for d in dates if _day(d) and d <= today), default=None)
        if day:
            yield "investigations", ("sql", shape), day, purpose, "query", qid


def _repo_name(value):
    if not isinstance(value, str):
        return ""
    name = value.replace("\\", "/").rstrip("/").split("/")[-1]
    return name if re.fullmatch(r"[\w.-]{1,96}", name) and name not in (".", "..") else ""


def _modules(tk):
    repos = tk.get("repos") or []
    for key, row in (tk.get("files") or {}).items():
        if not _current(row) or row.get("changed") is not True or row.get("verified") is False:
            continue
        repo = _repo_name(row.get("repo") or row.get("repo_root") or (repos[0] if len(repos) == 1 else ""))
        if not repo:  # a bare path on a multi-repository ticket is ambiguous
            continue
        path = kbnorm.file_key(row.get("path") or key, row.get("repo_root"), [repo])
        if (not path or len(path) > 512 or _UNSAFE.search(path) or path.startswith(("/", "~"))
                or any(p in ("", ".", "..") for p in path.split("/"))):
            continue
        day = row.get("last") or row.get("date")
        name = repo + "/" + path
        yield "files", name, day, name, "file", None
        if "/" in path:
            folder = name.rsplit("/", 1)[0] + "/"
            yield "folders", folder, day, folder, "folder", None


def _signals(tk, today, cached_topic):
    """One observation per group per ticket, even with retries or sibling files."""
    def topic(text):
        return cached_topic(text) if isinstance(text, str) and 0 < len(text) <= 2048 else None

    facts = {}
    for rows in (_items(tk, topic), _queries(tk, today), _modules(tk)):
        for kind, identity, when, label, source, ref in rows:
            when = when or tk.get("last")
            day = _day(when)
            if not day or when > today:
                continue
            sig = hashlib.blake2b(repr(identity).encode(), digest_size=16).digest()
            key = _KINDS.index(kind), sig
            # Only canonical stable IDs are suitable as deep links. Older records open the section.
            anchor = ref if isinstance(ref, str) and re.fullmatch(r"[0-9a-f]{10}", ref) else ""
            fact = day, label, source, anchor
            if fact > facts.get(key, ()):
                facts[key] = fact
    return facts


def _files():
    folder = common.hp("data", "tickets")
    try:
        if not stat.S_ISDIR(os.stat(folder, follow_symlinks=False).st_mode):
            raise PermissionError("invalid ticket directory")
        files = os.scandir(folder)
    except FileNotFoundError:
        return
    with files:
        for file in files:
            key = file.name[:-5]
            if file.name.endswith(".json") and store.TICKET_RX.fullmatch(key):
                yield key, file


def _stamp(st):
    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_RECORD:
        raise ValueError("unreadable ticket")
    return st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_ino


def _read(path, key, stamp, policy, today, topic):
    with open(path, "rb") as stream:
        data = stream.read(stamp[1] + 1)
    if len(data) != stamp[1]:
        raise ValueError("record changed")
    tk = json.loads(data)
    if not isinstance(tk, dict) or tk.get("id", key) != key:
        raise ValueError("invalid record")
    # Parents kept only as context never establish personal history.
    if policy.ticket_scope(key, tk)["visible"]:
        return _signals(tk, today, topic)
    return {}


_INVALID = (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError, OverflowError)


class _Index:
    """One active home and profile. Only the four bounded reports keep display labels."""

    def __init__(self):
        self.stamps = {}
        self.reports = {}
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute("PRAGMA temp_store = MEMORY")
        self.db.execute("CREATE TABLE facts(kind INTEGER, sig BLOB, day INTEGER, ticket TEXT,"
                        " PRIMARY KEY(kind, sig, day DESC, ticket DESC)) WITHOUT ROWID")
        self.db.execute("CREATE INDEX by_ticket ON facts(ticket)")

    def refresh(self, policy, today):
        # Reuse common headings only during this scan. No ticket text in the retained index.
        topic = lru_cache(maxsize=256)(_topic)
        current = {}
        partial = False
        with self.db:
            for key, file in _files():
                try:
                    # Windows DirEntry.stat can omit the inode that os.stat returns.
                    stamp = _stamp(os.stat(file.path, follow_symlinks=False))
                    if self.stamps.get(key) != stamp:
                        facts = _read(file.path, key, stamp, policy, today, topic)
                        if key in self.stamps:
                            self.db.execute("DELETE FROM facts WHERE ticket = ?", (key,))
                        self.db.executemany("INSERT INTO facts VALUES (?,?,?,?)",
                                            ((kind, sig, fact[0], key) for (kind, sig), fact in facts.items()))
                    current[key] = stamp
                except _INVALID:
                    partial = True
            # Removed, inaccessible or malformed records lose their old contributions too.
            self.db.executemany("DELETE FROM facts WHERE ticket = ?", ((k,) for k in self.stamps if k not in current))
        if current != self.stamps:
            self.reports.clear()
            self.stamps = current
        return partial

    def select(self, start, today, policy):
        # Each group is contiguous in the primary key, newest tickets first. There is
        # no need to sort a popular group's entire history to get its four examples.
        sections, wanted = {}, {}
        for kind, name in enumerate(_KINDS):
            ranked = self.db.execute(
                "SELECT sig, count(*), min(day), max(day) FROM facts WHERE kind = ? AND day >= ? "
                "GROUP BY sig HAVING count(*) >= 2 ORDER BY count(*) DESC, max(day) DESC, sig LIMIT ?",
                (kind, start, LIMIT + 1)).fetchall()
            rows = []
            for sig, count, first, last in ranked[:LIMIT]:
                samples = self.db.execute(
                    "SELECT ticket, day FROM facts WHERE kind = ? AND sig = ? AND day >= ? "
                    "ORDER BY day DESC, ticket DESC LIMIT ?", (kind, sig, start, EXAMPLES))
                evidence = []
                for key, day in samples:
                    item = {"key": key, "day": dt.date.fromordinal(day).isoformat()}
                    evidence.append(item)
                    wanted.setdefault(key, []).append(((kind, sig), item))
                rows.append({"count": count, "first": dt.date.fromordinal(first).isoformat(),
                             "last": dt.date.fromordinal(last).isoformat(), "evidence": evidence})
            sections[name] = {"rows": rows, "more": len(ranked) > LIMIT}

        # Read a winning ticket once even when it supports several rows. Recheck
        # its scope and stamp so an in-flight edit cannot supply unrelated text.
        for key, needed in wanted.items():
            path = store.ticket_path(key)
            try:
                stamp = self.stamps[key]
                if _stamp(os.stat(path, follow_symlinks=False)) != stamp:
                    raise ValueError("ticket changed")
                facts = _read(path, key, stamp, policy, today, _topic)
                for group, item in needed:
                    _, label, source, anchor = facts[group]
                    item.update(source=source, label=_display(label))
                    if anchor:
                        item["id"] = anchor
            except _INVALID as exc:
                raise PermissionError("ticket changed during read") from exc
        for section in sections.values():
            for row in section["rows"]:
                row["label"] = row["evidence"][0]["label"]
        return sections


_lock = threading.Lock()
_index = _generation = None


def _identity(cfg):
    policy = profile.Policy(cfg)
    return (common.home(), profile.signature(cfg), policy.jira_binding(), sorted(policy.p["include"].items()),
            cfg.get("extra_sensitive_patterns"), cfg.get("allow_patterns"))


def report(cfg, days="30"):
    global _index, _generation
    if days not in PERIODS:
        raise ValueError("invalid period")
    end = common.workday(common.now(), cfg)
    start = "" if days == "all" else (dt.date.fromisoformat(end) - dt.timedelta(days=int(days) - 1)).isoformat()
    generation = _identity(cfg), end
    with _lock:
        if _generation != generation:
            if _index is not None:
                _index.db.close()
            _index = _Index()
            _generation = generation
        policy = profile.Policy(cfg)
        partial = _index.refresh(policy, end)
        if days not in _index.reports:
            _index.reports[days] = _index.select(_day(start), end, policy)
        if generation[0] != _identity(common.load_config()):
            raise PermissionError("profile changed during read")
        return {"days": days, "from": start, "to": end, "partial": partial, **_index.reports[days]}
