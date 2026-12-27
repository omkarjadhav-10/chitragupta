"""Request curation that can't go on: a URL that can't be parsed, a crash, and Claude's own usage limits (every wording
the CLI answers with). Synthetic data only."""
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
        import datetime as dt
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
