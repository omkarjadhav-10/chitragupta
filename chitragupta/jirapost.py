"""Jira worklog drafts (`/cg:worklog`) and Chitragupta's one Jira write (`/cg:worklog-post`, safety rule 6).

Draft  data/jira/worklog-drafts/<day>.json, built deterministically from the day's worklog: the entries of the
       composed evening message (data/timesheets/<day>.json) when there is one, else the sender's own preview
       (jiraworklog.preview: no Jira or model call). One entry per ticket: its minutes added up, the earliest start,
       the description lines that pass jiraworklog.line_ok as the comment. With Jira-aware attribution a ticket whose
       entry is already in Jira gets a follow-up entry (`part` 2, 3 …, shown as KEY#2) for the time measured on it
       since; the time already in Jira is never offered again on any ticket (reconcile). Every entry carries a content
       hash over (day, issue_key, time_spent, started, comment, and part when it is 2 or more); the draft hash covers
       its entries, and a range's hash covers its days' drafts. Hashes are always recomputed from the content, so any
       edit, by `worklog edit` or by hand, changes them. Building, showing and editing a draft never call Jira.
Post   only with the typed command's approval (safety.approval.consume), only when mcp.jira.worklog_post is true and
       Jira is on, and only when the hash you typed is the draft's hash now. Then, under the agent lock: one read-only
       job reads the issues' existing worklogs (jira_get_worklog); an entry already in the posted ledger, or already in
       Jira (same start to the minute and the same time spent), is skipped; every other entry is one job of its own
       (`mcpjobs.run(post_pin=…)`, guard profile jira-worklog-post): the post pin names exactly that entry's
       issue_key, time_spent, started and comment, and the guard allows nothing else. The returned worklog id goes to
       the ledger data/jira/worklog-posted.json, so an entry is never posted twice. The ledger is read per (day,
       ticket, part), so an entry whose post may have reached Jira stays locked whatever its comment. The jobs of a
       typed post count with the runs you ask for (MCP_MANUAL), apart from the background budget, and one command
       runs at most MAX_POSTS post jobs.
"""
import datetime as _dt
import hashlib
import json
import os
import re
import time
import uuid

from . import common
from . import configstore
from . import mcpjobs
from . import timesheet as T

SETTING = "mcp.jira.worklog_post"
POST_TOOL = "jira_add_worklog"
READ_TOOL = "jira_get_worklog"
MAX_RANGE_DAYS = 14
MAX_MINUTES = 16 * 60
MAX_COMMENT = 1000
PIN_TTL_S = 10 * 60
MAX_POSTS = 30  # post jobs one typed command may run (plus its one read job)
TOPUP_MIN = 5  # a follow-up entry needs at least this many minutes
TIME_SPENT = re.compile(r"^(?:(\d{1,2})h)?\s*(?:(\d{1,3})m)?$")
HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
# what the privacy pass leaves where it masked a value (redact: digits as X, [GITHUB-TOKEN]-style placeholders, a query
# or payload "kept locally"): a line with one is never a Jira comment
MASKED = re.compile(r"X{4,}|\[[A-Z][A-Z-]{2,}\]|kept locally\)")
DONE_SCHEMA = {"type": "object", "properties": {"done": {"type": "boolean"}}, "required": ["done"],
               "additionalProperties": False}
OFF = {"off": "posting worklogs to Jira is off (mcp.jira.worklog_post); turn it on with /cg:setup "
              "(`setup jira-worklog-post on`)",
       "jira-off": "the Jira MCP is off (mcp.jira.enabled)"}


class DraftError(Exception):
    pass


# --------------------------------------------------------------------------- settings, days, formats

def state(cfg):
    """"on" | "off" (mcp.jira.worklog_post is not true; the default) | "jira-off" (mcp.jira.enabled is not true)."""
    if not mcpjobs.enabled(cfg or {}, "jira"):
        return "jira-off"
    return "on" if configstore.get(cfg or {}, SETTING) is True else "off"


def resolve_day(tok, cfg):
    t = str(tok or "").strip().lower()
    today = common.workday(common.now(), cfg)
    if t in ("", "today"):
        return today
    if t == "yesterday":
        return (_dt.date.fromisoformat(today) - _dt.timedelta(days=1)).isoformat()
    try:
        return _dt.date.fromisoformat(t).isoformat()
    except ValueError:
        raise DraftError("bad day %r (use YYYY-MM-DD, today or yesterday)" % tok)


def days_of(frm, to, cfg):
    a, b = resolve_day(frm, cfg), resolve_day(to if to else frm, cfg)
    if b < a:
        raise DraftError("--to %s is before --from %s" % (b, a))
    n = (_dt.date.fromisoformat(b) - _dt.date.fromisoformat(a)).days + 1
    if n > MAX_RANGE_DAYS:
        raise DraftError("at most %d days at a time" % MAX_RANGE_DAYS)
    today = common.workday(common.now(), cfg)
    if b > today:
        raise DraftError("%s is in the future" % b)
    return [(_dt.date.fromisoformat(a) + _dt.timedelta(days=i)).isoformat() for i in range(n)]


def parse_minutes(s):
    """Jira time-spent text ("1h 30m", "2h", "45m") -> minutes, else None."""
    m = TIME_SPENT.match(str(s or "").strip())
    if not m or not (m.group(1) or m.group(2)):
        return None
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0)


def started(day, hhmm, cfg=None):
    """mcp-atlassian's `started`: local wall-clock time with its offset, e.g. 2026-12-01T10:30:00.000+0530. A time
    before the work-day boundary (day_starts_at) is after midnight: the next calendar date of that work day."""
    dt = common.workday_instant(day, hhmm, cfg if cfg is not None else common.load_config())
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000%z")


def _h(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                          .encode("utf-8")).hexdigest()[:12]


def _part(x):
    """An entry's or ledger record's part: 1, or 2, 3 … for a follow-up entry of the same ticket and day."""
    try:
        return max(1, int((x or {}).get("part") or 1))
    except (TypeError, ValueError):
        return 1


def entry_id(e, part=None):
    """KEY for an entry's first part, KEY#2 … for a follow-up (what `worklog edit` takes)."""
    key = e if isinstance(e, str) else e["issue_key"]
    p = part if part is not None else (1 if isinstance(e, str) else _part(e))
    return key if p <= 1 else "%s#%d" % (key, p)


def parse_entry_id(s):
    """"ABC-1001" -> ("ABC-1001", 1), "ABC-1001#2" -> ("ABC-1001", 2); (None, 1) when it isn't one."""
    t = str(s or "").strip()
    key, _, p = t.partition("#")
    k = common.ticket_key(key)
    if not k or (p and not (p.isdigit() and 1 <= int(p) <= 99)):
        return None, 1
    return k, int(p or 1)


def entry_hash(day, e):
    obj = {"day": day, "issue_key": e["issue_key"], "time_spent": e["time_spent"], "started": e["started"],
           "comment": e["comment"]}
    if _part(e) > 1:  # a follow-up entry; first parts hash as before, so the ledger keeps matching them
        obj["part"] = _part(e)
    return _h(obj)


def rehash(d):
    """Recompute every hash from the content (never trusted from the file)."""
    cfg = {"day_starts_at": common.load_config().get("day_starts_at")} if d.get("entries") else {}
    for e in d.get("entries") or []:
        e["time_spent"] = T.jira_dur(int(e["minutes"]))
        e["started"] = started(d["day"], e["start"], cfg)
        e["hash"] = entry_hash(d["day"], e)
    d["hash"] = _h({"day": d["day"], "entries": [e["hash"] for e in d.get("entries") or []]})
    return d


def range_hash(drafts):
    """The hash to type: a single day's draft hash, or one over every day's draft hash for a range."""
    if len(drafts) == 1:
        return drafts[0]["hash"]
    return _h(["%s:%s" % (d["day"], d["hash"]) for d in drafts])


# --------------------------------------------------------------------------- drafts

def draft_path(day):
    return common.hp("data", "jira", "worklog-drafts", day + ".json")


def source_rows(day, cfg):
    """(source, rows) for `day`: the composed evening message's entries, else the sender's preview. With Jira-aware
    attribution (worklogattr.measured: mode on or blocked) always a fresh preview, so a message composed before (or
    under older rules) never decides what is posted; source_info() adds the time kept out of Jira."""
    info = source_info(day, cfg)
    return info["source"], info["rows"]


def _rows_of(pv):
    if pv.get("kind") != "message":
        return []
    return [{"ticket": e.get("ticket"), "minutes": e.get("minutes"), "start": e.get("start"),
             "desc": "" if e.get("needs_description") else e.get("description"),
             "needs_description": bool(e.get("needs_description")), "manual": bool(e.get("manual")),
             "masked": bool(e.get("description_masked")), "start_known": e.get("start_known", True) is not False}
            for e in pv.get("entries") or []]


def source_info(day, cfg, pv=None):
    """{"source", "rows", "held", "attributed", "mode", "why"} for `day` (see source_rows). `pv`: a preview already
    built for this day (jiraworklog.preview_view)."""
    from . import jiraworklog
    from . import worklogattr
    m, why = worklogattr.mode(cfg)
    if m != "off":
        pv = pv or jiraworklog.preview(day)
        att = pv.get("attribution") or {}
        wins = {}
        for r in att.get("intervals") or []:
            k = common.ticket_key(r.get("ticket"))
            if k and r.get("state") == "allocated":
                wins.setdefault(k, []).append((r.get("start"), r.get("end")))
        gross = None
        if isinstance(pv.get("gross"), dict):
            gross = {}
            for t, v in pv["gross"].items():
                k = common.ticket_key(t)
                if k:
                    gross[k] = gross.get(k, 0) + int(v or 0)
        return {"source": "attributed worklog", "rows": _rows_of(pv), "attributed": True, "mode": m, "why": why,
                "held": list(att.get("held") or []), "gross": gross, "windows": wins,
                "jira_worklogs": _facts_worklogs(day) if pv.get("facts") else []}
    source, rows = _legacy_rows(day, pv)
    return {"source": source, "rows": rows, "held": [], "attributed": False, "mode": m, "why": why}


def _facts_worklogs(day):
    """Your worklogs of `day` in the evening-facts cache the preview used: [{"ticket", "started", "minutes"}]."""
    from . import jiraworklog
    return [w for w in ((jiraworklog.evening_cache(day).get("facts") or {}).get("worklogs") or [])
            if isinstance(w, dict)]


def _legacy_rows(day, pv=None):
    from . import jiraworklog
    sh = jiraworklog.load_sheet(day)
    if sh.get("entries"):
        return "evening message", [{"ticket": e.get("ticket"), "minutes": e.get("minutes"), "start": e.get("start_hhmm"),
                                    "desc": e.get("desc"), "needs_description": bool(e.get("needs_description"))}
                                   for e in sh["entries"]]
    pv = pv or jiraworklog.preview(day)
    return "preview", _rows_of(pv)


def build(day, cfg, rows=None, source=None, info=None):
    """A new draft for `day` (not saved). rows: [{ticket, minutes, start "HH:MM", desc}] (default: source_info).
    With attribution the draft also lists `held`: the time kept out of its entries and why (never hashed or posted).
    An entry whose evidence can't describe it gets an empty comment and `needs_comment` ("Add a description" in the
    review): it is never posted until you give it a comment."""
    from . import jiraworklog
    held, attributed, m, why = [], False, "off", ""
    if rows is None:
        info = info or source_info(day, cfg)
        source, rows, held, attributed = info["source"], info["rows"], info["held"], info["attributed"]
        m, why = info.get("mode") or "off", info.get("why") or ""
    first = T.settings(cfg).get("day_start") or "10:30"
    by, order, lines_held = {}, [], 0
    for r in rows or []:
        key = common.ticket_key(r.get("ticket"))
        mins = int(r.get("minutes") or 0)
        if not key or common.is_placeholder(key) or mins <= 0:
            continue
        if key not in by:
            by[key] = {"issue_key": key, "minutes": 0, "start": None, "at": None, "shown": None, "lines": [],
                       "needs": False}
            order.append(key)
        e = by[key]
        e["minutes"] += mins
        st = str(r.get("start") or "")
        if HHMM.match(st):
            if r.get("start_known", True) is False:  # a `time:` line without a start, shown at day_start
                e["shown"] = e["shown"] or st
            else:  # the earliest moment of the work day (a time after midnight is later than one before it)
                at = common.workday_instant(day, st, cfg)
                if e["at"] is None or at < e["at"]:
                    e["start"], e["at"] = st, at
        desc = str(r.get("desc") or "").strip()
        if r.get("needs_description") or desc == jiraworklog.ADD_DESCRIPTION:
            desc = ""
        if desc and (r.get("masked") or MASKED.search(desc)):  # the public pass masked a value in it: never a comment
            lines_held += 1
            e["needs"] = True
        elif not desc:
            e["needs"] = True
        elif desc not in e["lines"]:
            if jiraworklog.line_ok(desc, key):
                lines_held += 1
                e["needs"] = True
            else:
                e["lines"].append(desc)
    entries = []
    for key in order:
        e = by[key]
        comment = "\n".join(e["lines"])
        if not comment and not attributed:
            comment = "Worked on %s." % key  # the earlier mode's generic line
        x = {"issue_key": key, "minutes": min(e["minutes"], MAX_MINUTES), "start": e["start"] or e["shown"] or first,
             "comment": comment[:MAX_COMMENT]}
        if not x["comment"] or (attributed and e["needs"]):
            # nothing describes it, or part of its time has no description of its own (a described `time:` line
            # never describes measured time that has none): you give the comment before it can be posted
            x["needs_comment"] = True
        entries.append(x)
    d = {"day": day, "source": source or "given", "built_at": common.now_iso(), "entries": entries, "dropped": [],
         "lines_held_back": lines_held}
    if attributed:
        from .worklogattr import RULES_V
        d.update(rules=RULES_V, held=held)
        if m == "blocked":
            d["blocked"] = why
    elif m == "off" and why:  # attribution off by choice, or no Jira MCP: say these are estimates
        d["estimate_note"] = ("Jira-aware attribution is off (%s): these entries are the evening estimate, "
                              "stretched to the daily target, not measured time" % why)
    return rehash(d)


def load(day):
    d = common.read_json(draft_path(day), None)
    if not isinstance(d, dict) or d.get("day") != day or not isinstance(d.get("entries"), list):
        return None
    try:
        return rehash(d)
    except (KeyError, TypeError, ValueError):
        return None


def save(d):
    common.write_json(draft_path(d["day"]), rehash(d))
    return d


def ensure(day, cfg, rebuild=False, pv=None):
    """The saved draft of `day`, built (and saved) when there is none; `rebuild` builds it again from the worklog
    (the previous draft is kept as <day>.prev.json) and keeps your explicit edits and drops (reconcile). With Jira-aware
    attribution (mode on or blocked), a saved draft is reconciled with a fresh build every time: it can't keep entries
    the rules no longer allow, and when its postable entries change so does its hash. With attribution off it is
    reconciled when it may be out of date (_legacy_stale: built from a preview, for today, or older than the evening
    message). `pv`: a preview of this day already built (no second build)."""
    from . import worklogattr
    old = load(day)
    if old and not rebuild and not worklogattr.measured(cfg) and not _legacy_stale(day, old, cfg):
        return old
    info = source_info(day, cfg, pv)
    fresh = build(day, cfg, info=info)
    new = reconcile(old or {"day": day, "entries": []}, fresh, info)
    if old and not rebuild and new["hash"] == old["hash"]:
        keep = ("held", "rules", "blocked", "kept_edits", "estimate_note", "edits", "posted_notes", "source",
                "lines_held_back")
        if any(new.get(k) != old.get(k) for k in keep):
            return save(new)  # only what was kept out changed: the same entries, the same hash
        return old
    if old:
        common.write_json(common.hp("data", "jira", "worklog-drafts", day + ".prev.json"), old)
    return save(new)


def _legacy_stale(day, old, cfg):
    """With attribution off: True when the saved draft may be behind the worklog: it was built from the preview (no
    evening message yet), it is today's (still changing), or the evening message was composed after it."""
    if old.get("source") == "preview" or day == common.workday(common.now(), cfg):
        return True
    from . import jiraworklog
    built = common.parse_ts(old.get("built_at"))
    try:
        mt = os.path.getmtime(jiraworklog.sheet_path(day))
    except OSError:
        return False
    return built is None or _dt.datetime.fromtimestamp(mt).astimezone() > built


def ensure_range(days, cfg, rebuild=False):
    """ensure() for each day of a range (/cg:worklog --from --to, the post): with Jira-aware attribution the fresh
    previews come from one Agent (jiraworklog.previews), so the range reads its shared inputs once. -> [draft]."""
    from . import jiraworklog
    from . import worklogattr
    pvs = jiraworklog.previews(days) if worklogattr.measured(cfg) and len(days) > 1 else {}
    return [ensure(day, cfg, rebuild=rebuild, pv=pvs.get(day)) for day in days]


FROZEN = ("posted", "skipped-duplicate", "pending", "unknown", "failed")  # statuses that may be in Jira
POSTED = ("posted", "skipped-duplicate")
_EDIT_FIELDS = {"time": "minutes", "start": "start", "comment": "comment"}
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def _sent(rec):
    """False only for a post refused before any call could reach Jira (`sent: false`, written since that marker
    exists); an older "failed" record without it stays one that may be in Jira."""
    return not (rec.get("status") == "failed" and rec.get("sent") is False)


def _rec_minutes(rec):
    return parse_minutes(rec.get("time_spent")) or 0


def ledger_groups(day, led=None):
    """The ledger of `day` per entry (issue_key, part), whatever the entry's hash (a comment edit changes it):
    {(key, part): {"state", "status", "minutes", "started", "worklog_id", "recs"}}. state: "posted" (a record is
    posted or skipped as a duplicate: in Jira), "unresolved" (pending, unknown, or failed after the call may have
    been sent: maybe in Jira, so its time and start stay locked), "not-sent" (every try was refused before any call).
    minutes: what is in Jira (posted: each worklog once) or may be (unresolved: the largest try); 0 when not sent."""
    led = load_ledger() if led is None else led
    by = {}
    for h, r in (led or {}).items():
        if not isinstance(r, dict) or r.get("day") != day:
            continue
        k = common.ticket_key(r.get("issue_key"))
        if k:
            by.setdefault((k, _part(r)), []).append(dict(r, hash=h))
    out = {}
    for gk, recs in by.items():
        recs.sort(key=lambda r: str(r.get("at") or ""))
        posted = [r for r in recs if r.get("status") in POSTED]
        unres = [r for r in recs if r.get("status") in FROZEN and r.get("status") not in POSTED and _sent(r)]
        if posted:
            ids_, mins = set(), 0
            for r in posted:
                w = str(r.get("worklog_id") or "")
                if w and w in ids_:
                    continue
                ids_.add(w)
                mins += _rec_minutes(r)
            last = posted[-1]
            out[gk] = {"state": "posted", "status": last.get("status"), "minutes": mins, "started": last.get("started"),
                       "last_minutes": _rec_minutes(last), "worklog_id": str(last.get("worklog_id") or ""),
                       "recs": posted + unres}
        elif unres:
            last = unres[-1]
            out[gk] = {"state": "unresolved", "status": last.get("status"), "started": last.get("started"),
                       "minutes": max(_rec_minutes(r) for r in unres), "last_minutes": _rec_minutes(last),
                       "worklog_id": "", "recs": unres}
        else:
            out[gk] = {"state": "not-sent", "status": recs[-1].get("status"), "minutes": 0, "started": None,
                       "last_minutes": 0, "worklog_id": "", "recs": []}
    return out


def frozen_entry(day, e, groups=None):
    """True when the entry (its ticket and part on `day`) is in Jira or may be: it stays exactly as it is."""
    g = (ledger_groups(day) if groups is None else groups).get((e["issue_key"], _part(e))) or {}
    return g.get("state") in ("posted", "unresolved")


def _edits_of(d):
    """Your explicit edits of a draft: {entry id: {"time": minutes, "start": "HH:MM", "comment": text}} from its
    `edits` record and the entries marked edited (drafts from before the record)."""
    out = {k: dict(v) for k, v in (d.get("edits") or {}).items() if isinstance(v, dict)}
    for e in d.get("entries") or []:
        for f in e.get("edited") or []:
            if f in _EDIT_FIELDS:  # the record wins: an entry's value may be cut since (_cap)
                out.setdefault(entry_id(e), {}).setdefault(f, e[_EDIT_FIELDS[f]])
    return out


def _sentences(text):
    return [x.strip() for ln in str(text or "").split("\n") for x in _SENTENCE.split(ln) if x.strip()]


def _when(day, hhmm, cfg):
    try:
        return common.workday_instant(day, hhmm, cfg) if HHMM.match(str(hhmm or "")) else None
    except ValueError:
        return None


def reconcile(old, fresh, info=None):
    """The saved draft `old` brought in line with a fresh build. Each ticket's minutes, start and comment come from
    the fresh build, except what you edited (`worklog edit`: your time, start or comment stays, marked edited); an
    entry you dropped stays dropped; an entry already posted (or whose post may have reached Jira: the ledger per
    ticket and part, see ledger_groups) stays exactly as it was, so nothing in Jira is touched or posted twice. A
    ticket the rules give no time now leaves the entries even when you edited it: your edit is kept (`edits`, listed
    under `kept_edits`) and comes back with the ticket's time.

    With Jira-aware attribution (`info` from source_info: the ticket's gross minutes, its allocated windows and your
    worklogs in the evening facts):
    - a ticket with an entry in Jira gets a follow-up entry (part 2, 3 …) for its measured time since: its gross
      minutes less what the ledger has in Jira for it that day and less your own other worklogs on it that day; at
      least TOPUP_MIN minutes, starting at its first allocated minute after the posted window;
    - when the rules now give a posted ticket less than it holds in Jira, that surplus is not offered again on another
      ticket: it comes off the postable entries, largest first, and `posted_notes` says so (_cap).
    With attribution off a ticket gets one entry a day; time measured after it was posted is only noted.
    -> a new draft (hashes recomputed)."""
    info = info or {}
    day = fresh["day"]
    groups = ledger_groups(day)
    attributed = "rules" in fresh
    cfg = {"day_starts_at": common.load_config().get("day_starts_at")}
    old_entries = list(old.get("entries") or [])
    old_by = {entry_id(e): e for e in old_entries}
    fresh_by = {e["issue_key"]: e for e in fresh.get("entries") or []}
    dropped = list(old.get("dropped") or [])
    edits = _edits_of(old)
    gross = info.get("gross") if isinstance(info.get("gross"), dict) else None
    out, notes, kept, frozen, busy = [], [], [], {}, []
    held = {h.get("ticket"): h for h in fresh.get("held") or [] if h.get("ticket")}

    def is_frozen(k, p):
        return (groups.get((k, p)) or {}).get("state") in ("posted", "unresolved")

    order = []
    for k in list(fresh_by) + [e["issue_key"] for e in old_entries] + sorted(k for k, p in groups if is_frozen(k, p)):
        if k not in order:
            order.append(k)
    for key in order:
        f = fresh_by.get(key)
        parts = sorted(p for k, p in groups if k == key and is_frozen(k, p))
        if parts:
            posted, end, sized = 0, None, True
            for p in parts:
                g, o = groups[(key, p)], old_by.get(entry_id(key, p))
                if o:
                    out.append(dict(o))
                elif entry_id(key, p) not in dropped and g.get("started") and g.get("last_minutes"):
                    out.append(_from_ledger(key, p, g))  # not in the saved draft: as the ledger has it
                held_in_jira = max(g["minutes"], int((o or {}).get("minutes") or 0))
                sized = sized and held_in_jira > 0  # a part of unknown size: no follow-up can be measured against it
                posted += held_in_jira
                st = common.parse_ts(g.get("started") or (o or {}).get("started"))
                mins = g["last_minutes"] if g.get("started") else int((o or {}).get("minutes") or 0)
                if st and mins:
                    busy.append((st, st + _dt.timedelta(minutes=mins)))
                if st and (end is None or st + _dt.timedelta(minutes=mins) > end):
                    end = st + _dt.timedelta(minutes=mins)
            frozen[key] = posted
            if attributed and sized:
                t = _follow_up(day, key, max(parts) + 1, f, posted, end, [old_by.get(entry_id(key, p)) for p in parts],
                               gross, info, groups, edits, dropped, cfg)
                if t:
                    out.append(t)
            elif f and f["minutes"] > posted:
                notes.append("%s: %s more than its entry in Jira. With Jira-aware attribution off, Chitragupta posts one "
                             "entry per ticket a day: add the rest in Jira yourself" % (
                                 key, T.jira_dur(f["minutes"] - posted)))
            continue
        if key in dropped:
            continue
        ed = edits.get(key) or {}
        if f is None:
            if ed:
                h = held.get(key)
                kept.append("%s: your edit (%s) is kept, but %s has no time for Jira now%s" % (
                    key, ", ".join(sorted(ed)), key, " (%s: %s)" % (h["state"], h["reason"]) if h else ""))
            continue
        e = {k: f[k] for k in ("issue_key", "minutes", "start", "comment")}
        for fld, val in ed.items():
            e[_EDIT_FIELDS[fld]] = val
        if f.get("needs_comment") and "comment" not in ed:
            e["needs_comment"] = True
        if ed:
            e["edited"] = sorted(ed)
        out.append(e)
    if attributed and frozen:
        _cap(out, frozen, gross, fresh_by, groups, day, notes, busy, info, cfg)
    edits = {k: v for k, v in edits.items() if not is_frozen(*parse_entry_id(k))}
    d = dict(fresh, entries=out, dropped=dropped)
    d.pop("edits", None)
    d.pop("kept_edits", None)
    d.pop("posted_notes", None)
    if edits:
        d["edits"] = edits
    if kept:
        d["kept_edits"] = kept
    if notes:
        d["posted_notes"] = notes
    return rehash(d)


def _from_ledger(key, part, g):
    """A draft entry for a ticket's part that is in Jira (or may be) but missing from the saved draft (dropped while
    its outcome was unknown and restored, or a draft file lost): its start and time exactly as they were sent. The
    comment isn't in the ledger: one that may still be posted needs one again."""
    e = {"issue_key": key, "minutes": int(g["last_minutes"]),
         "start": common.hhmm(common.parse_ts(g["started"]).astimezone()), "comment": ""}
    if part > 1:
        e["part"] = part
    if g.get("state") != "posted":
        e["needs_comment"] = True
    return e


def _follow_up(day, key, part, f, posted, end, olds, gross, info, groups, edits, dropped, cfg):
    """The follow-up entry (part `part`) of `key`, whose earlier parts hold `posted` minutes in Jira (or may), or
    None. Its minutes: the ticket's gross minutes less `posted` less your own other worklogs on it that day (the
    evening facts' worklogs that match no ledger record), when at least TOPUP_MIN. Its comment: the fresh description
    sentences the posted parts don't already have (none: it needs one)."""
    eid = entry_id(key, part)
    if key in dropped or eid in dropped:
        return None
    g_min = (gross.get(key, 0) if gross is not None else int((f or {}).get("minutes") or 0))
    left = int(g_min) - int(posted) - _other_minutes(key, groups, info)
    if left < TOPUP_MIN:
        return None
    wins = _windows(day, key, info, cfg)
    at = end
    if end is not None:
        after = [max(s, end) for s, e in wins if e > end]
        at = min(after) if after else end
    start = common.hhmm(at.astimezone()) if at else ((f or {}).get("start") or "10:30")
    done = set()
    for o in olds:
        done.update(_sentences((o or {}).get("comment")))
    new = [x for x in _sentences((f or {}).get("comment")) if x not in done]
    comment = " ".join(dict.fromkeys(new))[:MAX_COMMENT]
    e = {"issue_key": key, "part": part, "minutes": min(left, MAX_MINUTES), "start": start, "comment": comment}
    ed = edits.get(eid) or {}
    for fld, val in ed.items():
        e[_EDIT_FIELDS[fld]] = val
    if "comment" not in ed and (not comment or (f or {}).get("needs_comment")):
        e["needs_comment"] = True
    if ed:
        e["edited"] = sorted(ed)
    return e


def _windows(day, key, info, cfg):
    """The day's windows of `key`'s time: its allocated intervals and its `time:` lines with a start."""
    wins = []
    for a, b in (info.get("windows") or {}).get(key) or []:
        s, e = common.parse_ts(a), common.parse_ts(b)
        if s and e and e > s:
            wins.append((s, e))
    for r in info.get("rows") or []:
        if r.get("manual") and r.get("start_known", True) is not False and common.ticket_key(r.get("ticket")) == key:
            s = _when(day, r.get("start"), cfg)
            if s:
                wins.append((s, s + _dt.timedelta(minutes=int(r.get("minutes") or 0))))
    return sorted(wins)


def _other_minutes(key, groups, info):
    """Minutes of your own worklogs on `key` in the evening facts that are none of Chitragupta's posts (a ledger
    record of the same start, to the minute, and the same time)."""
    recs = []
    for (k, _p), g in groups.items():
        if k == key:
            recs += [(common.parse_ts(r.get("started")), _rec_minutes(r)) for r in g.get("recs") or []]
    used, other = set(), 0
    for w in info.get("jira_worklogs") or []:
        if common.ticket_key(w.get("ticket")) != key:
            continue
        at, m = common.parse_ts(w.get("started")), int(w.get("minutes") or 0)
        hit = next((i for i, (s, rm) in enumerate(recs) if i not in used and s and at and
                    abs((s - at).total_seconds()) < 60 and rm == m), None)
        if hit is None:
            other += m
        else:
            used.add(hit)
    return other


def _cap(out, frozen, gross, fresh_by, groups, day, notes, busy=(), info=None, cfg=None):
    """The day's postable plus posted minutes never exceed what the rules measure now: when a posted ticket holds more
    in Jira than its fresh gross minutes, the rules gave that time to other tickets, so the surplus comes off the
    postable entries, largest first (a time you set yourself too: it may predate the move; your edit comes back when
    the surplus goes). An entry cut this way starts at its first minute outside the windows already in Jira (`busy`),
    else right after the posted window its start falls in, unless you set its start."""
    pool = [e for e in out if not frozen_entry(day, e, groups)]
    cut = []
    for key in sorted(frozen):
        have = gross.get(key, 0) if gross is not None else int((fresh_by.get(key) or {}).get("minutes") or 0)
        need = int(frozen[key]) - int(have)
        taken = []
        while need > 0:
            live = [e for e in pool if e["minutes"] > 0]
            if not live:
                break
            e = min(live, key=lambda x: (-x["minutes"], entry_id(x)))
            t = min(e["minutes"], need)
            e["minutes"] -= t
            need -= t
            taken.append("%s of %s" % (T.jira_dur(t), entry_id(e)))
            cut.append(e)
        if taken:
            notes.append("%s: %s is in Jira, but the rules now give it %s; that time is not offered again on another "
                         "ticket (held back: %s). If it belongs to another ticket, change the worklog in Jira "
                         "yourself" % (key, T.jira_dur(int(frozen[key])), T.jira_dur(int(have)) if have else "none",
                                       ", ".join(taken)))
    out[:] = [e for e in out if e["minutes"] > 0 or frozen_entry(day, e, groups)]
    taken_in = _merge_wins(busy)
    for e in cut:
        if e["minutes"] <= 0 or "start" in (e.get("edited") or []):
            continue
        at = None
        for s, z in _windows(day, e["issue_key"], info or {}, cfg or {}):
            t = s
            for bs, bz in taken_in:
                if bs <= t < bz:
                    t = bz
            if t < z:
                at = t
                break
        if at is None:  # every window of its own is already in Jira: right after the posted window it starts in
            t = _when(day, e.get("start"), cfg or {})
            at = next((bz for bs, bz in taken_in if t and bs <= t < bz), None)
        if at is not None:
            e["start"] = common.hhmm(at.astimezone())


def _merge_wins(wins):
    out = []
    for a, b in sorted(w for w in wins if w[1] > w[0]):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def edit(day, key, cfg, time_spent=None, start=None, comment=None, drop=False, restore=False):
    """Change one entry of the saved draft (its hash and the draft's change with it). `key`: KEY, or KEY#2 for a
    follow-up entry. `restore` undoes your drop and edits of that entry: it comes back as the worklog measures it.
    -> the draft."""
    from . import jiraworklog
    d = load(day)
    if not d:
        raise DraftError("no draft for %s yet: show it first (/cg:worklog %s)" % (day, day))
    k, part = parse_entry_id(key)
    if not k:
        raise DraftError("%r is not an entry (use the ticket key, or KEY#2 for a follow-up entry)" % key)
    eid = entry_id(k, part)
    g = ledger_groups(day).get((k, part)) or {}
    if g.get("state") == "posted":
        raise DraftError("%s on %s is already in Jira (worklog %s); change it in Jira" % (
            eid, day, g.get("worklog_id") or "?"))
    if restore:
        if drop or time_spent is not None or start is not None or comment is not None:
            raise DraftError("--restore undoes your changes of an entry: use it on its own")
        if g.get("state") == "unresolved" and eid not in (d.get("dropped") or []):
            # it may be in Jira: it stays exactly as it was sent (only its comment can change)
            raise DraftError("%s on %s may already be in Jira (its last post's outcome is %s): its time and start stay "
                             "as they were sent; change its comment with --comment" % (eid, day, g.get("status")))
        eds = d.get("edits") or {}
        edited = any(entry_id(x) == eid and x.get("edited") for x in d["entries"])
        if eid not in (d.get("dropped") or []) and eid not in eds and not edited:
            raise DraftError("%s on %s has no edit or drop to undo" % (eid, day))
        d["dropped"] = [x for x in d.get("dropped") or [] if x != eid]
        eds.pop(eid, None)
        d["edits"] = eds
        for x in d["entries"]:
            if entry_id(x) == eid:
                x.pop("edited", None)
        save(d)
        return ensure(day, cfg, rebuild=True)
    e = next((x for x in d["entries"] if entry_id(x) == eid), None)
    if not e:
        raise DraftError("%s has no entry for %s" % (day, key))
    if g.get("state") == "unresolved" and not drop and (time_spent is not None or start is not None):
        # the post may have reached Jira (a crash or timeout mid-post): the duplicate check matches on start and time,
        # so changing either could post the same work twice; the lock is per ticket and part, so a comment edit
        # (a new hash) keeps it
        raise DraftError("%s on %s may already be in Jira (its last post's outcome is %s): check the issue's worklogs; "
                         "post it unchanged (an existing one is found and skipped), change only its comment, or drop "
                         "it with --drop" % (eid, day, g.get("status")))
    before = set(e.get("edited") or [])
    changed = set()
    if drop:
        d["entries"] = [x for x in d["entries"] if x is not e]
        d.setdefault("dropped", []).append(eid)
        return save(d)
    if time_spent is not None:
        m = parse_minutes(time_spent)
        if m is None or not 0 < m <= MAX_MINUTES:
            raise DraftError("time %r: use Jira's form, e.g. 1h 30m, 2h or 45m (at most 16h)" % time_spent)
        e["minutes"] = m
        changed.add("time")
    if start is not None:
        if not HHMM.match(str(start)):
            raise DraftError("start %r: use HH:MM" % start)
        e["start"] = start
        changed.add("start")
    if comment is not None:
        lines = [ln.strip() for ln in str(comment).replace("\r", "").split("\n") if ln.strip()]
        if not lines:
            raise DraftError("the comment is empty")
        for ln in lines:
            why = jiraworklog.line_ok(ln, k)
            if why:
                raise DraftError("comment line %r: %s (worklog comments are plain sentences)" % (ln[:60], why))
            if ln == jiraworklog.ADD_DESCRIPTION:
                raise DraftError("write what you did instead of the placeholder")
        text = "\n".join(lines)
        if len(text) > MAX_COMMENT:
            raise DraftError("the comment is over %d characters" % MAX_COMMENT)
        e["comment"] = text
        e.pop("needs_comment", None)
        changed.add("comment")
    e["edited"] = sorted(before | changed)
    eds = d.setdefault("edits", {}).setdefault(eid, {})
    for f in (before - changed) & set(_EDIT_FIELDS):  # an earlier edit stays as you gave it (_cap may cut the entry)
        eds.setdefault(f, e[_EDIT_FIELDS[f]])
    for f in changed:
        eds[f] = e[_EDIT_FIELDS[f]]
    return save(d)


# --------------------------------------------------------------------------- ledger

def ledger_path():
    return common.hp("data", "jira", "worklog-posted.json")


def load_ledger():
    led = common.read_json(ledger_path(), {}) or {}
    return led.get("entries") if isinstance(led.get("entries"), dict) else {}


def _ledger_put(entry_hash_, rec):
    led = common.read_json(ledger_path(), {}) or {}
    if not isinstance(led.get("entries"), dict):
        led["entries"] = {}
    ents = led["entries"]
    old = ents.get(entry_hash_) or {}
    if old.get("status") in ("posted", "skipped-duplicate") and rec.get("status") not in ("posted", "skipped-duplicate"):
        return  # a known worklog id is never overwritten by a later failure
    ents[entry_hash_] = dict(rec, at=common.now_iso())
    common.write_json(ledger_path(), led)


# --------------------------------------------------------------------------- review table

def table(drafts, cfg):
    led = load_ledger()
    out = []
    for d in drafts:
        groups = ledger_groups(d["day"], led)
        out.append("Jira worklog draft · %s · from the %s · draft %s" % (d["day"], d.get("source") or "worklog", d["hash"]))
        if d.get("blocked"):
            out.append("  Nothing can be measured for Jira yet: %s." % d["blocked"])
        if d.get("estimate_note"):
            out.append("  %s." % d["estimate_note"])
        if not d["entries"]:
            out.append("  (no entries)")
        for i, e in enumerate(d["entries"], 1):
            g = groups.get((e["issue_key"], _part(e))) or {}
            st = "not-sent" if g.get("state") == "not-sent" else g.get("status")
            tag = {"posted": "in Jira", "skipped-duplicate": "already in Jira", "pending": "outcome unknown",
                   "unknown": "outcome unknown", "failed": "not posted (failed)",
                   "not-sent": "not posted (nothing sent)"}.get(st, "to post")
            if e.get("needs_comment") and g.get("state") != "posted":
                tag = (tag + ", add a description first") if g.get("state") == "unresolved" else "add a description first"
            if _part(e) > 1:
                tag += ", follow-up entry"
            if e.get("edited"):
                tag += ", edited: " + ", ".join(e["edited"])
            out.append("  %d. %s · %s · %s  [%s] (entry %s)" % (i, entry_id(e), e["start"], e["time_spent"], tag,
                                                                 e["hash"]))
            if e.get("needs_comment") and g.get("state") != "posted":
                out.append("       Add a description: /cg:worklog edit %s %s --comment \"<what you did>\"" % (
                    d["day"], entry_id(e)))
            for ln in e["comment"].split("\n") if e["comment"] else []:
                out.append("       %s" % ln)
        if d.get("dropped"):
            out.append("  dropped: %s" % ", ".join(d["dropped"]))
        if d.get("lines_held_back"):
            out.append("  %d description line(s) left out (paths, SQL, identifiers, masked values or other tickets)"
                       % d["lines_held_back"])
        for h in d.get("held") or []:
            out.append("  not in Jira (%s): %s%s - %s" % (h.get("state"), (h["ticket"] + " ") if h.get("ticket") else "",
                                                        T.jira_dur(int(h.get("minutes") or 0)), h.get("reason")))
        for n in d.get("kept_edits") or []:
            out.append("  %s" % n)
        for n in d.get("posted_notes") or []:
            out.append("  %s" % n)
        out.append("")
    h = range_hash(drafts)
    if len(drafts) == 1:
        cmd = "/cg:worklog-post %s %s" % (drafts[0]["day"], h)
    else:
        cmd = "/cg:worklog-post --from %s --to %s %s" % (drafts[0]["day"], drafts[-1]["day"], h)
    st = state(cfg)
    if st == "on":
        out.append("To add exactly these entries to Jira, type it yourself: %s" % cmd)
        if any(e.get("needs_comment") for d in drafts for e in d["entries"]):
            out.append("An entry marked \"add a description first\" is not posted until you give it a comment.")
    else:
        out.append("Posting is not available: %s. (The command would be: %s)" % (OFF[st], cmd))
    out.append("Times are approximate (from Claude Code activity); edit an entry before posting if it is wrong.")
    return "\n".join(out)


# --------------------------------------------------------------------------- Jira

def parse_existing(val, cfg=None):
    """jira_get_worklog's answer -> [{"id", "started" (aware datetime), "seconds", "mine"}]; mine: True / False /
    None (no author to compare with your confirmed Jira accounts)."""
    from . import profile
    pol = profile.Policy(cfg if cfg is not None else common.load_config())
    val = mcpjobs.unwrap(val)
    rows = val.get("worklogs") if isinstance(val, dict) else val
    out = []
    for w in rows if isinstance(rows, list) else []:
        if not isinstance(w, dict):
            continue
        secs = w.get("time_spent_seconds", w.get("timeSpentSeconds"))
        if not isinstance(secs, int) or isinstance(secs, bool):
            m = parse_minutes(w.get("time_spent") or w.get("timeSpent"))
            secs = m * 60 if m is not None else None
        author = w.get("author") if isinstance(w.get("author"), dict) else None
        out.append({"id": str(w.get("id") or ""), "started": common.parse_ts(w.get("started")), "seconds": secs,
                    "mine": pol.person_mine(author) if author else None})
    return out


def duplicate_of(e, existing):
    """The id of an existing worklog of yours (or of an unknown author: a duplicate is never risked) with the same
    start (to the minute) and the same time spent, else None. A colleague's worklog is never your duplicate."""
    at = common.parse_ts(e["started"])
    for w in existing or []:
        if w.get("mine") is False:
            continue
        if w["started"] and at and abs((w["started"] - at).total_seconds()) < 60 and w["seconds"] == e["minutes"] * 60:
            return w["id"] or "?"
    return None


def read_existing(keys, cfg, health):
    """One read-only job: jira_get_worklog for each issue. -> {issue_key: [worklogs]}; an issue missing from the
    answer could not be read."""
    srv = mcpjobs.server_name(cfg, "jira")
    task = ("Call jira_get_worklog once for each of these issue keys, each time with only the issue_key argument: %s. "
            "Results may be saved to files: that is expected, do not retry or read them. Then return {\"done\": true}."
            % ", ".join(keys))
    res = mcpjobs.run("jira-worklog-check", {srv: [READ_TOOL]}, [mcpjobs.mcp_tool(srv, READ_TOOL)],
                      mcpjobs._writes(srv, cfg), task, DONE_SCHEMA, cfg, health, max_turns=len(keys) + 2)
    out = {}
    for inp, val in mcpjobs.tool_results(res, READ_TOOL):
        k = common.ticket_key((inp or {}).get("issue_key"))
        if k in keys:
            out[k] = parse_existing(val, cfg)
    return out


def post_one(e, cfg, health):
    """One job, one jira_add_worklog of exactly this entry. -> (status "posted" | "failed" | "unknown" | "not-sent",
    worklog id, why). unknown: the job ended without Jira's answer after it may have sent the call (a timeout, a lost
    response): the entry stays unresolved, and the next post reads the issue's worklogs before trying again.
    not-sent: refused before any call could reach Jira (offline, signed out, over budget, no jira_add_worklog call, or
    Chitragupta's own guard refused it). failed: Jira answered with an error."""
    srv = mcpjobs.server_name(cfg, "jira")
    job = "p_" + uuid.uuid4().hex[:16]
    pin = common.wl("cache", "jira-post", job + ".pin.json")
    args = {k: e[k] for k in ("issue_key", "time_spent", "started", "comment")}
    common.write_json(pin, {"job": job, "server": srv, "args": args, "entry": e["hash"], "at": common.now_iso(),
                            "deadline_epoch": time.time() + PIN_TTL_S})
    tool = mcpjobs.mcp_tool(srv, POST_TOOL)
    task = ("Call jira_add_worklog exactly once with exactly these arguments (JSON, every value character for "
            "character): %s. Then return {\"done\": true}." % json.dumps(args, ensure_ascii=False))
    try:
        res = mcpjobs.run("jira-worklog-post", {srv: [POST_TOOL]}, [tool],
                          [w for w in mcpjobs._writes(srv, cfg) if w != tool], task, DONE_SCHEMA, cfg, health,
                          max_turns=3, post_pin=pin)
    except mcpjobs.JobError as ex:
        if getattr(ex, "skip", False) and not getattr(ex, "calls", 0):
            return "not-sent", "", str(ex)[:200]  # offline, signed out or over budget: refused before any call
        return "unknown", "", ("no answer from Jira (%s): it may have been added; the next post checks the issue's "
                               "worklogs first" % str(ex)[:160])
    calls = [c for c in res["calls"] if c.get("name") == tool]
    ok = [c for c in calls if not c.get("is_error") and c.get("result") is not None]
    if not ok:
        if calls and all(c.get("result") is None and not c.get("is_error") for c in calls):
            return "unknown", "", "the call was sent but its answer was lost: it may have been added"
        why = str(calls[-1].get("result")) if calls else (res.get("result") or "no jira_add_worklog call")
        adds = [c for c in res["calls"] if str(c.get("name") or "").split("__")[-1] == POST_TOOL]
        if all(c.get("is_error") and "Chitragupta safety guard" in str(c.get("result")) for c in adds):
            return "not-sent", "", why[:200]  # no jira_add_worklog call, or each one stopped by the guard before it left
        return "failed", "", why[:200]
    val = mcpjobs.unwrap(ok[0]["result"])
    wl = val.get("worklog") if isinstance(val, dict) and isinstance(val.get("worklog"), dict) else val
    wid = str(wl.get("id") or "") if isinstance(wl, dict) else ""
    if not wid:
        m = re.search(r'"id"\s*:\s*"?(\d+)', str(ok[0]["result"]))
        wid = m.group(1) if m else ""
    return "posted", wid, ""


def post(args, gate=None, wait_s=60):
    """`cli worklog post`: args {"from", "to", "hash"} exactly as typed (safety.approval.parse_post_args).
    -> {"ok", "error", "results": [{day, issue_key, entry, time_spent, started, status, worklog_id, why}]}.
    status: posted | skipped-already-posted (ledger) | skipped-duplicate (already in Jira) | needs-description (no
    comment yet: nothing sent) | unknown (sent, Jira's answer lost: unresolved) | failed (its `why` starts "not sent"
    when nothing reached Jira). More than MAX_POSTS entries to post: refused before any job."""
    from . import jiraworklog
    from .safety import approval
    cfg = common.load_config()
    st = state(cfg)
    if st != "on":
        return {"ok": False, "error": OFF[st], "results": []}
    if gate is None:  # the Bash tool's session id (Claude Code sets it): only this session's approval counts
        sid = os.environ.get(approval.SESSION_ENV) or ""

        def gate(a):
            return approval.consume(a, session_id=sid)
    why, _ = gate(args)
    if why:
        return {"ok": False, "error": why, "results": []}
    try:
        days = days_of(args["from"], args["to"], cfg)
    except DraftError as ex:
        return {"ok": False, "error": str(ex), "results": []}
    from . import worklogattr
    drafts = []
    for day in days:
        d = load(day)
        if not d:
            return {"ok": False, "error": "no draft for %s: review it with /cg:worklog first" % day, "results": []}
        drafts.append(d)
    if worklogattr.measured(cfg):  # the rules apply at post time too: a stale draft is brought in line first
        drafts = ensure_range(days, cfg)
    now_h = range_hash(drafts)
    if now_h != args["hash"]:
        return {"ok": False, "error": "the draft changed since you reviewed it (its hash is now %s, you typed %s): show "
                                      "it again with /cg:worklog and review it before posting" % (now_h, args["hash"]),
                "results": []}

    def go(a):
        groups = {d["day"]: ledger_groups(d["day"]) for d in drafts}
        results, todo = [], []
        for d in drafts:
            for e in d["entries"]:
                r = {"day": d["day"], "issue_key": e["issue_key"], "entry": entry_id(e), "time_spent": e["time_spent"],
                     "started": e["started"], "hash": e["hash"], "worklog_id": "", "why": ""}
                g = groups[d["day"]].get((e["issue_key"], _part(e))) or {}
                if g.get("state") == "posted":  # this ticket's part is in Jira, whatever its hash now
                    r.update(status="skipped-already-posted", worklog_id=g.get("worklog_id") or "")
                elif e.get("needs_comment") or not str(e.get("comment") or "").strip() or \
                        e.get("comment") == jiraworklog.ADD_DESCRIPTION:
                    r.update(status="needs-description",
                             why="add a description first: /cg:worklog edit %s %s --comment \"...\"" % (
                                 d["day"], entry_id(e)))
                else:
                    todo.append((r, e, d["day"]))
                results.append(r)
        if not todo:
            return {"ok": all(r["status"] != "needs-description" for r in results), "error": "", "results": results}
        if len(todo) > MAX_POSTS:
            return {"ok": False, "results": [], "error": "this command would post %d entries and one command posts at "
                                                         "most %d: review fewer days with /cg:worklog --from <day> --to "
                                                         "<day> and type the command it shows" % (len(todo), MAX_POSTS)}
        keys = sorted({e["issue_key"] for _, e, _ in todo})
        try:
            existing = read_existing(keys, cfg, a.health)
        except mcpjobs.JobError as ex:
            existing, err = {}, "could not read the existing worklogs: %s" % str(ex)[:160]
        else:
            err = "could not read the existing worklogs of this issue"
        for r, e, day in todo:
            g = groups[day].get((e["issue_key"], _part(e))) or {}
            unresolved = g.get("state") == "unresolved"
            if e["issue_key"] not in existing:  # unchecked for duplicates: never posted blind
                if unresolved and g.get("status") in ("pending", "unknown"):
                    r.update(status="unknown", why=err)
                else:
                    r.update(status="failed", why="not sent: %s; nothing reached Jira, type the command again later" % err)
                continue
            dup = duplicate_of(e, existing[e["issue_key"]])
            base = {"day": day, "issue_key": e["issue_key"], "time_spent": e["time_spent"], "started": e["started"]}
            if _part(e) > 1:
                base["part"] = _part(e)
            if dup:
                r.update(status="skipped-duplicate", worklog_id=dup)
                _ledger_put(e["hash"], dict(base, status="skipped-duplicate", worklog_id=dup))
                continue
            _ledger_put(e["hash"], dict(base, status="pending"))
            status, wid, why = post_one(e, cfg, a.health)
            rec = dict(base, status=status, worklog_id=wid, why=why)
            if status == "not-sent":
                why = "not sent: %s; nothing reached Jira, type the command again later" % why
                rec.update(status="failed", why=why)
                status = "failed"
                if not unresolved:  # an earlier try that may be in Jira keeps this entry locked
                    rec["sent"] = False
            r.update(status=status, worklog_id=wid, why=why)
            _ledger_put(e["hash"], rec)
        a.health.setdefault("jira_worklog", {})["last_post"] = {
            "at": common.now_iso(), "days": days, "posted": sum(1 for r in results if r["status"] == "posted"),
            "failed": sum(1 for r in results if r["status"] in ("failed", "unknown"))}
        return {"ok": all(r["status"] not in ("failed", "unknown", "needs-description") for r in results), "error": "",
                "results": results}

    res = jiraworklog._locked(wait_s, go)
    if res.get("skipped"):
        return {"ok": False, "error": res["skipped"], "results": []}
    return res


def report(res):
    if res.get("error"):
        return "Not posted: %s." % res["error"]
    lines = []
    words = {"posted": "posted", "skipped-already-posted": "skipped (posted before)",
             "skipped-duplicate": "skipped (already in Jira)", "needs-description": "not posted (add a description)",
             "unknown": "OUTCOME UNKNOWN (retype the command: Jira is checked first)", "failed": "FAILED"}
    for r in res.get("results") or []:
        lines.append("%s %s %s %s: %s%s%s" % (r["day"], r.get("entry") or r["issue_key"], r["started"][11:16],
                                             r["time_spent"],
                                             words.get(r["status"], r["status"]),
                                             " (worklog %s)" % r["worklog_id"] if r.get("worklog_id") else "",
                                             " - %s" % r["why"] if r.get("why") else ""))
    return "\n".join(lines) or "Nothing to post."
