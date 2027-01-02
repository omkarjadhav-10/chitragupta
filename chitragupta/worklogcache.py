"""Stored day timelines: what reading a work day's raw events gave, so an unchanged day is not worked out again.

An entry holds what JiraWorklog._read_timeline returns and nothing else: the day's measured turns (session, folder,
branch, start, end, the tickets named) and its checkouts. No ticket's share, no Jira, PR, calendar or ledger fact, no
description and no permission is in it: those are decided again in every request, and a post works its days out from the
raw files without looking here (jirapost._reviewed).

When an entry counts (load): everything the timeline is made from is the same now, compared by content, never by a file's
name, size or time:
  in       one digest over the raw files of the day and of its sessions' previous day (names, order and bytes), the
           time-only files, the whole configuration, the data home, this machine's clock (zone and the day's bounds), the
           source of the code that reads them, and V
  folders  the capture rule of every folder in the events (.worklog-ignore files, the home folder), looked up again
  cards    type and parent of every ticket the events name (a parent issue is never a turn's ticket), looked up again
  body     the digest of the rows, so a damaged or half-written file is not used
Anything else (missing, older V, unreadable) is as if there were no entry: the raw files are read.

One small file per day in .worklog/cache/worklog-days/, at most KEEP of them. Only jirapost.ensure_range (the /cg:worklog
command) writes them, and the background run removes old ones. A dashboard or MCP read uses them and never writes. The
folder can be deleted at any time.
"""
import datetime as _dt
import hashlib
import json
import os
import re
import time

from . import common
from .safety import paths

V = 2  # raise it when the rows change their form; a change of the code that makes them is noticed by itself (_code)
KEEP = 45  # days
MAX_BYTES = 4 * 1024 * 1024  # a day with more rows than this is read from its raw files
TIMES = ("start", "end", "asked", "worked", "at", "last_seen")  # the fields that are instants
_NAME = re.compile(r"\d{4}-\d{2}-\d{2}\.jsonl")
_KEY = re.compile(r"[A-Za-z][A-Za-z0-9]{1,9}-\d+")
_CODE = []


def folder():
    return common.wl("cache", "worklog-days")


def _path(day):
    return os.path.join(folder(), day + ".jsonl")


def clear():
    """Forget every stored day. Always safe: the next request reads the raw files."""
    paths.rmtree(folder())


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- what a day is made from

def _bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def _listed(path):
    try:
        return os.listdir(path)
    except OSError:
        return []


def raw(day):
    """The raw files a day's timeline is read from, each read once: {"day": {file: bytes}, "before": {file: the same
    session's bytes of the previous day}, "time": {file: bytes}}. None instead of bytes: the file could not be read."""
    prev = (_dt.date.fromisoformat(day) - _dt.timedelta(days=1)).isoformat()
    # Match agent.read_day's file order for both event replay and the cache key.
    names = sorted(fn for fn in _listed(common.wl("raw", day)) if fn.endswith(".jsonl"))
    earlier = set(_listed(common.wl("raw", prev)))
    tdir = common.wl("raw", day, "time")
    return {"day": {fn: _bytes(common.wl("raw", day, fn)) for fn in names},
            "before": {fn: _bytes(common.wl("raw", prev, fn)) for fn in names if fn in earlier},
            "time": {fn: _bytes(os.path.join(tdir, fn)) for fn in sorted(_listed(tdir))}}


def _code():
    """A digest of the source that turns raw events into a timeline: another build never uses this one's entries, also
    without a new version number."""
    if not _CODE:
        from . import __version__, agent, eventproof, gitcmd, jiraworklog, sessionevents, timeengine, timesheet, worklogattr, worktimeline
        h = hashlib.sha256(("%s|%d" % (__version__, V)).encode())
        for m in (common, agent, eventproof, gitcmd, jiraworklog, sessionevents, timeengine, timesheet, worklogattr, worktimeline):
            h.update(_bytes(m.__file__) or os.urandom(16))  # no source to read: no entry of another process counts
        _CODE.append(h.hexdigest())
    return _CODE[0]


def settings(cfg):
    """The digest of what every day of a request shares: the whole configuration, the data home, the code and V."""
    return _digest([V, _code(), common.home(), cfg])


def key(day, files, cfg, shared=None):
    """The digest `in` of a day's inputs, or None when one of its files could not be read. `shared`: settings(cfg)."""
    if any(data is None for group in files.values() for data in group.values()):
        return None
    d = _dt.datetime.combine(_dt.date.fromisoformat(day), _dt.time())
    clock = [list(time.tzname), time.timezone, time.altzone, [str(x) for x in common.day_bounds(day, cfg)],
             [str((d + _dt.timedelta(days=n)).astimezone()) for n in (0, 1, 2)]]
    return _digest([day, shared or settings(cfg), clock,
                    [[group, [[fn, hashlib.sha256(data).hexdigest()] for fn, data in files[group].items()]]
                     for group in ("day", "before", "time")]])


def depends(evs, mode):
    """What reading the raw events `evs` looks up outside their files -> ({folder: its capture rule}, [every ticket key
    they could name: a superset of the Jira cards asked for])."""
    folders, text = {}, set()
    for e in evs:
        where = e.get("cwd") or e.get("repo_root")
        if where and where not in folders:
            folders[where] = mode(where)
        text.add(str(e.get("branch") or ""))
        if e.get("event") == "user-prompt":
            text.add("%s %s %s" % (e.get("ticket"), e.get("intent"), (e.get("payload") or {}).get("prompt")))
    keys = {common.ticket_key(k) for t in text for k in _KEY.findall(t)}
    return folders, sorted(keys - {None})


def cards(keys):
    """{key: [type, parent]} of the Jira cards kept for `keys`, as common.is_parent_ticket reads them."""
    out = {}
    for k in keys:
        c = common._card(k)
        if c.get("type") or c.get("parent"):
            out[k] = [str(c.get("type") or ""), str(c.get("parent") or "")]
    return out


# --------------------------------------------------------------------------- entries

def load(day, inputs, mode):
    """(turns, controls) of `day` when its entry was made from exactly `inputs` (key), else None. `mode`: callable(folder)
    -> its capture rule now."""
    data = _bytes(_path(day))
    if not inputs or not data:
        return None
    try:
        head, _, body = data.partition(b"\n")
        head = json.loads(head)
        if head["v"] != V or head["day"] != day or head["in"] != inputs or \
                head["body"] != hashlib.sha256(body).hexdigest() or \
                any(mode(where) != was for where, was in head["folders"].items()) or cards(head["named"]) != head["cards"]:
            return None
        return tuple([_row(rows["fields"], r) for r in rows["rows"]] for rows in json.loads(body))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def _row(fields, values):
    r = dict(zip(fields, values))
    for f in TIMES:
        if r.get(f):
            r[f] = _dt.datetime.fromisoformat(r[f])
    return r


def _rows(rows):
    fields = list(rows[0]) if rows else []
    if any(list(r) != fields for r in rows):
        raise TypeError("rows of different shapes")
    return {"fields": fields, "rows": [[r[f].isoformat() if f in TIMES and r[f] else r[f] for f in fields] for r in rows]}


def entry(day, inputs, turns, controls, folders, keys):
    """The bytes of an entry, or None when it can't be kept: the inputs could not be read, a row is not plain data, or
    the day is too large."""
    if not inputs:
        return None
    try:
        body = json.dumps([_rows(turns), _rows(controls)], separators=(",", ":")).encode("ascii")
        head = json.dumps({"v": V, "day": day, "in": inputs, "body": hashlib.sha256(body).hexdigest(), "folders": folders,
                           "named": keys, "cards": cards(keys)}, sort_keys=True).encode("ascii")
    except (TypeError, ValueError):
        return None
    return head + b"\n" + body if len(body) <= MAX_BYTES else None


def keep(entries):
    """Write {day: entry()} and hold the folder to KEEP days, the ones just written first. A failure costs time, never
    an answer."""
    done = 0
    for day, data in entries.items():
        if data:
            try:
                paths.write_bytes(_path(day), data)
                done += 1
            except Exception as e:  # noqa: a derived file never stops the command that wanted it
                common.log("agent", "the timeline of %s was not stored: %r" % (day, e))
                break
    if done:
        prune(fresh=set(entries))
    return done


def prune(before="", fresh=()):
    """Remove the days before `before`, the oldest over KEEP (never one of `fresh`), and what an interrupted write left."""
    try:
        names = sorted(_listed(folder()))
        days = [fn for fn in names if _NAME.fullmatch(fn)]
        old = [fn for fn in days if fn[:10] < before]
        spare = [fn for fn in days if fn not in old and fn[:10] not in fresh]
        old += spare[:max(0, len(days) - len(old) - KEEP)]
        for fn in names:
            p = os.path.join(folder(), fn)
            if fn in old or fn.endswith(".tmp") and time.time() - os.path.getmtime(p) > 3600:
                paths.delete(p)
    except Exception as e:  # noqa: as in keep()
        common.log("agent", "old timelines were not removed: %r" % e)
