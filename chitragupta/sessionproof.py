"""Which captured session proves that an approved Companion copy was submitted.

Two parts. `decide` is the one match decision: pure (no file, no clock), used for the sessions a surface lists and again
inside the writer lock when the developer associates one. `Index` keeps what it needs from the captured events: one
short row per turn, ticket and worktree, written while the background run reads the raw events.

A row holds references only: the raw line, instants in UTC seconds, the clock offset, the ticket and how the turn got it,
the worktree, the profile generation and the attempt ID a pasted copy carried. Never a prompt, a message or a note.

The index is one file, `.worklog/cache/session-work.jsonl`, derived from `.worklog/raw` and safe to delete: the next run
reads the raw events that are still kept again. It carries its own read offsets, written with the rows in one atomic
replace, and `state.json` moves on only after that. A failed write leaves the offsets where they were, so the same lines
are read again later, and never stops the run. What was dropped (raw retention, the limits below) is remembered as a
time, so a missing row is never taken for proof that nothing happened.
"""
import datetime as _dt
import hashlib
import json
import os
import re

from . import common
from .safety import paths

V = 1
GROUP_ROWS = 40  # newest turns kept per session, ticket and worktree
ROWS = 6000  # all rows; the oldest go first
UNTIMED = 5  # rows without a usable time kept per group
SKEW_S = 300  # an event further ahead of this machine's clock proves nothing
ACTIVITY = ("user-prompt", "post-tool", "stop")  # a session's start, end or compaction is not work
FIELDS = ("ticket", "root", "how", "copy", "source", "scope", "day", "line", "turn", "first", "last", "offset")
NAMED = ("ticket", "root", "copy", "scope")  # stored once in the file's name table
COPY = re.compile(r"\bx_[0-9a-f]{32}\b")  # a handoff attempt's ID, as the copy packet carries it
SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")  # the raw folders the index reads
OPEN = ("prepared", "dispatching", "unknown")  # workflowmodel.OPEN_DISPATCH

# --------------------------------------------------------------------------- the answers

MATCHED, WAITING, AMBIGUOUS, WRONG_SCOPE, STALE, OWNER_CONFLICT, UNCERTAIN = RESULTS = (
    "matched", "waiting", "ambiguous", "wrong_scope", "stale", "owner_conflict", "uncertain")
ACTIONS = {"associate": "Associate this session", "wait": "Wait for the next background run",
           "other_session": "Choose the session that ran the copy", "record_outcome": "Record handoff outcome",
           "approve_again": "Review and approve again", "resolve_owner": "Pause or cancel the other task first",
           "reload": "Reload the task"}
# code: (result, what a surface may say, the allowed next actions, the first one suggested)
REASONS = {
    "matched": (MATCHED, "This session has work on this ticket, in this worktree, from a turn that began after the "
                         "approval.", ("associate",)),
    "no_activity": (WAITING, "This session shows no work on this ticket in this worktree yet.", ("wait", "other_session")),
    "before_approval": (WAITING, "This session worked on this ticket only before the approval.", ("wait", "other_session")),
    "running_turn": (WAITING, "The work after the approval belongs to a turn that was already running, so it can't be the "
                              "copy.", ("wait", "other_session")),
    "other_ticket": (WAITING, "After the approval this session worked on something else, not on this ticket.",
                     ("other_session", "wait")),
    "session_unknown": (WAITING, "No event of this session was captured in full.", ("wait", "other_session")),
    "session_closed": (WAITING, "This session ended without work on this ticket after the approval.",
                       ("other_session", "record_outcome")),
    "capture_behind": (WAITING, "This session has captured events the background run hasn't read yet.", ("wait",)),
    "no_session": (WAITING, "No captured session shows work on this ticket in this worktree yet.",
                   ("wait", "record_outcome")),
    "events_waiting": (WAITING, "Captured events are waiting for the next background run.", ("wait",)),
    "no_ticket_named": (AMBIGUOUS, "This session worked here after the approval, but neither its words nor its branch name "
                                   "the ticket.", ("wait", "other_session")),
    "compared": (AMBIGUOUS, "This ticket was only named to compare or look something up.", ("wait", "other_session")),
    "carried": (AMBIGUOUS, "The ticket was only carried over from an earlier turn, not named again.",
                ("wait", "other_session")),
    "other_worktree": (WRONG_SCOPE, "This session's work on this ticket is in another repository or worktree.",
                       ("other_session",)),
    "other_profile": (WRONG_SCOPE, "This work was captured under another profile.", ("wait", "other_session")),
    "no_handoff": (STALE, "Nothing was approved to hand off.", ("approve_again",)),
    "handoff_closed": (STALE, "This handoff is already closed.", ("reload", "approve_again")),
    "not_prepared": (STALE, "The task is no longer waiting for a session.", ("reload",)),
    "task_changed": (STALE, "The task changed since this was shown.", ("reload",)),
    "profile_changed": (STALE, "Your profile changed after this approval.", ("record_outcome", "approve_again")),
    "other_attempt": (STALE, "This turn was started with the copy of another approval.", ("other_session", "wait")),
    "expired_unsubmitted": (STALE, "The approval had run out before this work began, and no copy was recorded. If you did "
                                   "submit it, record the outcome as Not sure first.", ("record_outcome", "approve_again")),
    "worktree_owned": (OWNER_CONFLICT, "Another task holds this working tree.", ("resolve_owner",)),
    "same_second": (UNCERTAIN, "The work and the approval carry the same second, so their order is unknown.",
                    ("wait", "record_outcome")),
    "time_unknown": (UNCERTAIN, "The time of this work, or its time zone, was not recorded.", ("wait", "record_outcome")),
    "clock_ahead": (UNCERTAIN, "This work is dated in the future; check the computer's clock.", ("wait", "record_outcome")),
    "approval_time": (UNCERTAIN, "The approval has no usable time.", ("record_outcome", "approve_again")),
    "no_ticket_time": (UNCERTAIN, "The ticket cites this session, but when it worked on the ticket was not kept.",
                       ("wait", "record_outcome")),
    "coverage_lost": (UNCERTAIN, "Events from after the approval are no longer kept, so work can't be ruled in or out.",
                      ("record_outcome", "wait")),
    "index_missing": (UNCERTAIN, "The background run hasn't built its record of sessions yet.", ("wait",)),
    "dispatch_unknown": (UNCERTAIN, "Whether this handoff was submitted is unknown. Nothing is sent again.",
                         ("record_outcome", "wait")),
}
_WORST_LAST = ("other_attempt", "expired_unsubmitted", "other_profile", "compared", "carried", "same_second",
               "time_unknown", "clock_ahead", "running_turn", "before_approval")  # which of several reasons is told
_NOT_YET = ("no_activity", "before_approval", "running_turn", "other_ticket", "other_worktree", "no_ticket_named",
            "session_unknown")  # "it did not happen": said only when everything since the approval is still kept


def answer(code, **more):
    result, text, allowed = REASONS[code]
    return dict({"result": result, "code": code, "text": text, "action": allowed[0], "allowed": list(allowed),
                 "action_label": ACTIONS[allowed[0]], "evidence": None, "complete": True}, **more)


def attempt_problem(want):
    """Why no session at all can start this attempt now, or None. See decide()."""
    if want.get("expected") is not None and want["expected"] != want.get("revision"):
        return "task_changed"
    if not want.get("attempt"):
        return "no_handoff"
    if want.get("dispatch") not in OPEN:
        return "handoff_closed"
    if want.get("stage") not in ("approved", "execution_ready"):
        return "not_prepared"
    if want.get("approval_scope") != want.get("scope"):
        return "profile_changed"
    if instant(want.get("approved_at")) is None:
        return "approval_time"
    return "worktree_owned" if want.get("owned") else None


def decide(want, seen):
    """May this session's captured work start this attempt? Pure.

    want  ticket, root (place() of the worktree), scope and approval_scope (profile generations of the task and of the
          approval), attempt, approved_at, expires_at, dispatch (the shown state), copied (a copy was recorded), stage,
          revision, expected (the revision the developer saw, or None), owned (another task holds the worktree), now
    seen  session, known, rows (dicts with FIELDS), ended, cited (the ticket names it), indexed (its raw files were read),
          index (there is an index), behind (captured events wait to be read), lost (rows from after the approval may be gone)

    -> answer(): result, code, text, action, allowed, evidence, complete (False: captured events are still to be read, or
    some from after the approval are no longer kept). Only "matched" carries evidence, and only a developer's own action
    may use it."""
    code = attempt_problem(want)
    if code:
        return answer(code)
    approved, now = instant(want["approved_at"]), instant(want["now"])
    until = instant(want.get("expires_at"))
    submitted = bool(want.get("copied")) or want["dispatch"] != "prepared"

    def judge(r):
        if r["turn"] is None or r["last"] is None:
            return "time_unknown"
        if r["turn"] < approved:
            return "running_turn" if r["last"] > approved else "before_approval"
        if r["turn"] == approved:
            return "same_second"
        if r["turn"] > now + SKEW_S:
            return "clock_ahead"
        if r["scope"] != want["scope"]:
            return "other_profile"
        if r["copy"]:
            return "matched" if r["copy"] == want["attempt"] else "other_attempt"
        if r["how"] in ("compared", "carried"):
            return r["how"]
        if not submitted and (until is None or r["turn"] > until):
            return "expired_unsubmitted"
        return "matched"

    def own(r):  # work on this ticket, or the copy of this very attempt, whichever ticket that turn's time goes to
        return r["ticket"] == want["ticket"] or r["copy"] == want["attempt"]

    here = [r for r in seen["rows"] if r["root"] == want["root"]]
    mine = [(judge(r), r) for r in here if own(r)]
    proof = sorted((r for c, r in mine if c == "matched"), key=lambda r: (r["copy"] is None, r["turn"], r["line"] or 0))
    complete = bool(seen["index"]) and not seen["behind"] and not seen["lost"]
    if proof:  # an approval that has run out since only stops another copy, never this link
        late = until is not None and now > until
        return answer("matched", evidence=dict(_evidence(seen["session"], proof[0]), after_expiry=late), complete=complete)
    after = [r for r in here if not own(r) and (r["last"] or 0) > approved]
    code = min((c for c, _ in mine), key=_WORST_LAST.index, default=None)
    if code in (None, "before_approval"):
        if any(r["ticket"] for r in after):
            code = "other_ticket"
        elif after:
            code = "no_ticket_named"
        elif code is None:
            away = any(own(r) and r["root"] != want["root"] and (r["turn"] or 0) > approved
                       for r in seen["rows"])
            code = "other_worktree" if away else "no_activity" if seen["known"] else "session_unknown"
    if not seen["index"]:
        code = "index_missing"
    elif seen["behind"]:  # the proof may be in what is still to be read
        code = "capture_behind"
    elif code in _NOT_YET:
        if seen["cited"] and not mine and (seen["lost"] or not seen["indexed"]):
            code = "no_ticket_time"
        elif seen["lost"]:
            code = "coverage_lost"
        elif seen["ended"] and code in ("no_activity", "before_approval", "running_turn"):
            code = "session_closed"
    return answer(code, complete=complete)


def _evidence(sid, r):
    return {"ref": "raw/%s/%s.jsonl:%s" % (r["day"], sid, r["line"]), "at": utc(r["turn"]), "until": utc(r["last"]),
            "local_at": utc(r["turn"], r["offset"]), "source": r["source"], "how": "copy" if r["copy"] else r["how"]}


# --------------------------------------------------------------------------- time and place

def instant(ts):
    """Whole UTC seconds of an ISO timestamp (or an aware datetime). None without a time or without a time zone: a local
    time of an unknown zone is never guessed."""
    d = _aware(ts)
    return int(d.timestamp() // 1) if d else None


def _aware(ts):
    if isinstance(ts, str):
        try:
            ts = _dt.datetime.fromisoformat(common.iso_text(ts))
        except ValueError:
            return None
    return ts if isinstance(ts, _dt.datetime) and ts.tzinfo is not None else None


def utc(seconds, offset=0):
    """ISO text of an instant, in UTC or at `offset` minutes from it."""
    if seconds is None:
        return None
    zone = _dt.timezone(_dt.timedelta(minutes=offset)) if offset else _dt.timezone.utc
    return _dt.datetime.fromtimestamp(seconds, zone).isoformat(timespec="seconds")


def place(path):
    """The comparable form of a worktree's folder, links resolved; "" when it isn't an absolute path. Two linked worktrees,
    or two clones with the same branch, are two places."""
    if not isinstance(path, str) or not os.path.isabs(path):
        return ""
    return os.path.normcase(os.path.realpath(path)).replace("\\", "/").rstrip("/")


def _zone(ts):
    d = _aware(ts)
    return int(d.utcoffset().total_seconds() // 60) if d else None


def by_instant(evs):
    """Copies of a raw file's events whose `ts` sort by instant. An event without a time zone keeps its place in the file
    (`_naive`: it has no usable time)."""
    out, last = [], None
    for ev in evs:
        d = _aware(ev.get("ts"))
        if d:
            last = d.astimezone(_dt.timezone.utc)
            out.append(dict(ev, ts=last.isoformat(timespec="microseconds"), _zone=_zone(d)))
        else:
            out.append(dict(ev, ts=last.isoformat(timespec="microseconds") if last else "", _naive=True))
    return out


# --------------------------------------------------------------------------- the index

def path():
    return common.wl("cache", "session-work.jsonl")


def _key(day, sid):
    return "%s/%s.jsonl" % (day, sid)


class Index:
    """What the background run read from the raw events. `since`: everything captured from this instant on is covered."""

    def __init__(self, since=None):
        self.since = since if since is not None else instant(common.now())
        self.files, self.sessions, self.names = {}, {}, []
        self.dirty = False
        self._ids, self._places = {}, {}

    # ---- file
    @classmethod
    def load(cls):
        """The saved index, or None: missing, damaged, half written or of another version. All of it, or nothing."""
        try:
            with open(path(), "rb") as f:
                head, _, body = f.read().partition(b"\n")
            head = json.loads(head)
            if head["v"] != V or head["body"] != hashlib.sha256(body).hexdigest():
                return None
            d = json.loads(body)
            out = cls(d["since"])
            out.files, out.sessions, out.names = d["files"], d["sessions"], d["names"]
            out._ids = {n: i for i, n in enumerate(out.names)}
            return out
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def save(self):
        """Write rows and offsets together, within the limits. Raises when it can't: nothing on disk has changed then."""
        self._limit()
        names, ids = [], {}

        def name(i):
            if i is None:
                return None
            if i not in ids:
                ids[i] = len(names)
                names.append(self.names[i])
            return ids[i]
        at = [FIELDS.index(f) for f in NAMED]
        for s in self.sessions.values():
            for r in s["rows"]:
                for i in at:
                    r[i] = name(r[i])
        self.names, self._ids = names, {n: i for i, n in enumerate(names)}
        body = json.dumps({"since": self.since, "files": self.files, "names": names, "sessions": self.sessions},
                          separators=(",", ":"), sort_keys=True).encode("ascii")
        head = json.dumps({"v": V, "body": hashlib.sha256(body).hexdigest()}, sort_keys=True).encode("ascii")
        paths.write_bytes(path(), head + b"\n" + body)
        self.dirty = False
        return len(body)

    def _limit(self):
        rows = [(r[FIELDS.index("last")] or 0, sid, r) for sid, s in self.sessions.items() for r in s["rows"]]
        if len(rows) > ROWS:
            rows.sort(key=lambda x: x[0])
            gone = rows[:len(rows) - ROWS]
            self.since = max(self.since, gone[-1][0])
            drop = {id(r) for _, _, r in gone}
            for s in self.sessions.values():
                s["rows"] = [r for r in s["rows"] if id(r) not in drop]
        self.sessions = {sid: s for sid, s in self.sessions.items() if s["rows"] or s["cut"]}

    # ---- reading
    def rows(self, sid):
        out = []
        for r in (self.sessions.get(sid) or {"rows": []})["rows"]:
            d = dict(zip(FIELDS, r))
            for f in NAMED:
                d[f] = self.names[d[f]] if d[f] is not None else None
            out.append(d)
        return out

    def working_on(self, ticket, root, attempt=None):
        """Sessions with a row for this ticket, or for the copy of this attempt, in this worktree."""
        wanted = [(FIELDS.index(field), self._ids[name]) for field, name in (("ticket", ticket), ("copy", attempt))
                  if name in self._ids]
        at, here = FIELDS.index("root"), self._ids.get(root)
        if here is None:
            return []
        return [sid for sid, s in self.sessions.items()
                if any(r[at] == here and any(r[i] == name for i, name in wanted) for r in s["rows"])]

    def lost_after(self, sid, ticket, root, at):
        """Rows of this session about this ticket and worktree from after `at` may have been dropped."""
        cut = ((self.sessions.get(sid) or {}).get("cut") or {}).get("%s|%s" % (ticket, root), 0)
        return at is None or self.since > at or cut > at

    def offset(self, day, sid):
        return (self.files.get(_key(day, sid)) or [0])[0]

    def count(self):
        return sum(len(s["rows"]) for s in self.sessions.values())

    # ---- writing
    def mixed(self, day, sid, evs):
        """This file's events carry more than one clock offset, or none: their text order isn't their order in time, so
        the file is read again as a whole (by_instant)."""
        zones = {_zone(e.get("ts")) for e in evs}
        known = self.files.get(_key(day, sid))
        zones |= {known[1]} if known else set()
        prev = (_dt.date.fromisoformat(day) - _dt.timedelta(days=1)).isoformat()
        before = self.files.get(_key(prev, sid))
        zones |= {before[1]} if before else set()
        return len(zones) > 1 or None in zones

    def take(self, day, sid, start, end, evs, scope):
        """Add the attributed events (agent.attribute) of a raw file's bytes [start, end). From 0 it replaces what was kept
        of the file. False when lines before `start` were never read: nothing is taken, the caller reads from offset()."""
        key = _key(day, sid)
        if start == 0:
            self._forget(sid, day)
        elif start != self.offset(day, sid):
            return False
        zones = set()
        for ev in evs:
            zones.add(None if ev.get("_naive") else ev.get("_zone", _zone(ev.get("ts"))))
            self._note(sid, day, ev, scope)
        known = self.files.get(key)
        zones |= {known[1]} if known and start else set()
        self.files[key] = [end, zones.pop() if len(zones) == 1 else None if zones else 0]
        self._trim(sid)
        self.dirty = True
        return True

    def _forget(self, sid, day):
        s = self.sessions.get(sid)
        if s:
            i = FIELDS.index("day")
            s["rows"] = [r for r in s["rows"] if r[i] != day]

    def _name(self, text):
        if text is None:
            return None
        if text not in self._ids:
            self._ids[text] = len(self.names)
            self.names.append(text)
        return self._ids[text]

    def _place(self, folder):
        if folder not in self._places:
            self._places[folder] = place(folder)
        return self._places[folder]

    def _goes_on(self, day, sid):
        """The session was captured the day before too, so a turn without a prompt may have begun then."""
        key = _key((_dt.date.fromisoformat(day) - _dt.timedelta(days=1)).isoformat(), sid)
        if key not in self._places:
            self._places[key] = os.path.isfile(common.wl("raw", *key.split("/")))
        return self._places[key]

    def _note(self, sid, day, ev, scope):
        """One event: the row of its turn, ticket and worktree is started or extended. Nothing for an event that isn't work
        (ACTIVITY, a /cg: lookup), has no repository, or happened in another repository than its turn was asked in."""
        if ev.get("event") not in ACTIVITY or ev.get("_time") or ev.get("_lookup") or not ev.get("repo_root"):
            return
        turn = ev.get("_turn") or {}
        root = self._place(ev["repo_root"])
        if not root or turn.get("root") and self._place(turn["root"]) != root:
            return
        src = ev.get("_src")
        how = {"branch": "branch", "carry-recent": "continued", "carry": "carried"}.get(src, "named")
        if how == "named" and ev.get("_intent") == "reference":
            how = "compared"
        at = None if ev.get("_naive") else instant(ev.get("ts"))
        unknown = turn.get("naive") or not turn.get("asked", True) and self._goes_on(day, sid)
        began = None if unknown else instant(turn.get("at"))
        ident = (self._name(ev.get("_t") or ""), self._name(root), how, self._name(turn.get("copy")), self._name(scope),
                 day, began, at is None)
        s = self.sessions.setdefault(sid, {"rows": [], "cut": {}})
        line = ev.get("_ln")
        for r in reversed(s["rows"][-8:]):  # the turn's own row is one of the newest
            if (r[0], r[1], r[2], r[3], r[5], r[6], r[8], r[10] is None) == ident:
                if at is not None:
                    if at < r[9]:
                        r[7], r[9] = line, at
                    r[10] = max(r[10], at)
                return
        s["rows"].append([ident[0], ident[1], how, ident[3], str(ev.get("source") or ""), ident[4], day, line, began, at,
                          at, ev.get("_zone", _zone(ev.get("ts"))) or 0])

    def _trim(self, sid):
        """Hold a session to GROUP_ROWS per ticket and worktree, and remember up to when something was dropped."""
        s = self.sessions.get(sid)
        if not s:
            return
        groups = {}
        for r in s["rows"]:
            groups.setdefault((r[0], r[1], r[10] is None), []).append(r)
        drop = set()
        for (t, w, untimed), rows in groups.items():
            keep = UNTIMED if untimed else GROUP_ROWS
            if len(rows) > keep:
                rows.sort(key=lambda r: (r[3] is not None, r[10] or 0, r[7] or 0))  # a pasted copy goes last
                gone = rows[:-keep]
                drop |= {id(r) for r in gone}
                if not untimed:
                    k = "%s|%s" % (self.names[t], self.names[w])
                    s["cut"][k] = max(s["cut"].get(k, 0), gone[-1][10])
        if drop:
            s["rows"] = [r for r in s["rows"] if id(r) not in drop]

    def prune(self, before, since):
        """Forget the days before `before` (their raw events are gone or going): from `since` on, coverage is complete."""
        i = FIELDS.index("day")
        for s in self.sessions.values():
            s["rows"] = [r for r in s["rows"] if r[i] >= before]
            s["cut"] = {k: at for k, at in s["cut"].items() if at > since}
        self.files = {k: v for k, v in self.files.items()
                      if k.split("/")[0] >= before or os.path.isfile(common.wl("raw", *k.split("/")))}
        self.since = max(self.since, since)
        self.dirty = True


def prune(before, cfg):
    """For the background run, once a day: Index.prune with the raw events' retention. Never raises."""
    try:
        since = instant(common.day_bounds(before, cfg)[0])
        work = Index.load()
        if work and work.since < since:
            work.prune(before, since)
            work.save()
    except Exception as e:  # noqa: BLE001 - derived data never stops the run
        common.log("agent", "old session references were not removed: %r" % e)
