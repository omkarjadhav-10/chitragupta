"""Request curation that can't go on: a URL that can't be parsed, a crash, a model that can't be reached, and Claude's own
usage limits (every wording the CLI answers with). Synthetic data only."""
import datetime as dt
import unittest
from unittest import mock

from tests.support import Isolated, write_config

T = "ABC-1001"
CUT = "https://[truncated"  # urlsplit refuses it
EXPR = "https://$($x['host'])/v1/orders"  # an unexpanded PowerShell expression


def call(cid, url, **kw):
    return dict({"id": cid, "ticket": T, "method": "GET", "url": url, "at": "2026-10-01T10:0%s:00+00:00" % cid[-1],
                 "status": 200, "outcome": "worked"}, **kw)


class Curation(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        write_config(self.home, {"ticket_prefixes": ["ABC"]})
        from chitragupta import agent, extract
        self.inputs = []

        def fake(kind, text, cfg, timeout=None):
            self.inputs.append(text)
            return {"scenarios": [{"name": "main", "steps": [{"call_id": "c1", "name": "List orders"}]}], "dropped": []}, 0.0
        p = mock.patch.object(extract, "call_claude", fake)
        p.start()
        self.addCleanup(p.stop)
        self.a = agent.Agent()

    def ticket(self, *calls):
        tk = self.a.store.ticket(T)
        tk["api_calls"] = {c["id"]: c for c in calls}
        tk["replay"] = {"dirty": True}
        self.a.store.touch_ticket(T)
        self.a.store.save()
        return tk

    def test_a_url_that_cannot_be_read_is_left_out_with_the_reason(self):
        tk = self.ticket(call("c1", "https://api.acme.test/v1/orders"), call("c2", CUT), call("c3", EXPR))
        self.a.features.curate_and_generate()
        self.assertEqual(len(self.inputs), 1)
        self.assertNotIn("truncated", self.inputs[0])
        rp = tk["replay"]
        self.assertFalse(rp["dirty"])
        self.assertEqual({d["call_id"]: d["reason"] for d in rp["dropped"]},
                         {"c2": "the URL can't be read", "c3": "the URL can't be read"})
        self.assertEqual([s["call_id"] for s in rp["scenarios"][0]["steps"]], ["c1"])
        self.a.features.curate_and_generate()
        self.assertEqual(len(self.inputs), 1)  # done, not tried again on every run

    def test_the_answer_is_the_same_on_a_python_that_accepts_any_brackets(self):
        from types import SimpleNamespace
        from chitragupta import apicalls
        urls = {CUT: False, EXPR: False, "https://api.acme.test:8443/v1": True, "http://[::1]:8080/v1": True,
                "https://[fe80::1%25eth0]/": True, "https://user:pw@api.acme.test/v1": True, "": True}
        self.assertEqual({u: apicalls.url_readable(u) for u in urls}, urls)

        def lenient(url):  # what urlsplit answered before Python 3.10.12 and 3.11.4
            return SimpleNamespace(netloc=url.partition("://")[2].partition("/")[0])
        with mock.patch.object(apicalls, "urlsplit", lenient):
            self.assertEqual({u: apicalls.url_readable(u) for u in urls}, urls)

    def test_a_pinned_one_is_kept_as_it_is(self):
        from chitragupta import apicalls
        tk = self.ticket(call("c1", "https://api.acme.test/v1/orders"), call("c2", CUT, pinned=True))
        self.a.features.curate_and_generate()
        self.assertIn("c2", [s["call_id"] for sc in tk["replay"]["scenarios"] for s in sc["steps"]])
        self.assertEqual(apicalls.EnvIndex({}).resolve(CUT), (CUT, None, None))

    def test_no_more_model_calls_once_a_message_is_due(self):
        """What is left stays due; the request files of what was curated are written."""
        from chitragupta import dbflow, replay
        for t in (T, "ABC-1002"):
            tk = self.a.store.ticket(t)
            tk["api_calls"] = {"c1": call("c1", "https://api.acme.test/v1/orders", ticket=t)}
            tk.update(replay={"dirty": True}, dbflow_dirty=True)
            self.a.store.touch_ticket(t)
        dirty = lambda: [self.a.store.ticket(t)["replay"]["dirty"] for t in (T, "ABC-1002")]
        with mock.patch.object(dbflow, "consolidate", return_value=0.0) as consolidate, \
                mock.patch.object(replay, "generate", return_value=([], [])) as generate:
            self.a.features.curate_and_generate(give_way=lambda: len(self.inputs) > 0)
            self.assertEqual((len(self.inputs), dirty(), consolidate.call_count), (1, [False, True], 0))
            self.assertEqual([c.args[1] for c in generate.call_args_list], [T])
            self.a.features.curate_and_generate()
            self.assertEqual((len(self.inputs), dirty(), consolidate.call_count), (2, [False, False], 2))

    def test_a_crash_waits_before_the_next_try(self):
        from chitragupta import common, replay
        tk = self.ticket(call("c1", "https://api.acme.test/v1/orders"))
        tk["replay"]["force"] = True
        with mock.patch.object(replay, "curate", side_effect=RuntimeError("bad record")) as curate:
            self.a.features.curate_and_generate()
            self.a.features.curate_and_generate()
            self.assertEqual(curate.call_count, 1)
        self.assertGreater(common.parse_ts(tk["replay"]["curate_next"]), common.now())
        tk["replay"]["curate_next"] = "2026-01-01T00:00:00+00:00"
        self.a.features.curate_and_generate()
        self.assertFalse(tk["replay"]["dirty"])
        self.assertNotIn("curate_fail", tk["replay"])


class NoAnswer(Isolated, unittest.TestCase):
    """A curation that fails: only failures while the model answers something count towards the pick without a model."""
    OFFLINE = "claude rc=1: API Error: Can't reach the API server (ENOTFOUND)"

    def setUp(self):
        self.isolate()
        write_config(self.home, {"ticket_prefixes": ["ABC"]})
        from chitragupta import agent, common, extract
        self.calls, self.error, self.clock = 0, None, common.now()

        def fake(kind, text, cfg, timeout=None):
            self.calls += 1
            if self.error:
                raise self.error
            return {"scenarios": [{"name": "main", "steps": [{"call_id": "c1", "name": "By the model"}]}], "dropped": []}, 0.0
        for p in (mock.patch.object(extract, "call_claude", fake), mock.patch.object(common, "now", lambda: self.clock)):
            p.start()
            self.addCleanup(p.stop)
        self.a = agent.Agent()
        tk = self.a.store.ticket(T)
        tk["api_calls"] = {c["id"]: c for c in (
            call("c1", "https://api.acme.test/v1/orders"),
            call("c2", "https://jira.acme.test/rest/api/2/issue/ABC-1001", status=None, executed=False))}
        tk["replay"] = {"dirty": True}
        self.a.store.touch_ticket(T)
        self.rp = tk["replay"]

    def model_fails(self, text=OFFLINE, **kw):
        from chitragupta.extract import ExtractError
        self.error = ExtractError(text, **kw)

    def run_after(self, minutes, answered=False):
        """A background run `minutes` later. -> model calls it made"""
        from chitragupta import common
        self.clock += dt.timedelta(minutes=minutes)
        if answered:  # a session was extracted
            self.a.state["extract_ok_at"] = common.now_iso()
        n = self.calls
        self.a.features.curate_and_generate()
        return self.calls - n

    def picks(self):
        return [s["call_id"] for sc in self.rp.get("scenarios") or [] for s in sc["steps"]]

    def test_offline_never_ends_in_the_fallback(self):
        self.model_fails()
        self.assertEqual([self.run_after(400) for _ in range(6)], [1] * 6)
        self.assertTrue(self.rp["dirty"])
        self.assertEqual(self.picks(), [])
        self.assertEqual(self.run_after(5), 0)  # waiting
        self.error = None
        self.assertEqual(self.run_after(5, answered=True), 1)  # online again: not after the 6 hours
        self.assertEqual(self.picks(), ["c1"])
        self.assertEqual(self.rp["scenarios"][0]["steps"][0]["name"], "By the model")
        self.assertEqual([k for k in self.rp if k.startswith("curate_")], [])

    def test_offline_tries_do_not_count_towards_a_later_failure(self):
        self.model_fails()
        for _ in range(4):
            self.run_after(400)
        self.model_fails("claude rc=1: no result")
        self.assertEqual([self.run_after(400, answered=True) for _ in range(2)], [1, 1])
        self.assertTrue(self.rp["dirty"])
        self.run_after(400, answered=True)
        self.assertFalse(self.rp["dirty"])
        self.assertEqual(self.picks(), ["c1"])  # the one that ran

    def test_an_answer_that_cannot_be_used_counts_and_costs(self):
        self.model_fails("invalid output", cost=0.05)
        with mock.patch.object(self.a, "_add_cost") as add:
            self.assertEqual([self.run_after(400) for _ in range(3)], [1, 1, 1])
        self.assertEqual([c.args[1] for c in add.call_args_list], [0.05] * 3)
        self.assertFalse(self.rp["dirty"])
        self.assertEqual(self.picks(), ["c1"])

    def test_such_a_failure_waits_though_the_model_answers_others(self):
        self.model_fails("invalid output", cost=0.05)
        self.assertEqual(self.run_after(1), 1)
        self.assertEqual(self.run_after(5, answered=True), 0)
        self.assertEqual(self.run_after(11, answered=True), 1)

    def test_a_usage_limit_does_not_count(self):
        self.model_fails("You've hit your 5-hour limit", limit=True)
        for _ in range(5):
            self.assertEqual(self.run_after(400, answered=True), 1)
        self.assertTrue(self.rp["dirty"])
        self.assertEqual(self.picks(), [])

    def test_another_tickets_curation_shows_that_the_model_answers(self):
        self.model_fails()
        self.run_after(1)
        self.error = None
        other = self.a.store.ticket("ABC-1002")
        other["api_calls"], other["replay"] = {"c1": call("c1", "https://api.acme.test/v1/items", ticket="ABC-1002")}, {"dirty": True}
        self.assertEqual(self.run_after(1), 1)  # only the other one was due
        self.assertEqual(self.run_after(1), 1)
        self.assertFalse(self.rp["dirty"])

    def test_the_fallback_keeps_what_is_in_the_set(self):
        from chitragupta import replay
        calls = list(self.a.store.ticket(T)["api_calls"].values())
        self.assertEqual([s["call_id"] for s in replay.fallback_curation(calls)["scenarios"][0]["steps"]], ["c1"])
        self.rp["scenarios"] = [{"name": "main", "summary": "", "steps": [{"call_id": "c2"}]}]
        self.model_fails("invalid output", cost=0.05)
        for _ in range(3):
            self.run_after(400)
        self.assertEqual(sorted(self.picks()), ["c1", "c2"])
        calls[1]["pinned"] = True
        self.assertEqual(len(replay.fallback_curation(calls)["scenarios"][0]["steps"]), 2)


class UsageLimit(unittest.TestCase):
    LIMITS = (
        '{"is_error":true,"error":"usage_limit_reached","result":"You\'ve hit your 5-hour limit \u00b7 resets 4pm (UTC)"}',
        "You've hit your individual spend limit \u00b7 run /usage-credits to ask your admin for a higher limit",
        "You've reached your weekly limit", "Claude AI usage limit reached|1734000000", "session limit reached \u00b7 resets 9pm",
        'API Error: 429 {"type":"error","error":{"type":"rate_limit_error"}}', "Request failed with status code 429",
        '{"api_error_status":529}', "Overloaded", "Too Many Requests")
    OTHERS = (
        '{"subtype":"error_max_turns","is_error":true,"depth_limit":0,"concurrency_limit":0,"num_turns":16,'
        '"errors":["Reached maximum number of turns (16)"]}',
        '{"is_error":true,"duration_ms":14290,"usage":{"input_tokens":429},"total_cost_usd":0.429,"uuid":"ab12-429f-429"}',
        "timeout after 180s", "")

    def test_every_wording_is_recognised(self):
        from chitragupta import extract
        for text in self.LIMITS:
            self.assertTrue(extract.limit_error(text), text)
        for text in self.OTHERS:
            self.assertFalse(extract.limit_error(text), text)


class LimitPause(Isolated, unittest.TestCase):
    def test_a_limit_stops_the_run_and_an_old_one_does_not(self):
        self.isolate()
        from chitragupta import agent, common
        a = agent.Agent()
        a.state["sessions"] = {s: {"last_event": s, "pending_chars": 9000, "days": []} for s in ("s1", "s2", "s3")}
        tried = []

        def fail(sid, s, limit=False):
            tried.append(sid)
            if limit:
                a.state["global_backoff_until"] = (common.now() + dt.timedelta(minutes=30)).isoformat()
            return False
        with mock.patch.object(a, "checkpoint"), mock.patch.object(a, "extract_session", fail):
            a.state["global_backoff_until"] = "2026-01-01T00:00:00+00:00"
            a.run_extractions(any_size=True)
            self.assertEqual(tried, ["s1", "s2", "s3"])
        tried.clear()
        with mock.patch.object(a, "checkpoint"), mock.patch.object(a, "extract_session", lambda sid, s: fail(sid, s, True)):
            a.run_extractions(any_size=True)
            a.run_extractions(any_size=True)  # paused
        self.assertEqual(tried, ["s1"])

    def test_a_refused_call_carries_the_limit(self):
        self.isolate()
        from chitragupta import extract
        from chitragupta.safety import commands
        for so, limit in ((UsageLimit.LIMITS[0], True), (UsageLimit.OTHERS[0], False)):
            with mock.patch.object(extract, "resolve_claude", return_value="claude"), \
                    mock.patch.object(commands, "run", return_value=(1, so, "")):
                with self.assertRaises(extract.ExtractError) as e:
                    extract.call_claude("extract", "digest", {})
            self.assertEqual(e.exception.limit, limit)


if __name__ == "__main__":
    unittest.main()
