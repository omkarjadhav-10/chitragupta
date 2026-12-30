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
  Git host   data/activity/<repo>.json (activity.collect_prs) through activity.pr_evidence: PRs authored by your confirmed
             provider account, with their creation time and the one ticket each is for, or why none.
  controls   JiraWorklog.controls(day): checkouts and the tickets you named, with their instants and no minutes, also of
             turns that only moved between branches. worktimeline.steps gives the order everything applies in: a turn is
             decided in parts, and what you typed or picked counts once, at its time.
  picks      data/calendar.json "active" (an `active:` inbox line through /cg:log): your choice of the active ticket,
             for one working context (`in <path>`, or `in session:<id>` for a session outside a repository) or, without
             `in`, for every context (there it holds on no branch).
  branches   `link(branch, repo)`: the branch's ticket from branch tracking's cached records (gittrack.branch_link:
             your /cg:branch link first, an unlink honoured, then the key in the name); `verify(ticket, branch, repo)`:
             whether it is your own working branch of that ticket (your recorded commits on it, your PR from it, or
             your link). A branch name alone is not verified.

Rules (docs/worklog-planning.md, "Jira-aware attribution")
  1  Eligible: assigned to one of your confirmed Jira accounts, in a configured status (jira_worklog.attribution
     dev_statuses / completed_statuses: names or ids, never a status category), at the time of the work. A ticket you
     started before you moved it counts as In Development from your first work on it that work day, once its move to In
     Development later that day, or a commit or PR of yours for it that day, shows it (worklogstart). Until the day is
     over that time is pending with what to do; after a read past the end of the day without either it is held.
  2  Each working context (a worktree, else a session) keeps one active In Development ticket, decided in this order:
     a. your pick (`active:`) or your own words ("switch my work to ABC-1003"; naming your In Development ticket while
        nothing is active) hold on the branch where you made them, until that context checks out another branch (a
        later work day included; a turn in another repository checks nothing out); a pick without `in` holds on no
        branch; a held ticket that left development is never replaced by another: Development Completed, rule 3;
        another status of yours, held on it;
     b. else your own ticket's branch decides: In Development, it becomes the active ticket (a commit isn't needed);
        Development Completed, rule 3 when the branch is verified as yours; another status, the time is held on it;
     c. else the selection the context has (made earlier today, or carried from up to carry_days work days back);
        a colleague's branch, a release branch, detached HEAD or a comparison is inspected for it;
     d. with no selection, your only In Development ticket; otherwise you choose (pending). A ticket that counts only
        since you started on it (rule 1) is a candidate only for work that is about it. It cannot become the
        default for unrelated work in another context.
     A plain mention (or its continuation) never switches or pins: a mention of another eligible ticket while one is
     active, a comparison, a checkout, a URL or pasted text never switches it, and a mention of the selected ticket
     follows these rules like any other turn; a plain mention stays pending until you confirm. Work you name on
     someone else's ticket without saying it is for yours stays pending.
  3  The ticket is chosen first, by rule 2; whether its time counts is decided once after that (Resolver._eligible) and
     never changes the ticket. It counts with a PR of yours for that exact ticket (prlink: its source branch and title
     name it and no other) opened the same workday: always for a Development Completed ticket (work you name on it, or
     do on its verified branch), and for an In Development one too under the strict rule (worklogpolicy: pr_policy
     authored_same_workday), where the PR must also be in a repository the ticket has work in. Until a complete read of
     your PRs shows one it is pending, and once the day is over and a complete later read of the repositories where the
     ticket has branches or commits still shows none it is held. A partial read never proves there was no PR; a
     repository without a Git host never holds the proof up (when none of yours has one, no PR can be shown and the time
     is held once a read after the day finds that); one whose account isn't confirmed waits with the fix.
  4  Status and assignment are taken at the time of the work, from dated history (jiraevidence); work after the last
     Jira read, or without history, is pending with a short reason and settled on a later refresh. Nothing counts before
     the ticket was created. A history read before stays valid up to that read when a later changelog fails, and a ticket
     whose history is missing only holds up the decisions that need it. A ticket you name, pick or work on the branch of
     counts on its own verified history, also after an incomplete search; "your only In Development ticket" needs a
     complete one.
  5  Each interval is allocated, held or pending; only allocated minutes reach a Jira entry. When attribution is on
     but cannot run (no confirmed Jira account), every interval is pending with that reason: the worklog never falls
     back to per-turn tickets or a padded day for Jira. Each row kept out carries a reason code: the closing note
     groups them by cause (summarize, note_text).
"""
import datetime as _dt
import os

from bisect import bisect_right

from . import common
from . import worklogpolicy as P
from . import worklogstart as S

RULES_V = 7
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
    s["pr_policy"] = P.effective(cfg)["value"]  # None: no usable value, so mode() blocks
    return s


def mode(cfg):
    """("on" | "blocked" | "off", why).
    on       every prerequisite is there: the resolver decides from the cached evidence.
    blocked  attribution is enabled and the Jira MCP is on, but a prerequisite is missing (no Jira account confirmed
             in your profile, no development status configured, no usable pull request rule: worklogpolicy): the
             worklog stays measured and every interval is pending with `why`. It never falls back to per-turn tickets or
             a padded day.
    off      jira_worklog.attribution.enabled is false (your choice), or the Jira MCP is off (nothing can be posted):
             the ticket is inferred from the turn, and its duration still comes from recorded activity."""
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
    why = P.effective(cfg)["why"]
    return ("blocked", why) if why else ("on", "")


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


class Reason(str):
    """A row's reason text that also carries a code and its parameters, so the kept-out note can group the rows by
    cause (summarize) while the text stays what every other reader shows. A plain str is a reason without a code."""

    def __new__(cls, text, code, **params):
        r = str.__new__(cls, text)
        r.code, r.params = code, params
        return r


# What settles the time a row keeps out of Jira (its reason code): a later read (SETTLES), or a line or setting of
# yours (NEEDS_YOU). Any other code (and a held row) is kept out as decided.
SETTLES = ("jira_read", "jira_partial", "jira_missing", "history", "assignee",
           "pr_wait", "pr_stale", "pr_other_day", "pr_author", "pr_repo")
NEEDS_YOU = ("choose", "commit_conflict", "named", "not_yours_named", "not_moved", "pr_partial", "pr_link", "pr_day", "branch_unverified",
             "created", "blocked")


def _dated_v1(rec):
    """A version-1 record whose rows all say when they were read: a row without its own time was written by the read of
    `read_at`. (What such a record proves is decided by jiraevidence: dated changes only.)"""
    at = rec.get("read_at")
    if rec.get("v") not in (None, 1) or not isinstance(rec.get("issues"), dict) or not at:
        return rec
    rows = {k: dict(r, seen_at=r.get("seen_at") or at, history_at=r.get("history_at") or (at if r.get("history") else None))
            for k, r in rec["issues"].items() if isinstance(r, dict)}
    return dict(rec, issues=rows)


class Evidence:
    """What the background read proves about your tickets, as it counts under the configuration now (jiraevidence.load):
    a record read for other accounts, another server, other projects or statuses says nothing until the next read.
    `blocked`: a reason attribution can't run at all (mode "blocked"): nothing is known.

    Two questions with two answers:
      state(key, t0, t1)   one ticket: decided by that ticket's own verified history, creation time included, whether or
                           not the search that returned it was complete
      covers(t1)           whether the listed tickets are all of yours for work up to t1: needs a complete search. Only
                           then does "your only In Development ticket" (dev_tickets) or "not one of your tickets" hold

    read_at: the last complete search in this scope, or None. issues: {KEY: evidence} (jiraevidence)."""

    def __init__(self, cfg, rec=None, blocked=None):
        from . import jiraevidence, profile
        self.s = settings(cfg)
        pol = self.pol = profile.Policy(cfg or {})
        self.ids = pol.jira_ids()
        self._memo, self._facts, self._keycuts, self._cuts = {}, {}, {}, None
        self.snap = None
        self.last_try, self.partial = None, False
        if blocked:
            self.read_at, self.issues, self.missing = None, {}, Reason(blocked, "blocked")
            return
        rec = rec if rec is not None else (common.read_json(tickets_path(), {}) or {})
        rec = _dated_v1(rec) if isinstance(rec, dict) else {}
        snap = self.snap = jiraevidence.load(cfg, rec)
        st = rec.get("statuses") if isinstance(rec.get("statuses"), dict) else None
        same = st is None or (sorted(st.get("dev") or []) == sorted(self.s["dev_statuses"]) and
                              sorted(st.get("completed") or []) == sorted(self.s["completed_statuses"]))
        ok = snap.eligible and same and bool(self.ids)
        self.read_at = snap.last_complete_at if ok else None
        self.issues = snap.issues if ok else {}
        self.last_try = snap.last_attempt_at if ok else None
        self.partial = bool(ok and self.last_try and snap.coverage.get("state") == "partial")
        if not rec:
            missing = "Jira has not been read for your tickets yet"
        elif not ok and rec.get("binding") != pol.jira_binding():
            missing = "the Jira read was for other accounts than the ones confirmed now"
        elif not same:
            missing = "the configured statuses changed since the last Jira read (the next read settles it)"
        elif not ok:
            missing = "your Jira projects or server changed since the last Jira read (the next read settles it)"
        elif self.read_at:
            missing = ""
        elif snap.legacy and rec.get("read_at"):
            missing = "waiting for the first complete Jira read since the upgrade"
        elif self.partial:
            missing = "the Jira search was incomplete, so your other tickets aren't known yet"
        else:
            missing = "the Jira read failed (%s)" % common.truncate(str(rec.get("error") or "no result"), 80)
        self.missing = Reason(missing, "jira_missing") if missing else ""

    def _cuts_of(self, key):
        if key not in self._keycuts:
            self._keycuts[key] = self.snap.cuts(key) if self.snap else []
        return self._keycuts[key]

    def cut_points(self):
        """The instants where what this read says about the work can change: each ticket's creation, status and assignee
        changes, the end of its verified history, the last time it was listed, and the last complete search (work after
        it waits for the next read). An interval spanning one is decided in parts, so a turn that ran across a status
        move or past the read is judged by the state at each moment."""
        if self._cuts is None:
            pts = {self.read_at} if self.read_at else set()
            for k, e in self.issues.items():
                pts.update(self._cuts_of(k))
                pts.add(_at(e["observed_at"]))
            self._cuts = sorted(pts - {None})
        return self._cuts

    def covers(self, t1):
        """(True, "") when a complete search lists all your tickets for work up to `t1`, else (False, why)."""
        if self.read_at is None:
            return False, self.missing
        if t1 <= self.read_at:
            return True, ""
        if self.partial and self.last_try >= t1:
            return False, Reason("the last Jira search (%s) was incomplete, so your other tickets aren't known after %s" % (
                _hhmm(self.last_try), _hhmm(self.read_at)), "jira_partial", last=_hhmm(self.read_at))
        return False, self._later(t1, self.read_at)

    @staticmethod
    def _later(t1, last):
        return Reason("waiting for a Jira read after %s (last read %s)" % (_hhmm(t1), _hhmm(last)), "jira_read",
                      last=_hhmm(last))

    def _fact(self, key, t, through):
        """snap.facts_at(key, t), looked up once per stretch between the ticket's cut points."""
        k = key, bisect_right(self._cuts_of(key), t), bool(through and t <= through)
        if k not in self._facts:
            self._facts[k] = self.snap.facts_at(key, t)
        return self._facts[k]

    def state(self, key, t0, t1):
        """(kind, detail) of ticket `key` for work from t0 to t1. kind: dev | completed | other (yours, another status,
        or not created yet) | not-mine | outside (a complete search does not list it: not yours in a development status)
        | None (unknown: detail says why). Memoized: a read's answer for a past moment does not change."""
        mk = (key, t0, t1)
        if mk not in self._memo:
            self._memo[mk] = self._state(key, t0, t1)
        return self._memo[mk]

    def _state(self, key, t0, t1):
        e = self.issues.get(key)
        outside = Reason("%s is not assigned to you in a development status" % key, "outside", ticket=key)
        if e is None:
            ok, why = self.covers(t1)
            if ok and not self.pol.project_in_scope(key):
                outside = Reason("%s isn't one of your profile's Jira projects (/cg:setup)" % key.split("-")[0],
                                 "project", ticket=key)
            return ("outside", outside) if ok else (None, why)
        seen, through = _at(e["observed_at"]), _at(e["last_verified_at"])
        f = self._fact(key, t0, through)
        if f["state"] == "before_creation":
            first = self.snap.facts_at(key, _at(e["created_at"]))
            if first["mine"] is False or first["state"] != "known" and e["owner"]["mine"] is False:
                return "not-mine", self._not_mine(key)
            return "other", "not created yet"
        if f["state"] == "known" and t1 <= through:
            if f["mine"] is None:
                return None, Reason("no assignee history for %s yet" % key, "assignee", ticket=key)
            if not f["mine"]:
                return "not-mine", self._not_mine(key)
            return status_kind(f["status"], f["status_id"], self.s), str(f["status"] or f["status_id"])
        # beyond what its own history proves
        if t1 > seen:
            if self.read_at and seen < self.read_at and t1 <= self.read_at:
                return "outside", outside  # a complete search after it was last seen no longer lists it
            return None, self._later(t1, max(seen, self.read_at or seen))
        if e["owner"]["mine"] is False:
            return "not-mine", self._not_mine(key)
        unborn = f["state"] == "unknown" and str(f["reason"]).startswith("created_")
        if unborn:  # it may not have existed yet: no difference when its first status doesn't count either
            first = e["status_history"][0] if e["status_history"] else None
            st, sid = (first["from"], first["from_id"]) if first else (e["verified_status"]["name"],
                                                                       e["verified_status"]["id"])
            if status_kind(st, sid, self.s) == "other":
                return "other", str(st or sid)
        if unborn and f["reason"] != "created_missing":
            first = min(c for c in [_at(e["first_observed_at"])] + self._cuts_of(key) if c)
            return None, Reason("Jira's creation time of %s can't be read, so work before %s can't be checked: if it was "
                                "for %s, log it with a `time:` line in /cg:log" % (key, _hhmm(first), key),
                                "created", ticket=key)
        return None, Reason("waiting for the status history of %s" % key, "history", ticket=key)

    def moves(self, key):
        """`key`'s way into development as its verified history tells it: {"floor" (its creation, or the first dated sign
        of it), "reached" (when it first was in a development or completed status, None: not up to `through`), "into"
        [(when, status)] (its moves into a development status), "through" (how far the history reaches)}. None for a
        ticket whose history wasn't read."""
        e = self.issues.get(key)
        through = _at(e["last_verified_at"]) if e else None
        if not through:
            return None
        rows, vs = e["status_history"], e["verified_status"]
        first = (rows[0]["from"], rows[0]["from_id"]) if rows else (vs["name"], vs["id"])
        floor = _at(e["created_at"]) or min(t for t in [_at(e["first_observed_at"])] + self._cuts_of(key) if t)
        reached, into = floor if status_kind(*first, self.s) != "other" else None, []
        for r in rows:
            at, kind = _at(r["at"]), status_kind(r["to"], r["to_id"], self.s)
            reached = reached or (at if kind != "other" else None)
            if kind == "dev":
                into.append((at, str(r["to"] or r["to_id"])))
        return {"floor": floor, "reached": reached, "into": into, "through": through}

    @staticmethod
    def _not_mine(key):
        return Reason("%s is not assigned to you" % key, "not_mine", ticket=key)

    def dev_tickets(self, t0, t1):
        """([keys] In Development and yours at t0, why) or (None, why) when no complete search covers the work: an
        incomplete list never says which ticket is your only one. A ticket whose state isn't known yet (its history
        wasn't read) is left out of the keys and named in `why`, so it never blocks a decision that doesn't need it; a
        caller that needs the complete list (the only In Development ticket, none at all) waits while `why` is set."""
        mk = ("*dev*", t0, t1)
        if mk in self._memo:
            return self._memo[mk]
        ok, why = self.covers(t1)
        if not ok:
            return None, why
        out, unknown = [], []
        for k in sorted(self.issues):
            kind, detail = self.state(k, t0, t1)
            if kind is None:
                unknown.append((k, detail))
            elif kind == "dev":
                out.append(k)
        why = ""
        if len(unknown) == 1:
            why = unknown[0][1]
        elif unknown:
            keys = [k for k, _ in unknown]
            why = Reason("waiting for the status history of %s" % common.truncate(", ".join(keys), 80), "history",
                         ticket=keys[0])
        self._memo[mk] = (out, why)
        return self._memo[mk]


# --------------------------------------------------------------------------- Git-host evidence (authored PRs)

def ledgers():
    d = common.hp("data", "activity")
    out = []
    for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if fn.endswith(".json"):
            led = common.read_json(os.path.join(d, fn), None)
            if isinstance(led, dict) and led.get("v") == 1:
                out.append((fn, led))
    # A migrated path-specific ledger supersedes the old folder-only copy.
    migrated = {led.get("migrated_from") for _, led in out}
    return [led for fn, led in out if fn not in migrated]


def _norm_branch(b):
    b = str(b or "").strip()
    for p in ("refs/heads/", "refs/remotes/origin/", "origin/"):
        if b.startswith(p):
            b = b[len(p):]
    return b


# a PR read that stays incomplete until you change a setting ("unconfigured": a Git host without a confirmed account
# of yours, or without its CLI)
FIXABLE_READS = ("unavailable", "partial", "unconfigured")


class PRIndex:
    """Your authored PRs from every ledger kept under the profile signature now, read and indexed once (per draft
    build): by ticket and by repository and source branch. Which ticket a PR is for, and whether it is yours in that
    repository, is activity.pr_evidence's decision (your unlinks included), the one Today and My progress show. Keep
    each repository's last PR read (complete or not, and when: needed to prove that no PR was opened). `hostless`: the
    latest read of a repository with no Git host (no PR can be opened there), which proves no PR when no repository has
    a Git host at all.

      by_ticket  {KEY: [(created, evidence row, repository name)]}: your PRs for exactly that ticket
      near       {KEY: [(created, evidence row, repository name, code)]}: PRs that name it and don't count: `pr_link` (the
                 link isn't unique, or you unlinked it) or `pr_author` (not by an account confirmed as yours)"""

    def __init__(self, cfg, leds=None):
        from . import activity, gitcmd, prlink, profile
        pol = profile.Policy(cfg or {})
        sig = profile.signature(cfg or {})
        prefixes = (cfg or {}).get("ticket_prefixes") or []
        self.by_ticket, self.near, self.branches = {}, {}, set()
        self.locations, self._folders = {}, {}
        for path in pol.p["repos"]:
            self._location(path)
        self.reads = {}  # repository key -> (status, read time when complete else None, name)
        self.whole = {}  # repository key -> its last complete read, also when a later one failed
        self.hostless = None
        self.aliases = {}
        self.uncertain = set()
        covered = set()
        for led in leds if leds is not None else ledgers():
            if led.get("profile_sig") != sig:
                continue
            repo = led.get("repo") if isinstance(led.get("repo"), dict) else {}
            location = self._location(repo.get("path"))
            if repo.get("path"):
                covered.add(activity.location_id(repo["path"]))
            prs = led.get("prs") if isinstance(led.get("prs"), dict) else {}
            status = prs.get("status")
            if not repo.get("provider") and not led.get("identity_unknown"):  # no Git host: no PR of yours can be there, so it never holds the proof up
                t = _at(prs.get("fetched_at"))
                if t and (self.hostless is None or t > self.hostless):
                    self.hostless = t
                continue
            read = _at(prs.get("last_ok_at") or prs.get("fetched_at")) if status == "ok" else None
            rk = repo.get("key") or gitcmd.repo_key(repo.get("path") or repo.get("name") or "")
            ident = (repo.get("id") or "", activity.location_id(repo["path"]) if repo.get("path") else rk)
            for alias in (rk, repo.get("id"), repo.get("path"), ident[1]):
                if alias:
                    self.aliases.setdefault(alias, set()).add(ident)
            if led.get("identity_unknown"):
                self.uncertain.add(location)
                status, read = "identity unknown", None
            name = repo.get("name") or rk or "a repository"
            self.reads[ident] = (status or "not read", read, name)
            whole = None if led.get("identity_unknown") else read or _at(prs.get("last_complete_at"))
            if whole:
                self.whole[ident] = whole
            if not repo.get("id") or status in ("unconfigured", "identity unknown"):
                continue
            unlinks = activity.unlinked(cfg or {}, repo.get("path"))
            for row in activity.pr_evidence(cfg or {}, led, pol, sig, unlinks)["rows"]:
                got = (_at(row["created_at"]), row, repo.get("name") or "")
                if row["ticket"]:
                    self.by_ticket.setdefault(row["ticket"], []).append(got)
                    if row["branch"] and location:
                        self.branches.add((location, row["branch"], row["ticket"]))
                else:
                    self._near(row["link"]["candidates"], got, "pr_link")
            for it in (prs.get("items") or {}).values():
                if isinstance(it, dict) and _at(it.get("created_at")) and activity.pr_owned(pol, led, it) is not True:
                    link = prlink.of_item(it, prefixes, unlinks.get(prlink.source_ref(it.get("branch"))) or ())
                    self._near(link["candidates"], (_at(it["created_at"]), {
                        "number": it.get("number"), "repo_id": repo["id"], "link": link}, repo.get("name") or ""),
                        "pr_author")
        if leds is None:
            for path in pol.p["repos"]:
                loc = activity.location_id(path)
                if loc not in covered:
                    name = gitcmd.repo_key(path)
                    identity = ("", loc)
                    self.reads[identity] = ("not read", None, name)
                    for alias in (name, path, loc):
                        self.aliases.setdefault(alias, set()).add(identity)
        self.complete_at, self.incomplete, self.fixable = self.completeness()

    def _near(self, keys, got, code):
        for k in keys:
            self.near.setdefault(k, []).append(got + (code,))

    def _location(self, path):
        """Remember the full location behind a folder name. Linked worktrees share their main repository."""
        from . import activity, gittrack
        if not isinstance(path, str) or not path:
            return None
        folder = activity.location_id(path)
        root = activity.location_id(gittrack.main_worktree(path) or path)
        self.locations.setdefault(os.path.basename(folder), set()).add(root)
        return root

    def verifies_branch(self, repo, branch, ticket, commits):
        """A PR from this branch in this repository, or a recorded commit on it for this ticket. Ticket commit
        records have just a folder name. Never use a name shared by distinct known repositories as proof."""
        from . import activity, gittrack
        if not repo:
            return False
        root = activity.location_id(gittrack.main_worktree(repo) or repo)
        if root in self.uncertain:
            return False
        if (root, branch, ticket) in self.branches:
            return True
        names = {os.path.basename(activity.location_id(repo)), os.path.basename(root)}
        usable = {name for name in names if name and self.locations.get(name, {root}) == {root}}
        return any(isinstance(c, dict) and _norm_branch(c.get("ref")) == branch and
                   str(c.get("repo_name") or "").lower() in usable for c in commits)

    def completeness(self, repos=None):
        """(complete_at, [incomplete "name (status)"], [names a setting of yours keeps incomplete]) over the
        repositories `repos` (keys: where a ticket has branches or recorded commits) when any of them was read, else
        over every repository with a Git host. complete_at is the oldest complete read among them. With no repository
        with a Git host but one without (`hostless`), its latest read is complete: no PR can exist anywhere."""
        keys = self._idents(repos) or set(self.reads)
        at, bad, fix = None, [], []
        for k in sorted(keys):
            status, read, name = self.reads[k]
            if sum(1 for x in keys if self.reads[x][2] == name) > 1:
                import hashlib
                name += " [" + hashlib.sha256(k[1].encode()).hexdigest()[:8] + "]"
            if read is None:
                bad.append("%s (%s)" % (name, status))
                if status in FIXABLE_READS:
                    fix.append(name)
            elif at is None or read < at:
                at = read
        if not keys:
            if getattr(self, "hostless", None):
                return self.hostless, [], []
            bad.append("no repository with a Git host has been read")
        return at, bad, fix

    def _idents(self, repos):
        from . import activity
        keys = set()
        for alias in repos or ():
            keys.update(self.aliases.get(alias, ()))
            if "/" in alias or "\\" in alias:
                keys.update(self.aliases.get(activity.location_id(alias), ()))
        return keys

    def closed(self, end, repos=None):
        """Every repository of `repos` (as in completeness) was read completely at or after `end`."""
        keys = self._idents(repos) or set(self.reads)
        if not keys:
            return bool(self.hostless and self.hostless >= end)
        return all(self.whole.get(k) and self.whole[k] >= end for k in keys)

    def related(self, where=None, repos=None):
        """The identities of the repositories a ticket's work belongs to: the one worked in (`where`, a folder) and those
        with its branches or commits (`repos`). None when none of them is known. A folder name that several known
        repositories share identifies none of them."""
        from . import activity, gittrack
        ids, vague = set(), False
        if where:
            if where not in self._folders:
                self._folders[where] = {activity.location_id(where),
                                        activity.location_id(gittrack.main_worktree(where) or where)}
            for folder in self._folders[where]:
                ids |= {i for i, _ in self.aliases.get(folder, ()) if i}
        for alias in repos or ():
            got = {i for i, _ in self._idents([alias]) if i}
            vague = vague or len(got) > 1
            ids |= got if len(got) == 1 else set()
        return frozenset(ids) if ids or vague else None


def pr_proof(cfg, key, day, leds=None, index=None, repos=None, related=None):
    """("verified" | "missing" | "waiting", reason, pr) for time on ticket `key` on `day`.

    verified: a PR authored by a confirmed account of yours, linked to exactly this ticket by its source branch and title
    (prlink; never the target branch), created on the same configured work day; any target branch counts, and what became
    of the PR since does not matter. `related`: the repositories the PR may be in (PRIndex.related), or None for any of
    yours.
    missing: the day is over and a complete read of the PRs after it shows none, in the repositories `repos` where the
    ticket has branches or recorded commits (every repository with a Git host when none of those was read).
    waiting: anything else. The reason's code says what for:
      pr_link       a PR of that day names the ticket, but not only it, or you unlinked it (you settle it)
      pr_day        a PR was opened on this day by one clock and on another day by the other (you settle it)
      pr_partial    a repository's PR read stays incomplete until you change a setting (you settle it)
      pr_repo       your PR of that day is in a repository without work of this ticket
      pr_author     a PR of that day is by an account not confirmed as yours
      pr_other_day  your PR for the ticket was opened on another work day
      pr_stale      a PR read failed or is missing
      pr_wait       no PR of yours has been seen yet"""
    idx = index or PRIndex(cfg, leds)
    lead = "waiting for authored PR evidence for %s" % key
    away, unclear, other = None, None, None
    for f in sorted(idx.by_ticket.get(key) or [], key=lambda f: f[0]):
        when = P.day_match(f[0], day, cfg)
        if when == "other":
            other = f
        elif related is not None and f[1].get("repo_id") not in related:
            away = away or f
        elif when == "unclear":
            unclear = unclear or f
        else:
            return "verified", "your PR #%s for %s (%s) was opened at %s" % (f[1].get("number"), key, f[2], _hhmm(f[0])), f[1]
    near = {}
    for f in sorted(getattr(idx, "near", {}).get(key) or [], key=lambda f: f[0]):
        if P.day_match(f[0], day, cfg) == "same":
            near.setdefault(f[3], f)

    def wait(code, text, **kw):
        return "waiting", Reason("%s: %s" % (lead, text), code, ticket=key, **kw), None

    if "pr_link" in near:
        _, row, name, _ = near["pr_link"]
        fix = ("Link the branch again with /cg:branch link if it is" if row["link"]["code"] == "excluded" else
               "Name only %s in its branch and title if it is" % key)
        return wait("pr_link", "PR #%s (%s) doesn't count for it. %s %s" % (
            row.get("number"), name, row["link"]["reason"], fix))
    if unclear:
        return wait("pr_day", "your PR #%s was opened at %s, which is this work day by only one of this computer's clock "
                    "and your profile's time zone: make the two match in /cg:setup" % (
                        unclear[1].get("number"), _hhmm(unclear[0])))
    end = P.day_end(day, cfg)
    if idx.closed(end, repos) if hasattr(idx, "closed") else not idx.incomplete and idx.complete_at and idx.complete_at >= end:
        why = "no PR of yours for %s was opened that day" % key
        if getattr(idx, "hostless", None) and not getattr(idx, "reads", None):
            why += " (none of your repositories has a Git host to open one on)"
        elif away:
            why += " in a repository with work of it (#%s is in %s)" % (away[1].get("number"), away[2])
        return "missing", Reason(why, "pr_missing", ticket=key), None
    at, bad, fix = idx.completeness(repos) if hasattr(idx, "completeness") else (idx.complete_at, idx.incomplete, [])
    if away:
        return wait("pr_repo", "your PR #%s is in %s, where %s has no branch or commit of yours yet" % (
            away[1].get("number"), away[2], key))
    unread = "incomplete PR read: %s" % common.truncate(", ".join(bad), 80)
    if fix:
        hint = ("to read the PRs of %s completely, install the Git host's CLI and confirm your account in /cg:setup, "
                "or take it out of your profile's repositories" % common.truncate(", ".join(fix), 60))
        return "waiting", Reason("%s (%s): %s" % (lead, unread, hint), "pr_partial", ticket=key, hint=hint), None
    need = "open your own PR that names only %s that day" % key
    if "pr_author" in near:
        _, row, name, _ = near["pr_author"]
        return wait("pr_author", "PR #%s (%s) isn't by an account confirmed as yours; %s" % (row.get("number"), name, need))
    if other:
        return wait("pr_other_day", "your PR #%s was opened on %s, another work day; %s" % (
            other[1].get("number"), common.workday(other[0], cfg or {}), need))
    if bad:
        code = "pr_stale" if getattr(idx, "reads", None) else "pr_wait"
        return "waiting", Reason("%s (%s); a later read settles it" % (lead, unread), code, ticket=key), None
    seen = _hhmm(at) if common.workday(at, cfg or {}) == day else "%s %s" % (at.astimezone().date(), _hhmm(at))
    return wait("pr_wait", "none seen by the last PR read (%s); %s" % (seen, need))


# --------------------------------------------------------------------------- picks

NON_FOLDER = ("session:", "time:")  # working contexts that are not a folder: a session outside a repository


def ctx_key(ctx):
    """A working context in comparable form: a worktree's path as common.norm_path gives it, or a context that is not
    a folder (`session:<id>`, `time:<file>`) as written, in lower case (never made into a path)."""
    c = str(ctx or "").strip()
    if not c:
        return ""
    return c.lower() if c.lower().startswith(NON_FOLDER) else common.norm_path(c)


def picks(cal, day, cfg=None):
    """Your `active:` picks of `day`: [{"ticket", "at", "ctx"}] oldest first. A time before day_starts_at is after
    midnight (the same work day); ctx None applies to every working context (ctx_key form otherwise)."""
    out = []
    for p in ((cal or {}).get("active") or {}).get(day) or []:
        if not isinstance(p, dict) or not common.ticket_key(p.get("ticket")):
            continue
        try:
            at = common.workday_instant(day, p.get("start") or "00:00", cfg or {}) if p.get("start") else \
                common.day_bounds(day, cfg or {})[0]
        except (ValueError, TypeError):
            continue
        ctx = ctx_key(p["ctx"]) if p.get("ctx") else None
        out.append({"ticket": common.ticket_key(p["ticket"]), "at": at, "ctx": ctx or None})
    return sorted(out, key=lambda p: (p["at"], p["ctx"] is not None))  # at one instant the scoped pick comes last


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
    """The interval decided: the ticket whose worklog gets it (None: no ticket's), its state (allocated | held |
    pending) and why. A Reason also gives the row its `code` and `params` (what settles kept-out time: summarize
    groups the rows by them); `reason` itself is plain text."""
    return dict(iv, ticket=ticket, state=state, reason=str(reason), code=getattr(reason, "code", None),
                params=dict(getattr(reason, "params", None) or {}))


def pick_folder(iv):
    """The working context as you type it after `in` in an `active:` line: its worktree's folder, or `session:<id>`
    (`time:<file>`) for a session outside a repository, so a pick for that session never reaches your worktrees."""
    ctx = iv.get("ctx")
    if not ctx:
        return None
    if str(ctx).lower().startswith(NON_FOLDER):
        return str(ctx)
    repo = iv.get("repo") or ""
    return repo if repo and common.norm_path(repo) == ctx else ctx


def _in_ctx(iv):
    """The interval ran in its working context's own repository (or outside any): a turn in another repository of the
    same session (an added directory, `cd ../billing`) checks nothing out in the context."""
    repo = iv.get("repo")
    return not repo or common.norm_path(repo) == ctx_key(iv.get("ctx"))


def _ctx_branch(iv):
    """The context's branch at the interval: its branch when it ran in the context's repository, else None. "HEAD" is a
    transcript's word for no branch it knows (a detached head, a rebase)."""
    b = _norm_branch(iv.get("branch")) if _in_ctx(iv) else ""
    return b if b and b != "HEAD" else None


def pick_line(day, at, ticket, folder=None):
    """An `active:` line ready to paste into /cg:log: the work day, the time, the ticket and the worktree."""
    return "`active: %s %s %s%s`" % (day, _hhmm(at), ticket, " in %s" % folder if folder else "")


def _confirm_hint(t, at, day, folder=None, prev=None):
    back = " (and another for %s from when you went back to it)" % prev if prev else ""
    return "if you switched to %s, add %s with /cg:log%s" % (t, pick_line(day, at, t, folder), back)


def _sel(ticket, at, source, iv=None):
    """A selection of the context's active ticket: since when, how it was made (only | branch | confirmed: your pick |
    switch | named: your own words | carried: an earlier day's) and the context's branch it was made on (None when
    made in another repository; in memory only). `hold` marks a carried selection your pick or words made, `bind` a
    pick whose branch the next event of its folder tells, `by` the turn whose words made it, `choose` the tickets of
    contradictory picks (no ticket until you choose)."""
    return {"ticket": ticket, "since": at.isoformat(timespec="seconds"), "source": source,
            "branch": _ctx_branch(iv) if iv else None}


EXPLICIT = ("confirmed", "switch", "named")  # your pick or your own words: they hold on the branch they were made on
SOURCES = {"only": "your only In Development ticket", "branch": "your working branch", "confirmed": "your pick",
           "switch": "you switched to it", "named": "you named it", "carried": "your earlier selection"}


def _explicit(sel):
    """A pick or words of yours, including one carried from an earlier work day."""
    return sel.get("source") in EXPLICIT or sel.get("hold", False)


class Resolver:
    def __init__(self, cfg, day, ev=None, leds=None, cal=None, carried=None, verify=None, prs=None, link=None,
                 scope=None, work=None):
        self.cfg = cfg or {}
        self.day = day
        self.ev = ev or Evidence(self.cfg)
        self.leds = leds
        self._prs = prs
        self.picks = picks(cal, day, self.cfg)
        self.carried = carried  # {ctx: {"ticket", "since", "source"}} | callable(ctx) -> that | None
        self.verify = verify  # callable(ticket, branch, repo) -> bool | None (no branch is verified)
        self.link = link  # callable(branch, repo) -> (ticket, how, mine) | None: branch tracking's link (gittrack)
        self.scope = scope  # callable(ticket) -> {repository keys with its branches or commits} | None
        self.work = work  # callable() -> (intervals, controls) of the whole work day, or None: those resolve() is given
        self._starts, self._given = None, ((), ())
        self.policy = P.effective(self.cfg)
        self._edges = P.day_edges(day, self.cfg)  # the work day in a time zone of the profile's own, else None
        self._proofs, self._repos = {}, {}  # this resolver only: one day, one build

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
        """The ticket of the interval's branch: branch tracking's link when `link` is given (your /cg:branch link
        first, an unlink honoured, then the key in the name, then commit messages or the session that created it),
        else the key in the branch name. None for a base, release or detached branch."""
        k = (iv.get("branch") or None, iv.get("repo") or None)
        memo = self.__dict__.setdefault("_bt", {})
        if k not in memo:
            got = self.link(k[0], k[1]) if self.link and k[0] else None
            memo[k] = got[0] if got else common.work_branch_ticket(k[0], self.cfg, k[1])
        return memo[k]

    def _verified(self, iv, ticket):
        return bool(ticket and self.verify and iv.get("branch") and
                    self.verify(ticket, iv.get("branch"), iv.get("repo") or None))

    def _yours(self, ticket, iv):
        """`ticket` is assigned to you at the time of the interval (in any status)."""
        return self.ev.state(ticket, iv["start"], iv["end"])[0] in ("dev", "completed", "other")

    @property
    def starts(self):
        """{KEY: start} of the tickets whose time counts, or still may, from your first work on them that day although
        their status came later (worklogstart). From the whole day, never a build's own window or your Jira comments, so
        every build of the day and every folder's decision has the same ones."""
        if self._starts is None:
            moves = getattr(self.ev, "moves", None)
            rows, ctls = self.work() if self.work and moves else self._given
            self._starts = S.starts(self.day, self.cfg, rows, ctls, self._branch_ticket, moves,
                                    lambda k: self.prs.by_ticket.get(k)) if moves else {}
        return self._starts

    def _state(self, ticket, t0, t1):
        """Evidence.state, except that your ticket in another status counts as In Development ("dev") where its later
        move, or your commit or PR, shows that you were developing it already."""
        kind, detail = self.ev.state(ticket, t0, t1)
        if kind == "other" and S.proof(self.starts.get(ticket), t0, t1):
            return "dev", detail
        return kind, detail

    def _dev(self, iv):
        """(your In Development tickets at the interval, why): Evidence.dev_tickets, and the ones you had started before
        their status said so. A late start needs a link to this interval. An existing selection in this worktree was
        already handled by _active, and work elsewhere cannot create one here."""
        t0, t1 = iv["start"], iv["end"]
        dev, why = self.ev.dev_tickets(t0, t1)
        if dev is None or not self.starts:
            return dev, why
        about = S.about(iv, self._branch_ticket)
        late = [k for k in about if k in self.starts and k not in dev and self._state(k, t0, t1)[0] == "dev"]
        return sorted(dev + late), why

    def _late(self, row):
        """Why time on a ticket that was in another status then counts as In Development, as text, or None."""
        start = self.starts.get(row["ticket"])
        why = S.proof(start, row["start"], row["end"])
        kind, detail = self.ev.state(row["ticket"], row["start"], row["end"]) if why else (None, None)
        return "it was %s then and counts from your first work on it that day (%s): %s" % (
            detail, _hhmm(start["since"]), why) if kind == "other" else None

    def _not_dev(self, iv, t, detail, how=""):
        """Time on your ticket `t` in another status, without anything that shows development. Pending while its move to
        In Development that work day, or a commit or PR of yours for it, still would; else held on it."""
        if S.waits(self.starts.get(t), iv["start"], iv["end"]):
            also = " (your own PR for it that day is needed too)" if P.needs_pr(self.policy["value"], "dev") else ""
            return _row(iv, t, "pending", Reason(
                "%s was %s: move it to In Development the same day, or commit to it, and this time counts%s" % (
                    t, detail, also), "not_moved", ticket=t, day=self.day))
        return _row(iv, t, "held", Reason("%s was %s, not In Development or Development Completed%s" % (t, detail, how),
                                          "status_other", ticket=t, day=self.day))

    @staticmethod
    def _moved(iv, sel):
        """`sel`, no longer held on the branch it was made on once its context is on another branch (a checkout; a
        turn in another repository of the session checks nothing out). A pick for the folder takes its first branch
        from here on."""
        b = _ctx_branch(iv)
        if sel and b and sel.get("bind"):
            return dict(sel, branch=b, bind=False)
        if sel and sel.get("branch") and b and b != sel["branch"]:
            return dict(sel, branch=None)
        return sel

    @staticmethod
    def _held(iv, sel):
        """Your pick or your own words made `sel` (today, or on an earlier day: `hold`) on the branch the context is
        on in this interval: it holds over that branch."""
        return bool(sel and _explicit(sel) and sel.get("branch") and sel["branch"] == _ctx_branch(iv))

    def _active(self, iv, sel):
        """The active ticket of the interval's context: (row, sel). A row "allocated" here and in every method below
        only says whose the time is; whether it may count is decided once afterwards (_eligible). In this order
        (docs/worklog-planning.md, rule 2):
        1. a pick or a switch in your own words holds on the branch it was made on, whatever that branch's ticket;
        2. else your own ticket's branch decides: In Development, it becomes the active ticket (with or without a
           commit); Development Completed, the PR rule when the branch is verified as yours (else pending); another
           status, held on it;
        3. else (a colleague's branch, a base, release or detached branch) the selection, the branch inspected for it;
        4. with no selection: your only In Development ticket, else you choose.
        A ticket your pick or your words selected that is no longer In Development is never replaced by another
        one (_left): Development Completed, the PR rule; another status of yours, held on it."""
        t0, t1 = iv["start"], iv["end"]
        sel = self._moved(iv, sel)
        bt, none = self._branch_ticket(iv), Reason("no ticket assigned to you is In Development", "no_dev")
        if self._held(iv, sel):
            if sel.get("choose"):
                return self._ask(iv, sel), sel
            kind, detail = self._state(sel["ticket"], t0, t1)
            if kind is None:
                return _row(iv, None, "pending", detail), sel
            if kind == "dev":
                return self._allocate_active(iv, sel), sel
            if kind in ("completed", "other"):
                return self._left(iv, sel, kind, detail)
            sel = None  # it left development (or you): the branch, then the rest decide
        if bt and iv.get("intent") != "reference":
            from .localworklog import branch_keys
            branch, repo = iv.get("branch"), iv.get("repo")
            keys = branch_keys(branch, repo, self.cfg)
            linked = self.link(branch, repo) if self.link and len(keys) > 1 else None
            if len(keys) > 1 and not (linked and linked[1] == "manual"):
                return _row(iv, None, "pending", Reason(
                    "the branch names several tickets: choose the active one", "choose",
                    candidates=keys, day=self.day, folder=pick_folder(iv))), sel
            kind, detail = self._state(bt, t0, t1)
            if kind == "dev":
                if not sel or sel["ticket"] != bt:
                    sel = _sel(bt, t0, "branch", iv)
                return self._allocate_active(iv, sel), sel
            if kind == "completed":
                if self._verified(iv, bt):
                    return self._chosen(iv, bt), sel
                from .gittrack import link_repo_name
                hint = "if it is your branch, link it: /cg:branch link %s %s %s" % (
                    link_repo_name(iv.get("repo"), self.cfg) if iv.get("repo") else "<repo>", iv.get("branch"), bt)
                return _row(iv, None, "pending", Reason(
                    "you worked on %s's branch, which isn't verified as yours (no commit or PR of yours from it): %s"
                    % (bt, hint), "branch_unverified", ticket=bt)), sel
            if kind == "other":
                return self._not_dev(iv, bt, detail, " (you worked on its branch)"), sel
            if kind is None:
                return _row(iv, None, "pending", detail), sel
            # not yours (a colleague's ticket, or not in a development status): inspected for the active ticket
            none = detail if getattr(detail, "code", "") == "project" else none
        if sel and sel.get("choose"):
            return self._ask(iv, sel), sel
        if sel:
            kind, detail = self._state(sel["ticket"], t0, t1)
            if kind is None:
                return _row(iv, None, "pending", detail), sel
            if kind == "dev":
                return self._allocate_active(iv, sel), sel
            if _explicit(sel) and kind in ("completed", "other"):
                return self._left(iv, sel, kind, detail)
            sel = None  # it left development (or you): choose again
        dev, why = self._dev(iv)
        if dev is None:
            return _row(iv, None, "pending", why), None
        if why and len(dev) <= 1:  # a ticket of yours whose status isn't read yet may be In Development too
            what = "%s is your only In Development ticket" % dev[0] if dev else "a ticket of yours is In Development"
            return _row(iv, None, "pending", Reason("%s (until then it isn't known whether %s)" % (why, what),
                                                    getattr(why, "code", "history"),
                                                    **dict(getattr(why, "params", None) or {}))), None
        if len(dev) == 1:
            sel = _sel(dev[0], t0, "only", iv)
        elif not dev:
            t = iv.get("observed") if iv.get("intent") != "reference" else None
            if t and S.waits(self.starts.get(t), t0, t1):  # this work is about a ticket of yours you haven't moved yet
                kind, detail = self.ev.state(t, t0, t1)
                if kind == "other":
                    return self._not_dev(iv, t, detail), None
            return _row(iv, None, "held", none), None
        else:
            folder = pick_folder(iv)
            return _row(iv, None, "pending", Reason(
                "choose the active ticket: %s: add %s with /cg:log" % (
                    common.truncate(", ".join(dev), 120), " or ".join(pick_line(self.day, t0, k, folder)
                                                                      for k in dev[:3])),
                "choose", candidates=list(dev), day=self.day, folder=folder)), None
        return self._allocate_active(iv, sel), sel

    def _ask(self, iv, sel):
        """Two picks at one time name different tickets, and nothing says which came last: you choose. The line to add
        starts a minute after them when the work was already running (at the same time it would settle nothing)."""
        at, folder = max(iv["start"], sel["at"] + _dt.timedelta(minutes=1)), pick_folder(iv)
        return _row(iv, None, "pending", Reason(
            "two picks at %s name different tickets: %s: add %s with /cg:log" % (
                _hhmm(sel["at"]), ", ".join(sel["choose"]),
                " or ".join(pick_line(self.day, at, k, folder) for k in sel["choose"][:3])),
            "choose", candidates=list(sel["choose"]), day=self.day, folder=folder, pick_at=at, twice=_hhmm(sel["at"])))

    def _allocate_active(self, iv, sel):
        t = sel["ticket"]
        obs = iv.get("observed")
        bt = self._branch_ticket(iv)
        br = str(iv.get("branch") or "")
        # your own ticket's branch (the active ticket's, or another of yours your pick or words hold over): the work
        # there is yours, never "inspected"; only a comparison you asked for is
        own = bool(bt) and (bt == t or self._yours(bt, iv))
        others = [x for x in [None if own else obs] + list(iv.get("refs") or []) if x and x != t]
        others = list(dict.fromkeys(others))
        elsewhere = bool(others or (iv.get("kind") == "turn" and bt is None and
                                    (br.startswith("detached@") or br.split("/")[0].lower() == "release")))
        src = SOURCES.get(sel.get("source"), "selected")
        if obs and obs != t and not own:
            why = "%s was active while %s was inspected" % (t, obs)
        elif others:
            why = "%s was active while %s was compared" % (t, ", ".join(others))
        elif elsewhere:
            why = "%s was active while another branch was inspected" % t
        elif own and bt != t:
            why = "%s was the active ticket (%s), on %s's branch" % (t, src, bt)
        elif obs == t:
            why = "worked on %s" % t
        else:
            why = "%s was the active ticket (%s)" % (t, src)
        return dict(self._chosen(iv, t, why, "dev"), inspected=elsewhere, inspect_of=others)

    @staticmethod
    def _chosen(iv, t, why=None, kind="completed"):
        """The interval is ticket `t`'s, which was in a status of `kind` (dev | completed) then: _eligible's input."""
        return dict(_row(iv, t, "allocated", why or "worked on %s" % t), inspected=False, _kind=kind)

    def _repos_of(self, ticket):
        if ticket not in self._repos:
            try:
                self._repos[ticket] = self.scope(ticket) if self.scope else None
            except Exception:  # noqa: without the ticket's repositories every repository's read counts
                self._repos[ticket] = None
        return self._repos[ticket]

    def _proof(self, ticket, where):
        """pr_proof for `ticket` on this day, once per ticket (with the strict rule, per repository worked in)."""
        strict = self.policy["value"] != P.COMPLETED_ONLY and hasattr(self.prs, "related")
        here = (ticket, where if strict else None)
        if here not in self._proofs:
            repos = self._repos_of(ticket)
            k = (ticket, "related", self.prs.related(where, repos) if strict else None)
            if k not in self._proofs:
                self._proofs[k] = pr_proof(self.cfg, ticket, self.day, index=self.prs, repos=repos, related=k[2])
            self._proofs[here] = self._proofs[k]
        return self._proofs[here]

    def _eligible(self, row):
        """The one place a chosen ticket's time is let into a Jira entry or kept out (worklogpolicy). It changes the
        row's state, reason and code, never its ticket: time that lacks a PR stays that ticket's, pending or held.
        `proof` on the row: {"policy", "kind", "state" (not_needed | verified | waiting | missing), and of a verified
        PR "number", "repo_id", "revision"}, the observations the decision stands on."""
        if row["state"] != "allocated":
            return row
        row = dict(row)
        kind, t = row.pop("_kind", "dev"), row["ticket"]
        late = self._late(row) if kind == "dev" else None
        if late:
            row["reason"] = "%s; %s" % (row["reason"], late)
        proof = {"policy": self.policy["value"], "kind": kind, "state": "not_needed"}
        if self.policy["why"]:
            return dict(_row(row, t, "pending", Reason(self.policy["why"], "blocked")), proof=dict(proof, state="waiting"))
        if not P.needs_pr(self.policy["value"], kind):
            return dict(row, proof=proof)
        if self._edges and not (self._edges[0] <= row["start"] and row["end"] <= self._edges[1]):
            return dict(_row(row, t, "pending", Reason(
                "waiting for authored PR evidence for %s: this computer's clock and your profile's time zone put the work "
                "on different work days: make the two match in /cg:setup" % t, "pr_day", ticket=t)),
                proof=dict(proof, state="waiting"))
        st, why, pr = self._proof(t, row.get("repo") or None)
        proof["state"] = st
        if st != "verified":
            return dict(_row(row, t, "held" if st == "missing" else "pending", why), proof=proof)
        proof.update({k: pr.get(k) for k in ("number", "repo_id", "revision")})
        return dict(row, proof=proof, reason=why if kind != "dev" else "%s; %s" % (row["reason"], why))

    def _left(self, iv, sel, kind, detail):
        """The ticket your pick or your words selected is no longer In Development at the interval, but still yours:
        as if you named it (never your only In Development ticket in its place). Development Completed: the PR rule;
        another status: _not_dev."""
        t = sel["ticket"]
        if kind == "completed":
            return self._chosen(iv, t), sel
        return self._not_dev(iv, t, detail, " (%s)" % SOURCES.get(sel.get("source"), "selected")), sel

    @staticmethod
    def _switched(iv, sel, at):
        """The selection once your words switched to the ticket they name (`explicit`), at `at`."""
        x = iv["explicit"]
        if sel and sel["ticket"] == x:
            return dict(sel, source=sel["source"] if sel["source"] in EXPLICIT else
                        "switch" if iv.get("intent") == "switch" else "named",
                        branch=_ctx_branch(iv) if _in_ctx(iv) else sel.get("branch"))
        return _sel(x, at, "switch", iv)

    def _picked(self, p, here):
        """The selection an `active:` pick makes. `here`: for this folder, so it holds on the branch the folder is on
        (its next event tells); a pick for every folder holds on none. Different tickets picked at the same instant ask
        you, unless only one of them was yours then."""
        ts = p["tickets"]
        if len(ts) > 1:
            ts = [t for t in ts if self.ev.state(t, p["at"], p["at"])[0] not in ("not-mine", "outside")] or ts[-1:]
        sel = dict(_sel(ts[0], p["at"], "confirmed"), bind=here)
        return dict(sel, ticket=None, choose=ts, at=p["at"]) if len(ts) > 1 else sel

    def _overruled(self, iv, sel):
        """A part of a turn whose words no longer decide (a pick, or a checkout, came after them): the active ticket's.
        The ticket they named stays on the row (`explicit`, `observed`) and was not inspected for the active one."""
        same = iv.get("observed") == iv.get("explicit")
        row, sel = self._active(dict(iv, observed=None) if same else iv, sel)
        return dict(row, observed=iv.get("observed")), sel

    def _part(self, iv, sel, said, moved, picked):
        """decide() for one part of a turn, with what you named in it applied once, at its prompt. `said`: the turns
        whose words made a selection; `moved`, `picked`: the last checkout and pick of this context so far.
        After a pick the pick decides. After a checkout the branch and the selection do, as for the next turn. After
        another turn's words the selection is theirs, and this turn's own time stays on the ticket it named."""
        x, intent, asked = iv.get("explicit"), iv.get("intent"), iv.get("asked", iv["start"])
        if iv.get("kind") != "turn" or not x or intent == "reference":
            return self.decide(iv, sel)
        if picked and (asked is None or picked >= asked):
            return self._overruled(iv, sel)
        turn = iv.get("turn") or iv.get("id")
        if (turn in said or (asked is None and sel and intent != "named")) and \
                self._state(x, iv["start"], iv["end"])[0] == "dev":
            if asked is None:  # typed on the work day before: the carried selection is what came of it
                return self._overruled(iv, sel)
            after = bool(moved and moved > asked)
            if sel and sel.get("by") not in (None, turn):
                if after:
                    return self._overruled(iv, _sel(x, iv["start"], "switch"))[0], sel
                return self._chosen(iv, x, kind="dev"), sel
            if sel and after:
                return self._overruled(iv, sel)
            if sel and sel["ticket"] != x:
                return self._chosen(iv, x, kind="dev"), sel
        row, new = self.decide(iv, sel)
        if row["state"] == "allocated" and new and new["ticket"] == x and (
                intent != "named" or (not sel and new["source"] == "named")):
            said.add(turn)
            new = dict(new, by=turn)
        return row, new

    def decide(self, iv, sel):
        """Whose the interval's time is: (row, selection). Not yet whether it counts: _eligible."""
        t0, t1 = iv["start"], iv["end"]
        x = iv.get("explicit")
        intent = iv.get("intent")
        if iv.get("kind") != "turn":  # a commit, run or comment: its own ticket or nothing (no context to fall to)
            if iv.get("kind") == "commit" and len(iv.get("refs") or []) > 1:
                return _row(iv, None, "pending", Reason(
                    "a commit names several tickets, review the recorded window", "commit_conflict")), sel
            if not x:
                return _row(iv, None, "held", Reason("no ticket", "no_ticket")), sel
            kind, detail = self._state(x, t0, t1)
            if kind is None:
                return _row(iv, None, "pending", detail), sel
            if kind == "dev":
                return self._chosen(iv, x, kind="dev"), sel
            if kind == "completed":
                return self._chosen(iv, x), sel
            if kind == "other":
                return self._not_dev(iv, x, detail), sel
            return _row(iv, None, "held", detail), sel
        sel = self._moved(iv, sel)  # a checkout ends the hold on every path below, not only through _active
        if intent == "reference" or not x:
            return self._active(iv, sel)
        kind, detail = self._state(x, t0, t1)
        if kind is None:
            return _row(iv, None, "pending", detail), sel
        if kind == "dev":
            if intent == "switch" or intent is None:
                # your words: the active ticket from now on, held on this branch until you check out another (a
                # switch typed in another repository of the session keeps the context's branch it had)
                return self._chosen(iv, x, kind="dev"), self._switched(iv, sel, t0)
            # a plain mention (or its continuation), of the active ticket or another: allocated when the rules select
            # it, or when nothing is active in this context (your words select it); otherwise confirm it. It never
            # makes a selection yours or pins it to this branch.
            row, nsel = self._active(iv, sel)
            if row["state"] == "allocated" and row["ticket"] == x:
                return row, nsel
            if not nsel:  # nothing is active, whatever became of the time on the branch you are on
                nsel = _sel(x, t0, "named", iv)
                return self._chosen(iv, x, kind="dev"), nsel
            cur = (nsel or sel or {}).get("ticket")
            if cur == x:  # the selected ticket, named where the rules keep the time elsewhere: as they decided
                return row, nsel
            folder = pick_folder(iv)
            return _row(iv, x, "pending", Reason("you named %s %s: %s" % (
                x, "while %s was active" % cur if cur else "with no active ticket selected",
                _confirm_hint(x, t0, self.day, folder, cur)), "named", ticket=x, prev=cur, day=self.day,
                folder=folder)), nsel
        if kind == "completed":
            return self._chosen(iv, x), sel
        if kind == "other":
            return self._not_dev(iv, x, detail), sel
        # someone else's ticket (or not one of yours in a development status)
        if intent == "switch":
            return _row(iv, None, "held", detail), sel
        if intent is None:  # a row from before intents were recorded: as before, the active ticket
            return self._active(iv, sel)
        cur = sel["ticket"] if sel else None
        return _row(iv, None, "pending", Reason(
            "%s, and this work doesn't say it was for %s: if it was, log it with a `time:` line in /cg:log" % (
                detail, cur or "your active ticket"), "not_yours_named", cur=cur, about=str(detail), day=self.day,
            folder=pick_folder(iv))), sel

    def resolve(self, intervals, controls=(), contexts=()):
        """-> {"intervals": [row], "final": {ctx: sel}, "seen": [ctx]}; each row is a part of an interval plus ticket,
        state (allocated | held | pending), reason and its code. `controls`: the day's zero-minute events
        (worktimeline.controls). `contexts`: contexts a pick for them alone settles too, without any activity."""
        from . import worktimeline as L
        by, moves = {}, {}
        for iv in intervals:
            by.setdefault(iv.get("ctx"), []).append(iv)
        for c in controls:
            moves.setdefault(c["ctx"], []).append(c)
        named = {p["ctx"] for p in self.picks if p["ctx"]}
        rows, final = [], {}
        if self.work is None:
            self._starts, self._given = None, (list(intervals), list(controls))
        cuts = self.ev.cut_points() if hasattr(self.ev, "cut_points") else []
        cuts = sorted(set(cuts) | set(self._edges or ()) | {s["since"] for s in self.starts.values()})
        seen = sorted(set(by) | set(moves) | {c for c in contexts if ctx_key(c) in named}, key=lambda c: c or "")
        for ctx in seen:
            if ctx is None:  # lead-up windows outside any session: their own ticket or nothing
                for iv in split_at(by[ctx], cuts):
                    rows.append(self._eligible(self.decide(iv, None)[0]))
                continue
            mine = [p for p in self.picks if p["ctx"] is None or p["ctx"] == ctx_key(ctx)]
            ctx_sel = self._carried(ctx)
            if ctx_sel:  # an earlier day's selection: your pick or words still hold on the branch they were made on
                # (until the context checks out another); any other holds on no branch (your own ticket's branch decides)
                hold = _explicit(ctx_sel)
                ctx_sel = dict(ctx_sel, source="carried", hold=hold, branch=ctx_sel.get("branch") if hold else None,
                               bind=hold and ctx_sel.get("bind", False), by=None)
            # A checkout or switch changes the worktree for every session using it. Outside a repository the
            # context already identifies just one session. Each choice and checkout applies once, in the order of
            # worktimeline.steps. A status or assignee change, the read's time, a choice or a checkout inside a turn
            # starts a new part of it, decided on its own.
            said, moved, picked = set(), None, None
            for rank, x in L.steps(by.get(ctx, ()), moves.get(ctx, ()), mine, cuts):
                if rank == L.BRANCH:
                    ctx_sel = self._moved(x, ctx_sel)
                    moved = x["at"] if x["from"] else moved
                elif rank == L.PROMPT:  # you switched in a turn that did nothing else but check a branch out
                    if self._state(x["ticket"], x["at"], x["at"])[0] == "dev":
                        ctx_sel = dict(self._switched(dict(x, explicit=x["ticket"]), ctx_sel, x["at"]), by=x["id"])
                elif rank in (L.PICK_ALL, L.PICK_HERE):
                    ctx_sel, picked = self._picked(x, rank == L.PICK_HERE), x["at"]
                else:
                    row, ctx_sel = self._part(x, ctx_sel, said, moved, picked)
                    rows.append(self._eligible(row))
            if ctx_sel and ctx_sel["ticket"]:
                final[ctx] = ctx_sel
        rows.sort(key=lambda r: (r["start"], r.get("id") or ""))
        return {"intervals": rows, "final": final, "seen": seen}


# --------------------------------------------------------------------------- minutes

GROUPS = (("you", "Needs you"), ("settles", "Settles by itself"), ("kept", "Kept out"))


def _group_of(state, code):
    if state != "pending":
        return "kept"
    return "you" if code in NEEDS_YOU else "settles"


def _group_reason(code, rows, minutes):
    """(reason, hint) of rows kept out for one cause: one text without each interval's own time, and the line that
    settles it, ready to paste, at the earliest time."""
    from . import timesheet as T
    first = rows[0]
    p = first.get("params") or {}
    day, folder, at = p.get("day"), p.get("folder"), first["start"]
    if code == "jira_read":
        return "waiting for a Jira read after the last one at %s" % p.get("last", "?"), None
    if code == "choose" and day:
        cands = list(dict.fromkeys(k for r in rows for k in (r.get("params") or {}).get("candidates") or []))
        hint = "add %s with /cg:log" % " or ".join(pick_line(day, p.get("pick_at") or at, k, folder) for k in cands[:3])
        what = "two picks at %s name different tickets" % p["twice"] if p.get("twice") else "choose the active ticket"
        return "%s: %s: %s" % (what, common.truncate(", ".join(cands), 120), hint), hint
    if code == "named" and day:
        hint = _confirm_hint(p.get("ticket"), at, day, folder, p.get("prev"))
        return "you named %s %s: %s" % (p.get("ticket"), "while %s was active" % p["prev"] if p.get("prev") else
                                        "with no active ticket selected", hint), hint
    if code in ("not_yours_named", "status_other") and day:
        end = max(r["end"] for r in rows)
        whole = abs((end - at).total_seconds() / 60 - minutes) < 1.5  # one stretch: the line can carry its start
        line = "`time: %s %s%s %s <what you did>`" % (day, (_hhmm(at) + " ") if whole else "", T.jira_dur(minutes),
                                                      p.get("cur") or (code == "status_other" and p.get("ticket")) or "<KEY>")
        if code == "status_other":
            hint = "to log it anyway, or for another ticket, add %s with /cg:log" % line
            return "%s: %s" % (first["reason"], hint), hint
        hint = "if it was for %s, add %s with /cg:log" % (p.get("cur") or "a ticket of yours", line)
        return "%s, and this work doesn't say it was for %s: %s" % (
            p.get("about") or "not your ticket", p.get("cur") or "your active ticket", hint), hint
    return first["reason"], p.get("hint")


def summarize(rows, idle_minutes):
    """Minutes per row (overlaps split evenly, each minute once: timesheet.union_minutes over every row, allocated or
    not) and the allocated blocks. Each block carries `alloc` (its allocated windows, so only evidence from them can
    describe it) and `inspected` ([(start, end, [tickets observed])] where it covered inspecting other work). Time
    kept out is grouped by cause (the rows' reason code and ticket, and the folder a pick would name), with its
    minutes summed and its earliest time. -> (blocks, not_in_jira [{"state", "ticket", "minutes", "reason", "code",
    "group" (you | settles | kept), "since" (HH:MM), "hint" (the line that settles it, ready to paste, or None)}])."""
    from . import timesheet as T
    # Keep one share per pending identity, even for repeated timestamps and
    # overlapping point windows. A second copy must neither dilute allocated
    # time nor charge the same union twice to the held group.
    keyed, pending = [], {}
    for r in rows:
        if r["state"] == "allocated":
            k = r["ticket"]
        else:
            ident = (r.get("id"), r["state"], r.get("ticket"), r.get("code"), r.get("reason"))
            k = pending.setdefault(ident, "~%d" % len(pending))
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
    groups = {}
    for r, (_, _, share) in zip(rows, keyed):
        if r["state"] == "allocated":
            continue
        code = r.get("code")
        folder = (r.get("params") or {}).get("folder") if code in NEEDS_YOU else None
        k = (r["state"], code or "", r.get("ticket") or "", folder or "", "" if code else r["reason"])
        g = groups.setdefault(k, {"rows": [], "minutes": 0.0})
        g["rows"].append(r)
        g["minutes"] += mins.pop(share, 0.0)
    out = []
    for (state, code, ticket, _f, _r), g in groups.items():
        if g["minutes"] < 1:
            continue
        g["rows"].sort(key=lambda r: (r["start"], r.get("id") or ""))
        m = int(g["minutes"] + 1e-6)
        reason, hint = _group_reason(code, g["rows"], m) if code else (g["rows"][0]["reason"], None)
        out.append({"state": state, "ticket": ticket or None, "minutes": m, "reason": reason, "code": code or None,
                    "group": _group_of(state, code), "since": _hhmm(g["rows"][0]["start"]), "hint": hint,
                    "_at": g["rows"][0]["start"]})
    rank = {g: n for n, (g, _) in enumerate(GROUPS)}
    out.sort(key=lambda h: (rank[h["group"]], h["_at"], h["ticket"] or "", h["code"] or ""))
    for h in out:
        del h["_at"]
    return blocks, out


def note_text(held):
    """The closing-note sentence for time kept out of Jira (local: the DM to yourself, the preview, the draft table):
    what needs you first, each with the line that settles it, then what settles by itself, then what is kept out."""
    from . import timesheet as T
    parts, total = {}, 0
    for h in held or []:
        g = h.get("group") or _group_of(h.get("state"), h.get("code"))
        who = " on %s" % h["ticket"] if h.get("ticket") else ""
        since = " from %s" % h["since"] if h.get("since") else ""
        parts.setdefault(g, []).append("%s%s%s (%s)" % (T.jira_dur(h["minutes"]), who, since, h["reason"]))
        total += int(h.get("minutes") or 0)
    if not parts:
        return ""
    body = " ".join("%s: %s." % (label, "; ".join(parts[g])) for g, label in GROUPS if parts.get(g))
    return "Not in the Jira entries (%s): %s" % (T.jira_dur(total), body)
