"""Jira-aware worklog attribution (stdlib unittest, synthetic data only: ABC-…, acme.test).

The Jira evidence (data/jira/_worklog/tickets.json, what the background `jira-worklog-tickets` job writes) and the
Git-host evidence (data/activity/<repo>.json, the activity step's author-filtered PR ledger) are fixtures; no MCP
server, Git host, Slack or model is called. One fixed workday, measured non-overlapping intervals.
"""
import datetime as dt
import json
import os
import unittest

from tests.support import Isolated, write_config

D = "2026-11-04"  # a Wednesday
REPO = "C:/work/shop-api"
WT2 = "C:/work/shop-api-wt2"  # a second worktree of the same repository
A, B, C, DD = "ABC-1001", "ABC-1002", "ABC-1003", "ABC-1004"
ME = "jira-me"
GH_ME = {"provider": "github", "instance": "github.com", "id": "101", "login": "me-dev"}


def at(day, hh, mm):
    return dt.datetime.combine(dt.date.fromisoformat(day), dt.time(hh, mm)).astimezone()


def iso(day, hh, mm):
    return at(day, hh, mm).isoformat(timespec="seconds")


def jira_record(cfg, rec):
    """The record one complete background read leaves today (jiraevidence, version 2) from the short form the tests
    write: {"read_at", "issues": {KEY: {"status", "assignee_me", "history" (its changelog was read), "history_at",
    "status_history", "assignee_history", "created"}}}. The tickets exist since a month before unless `created` says."""
    from chitragupta import jiraevidence as J, profile, worklogattr as W
    pol, sc, s = profile.Policy(cfg), J.scope(cfg), W.settings(cfg)
    read = rec["read_at"]

    def kinds(name, sid):
        return W.status_kind(name, sid, s)
    out = {}
    for k, r in rec["issues"].items():
        mine = r.get("assignee_me")
        sts = [dict({"from_id": "", "to_id": ""}, **h) for h in r.get("status_history") or []]
        own = [dict(h) for h in r.get("assignee_history") or []]
        through = r.get("history_at") or (read if r.get("history") else None)
        owner = {"id": {True: sorted(sc["ids"])[0] if sc["ids"] else None, False: "jira-other"}.get(mine),
                 "state": "unknown" if mine is None else "assigned", "mine": mine}
        was = {"id": own[-1]["to_id"], "state": "assigned" if own[-1]["to_id"] else "unassigned",
               "mine": own[-1]["to_id"] in sc["ids"]} if own else owner
        st = {"name": r["status"], "id": r.get("status_id") or ""}
        ev = {"issue_id": k.split("-")[1], "scope_key": sc["scope_key"], "source_key": sc["source_key"],
              "first_observed_at": read, "observed_at": read, "status": st, "owner": owner,
              "created_at": r.get("created") or "2026-10-01T09:00:00+00:00", "created_state": "verified",
              "last_verified_at": through, "verified_from": "changelog" if through else None,
              "verified_status": st if through else None, "verified_owner": was if through else None,
              "status_history": sts, "assignee_history": own,
              "history_state": ("verified" if sts or own else "verified_empty") if r.get("history") else "omitted",
              "history_reason": None if r.get("history") else "omitted", "history_checked_at": read}
        out[k] = J.legacy_issue(ev, read, bool(mine) and kinds(r["status"], "") != "other", kinds)
    keys = sorted(out)
    return {"v": J.V, "scope_key": sc["scope_key"], "source_key": sc["source_key"], "binding": pol.jira_binding(),
            "statuses": {"dev": s["dev_statuses"], "completed": s["completed_statuses"]}, "read_at": read,
            "last_attempt_at": read, "last_complete_at": read, "error": rec.get("error"), "selected_keys": keys,
            "coverage": J.coverage("complete", read, proof="total", rows=len(out), total=len(out), limit=50),
            "histories": {"requested": keys, "verified": [k for k in keys if out[k]["history"]], "missing": [],
                          "deferred": []}, "issues": out, "retained": {}}


class Base(Isolated, unittest.TestCase):
    PR_POLICY = "completed_only"  # the rule this suite was written for; the strict one: tests/test_a07_eligibility.py

    def setUp(self):
        self.isolate()
        write_config(self.home, {
            "ticket_prefixes": ["ABC"], "day_starts_at": "07:00",
            "capture_scope": {"include_paths": [], "exclude_paths": []},
            "mcp": {"daily_call_budget": 10, "jira": {"enabled": True, "worklog_post": True}},
            "profile": {"accounts": [{"provider": "jira", "instance": "acme.test", "id": ME}, GH_ME],
                        "jira_projects": ["ABC"]},
            "jira_worklog": {"attribution": {"pr_policy": self.PR_POLICY, "dev_statuses": ["In Development"],
                                             "completed_statuses": ["Development Completed"]}}})
        from chitragupta import common, extract
        self._now, self._call = common.now, extract.call_claude
        extract.call_claude = lambda *a, **k: ({"descriptions": []}, 0.0)
        self.clock(D, 19, 30)

    def tearDown(self):
        from chitragupta import common, extract
        common.now, extract.call_claude = self._now, self._call
        self.restore()

    # ------------------------------------------------------------------ fixtures
    def clock(self, day, hh, mm):
        from chitragupta import common
        t = at(day, hh, mm)
        common.now = lambda: t
        return t

    def turn(self, sid, hh, mm, minutes, branch, prompt="Keep going with the change.", repo=REPO, day=D):
        """One measured turn: a prompt at hh:mm and a tool event every 5 minutes; with the 5-minute reading tail the
        turn's interval is exactly `minutes` long (a multiple of 5)."""
        from chitragupta import common
        p = common.wl("raw", day, sid + ".jsonl")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        t0 = at(day, hh, mm)
        rows = [{"ts": t0.isoformat(), "event": "user-prompt", "session_id": sid, "branch": branch,
                 "repo_root": repo, "cwd": repo, "payload": {"prompt": prompt}}]
        for i in range(1, minutes // 5):
            rows.append({"ts": (t0 + dt.timedelta(minutes=5 * i)).isoformat(), "event": "post-tool",
                         "session_id": sid, "branch": branch, "repo_root": repo, "cwd": repo, "payload": {}})
        with open(p, "a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def jira(self, issues, read_at=None, error=None):
        """The background job's record: issues {KEY: (status, mine, [(hh, mm, from, to)])}."""
        self.put_jira({"read_at": read_at or iso(D, 19, 0), "error": error, "issues": {
            k: {"status": status, "assignee_me": mine, "history": True, "assignee_history": [],
                "status_history": [{"at": iso(D, h, m), "from": f, "to": t} for h, m, f, t in hist]}
            for k, (status, mine, hist) in issues.items()}})

    def put_jira(self, rec):
        """Write jira_record(rec); `self.jira_rec` keeps the short form, for a test that changes one ticket."""
        from chitragupta import common
        self.jira_rec = rec
        common.write_json(common.hp("data", "jira", "_worklog", "tickets.json"), jira_record(common.load_config(), rec))

    def prs(self, items, status="ok", fetched_at=None, repo="shop-api"):
        """The activity step's ledger: PRs authored by the confirmed account (`by`), as collect_prs keeps them."""
        from chitragupta import common, profile
        led = {"v": 1, "repo": {"id": "github:github.com/acme/" + repo, "path": REPO, "name": repo, "key": repo,
                                "provider": "github", "instance": "github.com"},
               "profile_sig": profile.signature(common.load_config()), "window_start": "2026-10-01",
               "commits": {"status": "ok", "items": {}},
               "prs": {"status": status, "fetched_at": fetched_at or iso(D, 19, 0), "account": "github:github.com:101",
                       "items": {str(p["number"]): dict({"state": "open", "title": "", "url": "", "by": [
                           "github", "github.com", "101"]}, **p) for p in items}}}
        common.write_json(common.hp("data", "activity", repo + "-0000aaaa.json"), led)

    def my_branch(self, ticket, branch, day=D):
        """A commit of yours recorded on `branch` for `ticket`: the branch is your verified working branch of it
        (a branch name alone doesn't verify it)."""
        from chitragupta.store import Store
        st = Store()
        sha = ("%040x" % abs(hash((ticket, branch))))[:40]
        st.ticket(ticket).setdefault("commits", {})[sha] = {"sha": sha, "short": sha[:7], "repo_name": "shop-api",
                                                             "date": iso(day, 9, 30), "ref": branch,
                                                             "subject": "Work on the change", "ticket": ticket}
        st.touch_ticket(ticket)
        st.save()

    def agent(self):
        from chitragupta import agent
        a = agent.Agent()
        a.health.setdefault("jira_worklog", {})["active_from"] = "2026-10-01"
        return a

    def build(self):
        return self.agent().jwl.build(D, facts=None, condense=False, delivery=False)

    def jira_minutes(self, res):
        out = {}
        for e in res.get("entries") or []:
            out[e["ticket"]] = out.get(e["ticket"], 0) + e["minutes"]
        return out

    def draft(self):
        from chitragupta import common, jirapost
        return jirapost.ensure(D, common.load_config(), rebuild=True)

    def draft_minutes(self, d):
        return {e["issue_key"]: e["minutes"] for e in d["entries"]}


class BranchSwitchRegression(Base):
    """The reported bug: inspecting a colleague's branch for ticket B while developing A put minutes on B."""

    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, [(9, 0, "To Do", "In Development")]),
                   B: ("In Development", False, [])})  # B is a colleague's ticket
        self.turn("s1", 10, 0, 50, "feature/ABC-1001-cache", "Start the cache expiry change for the order list.")
        self.turn("s1", 10, 50, 25, "feature/ABC-1002-evict", "Check out their branch and see how eviction is done there.")
        self.turn("s1", 11, 15, 15, "feature/ABC-1001-cache", "Back on my branch: apply the same approach here.")

    def test_inspection_time_goes_to_the_active_ticket(self):
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 90})
        self.assertNotIn(B, res["text"].split("\n\n")[0] + json.dumps([e.get("desc") for e in res["entries"]]))

    def test_the_draft_has_only_A_and_describes_the_investigation(self):
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {A: 90})
        comment = d["entries"][0]["comment"]
        self.assertIn("another branch", comment)
        self.assertNotIn(B, comment)
        self.assertNotIn("1002", comment)

    def test_the_observed_ticket_is_kept_apart_from_the_worklog_ticket(self):
        a = self.agent()
        evs = [e for e in a.day_events(D) if e.get("event") == "user-prompt"]
        self.assertEqual([e["_t"] for e in evs], [A, B, A])  # knowledge attribution is unchanged
        rows = a.jwl.attribution(D)["intervals"]
        self.assertEqual([(r["observed"], r["ticket"], r["state"]) for r in rows],
                         [(A, A, "allocated"), (B, A, "allocated"), (A, A, "allocated")])
        self.assertIn("was active while", rows[1]["reason"])


class TwoDevTickets(Base):
    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.my_branch(A, "feature/ABC-1001-cache")
        self.my_branch(C, "feature/ABC-1003-retry")

    def test_explicit_switch_starts_a_new_interval(self):
        self.turn("s1", 10, 0, 40, "feature/ABC-1001-cache", "Continue the order export work.")
        self.turn("s1", 10, 40, 20, "feature/ABC-1001-cache", "Switching to ABC-1003 now: start the retry change.")
        self.assertEqual(self.jira_minutes(self.build()), {A: 40, C: 20})
        self.assertEqual(self.draft_minutes(self.draft()), {A: 40, C: 20})

    def test_an_ambiguous_interval_stays_pending(self):
        self.turn("s1", 10, 0, 40, "main", "Continue the order export work.")
        self.turn("s1", 10, 40, 20, "main", "Switching to ABC-1003 now: start the retry change.")
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {C: 20})
        pend = [h for h in res["attribution"]["held"] if h["state"] == "pending"]
        self.assertEqual([h["minutes"] for h in pend], [40])
        self.assertIn("choose the active ticket", pend[0]["reason"])
        self.assertIn("Not in the Jira entries (40m): Needs you: 40m from 10:00 (choose the active ticket", res["text"])
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {C: 20})
        self.assertEqual([h["minutes"] for h in d["held"]], [40])

    def test_your_pick_settles_the_ambiguity(self):
        from chitragupta import common, timesheet as T
        self.turn("s1", 10, 0, 40, "main", "Continue the order export work.")
        self.turn("s1", 10, 40, 20, "main", "Switching to ABC-1003 now: start the retry change.")
        cal = {}
        T.apply_directive(cal, T.parse_directive("active: 2026-11-04 10:00 ABC-1001", D))
        common.write_json(common.hp("data", "calendar.json"), cal)
        self.assertEqual(self.jira_minutes(self.build()), {A: 40, C: 20})

    def test_pasted_text_never_switches(self):
        self.turn("s1", 10, 0, 40, "feature/ABC-1001-cache", "Continue the order export work.")
        self.turn("s1", 10, 40, 20, "feature/ABC-1001-cache",
                  "Does this matter for us?\n<pasted_content>ABC-1003 Retry the payment webhook\nStatus: In "
                  "Development</pasted_content>")
        a = self.agent()
        self.assertEqual([e["_t"] for e in a.day_events(D) if e.get("event") == "user-prompt"], [A, C])
        self.assertEqual(self.jira_minutes(self.build()), {A: 60})

    def test_a_restart_keeps_the_selection(self):
        self.turn("s1", 10, 0, 40, "feature/ABC-1001-cache", "Continue the order export work.")
        self.turn("s2", 11, 0, 30, "main", "Look at how the release branch handles this.")  # a new session
        self.assertEqual(self.jira_minutes(self.build()), {A: 70})

    def test_concurrent_worktrees_stay_independent(self):
        self.turn("s1", 10, 0, 30, "feature/ABC-1001-cache", "Continue the order export work.")
        self.turn("s2", 10, 30, 30, "feature/ABC-1003-retry", "Work on ABC-1003: the retry change.", repo=WT2)
        self.turn("s1", 11, 0, 30, "main", "Check how main does it.")  # the other worktree's switch doesn't reach here
        self.turn("s2", 11, 30, 30, "main", "And again on main here.", repo=WT2)
        self.assertEqual(self.jira_minutes(self.build()), {A: 60, C: 60})

    def test_overlapping_sessions_count_each_minute_once(self):
        self.turn("s1", 10, 0, 30, "feature/ABC-1001-cache", "Continue the order export work.")
        self.turn("s2", 10, 0, 30, "feature/ABC-1003-retry", "Work on ABC-1003: the retry change.", repo=WT2)
        self.assertEqual(self.jira_minutes(self.build()), {A: 15, C: 15})


class CompletedTicketNeedsYourPR(Base):
    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, []),
                   DD: ("Development Completed", True, [(9, 0, "In Development", "Development Completed")])})
        self.turn("s1", 10, 0, 60, "feature/ABC-1001-cache", "Work on the cache expiry.")
        self.turn("s2", 11, 0, 10, "feature/ABC-1004-export", "Prepare the PR for ABC-1004.")
        self.turn("s2", 11, 10, 10, "feature/ABC-1004-export", "Push it and open the PR.")

    def test_your_pr_that_day_counts_for_any_target(self):
        for target in ("release/2026.11", "main"):
            with self.subTest(target=target):
                self.prs([{"number": 7, "created_at": iso(D, 11, 18), "ticket": DD, "branch": "feature/ABC-1004-export",
                           "target": target}])
                res = self.build()
                self.assertEqual(self.jira_minutes(res), {A: 60, DD: 20})
                self.assertEqual(self.draft_minutes(self.draft()), {A: 60, DD: 20})
                rows = [r for r in res["attribution"]["intervals"] if r["ticket"] == DD]
                self.assertTrue(rows and all("PR #7" in r["reason"] for r in rows))

    def test_without_your_pr_that_day_the_time_stays_out(self):
        cases = {
            "a colleague's PR": [{"number": 8, "created_at": iso(D, 11, 18), "ticket": DD,
                                  "branch": "feature/ABC-1004-export", "target": "main", "by": []}],
            "your PR last week": [{"number": 5, "created_at": iso("2026-10-28", 15, 0), "ticket": DD,
                                   "branch": "feature/ABC-1004-export", "target": "main"}],
            "only the target names it": [{"number": 9, "created_at": iso(D, 11, 18), "ticket": None,
                                          "branch": "feature/cleanup", "target": "release/ABC-1004"}],
        }
        for name, items in cases.items():
            with self.subTest(name):
                self.prs(items)
                res = self.build()
                self.assertEqual(self.jira_minutes(res), {A: 60})
                held = [h for h in res["attribution"]["held"] if h.get("ticket") == DD]
                self.assertEqual(sum(h["minutes"] for h in held), 20)
                self.assertIn("waiting for authored PR evidence", held[0]["reason"])
                d = self.draft()
                self.assertEqual(self.draft_minutes(d), {A: 60})
                self.assertNotIn(DD, " ".join(e["comment"] for e in d["entries"]))

    def test_once_the_day_is_over_a_missing_pr_is_held(self):
        self.prs([], fetched_at=iso("2026-11-05", 9, 0))
        self.clock("2026-11-05", 9, 30)
        res = self.agent().jwl.build(D, facts=None, condense=False, delivery=False)
        held = [h for h in res["attribution"]["held"] if h.get("ticket") == DD]
        self.assertEqual([(h["state"], h["minutes"]) for h in held], [("held", 20)])
        self.assertEqual(self.jira_minutes(res), {A: 60})

    def test_provider_offline_keeps_it_pending(self):
        self.prs([], status="error")
        res = self.build()
        held = [h for h in res["attribution"]["held"] if h.get("ticket") == DD]
        self.assertEqual([h["state"] for h in held], ["pending"])


class StatusAtTheTimeOfTheWork(Base):
    def setUp(self):
        super().setUp()
        self.hist = [(9, 0, "To Do", "In Development"), (12, 0, "In Development", "Development Completed")]
        self.jira({DD: ("Development Completed", True, self.hist)})
        self.turn("s1", 10, 0, 35, "feature/ABC-1004-export", "Work on ABC-1004: the export.")
        self.turn("s1", 14, 0, 20, "feature/ABC-1004-export", "Continue the ABC-1004 cleanup.")

    def test_morning_development_time_stays_after_the_noon_move(self):
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {DD: 35})
        later = [h for h in res["attribution"]["held"] if h.get("ticket") == DD]
        self.assertEqual(sum(h["minutes"] for h in later), 20)

    def test_a_later_status_change_does_not_rewrite_history(self):
        first = self.draft()
        self.jira({DD: ("QA", True, self.hist + [(18, 0, "Development Completed", "QA")])}, read_at=iso(D, 19, 20))
        again = self.draft()
        self.assertEqual(self.draft_minutes(again), {DD: 35})
        self.assertEqual(again["hash"], first["hash"])


class EvidenceArrivesLater(Base):
    def setUp(self):
        super().setUp()
        self.turn("s1", 10, 0, 50, "feature/ABC-1001-cache", "Start the cache expiry change for the order list.")
        self.turn("s1", 10, 50, 25, "feature/ABC-1002-evict", "Check out their branch and see how eviction is done there.")
        self.turn("s1", 11, 15, 15, "feature/ABC-1001-cache", "Back on my branch: apply the same approach here.")

    def test_offline_then_settled_once_and_old_hash_refused(self):
        from chitragupta import common, jirapost
        res = self.build()  # Jira never read: everything pending, visible locally, nothing in an entry
        self.assertEqual(res["entries"], [])
        self.assertEqual(sum(h["minutes"] for h in res["attribution"]["held"]), 90)
        self.assertTrue(all(h["state"] == "pending" for h in res["attribution"]["held"]))
        self.assertIn("No time is ready for a Jira entry yet.", res["text"])
        cfg = common.load_config()
        d0 = jirapost.ensure(D, cfg)
        self.assertEqual(d0["entries"], [])
        self.assertIn("not in Jira (pending)", jirapost.table([d0], cfg))
        self.jira({A: ("In Development", True, []), B: ("In Development", False, [])})
        d1 = jirapost.ensure(D, cfg)
        d2 = jirapost.ensure(D, cfg)
        self.assertEqual(self.draft_minutes(d1), {A: 90})
        self.assertEqual(d1["hash"], d2["hash"])
        self.assertEqual(jirapost.load(D)["hash"], d1["hash"])
        self.assertNotEqual(d1["hash"], d0["hash"])
        self.assertEqual(d1.get("held"), [])
        r = jirapost.post({"from": D, "to": None, "hash": d0["hash"]}, gate=lambda a: (None, None))
        self.assertFalse(r["ok"])
        self.assertIn("changed since you reviewed it", r["error"])

    def test_a_composed_sheet_or_saved_draft_cannot_bypass_the_rules(self):
        from chitragupta import common, jirapost
        self.jira({A: ("In Development", True, []), B: ("In Development", False, [])})
        old_rows = [{"ticket": A, "minutes": 360, "start_hhmm": "10:30", "desc": "Worked on the cache."},
                    {"ticket": B, "minutes": 120, "start_hhmm": "16:30", "desc": "Reviewed the eviction code."}]
        common.write_json(common.hp("data", "timesheets", D + ".json"), {"day": D, "status": "sent", "entries": old_rows})
        jirapost.save(jirapost.build(D, common.load_config(), rows=[
            {"ticket": r["ticket"], "minutes": r["minutes"], "start": r["start_hhmm"], "desc": r["desc"]}
            for r in old_rows], source="evening message"))
        stale = jirapost.edit(D, A, common.load_config(), comment="Changed the cache expiry for the order list.")
        d = jirapost.ensure(D, common.load_config())
        self.assertEqual(self.draft_minutes(d), {A: 90})
        self.assertEqual(d["entries"][0]["comment"], "Changed the cache expiry for the order list.")  # your edit stays
        self.assertNotEqual(d["hash"], stale["hash"])

    def test_a_posted_entry_is_left_intact(self):
        from chitragupta import common, jirapost
        self.jira({A: ("In Development", True, []), B: ("In Development", False, [])})
        posted = jirapost.save(jirapost.build(D, common.load_config(), rows=[
            {"ticket": A, "minutes": 60, "start": "10:00", "desc": "Changed the cache expiry."}], source="given"))
        jirapost._ledger_put(posted["entries"][0]["hash"], {"day": D, "issue_key": A, "status": "posted",
                                                            "worklog_id": "10001"})
        d = jirapost.ensure(D, common.load_config())
        self.assertEqual(d["entries"][0], posted["entries"][0])
        # the 30m measured beyond it is a follow-up entry of its own (KEY#2), never a change to the posted one
        self.assertEqual([(jirapost.entry_id(e), e["minutes"]) for e in d["entries"][1:]], [(A + "#2", 30)])


class SurfacesAgree(Base):
    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, [(9, 0, "To Do", "In Development")]),
                   B: ("In Development", False, [])})
        self.turn("s1", 10, 0, 50, "feature/ABC-1001-cache", "Start the cache expiry change for the order list.")
        self.turn("s1", 10, 50, 25, "feature/ABC-1002-evict", "Check out their branch and see how eviction is done there.")
        self.turn("s1", 11, 15, 15, "feature/ABC-1001-cache", "Back on my branch: apply the same approach here.")

    def test_preview_evening_and_draft_agree_and_repeat(self):
        from chitragupta import jiraworklog, mcpjobs
        real = mcpjobs.jira_evening
        mcpjobs.jira_evening = lambda day, tickets, cfg, health: {"comments": [], "worklogs": [], "status_changes": []}
        self.addCleanup(setattr, mcpjobs, "jira_evening", real)
        pv = jiraworklog.preview(D)
        self.assertEqual([(e["ticket"], e["minutes"]) for e in pv["entries"]], [(A, 90)])
        self.assertTrue(pv["measured"])
        sh = self.agent().jwl.run_day(D, "first", send=False)
        self.assertEqual([(e["ticket"], e["minutes"]) for e in sh["entries"]], [(A, 90)])
        d1, d2 = self.draft(), self.draft()
        self.assertEqual(self.draft_minutes(d1), {A: 90})
        self.assertEqual(d1["hash"], d2["hash"])
        self.assertEqual(jiraworklog.preview(D)["text"], pv["text"])

    def test_attribution_off_keeps_the_earlier_behaviour(self):
        from chitragupta import common
        cfg = common.read_json(common.wl("config.json"))
        cfg["jira_worklog"]["attribution"]["enabled"] = False
        common.write_json(common.wl("config.json"), cfg)
        res = self.build()
        self.assertEqual(sum(e["minutes"] for e in res["entries"]), 480)  # stretched to the day, as before
        self.assertIn(B, self.jira_minutes(res))


class TheBackgroundRead(Base):
    """mcpjobs.jira_worklog_tickets against a fake job run (no claude, no MCP server)."""

    def test_the_read_records_status_assignee_and_history(self):
        from chitragupta import common, mcpjobs, worklogattr
        seen = {}

        def fake_run(job, servers, reads, writes, task, schema, cfg, health, **kw):
            seen.update(job=job, task=task, reads=reads)
            search = {"total": 2, "issues": [
                {"id": "1", "key": A, "fields": {"status": {"name": "In Development", "id": "3"},
                                                 "assignee": {"accountId": ME}}},
                {"id": "2", "key": B, "fields": {"status": {"name": "In Development", "id": "3"},
                                                 "assignee": {"accountId": "someone-else"}}}]}
            changes = [{"issue_id": "1", "changelogs": [{"created": iso(D, 9, 0), "items": [
                {"field": "status", "from_string": "To Do", "to_string": "In Development", "from_id": "1",
                 "to_id": "3"}]}]}]
            jql = json.JSONDecoder().raw_decode(task[task.index("jql=") + 4:])[0]  # the calls the task asks for
            return {"calls": [{"name": reads[0], "input": {"jql": jql, "fields": "status,assignee,created", "limit": 50},
                               "result": json.dumps(search)},
                              {"name": reads[1], "input": {"issue_ids_or_keys": "%s,%s" % (A, B),
                                                           "fields": "assignee,status"},
                               "result": json.dumps(changes)}]}
        real = mcpjobs.run
        mcpjobs.run = fake_run
        try:
            rec = mcpjobs.jira_worklog_tickets(common.load_config(), {}, [A, B])
        finally:
            mcpjobs.run = real
        self.assertEqual(seen["job"], "jira-worklog-tickets")
        self.assertIn('assignee in (\\"%s\\")' % ME, seen["task"])
        self.assertIn('status in (\\"in development\\", \\"development completed\\")', seen["task"])
        self.assertIn("project in (ABC)", seen["task"])
        self.assertIn("OR key in (ABC-1001, ABC-1002)", seen["task"])
        self.assertNotIn("statusCategory", seen["task"])
        self.assertEqual(sorted(t.rsplit("__", 1)[1] for t in seen["reads"]), ["jira_batch_get_changelogs", "jira_search"])
        self.assertIs(rec["issues"][A]["assignee_me"], True)
        self.assertIs(rec["issues"][B]["assignee_me"], False)
        self.assertEqual(rec["issues"][A]["status_history"][0]["from"], "To Do")
        ev = worklogattr.Evidence(common.load_config())
        self.assertEqual(ev.state(A, at(D, 10, 0), at(D, 10, 30))[0], "dev")
        self.assertEqual(ev.state(A, at(D, 8, 0), at(D, 8, 30))[0], "other")
        self.assertEqual(ev.state(B, at(D, 10, 0), at(D, 10, 30))[0], "not-mine")


if __name__ == "__main__":
    unittest.main()
