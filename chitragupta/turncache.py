"""Private, disposable per-file turn projections. On any miss, replay the raw prefix."""
import base64
import datetime as dt
import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing

from . import common, eventproof, worklogcache
from .safety import paths

VERSION = 2
MAX_ROW = 128 * 1024
MAX_ROWS = 1024
MIN_FILE = 12 * 1024
BATCH = 64
BITS = 1 << 18
CACHE_ERRORS = (OSError, sqlite3.Error, KeyError, ValueError, TypeError, RecursionError)


def database():
    return common.wl("cache", "turns-v1.sqlite")


def fingerprint(a):
    return eventproof.digest([VERSION, worklogcache.settings(a.cfg), time.tzname, time.timezone, time.daylight])


def _digest(path, end):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        while end:
            chunk = stream.read(min(65536, end))
            if not chunk:
                return None
            end -= len(chunk)
            h.update(chunk)
    return h.hexdigest()


def _before(path):
    day, name = os.path.split(path)
    root, d = os.path.split(day)
    prev = (dt.date.fromisoformat(d) - dt.timedelta(days=1)).isoformat()
    old = os.path.join(root, prev, name)
    try:
        return _digest(old, os.stat(old).st_size)
    except FileNotFoundError:
        return ""


def _positions(key):
    h = hashlib.sha256(key.encode()).digest()
    for i in range(0, 16, 4):
        n = int.from_bytes(h[i:i + 4], "big") % BITS
        yield n >> 3, 1 << (n & 7)


def ordered(row, delta):
    """A positive filter hit *requires* raw replay. Only a negative can skip it."""
    if row["mixed"]:
        return False
    last = common.parse_ts(row["last"])
    for ev in delta:
        at = common.parse_ts(ev.get("ts"))
        if not at or not last or at < last or ev.get("source") == "transcript":
            return False
        key = eventproof.identity(ev)
        if key and row["bits"] and all(row["bits"][i] & mask for i, mask in _positions(key)):
            return False
    return True


def load(a, path, offset, db=None, cfg=None):
    if offset < MIN_FILE or db is None and not os.path.isfile(database()):
        return
    try:
        if db is None:
            with closing(paths.sqlite_connect(database(), readonly=True, timeout=.05)) as connection:
                return load(a, path, offset, connection)
        found = db.execute("SELECT body, checksum FROM checkpoints WHERE name=? AND offset=? AND length(body)<=?",
                           (eventproof.digest(path), offset, MAX_ROW)).fetchone()
        if not found or hashlib.sha256(found[0]).hexdigest() != found[1]:
            return
        row = json.loads(found[0])
        if (row["cfg"] == (cfg or fingerprint(a)) and row["offset"] == offset and row["name"] == eventproof.digest(path)
                and row["hash"] == _digest(path, offset) and row["before"] == _before(path)
                and all(a.capture_rule(p) == mode for p, mode in row["folders"].items())
                and worklogcache.cards(row["keys"]) == row["cards"]):
            row["bits"] = base64.b64decode(row["bits"], validate=True)
            if len(row["bits"]) in (0, BITS // 8):
                return row
    except CACHE_ERRORS:
        a.health["projection_miss"] = True


def _anchors(cfg, prior, events):
    """Drop only interior, ordered activity within a single idle gap and location.

    Keep every prompt, boundary, change of key, first and last activity. The normal
    time engine still computes intervals, tails, clipping, overlap and rounding.
    """
    from .timeengine import time_params
    if prior and not prior.get("anchors"):
        return []
    gap = dt.timedelta(minutes=time_params(cfg)[1])
    out = list(prior["anchors"]) if prior else []
    stamps = [common.parse_ts(r[0]) for r in out]
    prev = stamps[-1] if stamps else None
    for e in events:
        ts = common.parse_ts(e.get("ts"))
        if not ts or prev and ts < prev or e.get("_time"):
            return []
        prev = ts
        row = [e["ts"], e.get("event"), e.get("_t"), e.get("repo_root"), e.get("branch")]
        if (len(out) >= 2 and row[1] in ("stop", "post-tool") and out[-1][1] in ("stop", "post-tool")
                and out[-2][1] in ("user-prompt", "stop", "post-tool")
                and out[-2][2:] == out[-1][2:] == row[2:] and ts - stamps[-2] <= gap):
            out.pop()
            stamps.pop()
        out.append(row)
        stamps.append(ts)
        if len(out) > 1500:
            return []
    return out


def rollup(a, day):
    """All or nothing. No projected rows go to the UI, evidence readers or Jira."""
    folder = common.wl("raw", day)
    try:
        if not os.path.isfile(database()):
            return
        events, cfg = [], fingerprint(a)
        with closing(paths.sqlite_connect(database(), readonly=True, timeout=.05)) as db:
            for name in sorted(os.listdir(folder)):
                if not name.endswith(".jsonl"):
                    continue
                path = os.path.join(folder, name)
                row = load(a, path, os.path.getsize(path), db, cfg)
                if not row or not row.get("anchors"):
                    return
                for ts, kind, key, repo, branch in row["anchors"]:
                    events.append(dict(ts=ts, session_id=name[:-6], event=kind, _t=key, repo_root=repo, branch=branch))
        return events
    except CACHE_ERRORS:
        a.health["projection_miss"] = True


def save(a, path, offset, raw, seed, stats, context, prior, events):
    if offset < MIN_FILE or not raw or stats.get("malformed"):
        return
    try:
        folders, keys = worklogcache.depends(raw + seed, a.capture_rule)
        if prior:
            folders.update(prior["folders"])
            keys = sorted(set(keys).union(prior["keys"]))
        if len(keys) > 256 or len(folders) > 64 or any(mode != "full" for mode in folders.values()):
            return
        sid = os.path.basename(path)[:-6]
        if any(e.get("session_id") != sid for e in raw + seed):
            return
        stamps = [common.parse_ts(e.get("ts")) for e in raw + seed]
        if not all(stamps):
            return
        last = max(stamps[:len(raw)])
        sig = _digest(path, offset)
        if not sig:
            return
        bits = bytearray(prior["bits"] if prior else b"")
        for ev in raw:
            key = eventproof.identity(ev)
            if key:
                if not bits:
                    bits = bytearray(BITS // 8)
                for i, mask in _positions(key):
                    bits[i] |= mask
        row = {"anchors": _anchors(a.cfg, prior, events), "cfg": fingerprint(a), "offset": offset, "lines": stats["lines"], "hash": sig,
               "before": _before(path), "folders": folders, "keys": keys, "cards": worklogcache.cards(keys),
               "bits": base64.b64encode(bits).decode(), "name": eventproof.digest(path),
               "last": last.isoformat(), "state": context, "mixed": any(e.get("source") == "transcript" for e in raw)}
        body = json.dumps(row, separators=(",", ":")).encode()
        if len(body) > MAX_ROW:
            return
        batch = a.__dict__.setdefault("_turn_batch", [])
        batch.append((row["name"], offset, body, hashlib.sha256(body).hexdigest(),
                      os.path.basename(os.path.dirname(path)), time.time_ns()))
        if len(batch) >= BATCH:
            flush(a)
    except CACHE_ERRORS:
        a.health["projection_miss"] = True


def flush(a):
    """No transaction spans a hook, file scan, model call or feature write."""
    batch = a.__dict__.pop("_turn_batch", [])
    if not batch:
        return
    a.owned()
    try:
        with closing(paths.sqlite_connect(database(), timeout=.05)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS checkpoints(name TEXT PRIMARY KEY, offset INTEGER,"
                       " body BLOB, checksum TEXT, day TEXT, changed INTEGER)")
            db.executemany("INSERT OR REPLACE INTO checkpoints VALUES (?,?,?,?,?,?)", batch)
            db.execute("DELETE FROM checkpoints WHERE rowid IN "
                       "(SELECT rowid FROM checkpoints ORDER BY changed DESC LIMIT -1 OFFSET ?)", (MAX_ROWS,))
    except CACHE_ERRORS:
        a.health["projection_miss"] = True


def prune(cutoff):
    if os.path.isfile(database()):
        try:
            with closing(paths.sqlite_connect(database(), timeout=.05)) as db, db:
                db.execute("DELETE FROM checkpoints WHERE day < ?", (cutoff,))
        except (OSError, sqlite3.Error):
            common.log("agent", "attribution cache maintenance deferred")
