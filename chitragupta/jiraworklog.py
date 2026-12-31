"""Daily Jira worklog -> Slack DM: agent wiring around timesheet.py (deterministic) and the few model calls.

State: data/calendar.json (leave / half days / holidays / extra workdays / manual time), data/timesheets/<day>.json
(entries, message versions, status, Slack ts). One message per day, plus a "Corrected update" when an inbox line
changes a day that was already messaged (up to 3 days back, debounced 15 min), and at most one per day when a later Jira
or PR read settles time its message left pending (check_settled).

One builder, JiraWorklog.build(), makes the 20:00 text; the sender (run_day) and every preview (dashboard, `/cg:today`,
`agent worklog-show`) call it, so a preview from the same inputs is the message byte for byte. A preview reads the
latest evening-facts cache (data/jira/_evening/<day>.json) and the condensed-line cache (.worklog/cache/condense/<day>.json)
and calls neither Jira nor the model; refresh_facts() (Jira, counted with the runs you ask for) and preview_exact() (the
model, within the daily MCP budget) are the two asked-for calls.
"""
import contextlib
import datetime as _dt
import hashlib
import json
import os
import re
import threading
import time
import traceback

from . import common
from . import configstore
from . import extract
from . import mcpjobs
from . import slack
from . import timesheet as T
from . import worklogcache
from . import worklogrefresh
from .redact import redact
from .safety import paths
from .store import day_path, ticket_path

_AUTO = object()  # build(until=...): "now" for the current work day, the whole day otherwise
RESEND_WINDOW_S = 120  # a Resend request with the same id inside this window counts once
RESEND_EDGE_S = 15 * 60  # a resend: of the oldest late day this close to day_starts_at gets a warning (the tick may miss it)
CONDENSE_KEEP_DAYS = 14
FACTS_REUSE_S = 30 * 60  # a Slack retry reuses evening facts fetched this recently (no second Jira job)
FACTS_RETRIES = 3  # evening facts attempts in all when the Jira server was still connecting ("pending")
FACTS_RETRY_GAP_S = 10 * 60  # between those attempts, on later ticks of the same work day
STUCK_S = 15 * 60  # a message composed this long ago whose send never finished (the run stopped) is sent again
PREPARE_S = 7 * 60  # what is read before a message is worded: the summaries (the first half at most), then the Jira reads
WORDING_S = SEND_S = 3 * 60  # the longest the one call that words a message, and the Slack call (slack._run), may take
MESSAGE_S = 3 * 60 + WORDING_S + SEND_S  # a run with less than this before the scheduler's stop leaves the message to the next
RETRY_MIN = (5, 15, 60, 240)  # a failed send is tried again after so many minutes: 5 tries in all, over about 5 hours
TRIES = {False: ("attempts", "retry_at"), True: ("request_attempts", "request_retry_at")}  # a sheet's count of failed
# tries and when the next one is due: the day's own message, and a request for it (a resend:, a correction)
WARN_TRIES = 3  # failed sends before health warns: about 20 minutes after the first
CARRY_CAP_DAYS = 14  # attribution.carry_days work days are looked for at most this many calendar days back

EXAMPLES = [  # synthetic style examples (one per kind of day); your own edited descriptions take their place
    "Checked how the validation works on a related branch and identified the missing check.",
    "Reproduced the issue in QA and traced where the order stopped.",
    "Updated the mapping and verified that the sample order completed locally.",
    "Checked the release changes and raised a PR to the release branch.",
    "Compared the existing implementation with the current flow.",
]
ADD_DESCRIPTION = "Add a description"  # shown locally for an entry with too little evidence; never sent to Jira
STYLE_EXAMPLES_MAX = 5

# --------------------------------------------------------------------------- description guard

_PATH = re.compile(r"[A-Za-z]:[\\/]|(?:^|[\s(])[.~]?/[\w.-]+/|\\[\w.-]+\\|\b[\w-]+\.(?:java|py|js|ts|tsx|jsx|sql|json|xml|bru|"
                   r"yml|yaml|md|html|cs|sh|ps1|kt|go|rb|php|properties|csv|txt|log|env)\b", re.I)
_SQL = re.compile(r"\b(?:SELECT|UPDATE|INSERT|DELETE|JOIN|WHERE|FROM\s+\w+\.\w+|GROUP BY|ORDER BY|ALTER|DROP|TRUNCATE)\b|"
                  r"\bselect\s+\S+\s+from\b|\b\w+\.\w+\.\w+\b")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_DIGITS = re.compile(r"\d{5,}")
_IDENT = re.compile(r"\b[a-z]+_[a-z0-9_]+\b|\b[a-z]+[A-Z][A-Za-z]+\b|\b[A-Z][a-z]+[A-Z][a-z]+[A-Za-z]*\b|\(\)|::")
_TICKET = re.compile(r"\b[A-Z][A-Z0-9]{1,9}-\d+\b")


def line_ok(line, ticket=None):
    """None when the line is fine for a Jira description, else why it is rejected."""
    if not isinstance(line, str) or not line.strip():
        return "empty"
    for rx, why in ((_PATH, "path or file name"), (_SQL, "SQL"), (_EMAIL, "email"), (_DIGITS, "long digit run"),
                    (_IDENT, "code identifier")):
        if rx.search(line):
            return why
    if any(t != ticket for t in _TICKET.findall(line)):
        return "other ticket id"
    if len(line.split()) > 40:
        return "too long"
    if redact(line, mode="public") != line:
        return "sensitive value"
    return None


def words(s):
    return len((s or "").split())


# --------------------------------------------------------------------------- claims a description may make

# (claim, what a description says, what the evidence must say for it): a description may claim a fix, a change, a
# test, a deployment, a PR or a QA/UAT result only when that day's allocated evidence for the ticket says so.
CLAIMS = (
    ("fix", r"\b(?:fix(?:ed|es)?|resolved|patched)\b", r"\b(?:fix(?:ed|es|ing)?|resolved|patched)\b"),
    ("change", r"\b(?:implemented|added|updated|changed|refactored|removed|rewrote|migrated|renamed|modified)\b",
     r"\b(?:implement(?:ed)?|add(?:ed)?|updat(?:e|ed)|chang(?:e|ed)|refactor(?:ed)?|remov(?:e|ed)|rewr(?:ote|ite)|"
     r"migrat(?:e|ed)|renam(?:e|ed)|modif(?:y|ied)|edit(?:ed)?|wrote)\b"),
    ("test", r"\b(?:tested|retested|verified|validated|ran the tests?|unit tests?)\b",
     r"\b(?:test(?:s|ed|ing)?|retested|verif(?:y|ied)|validat(?:e|ed)|ran|run|passed|succeeded|successful(?:ly)?|"
     r"completed|worked)\b"),
    ("deployment", r"\b(?:deployed|released|rolled out|shipped)\b", r"\b(?:deploy(?:ed|ment)?|releas(?:e|ed)|rolled out|"
                                                                    r"shipped)\b"),
    ("PR", r"\b(?:PRs?|pull requests?|merged|merge requests?)\b", r"\b(?:PRs?|pull requests?|merged|merge requests?)\b"),
    ("QA result", r"\b(?:QA|UAT|staging|ready for testing)\b", r"\b(?:QA|UAT|staging|ready for testing)\b"),
)
_INVESTIGATE = re.compile(r"^(?:Checked|Compared|Traced|Reviewed|Reproduced|Investigated|Inspected|Looked|Read|"
                          r"Confirmed|Found|Identified|Analy[sz]ed|Studied|Explored|Debugged|Went through|Walked through)"
                          r"\b", re.I)


def unsupported_claims(text, evidence):
    """The claims `text` makes that `evidence` (the entry's own allocated lines, notes and Jira facts) doesn't: [names].
    A model's wording, a cached line or a style example can't add a fix, test, deployment, PR or QA result."""
    out = []
    parts = [x.strip() for x in str(evidence or "").split(" | ")]
    work = " | ".join(x for x in parts if not x.startswith("status moved to "))
    for name, said, needs in CLAIMS:
        ev = evidence if name in ("QA result", "deployment") else work  # a status move: only where the ticket went
        if re.search(said, text or "", re.I) and not re.search(needs, ev or "", re.I):
            out.append(name)
    return out


def inspection_line(line, ticket):
    """A worklog line written for work you inspected for `ticket` (another ticket's branch, a comparison), when it can
    describe that time on `ticket`: plain investigation (it starts with Checked, Compared, Traced, Reviewed...), no
    other ticket id, no fix, change, test, deployment or PR claim (that would be the other work's, not yours). -> the
    line or None."""
    line = " ".join(str(line or "").split())
    if not line or line_ok(line, ticket) or not _INVESTIGATE.match(line):
        return None
    if unsupported_claims(line, ""):
        return None
    return line if line.endswith(".") else line + "."


def style_examples(cfg, today=None):
    """Wording examples for the condense call, newest first: jira_worklog.description_examples (written by you, in
    your local config), then comments you edited yourself in saved drafts (`worklog edit --comment`, last 30 days);
    the synthetic EXAMPLES when there are none. Wording patterns only: never a fact of a new entry."""
    out = []
    for x in ((cfg or {}).get("jira_worklog") or {}).get("description_examples") or []:
        x = " ".join(str(x or "").split())
        if x and not line_ok(x) and x not in out:
            out.append(x)
    d = common.hp("data", "jira", "worklog-drafts")
    cutoff = ((_dt.date.fromisoformat(today) if today else _dt.date.today()) - _dt.timedelta(days=30)).isoformat()
    names = sorted((fn for fn in os.listdir(d) if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", fn) and fn[:-5] >= cutoff),
                   reverse=True) if os.path.isdir(d) else []
    for fn in names:
        if len(out) >= STYLE_EXAMPLES_MAX:
            break
        dr = common.read_json(os.path.join(d, fn), {}) or {}
        for e in [*(dr.get("entries") or []), *(dr.get("follow_ups") or [])] if isinstance(dr, dict) else []:
            if isinstance(e, dict) and "comment" in (e.get("edited") or []):
                for ln in str(e.get("comment") or "").split("\n"):
                    ln = " ".join(ln.split())
                    if ln and not _TICKET.search(ln) and not line_ok(ln) and ln not in out:
                        out.append(ln)
    return out[:STYLE_EXAMPLES_MAX] or list(EXAMPLES)


# --------------------------------------------------------------------------- state files

def cal_path():
    return common.hp("data", "calendar.json")


def load_cal():
    return common.read_json(cal_path(), strict=True) or {}  # never "no leave" because it couldn't be read


def sheet_path(day):
    return common.hp("data", "timesheets", day + ".json")


def load_sheet(day):
    return common.read_json(sheet_path(day), strict=True) or {}  # never "not sent yet" because it couldn't be read


def padded_sheet(sh):
    """Older evening estimates can exceed a ticket's recorded time. Keep the history, rebuild its draft."""
    tracked = sh.get("tracked")
    if not isinstance(tracked, dict):
        return False
    totals = {}
    for e in sh.get("entries") or []:
        key = e.get("ticket")
        if key and key in tracked:
            totals[key] = totals.get(key, 0) + int(e.get("minutes") or 0)
    return any(m > int(tracked[k]) for k, m in totals.items())


def save_sheet(day, sh):
    sh["day"] = day
    common.write_json(sheet_path(day), sh)


def evening_path(day):
    return common.hp("data", "jira", "_evening", day + ".json")


def evening_cache(day):
    """The latest evening-facts record of `day` ({"facts", "fetched_at", ...}) or {} (written by mcpjobs.jira_evening)."""
    rec = common.read_json(evening_path(day), {}) or {}
    return rec if isinstance(rec.get("facts"), dict) else {}


def condense_path(day):
    return common.wl("cache", "condense", day + ".json")


def _row_key(row):
    return hashlib.sha1(row.encode("utf-8")).hexdigest()[:20]


def _content(path):
    """A digest of a file's bytes, or None when there is no file to read: never its size or time, which a replaced file
    can share."""
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).digest()
    except OSError:
        return None


def _names(folder):
    try:
        return os.listdir(folder)
    except OSError:
        return []


class _Repos:
    """The keys `read()` gives, read when first looked at. A record that can't be read names no repository, so every
    repository's PR read counts."""

    def __init__(self, read):
        self._read, self._keys = read, None

    def _got(self):
        if self._keys is None:
            try:
                self._keys = self._read()
            except Exception:  # noqa: as Resolver._repos_of does with a failing lookup
                self._keys = set()
        return self._keys

    def __iter__(self):
        return iter(self._got())

    def __len__(self):
        return len(self._got())

    def __contains__(self, key):
        return key in self._got()


def _by_context(ivs, ctls):
    """{folder: (its intervals, its controls)}, in their order."""
    out = {}
    for i in ivs:
        out.setdefault(i.get("ctx"), ([], []))[0].append(i)
    for c in ctls:
        out.setdefault(c["ctx"], ([], []))[1].append(c)
    return out


def _selection_key(sel, W):
    """What a day can make of a selection carried into it: all of it except how it was made, of which only counts
    whether it holds on its branch (Resolver.resolve rewrites exactly these fields)."""
    if not sel:
        return None
    hold = W._explicit(sel)
    rest = {k: v for k, v in sel.items() if k not in ("source", "hold", "branch", "bind", "by")}
    return (hold, sel.get("branch") if hold else None, bool(hold and sel.get("bind")),
            repr(sorted(rest.items(), key=lambda kv: kv[0])))


def prune_condense_cache(today, keep_days=CONDENSE_KEEP_DAYS):
    root = common.wl("cache", "condense")
    cutoff = (_dt.date.fromisoformat(today) - _dt.timedelta(days=keep_days)).isoformat()
    for fn in os.listdir(root) if os.path.isdir(root) else []:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", fn) and fn[:-5] < cutoff:
            try:
                paths.delete(os.path.join(root, fn))
            except OSError:
                pass


class JiraWorklog:
    def __init__(self, agent):
        self.a = agent
        self.cfg = agent.cfg
        self.ts = T.settings(self.cfg)
        self.condense_calls = 0  # model condense calls made by this instance (preview_exact counts them)
        self._snap = None  # the inputs one request works on while it runs (snapshot)

    @property
    def store(self):
        return self.a.store

    # ------------------------------------------------------------------ inbox directives (§5)
    def late_window(self, today=None):
        """The days the sender still handles: (first, last) = (today - late_days, today)."""
        return late_window(today, self.cfg)

    def handle_inbox(self, n):
        """True when the inbox line was a worklog directive (consumed here). A line that can't be used (an impossible
        date or time, a resend: of a day outside late_days) is kept in health jira_worklog.invalid_inbox with why."""
        today = common.workday(common.now(), self.cfg)
        d = T.parse_directive(n.get("raw") or n.get("text") or "", today)
        if not d:
            return False
        raw = n.get("raw") or n.get("text") or ""
        first, _ = self.late_window(today)
        if d["kind"] == "resend" and any(not first <= day <= today for day in d["days"]):
            d = {"kind": "invalid", "line": raw, "reason": "resend: takes a day from %s to %s" % (first, today)}
        if d["kind"] == "invalid":
            self._invalid_line(d.get("line") or raw, d.get("reason"))
            return True
        cal = load_cal()
        if d["kind"] == "resend":
            for day in d["days"]:
                sh = load_sheet(day)
                sh["resend"] = common.now_iso()
                for k in ("retry_at", "request_retry_at"):  # you asked for it now
                    sh.pop(k, None)
                save_sheet(day, sh)
            return True
        days = T.apply_directive(cal, d)
        if d["kind"] == "untime" and not days:
            self._invalid_line(raw, "it matched no time: entry of %s on %s" % (d["ticket"], d["days"][0]))
            return True
        common.write_json(cal_path(), cal)
        self.changed(days, today)
        return True

    def _invalid_line(self, line, reason=None):
        """An inbox directive that can't be used: kept (the last 5) in health jira_worklog.invalid_inbox with why."""
        h = self.a.health.setdefault("jira_worklog", {})
        line = (line or "")[:120] + (" (%s)" % reason if reason else "")
        h["invalid_inbox"] = (h.get("invalid_inbox") or [])[-4:] + [line]
        common.log("agent", "inbox line not applied: " + line)

    def changed(self, days, today=None):
        """Days whose calendar entries changed (a /cg:log line, a "Worklog note:" the extraction found): a day already
        messaged within late_days gets a "Corrected update" (debounced); one never sent (saved without Slack, or with
        nothing to send then) is composed again as a first message."""
        today = today or common.workday(common.now(), self.cfg)
        first, _ = self.late_window(today)
        for day in days:
            if not first <= day <= today:
                continue
            sh = load_sheet(day)
            if sh.get("status") in ("sent", "nudged"):
                sh["pending_correction"] = common.now_iso()  # debounced: sent >= 15 min after the last change
                save_sheet(day, sh)
            elif sh.get("status") in ("not_connected", "none"):
                sh["resend"] = common.now_iso()
                save_sheet(day, sh)

    # ------------------------------------------------------------------ extraction additions (§3)
    def current_lines(self, day, cands, first_ts):
        dd = self.store.day(day)
        out = {}
        gap = self.ts["block_gap_minutes"] * 60
        for t in cands:
            lst = (dd.get("worklog_lines") or {}).get(t) or []
            if lst and first_ts and (first_ts - common.parse_ts(lst[-1]["to"])).total_seconds() < gap:
                out[t] = lst[-1]["line"]
        return out

    def merge_extraction(self, day, res, evs):
        dd = self.store.day(day)
        gap = self.ts["block_gap_minutes"] * 60
        for wl in res.get("worklog_lines") or []:
            t, line = (wl.get("ticket") or "").upper(), " ".join((wl.get("line") or "").split())
            if not t or not line or common.is_placeholder(t):
                continue
            stamps = [common.parse_ts(e.get("ts")) for e in evs if e.get("_t") == t and e.get("ts")] or \
                     [common.parse_ts(e.get("ts")) for e in evs if e.get("ts")]
            stamps = [s for s in stamps if s]
            if not stamps:
                continue
            f, to = min(stamps), max(stamps)
            lst = dd.setdefault("worklog_lines", {}).setdefault(t, [])
            why = line_ok(line, t)
            if why:
                common.log("agent", "worklog line rejected (%s) for %s" % (why, t))
                if lst and (f - common.parse_ts(lst[-1]["to"])).total_seconds() < gap:
                    lst[-1]["to"] = max(to, common.parse_ts(lst[-1]["to"])).isoformat(timespec="seconds")
                continue
            if lst and (f - common.parse_ts(lst[-1]["to"])).total_seconds() < gap:
                lst[-1].update(line=line, to=max(to, common.parse_ts(lst[-1]["to"])).isoformat(timespec="seconds"))
            else:
                lst.append({"from": f.isoformat(timespec="seconds"), "to": to.isoformat(timespec="seconds"), "line": line})
            self.store.touch_day(day)
        entries = res.get("time_entries") or []
        if entries:
            cal = load_cal()
            before = json.dumps(cal.get("time") or {}, sort_keys=True, default=str)
            for te in entries:
                try:
                    dday = te.get("date") or day
                    _dt.date.fromisoformat(dday)
                    m = int(te.get("minutes") or 0)
                except (ValueError, TypeError):
                    continue
                if m <= 0 or m > T.MAX_MINUTES or not te.get("ticket") or common.is_placeholder(te["ticket"]):
                    continue
                st = te.get("start") if T.hhmm_ok(te.get("start")) else None  # 24:00 or 18:75: no start
                T.apply_directive(cal, {"kind": "time", "days": [dday], "start": st and st.zfill(5), "minutes": m,
                                        "ticket": te["ticket"].upper(), "text": " ".join((te.get("text") or "").split())})
            if json.dumps(cal.get("time") or {}, sort_keys=True, default=str) != before:  # an entry it hadn't yet
                common.write_json(cal_path(), cal)
                old = json.loads(before)
                self.changed(sorted(d for d, v in cal["time"].items() if old.get(d) != v))

    # ------------------------------------------------------------------ activity -> blocks (§2.1)
    def points(self, day, until=None, jira_comments=None):
        """The day's activity as intervals [(start, end, ticket|None)], cut to [day start, until): Claude Code turns
        (timesheet.active_intervals, per-turn ticket from agent.attribute), time-only sessions (their last named
        ticket; home-folder time without one stays unassigned), and the 15 minutes BEFORE each commit, Bruno run and
        Jira comment of mine (the work that led to it). Bruno file times count only for today: a file's last change
        says nothing about a past day. Placeholder tickets never count. The ticket is the one observed (`_t`); with
        Jira-aware attribution on, attribution() decides which ticket's worklog gets the minutes."""
        return [(i["start"], i["end"], i["observed"]) for i in self.intervals(day, until, jira_comments)]

    @contextlib.contextmanager
    def snapshot(self, stored=True, keep=False):
        """One request (a preview, a range, a decision) on one set of inputs: the calendar, the Jira read, the PR ledgers
        and branch tracking's records are read and checked when it begins and not again until it ends, so every day of a
        range is decided on the same evidence. What it works out from them (a day's timeline, what a day makes of a
        folder's selection) is shared inside it and dropped with it: nothing decided outlives a request. One inside
        another joins it. `stored`: use the stored timelines of unchanged days (worklogcache); False reads every day
        from its raw files. `keep`: store the timelines that had to be read, once the request is through: only for a
        command of yours that writes anyway, never for a view."""
        if self._snap is not None:
            yield self._snap
            return
        # A new request may see new raw events and HEAD history, even on the same agent.
        self._iv_memo, self._ctl_memo = {}, {}
        self._snap = {"days": {}, "folders": {}, "resolvers": {}, "decided": {}, "listed": {}, "stored": stored,
                      "new": {} if stored and keep else None}
        try:
            self._snap["cal"] = load_cal()
            yield self._snap
            if self._snap["new"]:
                worklogcache.keep(self._snap["new"])
        finally:
            self._snap = None

    def _there(self, path):
        """Whether a record is there: inside a request one listing of its folder answers for all of them, so the days and
        tickets without one cost nothing."""
        if not self._snap:
            return True  # opening it will tell
        folder, name = os.path.split(path)
        if folder not in self._snap["listed"]:
            self._snap["listed"][folder] = {os.path.normcase(fn) for fn in _names(folder)}
        return os.path.normcase(name) in self._snap["listed"][folder]

    def calendar(self):
        """Your calendar (leave, picks, `time:` lines): the running request's copy, else as it is now."""
        return self._snap["cal"] if self._snap else load_cal()

    def intervals(self, day, until=None, jira_comments=None):
        """points() with what attribution needs: [{"id", "kind" (turn | commit | bruno | comment), "start", "end",
        "observed" (the turn's `_t`), "explicit" (the ticket you named yourself, `_own`), "ctx" (the working context:
        the worktree, else the session), "session", "branch", "repo", and for a turn "asked", "turn" and "worked"
        (worktimeline)}]. Read once per JiraWorklog for the same day and window (a day's own build and the next day's
        carry-over in one range); callers get copies."""
        key = (day, until, json.dumps(jira_comments, sort_keys=True, default=str) if jira_comments else None)
        memo = self.__dict__.setdefault("_iv_memo", {})
        if key not in memo:
            memo[key] = self._intervals(day, until, jira_comments)
        return [dict(i) for i in memo[key]]

    def measure_again(self, day):
        """The day's files changed since this run read them: intervals() and controls() read them once more."""
        for name in ("_iv_memo", "_ctl_memo"):
            memo = self.__dict__.get(name) or {}
            for key in [k for k in memo if k[0] == day]:
                del memo[key]

    def controls(self, day, until=None):
        """The zero-minute events of the same window (worktimeline.controls): checkouts and the tickets you named, also
        of turns that measured no work. Read with intervals(), once; callers get copies."""
        self.intervals(day, until)
        return [dict(c) for c in self.__dict__.get("_ctl_memo", {}).get((day, until), ())]

    def _timeline(self, day):
        """(turns, controls) of the whole work day `day`: what intervals() and controls() cut to their window. Raw
        captured events only: no commit, run or comment, nothing of Jira, a PR or a pick."""
        snap = self._snap
        got = snap["days"].get(day) if snap else None
        if got is None:
            files, inputs, seen = worklogcache.raw(day), None, []
            if snap and snap["stored"] and (files["day"] or files["time"]):  # an empty day costs nothing to read
                snap["settings"] = snap.get("settings") or worklogcache.settings(self.cfg)
                inputs = worklogcache.key(day, files, self.cfg, snap["settings"])
                got = worklogcache.load(day, inputs, self.a.capture_rule)
            if got is None:
                keep = inputs is not None and snap["new"] is not None
                got = self._read_timeline(day, files, seen.extend if keep else None)
                if keep:
                    snap["new"][day] = worklogcache.entry(day, inputs, *got, *worklogcache.depends(seen, self.a.capture_rule))
            if snap:
                snap["days"][day] = got
        return got

    def _read_timeline(self, day, files, note=None):
        """_timeline() from the raw files' content (worklogcache.raw). A turn's `start` and `end` are not cut to the work
        day yet. `note`: see Agent.day_events. Whatever else this comes to read belongs in worklogcache.key or load."""
        from . import worktimeline as L
        start, end = common.day_bounds(day, self.cfg)
        tail, idle = T.time_params(self.cfg)
        evs = list(self.a.day_events(day, files, note))
        # time-only sessions (the worklog folder, the home folder itself): ticket via the session's last mentioned one
        for fn, data in files["time"].items():
            rows = []
            for line in (data or b"").decode("utf-8").splitlines():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
            sticky, named, own, intent = None, None, None, (None, ())
            words_at = None  # your own words' last turn: its answer (stop), else its start
            from .agent import CONTINUE_S, time_intent
            for r in sorted(rows, key=lambda r: r.get("ts") or ""):
                ts = common.parse_ts(r.get("ts"))
                if r.get("event") == "user-prompt":
                    if r.get("ticket") and not common.is_placeholder(r["ticket"]):
                        sticky = r["ticket"]  # the session's ticket observed (knowledge), never intent by itself
                    kind, t, refs = time_intent(r)
                    timely = bool(ts and words_at and 0 <= (ts - words_at).total_seconds() <= CONTINUE_S)
                    if kind in ("switch", "named"):
                        named = (t, kind)
                    if kind:
                        own, intent = t, (kind, tuple(refs))
                    elif named and sticky == named[0] and timely:
                        # a continuation of the ticket you named, within 30 minutes of that turn (agent.attribute's
                        # own-words chain): a plain mention, never a new switch
                        own, intent = named[0], ("named", ())
                    else:
                        own, intent = None, (None, ())
                    words_at = ts if own else None
                elif r.get("event") == "stop" and words_at and ts:
                    words_at = ts
                if sticky or r.get("where") == "home":  # worklog-system sessions without a ticket are not work
                    evs.append({"ts": r.get("ts"), "event": r.get("event"), "session_id": "time:" + fn, "_t": sticky,
                                "_own": own, "_intent": intent[0], "_refs": intent[1], "_ctx": "time:" + fn})
        evs = L.number(evs)
        nav = nav_turns(evs)
        ctls = L.controls(evs, start, end)
        worked = L.worked(evs, nav_command)
        # (the times number() read are not read again)
        evs = [dict(e, ts=e["_at"]) for e in evs if not (nav and e.get("_nav"))]

        def key(e):
            sid = e.get("session_id")
            return (e.get("_t"), e.get("_own"), e.get("_ctx") or "session:%s" % sid, sid, e.get("branch") or "",
                    e.get("repo_root") or "", e.get("_intent"), tuple(e.get("_refs") or ()),
                    e["_at"] if e.get("event") == "user-prompt" else None, e["_seq"])
        return [{"kind": "turn", "start": a, "end": b, "observed": k[0], "explicit": k[1], "ctx": k[2], "session": k[3],
                 "branch": k[4], "repo": k[5], "intent": k[6], "refs": list(k[7]), "asked": k[8],
                 "turn": "%s|%d" % (k[3], k[9]), "worked": worked.get((k[3], k[9]))}
                for a, b, k in T.active_intervals(evs, tail, idle, key=key)], ctls

    def _intervals(self, day, until=None, jira_comments=None):
        window = (day, until)
        start, end = common.day_bounds(day, self.cfg)
        until = min(until or end, end)
        pm = _dt.timedelta(minutes=self.ts["point_minutes"])
        turns, ctls = self._timeline(day)
        from . import localworklog
        cache = self._snap.setdefault("checkouts", {}) if self._snap else {}
        moves = localworklog.with_checkouts(turns, ctls, self.cfg, start, until, cache)
        self.__dict__.setdefault("_ctl_memo", {})[window] = moves
        iv = [dict(i) for i in turns]

        def before(ts, t, kind, conflicts=()):
            if ts and (t or conflicts):
                iv.append({"kind": kind, "start": ts - pm, "end": ts, "observed": t, "explicit": t, "ctx": None,
                           "session": None, "branch": "", "repo": "", "intent": kind, "refs": list(conflicts)})
        dd = self.store.day(day) if day in self.store.days or self._there(day_path(day)) else {}
        for c in dd.get("commits") or []:
            # The scanner stores one key. A saved subject can still reveal that the
            # commit concerned multiple tickets. Keep its window once for review.
            keys = common.find_tickets(c.get("subject"), self.cfg.get("ticket_prefixes"))
            conflict = keys if len(keys) > 1 and c.get("ticket") in keys else ()
            before(common.parse_ts(c.get("date")), None if conflict else c.get("ticket"), "commit", conflict)
        for b in (dd.get("outside") or {}).get("bruno") or []:
            before(common.parse_ts(b.get("ts")), b.get("ticket"), "bruno")
        broot = common.hp("bruno")
        if day == common.workday(common.now(), self.cfg):
            gen = (common.read_json(common.hp("data", "generated.json"), {}) or {}).get("files") or {}
            for t in os.listdir(broot) if os.path.isdir(broot) else []:
                if not re.fullmatch(r"[A-Z][A-Z0-9]{1,9}-\d+", t):
                    continue
                for fn in os.listdir(os.path.join(broot, t)):
                    if (gen.get("bruno/%s/%s" % (t, fn)) or {}).get("owner") == "engine":
                        continue
                    try:
                        before(_dt.datetime.fromtimestamp(os.path.getmtime(os.path.join(broot, t, fn))).astimezone(), t,
                               "bruno")
                    except OSError:
                        continue
        for c in jira_comments or []:
            before(common.parse_ts(c.get("time")), c.get("ticket"), "comment")
        out = []
        for i in iv:
            t = i["observed"]
            if t and common.is_placeholder(t):  # a configured example key is never work
                continue
            if i["explicit"] and common.is_placeholder(i["explicit"]):
                i["explicit"] = None
            a, b = max(i["start"], start), min(i["end"], until)
            if b > a:
                i.update(start=a, end=b, id="%s|%s|%s" % (i["kind"], i["session"] or i["observed"] or "",
                                                           a.isoformat(timespec="seconds")))
                out.append(i)
        return out

    # ------------------------------------------------------------------ Jira-aware attribution (worklogattr)
    def _attr_inputs(self):
        """The evidence the resolver reads, read and indexed once per JiraWorklog (one draft build, one preview, a
        range) and reused while its files hold the same content: the Jira read (worklogattr.Evidence) and your authored
        PRs (worklogattr.PRIndex: the PR ledgers and your branch unlinks in data/git/*/repo.json), so a hundred
        completed-ticket intervals read the PR ledgers once. Checked once per request (snapshot), by content: a file
        replaced by one of the same size and time is noticed."""
        from . import worklogattr as W
        memo = self.__dict__.setdefault("_attr_memo", {})
        if self._snap and self._snap.get("evidence"):
            return memo["ev"], memo["prs"]
        m, why = W.mode(self.cfg)
        tsig = _content(W.tickets_path())
        if memo.get("ev_sig") != (m, why, tsig):
            memo["ev"] = W.Evidence(self.cfg, blocked=why if m == "blocked" else None)
            memo["ev_sig"] = (m, why, tsig)
        d = common.hp("data", "activity")
        sig = []
        for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if fn.endswith(".json"):
                sig.append((fn, _content(os.path.join(d, fn))))
        gsig = []
        g = common.hp("data", "git")
        for name in sorted(os.listdir(g)) if os.path.isdir(g) else []:
            for fn in ("branches.json", "repo.json"):
                gsig.append((name, fn, _content(os.path.join(g, name, fn))))
        sig = (tuple(sig), tuple(x for x in gsig if x[1] == "repo.json"))  # your branch unlinks decide a PR's ticket too
        if memo.get("pr_sig") != sig:
            memo["prs"] = W.PRIndex(self.cfg)
            memo["pr_sig"] = sig
            memo["verified"] = {}
            self.ledger_reads = getattr(self, "ledger_reads", 0) + 1
        if memo.get("git_sig") != tuple(gsig):  # branch tracking's records changed: links and verifications again
            memo["git_sig"] = tuple(gsig)
            memo["links"], memo["verified"], memo["records"] = {}, {}, {}
        if self._snap:
            self._snap["evidence"] = True
        return memo["ev"], memo["prs"]

    def branch_link(self, branch, repo=None):
        """(ticket, how, mine) of a work branch from branch tracking's cached records (gittrack.branch_link: your
        /cg:branch link first, an unlink honoured, a linked worktree's repository's records too; no git call),
        memoized while those records are unchanged."""
        from . import gittrack
        self._attr_inputs()
        memo = self.__dict__["_attr_memo"].setdefault("links", {})
        k = (branch or "", common.norm_path(repo) if repo else "")
        if k not in memo:
            try:
                memo[k] = gittrack.branch_link(repo, branch, self.cfg, self._branch_records(repo))
            except Exception:  # noqa: an unreadable record: the branch name alone, as before
                common.log("agent", "branch link of %s failed: %s" % (branch, traceback.format_exc()))
                memo[k] = None
        return memo[k]

    def _branch_records(self, repo):
        """Branch tracking's records of the folder `repo`, read once for all its branches while they are unchanged. None
        for a linked worktree, whose repository's records count too: gittrack.branch_link reads both."""
        from . import gittrack
        records = self.__dict__["_attr_memo"].setdefault("records", {})
        if repo not in records:
            keys = gittrack.repo_keys(repo, self.cfg)
            records[repo] = gittrack.RepoData(keys[0]) if len(keys) == 1 else None
        return records[repo]

    def verified_branch(self, ticket, branch, repo=None):
        """Your own working branch of `ticket`: a commit of yours recorded on it for that ticket, a PR of yours from
        it, your /cg:branch link of it to that ticket, or (branch tracking) commits of yours on the branch whose ticket
        it is. A branch whose name merely contains the key is not verified (cached records only)."""
        from . import worklogattr as W
        b = W._norm_branch(branch)
        if not ticket or not b or not repo or b.startswith("detached@"):
            return False
        _, prs = self._attr_inputs()
        memo = self.__dict__["_attr_memo"].setdefault("verified", {})
        k = (ticket, b, common.norm_path(repo))
        if k not in memo:
            commits = (self.store.ticket(ticket).get("commits") or {}).values()
            ok = prs.verifies_branch(repo, b, ticket, commits)
            link = self.branch_link(b, repo) if not ok else None
            memo[k] = ok or bool(link and link[0] == ticket and link[2])
        return memo[k]

    def ticket_repos(self, ticket):
        """The repositories (folder keys) where `ticket` has a branch (branch tracking) or a recorded commit: where a
        PR of yours for it could be, so only their PR reads must be complete to prove there was none. Its record is read
        when a decision asks: a PR that proves the time by itself needs none."""
        return _Repos(lambda: self._ticket_repos(ticket))

    def _ticket_repos(self, ticket):
        from .gitcmd import repo_key
        if ticket not in self.store.tickets and not self._there(ticket_path(ticket)):
            return set()
        tk = self.store.ticket(ticket)
        out = {repo_key(c.get("repo_name") or "") for c in (tk.get("commits") or {}).values()
               if isinstance(c, dict) and c.get("repo_name")}
        g = tk.get("git") if isinstance(tk.get("git"), dict) else {}
        return out | set((g.get("repos") or {}).keys())

    def attribution(self, day, until=None, jira_comments=None):
        """Which Jira ticket gets each measured interval of `day` (worklogattr.Resolver): {"on", "mode", "why",
        "intervals" (rows: ticket, state allocated | held | pending, reason), "final", "blocks" (allocated), "held"}.
        "on" is true in modes on and blocked (measured, confirmed-only; blocked leaves every interval pending with the
        reason). Reads cached records only: no Jira, Git-host or model call, nothing written."""
        from . import worklogattr as W
        m, why = W.mode(self.cfg)
        with self.snapshot():
            ivs = self.intervals(day, until, jira_comments)
            if m == "off":
                return {"on": False, "mode": m, "why": why, "intervals": ivs}
            cal = self.calendar()
            carried = self._carried(day, {iv["ctx"] for iv in ivs if iv.get("ctx")}, cal)
            res = self._resolve(day, until, ivs, self.controls(day, until), carried)
        blocks, held = W.summarize(res["intervals"], T.time_params(self.cfg)[1])
        res.update(on=True, mode=m, why=why, blocks=blocks, held=held)
        return res

    def local_worklog(self, day, until):
        """Offline ledger. Reuse the timeline and carry limits, keep the provider decision separate."""
        from . import localworklog as H
        cal = self.calendar()
        ivs = self.intervals(day, until)
        contexts = {i["ctx"] for i in ivs if i.get("ctx")}
        link = H.cached_links(self.cfg)
        try:
            attr = self.attribution(day, until)
            mode = attr["mode"]
            ev = self._attr_inputs()[0] if mode != "off" else None
            official = attr["intervals"] if attr["on"] else ()
        except Exception:  # a broken provider cache cannot hide the local timeline
            mode, ev, official = "unknown", None, ()

        def earlier(d, _until, ctx, pair, previous):
            final = {}
            H.resolve(d, self.cfg, *pair, cal, carried={ctx: previous} if previous else {},
                      final=final, contexts=(ctx,), link=link)
            return {"final": final, "seen": [ctx]}

        carried = self._replay(day, contexts, cal, earlier)
        rows = H.resolve(day, self.cfg, ivs, self.controls(day, until), cal, carried=carried,
                         official=official, mode=mode, ev=ev, link=link)
        return H.summary(rows, self.manual_for(day, cal), day, self.cfg, ev, mode)

    def _resolve(self, day, until, ivs, ctls, carried):
        """worklogattr.Resolver.resolve() of a day's rows, folder by folder (a folder's decision never depends on
        another's), so what an earlier day already worked out for the carry-over is used again."""
        by = _by_context(ivs, ctls)
        rows, final, seen = [], {}, sorted(by, key=lambda c: c or "")
        for ctx in seen:
            got = self._decided(day, until, ctx, by[ctx], carried.get(ctx))
            rows += got["intervals"]
            final.update(got["final"])
        rows = [dict(r) for r in sorted(rows, key=lambda r: (r["start"], r.get("id") or ""))]
        return {"intervals": rows, "final": final, "seen": seen}

    def _decided(self, day, until, ctx, rows, carried):
        """Resolver.resolve() of the (intervals, controls) of one folder on `day`, given the selection an earlier day
        `carried` into it. Worked out once per request for the same folder, window and selection; rows outside any
        session (None: a commit, a run, a comment of yours) are not kept, as the comments are not part of the window."""
        from . import worklogattr as W
        snap, key = self._snap, None
        if ctx is not None:
            key = (day, until, ctx, _selection_key(carried, W))
            if key in snap["decided"]:
                return snap["decided"][key]
        r = snap["resolvers"].get(day)
        if r is None:
            r = snap["resolvers"][day] = self._resolver(day, self.calendar(), None)
        r.carried = {ctx: carried} if carried else None
        got = r.resolve(rows[0], rows[1], () if ctx is None else (ctx,))
        if key:
            snap["decided"][key] = got
        return got

    def _resolver(self, day, cal, carried):
        """worklogattr.Resolver for `day` on this JiraWorklog's shared inputs: the Jira read, your PRs, your picks,
        your verified branches, branch tracking's links, each ticket's repositories and the whole day's work (from when
        a ticket moved late counts, whichever window or folder is asked about)."""
        from . import worklogattr as W
        ev, prs = self._attr_inputs()
        return W.Resolver(self.cfg, day, ev=ev, prs=prs, cal=cal, carried=carried, verify=self.verified_branch,
                          link=self.branch_link, scope=self.ticket_repos,
                          work=lambda: (self.intervals(day), self.controls(day)))

    def _carried(self, day, contexts, cal):
        return self._replay(day, contexts, cal, self._decided)

    def _replay(self, day, contexts, cal, decide):
        """Replay only the requested contexts, oldest day first. Yesterday's final selection depends on which
        earlier picks are still inside today's window, so a day's selection is only used again for the same selection
        carried into it (_decided)."""
        from . import worklogattr as W
        remaining = W.settings(self.cfg)["carry_days"]
        if not contexts or not remaining:
            return {}
        date = _dt.date.fromisoformat(day)
        history = []
        for offset in range(1, min(CARRY_CAP_DAYS + 1, date.toordinal())):
            d = (date - _dt.timedelta(days=offset)).isoformat()
            try:
                worked, by = self._folders(d)
            except Exception:  # noqa: an unreadable day may contain a checkout, so stop looking further back
                common.log("agent", "attribution carry-over of %s failed: %s" % (d, traceback.format_exc()))
                break
            relevant = {c: rows for c, rows in by.items() if c in contexts}
            # a checkout or a pick for the folder counts on a day without work there too, without extending the window
            if relevant or (cal.get("active") or {}).get(d):
                history.append((d, relevant))
            if not worked and T.day_kind(d, cal, self.ts) not in ("workday", "half_day"):
                continue
            remaining -= 1
            if not remaining:
                break
        carried = {}
        for d, by in reversed(history):
            final, seen = {}, set()
            try:
                picked = bool((cal.get("active") or {}).get(d))
                for ctx in contexts if picked else by:  # a day without a pick says nothing about its other folders
                    got = decide(d, None, ctx, by.get(ctx) or ((), ()), carried.get(ctx))
                    final.update(got["final"])
                    seen.update(got["seen"])
            except Exception:  # noqa: don't carry a stale selection past a failed resolution
                common.log("agent", "attribution carry-over of %s failed: %s" % (d, traceback.format_exc()))
                final, seen = {}, set(by)
            # A context with no activity keeps its selection. One that lost its ticket must forget it.
            for ctx in seen:
                carried.pop(ctx, None)
            carried.update(final)
        return carried

    def _folders(self, day):
        """(whether the whole `day` measured any work, {folder: (its intervals, its controls)}), shared in a request."""
        got = self._snap["folders"].get(day)
        if got is None:
            self.intervals(day)  # read once, with controls()
            ivs = self._iv_memo[(day, None, None)]
            got = self._snap["folders"][day] = (bool(ivs), _by_context(ivs, self._ctl_memo[(day, None)]))
        return got

    def blocks(self, day, until=None, jira_comments=None, attr=None):
        """Activity blocks per ticket with their description lines. With Jira-aware attribution (`attr`, an
        attribution() result with "on"), the blocks are the allocated minutes only, per receiving ticket, described
        only by evidence from their allocated windows (measured_lines)."""
        if attr and attr.get("on"):
            return self.measured_lines(day, [dict(b, lines=[]) for b in attr["blocks"]])
        bl = T.interval_blocks(self.points(day, until, jira_comments), T.time_params(self.cfg)[1])
        lines = (self.store.day(day).get("worklog_lines") or {})
        gap = _dt.timedelta(minutes=self.ts["block_gap_minutes"])
        used = set()
        for b in bl:
            for k, ln in enumerate(lines.get(b["ticket"]) or []):
                f = common.parse_ts(ln["from"])
                if (b["ticket"], k) not in used and f and b["start"] - gap <= f <= b["end"] + gap:
                    b["lines"].append(ln["line"])
                    used.add((b["ticket"], k))
        # lines whose block fell outside the window still describe that ticket's nearest block
        for t, lst in lines.items():
            for k, ln in enumerate(lst):
                if (t, k) in used:
                    continue
                same = [b for b in bl if b["ticket"] == t]
                if same:
                    f = common.parse_ts(ln["from"])
                    min(same, key=lambda b: abs((b["start"] - f).total_seconds()))["lines"].append(ln["line"])
        # days from before worklog lines existed: the session summaries ("what I did") become raw notes for the
        # condense call, each on the ticket's nearest block
        dd = self.store.day(day)
        d0 = _dt.date.fromisoformat(day)
        for t, slot in (dd.get("tickets") or {}).items():
            if lines.get(t):
                continue
            same = [b for b in bl if b["ticket"] == t]
            for w in slot.get("what_i_did") or []:
                if not same or not w.get("text"):
                    continue
                try:
                    hh, mm = map(int, (w.get("time") or "12:00").split(":"))
                    at = _dt.datetime.combine(d0, _dt.time(hh, mm)).astimezone()
                except ValueError:
                    at = same[0]["start"]
                b = min(same, key=lambda b: abs((b["start"] - at).total_seconds()))
                b.setdefault("notes", []).append(w["text"])
        return bl

    def measured_lines(self, day, bl):
        """Description evidence for allocated blocks, in work order. A ticket's own worklog lines count only when
        their window overlaps the block's allocated windows (work that was pending, held or on another day never
        describes it). Time spent inspecting other work for the ticket is described by that work's lines only when they
        are plain investigation (inspection_line: no other ticket, no fix, change, test, deployment or PR claim), else
        by one neutral line. Session notes count only from the allocated windows. Never the ticket's older findings."""
        from .worklogattr import INSPECTED_LINE
        dd = self.store.day(day)
        lines = dd.get("worklog_lines") or {}
        slack = _dt.timedelta(minutes=2)

        def overlaps(ln, wins):
            f = common.parse_ts(ln.get("from"))
            to = common.parse_ts(ln.get("to")) or f
            return bool(f) and any(f <= e + slack and to >= s - slack for s, e in wins)
        for b in bl:
            t = b["ticket"]
            wins = b.get("alloc") or [(b["start"], b["end"])]
            got = [(common.parse_ts(ln["from"]), ln["line"]) for ln in lines.get(t) or [] if overlaps(ln, wins)]
            for s, e, obs in b.get("inspected") or []:
                found = False
                for o in obs:
                    for ln in lines.get(o) or []:
                        good = inspection_line(ln.get("line"), t) if overlaps(ln, [(s, e)]) else None
                        if good:
                            got.append((common.parse_ts(ln["from"]), good))
                            found = True
                if not found and not any(f and s - slack <= f <= e + slack for f, _ in got):
                    got.append((s, INSPECTED_LINE))
            got.sort(key=lambda p: p[0] or b["start"])
            for _, ln in got:
                if ln not in b["lines"]:
                    b["lines"].append(ln)
            if not lines.get(t):
                for w in ((dd.get("tickets") or {}).get(t) or {}).get("what_i_did") or []:
                    try:
                        hh, mm = map(int, (w.get("time") or "").split(":"))
                        at = common.workday_instant(day, "%02d:%02d" % (hh, mm), self.cfg)
                    except ValueError:
                        continue
                    if w.get("text") and any(s - slack <= at <= e + slack for s, e in wins):
                        b.setdefault("notes", []).append(w["text"])
            b.pop("inspected", None)
        return bl

    # ------------------------------------------------------------------ descriptions (§3)
    def fallback(self, ticket):
        tk = self.store.ticket(ticket)
        items = sorted((tk.get("items") or {}).values(), key=lambda i: (i.get("date") or "", i.get("time") or ""), reverse=True)
        for i in items:
            if i.get("kind") in ("finding", "root_cause", "fix", "how_it_works"):
                title = (i.get("title") or "").rstrip(".")
                cand = "Worked on %s: %s." % (ticket, title[:1].lower() + title[1:])
                if not line_ok(cand, ticket) and words(cand) <= 25 and not re.search(r"\d|[+/:=]", title):
                    return cand
        return "Worked on %s." % ticket

    def describe(self, entries, condense="model", facts=None, day=None, measured=False):
        """Fill e['desc']: manual text | single line | joined lines (<= 30 words) | a condensed line when notes need
        condensing or Jira facts of the day (my comments, my status moves) belong in an entry.
        condense: "model" (True) = cached condensed lines, one batched model call for the rest (then cached) |
        "cache" = cached lines only; an entry still to condense keeps its joined text and gets pending_condense |
        False = no condensing. The cache (per `day`) is keyed by a hash of each entry's condense input.
        measured (Jira-aware attribution): only the entry's own allocated evidence describes it. A condensed line that
        claims more than that evidence (unsupported_claims) is not used, and an entry with nothing to describe it gets
        ADD_DESCRIPTION and needs_description (never the ticket's older findings: fallback() is the earlier mode's)."""
        if condense is True:
            condense = "model"
        jf = self._facts_per_entry(entries, facts)
        need, evidence = [], {}
        for i, e in enumerate(entries):
            if e.get("manual"):
                e["desc"] = e.get("text") or ""
                continue
            ls = []
            for l in e.get("lines") or []:
                if l not in ls:
                    ls.append(l)
            evidence[i] = " | ".join(ls + list(e.get("notes") or []) + list(jf.get(i) or []))
            if not ls and e.get("notes"):
                e["desc"] = "" if measured else self.fallback(e["ticket"])
                need.append((i, e["ticket"], [common.truncate(x, 600) for x in e["notes"][:6]]))
            elif not ls:
                e["desc"] = "" if measured else self.fallback(e["ticket"])
                if jf.get(i):
                    need.append((i, e["ticket"], []))
            elif len(ls) == 1 and not jf.get(i):
                e["desc"] = ls[0]
            elif words(" ".join(ls)) <= 30 and not jf.get(i):
                e["desc"] = " ".join(x if x.endswith(".") else x + "." for x in ls)
            else:
                e["desc"] = " ".join(ls) if words(" ".join(ls)) <= 30 else ls[0]
                need.append((i, e["ticket"], ls))
        if need and condense in ("model", "cache"):
            rows = {}
            for i, t, ls in need:
                row = "%s: %s" % (t, " | ".join(ls) or "(no notes)")
                if jf.get(i):
                    row += "\n   Jira today: " + " | ".join(jf[i])
                rows[i] = row
            cache = (common.read_json(condense_path(day), {}) or {}) if day else {}
            lines = cache.get("rows") if isinstance(cache.get("rows"), dict) else {}
            missing = []
            for i in rows:
                hit = lines.get(_row_key(rows[i]))
                if not isinstance(hit, dict):
                    missing.append(i)
                elif hit.get("text") and not (measured and unsupported_claims(hit["text"], evidence[i])):
                    entries[i]["desc"] = hit["text"]  # a cached "text": null = nothing usable: the joined text stays
            if missing and condense == "model":
                self._condense(entries, rows, missing, lines, day, evidence if measured else None)
            elif missing:
                for i in missing:
                    entries[i]["pending_condense"] = True
        for e in entries:
            if e.get("manual"):
                continue
            if line_ok(e.get("desc"), e["ticket"]):
                e["desc"] = "" if measured else self.fallback(e["ticket"])
            if measured and not e["desc"]:
                e["desc"], e["needs_description"] = ADD_DESCRIPTION, True
        return entries

    def _condense(self, entries, rows, missing, lines, day, evidence=None):
        """One batched model call for the entries in `missing`; every answer (or "nothing usable") is cached. Your own
        wording (style_examples) leads the input as examples only. With `evidence` (measured mode) an answer that
        claims more than its entry's evidence is rejected like a malformed one."""
        try:
            ex = style_examples(self.cfg, day)
            head = "Style examples (wording only; take no facts from them):\n%s\n\nEntries:\n" % "\n".join(
                "- " + x for x in ex)
            stdin = head + "\n".join("%d. %s" % (i, rows[i]) for i in missing)
            out, cost = extract.call_claude("worklog_condense", stdin, self.cfg, timeout=WORDING_S)
            self.condense_calls += 1
            self._cost("describe", cost)
        except Exception as ex:  # noqa: joined lines stay (and nothing is cached: the next build tries again)
            common.log("agent", "condense failed: %r" % ex)
            return
        got = {}
        for d in out.get("descriptions") or []:
            k = d.get("i")
            if not (isinstance(k, int) and k in missing):
                continue
            why = line_ok(d.get("text"), entries[k]["ticket"])
            if not why and evidence is not None:
                extra = unsupported_claims(d.get("text"), evidence.get(k, ""))
                why = "claims %s the evidence doesn't show" % ", ".join(extra) if extra else None
            if why:
                common.log("agent", "condensed line rejected (%s): %s" % (why, common.truncate(d.get("text"), 200)))
            else:
                got[k] = d["text"].strip()
                entries[k]["desc"] = got[k]
        if not day:
            return
        at = common.now_iso()
        for i in missing:
            lines[_row_key(rows[i])] = {"ticket": entries[i]["ticket"], "text": got.get(i), "at": at}
        try:
            common.write_json(condense_path(day), {"day": day, "rows": lines})
        except Exception:  # a cache that can't be written costs a model call next time, nothing more
            common.log("agent", "condense cache not written: " + traceback.format_exc())

    def _facts_per_entry(self, entries, facts):
        """Jira facts of the day -> {entry index: ["my comment: <snippet>", "status moved to READY FOR TESTING"]}.
        Only what you did: your comments and your own status moves (a move by someone else is not your work)."""
        out = {}
        if not facts:
            return out
        items = [(f["ticket"], f["time"], "my comment: " + common.truncate(f.get("text") or "", 160)) for f in facts.get("comments") or []]
        items += [(f["ticket"], f["time"], "status moved to %s" % f.get("to"))
                  for f in facts.get("status_changes") or [] if f.get("mine")]
        for t, ts, text in items:
            cand = [i for i, e in enumerate(entries) if e["ticket"] == t and not e.get("manual")]
            if not cand:
                continue
            at = common.parse_ts(ts)
            best = cand[-1]
            for i in cand:
                if any(s - _dt.timedelta(minutes=20) <= at <= e + _dt.timedelta(minutes=20) for s, e in entries[i].get("spans") or []
                       if s and e):
                    best = i
                    break
            out.setdefault(best, []).append(text)
        return out

    def _cost(self, what, cost):
        h = self.a.health.setdefault("jira_worklog", {})
        day = common.workday(common.now(), self.cfg)
        c = h.setdefault("cost", {}).setdefault(day, {})
        c[what] = round(c.get(what, 0) + float(cost or 0), 4)
        for d in list(h["cost"]):
            if d < (_dt.date.fromisoformat(day) - _dt.timedelta(days=14)).isoformat():
                del h["cost"][d]

    # ------------------------------------------------------------------ compose (§2, §4, §7.2)
    def manual_for(self, day, cal):
        return [dict(m) for m in ((cal.get("time") or {}).get(day) or []) if not common.is_placeholder(m.get("ticket"))]

    def fact_tickets(self, blocks, manual):
        return sorted({b["ticket"] for b in blocks if b.get("ticket")} | {m["ticket"] for m in manual})

    def attribution_tickets(self, day):
        """Tickets the Jira read for attribution should cover besides yours in a development status: every ticket
        observed or named in the day's work (so a colleague's ticket is known to be someone else's)."""
        out = set()
        for i in self.intervals(day):
            for t in (i.get("observed"), i.get("explicit")):
                if t and not common.is_placeholder(t):
                    out.add(t)
        return sorted(out)

    def build(self, day, send_day=None, *, until=_AUTO, facts="live", condense="model", correction=False, delivery=True,
              facts_by=float("inf")):
        """The 20:00 message: the one builder the sender and every preview call.
        until: activity up to then (default: now for the current work day, the whole day otherwise).
        facts: "live" = one read-only jira-evening job (the sender) | "recent" = the evening-facts cache when it was
        fetched within FACTS_REUSE_S, else live (a Slack retry) | "cached" = the latest evening-facts cache, no call
        (a preview) | None = no Jira. Only when mcp.jira.enabled; they add my Jira comments as activity points and
        subtract time already logged in Jira. facts_by: when a live read must be over (time.monotonic()).
        condense: "model" | "cache" | False, see describe().
        -> T.compose's result ("kind", "text", "entries", "note", "target", "tracked", ...) with the public pass and
        the delivery-check block applied to "text", plus "facts" (bool), "facts_at" (ISO time of the Jira data or
        None), "facts_source" ("live" | "cached" | None), "pending_condense" (bool; entries carry it too),
        "delivery" (the block or "") and "blocks" (the activity blocks it was built from)."""
        now = common.now()
        send_day = send_day or common.workday(now, self.cfg)
        if until is _AUTO:
            until = now if day == send_day else None
        cal = self.calendar()
        attr = self.attribution(day, until)
        bl = self.blocks(day, until, attr=attr)
        manual = self.manual_for(day, cal)
        fx, facts_at, source = None, None, None
        if facts and mcpjobs.enabled(self.cfg, "jira") and configstore.on(self.cfg, "mcp.jira.evening"):
            tickets = self.fact_tickets(bl, manual)
            rec = evening_cache(day) if tickets and facts == "recent" else {}
            fetched = common.parse_ts(rec.get("fetched_at"))
            if rec.get("facts") is not None and fetched and (now - fetched).total_seconds() <= FACTS_REUSE_S:
                fx, facts_at, facts = rec["facts"], rec["fetched_at"], "cached"  # a retry minutes later: no new call
            elif tickets and facts in ("live", "recent"):
                facts = "live"
                try:
                    with extract.until(facts_by):
                        fx = mcpjobs.jira_evening(day, tickets, self.cfg, self.a.health)
                    facts_at = common.now_iso()
                    self.a.health.setdefault("jira_worklog", {})["jira_facts"] = facts_at
                    self._facts_retry_done(day)
                except mcpjobs.JobError as ex:
                    common.log("agent", "jira evening facts skipped: %s" % ex)
                    self.a.health.setdefault("jira_worklog", {})["jira_skipped"] = "%s %s" % (common.now_iso(), ex)
                    self._facts_retry_note(day, ex)
                except Exception:
                    common.log("agent", "jira evening facts failed: " + traceback.format_exc())
            elif tickets and facts == "cached":
                rec = evening_cache(day) if self._there(evening_path(day)) else {}
                fx, facts_at = rec.get("facts"), rec.get("fetched_at")
            if fx:
                source = facts
            else:
                fx = facts_at = None
        already = []
        if fx:
            if fx.get("comments"):  # my Jira comments are activity too: decide again with them (else nothing changed)
                attr = self.attribution(day, until, fx.get("comments"))
                bl = self.blocks(day, until, fx.get("comments"), attr=attr)
            per = {}
            for w in fx.get("worklogs") or []:
                per[w["ticket"]] = per.get(w["ticket"], 0) + int(w.get("minutes") or 0)
            already = sorted(per.items())

        attributed = bool(attr.get("on"))
        # Day totals outlive raw sessions. Never add a second copy of the same activity to live blocks.
        retained = 0
        if not attr.get("intervals") and not any(not b.get("ticket") for b in bl):
            other = self.store.day(day).get("other") or {}
            retained = sum(int(v.get("minutes") or 0) for v in other.values() if isinstance(v, dict))

        def fill(entries):
            self.describe(entries, condense=condense, facts=fx, day=day, measured=attributed)
        res = T.compose(day, send_day, bl, manual, cal, self.ts, already=already, correction=correction, describe=fill,
                        placeholders=common.placeholder_tickets(self.cfg), measured=attributed,
                        unassigned_minutes=retained, held=attr.get("held") if attributed else None)
        if res["kind"] == "nudge" and day != send_day:
            res = {"kind": "none", "reason": "nothing tracked (a late nudge is not sent)"}
        res["delivery"] = ""
        if res.get("kind") == "message":
            res["text"] = redact(res["text"], mode="public")
            if delivery:
                try:  # after the closing note; the Jira entries above stay exactly as composed
                    day_tickets = sorted({e["ticket"] for e in res.get("entries") or [] if e.get("ticket")} |
                                         {t for t in (self.store.day(day).get("tickets") or {}) if not common.is_placeholder(t)})
                    res["delivery"] = delivery_block(self.store, day_tickets)
                    if res["delivery"]:
                        res["text"] = res["text"] + "\n\n" + res["delivery"]
                except Exception:
                    common.log("agent", "delivery check block failed: " + traceback.format_exc())
        res.update(facts=bool(fx), facts_at=facts_at, facts_source=source, blocks=bl, until=until,
                   pending_condense=any(e.get("pending_condense") for e in res.get("entries") or []),
                   attribution={"on": attributed, "mode": attr.get("mode") or ("on" if attributed else "off"),
                                "why": attr.get("why") or "", "held": attr.get("held") or [],
                                "intervals": [_attr_row(r) for r in attr.get("intervals") or []] if attributed else []})
        return res

    # ------------------------------------------------------------------ evening facts retry (server still connecting)
    def _facts_retries(self):
        h = self.a.health.setdefault("jira_worklog", {})
        if not isinstance(h.get("facts_retry"), dict):
            h["facts_retry"] = {}
        return h["facts_retry"]

    def _facts_retry_note(self, day, ex, now=None):
        """A transient failure (the Jira server still "pending", or no time left before the message) keeps the day for a
        later tick of the same work day; a hard failure (signed out, budget, an error) is not retried, so it spends
        nothing more."""
        rt = self._facts_retries()
        if not getattr(ex, "transient", False):
            rt.pop(day, None)
            return
        row = rt.get(day) if isinstance(rt.get(day), dict) else {}
        at = (now or common.now()).isoformat(timespec="seconds")
        rt[day] = {"attempts": int(row.get("attempts") or 0) + 1, "at": at, "error": str(ex)[:200]}

    def _facts_retry_done(self, day):
        self._facts_retries().pop(day, None)

    def retry_facts(self, now=None):
        """Evening facts only (data/jira/_evening/<day>.json, read by the worklog preview, progress and the ticket map)
        for a day whose 20:00 Jira job found the server still connecting: at most FACTS_RETRIES attempts in all,
        FACTS_RETRY_GAP_S apart, only during that same work day, within the daily MCP budget. The message already
        sent is not sent again. -> attempts made (0 or 1)."""
        now = now or common.now()
        today = common.workday(now, self.cfg)
        rt = self._facts_retries()
        for day in sorted(rt):
            row = rt[day] if isinstance(rt[day], dict) else {}
            if day != today or int(row.get("attempts") or 0) >= FACTS_RETRIES:
                rt.pop(day, None)  # the evening is over, or the attempts are spent
                continue
            last = common.parse_ts(row.get("at"))
            if last and (now - last).total_seconds() < FACTS_RETRY_GAP_S:
                continue
            if not (mcpjobs.enabled(self.cfg, "jira") and configstore.on(self.cfg, "mcp.jira.evening")):
                rt.pop(day, None)
                continue
            tickets = self.fact_tickets(self.blocks(day), self.manual_for(day, load_cal()))
            if not tickets:
                rt.pop(day, None)
                continue
            h = self.a.health.setdefault("jira_worklog", {})
            try:
                mcpjobs.jira_evening(day, tickets, self.cfg, self.a.health)
                h["jira_facts"] = common.now_iso()
                rt.pop(day, None)
            except mcpjobs.JobError as ex:
                common.log("agent", "jira evening facts retry skipped: %s" % ex)
                h["jira_skipped"] = "%s %s" % (common.now_iso(), ex)
                self._facts_retry_note(day, ex, now)
            except Exception:
                common.log("agent", "jira evening facts retry failed: " + traceback.format_exc())
                rt.pop(day, None)
            return 1
        return 0

    def compose(self, day, send_day=None, correction=False, use_jira=True, until=None, describe=True):
        """build() without the delivery block (the Jira part only); kept for older callers."""
        return self.build(day, send_day, until=until, facts="live" if use_jira else None,
                          condense="model" if describe else False, correction=correction, delivery=False)

    def preview(self, day, send_day=None, delivery=True):
        """What the sender would send for `day` now, from the cached Jira facts and cached condensed lines: no Jira
        call, no model call, nothing written. Entries still to condense carry pending_condense. `delivery`: see build()."""
        with self.snapshot():
            return self.build(day, send_day, facts="cached", condense="cache", delivery=delivery)

    # ------------------------------------------------------------------ schedule (§10)
    def send_time(self, day):
        h, m = map(int, self.ts["send_at"].split(":"))
        return _dt.datetime.combine(_dt.date.fromisoformat(day), _dt.time(h, m)).astimezone()

    def _stuck(self, sh, now):
        """The day's last version was composed at least STUCK_S ago and its send never finished (no answer from Slack
        was saved: a shutdown or a stopped run between "composed" and the send). -> that version, or None."""
        if sh.get("status") != "composed" or isinstance(sh.get("early_resend"), dict):
            return None  # an early resend stopped mid-send: due as its evening message, not as a stuck one
        vs = sh.get("versions") or []
        v = vs[-1] if vs and isinstance(vs[-1], dict) else None
        if not v or v.get("slack") is not None:
            return None
        at = common.parse_ts(v.get("at"))
        return v if at and (now - at).total_seconds() >= STUCK_S else None

    def message_due(self):
        """A run may send something now: a day is due, the worklog is on and the recorder isn't paused."""
        return bool(self.ts.get("enabled", True) and not os.path.exists(common.wl("PAUSED")) and self.due_days())

    def no_time(self):
        """This run has too little time left before the scheduler's stop to prepare, word and send a message."""
        return self.a.no_time_for(MESSAGE_S)

    def due_days(self, now=None):
        """[(day, why)] to compose (and send) now, oldest first. why: first | retry (a failed send, or one that never
        finished) | resend | correction. Today waits for send_at, except a resend: (sent then, and the day keeps its
        evening message). After a failed try the day waits (RETRY_MIN), but its own message never waits for a request's
        next try."""
        now = now or common.now()
        today = common.workday(now, self.cfg)
        since = (self.a.health.get("jira_worklog") or {}).get("active_from") or today
        out = []
        for k in range(int(self.ts["late_days"]), -1, -1):
            day = (_dt.date.fromisoformat(today) - _dt.timedelta(days=k)).isoformat()
            if day < since:
                continue
            sh = load_sheet(day)
            if day == today and now < self.send_time(day) and not sh.get("resend"):
                continue
            owed = self._owed(day, sh, now)
            if _waiting(sh, now, request=not owed):
                continue
            if sh.get("resend"):
                out.append((day, "resend"))
            elif sh.get("status") == "composed" and isinstance(sh.get("early_resend"), dict):
                out.append((day, "first"))  # an early resend stopped mid-send: the evening message is still owed
            elif sh.get("pending_correction"):
                pc = common.parse_ts(sh["pending_correction"])
                if (now - pc).total_seconds() >= self.ts["correction_debounce_minutes"] * 60:
                    out.append((day, "correction"))
            elif owed:
                out.append((day, "retry" if sh.get("status") == "failed" and sh.get("attempts") else "first"))
            elif int(sh.get("attempts") or 0) < len(RETRY_MIN) and self._stuck(sh, now) and not _maybe_sent(sh):
                out.append((day, "correction" if self._stuck(sh, now).get("why") == "correction" else "retry"))
        return out

    def _owed(self, day, sh, now):
        """The day's own message is still to go out: from send_at on, until its tries are used up."""
        return (sh.get("status") in (None, "", "failed") and int(sh.get("attempts") or 0) <= len(RETRY_MIN)
                and now >= self.send_time(day))

    def _stop_if_lost(self):
        """LockLost when another run took the agent lock over: it owns the sheets now, and sends what is due."""
        lock = getattr(self.a, "lock", None)
        if lock is not None and not lock.held():
            from .agent import LockLost
            raise LockLost("another run took the agent lock over")

    def _pre_send_read(self):
        """The attribution read right before a day's first message is built (KBJobs.pre_send_read), so its afternoon
        isn't left "waiting for a Jira read". -> jobs run (0 or 1)."""
        jobs = getattr(self.a, "jobs", None)
        if jobs is None:
            return 0
        try:
            return jobs.pre_send_read()
        except Exception:
            common.log("agent", "pre-send attribution read failed: " + traceback.format_exc())
            return 0

    def tick(self):
        if not self.ts.get("enabled", True):
            return
        h = self.a.health.setdefault("jira_worklog", {})
        h.setdefault("active_from", common.workday(common.now(), self.cfg))
        sstate = slack.state(self.cfg)
        if sstate == "ready":
            h.pop("slack", None)
            h.pop("slack_note", None)
        else:  # shown by doctor / health; never a SessionStart warning
            h["slack"] = sstate
            h["slack_note"] = slack.OFF_NOTE if sstate == "off" else slack.NOT_CONNECTED_NOTE
        self._review_uncertain(h)
        try:  # evidence that came in since a message: your PRs, a Jira read, a branch link
            self.check_settled()
        except Exception:
            common.log("agent", "settled-time check failed: " + traceback.format_exc())
        due = self.due_days()
        if not due:
            try:
                self.retry_facts()
            except Exception:
                common.log("agent", "evening facts retry failed: " + traceback.format_exc())
            return
        read = False
        from .agent import LockLost
        for day, why in due:  # one day that fails never holds back the others
            self._stop_if_lost()
            if os.path.exists(common.wl("PAUSED")):  # paused during this run: the rest stays due
                return
            if self.no_time():  # a send that the scheduler's stop cut off could reach you twice
                self.a.deferred("the message of %s" % day, "this run is nearly over")
                return
            start = time.monotonic()  # nothing read before the message can hold it up for longer than PREPARE_S
            ready = min(start + PREPARE_S, self.a.hard_deadline - WORDING_S - SEND_S)
            try:
                if why in ("first", "resend"):  # make the lines current before composing
                    try:
                        with extract.until(start + (ready - start) / 2):
                            self.a.run_extractions(only_day=day, any_size=True)
                    except Exception:
                        common.log("agent", "pre-send extraction failed: " + traceback.format_exc())
                if why == "first" and not read:
                    read = True
                    with extract.until(ready):
                        self._pre_send_read()
                self._note_stuck(day, h)
                self.run_day(day, why, facts_by=ready)
            except LockLost:
                raise
            except Exception:
                self._compose_failed(day, why, traceback.format_exc(), h)

    def _compose_failed(self, day, why, tb, h):
        """A day whose message could not be composed: counted and tried again like a failed send (RETRY_MIN; a retry
        reuses the evening Jira data of the last 30 minutes). A request (resend, correction) has its own tries and is
        dropped after 4; while the day's own message is still to go out, a resend is that message. Health says so."""
        err = tb.strip().splitlines()[-1][:200]
        common.log("agent", "worklog of %s failed: %s" % (day, tb))
        sh = load_sheet(day)
        sh["last_error"] = err
        if why in ("first", "retry") or self._owed(day, sh, common.now()):
            sh["status"] = "failed"
            _try_later(sh)
        else:  # a resend or correction request: dropped after 4 tries; the day's own message is not held back
            _try_later(sh, request=True)
            if sh["request_attempts"] >= 4:
                for k in ("resend", "pending_correction") + TRIES[True]:
                    sh.pop(k, None)
        save_sheet(day, sh)
        h["send_warning"] = "%s: the message could not be composed (%s); details in agent.log" % (day, err[:120])

    def _note_stuck(self, day, h):
        """A day whose send never finished: count the try (at most 4, like a failed send) and say so in health."""
        now = common.now()
        sh = load_sheet(day)
        v = self._stuck(sh, now)
        if not v:
            return
        sh["attempts"] = int(sh.get("attempts") or 0) + 1
        save_sheet(day, sh)
        h["interrupted"] = {"day": day, "composed_at": v.get("at"), "retried_at": now.isoformat(timespec="seconds")}
        if v.get("sending_at", "") is None:  # recorded as never handed to Slack
            h["send_warning"] = "%s: the message composed at %s was not sent (the run stopped before); sending it now" % (
                day, common.hhmm(v.get("at")))
        else:
            h["send_warning"] = ("%s: the message composed at %s may not have been sent (the run stopped before Slack "
                                 "answered); sending it again, so you may get it twice" % (day, common.hhmm(v.get("at"))))
        common.log("agent", "worklog of %s: composed at %s but not sent; sending again" % (day, v.get("at")))

    def _settled(self, day, cutoff, pending, kept):
        """(minutes still pending, minutes the evidence there is now gives to a ticket) in the work the message covered,
        when it left `pending` minutes waiting and kept `kept` out of Jira in all. Pending time that is now kept out for
        good (no PR was opened) settled nothing worth a message."""
        comments = (evening_cache(day).get("facts") or {}).get("comments")  # as the message's build had them
        held = self.attribution(day, cutoff, comments).get("held")
        left = pending_minutes(held)
        return left, min(pending - left, kept - kept_minutes(held))

    def check_settled(self, now=None):
        """A day already messaged (within late_days) whose message left time pending that evidence read since has
        given to a ticket (a Jira read, a PR of yours, a branch link) gets one "Corrected update" through the debounced
        correction path. The day is compared up to its message's own cutoff, so later work doesn't count. It takes
        worklogrefresh.SETTLE_MIN minutes that a ticket now gets: pending time that ends up kept out is no news, and
        leaves the day's one correction unspent. Cached records only: no Jira or Git-host call. A day whose work and
        evidence are as they were at the last check is not decided again. The sheet keeps `settle_correction` (one a
        day) and `settlement`: {"id", "of" (the version corrected), "cutoff", "before", "after" (minutes pending), "kept"
        (minutes the message kept out), "gained", "marked_at", "state" marked | composed | sent | failed | uncertain |
        replaced | dropped}. -> the days marked."""
        from . import worklogattr as W, worklogrefresh as R
        if not W.active(self.cfg):
            return []
        first, today = self.late_window(common.workday(now or common.now(), self.cfg))
        waiting = []
        d = _dt.date.fromisoformat(first)
        while d.isoformat() <= today:
            day, d = d.isoformat(), d + _dt.timedelta(days=1)
            sh = load_sheet(day)
            vs = sh.get("versions") or []
            v = vs[-1] if vs and isinstance(vs[-1], dict) else {}
            cutoff = common.parse_ts(v.get("cutoff") or v.get("at"))
            if cutoff and sh.get("status") in ("sent", "nudged") and int(sh.get("pending_minutes") or 0) > 0 and not (
                    sh.get("pending_correction") or sh.get("resend") or sh.get("settle_correction")):
                waiting.append((day, sh, v, cutoff))
        seen = self.a.state.get("worklog_settle")
        seen = {k: x for k, x in seen.items() if k >= first} if isinstance(seen, dict) else {}
        self.a.state["worklog_settle"] = seen
        if not waiting:
            return []
        evidence, work, out = R.evidence(self.cfg), R.work(self.a, [w[0] for w in waiting]), []
        for day, sh, v, cutoff in waiting:
            token = R.digest([evidence, work[day]["rev"], v.get("v"), cutoff])
            if seen.get(day) == token:
                continue
            before = int(sh["pending_minutes"])
            kept = int(sh.get("kept_minutes") or before)  # a sheet of an earlier version knows its pending time only
            after, gained = self._settled(day, cutoff, before, kept)
            seen[day] = token
            if gained < R.SETTLE_MIN:
                continue
            at = common.now_iso()
            sh["settlement"] = {"id": R.digest([day, v.get("v"), cutoff]), "of": v.get("v"), "state": "marked",
                                "cutoff": cutoff.isoformat(timespec="seconds"), "before": before, "after": after,
                                "kept": kept, "gained": gained, "marked_at": at}
            sh["pending_correction"] = sh["settle_correction"] = at  # one per day
            save_sheet(day, sh)
            out.append(day)
        return out

    def _review_uncertain(self, h):
        """An automatic correction whose send never got an answer may have reached you: it is not sent again. The day
        goes back to the message it has, and health says how to send it once more. The same when a message's last try
        got no answer: that try counts as failed."""
        first, today = self.late_window()
        d = _dt.date.fromisoformat(first)
        while d.isoformat() <= today:
            day, d = d.isoformat(), d + _dt.timedelta(days=1)
            sh = load_sheet(day)
            v = self._stuck(sh, common.now())
            if v and _maybe_sent(sh):
                v["slack"] = {"ok": False, "uncertain": True, "error": "the run stopped before Slack answered"}
                self._uncertain(day, sh, h)
            elif v and int(sh.get("attempts") or 0) >= len(RETRY_MIN):
                v["slack"] = {"ok": False, "error": "the run stopped before Slack answered"}
                sh.update(status="failed", attempts=len(RETRY_MIN) + 1)
                save_sheet(day, sh)
                h["send_warning"] = ("%s: the message composed at %s may not have been sent (the run stopped before Slack "
                                     "answered), and it was the last try; `resend: %s` sends it once more" % (
                                         day, common.hhmm(v.get("at")), day))

    def _uncertain(self, day, sh, h):
        sh["settlement"]["state"] = "uncertain"
        sh.update(status=sh["settlement"].get("was") or "sent", attempts=0)
        save_sheet(day, sh)
        h["send_warning"] = ("%s: Slack did not confirm the corrected update, so it may or may not have arrived; it is not "
                             "sent again by itself. To send it once more, add `resend: %s` with /cg:log" % (day, day))
        common.log("agent", "worklog of %s: the corrected update is unconfirmed; left for you" % day)

    def _settlement(self, sh, why):
        """The settlement this run sends, when nothing else asked for the correction, else None. A line of yours that came
        in meanwhile moved `pending_correction` on: that correction is yours."""
        st = sh.get("settlement") if isinstance(sh.get("settlement"), dict) else None
        if not st:
            return None
        if why == "correction":
            asked = sh.get("pending_correction")
            return st if st.get("state") in ("marked", "composed") and asked in (None, st.get("marked_at")) else None
        return st if why == "retry" and st.get("state") in ("failed", "composed") else None

    def run_day(self, day, why, send=True, facts_by=float("inf")):
        """Compose and send `day`. why: first | retry (a failed send again: reuses the evening facts fetched within
        FACTS_REUSE_S) | resend | correction. A resend of today before send_at sends the day so far and leaves the
        day's status as it was, so its evening message still goes out at send_at. An automatic correction
        (check_settled) is sent at most once: not when its reason is gone by now, and not again when Slack may have it.
        facts_by: see build(). A run that has no time left for the send once it is composed changes nothing: the day
        stays due, and the next run sends it."""
        self._stop_if_lost()
        sh = load_sheet(day)
        auto = self._settlement(sh, why)
        if auto and why == "correction" and self._settled(day, common.parse_ts(auto["cutoff"]), auto["before"], auto["kept"])[
                1] < worklogrefresh.SETTLE_MIN:
            auto["state"] = "dropped"  # the evidence was withdrawn: a later change may still mark the day
            sh.pop("pending_correction", None)
            sh.pop("settle_correction", None)
            sh["status"] = auto.get("was") or sh.get("status")
            save_sheet(day, sh)
            (self.a.state.get("worklog_settle") or {}).pop(day, None)  # decide again, also when the same evidence is back
            return sh
        fix = why == "correction" or bool(auto)  # a failed correction tried again is still a correction
        now = common.now()
        today = common.workday(now, self.cfg)
        mark = sh.get("early_resend") if sh.get("status") == "composed" else None  # an early resend that stopped
        early = (why == "resend" and day == today and now < self.send_time(day)
                 and (sh.get("status") in (None, "") or isinstance(mark, dict)))
        before = ({k: mark.get(k) for k in ("status", "attempts")} if isinstance(mark, dict)
                  else {k: sh.get(k) for k in ("status", "attempts")})
        if not early:
            sh.pop("early_resend", None)
        with extract.until(self.a.hard_deadline - SEND_S):
            res = self.build(day, today, facts="recent" if why == "retry" else "live", condense="model", correction=fix,
                             facts_by=facts_by)
        self._stop_if_lost()  # composing can take minutes
        if send and res["kind"] != "none" and self.a.no_time_for(SEND_S):  # the computer slept meanwhile, for one
            self.a.deferred("the message of %s" % day, "this run is nearly over")
            return load_sheet(day)
        for k in ("resend", "pending_correction", "retry_at") + TRIES[True]:
            sh.pop(k, None)
        if res["kind"] == "none":
            if early:  # an early resend with nothing to send yet leaves the evening run as it was
                _restore(sh, before)
            else:
                sh.update(status="none", reason=res.get("reason"), checked_at=common.now_iso())
            save_sheet(day, sh)
            return sh
        text = res["text"]
        until = res.get("until") or common.day_bounds(day, self.cfg)[1]
        ver = {"v": len(sh.get("versions") or []) + 1, "at": common.now_iso(), "kind": res["kind"], "why": why, "text": text,
               "jira_facts": res.get("facts", False), "jira_facts_at": res.get("facts_at"),
               "cutoff": until.isoformat(timespec="seconds"), "sending_at": None}
        if auto:
            auto.setdefault("was", sh.get("status"))
            auto["state"] = "composed"
            ver["correction_id"] = auto["id"]
        elif (sh.get("settlement") or {}).get("state") in ("marked", "composed", "failed"):
            sh["settlement"]["state"] = "replaced"  # this message, asked for by you, has what was settled
        if res["kind"] == "message":
            sh["entries"] = [{k: (v.isoformat() if isinstance(v, _dt.datetime) else v) for k, v in e.items()
                              if k in ("ticket", "minutes", "start_hhmm", "desc", "manual", "known", "needs_description")}
                             for e in res["entries"]]
            sh["tracked"], sh["target"] = res.get("tracked"), res.get("target")
        pend = pending_minutes((res.get("attribution") or {}).get("held"))
        if pend:  # time the message left pending: later evidence that gives it to a ticket sends a corrected update
            sh["pending_minutes"], sh["kept_minutes"] = pend, kept_minutes((res.get("attribution") or {}).get("held"))
        else:
            sh.pop("pending_minutes", None)
            sh.pop("kept_minutes", None)
        sh.setdefault("versions", []).append(ver)
        if early:  # kept until Slack answers: a run stopped mid-send still owes the evening message
            sh["early_resend"] = before
        sh["status"] = "composed"
        save_sheet(day, sh)
        self.store.touch_day(day)  # the daily file shows the message under "## Jira worklog"
        if not send:
            return sh
        h = self.a.health.setdefault("jira_worklog", {})
        sstate = slack.state(self.cfg)
        if sstate != "ready":  # no Slack: the message stays in the daily file and the timesheet; no retries
            sh.update(status="not_connected", slack=sstate, checked_at=common.now_iso())
            ver["slack"] = {"ok": False, "state": sstate}  # nothing was sent; the history says why
            sh.pop("attempts", None)
            h["slack"] = sstate
            h["slack_note"] = slack.OFF_NOTE if sstate == "off" else slack.NOT_CONNECTED_NOTE
            if early:
                _restore(sh, before)
            save_sheet(day, sh)
            return sh
        h.pop("slack", None)
        h.pop("slack_note", None)
        self._stop_if_lost()
        ver["sending_at"] = common.now_iso()  # from here on Slack may have it, whatever happens to this run
        save_sheet(day, sh)
        with extract.until(self.a.hard_deadline):
            r = slack.send(self.cfg, text, self.a.health)
        ver["slack"] = {k: r.get(k) for k in ("ok", "ts", "error", "tokens", "mismatch")}
        if r.get("tokens"):
            h.setdefault("tokens", {})[day] = r["tokens"]
        if early:  # the day so far, on request: the evening message still follows at send_at
            if not r.get("ok"):
                sh["last_error"] = r.get("error")
            _restore(sh, before)
        elif r.get("ok"):
            sh.update(status="nudged" if res["kind"] == "nudge" else "sent", sent_at=common.now_iso(), attempts=0,
                      slack_ts=r.get("ts"))
            h.pop("send_warning", None)
            if auto:
                auto["state"] = "sent"
        elif auto and not _not_sent(r):
            ver["slack"]["uncertain"] = True
            self._uncertain(day, sh, h)
            return sh
        else:
            if auto:
                auto["state"] = "failed"
            sh["status"] = "failed"
            sh["last_error"] = r.get("error")
            again = _try_later(sh)
            if sh["attempts"] >= WARN_TRIES:
                h["send_warning"] = "%s: Slack send failed %d times (%s); the message is in the daily file%s" % (
                    day, sh["attempts"], (r.get("error") or "")[:120],
                    " and is tried again after %s" % common.hhmm(again) if again else "")
        save_sheet(day, sh)
        return sh


def _try_later(sh, request=False):
    """Count a failed try of the day's message, or of a `request` for it: the next one waits RETRY_MIN[n - 1] minutes
    after the nth. -> when that is, or None after the last try."""
    tries, until = TRIES[request]
    n = sh[tries] = int(sh.get(tries) or 0) + 1
    sh.pop(until, None)
    if n <= len(RETRY_MIN):
        sh[until] = (common.now() + _dt.timedelta(minutes=RETRY_MIN[n - 1])).isoformat(timespec="seconds")
    return sh.get(until)


def _waiting(sh, now, request=False):
    """The next try is still to come. One that is further away than its wait means that the clock was set back since:
    it is due."""
    tries, until = TRIES[request]
    n, at = int(sh.get(tries) or 0), common.parse_ts(sh.get(until))
    return bool(n and at and now < at <= now + _dt.timedelta(minutes=RETRY_MIN[min(n, len(RETRY_MIN)) - 1] + 1))


def _maybe_sent(sh):
    """The day's last version is an automatic correction that was handed to Slack without an answer coming back."""
    v = (sh.get("versions") or [{}])[-1]
    return bool(sh.get("status") == "composed" and v.get("correction_id") and v.get("sending_at") and
                v["correction_id"] == (sh.get("settlement") or {}).get("id"))


def _not_sent(r):
    """slack.send's failure proves that nothing was posted: no Slack set up, no send call made, or the tool refused it.
    A crash, a timeout or an answer that doesn't say proves nothing."""
    err = str(r.get("error") or "")
    return bool(r.get("not_connected")) or err.startswith(("Slack not set up", "forced failure", "send tool error")) or (
        err.startswith("no send call") and "timeout after" not in err)


def _restore(sh, before):
    """Put a sheet's status and attempts back as they were (an early resend leaves the day due at send_at)."""
    sh.pop("early_resend", None)
    for k, v in before.items():
        if v in (None, ""):
            sh.pop(k, None)
        else:
            sh[k] = v


def pending_minutes(held):
    """Minutes an attribution result left pending (its "held" rows in state pending)."""
    return sum(int(r.get("minutes") or 0) for r in held or [] if isinstance(r, dict) and r.get("state") == "pending")


def kept_minutes(held):
    """Minutes an attribution result keeps out of Jira, pending or for good."""
    return sum(int(r.get("minutes") or 0) for r in held or [] if isinstance(r, dict))


# --------------------------------------------------------------------------- navigation-only turns

_NAV = re.compile(r"^\s*(?:cd\s+\S+|git\s+(?:-C\s+\S+\s+)?(?:checkout|switch|branch(?!\s+(?:-[dDmMcC]\b|--(?:delete|move|copy)\b))|status|fetch|worktree\s+list|"
                  r"remote(?:\s+-v)?|rev-parse\s+--abbrev-ref|stash\s+list)\b(?:(?!\s--(?:\s|$))[^;&|])*)\s*$", re.I)


def nav_command(cmd):
    """True for a shell command that only moves between or lists branches (checkout, switch, branch, status,
    fetch...): every part of a chain must be one."""
    parts = [p for p in re.split(r"&&|\|\||;", str(cmd or "")) if p.strip()]
    return bool(parts) and all(_NAV.match(p) for p in parts)


def nav_turns(evs):
    """Mark (`_nav`) the events of turns that only checked out, switched or listed branches: a prompt whose every tool
    call is a nav_command (at least one). A checkout, a branch listing or an open window alone adds no time.
    -> the number of turns marked."""
    per = {}
    for e in evs:
        if e.get("event") not in ("session-start", "session-end") and e.get("ts") and not e.get("_time"):
            per.setdefault(e.get("session_id"), []).append(e)
    n = 0
    for lst in per.values():
        lst.sort(key=lambda e: str(e.get("ts")))
        turns = []
        for e in lst:
            if e.get("event") == "user-prompt" or not turns:
                turns.append([])
            turns[-1].append(e)
        for t in turns:
            tools = [e for e in t if e.get("event") in ("post-tool", "pre-tool")]
            if tools and all((e.get("payload") or {}).get("tool") in ("Bash", "PowerShell") and
                             nav_command(((e.get("payload") or {}).get("input") or {}).get("command")) for e in tools):
                for e in t:
                    e["_nav"] = True
                n += 1
    return n


# --------------------------------------------------------------------------- delivery check (branch tracking)

_PR_NO = re.compile(r"PR #(\d+)")
_HINT = re.compile(r":\s*/cg:branch\s+\S+(?:\s+\S+){1,3}\s*$")


def _public(text):
    """The public pass, except PR numbers (the digit-run rule would mask them; they aren't sensitive)."""
    keep = []

    def hold(m):
        keep.append(m.group(1))
        return "PR #\x00%d\x00" % (len(keep) - 1)
    out = redact(_PR_NO.sub(hold, text), mode="public")
    return re.sub(r"PR #\x00(\d+)\x00", lambda m: "PR #" + keep[int(m.group(1))], out)


def delivery_block(store, tickets, max_lines=12):
    """'Delivery check' lines for the day's tickets with branch alerts, or "" (no extra model call: same send)."""
    from . import render
    lines = []
    for t in tickets:
        for a in render.git_alerts(store.ticket(t)):
            shas = a.get("commits") or []
            text = _HINT.sub(".", a["text"])  # the /cg:branch hint stays on the ticket page and in the session line
            lines.append("• %s: %s%s" % (t, text, " (%s%s)" % (", ".join(shas[:3]), ", …" if len(shas) > 3 else "")
                                          if shas and a.get("kind") in ("lost", "only-copy", "unpushed", "gap") else ""))
    if not lines:
        return ""
    if len(lines) > max_lines:
        lines = lines[:max_lines] + ["• … %d more on the ticket pages" % (len(lines) - max_lines)]
    return _public("Delivery check\n" + "\n".join(lines))


# --------------------------------------------------------------------------- daily file section

def daily_section(day):
    sh = load_sheet(day)
    vs = sh.get("versions") or []
    if not vs:
        return []
    v = vs[-1]
    st = {"sent": "sent to Slack %s" % common.hhmm(sh.get("sent_at")), "nudged": "nudge sent", "failed": "Slack send failed — retrying",
          "composed": "composed, not sent yet", "not_connected": "saved here, Slack isn't connected"}.get(sh.get("status"), sh.get("status") or "")
    if sh.get("status") == "not_connected" and sh.get("slack") == "off":
        st = "saved here, Slack sending is off"
    if isinstance(v.get("slack"), dict) and v["slack"].get("uncertain"):
        st = "corrected update: Slack did not confirm it"
    return ["## Jira worklog", "_%s · version %d_" % (st, v["v"]), "", "~~~text", v["text"], "~~~", ""]


# --------------------------------------------------------------------------- preview (dashboard, /cg:today, worklog-show)

def _attr_row(r):
    """An attribution row as JSON-ready data (times as HH:MM and ISO)."""
    return {"start": r["start"].isoformat(timespec="seconds"), "end": r["end"].isoformat(timespec="seconds"),
            "from": common.hhmm(r["start"]), "to": common.hhmm(r["end"]), "kind": r.get("kind"),
            "observed": r.get("observed"), "ticket": r.get("ticket"), "state": r.get("state"),
            "reason": r.get("reason"), "context": r.get("ctx"), "branch": r.get("branch") or ""}


def preview_view(res, ts):
    """build()'s result as plain JSON-ready data for a preview: the exact text plus the per-entry fields, the Jira
    data's time ("Jira data as of HH:MM") and which descriptions are still condensed at 20:00. Per entry
    `description_masked` says the public pass changed its description (never a Jira comment then) and `start_known`
    whether its start is real (a measured `time:` line without a start shows day_start). `gross`: each ticket's measured plus manual minutes before your time already in Jira is taken off."""
    msg = res.get("kind") == "message"
    measured = bool(res.get("measured"))
    entries = []
    for e in res.get("entries") or []:
        m = int(e.get("minutes") or 0)
        desc = e.get("desc") or ""
        shown = redact(desc, mode="public") if msg else desc
        entries.append({"ticket": e.get("ticket"), "start": e.get("start_hhmm") or "", "minutes": m,
                        "duration": T.jira_dur(m), "description": shown, "description_masked": shown != desc,
                        "start_known": e.get("start") is not None or not measured,
                        "manual": bool(e.get("manual")), "pending_condense": bool(e.get("pending_condense")),
                        "needs_description": bool(e.get("needs_description"))})
    at = res.get("facts_at")
    return {"kind": res.get("kind"), "reason": res.get("reason"), "text": res.get("text") or "", "note": res.get("note") or "",
            "target": res.get("target"), "tracked": res.get("tracked") or {}, "day_kind": res.get("day_kind"),
            "entries": entries, "delivery": res.get("delivery") or "", "send_at": ts.get("send_at"),
            "facts": bool(res.get("facts")), "facts_at": at, "facts_source": res.get("facts_source"),
            "facts_as_of": ("Jira data as of %s" % common.hhmm(at)) if at else "",
            "pending_condense": bool(res.get("pending_condense")), "condensed": not res.get("pending_condense"),
            "measured": measured, "unassigned": res.get("unassigned") or 0,
            "attribution": res.get("attribution") or {"on": False},
            "manual_windows": res.get("manual_windows") or [],
            "gross": {k: int(v) for k, v in (res.get("gross") or {}).items()} if measured else {}}


def local_days(days):
    """Reconstruct from retained events and cached evidence without drafting, sending or posting."""
    from . import agent as agentmod
    a = agentmod.Agent()
    now = common.now()
    today = common.workday(now, a.cfg)
    with a.jwl.snapshot():
        return {d: a.jwl.local_worklog(d, now if d == today else None) for d in days}


def previews(days, stored=True, keep=False):
    """preview() of each day in `days` from one Agent, without the delivery check (a draft has none): the inputs every
    day shares (the Jira record, the PR index, the earlier days' carry-over) are read and resolved once for the range.
    `stored`, `keep`: see JiraWorklog.snapshot.
    -> {day: preview_view()}."""
    from . import agent as agentmod
    a = agentmod.Agent()
    with a.jwl.snapshot(stored, keep):
        return {d: preview_view(a.jwl.preview(d, delivery=False), a.jwl.ts) for d in days}


def preview(day, with_blocks=False):
    """The message the sender would send for `day` if it ran now, built by the sender's own builder from the latest
    Jira evening-facts cache and the condensed-line cache. No Jira call, no model call, nothing written; safe from
    any process at any time. -> preview_view() (+ "blocks", the raw activity blocks, when with_blocks)."""
    from . import agent as agentmod
    a = agentmod.Agent()
    with a.jwl.snapshot():
        res = a.jwl.preview(day)
        out = preview_view(res, a.jwl.ts)
        if with_blocks:
            # The dashboard shares the preview's snapshot. Local assignments are
            # never inputs to composing, editing or approving a Jira worklog.
            out["blocks"] = res.get("blocks") or []
            try:
                out["local_worklog"] = a.jwl.local_worklog(day, res["until"])
            except Exception:  # preserve the Jira preview if a local record is damaged
                out["local_worklog"] = {"entries": [], "error": "Local worklog unavailable. Check the activity files."}
        return out


def _held(lock):
    """True while the lock file still holds `lock`'s token: a holder that looked stale (agent.LOCK_STALE_S) may have
    been taken over by another run."""
    try:
        with open(lock.path, encoding="utf-8", errors="replace") as f:
            return lock.token is not None and f.read() == lock.token
    except OSError:
        return False


def _locked(wait_s, fn):
    """fn(agent) under the agent lock: refresh and exact preview save health and caches, never beside a tick. The
    lock is `agent.lock`: a long fn refreshes it before each job and stops once _held says another run took it over;
    such a run then saves no state, which is that other run's now."""
    from . import agent as agentmod
    lock = agentmod.Lock()
    try:
        if not lock.acquire_wait(wait_s):
            return {"ok": False, "skipped": "the agent is busy; try again in a minute"}
    except agentmod.LockUnavailable as e:
        return {"ok": False, "skipped": str(e)}
    a = None
    try:
        a = agentmod.Agent()
        a.lock = lock
        return fn(a)
    except agentmod.LockLost:
        return {"ok": False, "skipped": "another run took over; try again in a minute"}
    finally:
        if a and not _held(lock):
            common.log("agent", "the agent lock was taken over by another run: this run's state is not saved")
        elif a:
            try:
                agentmod.save_state(a)
            except Exception:
                common.log("agent", "state save failed: " + traceback.format_exc())
        lock.release()


def _over_budget(a):
    from . import kbjobs
    today = common.workday(common.now(), a.cfg)
    return not mcpjobs.asked() and mcpjobs.budget_left(a.health, a.cfg, today) <= kbjobs.reserve(a.cfg, today)


_BUDGET = "the daily MCP call budget is used up (the worklog status and evening calls are kept)"


def refresh_facts(day, wait_s=None):
    """"Refresh from Jira": what Jira says now. At most two read-only jobs, both counted with the runs you ask for, never
    against the daily MCP budget (mcpjobs.asked_for): with Jira-aware attribution the status of your tickets
    (KBJobs.worklog_tickets, so a ticket you just moved counts), then the comments, worklogs and status moves of `day`'s
    tickets (jira-evening). Then the preview from the fresh caches; when one read fails, with what the other brought.
    -> {"ok": True, "preview": preview_view()} | {"ok": False, "skipped": why[, "preview"]}"""
    _dt.date.fromisoformat(day)

    def go(a):
        from . import worklogattr
        j, missed = a.jwl, []

        def answer():
            out = {"ok": not missed, "preview": preview_view(j.preview(day), j.ts)}
            return dict(out, skipped="; ".join(missed)) if missed else out
        if not mcpjobs.enabled(a.cfg, "jira"):
            missed.append("Jira is off (mcp.jira.enabled)")
            return answer()
        today, status = common.workday(common.now(), a.cfg), worklogattr.active(a.cfg)
        if status:
            j._stop_if_lost()
            read = a.jobs.worklog_tickets(today, a.state.setdefault("kbjobs", {}), asked=day)
            j._stop_if_lost()
            result = a.health["jira_worklog"]["jira_read"]
            if not read:
                missed.append("the status of your tickets was not read (%s)" % (result.get("error") or "no answer"))
            elif result.get("warning"):
                missed.append(result["warning"])
        until = common.now() if day == today else None
        # A branch or selection can give time to a different ticket from the one observed in the session.
        blocks = j.attribution(day, until)["blocks"] if status else []
        tickets = sorted(set(j.fact_tickets(blocks, j.manual_for(day, load_cal()))) |
                         {t for _, _, t in j.points(day, until) if t})
        if tickets:
            j._stop_if_lost()
            a.lock.refresh()
            try:
                mcpjobs.jira_evening(day, tickets, a.cfg, a.health)
                a.health.setdefault("jira_worklog", {})["jira_facts"] = common.now_iso()
            except mcpjobs.JobError as ex:
                missed.append("the day's comments and worklogs were not read (%s)" % ex)
        elif not status:
            missed.append("no tickets on %s" % day)
        return answer()
    with mcpjobs.asked_for():
        return _locked(wait_s, go)


def preview_exact(day, wait_s=None):
    """"Preview exactly": condense now the entries the preview marks "condensed at 20:00" (one batched model call,
    counted in the daily MCP budget, keeping the status and evening reserves) and cache the lines for the 20:00
    message. Uses the cached Jira facts and never calls Jira; no call at all when nothing is pending.
    -> {"ok": True, "preview": preview_view(), "model_calls": n} | {"ok": False, "skipped": why, "preview"}"""
    _dt.date.fromisoformat(day)

    def go(a):
        j = a.jwl
        res = j.preview(day)
        if not res.get("pending_condense"):
            return {"ok": True, "preview": preview_view(res, j.ts), "model_calls": 0}
        if _over_budget(a):
            return {"ok": False, "skipped": _BUDGET, "preview": preview_view(res, j.ts)}
        res = j.build(day, facts="cached", condense="model")
        if j.condense_calls:
            today = common.workday(common.now(), a.cfg)
            calls = a.health.setdefault("mcp", {}).setdefault("manual_calls" if mcpjobs.asked() else "calls", {})
            calls[today] = int(calls.get(today) or 0) + j.condense_calls
        return {"ok": True, "preview": preview_view(res, j.ts), "model_calls": j.condense_calls}
    return _locked(wait_s, go)


# --------------------------------------------------------------------------- inbox lines, resend requests, history

_REQUESTS = threading.Lock()


def append_inbox(line, repeat=False, today=None):
    """Append one line to inbox.md. Skip duplicates except repeatable actions and time edits since undone."""
    path = common.hp("inbox.md")
    existing = common.read_text(path, strict=True)  # else a line could be glued to the one before, or added twice
    if not repeat and any(l.strip() == line for l in existing.splitlines()):
        from . import sources
        if not sources.repeat_time_edit(existing, line, today):
            return False
    paths.append_text(path, ("\n" if existing and not existing.endswith("\n") else "") + line + "\n")
    return True


def late_window(today=None, cfg=None):
    """(first, today): the days the sender still composes and sends, today - late_days .. today (work days)."""
    cfg = cfg if cfg is not None else common.load_config()
    today = today or common.workday(common.now(), cfg)
    try:
        late = max(0, int(T.settings(cfg).get("late_days")))
    except (TypeError, ValueError):
        late = T.DEFAULTS["late_days"]
    return (_dt.date.fromisoformat(today) - _dt.timedelta(days=late)).isoformat(), today


def request_resend(day, request_id):
    """Ask for `day`'s message to be sent again: adds one `resend: <day>` line to inbox.md (the next tick sends it).
    A request whose id was already seen in the last RESEND_WINDOW_S seconds (a double click) counts once.
    -> {"ok": True, "duplicate": bool, "day", "line"}; ValueError for a bad day, a day the sender no longer handles
    or hasn't reached (outside today - late_days .. today) or an empty id."""
    _dt.date.fromisoformat(day)
    rid = str(request_id or "").strip()[:100]
    if not rid:
        raise ValueError("a resend request needs an id")
    first, today = late_window()
    if not first <= day <= today:
        raise ValueError("resend: takes a day from %s to %s" % (first, today))
    line = "resend: " + day
    with _REQUESTS:
        path = common.wl("resend_requests.json")
        now = common.now().timestamp()
        ids = (common.read_json(path, {}) or {}).get("ids") or {}
        ids = {k: v for k, v in ids.items() if isinstance(v, dict) and 0 <= now - float(v.get("t") or 0) < RESEND_WINDOW_S}
        if rid in ids:
            return {"ok": True, "duplicate": True, "day": ids[rid].get("day") or day, "line": ids[rid].get("line") or line}
        append_inbox(line, repeat=True)
        ids[rid] = {"t": now, "day": day, "line": line, "at": common.now_iso()}
        common.write_json(path, {"ids": ids})
    return {"ok": True, "duplicate": False, "day": day, "line": line, "warning": resend_warning(day)}


def resend_warning(day, cfg=None):
    """A resend: of the window's oldest day typed in the last minutes before day_starts_at: the window moves on before
    the next tick reads it, so it is not sent. -> that warning, or None."""
    cfg = cfg if cfg is not None else common.load_config()
    later = common.workday(common.now() + _dt.timedelta(seconds=RESEND_EDGE_S), cfg)
    first, _ = late_window(later, cfg)
    if day >= first:
        return None
    return ("%s leaves the resend window at %s; the next tick may no longer send it"
            % (day, cfg.get("day_starts_at") or "04:00"))


def send_history(day):
    """Every version of `day`'s message, oldest first: what was composed, why (first | resend | correction), when,
    and what Slack said. -> [{"v", "at", "kind", "why", "sent", "slack_ts", "error", "slack_state", "jira_facts",
    "jira_facts_at", "text"}]; slack_state: sent | failed | not_connected | off | not sent."""
    out = []
    for v in load_sheet(day).get("versions") or []:
        if not isinstance(v, dict):
            continue
        sl = v.get("slack") if isinstance(v.get("slack"), dict) else {}
        state = "sent" if sl.get("ok") else (sl.get("state") or ("failed" if sl else "not sent"))
        out.append({"v": v.get("v"), "at": v.get("at"), "kind": v.get("kind"), "why": v.get("why"),
                    "sent": bool(sl.get("ok")), "slack_ts": sl.get("ts"), "error": sl.get("error"), "slack_state": state,
                    "jira_facts": bool(v.get("jira_facts")), "jira_facts_at": v.get("jira_facts_at"),
                    "text": v.get("text") or ""})
    return out
