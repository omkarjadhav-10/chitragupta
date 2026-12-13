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
POST_BUDGET_S = 8 * 60  # one typed command starts no job after this (the skill waits 10 minutes for its report)
_clock = time.monotonic  # the post's time budget; tests move it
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
    """Recompute every hash from the content (never trusted from the file). The entries' order is the first parts in
    their order, then the follow-up entries in theirs (the order a saved draft reads back in: see save)."""
    cfg = {"day_starts_at": common.load_config().get("day_starts_at")} if d.get("entries") else {}
    ents = list(d.get("entries") or [])
    d["entries"] = [e for e in ents if _part(e) <= 1] + [e for e in ents if _part(e) > 1]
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
    """{"source", "rows", "held", "attributed", "mode", "why"} for `day` (see source_rows). With attribution also
    "gross" (each ticket's minutes before your Jira time is taken off), "windows" (each ticket's allocated windows),
    "kept_out" (the windows of pending and held time), "jira_worklogs" (your worklogs in the evening facts) and
    "jira_now" (_jira_now): what reconcile measures posted entries against. `pv`: a preview already built for this
    day (jiraworklog.preview_view)."""
    from . import jiraworklog
    from . import worklogattr
    m, why = worklogattr.mode(cfg)
    if m != "off":
        pv = pv or jiraworklog.preview(day)
        att = pv.get("attribution") or {}
        wins, kept_out = {}, []
        for r in att.get("intervals") or []:
            k = common.ticket_key(r.get("ticket"))
            if k and r.get("state") == "allocated":
                wins.setdefault(k, []).append((r.get("start"), r.get("end")))
            elif r.get("state") in ("pending", "held"):
                kept_out.append((r.get("start"), r.get("end")))
        gross = None
        if isinstance(pv.get("gross"), dict):
            gross = {}
            for t, v in pv["gross"].items():
                k = common.ticket_key(t)
                if k:
                    gross[k] = gross.get(k, 0) + int(v or 0)
        rec = jiraworklog.evening_cache(day) if pv.get("facts") else {}
        return {"source": "attributed worklog", "rows": _rows_of(pv), "attributed": True, "mode": m, "why": why,
                "held": list(att.get("held") or []), "gross": gross, "windows": wins, "kept_out": kept_out,
                "manual_windows": pv.get("manual_windows"),
                "jira_worklogs": [w for w in ((rec.get("facts") or {}).get("worklogs") or []) if isinstance(w, dict)],
                "jira_now": _jira_now(rec, cfg)}
    source, rows = _legacy_rows(day, pv)
    return {"source": source, "rows": rows, "held": [], "attributed": False, "mode": m, "why": why}


def _jira_now(rec, cfg):
    """When the evening facts (`rec`: jiraworklog.evening_cache) were read, and the worklogs their raw Jira answer
    holds, with Jira's worklog ids: {"fetched": aware datetime or None, "issues": {key: {"rows": [{"id", "started",
    "minutes", "mine"}], "complete"}}}. An issue whose answer has no worklog list is left out (an older record keeps
    no raw answer: none); `complete`: the list is whole (Jira's `total` is given and no more than it) and every row
    has a time."""
    rec = rec if isinstance(rec, dict) else {}
    raw = rec.get("raw") if isinstance(rec.get("raw"), dict) else {}
    issues = {}
    for iss in raw.get("issues") or []:
        wl = iss.get("worklog") if isinstance(iss, dict) else None
        k = common.ticket_key(iss.get("key")) if isinstance(wl, dict) else None
        if not k or not isinstance(wl.get("worklogs"), list):
            continue
        got = parse_existing({"worklogs": wl["worklogs"]}, cfg)
        rows = [dict(w, minutes=int(round(w["seconds"] / 60))) for w in got if isinstance(w["seconds"], int)]
        total = wl.get("total")
        # The evening facts keep their own rule, unchanged: a `total` Jira gave and no more rows than it. The
        # pre-flight's stricter page check is deliberately not applied here - it decides whether a *write* is
        # safe, while this only decides whether reconciliation may conclude a posted worklog is gone, and a row
        # this file cannot compare (a zero length, say) must not turn that into "the facts can't say".
        issues[k] = {"rows": rows, "complete": len(rows) == len(wl["worklogs"]) and isinstance(total, int) and
                     not isinstance(total, bool) and total <= len(wl["worklogs"])}
    return {"fetched": common.parse_ts(rec.get("fetched_at")), "issues": issues}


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
    """The saved draft of `day` (its follow-up entries merged back after the first parts), or None."""
    d = common.read_json(draft_path(day), None)
    if not isinstance(d, dict) or d.get("day") != day or not isinstance(d.get("entries"), list):
        return None
    fu = d.pop("follow_ups", None)
    if isinstance(fu, list):
        d["entries"] = d["entries"] + [e for e in fu if isinstance(e, dict)]
    try:
        return rehash(d)
    except (KeyError, TypeError, ValueError):
        return None


def _on_disk(d):
    """The draft as it is written: `entries` holds the first parts only, exactly as older versions read them; the
    follow-up entries (part 2 and up) are apart in `follow_ups`, which older versions don't read. An older version
    keys a draft's entries by ticket, so a follow-up among them would replace the posted first part and be posted as
    the ticket's whole day again; this way it sees the posted entry, and a save of its own only drops `follow_ups`
    (this version builds them again from the ledger)."""
    x = dict(d, entries=[e for e in d.get("entries") or [] if _part(e) <= 1])
    x.pop("follow_ups", None)
    fu = [e for e in d.get("entries") or [] if _part(e) > 1]
    if fu:
        x["follow_ups"] = fu
    return x


def save(d):
    common.write_json(draft_path(d["day"]), _on_disk(rehash(d)))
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
        if any(new.get(k) != old.get(k) for k in keep) or _basis(new) != _basis(old):
            return save(new)  # only what was kept out (or what a post would record) changed: the same hash
        return old
    if old:
        common.write_json(common.hp("data", "jira", "worklog-drafts", day + ".prev.json"), _on_disk(old))
    return save(new)


def _basis(d):
    return [(entry_id(e), [e.get(f) for f in BASIS]) for e in d.get("entries") or []]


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
# What a postable entry stands for, kept on the draft entry (never hashed) and recorded with its post (optional
# ledger fields; records without them read as before): `measured` the rules' own minutes for it (before your edits,
# after _cap), `windows` its ticket's time then ([[start, end]]: allocated windows and `time:` lines with a start),
# `kept_out` the windows of the day's pending and held time then (only when you raised it above `measured`).
BASIS = ("measured", "windows", "kept_out")
FACTS_LAG = _dt.timedelta(minutes=5)  # evening facts this much after a post may say it is gone from Jira
_EDIT_FIELDS = {"time": "minutes", "start": "start", "comment": "comment"}
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def _receipt_id(value):
    if type(value) not in (int, str) or not re.fullmatch(r"[0-9]{1,32}", str(value)):
        return ""
    return str(int(value)) if int(value) > 0 else ""


def _confirmed(rec):
    return (rec.get("status") in POSTED and bool(_receipt_id(rec.get("worklog_id")))) or (
        rec.get("status") == "skipped-duplicate" and rec.get("worklog_id") == "?")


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
        posted = [r for r in recs if _confirmed(r)]
        unres = [r for r in recs if r.get("status") in FROZEN and not _confirmed(r) and _sent(r)]
        if posted:
            ids_, mins = set(), 0
            for r in posted:
                w = _receipt_id(r.get("worklog_id")) or "?"
                if w and w in ids_:
                    continue
                ids_.add(w)
                mins += _rec_minutes(r)
            last = posted[-1]
            out[gk] = {"state": "posted", "status": last.get("status"), "minutes": mins, "started": last.get("started"),
                       "last_minutes": _rec_minutes(last), "worklog_id": _receipt_id(last.get("worklog_id")) or "?",
                       "recs": posted + unres}
        elif unres:
            last = unres[-1]
            out[gk] = {"state": "unresolved", "status": "unknown" if last.get("status") == "posted" else last.get("status"), "started": last.get("started"),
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

    With Jira-aware attribution (`info` from source_info: the tickets' gross minutes and windows, the time kept out of
    Jira, and your worklogs in the evening facts), what a posted ticket's entries stand for is read from the ledger
    (_posted), and the rules deciding the day again are measured against that, never against an edited figure:
    - time on it beyond what its posts cover becomes a follow-up entry (part 2, 3 …: _follow_up);
    - time its posts hold that the rules now give another ticket is never offered again there (_cap), and
      `posted_notes` says so; time that left it for no other ticket is only noted;
    - each postable entry keeps what a post of it would stand for (BASIS), and the post records it.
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
    out, notes, kept = [], [], []
    held = {h.get("ticket"): h for h in fresh.get("held") or [] if h.get("ticket")}

    def is_frozen(k, p):
        return (groups.get((k, p)) or {}).get("state") in ("posted", "unresolved")

    order = []
    for k in list(fresh_by) + [e["issue_key"] for e in old_entries] + sorted(k for k, p in groups if is_frozen(k, p)):
        if k not in order:
            order.append(k)
    posts = {}
    for key in order:
        parts = sorted(p for k, p in groups if k == key and is_frozen(k, p))
        if parts:
            posts[key] = _posted(key, parts, groups, old_by, info, day, cfg)
    windows, destinations = _allocation(day, info, cfg, posts)
    covered = _merge_wins([w for pk in posts.values() for w in pk["blocks"] + (pk["windows"] or [])])
    for key in order:
        f = fresh_by.get(key)
        pk = posts.get(key)
        if pk:
            for p in pk["parts"]:
                g, o = groups[(key, p)], old_by.get(entry_id(key, p))
                if o:
                    out.append(dict(o))
                elif entry_id(key, p) not in dropped and g.get("started") and g.get("last_minutes"):
                    out.append(_from_ledger(key, p, g))  # not in the saved draft: as the ledger has it
            if attributed and pk["sized"]:
                t = _follow_up(day, key, max(pk["parts"]) + 1, f, pk, [old_by.get(entry_id(key, p)) for p in pk["parts"]],
                               gross, windows, edits, dropped, covered)
                if t:
                    out.append(t)
            elif f and f["minutes"] > pk["posted"]:
                notes.append("%s: %s more than its entry in Jira. With Jira-aware attribution off, Chitragupta posts one "
                             "entry per ticket a day: add the rest in Jira yourself" % (
                                 key, T.jira_dur(f["minutes"] - pk["posted"])))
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
        if attributed:
            e["_rules"] = f["minutes"]
        for fld, val in ed.items():
            e[_EDIT_FIELDS[fld]] = val
        if f.get("needs_comment") and "comment" not in ed:
            e["needs_comment"] = True
        if ed:
            e["edited"] = sorted(ed)
        out.append(e)
    if attributed and posts:
        _cap(out, posts, gross, fresh_by, groups, day, notes, windows, destinations, cfg, covered)
    for e in out:
        r = e.pop("_rules", None)
        if r is not None:
            _set_basis(e, r, info, windows)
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
    original comment is retained in newer ledger attempts for audit; a restored draft requires review."""
    e = {"issue_key": key, "minutes": int(g["last_minutes"]),
         "start": common.hhmm(common.parse_ts(g["started"]).astimezone()), "comment": ""}
    if part > 1:
        e["part"] = part
    if g.get("state") != "posted":
        e["needs_comment"] = True
    return e


def _rec_basis(g, field):
    """`field` of a ledger group's latest record that has it (among its posted records when it has any), else None."""
    recs = g.get("recs") or []
    for r in reversed([r for r in recs if _confirmed(r)] or recs):
        if r.get(field) is not None:
            return r[field]
    return None


def _wins_of(val):
    """Recorded windows [[start, end], …] -> merged [(start, end)]; None when not recorded or unreadable."""
    if not isinstance(val, list):
        return None
    out = []
    for w in val:
        ok = isinstance(w, (list, tuple)) and len(w) == 2 and all(isinstance(x, str) for x in w)
        s, z = (common.parse_ts(w[0]), common.parse_ts(w[1])) if ok else (None, None)
        if not s or not z:
            return None
        out.append((s, z))
    return _merge_wins(out)


def _iso_wins(pairs):
    out = []
    for a, b in pairs or []:
        s, z = common.parse_ts(a), common.parse_ts(b)
        if s and z and z > s:
            out.append((s, z))
    return _merge_wins(out)


def _wins_json(wins):
    return [[s.isoformat(timespec="seconds"), z.isoformat(timespec="seconds")] for s, z in wins]


def _mins(wins):
    return int(round(sum((z - s).total_seconds() for s, z in wins) / 60))


def _first_free(wins, covered):
    """The first minute of `wins` (sorted) outside `covered` (merged), else None."""
    for s, z in wins:
        t = s
        for bs, bz in covered:
            if bs <= t < bz:
                t = bz
        if t < z:
            return t
    return None


def _posted(key, parts, groups, old_by, info, day, cfg):
    """What `key`'s entries in Jira (or that may be) stand for: the model behind _follow_up and _cap. Per part, from
    the ledger: P its minutes there (as sent: each posted worklog once; an unresolved part its largest try), M the
    rules' own minutes for it when it was posted (`measured`: your edit left out; a record without it: P), J its
    worklogs' minutes as the latest evening facts read them (_in_jira; when they can't say: P), W the windows of
    time it stood for (`windows`; a record without them: unknown).
    -> {"parts", "posted": ΣP, "covers": Σmax(P, M, J), the time its posts cover (a follow-up is the ticket's time
    beyond it), "rules": Σmin(P, M, J), the rules' time it holds in Jira (a surplus is measured from it), "raised":
    Σmax(0, min(P, J) - M), your raise still in Jira, "jira": ΣJ, "windows": merged W (None when a part's are
    unknown), "startless": the part of `rules` no window holds (`time:` lines without a start), "kept_out": the
    windows of time kept out of Jira when a raised part was posted, "blocks": each worklog's (start, end) in Jira,
    "end": the latest end, "sized": every part's size is known, "other": your own other worklogs on it that day}."""
    now = _in_jira(key, groups, info, day, cfg)
    pk = {"parts": parts, "posted": 0, "covers": 0, "rules": 0, "raised": 0, "jira": 0, "windows": [], "kept_out": [],
          "blocks": [], "end": None, "sized": True, "startless": 0, "other": now["other"]}
    for p in parts:
        g, o = groups[(key, p)], old_by.get(entry_id(key, p))
        P = max(g["minutes"], int((o or {}).get("minutes") or 0))
        m = _rec_basis(g, "measured")
        M = int(m) if isinstance(m, (int, float)) and not isinstance(m, bool) and m >= 0 else P
        J = now["parts"].get(p)
        J = P if J is None else J
        pk["sized"] = pk["sized"] and P > 0  # a part of unknown size: no follow-up can be measured against it
        pk["posted"] += P
        pk["covers"] += max(P, M, J)
        pk["rules"] += min(P, M, J)
        pk["raised"] += max(0, min(P, J) - M)
        pk["jira"] += J
        w = _wins_of(_rec_basis(g, "windows"))
        pk["windows"] = None if w is None or pk["windows"] is None else pk["windows"] + w
        if min(P, J) > M:
            pk["kept_out"] += _wins_of(_rec_basis(g, "kept_out")) or []
        st = common.parse_ts(g.get("started") or (o or {}).get("started"))
        mins = g["last_minutes"] if g.get("started") else int((o or {}).get("minutes") or 0)
        if st and mins:
            pk["blocks"].append((st, st + _dt.timedelta(minutes=mins)))
        if st and (pk["end"] is None or st + _dt.timedelta(minutes=mins) > pk["end"]):
            pk["end"] = st + _dt.timedelta(minutes=mins)
    if pk["windows"] is not None:
        pk["windows"] = _merge_wins(pk["windows"])
        pk["startless"] = max(0, pk["rules"] - _mins(pk["windows"]))
    pk["kept_out"] = _merge_wins(pk["kept_out"])
    return pk


def _set_basis(e, rules, info, windows):
    """BASIS of a postable entry: what a post of it stands for (post() records it with the post)."""
    e["measured"] = max(0, int(rules))
    e["windows"] = _wins_json(windows.get(e["issue_key"], []))
    if e["minutes"] > e["measured"]:
        e["kept_out"] = _wins_json(_iso_wins(info.get("kept_out")))
    else:
        e.pop("kept_out", None)


def _follow_up(day, key, part, f, pk, olds, gross, windows, edits, dropped, covered):
    """The follow-up entry (part `part`) of `key`, whose earlier parts are in Jira or may be (`pk`: _posted), or None.
    Its minutes: the ticket's time beyond what those parts cover: its gross minutes now, less your own other worklogs
    on it that day, less Σmax(P, M, J) (so time you took off an entry before posting it, or rounded away, never comes
    back as new time, and a raise of yours counts in full), when at least TOPUP_MIN. It starts at the ticket's first
    minute not in `covered` (the posted worklogs and the windows they stood for: before or after them), else right
    after its posted window. Its comment: the fresh description sentences the posted parts don't already have (none:
    it needs one). Only a drop of this entry itself (KEY#n) leaves it out: a dropped first part that may be in Jira
    still counts as posted, and later time on the ticket is still offered."""
    eid = entry_id(key, part)
    if eid in dropped:
        return None
    g_min = (gross.get(key, 0) if gross is not None else int((f or {}).get("minutes") or 0))
    left = int(g_min) - int(pk["other"]) - int(pk["covers"])
    if left < TOPUP_MIN:
        return None
    at = _first_free(windows.get(key, []), covered) or pk["end"]
    start = common.hhmm(at.astimezone()) if at else ((f or {}).get("start") or "10:30")
    done = set()
    for o in olds:
        done.update(_sentences((o or {}).get("comment")))
    new = [x for x in _sentences((f or {}).get("comment")) if x not in done]
    comment = " ".join(dict.fromkeys(new))[:MAX_COMMENT]
    e = {"issue_key": key, "part": part, "minutes": min(left, MAX_MINUTES), "start": start, "comment": comment,
         "_rules": min(left, MAX_MINUTES)}
    ed = edits.get(eid) or {}
    for fld, val in ed.items():
        e[_EDIT_FIELDS[fld]] = val
    if "comment" not in ed and (not comment or (f or {}).get("needs_comment")):
        e["needs_comment"] = True
    if ed:
        e["edited"] = sorted(ed)
    return e


def _allocation(day, info, cfg, posts):
    """Split today's allocation at every change in recipients or prior coverage. The same ticket counts once
    across parallel sessions. Pending/held work shares the clock, and timed manual entries replace automatic
    work in their windows, as in timesheet.measured_entries. Each destination's minutes are shared by all
    overlapping prior posts, so two posts cannot both exhaust the same half of a parallel hour."""
    spans = []
    for key, pairs in (info.get("windows") or {}).items():
        spans.extend((a, b, ("auto", key)) for a, b in _iso_wins(pairs))
    for i, pair in enumerate(info.get("kept_out") or []):
        spans.extend((a, b, ("pending", i)) for a, b in _iso_wins([pair]))
    manual = info.get("manual_windows")
    if manual is None:  # preview without gross manual windows
        manual = [(r.get("ticket"), r.get("start"), r.get("minutes")) for r in info.get("rows") or []
                  if r.get("manual") and r.get("start_known", True)]
    for ticket, start, minutes in manual:
        key = common.ticket_key(ticket)
        a = _when(day, start, cfg) if HHMM.match(str(start or "")) else common.parse_ts(start)
        if key and a:
            spans.append((a, a + _dt.timedelta(minutes=int(minutes or 0)), ("manual", key)))
    for key, pk in posts.items():
        spans.extend((a, b, ("held", key)) for a, b in pk["windows"] or [])
        if pk["raised"]:
            spans.extend((a, b, ("claimed", key)) for a, b in pk["kept_out"])

    windows, destinations, totals = {}, {}, {}
    for a, b, active in T.union_minutes(spans, segments=True)[1]:
        manual = [k for kind, k in active if kind == "manual"]
        recipients = manual or [k for kind, k in active if kind == "auto"]
        if not recipients:
            continue
        divisor = 1 if manual else sum(kind in ("auto", "pending") for kind, _ in active)
        share = (b - a).total_seconds() / 60 / divisor
        for key in recipients:
            windows.setdefault(key, []).append((a, b))
            # Round once per ticket, not per fragment. Carry fractions across adjacent segments.
            before = totals.get(key, 0.0)
            totals[key] = before + share
            minutes = int(totals[key] + 1e-6) - int(before + 1e-6)
            if minutes:
                spot = {"ticket": key, "left": minutes}
                for kind, source in active:
                    if kind in ("held", "claimed") and source != key:
                        destinations.setdefault((kind, source), []).append(spot)
    return {k: _merge_wins(v) for k, v in windows.items()}, destinations


def _in_jira(key, groups, info, day, cfg):
    """Your worklogs on `key` that day as the latest evening facts read them (`jira_now`: the raw answer with worklog
    ids when it has the issue, else the facts' worklogs), matched to Chitragupta's posts of it: a worklog is a post's
    when it has the post's worklog id; else when it has a post's start, to the minute, and its time; else, for a
    posted part in facts read at least FACTS_LAG after it, its start alone (its time was changed in Jira).
    -> {"other": minutes of the rest (your own other worklogs that day), "parts": {part: its minutes in Jira now, or
    None when the facts can't say}}. A posted part none of whose worklogs is found counts 0 only when the issue's
    list is complete and has ids; an unresolved part is never read from the facts (it stays as it may be)."""
    jn = info.get("jira_now") or {}
    fetched, iss = jn.get("fetched"), (jn.get("issues") or {}).get(key)
    if iss is not None:
        lo, hi = common.day_bounds(day, cfg or {})
        rows = [{"id": r.get("id") or "", "at": r.get("started"), "m": r["minutes"], "mine": r.get("mine") is not False,
                 "today": r.get("mine") is True and r.get("started") is not None and lo <= r["started"] < hi}
                for r in iss["rows"]]
    else:
        rows = [{"id": "", "at": common.parse_ts(w.get("started")), "m": int(w.get("minutes") or 0), "mine": True,
                 "today": True} for w in info.get("jira_worklogs") or [] if common.ticket_key(w.get("ticket")) == key]
    recs = []
    for (k, p), g in sorted(groups.items()):
        if k == key:
            recs += [{"p": p, "state": g["state"], "st": common.parse_ts(r.get("started")), "m": _rec_minutes(r),
                      "id": str(r.get("worklog_id") or ""), "at": common.parse_ts(r.get("at")),
                      "posted": _confirmed(r), "row": None} for r in g.get("recs") or []]
    claimed = set()

    def fresh(rc):
        return bool(fetched and rc["at"] and fetched >= rc["at"] + FACTS_LAG)

    def same(rc, w, minutes):
        return w["mine"] and rc["st"] and w["at"] and abs((rc["st"] - w["at"]).total_seconds()) < 60 and \
            (not minutes or rc["m"] == w["m"])

    for rc in recs:  # by worklog id (several records may name one worklog)
        rc["row"] = next((i for i, w in enumerate(rows) if rc["id"] and w["id"] == rc["id"]), None)
        if rc["row"] is not None:
            claimed.add(rc["row"])
    for minutes, ok in ((True, lambda rc: True), (False, lambda rc: rc["posted"] and fresh(rc))):
        for rc in recs:
            if rc["row"] is None and ok(rc):
                rc["row"] = next((i for i, w in enumerate(rows) if i not in claimed and same(rc, w, minutes)), None)
                if rc["row"] is not None:
                    claimed.add(rc["row"])
    parts = {}
    has_ids = bool(iss) and (not iss["rows"] or any(w["id"] for w in rows))
    for p in sorted({rc["p"] for rc in recs}):
        prs = [rc for rc in recs if rc["p"] == p]
        if prs[0]["state"] != "posted" or not all(fresh(rc) for rc in prs):
            parts[p] = None
            continue
        tot, seen = 0, set()
        for rc in prs:
            if not rc["posted"] or rc["row"] in seen:
                continue
            if rc["row"] is None:
                if not (has_ids and iss["complete"] and rc["id"] and rc["id"] != "?"):
                    tot = None  # not found, and the facts can't say it is gone
                    break
                continue  # gone from Jira
            seen.add(rc["row"])
            tot += rows[rc["row"]]["m"]
        parts[p] = tot
    return {"other": sum(w["m"] for i, w in enumerate(rows) if i not in claimed and w["today"]), "parts": parts}


def _cap(out, posts, gross, fresh_by, groups, day, notes, windows, destinations, cfg, covered):
    """Time already in Jira is never offered again on another ticket (`posts`: _posted of each posted ticket).
    - A posted ticket's surplus is the rules' time its posts hold in Jira (`rules`) plus your own other worklogs on it,
      beyond the minutes the rules give it now (at most `rules`): that time left it. The windows its posts stood for
      say where it went: it lands on the tickets that hold those minutes now, each up to its overlap, earliest first.
      It comes off that ticket's postable entry (held back), and a posted ticket takes it as time of its own already
      in Jira, so its own surplus grows and moves on the same way. What lands on no ticket left for none (it is held,
      pending, removed with `untime:`, or not measured now): it is only noted, nothing else is held back for it.
    - The earlier rule (the surplus comes off the postable entries, largest first) stays for what no window can
      place: every surplus of a ticket with a part posted before its windows were recorded, and the rules' time its
      posts hold that no window held (`time:` lines without a start).
    - A raise of yours (a posted time above the rules' minutes then) is not the rules' time: it holds nothing back,
      except that time kept out of Jira when you posted it (pending or held) that another ticket holds now is held
      back from that ticket, up to your raise.
    An entry cut this way keeps its `measured` less the cut (your edit stays as you gave it, and counts again once
    the surplus is gone) and starts at its first minute outside `covered` (the posted worklogs and the windows they
    stood for), else right after the posted window its start falls in, unless you set its start."""
    pool = [e for e in out if not frozen_entry(day, e, groups)]
    mine = {}
    for e in pool:
        mine.setdefault(e["issue_key"], []).append(e)
    other = {k: posts[k]["other"] for k in posts}
    have = {k: int((gross.get(k, 0) if gross is not None else (fresh_by.get(k) or {}).get("minutes")) or 0)
            for k in posts}
    landed, done, cut = dict.fromkeys(posts, 0), dict.fromkeys(posts, 0), []
    rep = {k: {"held": {}, "claimed": {}, "lost": 0, "from": {}} for k in posts}

    def take(e, n, by, kind):
        e["minutes"] -= n
        e["_rules"] = max(0, int(e.get("_rules") or 0) - n)
        rep[by][kind][entry_id(e)] = rep[by][kind].get(entry_id(e), 0) + n
        cut.append(e)

    def land(by, t, kind):
        """Follow at most t posted minutes to their current recipients in chronological order."""
        placed = 0
        for spot in destinations.get((kind, by), ()):
            if placed >= t:
                break
            x = spot["ticket"]
            n = min(spot["left"], t - placed)
            if n <= 0:
                continue
            spot["left"] -= n
            rest = n
            for e in sorted(mine.get(x) or [], key=lambda e: (-e["minutes"], entry_id(e))):
                c = min(e["minutes"], rest)
                if c > 0:
                    take(e, c, by, kind)
                    rest -= c
            if x in posts:
                landed[x] += n
                rep[x]["from"][by] = rep[x]["from"].get(by, 0) + n
            placed += n
        return placed

    def largest(by, t):  # the earlier rule
        while t > 0:
            live = [e for e in pool if e["minutes"] > 0]
            if not live:
                break
            e = min(live, key=lambda x: (-x["minutes"], entry_id(x)))
            c = min(e["minutes"], t)
            take(e, c, by, "held")
            t -= c

    for k in sorted(posts):  # your raises: time kept out then that another ticket holds now
        if posts[k]["raised"] > 0 and posts[k]["kept_out"]:
            land(k, posts[k]["raised"], "claimed")
    for _round in range(2 * len(posts) + 1):
        moved = False
        for k in sorted(posts):
            pk = posts[k]
            s = min(pk["rules"] + landed[k], max(0, pk["rules"] + other[k] + landed[k] - have[k])) - done[k]
            if s <= 0:
                continue
            moved, done[k] = True, done[k] + s
            if pk["windows"] is None:
                largest(k, s)
                continue
            s -= land(k, s, "held")
            n = min(s, pk["startless"])
            if n > 0:
                pk["startless"] -= n
                largest(k, n)
            rep[k]["lost"] += s - n
        if not moved:
            break
    for k in sorted(posts):
        pk, r = posts[k], rep[k]
        if done[k] > 0:
            own = " (%s of it your own worklogs)" % T.jira_dur(other[k]) if other[k] else ""
            if r["from"]:
                own += ", and %s of its time now is in Jira on %s" % (
                    T.jira_dur(sum(r["from"].values())), ", ".join(sorted(r["from"])))
            txt = "%s: %s is in Jira%s, but the rules now give it %s" % (
                k, T.jira_dur(pk["jira"] + other[k]), own, T.jira_dur(have[k]) if have[k] else "none")
            if done[k] > r["lost"]:
                txt += "; that time is not offered again on another ticket"
                if r["held"]:
                    txt += " (held back: %s)" % _taken(r["held"])
            if r["lost"]:
                txt += "; %s of it is on no other entry now (held, pending, removed or not measured), so nothing " \
                       "else is held back for it" % T.jira_dur(r["lost"])
            txt += (". If it belongs to another ticket, change the worklog in Jira yourself" if done[k] > r["lost"]
                    else ". If it isn't %s's work, change or delete the worklog in Jira yourself" % k)
            notes.append(txt)
        if r["claimed"]:
            notes.append("%s: you posted %s more than the rules measured then, and time kept out of Jira then (pending "
                         "or held) is another ticket's now; that much is not offered again (held back: %s)" % (
                             k, T.jira_dur(pk["raised"]), _taken(r["claimed"])))
    out[:] = [e for e in out if e["minutes"] > 0 or frozen_entry(day, e, groups)]
    for e in {id(e): e for e in cut}.values():
        if e["minutes"] <= 0 or "start" in (e.get("edited") or []):
            continue
        at = _first_free(windows.get(e["issue_key"], []), covered)
        if at is None:  # every window of its own is already in Jira: right after the posted window it starts in
            t = _when(day, e.get("start"), cfg)
            at = next((bz for bs, bz in covered if t and bs <= t < bz), None)
        if at is not None:
            e["start"] = common.hhmm(at.astimezone())


def _taken(d):
    return ", ".join("%s of %s" % (T.jira_dur(n), eid) for eid, n in d.items())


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
    if _confirmed(old) and not _confirmed(rec):
        return  # a known worklog id is never overwritten by a later failure
    if old.get("status") == "posted" and not _confirmed(old):
        # Preserve the historical false receipt without changing its part identity.
        ents.setdefault(entry_hash_ + ":legacy", old)
    if rec.get("status") == "pending" and old.get("status") in FROZEN and not _confirmed(old) and _sent(old):
        ents[entry_hash_ + ":attempt:" + uuid.uuid4().hex] = old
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
                   "unknown": "outcome unknown", "failed": "outcome unknown (failed)",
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

# What one jira_get_worklog answer proves about an issue's worklogs. Only COMPLETE can establish that an entry is
# not in Jira yet; PARTIAL and UNREADABLE both hold the entry, because absence is never inferred from a page that
# is not provably whole.
COMPLETE, PARTIAL, UNREADABLE = "complete", "partial", "unreadable"
MAX_REASON = 160  # a held entry's reason is a short fixed phrase: nothing from the answer is ever repeated
# The installed jira_get_worklog contract takes issue_key and nothing else (no offset, limit or cursor), so a page
# that is not provably whole cannot be followed up: there is no second call to make, and none is invented.
PAGEABLE = False
_ZONED_START = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?[+-]\d{2}:[0-5]\d")
_ERROR_KEYS = ("error", "errors", "errormessage", "errormessages", "iserror", "failure", "fault", "exception")
_NEXT_KEYS = ("nextpage", "nextpagetoken", "nextcursor", "nexturl", "next", "cursor", "continuationtoken",
              "continuation", "pagetoken", "hasmore", "hasnext", "hasnextpage")
_LAST_KEYS = ("islast", "last")
_CUT_KEYS = ("truncated", "istruncated", "partial", "incomplete")  # mcp-atlassian marks a cut-short list itself
_OK_KEYS = ("success", "ok")


def _norm_key(k):
    return re.sub(r"[^a-z]", "", str(k).lower())


def _count(val):
    """A real whole number (never a bool, never a digit string), else None."""
    return val if isinstance(val, int) and not isinstance(val, bool) else None


def _row(w, pol):
    """Decode a row for evening facts or preflight. Only preflight requires strict validation."""
    secs = w.get("time_spent_seconds", w.get("timeSpentSeconds"))
    if _count(secs) is None:
        m = parse_minutes(w.get("time_spent") or w.get("timeSpent"))
        secs = m * 60 if m is not None else None
    author = w.get("author") if isinstance(w.get("author"), dict) else None
    return {"id": str(w.get("id") or ""), "started": common.parse_ts(w.get("started")), "seconds": secs,
            "mine": pol.person_mine(author) if author else None}


def _row_problem(w, row):
    """Validate each supplied duration, including aliases the lenient decoder did not select."""
    for key in ("time_spent_seconds", "timeSpentSeconds"):
        if key in w and (_count(w[key]) is None or w[key] != row["seconds"]):
            return "a worklog has invalid or conflicting seconds"
    for key in ("time_spent", "timeSpent"):
        if key in w:
            minutes = parse_minutes(w[key])
            if minutes is None or minutes * 60 != row["seconds"]:
                return "a worklog has invalid or conflicting durations"
    if row["seconds"] is None:
        return "a worklog has no time that can be read"
    if row["seconds"] <= 0:
        return "a worklog's time is not a positive length"
    st = w.get("started")
    if not isinstance(st, str) or not st.strip():
        return "a worklog has no start time"
    if row["started"] is None:
        return "a worklog's start time could not be read"
    if not _ZONED_START.fullmatch(common.iso_text(st)):
        return "a worklog's start time has no time zone"
    return None


def parse_existing(val, cfg=None):
    """jira_get_worklog's answer -> [{"id", "started" (aware datetime), "seconds", "mine"}]; mine: True / False /
    None (no author to compare with your confirmed Jira accounts). Lenient by design: it decodes the rows it is
    handed and says nothing about whether they are all of them. Whether a read may authorize a post is
    read_outcome()'s decision, never this one's."""
    from . import profile
    pol = profile.Policy(cfg if cfg is not None else common.load_config())
    val = mcpjobs.unwrap(val)
    rows = val.get("worklogs") if isinstance(val, dict) else val
    return [_row(w, pol) for w in (rows if isinstance(rows, list) else []) if isinstance(w, dict)]


def _wrong_issue(val, expected):
    return expected is not None and any(common.ticket_key(val[k]) != expected
                                        for k in ("issue_key", "issueKey", "key") if k in val)


def _rows_outcome(raw_rows, pol, expected):
    """A worklog list -> (the rows that can be compared, the first problem with the list as a whole or None)."""
    rows, problem, seen = [], None, set()
    for w in raw_rows:
        if not isinstance(w, dict):
            problem = problem or "a worklog is not a record"
            continue
        if _wrong_issue(w, expected):
            problem = problem or "a worklog names another issue"
            continue
        wid = w.get("id")
        # Jira IDs may be integers or decimal strings. Never render arbitrary response fields as IDs.
        if wid not in (None, "") and not _receipt_id(wid):
            problem = problem or "a worklog has an invalid id"
            continue
        row = _row(w, pol)
        row["id"] = _receipt_id(wid)
        bad = _row_problem(w, row)
        if bad:
            problem = problem or bad
            continue
        if row["id"]:
            if row["id"] in seen:
                problem = problem or "the answer repeats a worklog id"
            seen.add(row["id"])
        rows.append(row)
    return rows, problem


def _envelope(val, n_rows):
    """The page information on a jira_get_worklog envelope -> (coverage, reason). `n_rows` counts the rows the
    answer carried, before any was dropped: completeness is proved by the envelope and never counted from the rows
    that happened to parse. The request names no offset, so a missing `startAt` is the first page and nothing else."""
    counts = {}
    for name, aliases in (("startAt", ("startAt", "start_at", "startIndex")),
                          ("total", ("total",)), ("maxResults", ("maxResults", "max_results"))):
        for key in aliases:
            if key not in val:
                continue
            v = _count(val[key])
            if v is None or v < 0 or counts.get(name, v) != v:
                return UNREADABLE, "the answer has an invalid or conflicting %s" % name
            counts[name] = v
    start, total, limit = counts.get("startAt", 0), counts.get("total"), counts.get("maxResults")
    if limit is not None and n_rows > limit:
        return UNREADABLE, "the answer exceeds its page capacity"
    last = None
    for k, v in val.items():
        nk = _norm_key(k)
        if nk in _CUT_KEYS and v:
            return PARTIAL, "the answer says the issue's worklogs were cut short"
        if nk in _LAST_KEYS and v is not None:
            if not isinstance(v, bool):
                return UNREADABLE, "the answer does not say plainly whether it is the last page"
            last = v if last is None else (last and v)
        elif nk in _NEXT_KEYS and v:
            return PARTIAL, "the answer points at a further page"
    links = val.get("_links") if isinstance(val.get("_links"), dict) else {}
    if any(_norm_key(k) in _NEXT_KEYS and v for k, v in links.items()):
        return PARTIAL, "the answer points at a further page"
    if start > 0:
        return PARTIAL, "the answer starts after the issue's first worklog"
    if total is not None and total < n_rows:
        return UNREADABLE, "the answer carries more worklogs than its own total"
    if last is False:
        return PARTIAL, "the answer says it is not the last page"
    if total is not None and total > n_rows:
        return PARTIAL, "the issue has more worklogs than the answer carries"
    if n_rows == limit and total is None and last is not True:
        return PARTIAL, "the answer filled its page limit"
    return COMPLETE, ""


def read_outcome(raw, cfg=None, pol=None, *, expected=None):
    """One jira_get_worklog answer -> {"coverage": complete | partial | unreadable, "rows", "reason"}.

    complete    the issue's whole list came back and every row can be compared (a valid empty list too): only this
                can establish that an entry is not in Jira yet.
    partial     a readable list that is, or may be, not all of it: an offset, a larger total, a filled page limit,
                a continuation, a flag saying it is not the last page, or a row that cannot be compared.
    unreadable  not a worklog list at all: text, an error envelope (even one that also carries a list), a missing
                or mistyped list, or counts that contradict each other.
    `rows` holds the rows that can be compared whatever the coverage, so a duplicate visible on a page that is not
    whole still suppresses the post. `reason` is a short fixed phrase and repeats nothing from the answer."""
    from . import profile
    pol = pol if pol is not None else profile.Policy(cfg if cfg is not None else common.load_config())
    try:
        val = mcpjobs.unwrap(raw, worklog_check=True)
        return _validate_answer(val, pol, expected)
    except (OverflowError, OSError, ValueError, RecursionError):
        # E.g. a timestamp outside the local timezone's range. Other issues can still be checked.
        return _unread("the answer could not be decoded")


def _validate_answer(val, pol, expected):
    if isinstance(val, list):
        val = {"worklogs": val}
    if not isinstance(val, dict):
        return _unread("the answer was not a worklog list")
    if _wrong_issue(val, expected):
        return _unread("the answer names another issue")
    for k, v in val.items():
        nk = _norm_key(k)
        if nk in ("statuscode", "status"):
            if _count(v) != 200 and str(v).strip().lower() not in ("200", "ok", "success"):
                return _unread("the answer has an unsuccessful status")
        elif nk == "type" and str(v).strip().lower() in ("error", "failed", "failure"):
            return _unread("the answer reports an error")
        elif (nk in _ERROR_KEYS and v) or (nk in _OK_KEYS and v is not True):
            return _unread("the answer was an error, not a worklog list")
    if "worklogs" not in val:
        return _unread("the answer carries no worklog list")
    wl = val.get("worklogs")
    if not isinstance(wl, list):
        return _unread("the answer's worklog list is not a list")
    rows, problem = _rows_outcome(wl, pol, expected)
    coverage, reason = _envelope(val, len(wl))
    if coverage == COMPLETE and problem:
        coverage, reason = PARTIAL, problem
    return {"coverage": coverage, "rows": rows, "reason": reason}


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


def _unread(reason):
    return {"coverage": UNREADABLE, "rows": [], "reason": reason}


def _held(reason, dup=None):
    """Why an entry was not sent, in short fixed words: nothing from the answer, and no Jira identifier. `dup`: a
    worklog on an incomplete page already matches the entry, so the entry is held rather than risked."""
    if dup:
        why = "a worklog on this issue already looks like this entry and the check is incomplete"
    else:
        why = "could not check this issue's existing worklogs" + (": %s" % reason if reason else "")
    return (why + "; review the issue in Jira")[:MAX_REASON]


def _answer_sig(got):
    """What makes two answers for the same issue the same answer: a second, different one is never allowed to win."""
    return (got["coverage"], got["reason"],
            sorted(repr((r["id"], r["started"], r["seconds"], r["mine"])) for r in got["rows"]))


def read_existing(keys, cfg, health):
    """One read-only job: jira_get_worklog for each issue. -> {issue_key: read_outcome()}, one entry for every key
    asked for. Every issue starts unreadable and only its own answer lifts that: a result counts only when it came
    from the configured read tool with that issue_key (normalized by the repository's ticket parser), a call that
    errored, was dropped for its size or lost its answer stays unreadable, an answer for another key is ignored, and
    an issue answered twice with answers that differ goes back to unreadable instead of letting the last one win."""
    from . import profile
    pol = profile.Policy(cfg)
    srv = mcpjobs.server_name(cfg, "jira")
    task = ("Call jira_get_worklog once for each of these issue keys, each time with only the issue_key argument: %s. "
            "Results may be saved to files: that is expected, do not retry or read them. Then return {\"done\": true}."
            % ", ".join(keys))
    res = mcpjobs.run("jira-worklog-check", {srv: [READ_TOOL]}, [mcpjobs.mcp_tool(srv, READ_TOOL)],
                      mcpjobs._writes(srv, cfg), task, DONE_SCHEMA, cfg, health, max_turns=len(keys) + 2)
    out = {k: _unread("the issue was not read") for k in keys}
    tool, answered = mcpjobs.mcp_tool(srv, READ_TOOL), set()
    for c in res.get("calls") or []:
        if str(c.get("name") or "") != tool:
            continue  # another tool, or the same name on another server: it says nothing about these worklogs
        inp = c.get("input")
        k = common.ticket_key(inp.get("issue_key")) if isinstance(inp, dict) else None
        if k not in out:
            continue  # no key, or one this command is not posting: it never stands in for one it is
        if c.get("is_error"):
            got = _unread("the read of this issue came back as an error")
        elif c.get("oversized"):
            got = _unread("the answer was too large to be read back")
        elif c.get("result") is None:
            got = _unread("the read's answer was lost")
        else:
            got = read_outcome(c["result"], pol=pol, expected=k)
        if k not in answered:
            answered.add(k)
            out[k] = got
        elif _answer_sig(out[k]) != _answer_sig(got):
            out[k] = {"coverage": UNREADABLE, "rows": out[k]["rows"] or got["rows"],
                      "reason": "the issue was read twice and the two answers differ"}
    return out


def receipt_outcome(raw, args):
    """Validate only the configured add's body; never infer success from arbitrary IDs."""
    val = mcpjobs.unwrap(raw, worklog_check=True)
    unknown = ("unknown", "", "Jira did not return a verifiable worklog receipt; it may be in Jira")
    if not isinstance(val, dict):
        return unknown
    nested = val.get("worklog")
    wl = nested if isinstance(nested, dict) else val
    for obj in (val, wl):
        for k, v in obj.items():
            nk = _norm_key(k)
            if nk in ("status", "statuscode"):
                if type(v) in (str, int) and str(v) in ("400", "401", "403", "404", "422"):
                    return "failed", "", "Jira explicitly rejected the request"
                if str(v).lower() not in ("200", "201", "ok", "success", "created"):
                    return unknown
            if nk == "type" and str(v).lower() in ("error", "failed", "failure"):
                return unknown
            if (nk in _ERROR_KEYS and v) or (nk in _OK_KEYS and v is not True):
                return unknown
        if _wrong_issue(obj, args["issue_key"]):
            return unknown
        if "issue" in obj:
            issue = obj["issue"]
            if not isinstance(issue, dict) or _wrong_issue(issue, args["issue_key"]):
                return unknown
        if "started" in obj:
            try:
                if not isinstance(obj["started"], str) or not _ZONED_START.fullmatch(common.iso_text(obj["started"])) or (
                        common.parse_ts(obj["started"]) != common.parse_ts(args["started"])):
                    return unknown
            except (ValueError, OverflowError, TypeError):
                return unknown
        seconds = parse_minutes(args["time_spent"]) * 60
        for key in ("timeSpentSeconds", "time_spent_seconds"):
            if key in obj and (_count(obj[key]) != seconds):
                return unknown
        for key in ("timeSpent", "time_spent"):
            if key in obj and parse_minutes(obj[key]) != seconds // 60:
                return unknown
    if not isinstance(nested, dict):
        # A direct Jira worklog must identify itself by its matching start and duration.
        if "worklog" in val or "started" not in wl or not any(k in wl for k in (
                "timeSpentSeconds", "time_spent_seconds", "timeSpent", "time_spent")):
            return unknown
    if any(k in wl for k in ("attachment", "attachments", "accountId", "displayName", "fields")):
        return unknown
    if "type" in wl and str(wl["type"]).lower() != "worklog":
        return unknown
    wid = _receipt_id(wl.get("id"))
    if not wid or (wl is not val and "id" in val and _receipt_id(val["id"]) != wid):
        return unknown
    if "self" in wl:
        link = wl["self"]
        if not isinstance(link, str) or not re.search(r"/worklog/" + re.escape(wid) + r"/?$", link):
            return unknown
    return "posted", wid, ""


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
            return "not-sent", "", "the job was refused before dispatch"
        return "unknown", "", "the job did not finish; the entry may be in Jira"
    calls = res.get("calls") or []
    if not calls:
        return "not-sent", "", "no add call was dispatched"
    if len(calls) != 1 or calls[0].get("name") != tool or calls[0].get("input") != args:
        return "unknown", "", "captured calls conflict with the approved entry; it may be in Jira"
    call = calls[0]
    raw = call.get("result")
    if call.get("is_error") and isinstance(raw, str) and raw.startswith("Chitragupta safety guard (read-only):"):
        return "not-sent", "", "the safety guard refused the call; approved arguments or permissions differ (pin differs)"
    if call.get("oversized") or call.get("is_error") is not False:
        status, _, why = receipt_outcome(raw, args)
        if status == "failed" and not call.get("oversized"):
            return status, "", why
        status = "failed" if call.get("is_error") and not call.get("oversized") else "unknown"
        return status, "", "the add returned an error or lost its answer; it may be in Jira"
    return receipt_outcome(raw, args)


def _tries(g):
    """The ledger records behind a ledger_groups() entry, compared to see whether another run wrote one meanwhile."""
    return {(r.get("hash"), r.get("status"), r.get("at")) for r in (g or {}).get("recs") or []}


def post(args, gate=None, wait_s=60):
    """`cli worklog post`: args {"from", "to", "hash"} exactly as typed (safety.approval.parse_post_args).
    -> {"ok", "error", "results": [{day, issue_key, entry, time_spent, started, status, worklog_id, why}]}.
    status: posted | skipped-already-posted (ledger) | skipped-duplicate (already in Jira) | needs-description (no
    comment yet: nothing sent) | unknown (sent, Jira's answer lost: unresolved) | failed (its `why` starts "not sent"
    when nothing reached Jira). More than MAX_POSTS entries to post: refused before any job. No job starts once
    POST_BUDGET_S has passed since the command started or another run has taken over the agent lock; the entries not
    started get no ledger record (an unresolved one stays unknown), and each entry's ledger records are read again
    right before its post, so one another run posted or tried meanwhile is not sent."""
    from . import jiraworklog
    from .safety import approval
    t0 = _clock()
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

        def halt():
            """Why this run starts no more jobs, else None (the lock is then refreshed, so a run that is alive never
            looks stale to another: one job ends well within agent.LOCK_STALE_S)."""
            if a.lock is not None:
                if not jiraworklog._held(a.lock):
                    return "another Chitragupta run took over the agent lock"
                a.lock.refresh()
            if _clock() - t0 >= POST_BUDGET_S:
                return "this command's time ran out (it starts entries for up to %d minutes)" % (POST_BUDGET_S // 60)
            return None

        keys = sorted({e["issue_key"] for _, e, _ in todo})
        stop, existing, err = halt(), {}, ""
        if not stop:
            try:
                existing = read_existing(keys, cfg, a.health)
            except mcpjobs.JobError as ex:
                # Never repeat the job's own message: it carries the tail of the MCP subprocess's output,
                # which can hold a token or an internal address. The detail is on the Health page and in the log.
                err = "the read job did not finish"
        for r, e, day in todo:
            gk = (e["issue_key"], _part(e))
            g = groups[day].get(gk) or {}
            unresolved = g.get("state") == "unresolved"
            stop = stop or halt()
            # Only this issue's own complete read can show that its entry is not in Jira yet. A read that is
            # unreadable or not provably whole holds this entry alone; another issue read completely still posts.
            got = existing.get(e["issue_key"]) or _unread(err or "the issue was not read")
            rows = got["rows"]
            if stop or got["coverage"] != COMPLETE:  # not started, or not checked for duplicates: never posted blind
                why = stop or _held(got["reason"], duplicate_of(e, rows))
                if unresolved:  # includes failed calls unless the ledger proves they were never sent
                    r.update(status="unknown", why=why)
                else:
                    r.update(status="failed", why="not sent: %s; nothing reached Jira, type the command again later" % why)
                continue
            now = ledger_groups(day).get(gk) or {}  # read again: another run may have posted or tried it meanwhile
            if now.get("state") == "posted":
                r.update(status="skipped-already-posted", worklog_id=now.get("worklog_id") or "")
                continue
            if _tries(now) != _tries(g):
                r.update(status="unknown", why="another post of this entry ran meanwhile")
                continue
            if unresolved and g.get("started") and (common.parse_ts(g["started"]) != common.parse_ts(e["started"])
                    or g["last_minutes"] != e["minutes"]):
                r.update(status="unknown", why="reviewed timing differs from unresolved attempt; check Jira")
                continue
            dup = duplicate_of(e, rows)
            base = {"day": day, "issue_key": e["issue_key"], "time_spent": e["time_spent"], "started": e["started"]}
            if _part(e) > 1:
                base["part"] = _part(e)
            base.update((f, e[f]) for f in BASIS if e.get(f) is not None)  # what this post stands for (reconcile)
            if dup:
                matches = [w for w in rows if duplicate_of(e, [w])]
                if unresolved and (len(matches) != 1 or not _receipt_id(dup)):
                    r.update(status="unknown", why="possible duplicate without an unambiguous worklog ID; check Jira")
                    continue
                try:
                    _ledger_put(e["hash"], dict(base, status="skipped-duplicate", worklog_id=dup))
                except OSError:
                    r.update(status="unknown", why="could not save the reconciled receipt; check Jira")
                    continue
                r.update(status="skipped-duplicate", worklog_id=dup)
                continue
            try:
                _ledger_put(e["hash"], dict(base, status="pending", comment=e["comment"]))
            except OSError:
                r.update(status="unknown" if unresolved else "failed", why="could not save pending attempt; no add started")
                continue
            status, wid, why = post_one(e, cfg, a.health)
            rec = dict(base, status=status, worklog_id=wid, why=why, comment=e["comment"])
            if status == "not-sent":
                why = "not sent: %s; nothing reached Jira, type the command again later" % why
                rec.update(status="failed", why=why)
                status = "failed"
                if not unresolved:
                    rec["sent"] = False
                else:
                    status = "unknown"
                    why = "new call refused; an earlier attempt may still be in Jira"
                    rec.update(status=status, why=why)
            r.update(status=status, worklog_id=wid, why=why)
            if a.lock is not None and not jiraworklog._held(a.lock):
                r.update(status="unknown", worklog_id="", why="agent lock was lost; check Jira")
                continue
            try:
                _ledger_put(e["hash"], rec)
            except OSError:
                r.update(status="unknown", worklog_id="", why="could not save the final receipt; check Jira and retype the reviewed command")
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
             "unknown": "OUTCOME UNKNOWN (may be in Jira; check Jira and retype the reviewed command)", "failed": "FAILED"}
    for r in res.get("results") or []:
        lines.append("%s %s %s %s: %s%s%s" % (r["day"], r.get("entry") or r["issue_key"], r["started"][11:16],
                                             r["time_spent"],
                                             words.get(r["status"], r["status"]),
                                             " (worklog %s)" % r["worklog_id"] if r.get("worklog_id") else "",
                                             " - %s" % r["why"] if r.get("why") else ""))
    return "\n".join(lines) or "Nothing to post."
