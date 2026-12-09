"""Jira-aware worklog attribution: which Jira ticket, if any, receives each measured interval of a work day.

The knowledge attribution of a turn (`_t`, agent.attribute: the ticket a finding, request or line belongs to) is the
ticket *observed*. It stays as it is. This module decides separately which ticket's Jira worklog gets the minutes.
It is deterministic, reads cached records only and writes nothing: no Jira, Git-host or model call, so the 20:00
message, every preview and the reviewed draft decide the same way from the same records.

Inputs
  intervals  JiraWorklog.intervals(day): measured pieces of Claude Code turns (with the ticket observed, the ticket you
             named in your own words and how you named it: `intent` switch | named | reference, the working context
             and the branch) and the lead-up windows of commits, Bruno runs and Jira comments.
  Jira       data/jira/_worklog/tickets.json, written by the background `jira-worklog-tickets` job
             (mcpjobs.jira_worklog_tickets): the tickets assigned to your confirmed Jira accounts in the configured
             statuses, plus the tickets observed in your work, each with its status and assignee at read time and
             their dated changelogs. Only the record bound to the Jira accounts and statuses configured now counts.
  Git host   data/activity/<repo>.json (activity.collect_prs): PRs authored by your confirmed provider account,
             rechecked when collected, with their creation time, source branch and title.
  picks      data/calendar.json "active" (an `active:` inbox line through /cg:log): your choice of the active ticket,
             for one worktree (`in <path>`) or for every context.
  branches   `verify(ticket, branch, repo)`: whether a branch is your own working branch of that ticket (your recorded
             commits on it, or your PR from it). A branch name alone is not.

Rules (docs/worklog-planning.md, "Jira-aware attribution")
  1  Eligible: assigned to one of your confirmed Jira accounts, in a configured status (jira_worklog.attribution
     dev_statuses / completed_statuses: names or ids, never a status category), at the time of the work.
  2  Each working context (a worktree, else a session) keeps one active In Development ticket. It is selected when it
     is the only eligible one, by your pick, by an earlier selection (remembered across checkouts and restarts), by
     your own verified working branch, or by saying you switch to it ("switch my work to ABC-1003"). A plain mention
     of another eligible ticket, a comparison ("compare ABC-1003 with ABC-1001"), a checkout, a URL or pasted text
     never switches it; a plain mention stays pending until you confirm. Work with no allocation of its own (a
     colleague's branch, a release branch, detached HEAD, a comparison) goes to the active ticket; work you name on
     someone else's ticket without saying it is for yours stays pending.
  3  Work you name on your Development Completed ticket counts only with a PR of yours for that exact ticket (its
     source branch, or a title naming only it) opened the same workday; until a complete read of your PRs shows one it
     is pending, and once the day is over and a complete later read still shows none it is held. A partial read never
     proves there was no PR.
  4  Status and assignment are taken at the time of the work, from dated history; work after the last Jira read, or
     without history, is pending with a short reason and settled on a later refresh.
  5  Each interval is allocated, held or pending; only allocated minutes reach a Jira entry. When attribution is on
     but cannot run (no confirmed Jira account), every interval is pending with that reason: the worklog never falls
     back to per-turn tickets or a padded day for Jira.
"""
import datetime as _dt
import os

from . import common

RULES_V = 2
DEFAULTS = {"enabled": True, "dev_statuses": ["In Development"], "completed_statuses": ["Development Completed"],
            "refresh_minutes": 60, "reads_per_day": 6, "carry_days": 3}
INSPECTED_LINE = "Compared a related implementation on another branch."


# --------------------------------------------------------------------------- settings

def settings(cfg):
    raw = (((cfg or {}).get("jira_worklog") or {}).get("attribution"))
    raw = raw if isinstance(raw, dict) else {}
    s = dict(DEFAULTS)
    for k, v in raw.items():
        if k in s:
            s[k] = v
    s["enabled"] = s["enabled"] is not False
    for k in ("dev_statuses", "completed_statuses"):
        vals = s[k] if isinstance(s[k], list) else [s[k]]
        s[k] = [str(x).strip().lower() for x in vals if str(x or "").strip()]
    for k in ("refresh_minutes", "reads_per_day", "carry_days"):
        try:
            s[k] = max(0, int(s[k]))
        except (TypeError, ValueError):
            s[k] = DEFAULTS[k]
    return s


def mode(cfg):
    """("on" | "blocked" | "off", why).
    on       every prerequisite is there: the resolver decides from the cached evidence.
    blocked  attribution is enabled and the Jira MCP is on, but a prerequisite is missing (no Jira account confirmed
             in your profile, no development status configured): the worklog stays measured and every interval is
             pending with `why`. It never falls back to per-turn tickets or a padded day.
    off      jira_worklog.attribution.enabled is false (your choice), or the Jira MCP is off (nothing can be posted):
             the worklog keeps its earlier per-turn estimate."""
    from . import mcpjobs, profile
    s = settings(cfg)
    if not s["enabled"]:
        return "off", "jira_worklog.attribution.enabled is false"
    if not mcpjobs.enabled(cfg or {}, "jira"):
        return "off", "the Jira MCP is off"
    if not profile.Policy(cfg or {}).jira_ids():
        return "blocked", "no Jira account is confirmed in your profile (confirm it in /cg:setup)"
    if not s["dev_statuses"]:
        return "blocked", "no development status is configured (jira_worklog.attribution.dev_statuses)"
    return "on", ""


def state(cfg):
    """(on, why): attribution runs on evidence (mode "on"). See mode() for blocked and off."""
    m, why = mode(cfg)
    return m == "on", why


def active(cfg):
    """True when the resolver runs on evidence (the background read is worth doing)."""
    return mode(cfg)[0] == "on"


def measured(cfg):
    """True when the Jira worklog is confirmed-only (mode on or blocked): measured, allocated minutes only."""
    return mode(cfg)[0] != "off"


def status_kind(name, sid, s):
    n, i = str(name or "").strip().lower(), str(sid or "").strip().lower()
    if n in s["dev_statuses"] or (i and i in s["dev_statuses"]):
        return "dev"
    if n in s["completed_statuses"] or (i and i in s["completed_statuses"]):
        return "completed"
    return "other"


# --------------------------------------------------------------------------- Jira evidence

def tickets_path():
    return common.hp("data", "jira", "_worklog", "tickets.json")


def _at(x):
    return common.parse_ts(x) if isinstance(x, str) else None


def _hhmm(t):
    return t.astimezone().strftime("%H:%M") if t else "?"


class Evidence:
    """The latest good read of your tickets (tickets_path), bound to the Jira accounts confirmed now and the statuses
    configured now. `blocked`: a reason attribution can't run at all (mode "blocked"): nothing is known."""

    def __init__(self, cfg, rec=None, blocked=None):
        from . import profile
        self.s = settings(cfg)
        pol = profile.Policy(cfg or {})
        self.ids = pol.jira_ids()
        self._memo = {}
        if blocked:
            self.read_at, self.issues, self.missing = None, {}, blocked
            return
        rec = rec if rec is not None else (common.read_json(tickets_path(), {}) or {})
        rec = rec if isinstance(rec, dict) else {}
        bound = bool(self.ids) and rec.get("binding") == pol.jira_binding()
        st = rec.get("statuses") if isinstance(rec.get("statuses"), dict) else None
        same = st is None or (sorted(st.get("dev") or []) == sorted(self.s["dev_statuses"]) and
                              sorted(st.get("completed") or []) == sorted(self.s["completed_statuses"]))
        ok = bound and same
        self.read_at = _at(rec.get("read_at")) if ok else None
        self.issues = rec.get("issues") if ok and isinstance(rec.get("issues"), dict) else {}
        if not rec:
            self.missing = "Jira has not been read for your tickets yet"
        elif not bound:
            self.missing = "the Jira read was for other accounts than the ones confirmed now"
        elif not same:
            self.missing = "the configured statuses changed since the last Jira read (the next read settles it)"
        elif not self.read_at:
            self.missing = "the Jira read failed (%s)" % common.truncate(str(rec.get("error") or "no result"), 80)
        else:
            self.missing = ""

    def cut_points(self):
        """The instants where what this read says about the work can change: every status and assignee change it
        recorded, and the read's own time (work after it waits for the next read). An interval spanning one is decided
        in parts, so a turn that ran across a status move or past the read is judged by the state at each moment."""
        if getattr(self, "_cuts", None) is None:
            pts = set()
            for r in self.issues.values():
                if isinstance(r, dict):
                    for rows in (r.get("status_history"), r.get("assignee_history")):
                        pts.update(at for at, _ in self._history(rows))
            if self.read_at:
                pts.add(self.read_at)
            self._cuts = sorted(pts)
        return self._cuts

    def covers(self, t1):
        if self.read_at is None:
            return False, self.missing
        if t1 > self.read_at:
            return False, "waiting for a Jira read after %s (last read %s)" % (_hhmm(t1), _hhmm(self.read_at))
        return True, ""

    @staticmethod
    def _history(rows):
        out = [(_at(r.get("at")), r) for r in rows or [] if isinstance(r, dict) and _at(r.get("at"))]
        return sorted(out, key=lambda p: p[0])

    def _mine_at(self, r, t):
        hist = self._history(r.get("assignee_history"))
        if hist:
            before = [h for at, h in hist if at <= t]
            holder = before[-1].get("to_id") if before else hist[0][1].get("from_id")
            return bool(holder) and str(holder) in self.ids
        mine = r.get("assignee_me")
        return mine if isinstance(mine, bool) else None

    def _status_at(self, r, t):
        if not r.get("history"):
            return None, None
        hist = self._history(r.get("status_history"))
        if hist:
            before = [h for at, h in hist if at <= t]
            if before:
                return before[-1].get("to"), before[-1].get("to_id")
            return hist[0][1].get("from"), hist[0][1].get("from_id")
        return r.get("status"), r.get("status_id")

    def state(self, key, t0, t1):
        """(kind, detail) of ticket `key` for work from t0 to t1. kind: dev | completed | other (yours, another status)
        | not-mine | outside (not in the read: not yours in a development status) | None (unknown: detail says why).
        Memoized: a read's answer for a past moment does not change."""
        mk = (key, t0, t1)
        if mk not in self._memo:
            self._memo[mk] = self._state(key, t0, t1)
        return self._memo[mk]

    def _state(self, key, t0, t1):
        ok, why = self.covers(t1)
        if not ok:
            return None, why
        r = self.issues.get(key)
        seen = _at((r or {}).get("seen_at")) if isinstance(r, dict) else None
        if not isinstance(r, dict) or (seen and seen < self.read_at and t1 > seen):
            # not in the read at all, or not in the latest one and the work is after it was last seen
            return "outside", "%s is not assigned to you in a development status" % key
        mine = self._mine_at(r, t0)
        if mine is None:
            return None, "no assignee history for %s yet" % key
        if not mine:
            return "not-mine", "%s is not assigned to you" % key
        st, sid = self._status_at(r, t0)
        if st is None and sid is None:
            return None, "waiting for the status history of %s" % key
        return status_kind(st, sid, self.s), str(st or sid)

    def dev_tickets(self, t0, t1):
        """([keys] In Development and yours at t0, why) or (None, why) when that can't be known yet."""
        mk = ("*dev*", t0, t1)
        if mk in self._memo:
            return self._memo[mk]
        ok, why = self.covers(t1)
        if not ok:
            return None, why
        out = []
        for k in sorted(self.issues):
            kind, detail = self.state(k, t0, t1)
            if kind is None:
                self._memo[mk] = (None, detail)
                return self._memo[mk]
            if kind == "dev":
                out.append(k)
        self._memo[mk] = (out, "")
        return self._memo[mk]


# --------------------------------------------------------------------------- Git-host evidence (authored PRs)

def ledgers():
    d = common.hp("data", "activity")
    out = []
    for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if fn.endswith(".json"):
            led = common.read_json(os.path.join(d, fn), None)
            if isinstance(led, dict) and led.get("v") == 1:
                out.append(led)
    return out


def _norm_branch(b):
    b = str(b or "").strip()
    for p in ("refs/heads/", "refs/remotes/origin/", "origin/"):
        if b.startswith(p):
            b = b[len(p):]
    return b


class PRIndex:
    """Your authored PRs from every ledger kept under the profile signature now, read and indexed once (per draft
    build): by the ticket each one links to and by source branch, plus whether every ledger's last PR read was
    complete and when (needed to prove that no PR was opened)."""

    def __init__(self, cfg, leds=None):
        from . import profile
        pol = profile.Policy(cfg or {})
        sig = profile.signature(cfg or {})
        prefixes = (cfg or {}).get("ticket_prefixes") or []
        self.by_ticket, self.by_branch = {}, {}
        self.complete_at, self.incomplete, n = None, [], 0
        for led in leds if leds is not None else ledgers():
            if led.get("profile_sig") != sig:
                continue
            repo = led.get("repo") if isinstance(led.get("repo"), dict) else {}
            prs = led.get("prs") if isinstance(led.get("prs"), dict) else {}
            status = prs.get("status")
            if status == "unconfigured":  # a repository without a Git host: no PR can be there
                continue
            n += 1
            read = _at(prs.get("last_ok_at") or prs.get("fetched_at")) if status == "ok" else None
            if read is None:
                self.incomplete.append("%s (%s)" % (repo.get("name") or "a repository", status or "not read"))
            elif self.complete_at is None or read < self.complete_at:
                self.complete_at = read
            if not repo.get("id"):
                continue
            for it in (prs.get("items") or {}).values():
                if not isinstance(it, dict) or not self._mine(pol, it.get("by")):
                    continue
                c = _at(it.get("created_at"))
                if not c:
                    continue
                br = _norm_branch(it.get("branch"))
                bt = common.ticket_from_branch(br, prefixes) if br else None
                if bt:
                    key = bt  # the source branch names the ticket: the link
                else:
                    tt = set(common.find_tickets(str(it.get("title") or ""), prefixes))
                    key = tt.pop() if len(tt) == 1 else None  # a title naming only that ticket; never the target
                row = (c, it, repo.get("name") or "")
                if key:
                    self.by_ticket.setdefault(key, []).append(row)
                if br:
                    self.by_branch.setdefault(br, []).append(row)
        if not n:
            self.incomplete.append("no repository with a Git host has been read")

    @staticmethod
    def _mine(pol, by):
        if not (isinstance(by, (list, tuple)) and len(by) >= 3 and by[2]):
            return False
        return any(str(a.get("id") or "") == str(by[2]) for a in pol.accounts(by[0], by[1]))


def pr_proof(cfg, key, day, leds=None, index=None):
    """("verified" | "missing" | "waiting", reason, pr) for work on your Development Completed ticket `key` on `day`.
    verified: a PR authored by a confirmed account, linked to exactly this ticket by its source branch or a title naming
    only it (never the target branch), created on the same configured workday; any target branch counts. missing:
    the day is over and a complete read of every repository's PRs after it shows none. waiting: anything else (a
    partial or failed read, offline, not read since, or the day still running)."""
    idx = index or PRIndex(cfg, leds)
    end = common.day_bounds(day, cfg or {})[1]
    found = [f for f in idx.by_ticket.get(key) or [] if common.workday(f[0], cfg or {}) == day]
    if found:
        c, it, repo = min(found, key=lambda f: f[0])
        return "verified", "your PR #%s for %s (%s) was opened at %s" % (it.get("number"), key, repo, _hhmm(c)), it
    if not idx.incomplete and idx.complete_at and idx.complete_at >= end:
        return "missing", "no PR of yours for %s was opened that day" % key, None
    why = "waiting for authored PR evidence for %s" % key
    if idx.incomplete:
        why += " (incomplete PR read: %s)" % common.truncate(", ".join(idx.incomplete), 80)
    return "waiting", why, None


# --------------------------------------------------------------------------- picks

def picks(cal, day, cfg=None):
    """Your `active:` picks of `day`: [{"ticket", "at", "ctx"}] oldest first. A time before day_starts_at is after
    midnight (the same work day); ctx None applies to every working context."""
    out = []
    for p in ((cal or {}).get("active") or {}).get(day) or []:
        if not isinstance(p, dict) or not common.ticket_key(p.get("ticket")):
            continue
        try:
            at = common.workday_instant(day, p.get("start") or "00:00", cfg or {}) if p.get("start") else \
                common.day_bounds(day, cfg or {})[0]
        except (ValueError, TypeError):
            continue
        ctx = common.norm_path(p["ctx"]) if p.get("ctx") else None
        out.append({"ticket": common.ticket_key(p["ticket"]), "at": at, "ctx": ctx})
    return sorted(out, key=lambda p: p["at"])


# --------------------------------------------------------------------------- the resolver

def split_at(intervals, cuts):
    """Intervals cut at each instant of `cuts` strictly inside them (the parts keep every field; ids get #n)."""
    out = []
    for iv in intervals:
        pts = [c for c in cuts if iv["start"] < c < iv["end"]]
        if not pts:
            out.append(iv)
            continue
        edges = [iv["start"]] + pts + [iv["end"]]
        for k in range(len(edges) - 1):
            out.append(dict(iv, start=edges[k], end=edges[k + 1], id="%s#%d" % (iv.get("id") or "", k)))
    return out


def _row(iv, ticket, state, reason):
    return dict(iv, ticket=ticket, state=state, reason=reason)


def _confirm_hint(t, at):
    return "if you switched to %s, add `active: %s %s` with /cg:log" % (t, _hhmm(at), t)


class Resolver:
    def __init__(self, cfg, day, ev=None, leds=None, cal=None, carried=None, verify=None, prs=None):
        self.cfg = cfg or {}
        self.day = day
        self.ev = ev or Evidence(self.cfg)
        self.leds = leds
        self._prs = prs
        self.picks = picks(cal, day, self.cfg)
        self.carried = carried  # {ctx: {"ticket", "since", "source"}} | callable(ctx) -> that | None
        self.verify = verify  # callable(ticket, branch, repo) -> bool | None (no branch is verified)

    @property
    def prs(self):
        if self._prs is None:
            self._prs = PRIndex(self.cfg, self.leds)
        return self._prs

    def _carried(self, ctx):
        if callable(self.carried):
            return self.carried(ctx)
        return (self.carried or {}).get(ctx)

    def _branch_ticket(self, iv):
        k = (iv.get("branch") or None, iv.get("repo") or None)
        memo = self.__dict__.setdefault("_bt", {})
        if k not in memo:
            memo[k] = common.work_branch_ticket(k[0], self.cfg, k[1])
        return memo[k]

    def _verified(self, iv, ticket):
        return bool(ticket and self.verify and iv.get("branch") and
                    self.verify(ticket, iv.get("branch"), iv.get("repo") or None))

    def _active(self, iv, sel, why_prefix=""):
        """The active ticket of the interval's session: (row, sel)."""
        t0, t1 = iv["start"], iv["end"]
        bt = self._branch_ticket(iv)
        if sel:
            kind, detail = self.ev.state(sel["ticket"], t0, t1)
            if kind is None:
                return _row(iv, None, "pending", why_prefix + detail), sel
            if kind == "dev":
                if bt and bt != sel["ticket"] and iv.get("intent") != "reference" and self._verified(iv, bt) and \
                        self.ev.state(bt, t0, t1)[0] == "dev":  # your own working branch of another eligible ticket
                    sel = {"ticket": bt, "since": t0.isoformat(timespec="seconds"), "source": "branch"}
                return self._allocate_active(iv, sel), sel
            sel = None  # it left development (or you): choose again
        dev, why = self.ev.dev_tickets(t0, t1)
        if dev is None:
            return _row(iv, None, "pending", why_prefix + why), None
        if len(dev) == 1:
            sel = {"ticket": dev[0], "since": t0.isoformat(timespec="seconds"), "source": "only"}
        elif bt in dev and self._verified(iv, bt):
            sel = {"ticket": bt, "since": t0.isoformat(timespec="seconds"), "source": "branch"}
        elif not dev:
            return _row(iv, None, "held", why_prefix + "no ticket assigned to you is In Development"), None
        else:
            return _row(iv, None, "pending", why_prefix + "choose the active ticket: %s (an `active:` line in "
                                                         "/cg:log)" % common.truncate(", ".join(dev), 120)), None
        return self._allocate_active(iv, sel), sel

    def _allocate_active(self, iv, sel):
        t = sel["ticket"]
        obs = iv.get("observed")
        bt = self._branch_ticket(iv)
        br = str(iv.get("branch") or "")
        others = [x for x in [obs] + list(iv.get("refs") or []) if x and x != t]
        others = list(dict.fromkeys(others))
        elsewhere = bool(others or (iv.get("kind") == "turn" and bt is None and
                                    (br.startswith("detached@") or br.split("/")[0].lower() == "release")))
        if obs and obs != t:
            why = "%s was active while %s was inspected" % (t, obs)
        elif others:
            why = "%s was active while %s was compared" % (t, ", ".join(others))
        elif elsewhere:
            why = "%s was active while another branch was inspected" % t
        elif obs == t:
            why = "worked on %s" % t
        else:
            why = "%s was the active ticket (%s)" % (t, {"only": "your only In Development ticket", "branch":
                                                         "your working branch", "confirmed": "your pick",
                                                         "switch": "you switched to it", "carried":
                                                         "your earlier selection"}.get(sel.get("source"), "selected"))
        return dict(_row(iv, t, "allocated", why), inspected=elsewhere, inspect_of=others)

    def _completed(self, iv, x, sel):
        st, why, _ = pr_proof(self.cfg, x, self.day, index=self.prs)
        if st == "verified":
            return dict(_row(iv, x, "allocated", why), inspected=False), sel
        return _row(iv, x, "held" if st == "missing" else "pending", why), sel

    def decide(self, iv, sel):
        t0, t1 = iv["start"], iv["end"]
        x = iv.get("explicit")
        intent = iv.get("intent")
        if iv.get("kind") != "turn":  # a commit, run or comment: its own ticket or nothing (no context to fall to)
            if not x:
                return _row(iv, None, "held", "no ticket"), sel
            kind, detail = self.ev.state(x, t0, t1)
            if kind is None:
                return _row(iv, None, "pending", detail), sel
            if kind == "dev":
                return dict(_row(iv, x, "allocated", "worked on %s" % x), inspected=False), sel
            if kind == "completed":
                return self._completed(iv, x, sel)
            if kind == "other":
                return _row(iv, x, "held", "%s was %s, not In Development or Development Completed" % (x, detail)), sel
            return _row(iv, None, "held", detail), sel
        if intent == "reference" or not x:
            return self._active(iv, sel)
        kind, detail = self.ev.state(x, t0, t1)
        if kind is None:
            return _row(iv, None, "pending", detail), sel
        if kind == "dev":
            if intent == "switch" or intent is None or (sel and sel["ticket"] == x):
                if not sel or sel["ticket"] != x:
                    sel = {"ticket": x, "since": t0.isoformat(timespec="seconds"), "source": "switch"}
                return dict(_row(iv, x, "allocated", "worked on %s" % x), inspected=False), sel
            # a plain mention of an eligible ticket that isn't the active one: allocated only when the existing rules
            # select it (your only In Development ticket, your verified working branch); otherwise confirm it
            row, nsel = self._active(iv, sel)
            if row["state"] == "allocated" and row["ticket"] == x:
                return row, nsel
            cur = "while %s was active" % sel["ticket"] if sel else "with no active ticket selected"
            return _row(iv, None, "pending", "you named %s %s: %s" % (x, cur, _confirm_hint(x, t0))), sel
        if kind == "completed":
            return self._completed(iv, x, sel)
        if kind == "other":
            return _row(iv, x, "held", "%s was %s, not In Development or Development Completed" % (x, detail)), sel
        # someone else's ticket (or not one of yours in a development status)
        if intent == "switch":
            return _row(iv, None, "held", detail), sel
        if intent is None:  # a row from before intents were recorded: as before, the active ticket
            return self._active(iv, sel)
        cur = sel["ticket"] if sel else "your active ticket"
        return _row(iv, None, "pending", "%s, and this work doesn't say it was for %s: if it was, log it with a "
                                         "`time:` line in /cg:log" % (detail, cur)), sel

    def resolve(self, intervals):
        """-> {"intervals": [row], "final": {ctx: sel}}; each row is the interval plus ticket, state
        (allocated | held | pending) and reason."""
        by = {}
        for iv in intervals:
            by.setdefault(iv.get("ctx"), []).append(iv)
        rows, final = [], {}
        cuts = self.ev.cut_points() if hasattr(self.ev, "cut_points") else []
        for ctx in sorted(by, key=lambda c: c or ""):
            mine = [p for p in self.picks if p["ctx"] is None or p["ctx"] == common.norm_path(ctx or "")]
            # a status or assignee change, the read's time or your pick inside a turn: decide each part on its own
            ivs = split_at(by[ctx], sorted(set(cuts) | ({p["at"] for p in mine} if ctx is not None else set())))
            ivs.sort(key=lambda i: (i["start"], i.get("id") or ""))
            if ctx is None:  # lead-up windows outside any session: their own ticket or nothing
                for iv in ivs:
                    rows.append(self.decide(iv, None)[0])
                continue
            ctx_sel = self._carried(ctx)
            if ctx_sel:
                ctx_sel = dict(ctx_sel, source="carried")
            sess, applied = {}, set()
            for iv in ivs:
                sid = iv.get("session") or ""
                if sid not in sess:
                    sess[sid] = ctx_sel  # a new session (a restart) starts from the context's selection
                sel = sess[sid]
                for k, p in enumerate(mine):
                    if p["at"] <= iv["start"] and (sid, k) not in applied:
                        applied.add((sid, k))
                        sel = {"ticket": p["ticket"], "since": p["at"].isoformat(timespec="seconds"),
                               "source": "confirmed"}
                row, sel = self.decide(iv, sel)
                rows.append(row)
                sess[sid] = sel
                if sel and (not ctx_sel or ctx_sel["ticket"] != sel["ticket"]):
                    ctx_sel = sel
            if ctx_sel:
                final[ctx] = ctx_sel
        rows.sort(key=lambda r: (r["start"], r.get("id") or ""))
        return {"intervals": rows, "final": final}


# --------------------------------------------------------------------------- minutes

def summarize(rows, idle_minutes):
    """Minutes per row (overlaps split evenly, each minute once: timesheet.union_minutes over every row, allocated or
    not) and the allocated blocks. Each block carries `alloc` (its allocated windows, so only evidence from them can
    describe it) and `inspected` ([(start, end, [tickets observed])] where it covered inspecting other work).
    -> (blocks, not_in_jira [{"state", "ticket", "minutes", "reason"}])."""
    from . import timesheet as T
    keyed = []
    for r in rows:
        k = r["ticket"] if r["state"] == "allocated" else "~%s~%s" % (r["state"], r.get("id"))
        keyed.append((r["start"], r["end"], k))
    mins = T.union_minutes(keyed)
    blocks = [b for b in T.interval_blocks(keyed, idle_minutes) if not str(b["ticket"]).startswith("~")]
    for r in rows:
        if r["state"] != "allocated":
            continue
        for b in blocks:
            if b["ticket"] == r["ticket"] and b["start"] <= r["start"] <= b["end"]:
                b.setdefault("alloc", []).append((r["start"], r["end"]))
                if r.get("inspected"):
                    b.setdefault("inspected", []).append((r["start"], r["end"], list(r.get("inspect_of") or [])))
                break
    held = {}
    for r in rows:
        if r["state"] == "allocated":
            continue
        m = mins.get("~%s~%s" % (r["state"], r.get("id")), 0.0)
        k = (r["state"], r.get("ticket") or "", r["reason"])
        held[k] = held.get(k, 0.0) + m
    out = [{"state": s, "ticket": t or None, "minutes": int(m + 1e-6), "reason": why}
           for (s, t, why), m in sorted(held.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])) if m >= 1]
    return blocks, out


def note_text(held):
    """The closing-note sentence for time kept out of Jira (local: the DM to yourself, the preview, the draft table)."""
    from . import timesheet as T
    parts = []
    for h in held or []:
        who = "on %s " % h["ticket"] if h.get("ticket") else ""
        parts.append("%s %s(%s: %s)" % (T.jira_dur(h["minutes"]), who, h["state"], h["reason"]))
    return ("Not in the Jira entries: %s." % "; ".join(parts)) if parts else ""
