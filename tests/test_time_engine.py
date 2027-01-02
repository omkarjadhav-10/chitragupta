"""Shared time invariants across the stored, local, combined and Jira views."""
import datetime as dt
import random

from tests.test_worklog_attribution import A, B, D, WT2, Base, at
from chitragupta import cli, common, jiraworklog, mcpserver, timesheet as T
from chitragupta.dashboard import api


class TimeEngine(Base):
    def pick(self, s):
        p = common.hp("data", "calendar.json")
        cal = common.read_json(p, {})
        T.apply_directive(cal, T.parse_directive(s, D))
        common.write_json(p, cal)

    def save(self):
        a = self.agent()
        a.recompute_minutes(D)
        a.store.save()
        return api.day(D, preview=False)["total_minutes"]

    def test_breakdown_is_private_paged_and_read_only(self):
        import json
        from tests.test_dashboard import snapshot
        self.turn("s", 10, 0, 60, A, "Private words never returned")
        self.turn("t", 10, 30, 60, B)
        self.turn("u", 12, 0, 10, A)
        self.save()
        self.pick("time: 11:15 30m ABC-1002 Private adjustment.")
        before = snapshot(self.home)
        x = api.time_breakdown(D, limit=2)
        self.assertEqual((x["captured"], x["combined"]), (100, 115))
        self.assertEqual((x["raw_seconds"], x["overlap_seconds"], x["idle_seconds"]), (7800, 1800, 1800))
        self.assertEqual(len(x["blocks"]), 2)
        self.assertTrue(api.time_breakdown(D, offset=x["next"])["blocks"])
        self.assertNotIn("Private", json.dumps(x))
        self.assertNotIn("C:/work", json.dumps(x))
        self.assertEqual(snapshot(self.home), before)

    def test_unsaved_recording_is_identified(self):
        self.turn("s", 10, 0, 60, A)
        view = api.day(D)
        detail = api.time_breakdown(D)
        self.assertEqual(detail["provisional"], view["total_minutes"])
        self.assertEqual(detail["captured"], 0)

    def test_identical_rollup_does_not_dirty_the_day(self):
        self.turn("s", 10, 0, 60, A)
        self.save()
        again = self.agent()
        again.recompute_minutes(D)
        self.assertNotIn(D, again.store.dirty_days)

    def test_manual_coverage_with_unreadable_checkpoint(self):
        from pathlib import Path
        self.turn("s", 10, 0, 60, A)
        self.save()
        self.pick("time: 10:45 30m ABC-1002 Review.")
        detail = api.time_breakdown(D)
        self.assertEqual(detail["manual_overlap_seconds"], 900)
        self.assertEqual(next(row for row in detail["blocks"] if row["source"] == "session")["manual_seconds"], 900)
        Path(common.wl("state.json")).write_bytes(b"{")
        self.assertEqual(api.calendar(D, D)["days"][0]["minutes"], 75)

    def test_preserve_day_when_no_raw_lines_can_be_read(self):
        from pathlib import Path
        self.turn("s", 10, 0, 60, A)
        self.save()
        Path(common.wl("raw", D, "s.jsonl")).write_bytes(b"{")
        self.assertEqual(self.save(), 60)

    def test_jira_does_not_round_a_short_minute_up(self):
        b = {"ticket": A, "minutes": 59.999999 / 60, "start": at(D, 9, 0)}
        self.assertEqual(T.measured_entries([b], []), [])

    def test_breakdown_rounding(self):
        self.turn("a", 10, 0, 5, A)
        self.turn("b", 10, 0, 5, B)
        self.jira({k: ("In Development", True, []) for k in (A, B)})
        self.save()
        x = api.time_breakdown(D)
        self.assertEqual((x["captured"], x["eligible"], x["rounding_seconds"]), (5, 4, 60))

    def test_rounding(self):
        self.turn("s", 10, 0, 5, A)
        self.turn("t", 10, 0, 5, B)
        self.assertEqual(self.save(), 5)
        self.assertEqual([r["minutes"] for r in api.day(D, preview=False)["tickets"]], [3, 2])
        self.assertEqual(jiraworklog.local_days([D])[D]["minutes"], 5)
        self.jira({k: ("In Development", True, []) for k in (A, B)})
        self.assertEqual(self.jira_minutes(self.build()), {A: 2, B: 2})

    def test_combined(self):
        self.turn("s", 10, 0, 60, A)
        self.pick("time: 10:45 30m ABC-1002 Review.")
        self.assertEqual(self.save(), 60)
        self.jira({k: ("In Development", True, []) for k in (A, B)})
        preview = self.build()
        self.assertEqual(self.jira_minutes(preview), {A: 45, B: 30})
        self.assertEqual(preview["tracked"], {A: 45, B: 30})
        self.assertEqual(jiraworklog.local_days([D])[D]["minutes"], 60)
        self.assertEqual(api.calendar(D, D)["days"][0]["minutes"], 75)
        for mode in ("week", "month"):
            p = api._period(D, mode)
            self.assertEqual(api.timesheet(mode, only=p)["totals"][p], 75)
            self.assertIn(",45,0.75", api.timesheet_csv(mode, only=p))
            self.assertEqual(sum(r[-1] for r in cli.hours_table(mode, D)[1]), 75)
            data = mcpserver.tool_get_timesheet({"period": mode, "from": D, "to": D}, common.load_config())
            self.assertIn("1.25", str(data))

    def test_manual_conflict_and_removal(self):
        self.turn("s", 10, 0, 60, A)
        self.save()
        self.pick("time: 10:15 30m ABC-1001 Call.")
        self.pick("time: 10:30 45m ABC-1002 Review.")
        record = api.calendar(D, D)["days"][0]
        self.assertEqual((record["minutes"], record["tickets"]), (75, {A: 30, B: 30}))
        self.assertEqual(record["conflict_minutes"], 15)
        self.assertFalse(any(e["manual"] for e in self.build()["entries"]))
        self.assertEqual(len(jiraworklog.local_days([D])[D]["manual"]), 2)
        self.pick("untime: 10:15 30m ABC-1001")
        self.pick("time: 15m ABC-1001 Notes.")
        self.assertEqual(api.calendar(D, D)["days"][0]["minutes"], 90)

    def test_retained_total(self):
        from chitragupta import store
        common.write_json(store.day_path(D), {"tickets": {A: {"minutes": 60}}})
        self.pick("time: 10:45 30m ABC-1002 Review.")
        day = api.calendar(D, D)["days"][0]
        self.assertEqual(day["minutes"], 90)
        self.assertTrue(day["overlap_unknown"])
        a = self.agent()
        a.recompute_minutes(D)
        self.assertEqual(a.store.day(D)["tickets"][A]["minutes"], 60)
        self.assertIsNone(api.time_breakdown(D)["first"])

    def tick(self):
        """What a background run does with new events: read them, save the day, then move the read offsets on."""
        a = self.agent()
        a.ingest()
        a.store.save()
        common.write_json(common.wl("state.json"), a.state)

    def test_new_events_between_runs_keep_the_overlap_removed(self):
        self.turn("s", 10, 0, 60, A)
        self.tick()
        self.pick("time: 10:15 30m ABC-1002 Call.")
        self.assertEqual(api.calendar(D, D)["days"][0]["minutes"], 60)
        self.turn("t", 10, 58, 10, B)  # overlaps the end of the saved turn: it also takes time from the saved ticket
        for _ in range(2):  # before the run that reads the new events, and after it
            day = api.calendar(D, D)["days"][0]
            self.assertEqual((day["minutes"], day["overlap_unknown"]), (68, False))
            week = api._period(D, "week")
            self.assertEqual(api.timesheet("week", only=week)["totals"][week], 68)
            self.assertEqual(sum(r[-1] for r in cli.hours_table("week", D)[1]), 68)
            detail = api.time_breakdown(D)
            self.assertEqual((detail["combined"], detail["retained"]), (68, False))
            self.tick()

    def test_new_events_do_not_hide_lost_evidence(self):
        from pathlib import Path
        self.turn("s", 10, 0, 60, A)
        self.tick()
        self.pick("time: 10:15 30m ABC-1002 Call.")
        Path(common.wl("raw", D, "s.jsonl")).unlink()
        self.turn("t", 12, 0, 5, B)
        day = api.calendar(D, D)["days"][0]
        self.assertEqual((day["minutes"], day["overlap_unknown"]), (90, True))

    def test_days_rounded_by_an_earlier_version(self):
        from chitragupta import store
        self.turn("a", 10, 0, 5, A)
        self.turn("b", 10, 0, 5, B)
        self.turn("c", 12, 0, 60, A)
        self.tick()
        saved = common.read_json(store.day_path(D), {})
        self.assertEqual({k: v["minutes"] for k, v in saved["tickets"].items()}, {A: 63, B: 2})
        self.pick("time: 12:10 30m ABC-1002 Call.")
        for minutes, unknown in ((62, False), (63, False), (64, False), (61, True)):
            saved["tickets"][A]["minutes"] = minutes
            common.write_json(store.day_path(D), saved)
            day = api.calendar(D, D)["days"][0]
            self.assertEqual(day["overlap_unknown"], unknown, minutes)
            self.assertEqual(day["minutes"], minutes + 32 if unknown else 65)

    def test_time_only_activity_without_a_ticket_is_not_a_mismatch(self):
        from chitragupta import timeengine as E
        a, m = at(D, 10, 0), dt.timedelta(minutes=1)
        spans = [(a, a + 60 * m, A), (a + 90 * m, a + 100 * m, None)]
        totals, info = E.combined({A: 60}, spans, [(a + 15 * m, a + 45 * m, B)], [])
        self.assertEqual((totals, info["overlap_unknown"]), ({A: 30, B: 30}, False))

    def test_overlapping_entries_of_one_ticket_join_in_the_draft(self):
        self.turn("s", 10, 0, 60, A)
        self.save()
        self.jira({k: ("In Development", True, []) for k in (A, B)})
        self.pick("time: 10:10 35m ABC-1001 Call.")
        self.pick("time: 10:20 15m ABC-1001 Details.")
        draft = self.build()
        self.assertEqual(draft["manual_review"], [])
        self.assertEqual([(e["ticket"], e["minutes"], e["desc"]) for e in draft["entries"] if e["manual"]],
                         [(A, 35, "Call.; Details.")])
        self.assertEqual(sum(self.jira_minutes(draft).values()), api.calendar(D, D)["days"][0]["minutes"])
        self.pick("time: 10:40 30m ABC-1002 Review.")  # another ticket: only the pair that shares time is held
        draft = self.build()
        self.assertEqual(draft["manual_review"], [0, 2])
        self.assertEqual([e["minutes"] for e in draft["entries"] if e["manual"]], [15])

    def test_joined_and_conflicting_rows(self):
        def row(ticket, minute, minutes, text=""):
            return {"ticket": ticket, "start_dt": at(D, 10, 0) + dt.timedelta(minutes=minute), "minutes": minutes, "text": text}
        rows = [row(A, 30, 30, "b"), row(A, 0, 40, "a"), row(A, 60, 10), {"ticket": A, "minutes": 5, "text": "c"},
                row(A, 50, 5, "a")]
        self.assertEqual([(r["minutes"], r["text"]) for r in T.joined_entries(rows)], [(60, "a; b"), (10, ""), (5, "c")])
        # the long entry of the same ticket must not hide the earlier conflict with another ticket
        self.assertEqual(T.overlapping_entries([row(B, 0, 20), row(A, 20, 90), row(B, 25, 5), row(A, 40, 5)]), {1, 2})

    def test_nested_and_unticketed(self):
        self.turn("s", 10, 0, 60, "main")
        self.save()
        self.pick("time: 10:10 35m ABC-1001 Call.")
        self.pick("time: 10:20 15m ABC-1001 Details.")
        day = api.calendar(D, D)["days"][0]
        self.assertEqual(day["minutes"], 60)
        self.assertEqual(day["tickets"], {A: 35})
        self.assertEqual(day["conflict_minutes"], 0)

    def test_equally_eligible_parallel_worktrees(self):
        self.turn("s", 10, 0, 60, A)
        self.turn("t", 10, 30, 60, B, repo=WT2)
        self.jira({k: ("In Development", True, []) for k in (A, B)})
        self.assertEqual(self.save(), 90)
        expected = {A: 45, B: 45}
        local = jiraworklog.local_days([D])[D]
        self.assertEqual({r["ticket"]: r["minutes"] for r in local["entries"]}, expected)
        self.assertEqual(api.calendar(D, D)["days"][0]["tickets"], expected)
        self.assertEqual(self.jira_minutes(self.build()), expected)

    def test_four_hours_fifty_five(self):
        self.turn("s", 9, 0, 150, A)
        self.turn("t", 11, 0, 175, B, repo=WT2)
        self.assertEqual(self.save(), 295)
        day = api.time_breakdown(D)
        self.assertEqual((day["raw_seconds"], day["overlap_seconds"], day["unique_seconds"]),
                         (325 * 60, 30 * 60, 295 * 60))
        self.assertEqual(day["tickets"], {A: 135, B: 160})

    def test_repeated_sessions(self):
        for sid in ("a", "b", "c"):
            self.turn(sid, 10, 0, 60, A)
        self.assertEqual(self.save(), 60)
        self.turn("d", 10, 30, 60, B)
        self.assertEqual(self.save(), 90)
        self.assertEqual([r["minutes"] for r in api.day(D, preview=False)["tickets"]], [45, 45])

    def test_fractional_exact_idle_and_multi_assistant(self):
        rows = [dict(ts=at(D, 10, 0) + dt.timedelta(seconds=i), event="tool", session_id=sid, _t=key)
                for sid, key in (("s", A), ("s-cg-codex", B), ("s-cg-gemini", B)) for i in (0, 45)]
        amounts = T.union_minutes(T.active_intervals(reversed(rows), 0, 15))
        self.assertEqual(amounts, {A: 0.375, B: 0.375})
        self.assertEqual(sum(T.rounded_minutes(amounts).values()), 1)

    def test_filtered_report_does_not_open_other_days(self):
        from unittest.mock import patch
        from chitragupta import store
        from chitragupta.dashboard import dayreports
        common.write_json(store.day_path("2024-10-01"), {"tickets": {A: {"minutes": 75}}})
        self.turn("s", 10, 0, 10, A)
        self.save()
        with patch.object(dayreports, "day_data", wraps=dayreports.day_data) as read:
            api.timesheet("month", only=D[:7])
            read.assert_called_once_with(D)

    def test_partial_line_and_resume(self):
        from chitragupta import sessionevents
        from pathlib import Path
        p = Path(self.home) / "synthetic.jsonl"
        first, last = b'{"event":"stop"}', b'{"event":"tool"}'
        prefix = b"\n" * 70000
        p.write_bytes(prefix + first + b"\n" + last)
        rows, pos = sessionevents.read_lines(p, len(prefix))
        self.assertEqual((rows[0]["_ln"], len(rows)), (70001, 1))
        self.assertEqual(sessionevents.read_lines(p, pos), ([], pos))
        p.write_bytes(p.read_bytes() + b"\n")
        rows, end = sessionevents.read_lines(p, pos)
        self.assertEqual((rows[0]["_ln"], end), (70002, p.stat().st_size))

    def test_idle_and_duplicates(self):
        a = at(D, 10, 0)
        rows = [dict(ts=a + dt.timedelta(minutes=i), event="tool", session_id="s", _t=A)
                for i in (0, 15, 31)]
        for tail in (0, 4):
            values = T.union_minutes(T.active_intervals(reversed(rows * 2), tail, 15))
            self.assertEqual(values[A], 15 + tail * 2)

    def test_offset_transition_and_midnight(self):
        rows = [dict(ts=stamp, event="tool", session_id="s", _t=A) for stamp in
                ("2026-11-01T01:57:00-04:00", "2026-11-01T01:03:00-05:00")]
        self.assertEqual(T.union_minutes(T.active_intervals(rows, 0, 15)), {A: 6})
        self.turn("s", 23, 50, 30, A)
        self.pick("time: 00:10 30m ABC-1002 Review.")
        self.assertEqual(self.save(), 30)
        self.assertEqual(api.calendar(D, D)["days"][0]["minutes"], 50)

    def test_workday_end(self):
        self.turn("s", 6, 58, 5, A, day=D)
        path = common.wl("raw", D, "s.jsonl")
        from pathlib import Path
        p = Path(path)
        p.write_text(p.read_text().replace(D, "2026-11-05"), encoding="utf8")
        self.assertEqual(self.save(), 2)

    def test_randomized_union(self):
        rng = random.Random(105)
        a = at(D, 10, 0)
        for _ in range(80):
            spans, seconds = [], set()
            for i in range(25):
                x = rng.randrange(800)
                y = x + rng.randrange(250)
                spans.append((a + dt.timedelta(seconds=x), a + dt.timedelta(seconds=y), rng.choice([A, B, None])))
                seconds.update(range(x, y))
            result = T.rounded_minutes(T.union_minutes(spans))
            self.assertEqual(sum(result.values()), round(len(seconds) / 60))
            rng.shuffle(spans)
            self.assertEqual(result, T.rounded_minutes(T.union_minutes(spans * 2)))
            self.assertTrue(all(v >= 0 for v in result.values()))
