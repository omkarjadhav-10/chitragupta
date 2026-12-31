"""Personal progress from recorded evidence: a day, a week, a month, personal records, factual milestones, weekly wins,
next useful actions and the daily reflection. Read by the dashboard, the CLI (`progress`) and MCP (`get_progress`).

Everything is computed on read from the activity ledgers (activity.py), the evening Jira facts and the ticket records,
under profile.Policy, so the same evidence always gives the same numbers and the same sentences. The one write is the
reflection (data/reflections/<YYYY-MM>.json, local only, never in daily/ files).

Metrics of a day (days are work days in the profile's zone, from day_starts_at):
  commits           counted non-merge commits you authored (author time), one per change across refs, rebases and
                    cherry-picks
  lines             added / deleted lines of those commits without co-authors, after progress.exclude_globs: committed
                    change volume, not quality and not productivity
  shared            your authored commits that list co-authors: their whole diff, never split per person
  coauthored        commits where you are only a Co-authored-by
  prs_raised        your PRs by creation time (drafts counted and labelled); prs_merged by merge time
  tickets_completed distinct tickets moved into progress.done_statuses that day while yours (Jira status history from
                    the evening check); unknown without that history
Each carries status: known | zero | partial | stale | unknown, with why. Zero is only said when every source covering
the day is configured, current and read.
"""
import calendar as _cal
import datetime as _dt
import os
import re

from . import activity
from . import common
from . import prlink
from . import profile
from .redact import redact

STALE_S = 3 * 3600  # a source last read longer ago than this makes today's numbers "stale"
REFLECTION_MAX = 1000
MAX_ACTIONS = 3
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH = re.compile(r"^\d{4}-\d{2}$")


def _plural(n, word, many=None):
    return "%d %s" % (n, word if n == 1 else (many or word + "s"))


def _d(s):
    return _dt.date.fromisoformat(s)


def _days(a, b):
    """Inclusive list of ISO days from a to b."""
    out, d, end = [], _d(a), _d(b)
    while d <= end:
        out.append(d.isoformat())
        d += _dt.timedelta(days=1)
    return out


# --------------------------------------------------------------------------- the evidence, read once

class Ctx:
    """Everything one answer needs, read once: profile, ledgers of the in-scope repositories, buckets per day."""

    def __init__(self, cfg=None, now=None, tz=profile.LOCAL, *, with_history=True, confirmed_prs_only=False):
        self.with_history = with_history
        self.confirmed_prs_only = confirmed_prs_only
        self.cfg = cfg if cfg is not None else common.load_config()
        self.now = now or common.now()
        self._days, self._cov = {}, {}
        self.pol = profile.Policy(self.cfg)
        self.sig = profile.signature(self.cfg)
        self.tz = profile.tzinfo(self.cfg) if tz is profile.LOCAL else tz
        self.today = self.day(self.now)
        self.window = profile.window_start(self.cfg, self.today)
        self.cov = profile.coverage(self.cfg, self.today)
        self.settings = profile.settings(self.cfg)
        self.done = set(profile.progress_settings(self.cfg)["done_statuses"])
        self.repos = []
        self.commits, self.raised, self.merged, self.future = {}, {}, {}, []
        self.not_counted = {}
        # events already taken, by canonical repository identity: two clones or worktrees of one repository are two
        # locations of the same events and count once; two different repositories never share an identity
        self._seen_commits = set()
        self._prs, self._unlinks = None, {}
        for path in self.pol.p["repos"]:
            self._add_repo(path)
        if self.with_history:
            self._add_prs()
        self._evening, self._tickets, self._cal = {}, None, None

    def day(self, ts):
        """The profile day of a moment, memoised for this answer (records look at every day of the history)."""
        k = ts if isinstance(ts, str) else None
        if k is not None and k in self._days:
            return self._days[k]
        d = profile.day_of(ts, self.cfg, self.tz)
        if k is not None:
            self._days[k] = d
        return d

    def _add_repo(self, path):
        led = activity.load(path)
        name = os.path.basename(str(path).rstrip("/\\"))
        r = {"path": path, "name": name, "ledger": led,
             "id": ((led or {}).get("repo") or {}).get("id") or "path:" + common.norm_path(path)}
        r["also"] = next((x["name"] for x in self.repos if x["id"] == r["id"]), "")  # another location of a repo
        if led is None:
            r["commits"] = {"status": "missing", "why": "not collected yet"}
            r["prs"] = {"status": "missing", "why": "not collected yet"}
        elif led.get("profile_sig") != self.sig or led.get("identity_unknown"):
            r["commits"] = r["prs"] = {"status": "updating", "why": "updating for your changed profile"}
        else:
            c, p = led.get("commits") or {}, led.get("prs") or {}
            r["commits"] = {"status": c.get("status") or "missing", "why": c.get("why") or c.get("error") or "",
                            "error": c.get("error") or "", "at": c.get("scanned_at") or "", "since": led.get("window_start") or ""}
            r["prs"] = {"status": p.get("status") or "missing", "why": p.get("why") or p.get("error") or "",
                        "error": p.get("error") or "", "at": p.get("fetched_at") or "", "source": p.get("source") or "",
                        "capped": bool(p.get("capped"))}
        self.repos.append(r)
        if not self.with_history:
            # Next actions read source freshness and open PRs directly from the ledger.
            # Skip bucketing every historical commit and PR by day on the landing page.
            return
        if r["commits"]["status"] in ("ok", "error") and led:  # an error keeps its last good items
            for sha, it in ((led.get("commits") or {}).get("items") or {}).items():
                if (r["id"], sha) in self._seen_commits:
                    continue  # the same commit seen through another location of this repository
                self._seen_commits.add((r["id"], sha))
                rec = dict(it, repo=name, repo_id=r["id"])
                if it.get("state") == "future":
                    self.future.append(rec)
                    continue
                d = self.day(it.get("author_date"))
                if not d:
                    continue
                if it.get("state") == "counted":
                    self.commits.setdefault(d, []).append(rec)
                else:
                    self.not_counted.setdefault(d, []).append(rec)

    def _add_prs(self):
        """Your PRs by the day they were opened and merged. When a PR was last seen doesn't matter here: one that a
        later list left out was still opened that day."""
        for rec in self.prs():
            if rec.get("created_at") and not self._future(rec["created_at"]):
                self.raised.setdefault(self.day(rec["created_at"]), []).append(rec)
            elif rec.get("created_at"):
                self.future.append(dict(rec, kind="pr"))
            if rec.get("merged_at") and rec.get("state") == "merged" and not self._future(rec["merged_at"]):
                self.merged.setdefault(self.day(rec["merged_at"]), []).append(rec)

    def prs(self):
        """Each PR of yours once, by canonical repository identity (it carries the host instance) and number. Several
        folders of one repository keep a copy each: a merge seen by any of them settles it, else the latest sighting
        counts, and it isn't current when another folder's later list left it out."""
        if self._prs is None:
            copies = {}
            for r in self.repos:
                led = r["ledger"]
                if not led or r["prs"]["status"] not in ("ok", "partial", "error"):
                    continue
                for p in ((led.get("prs") or {}).get("items") or {}).values():
                    if not isinstance(p, dict):
                        continue
                    owned = activity.pr_owned(self.pol, led, p)
                    if self.confirmed_prs_only and owned is None:
                        if r["prs"]["status"] == "ok":
                            r["prs"].update(status="partial", why="Some older PRs lack a confirmed author.")
                        continue
                    if owned is not False:
                        copies.setdefault((r["id"], str(p.get("number"))), []).append((r, led["prs"], p))
            self._prs = [self._pr(c) for c in copies.values()]
        return self._prs

    def _pr(self, copies):
        def seen(c):
            t = common.parse_ts(c[2].get("last_seen_at"))
            return (c[2].get("state") == "merged", t.timestamp() if t else 0.0)
        r, section, p = max(copies, key=seen)  # the first folder on a tie
        left_out = [common.parse_ts(sec.get("last_ok_at")) for _, sec, it in copies if sec.get("generation")
                    and it.get("observed_generation") != sec["generation"]]
        st = prlink.standing(p, section, self.now, STALE_S, max((t for t in left_out if t), default=None))
        return dict(p, repo=copies[0][0]["name"], repo_id=r["id"], _standing=st, _paths=[c[0]["path"] for c in copies])

    def pr_link(self, p):
        """The one decision which ticket a PR is for (prlink), under today's prefixes and your unlinks."""
        branch, out = prlink.source_ref(p.get("branch")), set()
        for path in p.get("_paths") or ():
            if path not in self._unlinks:
                self._unlinks[path] = activity.unlinked(self.cfg, path)
            out |= self._unlinks[path].get(branch) or set()
        d = prlink.of_item(p, self.cfg.get("ticket_prefixes") or [], out)
        return {k: d[k] for k in ("state", "ticket", "candidates", "reason")}

    def _future(self, ts):
        t = common.parse_ts(ts)
        return t is not None and t > self.now + activity.FUTURE_SLACK

    # ---- source coverage of one day
    def _repo_cov(self, src, day):
        """ok | stale | gap (with why) for one repo's commit or PR source on `day`."""
        st = src.get("status")
        if st == "error" and common.parse_ts(src.get("at")):
            # the last read failed, its earlier results are kept: complete for days the earlier read finished, shown
            # but "not current" from that day on (never a confident number)
            at = common.parse_ts(src.get("at"))
            if day < self.day(at):
                return "ok", ""
            return "stale", "the last read failed (%s); showing what was read %s" % (
                (src.get("error") or src.get("why") or "error")[:120], src.get("at")[:16].replace("T", " "))
        if st not in ("ok", "partial"):
            return "gap", src.get("why") or st
        at = common.parse_ts(src.get("at"))
        if at is None:
            return "gap", "not read yet"
        if day > self.day(at):
            return "stale", "last read %s" % src.get("at")[:16].replace("T", " ")
        if day == self.today and (self.now - at).total_seconds() > STALE_S:
            return "stale", "last read %s" % src.get("at")[:16].replace("T", " ")
        if st == "partial":
            return "part", src.get("why") or "partial"
        return "ok", ""

    def coverage(self, kind, day):
        """(status, why) of a metric source on a day, before looking at the value: unknown | partial | stale | ok."""
        k = (kind, day)
        if k not in self._cov:
            self._cov[k] = self._coverage(kind, day)
        return self._cov[k]

    def _coverage(self, kind, day):
        if day < self.window:
            return "unknown", "before the imported history (%s)" % self.cov["label"]
        if day > self.today:
            return "unknown", "that day hasn't come yet"
        if kind == "commits" and not self.pol.emails:
            return "unknown", "no commit email is confirmed in your profile"
        if not self.repos:
            return "unknown", "no repository is in your profile's scope"
        ok, stale, part, gaps = [], [], [], []
        for r in self.repos:
            st, why = self._repo_cov(r[kind], day)
            {"ok": ok, "stale": stale, "part": part}.get(st, gaps).append((r["name"], why))
        if not ok and not stale and not part:
            return "unknown", "; ".join("%s: %s" % g for g in gaps)
        if gaps or part:
            return "partial", "; ".join(["not included: %s (%s)" % g for g in gaps] + ["%s: %s" % p for p in part])
        if stale:
            return "stale", "; ".join("%s: %s" % s for s in stale)
        return "ok", ""

    def day_kind(self, day):
        """workday | half_day | leave | holiday | weekend (jira_worklog.workdays and data/calendar.json)."""
        from . import jiraworklog, timesheet
        if self._cal is None:
            self._cal = (jiraworklog.load_cal(), timesheet.settings(self.cfg))
        return timesheet.day_kind(day, *self._cal)

    # ---- tickets
    def tickets(self):
        if self._tickets is None:
            from .dashboard import api
            self._tickets = api.tickets()["tickets"] if self.with_history else api.focus_tickets(self.cfg, self.now)
        return self._tickets

    def ticket_record(self, key):
        from .store import ticket_path
        return common.read_json(ticket_path(key), {}) or {}

    def evening(self, day):
        if day not in self._evening:
            self._evening[day] = common.read_json(common.hp("data", "jira", "_evening", day + ".json"), {}) or {}
        return self._evening[day]


def _status(cov, value):
    st, why = cov
    if st == "ok":
        return ("known" if value else "zero"), why
    return st, why


def ticket_owned_at(policy, key, tk, when):
    """True / False / None: was the ticket yours (assigned in Jira, per the recorded history, or included by you) at
    `when`? None when no assignee was recorded before then."""
    if str(key).upper() in policy.p["include"]:
        return True
    _, hist = policy.ownership_of(tk)  # only what was recorded against the Jira account confirmed now
    t = common.parse_ts(when)
    state = None
    # by time, not text: entries from Jira's changelog and from card reads may carry different UTC offsets
    for at, h in sorted(((common.parse_ts(h.get("at")), h) for h in hist if common.parse_ts(h.get("at"))),
                        key=lambda p: p[0]):
        if t is not None and at <= t:
            state = h.get("state")
    if state is None:
        return None
    return state == "you"


# ---- contribution: a completed ticket you worked on although Jira had moved it on (the ticket map's rule; personal
# progress still counts only tickets owned at completion, ticket_owned_at)

def assigned_at(policy, changes, when):
    """True / False / None: per Jira's assignee changelog (`changes`: [{"at", "from_id", "to_id"}], account ids), was
    the ticket assigned to one of your confirmed Jira accounts at `when`? The last change at or before then decides;
    before the first change, that change's `from_id`. None without a changelog, a time or a confirmed account."""
    ids, t = policy.jira_ids(), common.parse_ts(when)
    rows = sorted(((common.parse_ts(c.get("at")), c) for c in changes or [] if isinstance(c, dict)
                   and common.parse_ts(c.get("at"))), key=lambda p: p[0])
    if not rows or t is None or not ids:
        return None
    before = [c for at, c in rows if at <= t]
    holder = before[-1].get("to_id") if before else rows[0][1].get("from_id")
    return bool(holder) and str(holder) in ids


def was_assigned(policy, key, tk, when, changes=()):
    """Was the ticket assigned to you at any time up to `when`: a recorded ownership entry "you" at or before then
    (Policy.ownership_of: bound to the Jira accounts confirmed now), or in Jira's assignee changelog a change to or
    away from one of your accounts at or before then, or your account holding it before the first change."""
    t = common.parse_ts(when)
    if t is None:
        return False
    _, hist = policy.ownership_of(tk)
    if any(h.get("state") == "you" and common.parse_ts(h.get("at")) and common.parse_ts(h.get("at")) <= t for h in hist):
        return True
    ids = policy.jira_ids()
    for c in changes or []:
        at = common.parse_ts(c.get("at")) if isinstance(c, dict) else None
        if at is not None and at <= t and ids & {str(c.get("to_id") or ""), str(c.get("from_id") or "")}:
            return True
    return assigned_at(policy, changes, when) is True


def own_work(policy, tk, until_day=None, jira_minutes=0, min_minutes=30):
    """Your own work recorded on a ticket, the evidence the ticket map counts as a contribution (being merely viewed or
    mentioned is not): commits on the ticket authored by one of your confirmed emails; your commits on a ticket branch
    whose own range was found (fewer than gitcmd.MAX_OWN commits: a range cut off at that limit isn't the ticket's);
    time you logged in Jira (`jira_minutes`, the caller's sum of your worklogs up to `until_day`); or at least
    `min_minutes` (progress.contribution_minutes) of your recorded Claude Code session time on the ticket on days up to
    `until_day` (the ticket record's timeline, the same minutes as the day files). -> [evidence] (empty: none)."""
    from .gitcmd import MAX_OWN
    tk = tk or {}
    out = []
    if policy.commits_mine(tk):
        out.append("your commits")
    if policy.branch_commits_mine(tk, below=MAX_OWN):
        out.append("your commits on a ticket branch")
    if jira_minutes and jira_minutes > 0:
        out.append("%d min logged in Jira" % jira_minutes)
    mins = 0
    for d, v in (tk.get("timeline") or {}).items():
        if isinstance(v, dict) and (until_day is None or str(d) <= until_day):
            try:
                mins += max(0, int(v.get("minutes") or 0))
            except (TypeError, ValueError):
                continue
    if mins >= max(1, int(min_minutes or 1)):
        out.append("%d min in your sessions" % mins)
    return out


def owned_at(ctx, key, tk, when):
    return ticket_owned_at(ctx.pol, key, tk, when)


def _status_changes(ctx, day):
    """Jira status changes that may fall on profile day `day`, oldest first, each once: the evening check files its
    facts under this machine's day, so the files of the day before and after are read too and a change recorded in
    two of them (status_history keeps every change) is taken once by (ticket, time, to). None when no evening check
    read status history for the day itself."""
    d = _d(day)
    files = [ctx.evening((d + _dt.timedelta(days=n)).isoformat()) for n in (-1, 0, 1)]
    if not files[1] or files[1].get("changelogs") is None:
        return None
    out, keys = [], set()
    for ev in files:
        if not ev or ev.get("changelogs") is None:
            continue
        f = ev.get("facts") or {}
        for ch in (f.get("status_history") if f.get("status_history") is not None else f.get("status_changes")) or []:
            t = common.parse_ts(ch.get("time"))
            k = (str(ch.get("ticket") or "").upper(), t.isoformat() if t else str(ch.get("time")), str(ch.get("to")))
            if k in keys:
                continue
            keys.add(k)
            out.append(ch)
    def when(c):
        t = profile._aware(c.get("time"))
        return t.timestamp() if t else 0.0
    return sorted(out, key=when)


def _completed(ctx, day):
    """-> (value or None, status, why, [evidence])."""
    if not ctx.pol.jira_account():
        return None, "unknown", "no Jira account is confirmed in your profile", []
    if day < ctx.window or day > ctx.today:
        return None, "unknown", ctx.coverage("prs", day)[1], []
    changes = _status_changes(ctx, day)
    if changes is None:
        return None, "unknown", "no Jira status history was read for that day (the evening check reads it for the " \
                                "tickets you worked on)", []
    seen, unsure, out = set(), 0, []
    for ch in changes:
        if str(ch.get("to") or "").strip().lower() not in ctx.done or ctx.day(ch.get("time")) != day:
            continue
        key = str(ch.get("ticket") or "").upper()
        if not key or key in seen:
            continue  # a ticket completed, reopened and completed again the same day is one completed ticket
        mine = owned_at(ctx, key, ctx.ticket_record(key), ch.get("time"))
        if mine is None:
            unsure += 1
            continue
        if mine:
            seen.add(key)
            out.append({"key": key, "at": ch.get("time"), "to": ch.get("to")})
    why = "only tickets you worked on that day are checked"
    if unsure:
        return len(seen), "partial", "%s moved to done whose owner at the time isn't recorded" % _plural(unsure, "ticket"), out
    return len(seen), ("known" if seen else "zero"), why, out


def day_metrics(ctx, day, evidence=False):
    """The metrics of one day, JSON-ready."""
    com = ctx.commits.get(day) or []
    solo = [c for c in com if c.get("role") == "author" and not c.get("coauthored")]
    shared = [c for c in com if c.get("role") == "author" and c.get("coauthored")]
    coauth = [c for c in com if c.get("role") == "coauthor"]
    authored = solo + shared
    ccov = ctx.coverage("commits", day)
    pcov = ctx.coverage("prs", day)
    raised, merged = ctx.raised.get(day) or [], ctx.merged.get(day) or []
    n_done, t_st, t_why, t_ev = _completed(ctx, day)
    c_st, c_why = _status(ccov, len(authored))
    out = {
        "date": day,
        "kind": ctx.day_kind(day),
        "commits": {"value": len(authored) if ccov[0] != "unknown" else None, "status": c_st, "why": c_why},
        "lines": {"added": sum(c.get("added", 0) for c in solo) if ccov[0] != "unknown" else None,
                  "deleted": sum(c.get("deleted", 0) for c in solo) if ccov[0] != "unknown" else None,
                  "status": c_st, "why": c_why},
        "shared": {"commits": len(shared), "added": sum(c.get("added", 0) for c in shared),
                   "deleted": sum(c.get("deleted", 0) for c in shared)},
        "coauthored": {"commits": len(coauth), "added": sum(c.get("added", 0) for c in coauth),
                       "deleted": sum(c.get("deleted", 0) for c in coauth)},
        "excluded": {k: sum((c.get("excluded") or {}).get(k, 0) for c in authored) for k in ("added", "deleted", "files")},
        "binary_files": sum(c.get("binary_files", 0) for c in authored),
        "prs_raised": dict(zip(("status", "why"), _status(pcov, len(raised))),
                           value=len(raised) if pcov[0] != "unknown" else None,
                           drafts=sum(1 for p in raised if p.get("draft"))),
        "prs_merged": dict(zip(("status", "why"), _status(pcov, len(merged))),
                           value=len(merged) if pcov[0] != "unknown" else None),
        "tickets_completed": {"value": n_done, "status": t_st, "why": t_why},
    }
    parts = [out["commits"]["value"], out["prs_raised"]["value"], out["prs_merged"]["value"], n_done]
    known = [p for p in parts if p is not None]
    out["activity"] = sum(known) if known else None
    out["activity_status"] = activity_status(out)
    if evidence:
        out["evidence"] = {
            "commits": [_commit_ev(c) for c in sorted(com, key=lambda c: str(c.get("author_date")))],
            "not_counted": [_commit_ev(c) for c in sorted(ctx.not_counted.get(day) or [], key=lambda c: str(c.get("author_date")))],
            "prs_raised": [_pr_ev(ctx, p) for p in sorted(raised, key=lambda p: str(p.get("created_at")))],
            "prs_merged": [_pr_ev(ctx, p) for p in sorted(merged, key=lambda p: str(p.get("merged_at")))],
            "tickets_completed": t_ev,
        }
        if day == ctx.today:
            out["unresolved"] = [{"repo": f.get("repo"), "what": "PR #%s" % f.get("number") if f.get("kind") == "pr"
                                  else "commit " + str(f.get("sha", ""))[:9],
                                  "at": f.get("created_at") or f.get("author_date"),
                                  "why": "its time is in the future, so it isn't counted on any day"}
                                 for f in ctx.future]
    return out


COMPLETE = ("known", "zero")


def activity_status(m):
    """known | zero | partial | stale | unknown for a day's activity count: complete only when commits and PRs (the core
    sources) are complete; tickets completed count when known and are optional (no Jira history is not a gap)."""
    core = [m["commits"]["status"], m["prs_raised"]["status"]]
    if m["activity"] is None:
        return "unknown"
    if all(s in COMPLETE for s in core) and m["tickets_completed"]["status"] in COMPLETE + ("unknown",):
        return "known" if m["activity"] else "zero"
    return "stale" if "stale" in core and not ({"partial", "unknown"} & set(core)) else "partial"


def metric_status(m, rid):
    return m["activity_status"] if rid == "activity" else m[rid]["status"]


def _commit_ev(c):
    why = {"equivalent": "the same change as %s (a rebase or cherry-pick), counted once" % str(c.get("equivalent_to"))[:9],
           "integration": "the squash / rebase merge of %s, whose commits are already counted" % c.get("integration_of"),
           "unreachable": "no longer on any branch (amended, rewritten or deleted)"}.get(c.get("state"), "")
    return {"repo": c.get("repo"), "sha": str(c.get("sha", ""))[:9], "subject": c.get("subject") or "",
            "added": c.get("added", 0), "deleted": c.get("deleted", 0), "role": c.get("role"),
            "shared": bool(c.get("coauthored")), "ticket": c.get("ticket"), "at": c.get("author_date"),
            "state": c.get("state"), "why": why, "excluded": c.get("excluded") or {}, "binary_files": c.get("binary_files", 0)}


def _pr_ev(ctx, p):
    """`state` and `review` are what was last recorded; `current` says whether the latest read confirmed them."""
    link, st = ctx.pr_link(p), p.get("_standing") or {}
    return {"repo": p.get("repo"), "number": p.get("number"), "title": p.get("title") or "", "url": p.get("url") or "",
            "state": p.get("state"), "draft": bool(p.get("draft")), "review": p.get("review") or "",
            "created_at": p.get("created_at"), "merged_at": p.get("merged_at"), "ticket": link["ticket"],
            "target": p.get("target"), "link": link, "current": bool(st.get("current")),
            "seen_at": st.get("seen_at") or "", "seen": st.get("reason") or ""}


# --------------------------------------------------------------------------- records

RECORDS = (("commits", "Most authored commits in a day"), ("prs_raised", "Most PRs raised in a day"),
           ("prs_merged", "Most PRs merged in a day"), ("tickets_completed", "Most tickets completed in a day"),
           ("activity", "Most active day"))


def records(ctx):
    """Personal records over the imported history. Earliest day wins a tie (the others are counted). Only days whose
    count is complete (every source configured, current and read: known or zero) can hold a record; a partially
    collected or stale day can't, and when one shows at least as much it is listed with the record as a
    qualification (`partial_days`) instead of being called a best. A record is never called all-time: its coverage
    says where it comes from."""
    days = [day_metrics(ctx, d) for d in _days(ctx.window, ctx.today)] if ctx.window <= ctx.today else []
    out = []
    for rid, label in RECORDS:
        best, ties, any_known, partial = None, 0, False, []
        for m in days:
            v = m["activity"] if rid == "activity" else m[rid]["value"]
            if v is None:
                continue
            st = metric_status(m, rid)
            if st not in COMPLETE:
                if v:
                    partial.append({"date": m["date"], "value": v, "status": st,
                                    "why": (m[rid]["why"] if rid != "activity" else "") or st})
                continue
            any_known = True
            if not v:
                continue
            if best is None or v > best[1]:
                best, ties = (m, v), 0
            elif v == best[1]:
                ties += 1
        rec = {"id": rid, "label": label, "value": best[1] if best else None, "date": best[0]["date"] if best else None,
               "ties": ties, "available": any_known, "coverage": ctx.cov["label"]}
        beyond = sorted((p for p in partial if not best or p["value"] >= best[1]), key=lambda p: (-p["value"], p["date"]))
        if beyond:
            rec["partial_days"] = beyond[:3]
            rec["qualified"] = True
        if not any_known:
            rec["why"] = ("needs Jira status history (a confirmed Jira account and the evening check)"
                          if rid == "tickets_completed" else "no day with recorded data yet")
        elif not best:
            rec["why"] = "none yet %s" % ctx.cov["label"]
        if best:
            m = best[0]
            rec["breakdown"] = {"commits": m["commits"]["value"], "prs_raised": m["prs_raised"]["value"],
                                "prs_merged": m["prs_merged"]["value"], "tickets_completed": m["tickets_completed"]["value"]}
        if rid == "activity":
            rec["definition"] = ("The most distinct activity events in one day: authored commits + PRs raised + PRs merged "
                                 "+ tickets completed (only the kinds recorded that day). A count, not a score.")
        out.append(rec)
    return {"coverage": ctx.cov, "records": out}


def celebrations(ctx, day=None, recs=None):
    """Factual sentences about `day` (default today), only when profile.celebrations is on. Same evidence, same text."""
    if not ctx.settings.get("celebrations", True):
        return []
    day = day or ctx.today
    m = day_metrics(ctx, day)
    recs = {r["id"]: r for r in (recs or records(ctx))["records"]}
    word = "today" if day == ctx.today else "on %s" % day
    out = []

    def compare(rid, value, what):
        """Only a complete count is compared with a record; a partial or stale one says so instead."""
        r = recs.get(rid) or {}
        st = m[rid]["status"]
        if st not in COMPLETE:
            return " (%s: %s; not compared with your records)" % ("partly collected" if st == "partial" else "not current",
                                                                  m[rid]["why"] or st)
        if not value or not r.get("value"):
            return ""
        if r["date"] == day and r["value"] == value:
            return " That's your highest %s day %s%s." % (what, ctx.cov["label"], " (tied)" if r.get("ties") else "")
        if r["value"] == value:
            return " That matches your highest %s day %s." % (what, ctx.cov["label"])
        return " Your highest %s day %s was %d." % (what, ctx.cov["label"], r["value"])

    def least(rid):
        return "at least " if m[rid]["status"] not in COMPLETE else ""

    raised, merged = m["prs_raised"]["value"] or 0, m["prs_merged"]["value"] or 0
    if raised or merged:
        if raised and merged:
            s = "You opened %s%s %s and merged %s%d." % (least("prs_raised"), _plural(raised, "PR"), word,
                                                       least("prs_merged"), merged)
        elif raised:
            s = "You opened %s%s %s." % (least("prs_raised"), _plural(raised, "PR"), word)
        else:
            s = "You merged %s%s %s." % (least("prs_merged"), _plural(merged, "PR"), word)
        out.append(s + compare("prs_raised" if raised else "prs_merged", raised or merged,
                               "PR-opening" if raised else "PR-merging"))
    n = m["commits"]["value"] or 0
    if n:
        out.append("You made %s%s %s (committed changes +%d / -%d lines)." % (
            least("commits"), _plural(n, "authored commit"), word, m["lines"]["added"] or 0, m["lines"]["deleted"] or 0) +
            compare("commits", n, "commit"))
    t = m["tickets_completed"]["value"] or 0
    if t:
        out.append("You completed %s%s %s." % (least("tickets_completed"), _plural(t, "ticket"), word) +
                   compare("tickets_completed", t, "ticket-completing"))
    return out


# --------------------------------------------------------------------------- next actions

def next_actions(ctx, day=None):
    """A few concrete next steps from your own work: your open PRs' recorded review state, then the release / UAT
    reminders and delivery alerts of tickets that are yours now. Nothing on a day off. Inactivity alone never becomes
    a blocker."""
    from . import timesheet
    day = day or ctx.today
    kind = ctx.day_kind(day)
    if kind not in ("workday", "half_day"):
        return {"day_off": True, "kind": kind, "actions": [], "more": 0,
                "note": "A day off (%s): nothing is suggested today." % timesheet.TAGS.get(kind, kind)}
    acts = recovery_actions(ctx)
    order = {"approved": 0, "changes_requested": 1, "": 2}
    open_prs = [p for p in ctx.prs() if p.get("state") in ("open", "draft")]
    for p in sorted(open_prs, key=lambda p: (not p["_standing"]["current"], p.get("state") == "draft",
                                             order.get(p.get("review") or "", 2), str(p.get("created_at")))):
        acts.append(_pr_action(ctx, p))
    for t in ctx.tickets():
        own = t.get("ownership") or {}
        if not own.get("current"):
            continue
        for kind, x in [("release", r) for r in t.get("reminders") or []] + [("delivery", a) for a in t.get("alerts") or []]:
            text = str(x.get("text") or "")
            if not text.startswith(t["key"]):  # reminders often name their ticket already
                text = "%s: %s" % (t["key"], text)
            acts.append({"kind": kind, "text": text, "ticket": t["key"], "url": "", "why": own.get("reason") or ""})
    gaps = [a for a in acts if a["kind"] in ("setup", "recover")]
    if acts:
        note = ""
    elif ctx.repos and all(r["prs"]["status"] == "ok" for r in ctx.repos):
        note = "Nothing from your PRs or tickets needs a next step right now (checked %s)." % (
            min(str(r["prs"].get("at") or "") for r in ctx.repos)[:16].replace("T", " ") or "recently")
    else:
        note = "Nothing found that needs a next step, but not every source is connected, so this isn't a full picture."
    return {"day_off": False, "kind": kind, "actions": acts[:MAX_ACTIONS], "more": max(0, len(acts) - MAX_ACTIONS),
            "note": note, "verified": not gaps and bool(ctx.repos) and all(r["prs"]["status"] == "ok" for r in ctx.repos)}


def _pr_action(ctx, p):
    """The next step for one of your open PRs. "Merge it" is said only when the latest read of the host returned this
    PR open, not a draft, and approved on the commit it has now; anything recorded earlier is history to check."""
    name, st, link = "%s PR #%s" % (p["repo"], p.get("number")), p["_standing"], ctx.pr_link(p)
    since, seen = str(p.get("created_at") or "")[:10], st["seen_at"][:16].replace("T", " ") or "time not recorded"
    draft, review = p.get("state") == "draft", p.get("review") or ""
    untied = "" if link["ticket"] else ". Not tied to a ticket: " + link["reason"]
    if len(link["candidates"]) > 1:
        untied += " It could be %s." % " or ".join(link["candidates"])
    kind, why = "pr", "a PR you authored (%s, read %s)" % (review or p.get("state"), seen)
    approved, doubt = prlink.approval(p)
    if approved and not p.get("by"):  # an account that isn't yours never gets here (Ctx.prs)
        approved, doubt = False, "its author's account isn't recorded"
    if not st["current"]:
        was = "was a draft" if draft else {"approved": "was approved", "changes_requested": "had changes requested"}.get(
            review, "was open")
        kind, why = "check", "a PR you authored; its recorded state may be out of date"
        text = "%s %s when last read (%s); %s: check its current state on the Git host." % (name, was, seen, st["reason"])
    elif draft:
        text = "%s is a draft (opened %s): mark it ready for review when it is." % (name, since)
    elif approved:
        text = "%s is approved: merge it when you're ready." % name
    elif review == "approved":
        kind = "check"
        text = "%s has an approval, but %s, so verification is pending: check on the Git host that it covers the latest " \
               "commit." % (name, doubt)
    elif review == "changes_requested":
        text = "%s has changes requested." % name
    else:
        text = "%s is open, awaiting review since %s." % (name, since)
    act = {"kind": kind, "text": text, "url": p.get("url") or "", "ticket": link["ticket"], "link": link, "why": why + untied}
    return dict(act, stale=True) if kind == "check" else act


def recovery_actions(ctx):
    """Setup and recovery first: what stops the numbers and next steps from being complete, each naming the source and
    the step that fixes it (on the Profile page or Health). Empty when every source is configured and current."""
    out = []
    p = ctx.pol.p
    if not p["aliases"]:
        out.append({"kind": "setup", "text": "Set up tracking: confirm the email you commit with, so your commits count.",
                    "url": "#/profile?section=identity", "ticket": None, "why": "no commit email is confirmed"})
    if not p["repos"]:
        out.append({"kind": "setup", "text": "Pick the repositories whose work is yours.",
                    "url": "#/profile?section=scope", "ticket": None, "why": "no repository is in scope"})
    for r in ctx.repos:
        for src, what in (("commits", "commit"), ("prs", "PR")):
            s = r[src]
            if s["status"] == "error":
                out.append({"kind": "recover", "text": "Recover %s: the last %s read failed (%s). Run /cg:check or see Health." % (
                    r["name"], what, (s.get("why") or "error")[:160]), "url": "#/health", "ticket": None,
                    "why": "%s source of %s failed; earlier results are kept" % (what, r["name"])})
            elif s["status"] == "unconfigured" and src == "prs":
                out.append({"kind": "setup", "text": "Confirm your Git host account for %s so your PRs count (%s)." % (
                    r["name"], (s.get("why") or "")[:140]), "url": "#/profile?section=identity", "ticket": None,
                    "why": "no confirmed account for its host"})
            elif s["status"] in ("missing", "updating"):
                continue  # the next background run collects it; nothing for you to do
    return out


# --------------------------------------------------------------------------- your tickets

def my_tickets(ctx):
    """Your current tickets with why they are yours; reassigned ones apart (your activity on them is kept)."""
    cur, gone, other = [], [], 0
    for t in ctx.tickets():
        own = t.get("ownership") or {}
        row = {"key": t["key"], "title": t.get("title") or t.get("title_hint") or "", "status": t.get("status") or "",
               "last": t.get("last") or "", "state": own.get("state"), "reason": own.get("reason") or ""}
        # the one thing to say about it: a delivery alert or a release reminder blocks; else nothing is invented
        alerts, rems = t.get("alerts") or [], t.get("reminders") or []
        first = alerts[0] if alerts else next((r for r in rems if r.get("severity") == "alert"), rems[0] if rems else None)
        if first:
            text = str(first.get("text") or "")
            row["next"] = text[len(t["key"]) + 2:] if text.startswith(t["key"] + ": ") else text
            row["blocked"] = bool(alerts) or first.get("severity") == "alert"
            row["more"] = max(0, len(alerts) + len(rems) - 1)
        if own.get("current"):
            cur.append(row)
        elif own.get("state") == "reassigned":
            gone.append(row)
        else:
            other += 1
    return {"current": cur, "reassigned": gone, "not_yours": other}


# --------------------------------------------------------------------------- reflections

def reflection_path(day):
    return common.hp("data", "reflections", day[:7] + ".json")


def read_reflection(day):
    rec = ((common.read_json(reflection_path(day), {}) or {}).get("days") or {}).get(day)
    return rec if isinstance(rec, dict) else None


def save_reflection(day, text, now=None):
    """Your note for a day (self-reported, local only). Secrets and patient data are masked before it is saved."""
    if not isinstance(day, str) or not DAY.match(day):
        raise ValueError("Give the day as YYYY-MM-DD.")
    if not isinstance(text, str):
        raise ValueError("The note is text.")
    text = text.strip()
    if len(text) > REFLECTION_MAX:
        raise ValueError("Keep the note under %d characters." % REFLECTION_MAX)
    if any(ord(c) < 32 and c not in "\n\t" for c in text):
        raise ValueError("The note has control characters.")
    at = (now or common.now()).isoformat(timespec="seconds")
    p = reflection_path(day)
    data = common.read_json(p, {}) or {}
    days = data.setdefault("days", {})
    old = days.get(day) or {}
    days[day] = {"text": redact(text, mode="local"), "at": old.get("at") or at, "updated_at": at}
    common.write_json(p, data)
    return days[day]


def reflections(a, b):
    out = {}
    for ym in sorted({d[:7] for d in _days(a, b)}):
        for d, rec in ((common.read_json(common.hp("data", "reflections", ym + ".json"), {}) or {}).get("days") or {}).items():
            if a <= d <= b and isinstance(rec, dict) and str(rec.get("text") or "").strip():
                out[d] = rec
    return out


# --------------------------------------------------------------------------- answers

def sources(ctx):
    """What the numbers rest on, per repository and for Jira: shown as tracking transparency."""
    st = profile.status(ctx.cfg)
    return {"repos": [{"name": r["name"], "commits": r["commits"], "prs": r["prs"]} for r in ctx.repos],
            "git": st["git"], "jira": st["jira"], "hosts": st["hosts"], "timezone": st["timezone"],
            "coverage": ctx.cov, "signature": ctx.sig}


def today(cfg=None, now=None, day=None):
    ctx = Ctx(cfg, now)
    day = day or ctx.today
    m = day_metrics(ctx, day, evidence=True)
    recs = records(ctx)
    note = ""
    ast = m["activity_status"]
    if ast == "zero":
        note = ("No commits or PRs are recorded for this day. Design, debugging, reviews, learning and helping "
                "teammates often leave no commit: the reflection is a place for those.")
    elif ast == "unknown":
        note = "This day's commits and PRs aren't known: %s." % (m["commits"]["why"] or m["prs_raised"]["why"] or "no source")
    na = next_actions(ctx, day)
    return {"date": day, "today": day == ctx.today, "metrics": m, "celebrations": celebrations(ctx, day, recs),
            "note": note, "next_actions": na, "status": status_line(ctx, day), "reflection": read_reflection(day),
            "reflection_on": bool(ctx.settings.get("reflection", True)), "tickets": my_tickets(ctx),
            "profile": {"display_name": ctx.pol.p["display_name"], "timezone": ctx.settings["timezone"] or "",
                        "animations": bool(ctx.settings.get("animations", True)), "coverage": ctx.cov},
            "sources": sources(ctx)}


def status_line(ctx, day):
    """One concise line about the sources behind the page: setup (nothing configured yet), attention (a source failed,
    partly collected or not current, naming it), or ok (every source current, with the oldest read time). Routine
    healthy sources are summed up here once instead of a "Recorded" label on every number."""
    p = ctx.pol.p
    if not p["aliases"] and not p["accounts"] and not p["jira"]:
        return {"state": "setup", "text": "Tracking isn't set up yet: confirm your identities and pick your repositories.",
                "href": "#/profile"}
    bad, pending = [], []
    for r in ctx.repos:
        for src, what in (("commits", "commits"), ("prs", "pull requests")):
            st = r[src]["status"]
            if st in ("missing", "updating"):
                pending.append("%s %s" % (r["name"], what))
            elif st in ("error", "unconfigured", "unavailable"):
                bad.append("%s %s: %s" % (r["name"], what, "failed" if st == "error" else st.replace("unconfigured", "not set up")))
            elif st == "partial":
                bad.append("%s %s: partly collected" % (r["name"], what))
    for k in ("commits", "prs"):
        if day == ctx.today and ctx.coverage(k, day)[0] == "stale":
            bad.append("%s: not read in the last %d hours" % ("commits" if k == "commits" else "pull requests", STALE_S // 3600))
    if not ctx.repos:
        bad.append("no repository is in your scope")
    if bad:
        return {"state": "attention", "text": "Needs attention: " + "; ".join(sorted(set(bad))[:4]) +
                ("; +%d more" % (len(set(bad)) - 4) if len(set(bad)) > 4 else ""), "href": "#/health",
                "items": sorted(set(bad))}
    if pending:
        return {"state": "collecting", "href": "", "items": pending,
                "text": "Collecting: %s (the background run reads them within about 5 minutes)." % ", ".join(pending[:4])}
    reads = [r[src].get("at") for r in ctx.repos for src in ("commits", "prs") if r[src].get("at")]
    oldest = min(reads)[:16].replace("T", " ") if reads else ""
    return {"state": "ok", "text": "All sources current%s." % (" (oldest read %s)" % oldest if oldest else ""), "href": ""}


def sum_metric(days, path):
    vals, sts = [], set()
    for m in days:
        cur = m
        for k in path:
            cur = cur[k]
        st = m[path[0]]["status"] if isinstance(m[path[0]], dict) and "status" in m[path[0]] else "known"
        sts.add(st)
        if cur is not None:
            vals.append(cur)
    status = "unknown" if not vals else ("partial" if sts & {"unknown", "partial"} else
                                        "stale" if "stale" in sts else ("known" if sum(vals) else "zero"))
    return {"value": sum(vals) if vals else None, "status": status}


def week(cfg=None, date=None, now=None):
    """Monday to Sunday around `date` (default today): each day and the totals; days off are only marked."""
    ctx = Ctx(cfg, now)
    d = _d(date or ctx.today)
    start = d - _dt.timedelta(days=d.weekday())
    days = [day_metrics(ctx, x) for x in _days(start.isoformat(), (start + _dt.timedelta(days=6)).isoformat())]
    past = [m for m in days if m["date"] <= ctx.today] or days  # days still to come aren't a gap in the week so far
    totals = {k: sum_metric(past, (k, "value")) for k in ("commits", "prs_raised", "prs_merged", "tickets_completed")}
    totals.update(lines_added=sum_metric(past, ("lines", "added")), lines_deleted=sum_metric(past, ("lines", "deleted")))
    return {"start": days[0]["date"], "end": days[-1]["date"], "days": days, "totals": totals, "coverage": ctx.cov}


def month(cfg=None, ym=None, now=None):
    """A Monday-first calendar of a month: activity count per day (None when unknown) and a 0-4 level."""
    ctx = Ctx(cfg, now)
    ym = ym or ctx.today[:7]
    if not MONTH.match(ym):
        raise ValueError("month must be YYYY-MM")
    y, mo = int(ym[:4]), int(ym[5:])
    last = _cal.monthrange(y, mo)[1]
    days = [day_metrics(ctx, "%s-%02d" % (ym, i)) for i in range(1, last + 1)]
    peak = max([m["activity"] or 0 for m in days] + [1])
    cells = []
    for m in days:
        a = m["activity"]
        lvl = 0 if not a else min(4, 1 + int(3 * (a - 1) / max(1, peak - 1))) if peak > 1 else 1
        cells.append({"date": m["date"], "kind": m["kind"], "activity": a, "level": lvl,
                      "commits": m["commits"]["value"], "prs_raised": m["prs_raised"]["value"],
                      "prs_merged": m["prs_merged"]["value"], "tickets_completed": m["tickets_completed"]["value"],
                      "status": m["commits"]["status"] if m["commits"]["status"] != "zero" else m["prs_raised"]["status"]})
    lead = _d(days[0]["date"]).weekday()
    grid = [None] * lead + cells
    grid += [None] * (-len(grid) % 7)
    return {"month": ym, "weeks": [grid[i:i + 7] for i in range(0, len(grid), 7)], "coverage": ctx.cov,
            "today": ctx.today}


def weekly_wins(cfg=None, date=None, now=None):
    """A factual summary of the week around `date`: merged PRs, PRs raised, tickets completed, commits and committed
    changes, records set, the day summaries already written at day close, and your own notes (self-reported). No model
    call. `copy_text` has passed the public redaction (what may leave this machine)."""
    ctx = Ctx(cfg, now)
    w = week(ctx.cfg, date, ctx.now)
    a, b = w["start"], w["end"]
    merged = [p for d in _days(a, b) for p in sorted(ctx.merged.get(d) or [], key=lambda p: str(p.get("merged_at")))]
    raised = [p for d in _days(a, b) for p in ctx.raised.get(d) or []]
    done = []
    for m in w["days"]:
        if m["tickets_completed"]["value"]:
            done += [t["key"] for t in _completed(ctx, m["date"])[3]]
    recs = [r for r in records(ctx)["records"] if r.get("date") and a <= r["date"] <= b]
    from .store import day_path
    summaries = []
    for d in _days(a, b):
        s = str((common.read_json(day_path(d), {}) or {}).get("summary") or "").strip()
        if s:
            summaries.append((d, " ".join(s.split())))
    notes = reflections(a, b)
    t = w["totals"]
    L = ["# Weekly wins: %s to %s" % (a, b), ""]
    if merged:
        L.append("## Merged PRs")
        L += ["- %s #%s %s%s" % (p["repo"], p.get("number"), p.get("title") or "", " (%s)" % p["url"] if p.get("url") else "")
              for p in merged]
        L.append("")
    facts = []
    if raised:
        drafts = sum(1 for p in raised if p.get("draft"))
        facts.append("- PRs raised: %s%d%s%s." % (_least(t["prs_raised"]), len(raised), " (%d draft)" % drafts if drafts else "",
                                                 _qual(t["prs_raised"])))
    if done:
        facts.append("- Tickets completed: %s." % ", ".join(sorted(set(done))))
    if t["commits"]["value"]:
        facts.append("- Authored commits: %s%d; committed changes +%d / -%d lines%s." % (
            _least(t["commits"]), t["commits"]["value"], t["lines_added"]["value"] or 0, t["lines_deleted"]["value"] or 0,
            _qual(t["commits"])))
    for r in recs:
        facts.append("- Personal record, %s: %s on %s (%s%s)." % (r["label"][:1].lower() + r["label"][1:], r["value"], r["date"],
                                                                r["coverage"], "; a partly collected day may hold more"
                                                                if r.get("qualified") else ""))
    if facts:
        L += ["## This week"] + facts
    if summaries:
        L += ["", "## Day notes (from the day-close summary)"] + ["- %s: %s" % (d, common.truncate(s, 300)) for d, s in summaries]
    if notes:
        L += ["", "## Your notes (self-reported)"] + ["- %s: %s" % (d, " ".join(n["text"].split())) for d, n in sorted(notes.items())]
    gaps = sorted({k.replace("_", " ") for k, v in t.items() if v["status"] not in ("known", "zero")
                   and k not in ("lines_added", "lines_deleted", "tickets_completed")})
    if gaps and len(L) > 2:
        L += ["", "_Coverage: %s not completely collected for this week; counts marked \"at least\" may be higher._" %
              ", ".join(gaps)]
    if len(L) == 2:
        L.append("Nothing is recorded for this week yet. Work that leaves no commit or PR still counts: add a note.")
    md = "\n".join(L).rstrip() + "\n"
    return {"start": a, "end": b, "markdown": md, "copy_text": redact(md, mode="public"), "totals": t,
            "merged": [_pr_ev(ctx, p) for p in merged], "raised": [_pr_ev(ctx, p) for p in raised], "tickets_completed": sorted(set(done)),
            "records": recs, "notes": notes, "coverage": ctx.cov}


def _least(tot):
    return "at least " if tot.get("status") in ("partial", "stale") else ""


def _qual(tot):
    return {"partial": " (partly collected)", "stale": " (not current)"}.get(tot.get("status"), "")


def records_answer(cfg=None, now=None):
    return records(Ctx(cfg, now))


# --------------------------------------------------------------------------- Markdown for the CLI and MCP

def _v(x):
    return "unknown" if x is None else str(x)


def _metric_line(label, m, extra=""):
    st = m["status"]
    if st in ("known", "zero"):
        return "- %s: %s%s" % (label, _v(m["value"]), extra)
    return "- %s: %s (%s%s)%s" % (label, _v(m.get("value")), st, ": " + m["why"] if m.get("why") else "", extra)


def markdown(period="today", date=None, cfg=None, now=None, include_ids=False):
    cfg = cfg if cfg is not None else common.load_config()
    head = profile.context_text(cfg, session=False)
    L = []
    if head:
        L += [head, ""]
    if include_ids:
        p = profile.load(cfg)
        L += ["Confirmed commit emails: %s" % (", ".join(p["aliases"]) or "none"),
              "Confirmed accounts: %s" % (", ".join("%s %s %s" % (a["provider"], a["instance"] or "-", a["id"] or a["login"])
                                                    for a in p["accounts"] + ([p["jira"]] if p["jira"] and p["jira"].get("legacy") else []))
                                          or "none"), ""]
    if period in ("today", "day"):
        t = today(cfg, now, date)
        m = t["metrics"]
        L.append("# Progress %s (%s)" % (t["date"], m["kind"].replace("_", " ")))
        L.append(_metric_line("Authored commits", m["commits"]))
        ln = m["lines"]
        L.append(_metric_line("Committed changes", {"value": None if ln["added"] is None else "+%d / -%d lines" % (ln["added"], ln["deleted"]),
                                                     "status": ln["status"], "why": ln["why"]}))
        if m["shared"]["commits"]:
            L.append("- Shared commits (with co-authors, not split): %d (+%d / -%d)" % (
                m["shared"]["commits"], m["shared"]["added"], m["shared"]["deleted"]))
        if m["coauthored"]["commits"]:
            L.append("- Co-authored only: %d (+%d / -%d)" % (m["coauthored"]["commits"], m["coauthored"]["added"],
                                                            m["coauthored"]["deleted"]))
        if m["excluded"]["files"]:
            L.append("- Left out of line counts (lockfiles, generated, vendored): +%d / -%d in %s" % (
                m["excluded"]["added"], m["excluded"]["deleted"], _plural(m["excluded"]["files"], "file")))
        L.append(_metric_line("PRs raised", m["prs_raised"], " (%d draft)" % m["prs_raised"]["drafts"] if m["prs_raised"]["drafts"] else ""))
        L.append(_metric_line("PRs merged", m["prs_merged"]))
        L.append(_metric_line("Tickets completed", m["tickets_completed"]))
        ev = m["evidence"]
        if ev["commits"]:
            L += ["", "## Commits"] + ["- %s %s %s (+%d / -%d)%s" % (c["repo"], c["sha"], c["subject"], c["added"], c["deleted"],
                                                                    " · shared" if c["shared"] else " · co-authored" if c["role"] == "coauthor" else "")
                                       for c in ev["commits"]]
        if ev["prs_raised"] or ev["prs_merged"]:
            L += ["", "## PRs"] + ["- raised %s #%s %s%s" % (p["repo"], p["number"], p["title"], " (draft)" if p["draft"] else "")
                                   for p in ev["prs_raised"]] + \
                ["- merged %s #%s %s" % (p["repo"], p["number"], p["title"]) for p in ev["prs_merged"]]
        for u in m.get("unresolved") or []:
            L.append("- Not counted: %s %s at %s (%s)" % (u["repo"], u["what"], u["at"], u["why"]))
        if t["celebrations"]:
            L += [""] + t["celebrations"]
        if t["note"]:
            L += ["", t["note"]]
        na = t["next_actions"]
        L += ["", "## Next"] + ([na["note"]] if na["note"] else []) + ["- " + x["text"] for x in na["actions"]]
        if t["reflection"]:
            L += ["", "Your note (self-reported): " + t["reflection"]["text"]]
    elif period == "week":
        w = week(cfg, date, now)
        tt = w["totals"]
        L.append("# Week %s to %s" % (w["start"], w["end"]))
        for label, k in (("Authored commits", "commits"), ("Lines added", "lines_added"), ("Lines deleted", "lines_deleted"),
                         ("PRs raised", "prs_raised"), ("PRs merged", "prs_merged"), ("Tickets completed", "tickets_completed")):
            L.append(_metric_line(label, dict(tt[k], why="")))
        L.append("")
        for m in w["days"]:
            L.append("- %s %s: %s commits, %s raised, %s merged" % (m["date"], m["kind"].replace("_", " "),
                                                                    _v(m["commits"]["value"]), _v(m["prs_raised"]["value"]),
                                                                    _v(m["prs_merged"]["value"])))
    elif period == "month":
        mo = month(cfg, (date or "")[:7] or None, now)
        L.append("# %s" % mo["month"])
        for wk in mo["weeks"]:
            L.append("- " + " ".join("%s:%s" % (c["date"][8:], "?" if c["activity"] is None else c["activity"]) if c else "--"
                                     for c in wk))
    elif period == "records":
        r = records_answer(cfg, now)
        L.append("# Personal records (%s)" % r["coverage"]["label"])
        for x in r["records"]:
            if x["value"]:
                L.append("- %s: %s on %s%s" % (x["label"], x["value"], x["date"],
                                              " (tied with %s)" % _plural(x["ties"], "other day") if x["ties"] else ""))
            else:
                L.append("- %s: %s" % (x["label"], x.get("why") or "none yet"))
    elif period == "wins":
        L.append(weekly_wins(cfg, date, now)["copy_text"])
    else:
        raise ValueError("period must be today, week, month, records or wins")
    return "\n".join(L).rstrip() + "\n"
