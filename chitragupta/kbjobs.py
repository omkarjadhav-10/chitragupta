"""Knowledge-base jobs that read through the read-only MCP harness, plus their rendering:
Jira ticket cards, database-MCP schema cards, the QA trace (worked example) and the link map; nightly local backup.

All of it stays local (data/jira, data/db-schema, data/qa-trace, tickets/*/db-flow.md, knowledge/db-map.md).
"""
import datetime as _dt
import json
import os
import re
import traceback

from . import common
from . import configstore
from . import envmap
from . import mcpjobs
from .redact import redact
from .safety import paths

OFFLINE_BACKOFF_S = 2 * 3600  # after a skipped job, that role's jobs wait this long
OFFLINE_PROBE_S = 2 * 3600  # while a server is known offline, at most one probe job this often
EVENING_RESERVE = 3  # budget kept for the evening: the pre-send attribution read, the 20:00 Jira call and one retry


def status_reads_kept(cfg, day):
    """How many of `day`'s jobs are still kept for the attribution read (KBJobs.worklog_refresh), beside the evening's
    part: half of what that part leaves of mcp.daily_call_budget, at most attribution.reads_per_day, less the reads made
    that day. The read becomes due only once you have worked; without this the cards, Home's list, release tracking and
    the database jobs had used the day up by then, and a ticket you moved in the afternoon was unknown until the evening.
    0 while Jira isn't read for attribution. Cached records only."""
    from . import worklogattr as W
    if not mcpjobs.enabled(cfg, "jira") or not W.active(cfg):
        return 0
    rec = common.read_json(W.tickets_path(), {})
    reads = rec.get("reads") if isinstance(rec, dict) and isinstance(rec.get("reads"), dict) else {}
    return max(0, min(W.settings(cfg)["reads_per_day"], (mcpjobs.daily_budget(cfg) - EVENING_RESERVE) // 2)
               - int(reads.get(day) or 0))


def reserve(cfg, day):
    """What every other background job leaves of `day`'s budget: the evening's part and the attribution reads still kept."""
    return EVENING_RESERVE + status_reads_kept(cfg, day)


def enrichment_reserve(cfg, day):
    """What automatic cards, releases, PRs and database jobs leave for the worklog and Active tickets."""
    from . import assignment_sync
    return reserve(cfg, day) + assignment_sync.reads_kept(cfg, day)


# the nightly backup skips these, by their path in the data home: raw capture, logs, locks, the sandbox, a database
# job's pin, call ledger and transient raw buffer (cache/db-jobs) and the migration backups (already copies)
BACKUP_SKIP_DIRS = frozenset(".worklog/" + d for d in ("raw", "sandbox", "logs", "locks", "cache/db-jobs", "backups"))
BACKUP_SKIP_FILES = frozenset({".worklog/db-view.key"})  # the dashboard's paging-cursor signing key


def _rel(folder, name):
    """'<folder>/<name>' relative to the data home ('.' is the home itself)."""
    return name if folder in (".", "") else folder + "/" + name


CARD_DAYS = 7  # Jira card jobs look at tickets active in this many recent work days (KBJobs.jira_wanted)
COMPLETION_CALLS_PER_DAY = 2  # batched completions jobs (KBJobs.jira_completion_batch) a work day at most


def card_needs(rec, cfg, pol=None, done=None):
    """Fields a cached Jira record (data/jira/<KEY>.json) lacks because neither the card job nor the completions job
    asked for them (mcpjobs.card_completion, newest read first): "assignee" once a Jira account is confirmed,
    "resolutiondate" for a ticket in a done status, and "assignee_history" (the completions job's changelog) for a
    done ticket once a Jira account is confirmed, asked again only after a failed changelog and at most
    mcpjobs.HISTORY_TRIES times; "status_history" (the same changelog) for a ticket not in a done status, so the ticket
    map can date when it entered its current status: when it was never read, or when a newer card read shows another
    status than the block's, within the same tries cap. Reads only. What was asked decides, so a ticket is read once
    even when Jira has no value."""
    from . import profile
    rec = rec if isinstance(rec, dict) else {}
    if not rec.get("completion") and (not rec.get("raw") or not (rec.get("card") or {}).get("found")):
        return []
    f = mcpjobs.card_completion(rec)
    pol = pol or profile.Policy(cfg)
    done = done if done is not None else set(profile.progress_settings(cfg)["done_statuses"])
    out = []
    if pol.jira_account() and not f["assignee_read"]:
        out.append("assignee")
    if f["status"].lower() in done and not f["date_read"]:
        out.append("resolutiondate")
    comp = rec.get("completion") if isinstance(rec.get("completion"), dict) else {}
    if pol.jira_account() and f["status"].lower() in done and "assignee_history" not in comp \
            and int(comp.get("history_tries") or 0) < mcpjobs.HISTORY_TRIES:
        out.append("assignee_history")
    if f["status"].lower() not in done and int(comp.get("history_tries") or 0) < mcpjobs.HISTORY_TRIES and (
            "status_history" not in comp or (f["source"] == "card" and str(comp.get("status") or "").strip().lower()
                                             != f["status"].strip().lower())):
        out.append("status_history")
    return out


def card_status(rec):
    """The Jira status name on a cached record: the newest read (completion block or card issue), else the card's
    own summary of it."""
    return mcpjobs.card_completion(rec)["status"]


def _card_due(t, d, cfg, since, ticket):
    """Whether ticket `t`, last active on work day `d`, needs a card job (reads only):
    ("queued", fetched_at or "") when it has no card or one fetched on an earlier work day; ("card_current", None)
    when its card is from `d` or later; ("not_in_jira", None) when Jira said on or after `since` that the key doesn't
    exist. `ticket(key)` returns the ticket record."""
    rec = common.read_json(common.hp("data", "jira", t + ".json"), {}) or {}
    rec = rec if isinstance(rec, dict) else {}
    fetched = rec.get("fetched_at") or "" if rec.get("card") else ""
    if fetched and common.workday(fetched, cfg) >= d:
        return "card_current", None  # work days on both sides (a card fetched before day_starts_at belongs to the day before)
    tk = ticket(t) or {}
    if tk.get("jira_missing") and common.workday(tk["jira_missing"], cfg) >= since:
        return "not_in_jira", None
    return "queued", fetched


def card_queue(key, cfg, today=None, days=CARD_DAYS):
    """Read only (no agent, no store, no write): would the background card jobs pick `key`? KBJobs.jira_wanted's rule
    for one ticket, from the day files and records on disk.
    -> {"state": queued | inactive | card_current | not_in_jira | placeholder, "last_active": work day or None,
        "days": days}"""
    from . import store as S
    out = {"state": "inactive", "last_active": None, "days": days}
    if common.is_placeholder(key):
        return dict(out, state="placeholder")
    today = today or common.workday(common.now(), cfg)
    start = _dt.date.fromisoformat(today)
    for i in range(days):
        d = (start - _dt.timedelta(days=i)).isoformat()
        dd = common.read_json(S.day_path(d), {}) or {}
        if isinstance(dd, dict) and key in (dd.get("tickets") or {}):
            out["last_active"] = d
            break
    if not out["last_active"]:
        return out
    since = (start - _dt.timedelta(days=days)).isoformat()
    state, _ = _card_due(key, out["last_active"], cfg, since, lambda k: common.read_json(S.ticket_path(k), {}) or {})
    return dict(out, state=state)


class KBJobs:
    def __init__(self, agent):
        self.a = agent
        self.cfg = agent.cfg
        self.give_way = lambda: False  # True: no more jobs start (tick)

    @property
    def h(self):
        return self.a.health.setdefault("mcp", {})

    def _offline(self, key):
        """Backing off after a skip of this role. Jira: only while the skip was recorded for the source that resolves
        now (jiraserver.backoff), so a renamed, re-selected or changed server is tried at once."""
        if key == "jira":
            from . import jiraserver
            b = jiraserver.backoff(self.a.health, self.cfg)
            return bool(b and b["applies"])
        t = common.parse_ts((self.h.get("skip") or {}).get(key))
        return bool(t and (common.now() - t).total_seconds() < OFFLINE_BACKOFF_S)

    def _down(self, role):
        """The role's server is known offline: a job found it unreachable or signed out (health mcp.offline), or the
        last `claude mcp list` check did, after the last job that reached it (mcp.last_ok)."""
        srv = mcpjobs.server_name(self.cfg, role)
        if not srv:
            return False
        cur = None
        if role == "jira":  # an offline record of another definition (changed URL, env, scope) doesn't count
            from . import jiraserver
            cur = jiraserver.resolve(self.cfg).get("source")
        rec = (self.h.get("server_source") or {}).get(srv) if isinstance(self.h.get("server_source"), dict) else None
        if mcpjobs.offline_since(self.a.health, srv) and not (cur and rec and rec != cur):
            return True
        from . import setup
        st = setup.cached_mcp_status() or {}
        row = st.get(role) if isinstance(st.get(role), dict) else {}
        if row.get("server") != srv or row.get("status") not in setup.UNREACHABLE + ("signed out",):
            return False
        if cur and row.get("source") and row["source"] != cur:
            return False
        checked = common.parse_ts(row.get("error_at") or st.get("checked"))
        ok = common.parse_ts((self.h.get("last_ok") or {}).get(srv))
        return bool(checked and (not ok or checked > ok))

    def _may_run(self, role):
        """A job of this role may start now: not backing off after a skip, and the server isn't known offline, or a
        probe is due (one at most every OFFLINE_PROBE_S while it is)."""
        if self._offline(role):
            return False
        if not self._down(role):
            return True
        t = common.parse_ts((self.h.get("probe") or {}).get(role))
        return not (t and (common.now() - t).total_seconds() < OFFLINE_PROBE_S)

    def held_until(self, role):
        """When a job of this role may start again (_may_run), or None when it may now. Reads only."""
        if self._may_run(role):
            return None
        at, wait = ((self.h.get("skip") or {}).get(role), OFFLINE_BACKOFF_S) if self._offline(role) else (
            (self.h.get("probe") or {}).get(role), OFFLINE_PROBE_S)
        return common.parse_ts(at) + _dt.timedelta(seconds=wait)

    def _stopped(self):
        """Why this run may start no more jobs, else "": it was paused meanwhile, another run took its lock over, its
        time is used, or a message is due (tick)."""
        lock = getattr(self.a, "lock", None)
        if os.path.exists(common.wl("PAUSED")):
            return "the recorder is paused"
        if lock is not None and not lock.held():
            return "another run took over"
        if getattr(self.a, "time_up", lambda: False)():
            return "this run's time is used"
        return "a message is due" if self.give_way() else ""

    def _job(self, role, fn, *args, **kw):
        """Run one job function when _may_run allows it and this run was not stopped (_stopped). A job that tried (did
        work or recorded a skip) while the server was known offline was that interval's probe."""
        if self._stopped() or not self._may_run(role):
            return 0
        down, before = self._down(role), (self.h.get("skip") or {}).get(role)
        r = fn(*args, **kw)
        if down and (r or (self.h.get("skip") or {}).get(role) != before):
            self.h.setdefault("probe", {})[role] = common.now_iso()
        return r

    def _skipped(self, key, ex):
        if getattr(ex, "cut", False):  # a time limit stopped it: no reason to leave the server alone for a while
            common.log("mcp", "%s stopped: %s" % (key, ex))
            return
        self.h.setdefault("skip", {})[key] = common.now_iso()
        self.h.setdefault("last_skip_reason", {})[key] = str(ex)[:200]
        if key == "jira":  # the source the skip is about: a different one later isn't held back by it
            from . import jiraserver
            self.h.setdefault("skip_source", {})[key] = jiraserver.resolve(self.cfg).get("source")
        common.log("mcp", "%s skipped: %s" % (key, ex))

    def tick(self, give_way=lambda: False):
        """The background jobs that are due. None starts once `give_way()` is True: a message is due, and one job can take
        minutes (Agent.message_first)."""
        self.give_way = give_way
        today = common.workday(common.now(), self.cfg)
        st = self.a.state.setdefault("kbjobs", {})
        if st.get("files_day") != today:
            if mcpjobs.configured(self.cfg):  # guard files only when an MCP job can run (mcpjobs.run makes them too)
                mcpjobs.ensure_files(self.cfg)
            envmap.build(self.cfg)
            self.qa_values()
            st["files_day"] = today
        self.backup(today, st)  # local, no MCP: independent of NO_MCP_JOBS
        if common.env("NO_MCP_JOBS"):
            return
        def left():  # re-read after every job: only runs that made an MCP call spend a unit
            return mcpjobs.budget_left(self.a.health, self.cfg, today)
        from . import worklogattr
        if mcpjobs.enabled(self.cfg, "jira") and worklogattr.active(self.cfg):
            self.worklog_refresh(today, st, left)  # first: the evening message depends on it
        from . import assignment_sync
        assignment_sync.run(self, left)  # Home's list: after the worklog's own read, before the enrichment below
        keep = enrichment_reserve(self.cfg, today)  # the next search can change after today's first one
        if mcpjobs.enabled(self.cfg, "jira") and configstore.on(self.cfg, "mcp.jira.cards") and left() > keep:
            self._job("jira", lambda: self.jira_cards(today, limit=min(2, left() - keep)))
            self.jira_completion_batch(today, st, left)
        from . import release
        if mcpjobs.enabled(self.cfg, "jira") and release.enabled(self.cfg) and left() > keep:
            self._job("jira", lambda: self.release_jobs(st, limit=min(2, left() - keep)))
        if mcpjobs.enabled(self.cfg, "database") and mcpjobs.server_name(self.cfg, "database") \
                and mcpjobs.database_conn(self.cfg):  # each job re-checks: one failure stops the rest of the tick
            if left() > keep:
                self._job("database", self.schema_cards, today)
            if left() > keep and configstore.on(self.cfg, "mcp.database.trace"):
                self._job("database", self.qa_traces, today)
            week_ago = (_dt.date.fromisoformat(today) - _dt.timedelta(days=7)).isoformat()
            if left() > keep and configstore.on(self.cfg, "mcp.database.linkmap") \
                    and st.get("linkmap_day", "") < week_ago:
                if self._job("database", self.link_map, today):
                    st["linkmap_day"] = today

    # ------------------------------------------------------------------ Jira-aware worklog attribution
    def _read_state(self, plan, state, **over):
        """health.jira_worklog.jira_read: what the attribution read waits for, when it is next due, and the last good
        one (worklogrefresh.status). Due work that the budget or an offline server holds back stays visible here."""
        from . import worklogattr as W, worklogrefresh as R
        row = dict(state=state, code=plan["code"], reason=plan["reason"], next_at=plan["next_at"],
                   revision=plan["revision"])
        row.update(over)
        self.a.health.setdefault("jira_worklog", {})["jira_read"] = R.status(
            plan["cursor"], common.read_json(W.tickets_path(), {}), **row)

    def worklog_refresh(self, today, st, left):
        """The regular attribution read of a tick, when it is due and the budget beyond the evening's part allows it. Once
        only the reads kept for it are left there, they are spread over the day (worklogrefresh.plan). -> jobs run (0 or
        1)."""
        from . import assignment_sync, worklogrefresh as R
        try:
            spare = left() - EVENING_RESERVE
            # An assignment slot isn't spare capacity for hourly repeats. Pace the worklog's own
            # reads as usual once only protected jobs remain. New tickets and moves still go first.
            kept = status_reads_kept(self.cfg, today)
            spread = 0
            if kept and 0 < spare <= kept + assignment_sync.reads_kept(self.cfg, today):
                spread = min(spare, kept)
            plan = R.plan(self.a, today, st, spread=spread)
        except Exception:  # noqa: the other jobs still run; the next tick decides again
            common.log("agent", "attribution read could not be planned: " + traceback.format_exc())
            self.a.health.setdefault("jira_worklog", {})["jira_read"] = {
                "state": "failed", "code": "error", "reason": "it could not be planned; see agent.log"}
            return 0
        if not plan["due"]:
            return self.worklog_tickets(today, st, plan=plan)
        why = self._stopped() or ("only the evening's part of today's MCP budget is left" if left() <= EVENING_RESERVE
                                  else "" if self._may_run("jira") else "the Jira server was not reachable")
        if why:
            self._read_state(plan, "blocked", reason="%s (%s)" % (why, plan["reason"]))
            return 0
        return self._job("jira", self.worklog_tickets, today, st, plan=plan)

    def worklog_tickets(self, today, st, pre_send=False, plan=None, asked=None):
        """The attribution read (mcpjobs.jira_worklog_tickets) when worklogrefresh.plan says it is due, for the at most
        40 tickets it picked. At most attribution.reads_per_day a work day. `pre_send`: the read right before the
        evening message is built (pre_send_read): outside refresh_minutes and reads_per_day (it is not counted there).
        `asked`: the day you want refreshed (jiraworklog.refresh_facts, inside mcpjobs.asked_for): now, also when nothing
        is due, and outside those two and the daily budget.
        What it asked for and the rotation are kept in `st["worklog_tickets"]`. After a good read, a day already
        messaged whose pending time it settled gets a corrected update (JiraWorklog.check_settled). -> jobs run (0 or 1)."""
        from . import jiraevidence, worklogrefresh as R
        plan = plan or R.plan(self.a, today, st, pre_send, asked=asked)
        if not plan["due"]:
            self._read_state(plan, "blocked" if plan["code"] == "reads_used" else "waiting" if plan["code"] else "idle")
            return 0
        cur = plan["cursor"]
        before = {k: cur.get(k) for k in ("at", "pre_send", "retries")}
        cur["at"] = common.now_iso()
        extra = int((cur.get("pre_send") or {}).get(today) or 0)  # only this work day's counts are kept
        cur["pre_send"] = {today: extra} if extra else {}
        again = int((cur.get("retries") or {}).get(today) or 0) + (1 if plan["retry_only"] and not pre_send else 0)
        cur["retries"] = {today: again} if again else {}
        try:
            rec = mcpjobs.jira_worklog_tickets(self.cfg, self.a.health, plan["keys"], priority=plan["priority"])
        except mcpjobs.JobError as ex:
            if not mcpjobs.asked():  # an attempt of yours never makes the background jobs back off
                self._skipped("jira", ex)
            if ex.cut:  # its time was up (pre_send_read), which says nothing about Jira: as if it had not been tried
                for k, x in before.items():
                    cur.pop(k, None) if x is None else cur.update({k: x})
                self._read_state(plan, "waiting", reason="the read before the message took too long (%s)" % plan["reason"])
            else:
                self._read_state(plan, "failed", error=str(ex)[:200])
            return 0
        if pre_send:  # a good read (it counted in the record's reads): kept apart from reads_per_day
            cur["pre_send"] = {today: extra + 1}
        rec = rec if isinstance(rec, dict) else {}
        plan["cursor"] = R.cursor(st, rec, jiraevidence.load(self.cfg, rec), self.cfg)
        warning = R.refresh_warning(plan, rec) if asked else ""
        self._read_state(plan, "read", warning=warning)
        try:
            self.a.jwl.check_settled()
        except Exception:  # noqa: the read is saved; the next tick checks again
            common.log("agent", "settled-time check failed: " + traceback.format_exc())
        return 1

    def pre_send_read(self):
        """One attribution read right before the evening message is built (JiraWorklog.tick), when work is newer than
        the last read, so the message does not leave the afternoon "waiting for a Jira read". It is spent from the
        evening reserve (EVENING_RESERVE counts it), never against reads_per_day, and only while the reserve's other
        units (the evening Jira facts call and its retry) stay free. Skipped when the time for the preparation or the
        tick's time budget is used, it was paused or it lost its lock (_job): a message this run may still send then goes
        out without it. -> jobs run (0 or 1)."""
        from . import extract, worklogattr
        if common.env("NO_MCP_JOBS") or not mcpjobs.enabled(self.cfg, "jira") or not worklogattr.active(self.cfg):
            return 0
        if not extract.room():
            return 0
        today = common.workday(common.now(), self.cfg)
        keep = EVENING_RESERVE - 1 if configstore.on(self.cfg, "mcp.jira.evening") else 0  # the facts call and retry
        if mcpjobs.budget_left(self.a.health, self.cfg, today) <= keep:
            return 0
        return self._job("jira", self.worklog_tickets, today, self.a.state.setdefault("kbjobs", {}), pre_send=True)

    # ------------------------------------------------------------------ Jira cards
    def jira_wanted(self, today, days=7):
        """Tickets that need a card: active in the last `days` work days (placeholders aside), with no card or one
        fetched on an earlier work day than their last active day; not a key Jira recently said doesn't exist.
        Missing cards first, then the oldest fetched, then the longest idle."""
        from . import store as S
        start = _dt.date.fromisoformat(today)
        last = {}
        for i in range(days):
            d = (start - _dt.timedelta(days=i)).isoformat()
            dd = self.a.store.days.get(d) or common.read_json(S.day_path(d), {}) or {}
            for t in dd.get("tickets") or {}:
                if not common.is_placeholder(t) and d > last.get(t, ""):
                    last[t] = d
        since = (start - _dt.timedelta(days=days)).isoformat()
        out = []
        for t, d in last.items():
            state, fetched = _card_due(t, d, self.cfg, since,
                                       lambda k: self.a.store.tickets.get(k) or common.read_json(S.ticket_path(k), {}) or {})
            if state == "queued":
                out.append((fetched, d, t))
        return [t for _, _, t in sorted(out)]

    def jira_completion_wanted(self):
        """Tickets whose cached Jira record lacks what the ticket map needs (card_needs): tickets you have a record of;
        a ticket not done is asked for its status history only while it is visible to you (Policy.ticket_scope).
        Done tickets first, then the oldest read. Reads only."""
        from . import profile
        from . import store as S
        jdir = common.hp("data", "jira")
        pol = profile.Policy(self.cfg)
        done = set(profile.progress_settings(self.cfg)["done_statuses"])
        out = []
        for fn in sorted(os.listdir(jdir)) if os.path.isdir(jdir) else []:
            key = fn[:-5]
            if not fn.endswith(".json") or fn.startswith("_") or common.is_placeholder(key):
                continue
            tk = self.a.store.tickets.get(key)
            if not (tk or os.path.isfile(S.ticket_path(key))):
                continue
            rec = common.read_json(os.path.join(jdir, fn), {}) or {}
            needs = card_needs(rec, self.cfg, pol, done)
            if needs == ["status_history"]:
                tk = tk or common.read_json(S.ticket_path(key), {}) or {}
                if not pol.ticket_scope(key, tk if isinstance(tk, dict) else {})["visible"]:
                    continue
            if needs:
                f = mcpjobs.card_completion(rec)
                out.append((0 if f["status"].lower() in done else 1, f["at"], key))
        return [k for _, _, k in sorted(out)]

    def jira_completion_batch(self, today, st, left):
        """One batched completions job (mcpjobs.jira_completions: one jira_search for up to 50 tickets) when tickets
        need it: at most COMPLETION_CALLS_PER_DAY a work day, each ticket asked at most once a day, within the budget and
        never from what the worklog keeps of it (reserve). Ownership is recorded from each returned assignee. -> jobs
        run (0 or 1)."""
        cs = st.get("completions") if isinstance(st.get("completions"), dict) else {}
        if cs.get("day") != today:
            cs = {"day": today, "calls": 0, "checked": []}
        if int(cs.get("calls") or 0) >= COMPLETION_CALLS_PER_DAY or left() <= enrichment_reserve(self.cfg, today):
            return 0
        checked = set(cs.get("checked") or [])
        want = [k for k in self.jira_completion_wanted() if k not in checked][:mcpjobs.COMPLETION_BATCH]
        if not want:
            return 0

        def go():
            from . import profile
            try:
                recs = mcpjobs.jira_completions(want, self.cfg, self.a.health)
            except mcpjobs.JobError as ex:
                self._skipped("jira", ex)
                return 0
            pol = profile.Policy(self.cfg)
            for key, rec in sorted(recs.items()):
                profile.owner_from_card(pol, self.a.store.ticket(key), rec)
                self.a.store.touch_ticket(key)
            return 1
        n = self._job("jira", go) or 0
        if n:
            cs["calls"] = int(cs.get("calls") or 0) + 1
            cs["checked"] = sorted(checked | set(want))
            cs["at"] = common.now_iso()
        st["completions"] = cs
        return n

    def jira_cards(self, today, limit=2, force=None):
        want = force or self.jira_wanted(today)
        n = 0
        for t in want:
            if n >= limit or n and self.give_way():
                break
            try:
                rec = mcpjobs.jira_card(t, self.cfg, self.a.health)
                n += 1
            except mcpjobs.JobError as ex:
                self._skipped("jira", ex)
                break
            self.apply_card(t, rec)
        return n

    def apply_card(self, t, rec):
        card = rec.get("card") or {}
        tk = self.a.store.ticket(t)
        if rec.get("raw") and card.get("found"):
            if card.get("title") and tk.get("title_source") not in ("user",):
                tk["title"], tk["title_source"] = card["title"], "jira"
            if card.get("summary") and (not tk.get("problem") or tk.get("problem_source") == "jira"):
                tk["problem"], tk["problem_source"] = card["summary"], "jira"
            tk["jira"] = {k: card.get(k) for k in ("type", "status", "priority", "sprint", "parent")}
            tk["jira"]["fetched"] = rec.get("fetched_at")  # its status stays in jira.status; day close keeps status_inferred
            tk.pop("jira_missing", None)
            self.record_owner(tk, rec)
        elif card.get("found") is False and self.h.get("jira_auth_ok"):
            tk["jira_missing"] = rec.get("fetched_at")  # a look-alike key: reading works, but Jira has no such issue
        self.a.store.touch_ticket(t)

    def record_owner(self, tk, rec):
        """Ticket ownership from the card's assignee, compared with your confirmed Jira account (profile.Policy):
        you | other | unassigned, with a history of changes. Only when the card job asked for the assignee; the other
        person's identity is never kept."""
        from . import profile
        profile.owner_from_card(profile.Policy(self.cfg), tk, rec)

    # ------------------------------------------------------------------ release tracking (Jira)
    def release_projects(self):
        """Jira projects whose versions catalog release tracking needs: those of tickets with a fix version (cards and
        the scope search)."""
        from . import release
        out = set()
        for v in ((common.read_json(release.scope_path(), {}) or {}).get("issues") or {}).values():
            for x in v.get("versions") or []:
                out.add(x.get("project"))
        jdir = common.hp("data", "jira")
        for fn in sorted(os.listdir(jdir)) if os.path.isdir(jdir) else []:
            if fn.endswith(".json") and not fn.startswith("_"):
                for x in release.jira_facts(fn[:-5], self.cfg).get("versions") or []:
                    out.add(x.get("project"))
        return sorted(p for p in out if p)

    def release_jobs(self, st, limit=2):
        """At most `limit` read-only Jira jobs: the scope search when it's due (releases.jira.scope_refresh_hours),
        then versions catalogs older than releases.jira.versions_refresh_hours. -> jobs run."""
        from . import release
        j = release.settings(self.cfg)["jira"]
        now = common.now()
        n = 0
        sc = common.read_json(release.scope_path(), {}) or {}
        last = common.parse_ts(max(sc.get("failed_at") or "", sc.get("fetched_at") or "") or None)
        every = float(j["scope_refresh_hours"]) * 3600
        cyc = sc.get("cycle") if isinstance(sc.get("cycle"), dict) else {}
        if cyc and not cyc.get("done") and not sc.get("error"):
            every = min(every, release.SCOPE_RESUME_S)  # an unfinished pass: its next pages come soon, not in 12 h
        if release.scope_query(self.cfg)[0] and (not last or (now - last).total_seconds() >= every):
            try:
                mcpjobs.jira_release_scope(self.cfg, self.a.health)
                n += 1
            except mcpjobs.JobError as ex:
                self._skipped("jira", ex)
                return n
        every = float(j.get("versions_refresh_hours") or 24) * 3600
        for p in self.release_projects():
            if n >= limit or n and self.give_way():
                break
            cat = release.catalog(p)
            t = common.parse_ts(max(cat.get("failed_at") or "", cat.get("fetched_at") or "") or None)
            if t and (now - t).total_seconds() < every:
                continue
            try:
                mcpjobs.jira_versions(p, self.cfg, self.a.health)
                n += 1
            except mcpjobs.JobError as ex:
                self._skipped("jira", ex)
                break
        st["release_jobs_at"] = common.now_iso()
        return n

    # ------------------------------------------------------------------ database-MCP schema cards
    def flow_tables(self, tk):
        """Schema-qualified tables of the ticket's DB flow (consolidated view first), catalogs excluded."""
        view = ((tk.get("dbflow_view") or {}).get("data_flow")) or []
        tables = {e.get("table") for e in view if isinstance(e, dict) and e.get("table")}
        if tables:
            return {t for t in tables if _real_table(t)}
        for e in (tk.get("data_flow") or {}).values():
            if e.get("table"):
                tables.add(e["table"])
        for q in (tk.get("queries") or {}).values():
            for x in q.get("tables") or []:
                tables.add(x)
        return {t for t in tables if _real_table(t)}

    def cached(self, table):
        conn = mcpjobs.database_conn(self.cfg, "qa", table)
        rec = common.read_json(common.hp("data", "db-schema", mcpjobs._safe(conn), mcpjobs._safe(table) + ".json"), {}) or {}
        cut = (common.now() - _dt.timedelta(days=7)).isoformat()
        w = (rec.get("sources") or {}).get("writers")  # a writers query that failed is asked again on the next run
        if isinstance(w, dict) and w.get("fetched_at", "") < cut and not str(w.get("error") or "").startswith("not supported"):
            return None
        return rec if rec.get("fetched_at", "") >= cut else None

    def schema_cards(self, today, tables=None):
        if tables is None:
            want = []
            for t in sorted(self.a.store.day(today).get("tickets") or {}):
                for tb in sorted(self.flow_tables(self.a.store.ticket(t))):
                    if tb not in want and not self.cached(tb):
                        want.append(tb)
            tables = want
        if not tables:
            return 0
        try:
            mcpjobs.schema_cards(tables[:10], self.cfg, self.a.health)
        except mcpjobs.JobError as ex:
            self._skipped("database", ex)
            return 0
        for t in self.a.store.day(today).get("tickets") or {}:
            self.a.store.touch_ticket(t)
        return 1

    # ------------------------------------------------------------------ QA trace
    def start_ids(self, t):
        """Real ids used in the ticket's QA requests and queries (local files keep QA values literally)."""
        txt = []
        for rel in ("requests.md", "queries.md"):
            txt.append(common.read_text(common.hp("tickets", t, rel))[:6000])
        bdir = common.hp("bruno", t)
        for fn in sorted(os.listdir(bdir)) if os.path.isdir(bdir) else []:
            if fn.endswith(".bru"):
                txt.append(common.read_text(os.path.join(bdir, fn))[:3000])
        blob = "\n".join(txt)
        ids = []
        for m in re.finditer(r"(?i)\b([a-z_]*id|email|username)\b[\"'\s:=]+\"?([\w.@+-]{3,64})", blob):
            v = m.group(2)
            if v.startswith("{{") or v.lower() in ("null", "true", "false") or "*" in v:
                continue
            # data values only: numbers, emails, UUIDs, codes with digits - not query anchors or column names
            if v.startswith("q-") or not (re.fullmatch(r"\d{3,}", v) or "@" in v or re.fullmatch(r"[0-9a-f-]{32,36}", v)
                                          or (re.search(r"\d", v) and re.search(r"[A-Za-z]", v) and "_" not in v
                                              and "." not in v)):
                continue
            pair = "%s=%s" % (m.group(1), v)
            if pair not in ids:
                ids.append(pair)
        for m in re.finditer(r"/(\d{3,12})(?=[/?\s\"']|$)", blob):
            pair = "path_id=%s" % m.group(1)
            if pair not in ids:
                ids.append(pair)
        return ids[:12]

    def qa_traces(self, today, tickets=None, force=False):
        st = self.a.state.setdefault("kbjobs", {}).setdefault("traced", {})
        n = 0
        cands = tickets or sorted(self.a.store.day(today).get("tickets") or {})
        for t in cands:
            tk = self.a.store.ticket(t)
            view = tk.get("dbflow_view") or {}
            sig = common.stable_id(json.dumps(view.get("tables") or sorted(self.flow_tables(tk)), sort_keys=True))
            if not force and (st.get(t, {}).get("day") == today or st.get(t, {}).get("sig") == sig):
                continue
            if not force and not self._idle(t):
                continue
            ids = self.start_ids(t)
            tables = self.flow_tables(tk)
            if not ids or not tables:
                continue
            flow = {tb: sorted({c.get("column") for e in (tk.get("data_flow") or {}).values() if e.get("table") == tb
                                for c in (e.get("columns_written") or []) + [{"column": x} for x in e.get("columns_read") or []]
                                if c.get("column")}) for tb in sorted(tables)}
            before = (common.read_json(common.hp("data", "qa-trace", t + ".before.json"), {}) or {}).get("values")
            try:
                mcpjobs.qa_trace(t, ids, flow, self.cfg, self.a.health, before=before)
            except mcpjobs.JobError as ex:
                self._skipped("database", ex)
                break
            st[t] = {"day": today, "sig": sig}
            self.a.store.touch_ticket(t)
            n += 1
            break  # one trace per tick
        return n

    def _idle(self, t, minutes=20):
        last = None
        for s in (self.a.state.get("sessions") or {}).values():
            if t in (s.get("tickets") or []) or t == s.get("ticket"):
                ts = common.parse_ts(s.get("last_event"))
                last = max(last, ts) if last and ts else (ts or last)
        return not last or (common.now() - last).total_seconds() > minutes * 60

    # ------------------------------------------------------------------ link map
    def link_map(self, today):
        cat = self.a.store.catalog()
        rels = list((cat.get("db_relations") or {}).values())
        cands = [(r["from"], r["to"], "code/queries") for r in rels if r.get("from") and r.get("to")]
        tables = set()
        for t in self.a.store.all_ticket_ids():
            tables |= self.flow_tables(self.a.store.ticket(t))
        cols = {}
        for p in self._schema_files():
            rec = common.read_json(p, {}) or {}
            tbl = rec.get("table") or ""
            for c in rec.get("describe") if isinstance(rec.get("describe"), list) else []:
                ref = c.get("references") if isinstance(c, dict) else None
                if ref and tbl.count(".") >= 1:
                    ref = ref if ref.count(".") >= 2 else "%s.%s" % (tbl.rsplit(".", 1)[0].rsplit(".", 1)[0], ref)
                    cands.insert(0, ("%s.%s" % (tbl, c.get("name")), ref, "foreign key"))
            for c in _columns(rec.get("describe")):
                cols.setdefault(c.lower(), set()).add(rec.get("table"))
        for c, tbs in cols.items():
            if c.endswith("_id") and len(tbs) > 1:
                base = c[:-3]
                owner = [x for x in tbs if x.lower().split(".")[-1].rstrip("s") == base]
                for o in owner:
                    for x in tbs - {o}:
                        cands.append(("%s.%s" % (x, c), "%s.id" % o, "matching column name"))
        if not cands:
            return False
        try:
            mcpjobs.link_map(cands[:12], tables, self.cfg, self.a.health)
        except mcpjobs.JobError as ex:
            self._skipped("database", ex)
            return False
        return True

    def _schema_files(self):
        root = common.hp("data", "db-schema")
        for dp, _, fns in os.walk(root):
            for fn in fns:
                if fn.endswith(".json") and not fn.startswith("_"):
                    yield os.path.join(dp, fn)

    # ------------------------------------------------------------------ QA values for the public pass
    def qa_values(self):
        vals = set()
        for p in [os.path.join(common.hp("data", "qa-trace"), f) for f in os.listdir(common.hp("data", "qa-trace"))] \
                if os.path.isdir(common.hp("data", "qa-trace")) else []:
            rec = common.read_json(p, {}) or {}
            for s in (rec.get("trace") or {}).get("steps") or []:
                for m in re.finditer(r"=\s*'?([\w.@+-]{4,64})", (s.get("key") or "") + " " + (s.get("values") or "")):
                    v = m.group(1)
                    if not re.fullmatch(r"(?i)true|false|null|none|active|inactive|approved", v):
                        vals.add(v)
            for kv in rec.get("start_ids") or []:
                v = kv.split("=", 1)[-1]
                if len(v) >= 4:
                    vals.add(v)
        common.write_json(common.wl("cache", "qa_values.json"), sorted(vals))

    # ------------------------------------------------------------------ backup
    def backup(self, today, st):
        dest = ((self.cfg.get("storage") or {}).get("local_backup_dir") or "").strip()
        if not dest or st.get("backup_day") == today or common.now().hour < 21:
            return
        try:
            paths.makedirs(dest)
            path = os.path.join(dest, "worklog-kb-%s.zip" % today)
            h = common.home()
            with paths.zip_writer(path + ".tmp") as z:
                for dp, dns, fns in os.walk(h):
                    rel = os.path.relpath(dp, h).replace("\\", "/")
                    # Chitragupta's own working folders are skipped by their place in the data home, so a ticket's
                    # artifact folder that happens to be called "logs" or "raw" is still backed up
                    dns[:] = [d for d in dns if d not in (".git", "__pycache__")
                              and _rel(rel, d) not in BACKUP_SKIP_DIRS]
                    for fn in fns:
                        if fn == ".env" or _rel(rel, fn) in BACKUP_SKIP_FILES:
                            continue  # credentials and signing keys never leave their file
                        z.write(os.path.join(dp, fn), os.path.join(rel, fn))
            paths.replace(path + ".tmp", path)
            zips = sorted(f for f in os.listdir(dest) if f.startswith("worklog-kb-") and f.endswith(".zip"))
            for f in zips[:-7]:
                paths.delete(os.path.join(dest, f))
            st["backup_day"] = today
        except Exception:
            common.log("agent", "backup failed: " + traceback.format_exc())


# --------------------------------------------------------------------------- rendering helpers

def _real_table(t):
    t = (t or "").strip()
    return bool(re.fullmatch(r"[\w\[\]\".]+", t)) and "." in t and not re.match(r"(?i)(information_schema|pg_|sys)\.", t)


def _columns(desc):
    """Column names from a describe_table result of unknown shape."""
    out = []
    if isinstance(desc, dict):
        for k in ("columns", "fields", "Columns"):
            if isinstance(desc.get(k), list):
                desc = desc[k]
                break
    if isinstance(desc, list):
        for c in desc:
            if isinstance(c, dict):
                n = c.get("name") or c.get("column_name") or c.get("COLUMN_NAME") or c.get("column")
                if n:
                    out.append(str(n))
    elif isinstance(desc, str):
        out = re.findall(r"(?m)^\s*\|?\s*([A-Za-z_][\w]*)\s*\|", desc)
    return out


def _mid(s):
    return re.sub(r"[^A-Za-z0-9_]", "_", s)[:40]


def database_label(cfg=None):
    """How rendered headings name the database MCP (mcp.database.label)."""
    cfg = cfg if cfg is not None else common.load_config()
    return (((cfg.get("mcp") or {}).get("database") or {}).get("label")) or "database MCP"


def dbflow_qa_section(t, cfg=None):
    """'Worked example (QA)' with actual values (local file; secrets-only masking) + schema facts filling Unknowns."""
    L = []
    rec = common.read_json(common.hp("data", "qa-trace", t + ".json"), {}) or {}
    tr = rec.get("trace") or {}
    if tr.get("steps"):
        L += ["## Worked example (QA)", "",
              "_Traced on %s (%s, connection `%s`) from the ids used in this ticket's requests: %s._" % (
                  rec.get("fetched_at", "")[:10], rec.get("env", "qa").upper(), rec.get("connection"),
                  ", ".join("`%s`" % x for x in rec.get("start_ids") or [])), ""]
        if (rec.get("start") or {}).get("how"):
            L += ["_Start: `%s`, %s._" % ((rec.get("start") or {}).get("table"), rec["start"]["how"]), ""]
        if rec.get("declined"):
            L += ["_Declined: %s._" % "; ".join(str(x) for x in rec["declined"]), ""]
        if tr.get("summary"):
            L += [tr["summary"], ""]
        L += ["| Step | Table | Found by | Values | Note |", "|---|---|---|---|---|"]
        for i, s in enumerate(tr["steps"], 1):
            L.append("| %d | `%s` | %s | %s | %s |" % (i, s.get("table"), _c(s.get("key")), _c(s.get("values")), _c(s.get("note"))))
        L.append("")
        if tr.get("changes"):
            L += ["**What changed** (before → after the replay)", ""]
            L += ["- `%s.%s`: %s → %s%s" % (c.get("table"), c.get("column"), c.get("before"), c.get("after"),
                                             "" if c.get("validated") else " (model summary, unvalidated)")
                  for c in tr["changes"]]
            L.append("")
        L += ["```mermaid", "flowchart LR"]
        prev = None
        for i, s in enumerate(tr["steps"], 1):
            nid = "s%d" % i
            L.append('  %s["%s<br/>%s"]' % (nid, _m(s.get("table")), _m(s.get("key"))))
            if prev:
                L.append("  %s --> %s" % (prev, nid))
            prev = nid
        L += ["```", ""]
    cards = []
    conn = None
    for p in KBJobs._schema_files(None):
        r = common.read_json(p, {}) or {}
        cards.append(r)
        conn = conn or r.get("connection")
    tk_tables = set()
    tkj = common.read_json(common.hp("data", "tickets", t + ".json"), {}) or {}
    for e in (tkj.get("data_flow") or {}).values():
        if e.get("table"):
            tk_tables.add(e["table"].lower().split(".")[-1])
    facts = []
    for r in cards:
        if (r.get("table") or "").lower().split(".")[-1] not in tk_tables:
            continue
        card = r.get("card") or {}
        for tg in card.get("triggers") or []:
            facts.append("- `%s`: trigger `%s` (%s) sets %s" % (r["table"], tg.get("name"), tg.get("event"),
                                                               ", ".join("`%s`" % c for c in tg.get("sets_columns") or []) or "—"))
        # writers: routines that write the table (older cards also listed ones that only name it, with no writes)
        writers = [w for w in card.get("writers") or [] if w.get("writes") or w.get("ops")]
        for w in writers:
            facts.append("- `%s`: %s `%s` writes %s%s" % (
                r["table"], w.get("kind"), w.get("name"),
                ", ".join("`%s`" % c for c in w.get("writes") or []) or "rows (%s)" % ", ".join(w.get("ops") or []),
                " (not returned since %s)" % w["missing_since"][:10] if w.get("missing_since") else ""))
        checked = ((r.get("sources") or {}).get("writers") or {}).get("fetched_at", True)  # older cards: no sources
        if card.get("found") and not card.get("triggers") and not writers and checked:
            readers = [w.get("name") for w in (card.get("references") or []) + (card.get("writers") or [])]
            facts.append("- `%s`: no database trigger, procedure or function writes it, so its column changes come from "
                         "application code%s" % (r["table"], (" (read by %s)" % ", ".join("`%s`" % x for x in readers[:5]))
                                                 if readers else ""))
    if facts:
        L += ["## Schema facts (%s, %s)" % (database_label(cfg), conn or "qa"), "",
              "_Read from the database catalog; these answer Unknowns above where they name the same columns._", ""] + facts + [""]
    return "\n".join(L)


def dbmap_section():
    rec = common.read_json(common.hp("data", "db-schema", "_linkmap.json"), {}) or {}
    res = rec.get("result") or {}
    if not res:
        return ""
    L = ["## Databases, schemas and tables (QA, %s)" % rec.get("fetched_at", "")[:10], ""]
    hier = res.get("hierarchy") or []
    for hrow in hier:
        L.append("- **%s** · `%s`: %s" % (hrow.get("database") or "(connection not mapped)", hrow.get("schema"),
                                         ", ".join("`%s`" % x for x in hrow.get("tables") or [])))
    L += ["", "```mermaid", "flowchart TB"]
    for i, hrow in enumerate(hier):
        L.append('  db%d["%s"] --> sc%d["%s"]' % (i, _m(hrow.get("database")), i, _m(hrow.get("schema"))))
    L += ["```", "", "## Sampled links", "", "Observed in a QA sample: a sample supports only the sampled "
          "relationship, never a declared constraint.", "",
          "| From | To | Match | Sample | Evidence |", "|---|---|---|---|---|"]
    from . import dbmodel
    for ln in res.get("links") or []:
        s, m = int(ln.get("sampled") or 0), int(ln.get("matched") or 0)
        status = dbmodel.sample_label(s, m, rec.get("env") or "qa", rec.get("fetched_at"))
        ln["status"] = dbmodel.sample_status(s, m)[0].replace("_", " ")
        L.append("| `%s` | `%s` | %d/%d | %s | %s |" % (ln.get("from"), ln.get("to"), m, s, status, _c(ln.get("evidence"))))
    L.append("")
    by = {}
    for ln in res.get("links") or []:
        sch = ".".join(ln["from"].split(".")[:-2]) or "default"
        by.setdefault(sch, []).append(ln)
    for sch, lns in sorted(by.items()):
        L += ["### %s" % sch, "```mermaid", "erDiagram"]
        for ln in lns:
            a, b = ln["from"].rsplit(".", 1)[0], ln["to"].rsplit(".", 1)[0]
            L.append('  %s }o--|| %s : "%s %s"' % (_mid(a), _mid(b), _m(ln["from"].rsplit(".", 1)[-1]), ln.get("status")))
        L += ["```", ""]
    return "\n".join(L)


def _c(s):
    return str(s or "").replace("|", "\\|").replace("\n", " ")[:300]


def _m(s):
    return re.sub(r"[\"<>{}\[\]]", "", str(s or ""))[:60]
