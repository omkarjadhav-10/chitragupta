"""The right ticket for each turn, from capture to ingest: long pastes, /cg: commands, own-words continuations, the
continuation window, turns crossing the work-day boundary, rebases and bisects, branch-name look-alikes, the
knowledge pipeline's ticket and day totals.

Synthetic data only (tickets ABC-…, repo `shop`).
"""
import datetime as dt
import json
import os
import time
import unittest

from tests.support import rd, run_hook
from tests.test_attribution import AttrCase, D, at, ev

LOG = "\n".join("2026-10-14 10:%02d:%02d ERROR shop.export OrderExport failed at row %d: rounding mismatch 0.%02d"
                % (i // 60 % 60, i % 60, i, i % 100) for i in range(80))
ASK = "The order export above fails in QA. Work on ABC-1001 and fix the rounding."


def long_prompt():
    p = "<pasted_content>\n" + LOG + "\n</pasted_content>\n" + ASK
    assert len(p) > 6000
    return p


def att(evs, prefixes=("ABC",)):
    from chitragupta import agent
    return agent.attribute([dict(e) for e in evs], list(prefixes))


def seen(out):
    return [(e["ts"][11:16], e["event"], e["_t"], e["_src"]) for e in out]


class LongPasteTests(AttrCase):
    """capture#1: the ticket and intent typed after a long paste survive the stored prompt's limit."""

    def hook_rows(self, sid):
        from chitragupta import common
        return [json.loads(x) for x in rd(common.wl("raw", common.workday(common.now(), common.load_config()),
                                                    sid + ".jsonl")).splitlines()]

    def test_truncate_prompt_keeps_head_and_tail(self):
        from chitragupta import agent, common
        full = long_prompt()
        cut = common.truncate_prompt(full, 4000)
        self.assertLessEqual(len(cut), 4000)
        self.assertTrue(cut.startswith(full[:2000]))
        self.assertTrue(cut.endswith(ASK))
        self.assertTrue(common.prompt_cut(cut))
        self.assertFalse(common.prompt_cut(ASK))
        self.assertEqual(common.truncate_prompt(ASK, 4000), ASK)
        self.assertTrue(common.prompt_cut(common.truncate(full, 4000)))  # rows cut the old way
        # a hook copy cut the new way and a transcript copy cut the old way are still the same turn
        a = ev("user-prompt", 10, 0, prompt=cut)
        b = ev("user-prompt", 10, 1, prompt=common.truncate(full, 4000), source="transcript")
        self.assertEqual(len(agent.dedupe_recovered([a, b])), 1)
        self.assertEqual(len(agent.dedupe_recovered([dict(a, source="transcript"), dict(b, source="hook")])), 1)

    def test_tail_starts_on_a_word_boundary(self):
        from chitragupta import common
        full = "x" * 3000 + " " + "secretpart" * 200 + " the end"
        cut = common.truncate_prompt(full, 1000)
        self.assertEqual(cut.split(common.PROMPT_CUT, 1)[1], "the end")  # never the second half of a token
        one = common.truncate_prompt("y" * 3000, 1000)  # one long token: its head only
        self.assertTrue(one.endswith(common.PROMPT_CUT) and set(one[:-len(common.PROMPT_CUT)]) == {"y"})
        self.assertLessEqual(len(one), 1000)

    def test_hook_keeps_the_ticket_named_after_a_long_paste(self):
        from chitragupta import agent, common
        repo = self.repo("shop", "main")
        env = self.child_env()
        run_hook("user-prompt", {"session_id": "h1", "cwd": repo, "user_prompt": long_prompt()}, env)
        run_hook("post-tool", {"session_id": "h1", "cwd": repo, "tool_name": "Read", "tool_input": {"file_path": "a.py"}},
                 env)
        rows = self.hook_rows("h1")
        self.assertLessEqual(len(rows[0]["payload"]["prompt"]), 4000)
        self.assertIn("Work on ABC-1001", rows[0]["payload"]["prompt"])
        self.assertEqual(rows[0]["intent"], ["switch", "ABC-1001", []])
        day = common.workday(common.now(), common.load_config())
        out = agent.Agent().day_events(day)
        self.assertEqual([(e["_t"], e["_src"], e["_own"], e["_intent"]) for e in out],
                         [("ABC-1001", "prompt", "ABC-1001", "switch")] * 2)

    def test_rows_cut_the_old_way_use_the_hooks_full_text_ticket(self):
        from chitragupta import common
        old = common.truncate(long_prompt(), 4000)
        self.assertNotIn("ABC-1001", old)
        paste = dict(ticket="ABC-1001", ticket_src="prompt")
        for name, branch, first in (("carry", "main", "switch my work to ABC-1002 and check the totals"),
                                    ("branch", "feature/ABC-1002-x", "look at the totals")):
            with self.subTest(name):
                out = att([ev("user-prompt", 10, 0, branch=branch, prompt=first),
                           ev("user-prompt", 10, 5, branch=branch, prompt=old, **paste),
                           ev("post-tool", 10, 6, branch=branch),
                           ev("user-prompt", 10, 20, branch=branch, prompt="ok"),
                           ev("user-prompt", 10, 40, branch=branch, prompt="now run the whole test suite")])
                self.assertEqual([e["_t"] for e in out[1:]], ["ABC-1001"] * 4)
                self.assertEqual(out[1]["_src"], "prompt")
                self.assertEqual((out[1]["_own"], out[1]["_intent"]), ("ABC-1001", "named"))
                self.assertEqual(out[3]["_own"], "ABC-1001")

    def test_a_recorded_intent_beats_the_stored_text(self):
        from chitragupta import common
        cut = common.truncate(long_prompt(), 4000)
        out = att([ev("user-prompt", 10, 0, branch="main", prompt=cut, ticket="ABC-1001", ticket_src="prompt",
                      intent=None)])
        self.assertEqual((out[0]["_t"], out[0]["_own"], out[0]["_intent"]), ("ABC-1001", None, None))
        out = att([ev("user-prompt", 10, 0, branch="main", prompt=cut, ticket="ABC-1001", ticket_src="prompt",
                      intent=["switch", "ABC-1001", []])])
        self.assertEqual((out[0]["_t"], out[0]["_own"], out[0]["_intent"]), ("ABC-1001", "ABC-1001", "switch"))

    def test_a_cut_row_whose_ticket_is_now_a_parent_recomputes(self):
        from chitragupta import common
        self.card("ABC-1001", "Epic")
        out = att([ev("user-prompt", 10, 0, branch="main", prompt=common.truncate(long_prompt(), 4000),
                      ticket="ABC-1001", ticket_src="prompt")])
        self.assertIsNone(out[0]["_t"])

    def test_a_row_now_time_only_keeps_the_hooks_ticket(self):
        from chitragupta import agent, common
        notes = os.path.join(common.home(), "notes")  # inside the data home: time only
        cut = common.truncate(long_prompt(), 4000)
        rows = [ev("user-prompt", 10, 0, repo=notes, prompt=cut, ticket="ABC-1001", ticket_src="prompt"),
                ev("user-prompt", 10, 5, repo=notes, prompt="/cg:ticket ABC-1002"), ev("stop", 10, 6, repo=notes)]
        out = agent.attribute(agent.Agent()._captured(rows), ["ABC"])
        self.assertEqual([(e.get("_time"), e["ticket"], e["_t"]) for e in out],
                         [(True, "ABC-1001", "ABC-1001"), (True, None, "ABC-1001"), (True, None, "ABC-1001")])
        self.assertEqual((out[0]["intent"], out[0]["_own"]), (["named", "ABC-1001", []], "ABC-1001"))
        self.assertTrue(out[1]["_cg"])

    def test_safety_net_keeps_the_ticket_named_after_a_long_paste(self):
        from chitragupta import agent, common
        tdir = os.path.join(self.work, "transcripts")
        os.environ["CHITRAGUPTA_TRANSCRIPTS_DIR"] = tdir
        repo = self.repo("shop", "main")
        ts = common.now_iso()
        recs = [{"type": "user", "cwd": repo, "sessionId": "t1", "timestamp": ts, "gitBranch": "main",
                 "message": {"role": "user", "content": long_prompt()}},
                {"type": "assistant", "cwd": repo, "sessionId": "t1", "timestamp": ts, "gitBranch": "main",
                 "message": {"role": "assistant", "content": [{"type": "text", "text": "done"}]}}]
        p = os.path.join(tdir, "proj", "t1.jsonl")
        os.makedirs(os.path.dirname(p))
        with open(p, "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in recs))
        old = time.time() - 600
        os.utime(p, (old, old))
        a = agent.Agent()
        a.state["transcripts_baselined"] = True
        a.safety_net(False)
        day = common.workday(common.now(), a.cfg)
        rows = [json.loads(x) for x in rd(common.wl("raw", day, "t1.jsonl")).splitlines()]
        self.assertTrue(all(len(r["payload"].get("prompt", "")) <= 4000 for r in rows))
        self.assertEqual({(r["ticket"], r["ticket_src"]) for r in rows}, {("ABC-1001", "prompt")})
        out = agent.Agent().day_events(day)
        self.assertEqual({(e["_t"], e["_src"], e["_intent"]) for e in out}, {("ABC-1001", "prompt", "switch")})


class CgCommandTests(AttrCase):
    """capture#4: a /cg: command never selects or carries a ticket; it keeps the previous turn's decision."""

    def test_a_cg_lookup_keeps_the_previous_turns_ticket(self):
        b = "develop"
        out = att([ev("user-prompt", 10, 0, branch=b, prompt="work on ABC-1001: the order total rounding is wrong"),
                   ev("stop", 10, 10, branch=b),
                   ev("user-prompt", 10, 20, branch=b, prompt="/cg:ticket ABC-1002"),
                   ev("stop", 10, 21, branch=b),
                   ev("user-prompt", 10, 25, branch=b, prompt="ok continue with the rounding fix"),
                   ev("user-prompt", 11, 0, branch=b, prompt="and add a test for it")])
        self.assertEqual([e["_t"] for e in out], ["ABC-1001"] * 6)
        self.assertEqual([e["_src"] for e in out], ["prompt"] * 4 + ["carry-recent", "carry"])
        self.assertEqual([(e["_own"], e["_intent"]) for e in out],
                         [("ABC-1001", "switch")] * 2 + [(None, None)] * 2 + [("ABC-1001", "named"), (None, None)])

    def test_a_cg_pick_does_not_change_the_turn_ticket(self):
        out = att([ev("user-prompt", 10, 0, branch="develop", prompt="look at ABC-1001 totals"),
                   ev("user-prompt", 10, 30, branch="develop", prompt="/cg:log active: 10:30 ABC-1002"),
                   ev("post-tool", 10, 31, branch="develop")])
        self.assertEqual([e["_t"] for e in out], ["ABC-1001"] * 3)

    def test_a_cg_command_first_in_a_session_selects_nothing(self):
        out = att([ev("user-prompt", 10, 0, branch="develop", prompt="/cg:ticket ABC-1002"),
                   ev("post-tool", 10, 1, branch="develop"),
                   ev("user-prompt", 10, 2, branch="develop", prompt="continue")])
        self.assertEqual([e["_t"] for e in out], [None] * 3)

    def test_a_cg_answer_does_not_renew_the_window(self):
        out = att([ev("user-prompt", 9, 0, branch="fix/ABC-1009-x", prompt="look at ABC-1001 totals"),
                   ev("stop", 9, 5, branch="fix/ABC-1009-x"),
                   ev("user-prompt", 13, 0, branch="fix/ABC-1009-x", prompt="/cg:today"),
                   ev("stop", 13, 1, branch="fix/ABC-1009-x"),
                   ev("user-prompt", 13, 5, branch="fix/ABC-1009-x", prompt="continue")])
        self.assertEqual((out[4]["_t"], out[4]["_src"]), ("ABC-1009", "branch"))

    def test_capture_records_no_ticket_for_a_cg_command(self):
        from chitragupta import common
        cfg = common.load_config()
        self.assertTrue(common.is_cg_command("/cg:ticket ABC-1002"))
        self.assertTrue(common.is_cg_command("  /cg:worklog-post 2026-10-14 abc"))
        self.assertTrue(common.is_cg_command("<command-name>/cg:ticket</command-name>"))
        self.assertFalse(common.is_cg_command("see /cg:ticket ABC-1002 docs"))
        self.assertFalse(common.is_cg_command("/cgx ABC-1002"))
        self.assertEqual(common.time_row_ticket("/cg:ticket ABC-1002", ["ABC"], cfg), {"ticket": None})
        repo = self.repo("shop", "develop")
        run_hook("user-prompt", {"session_id": "h3", "cwd": repo, "user_prompt": "/cg:ticket ABC-1002"},
                 self.child_env())
        rows = [json.loads(x) for x in rd(common.wl("raw", common.workday(common.now(), cfg), "h3.jsonl")).splitlines()]
        self.assertEqual((rows[0]["ticket"], rows[0]["ticket_src"]), (None, None))


class OwnWordsTests(AttrCase):
    """ingest#1: only the thirty-minute own-words chain is your own words, and a continuation never switches."""

    LONG = "explain how the nightly export job builds its CSV file and why the header row is sometimes duplicated"

    def test_general_carry_is_not_your_own_words(self):
        out = att([ev("user-prompt", 9, 0, branch="main", prompt="switch my work to ABC-1001 and look at the coupon rounding"),
                   ev("post-tool", 9, 5, branch="main"),
                   ev("user-prompt", 13, 30, branch="main", prompt=self.LONG),
                   ev("post-tool", 13, 40, branch="main")])
        self.assertEqual([(e["_t"], e["_src"]) for e in out[2:]], [("ABC-1001", "carry")] * 2)
        self.assertEqual([(e["_own"], e["_intent"]) for e in out[2:]], [(None, None)] * 2)

    def test_a_branch_decided_turn_is_not_your_own_words(self):
        b = "feature/ABC-1001-x"
        out = att([ev("user-prompt", 9, 0, branch=b, prompt="switch my work to ABC-1001"),
                   ev("user-prompt", 9, 10, branch=b, prompt=self.LONG)])
        self.assertEqual((out[1]["_t"], out[1]["_src"], out[1]["_own"]), ("ABC-1001", "branch", None))

    def test_a_continuation_keeps_your_words_but_never_switches(self):
        out = att([ev("user-prompt", 9, 0, branch="main", prompt="switch my work to ABC-1001"),
                   ev("user-prompt", 9, 10, branch="main", prompt="continue"),
                   ev("post-tool", 9, 11, branch="main")])
        self.assertEqual([(e["_t"], e["_own"], e["_intent"]) for e in out],
                         [("ABC-1001", "ABC-1001", "switch"), ("ABC-1001", "ABC-1001", "named"),
                          ("ABC-1001", "ABC-1001", "named")])

    def test_a_later_pick_wins_over_hours_old_words(self):
        from chitragupta import worklogattr as W

        class Ev:
            def state(self, t, a, b):
                return "dev", ""

            def dev_tickets(self, a, b):
                return ["ABC-1001", "ABC-1003"], ""

            def cut_points(self):
                return []
        out = att([ev("user-prompt", 9, 0, branch="main", prompt="switch my work to ABC-1001 and look at the coupon rounding"),
                   ev("user-prompt", 13, 30, branch="main", prompt=self.LONG)])
        ivs = [{"kind": "turn", "id": str(i), "start": at(h, m), "end": at(h, m + 10), "observed": e["_t"],
                "explicit": e["_own"], "intent": e["_intent"], "refs": [], "ctx": "/w/shop", "session": "s1",
                "branch": "main", "repo": "/w/shop"} for i, (e, (h, m)) in enumerate(zip(out, ((9, 0), (13, 30))))]
        cal = {"active": {D: [{"ticket": "ABC-1003", "start": "11:00"}]}}
        rows = W.Resolver({}, D, ev=Ev(), cal=cal).resolve(ivs)["intervals"]
        self.assertEqual([(r["start"].strftime("%H:%M"), r["ticket"]) for r in rows],
                         [("09:00", "ABC-1001"), ("13:30", "ABC-1003")])


class WindowTests(AttrCase):
    """ingest#5: the thirty minutes run from Claude's answer to the previous turn."""

    def turn(self, reply_at):
        b = "feature/ABC-1002-orders"
        return att([ev("user-prompt", 10, 0, branch=b, prompt="ABC-1001 investigate why the coupon total rounds down"),
                    ev("post-tool", 10, 20, branch=b), ev("post-tool", 10, 44, branch=b),
                    ev("stop", 10, 45, branch=b),
                    ev("user-prompt", *reply_at, branch=b, prompt="yes, go ahead with that fix"),
                    ev("post-tool", reply_at[0], reply_at[1] + 1, branch=b)])

    def test_a_quick_reply_after_a_long_turn_continues_it(self):
        out = self.turn((10, 47))
        self.assertEqual([(e["_t"], e["_src"]) for e in out[4:]], [("ABC-1001", "carry-recent")] * 2)
        self.assertEqual(out[4]["_own"], "ABC-1001")

    def test_a_reply_more_than_thirty_minutes_after_the_answer_does_not(self):
        out = self.turn((11, 20))
        self.assertEqual([(e["_t"], e["_src"], e["_own"]) for e in out[4:]], [("ABC-1002", "branch", None)] * 2)


class DayBoundaryTests(AttrCase):
    """capture#5 / ingest#9: a turn that runs past day_starts_at, and its short follow-ups, keep their ticket."""

    D1, D2 = "2026-12-08", "2026-12-09"

    def setUp(self):
        super().setUp()
        self.shop = self.repo("shop", "main")

    def t(self, hh, mm):
        return dt.datetime.combine(dt.date.fromisoformat(self.D2), dt.time(hh, mm)).astimezone().isoformat(
            timespec="seconds")

    def row(self, hh, mm, event, sid="s1", **payload):
        return {"ts": self.t(hh, mm), "event": event, "session_id": sid, "source": "hook", "cwd": self.shop,
                "repo_root": self.shop, "branch": "main", "payload": payload}

    def write(self, day, rows, sid="s1"):
        from chitragupta import common
        p = common.wl("raw", day, sid + ".jsonl")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows))
        return p

    def fixture(self):
        self.write(self.D1, [self.row(3, 30, "user-prompt", prompt="what changed in the export job"),
                             self.row(3, 50, "user-prompt",
                                      prompt="ABC-1001: migrate the order export job and run the full test suite"),
                             self.row(3, 55, "post-tool", tool="Bash", input={"command": "pytest"})])
        return self.write(self.D2, [self.row(4, 5, "post-tool", tool="Edit", input={"file_path": "shop/export.py"}),
                                    self.row(4, 25, "post-tool", tool="Bash", input={"command": "pytest"}),
                                    self.row(4, 30, "stop", message="All tests pass."),
                                    self.row(4, 40, "user-prompt", prompt="now also fix the failing lint step"),
                                    self.row(4, 45, "post-tool", tool="Bash", input={"command": "ruff ."}),
                                    self.row(9, 0, "user-prompt", prompt="continue"),
                                    self.row(9, 1, "post-tool", tool="Read", input={"file_path": "shop/x.py"})])

    def expect(self, out):
        self.assertEqual(seen(out), [("04:05", "post-tool", "ABC-1001", "prompt"),
                                     ("04:25", "post-tool", "ABC-1001", "prompt"),
                                     ("04:30", "stop", "ABC-1001", "prompt"),
                                     ("04:40", "user-prompt", "ABC-1001", "carry-recent"),
                                     ("04:45", "post-tool", "ABC-1001", "carry-recent"),
                                     ("09:00", "user-prompt", None, None),
                                     ("09:01", "post-tool", None, None)])

    def test_day_events_reads_the_previous_days_tail_as_context(self):
        from chitragupta import agent, common
        self.assertEqual(common.workday(self.t(3, 50), common.load_config()), self.D1)
        self.fixture()
        self.expect(agent.Agent().day_events(self.D2))

    def cg_morning(self, hh, mm):
        from chitragupta import agent
        self.write(self.D1, [self.row(3, 50, "user-prompt",
                                      prompt="ABC-1001: migrate the order export job and run the full test suite"),
                             self.row(3, 55, "post-tool", tool="Bash", input={"command": "pytest"})])
        self.write(self.D2, [self.row(hh, mm, "user-prompt", prompt="/cg:today"),
                             self.row(hh, mm + 1, "post-tool", tool="Read", input={"file_path": "shop/x.py"})])
        return seen(agent.Agent().day_events(self.D2))

    def test_a_cg_lookup_the_next_morning_does_not_take_yesterdays_ticket(self):
        self.assertEqual(self.cg_morning(9, 0), [("09:00", "user-prompt", None, None),
                                                 ("09:01", "post-tool", None, None)])

    def test_a_cg_lookup_right_after_the_boundary_keeps_the_turn(self):
        self.assertEqual(self.cg_morning(4, 10), [("04:10", "user-prompt", "ABC-1001", "prompt"),
                                                  ("04:11", "post-tool", "ABC-1001", "prompt")])

    def test_read_turns_and_minutes_agree(self):
        from chitragupta import agent
        p = self.fixture()
        a = agent.Agent()
        self.expect(a._read_turns(p, 0)[0])
        a.recompute_minutes(self.D2)
        dd = a.store.day(self.D2)
        self.assertGreaterEqual(dd["tickets"]["ABC-1001"]["minutes"], 20)
        self.assertLess(dd["other"].get("shop · main", {}).get("minutes", 0), 10)  # only the 09:00 turn

    def test_no_previous_file_changes_nothing(self):
        from chitragupta import agent
        self.write(self.D2, [self.row(4, 5, "post-tool"), self.row(4, 10, "user-prompt", prompt="continue")])
        out = agent.Agent().day_events(self.D2)
        self.assertEqual([e["_t"] for e in out], [None, None])

    def test_the_seed_is_bounded(self):
        from unittest import mock
        from chitragupta import agent
        self.write(self.D1, [self.row(3, 10, "user-prompt", prompt="ABC-1001: start")] +
                   [self.row(3, 20, "stop", message="z" * 9000) for _ in range(60)])
        self.write(self.D2, [self.row(4, 5, "post-tool")])
        seed = agent.prev_day_seed(self.D2, "s1")  # found reading backwards past the first 256 KB
        self.assertEqual((len(seed), seed[0]["event"]), (61, "user-prompt"))
        out = agent.Agent().day_events(self.D2)
        self.assertEqual([(e["event"], e["_t"]) for e in out], [("post-tool", "ABC-1001")])
        with mock.patch.object(agent, "SEED_BYTES_MAX", 300 * 1024):  # the prompt lies beyond the bound: no seed
            self.assertEqual(agent.prev_day_seed(self.D2, "s1"), [])
            self.assertEqual([e["_t"] for e in agent.Agent().day_events(self.D2)], [None])


class RebaseBranchTests(AttrCase):
    """capture#6: during a rebase or bisect the work branch still names the ticket."""

    SHA = "e4d3218e" + "0" * 32

    def detached(self, name, extra):
        d = os.path.join(self.work, name)
        os.makedirs(os.path.join(d, ".git"))
        with open(os.path.join(d, ".git", "HEAD"), "w") as f:
            f.write(self.SHA + "\n")
        for rel, text in extra.items():
            p = os.path.join(d, ".git", *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write(text)
        return d

    def test_rebase_and_bisect_name_the_branch(self):
        from chitragupta import common
        cfg = common.load_config()
        for name, extra in (("merge", {"rebase-merge/head-name": "refs/heads/feature/ABC-1001-orders\n"}),
                            ("apply", {"rebase-apply/head-name": "refs/heads/feature/ABC-1001-orders\n"}),
                            ("bisect", {"BISECT_START": "feature/ABC-1001-orders\n"})):
            with self.subTest(name):
                d = self.detached(name, extra)
                self.assertEqual(common.read_branch(d), "feature/ABC-1001-orders")
                self.assertEqual(common.work_branch_ticket(common.read_branch(d), cfg, d), "ABC-1001")

    def test_plain_detached_and_odd_files_stay_detached(self):
        from chitragupta import common
        for name, extra in (("plain", {}), ("dhead", {"rebase-merge/head-name": "detached HEAD\n"}),
                            ("bsha", {"BISECT_START": self.SHA + "\n"}),
                            ("bad", {"rebase-merge/head-name": "refs/heads/../../x\n"}),
                            ("big", {"rebase-merge/head-name": "refs/heads/" + "a" * 5000})):
            with self.subTest(name):
                self.assertEqual(common.read_branch(self.detached(name, extra)), "detached@e4d3218e")

    def test_a_worktree_reads_its_own_rebase(self):
        from chitragupta import common
        main = self.detached("main-repo", {})
        wt_git = os.path.join(main, ".git", "worktrees", "wt")
        os.makedirs(os.path.join(wt_git, "rebase-merge"))
        with open(os.path.join(wt_git, "HEAD"), "w") as f:
            f.write(self.SHA + "\n")
        with open(os.path.join(wt_git, "rebase-merge", "head-name"), "w") as f:
            f.write("refs/heads/fix/ABC-1002-y\n")
        wt = os.path.join(self.work, "wt")
        os.makedirs(wt)
        with open(os.path.join(wt, ".git"), "w") as f:
            f.write("gitdir: %s\n" % wt_git)
        self.assertEqual(common.read_branch(wt), "fix/ABC-1002-y")


class BranchLookalikeTests(AttrCase):
    """capture#7: a configured key anywhere in a branch name wins; known look-alikes are never tickets."""

    def test_configured_key_wins(self):
        from chitragupta import common
        for b, want in (("fix/S3-2-upload-ABC-1001", "ABC-1001"), ("fix/BUG-7-ABC-1001-null", "ABC-1001"),
                        ("feature/V2-1-ABC-1001", "ABC-1001"), ("spike/OPENAPI3-1-ABC-1002", "ABC-1002"),
                        ("feature/XYZ-12-ABC-1001", "ABC-1001"), ("feature/abc-1001-x", "ABC-1001"),
                        ("feature/ISSUE-42", None), ("fix/S3-2-upload", None), ("feature/V2-1", None),
                        ("spike/OPENAPI3-1", None), ("feature/XYZ-12-x", "XYZ-12")):
            with self.subTest(b):
                self.assertEqual(common.ticket_from_branch(b, ["ABC"]), want)

    def test_look_alikes_are_never_learned(self):
        from chitragupta import common, setup
        for b in ("feature/ISSUE-42", "fix/S3-2-upload", "fix/BUG-7-null", "spike/OPENAPI3-1", "feature/V2-1",
                  "feature/WORKTREE-3"):
            with self.subTest(b):
                self.assertIsNone(common.new_branch_prefix(b, ["ABC"]))
        self.assertEqual(common.new_branch_prefix("feature/XYZ-12-x", ["ABC"]), "XYZ")
        self.assertIs(setup.NOT_PREFIX, common.NOT_PREFIX)
        self.assertEqual(setup.prefixes_from_branches(["fix/S3-2-a", "feature/ABC-1-b", "spike/OPENAPI3-1"]),
                         {"ABC": {"ABC-1"}})


class FeaturesTicketTests(AttrCase):
    """capture#8: test runs, requests, artifacts and blocks follow the turn's ticket."""

    def test_a_test_run_on_a_release_branch_is_not_filed_there(self):
        from chitragupta import agent
        a = agent.Agent()
        run = ev("post-tool", 10, 1, branch="release/ABC-1003/nov", ticket="ABC-1003", ticket_src="branch",
                 payload={"tool": "Bash", "input": {"command": "python -m pytest"},
                          "outcome": {"test": {"status": "passed"}}})
        evs = agent.attribute([ev("user-prompt", 10, 0, branch="release/ABC-1003/nov", prompt="run the tests"), run],
                              ["ABC"])
        self.assertEqual([e["_t"] for e in evs], [None, None])
        session = {}
        a.features.on_events(D, "s1", session, evs)
        self.assertFalse(a.store.ticket("ABC-1003").get("tests"))
        self.assertIsNone(session.get("sticky"))

    def test_ticket_of_is_the_turns_ticket(self):
        from chitragupta import agent
        f = agent.Agent().features
        s = {}
        self.assertEqual(f.ticket_of({"event": "post-tool", "_t": "ABC-1001", "branch": "fix/ABC-1002-x"}, s), "ABC-1001")
        self.assertEqual(s["sticky"], "ABC-1001")
        self.assertIsNone(f.ticket_of({"event": "post-tool", "_t": None, "branch": "fix/ABC-1002-x",
                                       "ticket": "ABC-1002"}, s))
        self.assertNotIn("sticky", s)
        # an event no turn rule has seen: the session's own repo work branch only
        s = {"repo_root": "/w/shop"}
        self.assertEqual(f.ticket_of({"event": "post-tool", "branch": "fix/ABC-1002-x", "repo_root": "/w/shop"}, s),
                         "ABC-1002")
        self.assertIsNone(f.ticket_of({"event": "post-tool", "branch": "fix/ABC-1002-x", "repo_root": "/w/ui"}, s))
        self.assertIsNone(f.ticket_of({"event": "post-tool", "branch": "release/ABC-1003/nov"}, s))


class OtherMinutesTests(AttrCase):
    """ingest#6: a recompute clears repo/branch time that moved to a ticket or dropped out."""

    def test_other_time_moves_to_a_learned_ticket_once(self):
        from chitragupta import agent, common
        shop = self.repo("shop", "main")
        p = common.wl("raw", D, "s1.jsonl")
        os.makedirs(os.path.dirname(p))
        with open(p, "w", encoding="utf-8") as f:
            for e in (ev("user-prompt", 10, 0, branch="main", repo=shop, prompt="look at XYZ-12 checkout failure"),
                      ev("post-tool", 10, 10, branch="main", repo=shop), ev("stop", 10, 15, branch="main", repo=shop)):
                f.write(json.dumps(e) + "\n")
        a = agent.Agent()
        a.recompute_minutes(D)
        dd = a.store.day(D)
        before = dd["other"]["shop · main"]["minutes"]
        self.assertGreater(before, 0)
        a.cfg["ticket_prefixes"] = ["ABC", "XYZ"]
        a.recompute_minutes(D)
        self.assertEqual(dd["tickets"]["XYZ-12"]["minutes"], before)
        self.assertEqual(dd["other"]["shop · main"]["minutes"], 0)
        # every event of the day drops out (the folder is ignored now): the day has no time left
        with open(os.path.join(shop, ".worklog-ignore"), "w") as f:
            f.write("")
        a = agent.Agent()
        a.recompute_minutes(D)
        dd = a.store.day(D)
        self.assertEqual(sum(s["minutes"] for s in dd["tickets"].values()), 0)
        self.assertEqual(sum(s["minutes"] for s in dd["other"].values()), 0)


class BranchProjectKeys(unittest.TestCase):
    """tick#7: DEV-/QA-style branch keys are still read (and their prefix learned); look-alikes are not."""

    def test_project_like_branch_keys(self):
        from chitragupta import common
        for b, want in (("feature/DEV-123-login", "DEV-123"), ("feature/QA-12-x", "QA-12"), ("bugfix/BUG-7", None),
                        ("feature/S3-2-upload", None)):
            self.assertEqual(common.ticket_from_branch(b, []), want, b)
        self.assertEqual(common.new_branch_prefix("feature/DEV-123-login", []), "DEV")


class BoundedIntent(unittest.TestCase):
    """tick#6: worklog_intent reads a prompt with thousands of keys in one pass."""

    def test_many_keys_stay_fast(self):
        from chitragupta import common
        text = " ".join("see ABC-%d" % (1000 + i) for i in range(3000)) + " and switch my work to ABC-3999"
        t0 = time.monotonic()
        kind, key, _ = common.worklog_intent(text, ["ABC"])
        self.assertEqual((kind, key), ("switch", "ABC-3999"))
        self.assertLess(time.monotonic() - t0, 5)


if __name__ == "__main__":
    unittest.main()
