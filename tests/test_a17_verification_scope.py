"""A17 (H06): what closing a Companion task may claim. The pure decision, the actions that use it and the records they leave.

`FIXTURES[name]` holds the plain input of verificationstatus.decide ({"rec", "ledger", "sources"}) for every state a surface
has to show, and `decision(name)` the real answer. All synthetic, no call of any kind;
`python -m tests.test_a17_verification_scope --json` prints the answers.
"""
import contextlib
import copy
import io
import json
import os
import sys
import threading
import unittest
from unittest import mock

from tests.support import write_config
from tests.test_a10_home_sync import Http
from tests.test_companion_state import HEAD1, HEAD2, Base, plan_body
from tests.test_companion_views import tree
from tests.test_geminireview import enable
from chitragupta import (common, companion, companionevidence as evidence, companionexecution as execution, companionjobs,
                         store, verificationstatus as status, workflowmodel as model, workflowstore)
from chitragupta.safety import workflowio

AT = "2026-11-08T10:%02d:00+00:00"
HERE = {"repo_id": "local:shop", "location": "/work/shop", "head": HEAD1, "worktree": "clean", "config": "cfg-1",
        "environment": "local"}
CRITERIA = [{"id": "ac1", "text": "The list filter stays after a page change"},
            {"id": "ac2", "text": "An empty result says so"}]
PLAN = "p_" + "1" * 64
UAT = "Run the UAT checklist"
EXPORT = "Compare the old export"


# ---------------------------------------------------------------- plain-data fixtures

def saw(text, criteria=("ac1",), checks=(), outcome="passed", minute=5, head=HEAD1, plan=PLAN, baseline=None, **more):
    """An acceptance observation of the developer's own, as companionevidence.map_evidence saves it."""
    row = {"id": "acceptance:%s" % model.digest([text, minute])[:16], "kind": "acceptance", "observed_at": AT % minute,
           "outcome": outcome, "label": text, "actor": "developer", "revision": head, "limits": "Chrome, two accounts",
           "context": dict(HERE, head=head), "origin": "self-reported", "baseline": baseline, "criteria": list(criteria),
           "steps": [], "coverage": "complete", "pinned": True, "mapped_by": "developer", "mapped_at": AT % minute}
    row["source_ref"] = "manual:" + row["id"]
    if checks:
        row["checks"] = {status.check_id(c): {"by": "developer", "at": AT % minute, "plan": plan} for c in checks}
    return dict(row, **more)


def ran(tid, criteria=("ac1",), checks=(), outcome="passed", minute=4, head=HEAD1, plan=PLAN, baseline=None, **more):
    """A captured test run, mapped by the developer."""
    row = {"id": "test:" + tid, "kind": "test", "version": "0" * 16, "source_ref": "tests:" + tid, "observed_at": AT % minute,
           "outcome": outcome, "label": "python -m unittest tests.test_shop", "context": dict(HERE, head=head),
           "origin": "captured", "baseline": baseline, "criteria": list(criteria), "steps": [], "coverage": "complete",
           "pinned": True, "mapped_by": "developer", "mapped_at": AT % minute}
    if checks:
        row["checks"] = {status.check_id(c): {"by": "developer", "at": AT % minute, "plan": plan} for c in checks}
    return dict(row, **more)


def pull_request(number=7, outcome="merged"):
    pid = "pr:shop:%d" % number
    return {pid: {"id": pid, "kind": "pr", "outcome": outcome, "label": "Keep the filter", "head": HEAD1}}


def case(completeness="complete", evidence=(), checks=(), optional=(), sources=None, criteria=CRITERIA, now=None, gaps=(),
         stage="awaiting_verification", plan=None, **rec):
    """The input of decide() for one task: the saved record, the ledger over it and the ticket's current sources."""
    base = model.baseline([dict(c) for c in criteria], completeness, "0" * 64,
                          coverage={"gaps": list(gaps)} if gaps else None)
    rows = [dict(e, baseline=e["baseline"] or base["id"]) for e in evidence]
    current = dict(HERE, **(now or {}))
    record = {"id": "w_" + "0" * 64, "binding": {"ticket": "ABC-1001"}, "revision": 9, "stage": stage, "archived": None,
              "baseline": base["id"], "baselines": {base["id"]: base}, "approved_plan": PLAN, "selected_plan": PLAN,
              "plans": {PLAN: dict({"id": PLAN, "baseline": base["id"], "steps": []}, **(plan or {}))},
              "evidence": rows, "history": [], "completions": [], "verifications": [], "verification_request": {
                  "checks": list(checks) + list(optional), "at": AT % 1, "implementation": "not claimed",
                  "optional": [status.check_id(t) for t in optional]} if checks or optional else None}
    record.update(rec)
    ledger = dict(model.verification(base, rows, current), context=current)
    return json.loads(json.dumps({"rec": record, "ledger": ledger, "sources": dict(sources or {})}))


def closed(how, at=12, rationale="", no_pr="", **settled):
    """The same task after it was closed: what companion.complete saves."""
    found = case(**settled)
    decision = status.decide(**found)
    result = {"id": "v_" + "2" * 64, "at": AT % at, "rows": found["ledger"]["rows"]}
    done = {"at": AT % at, "decision": "I checked what is listed", "verification": result["id"], "revision": 10,
            "pr": {"not_required": no_pr} if no_pr else {"merged": decision["pr"]["merged"]},
            "requirements_completeness": decision["scope"]["confirmed"]}
    if how != "earlier_rule":
        done["closure"] = status.closure(decision, how, rationale, no_pr)
    found["rec"].update(stage="completed", revision=10, completions=[done], verifications=[result])
    return json.loads(json.dumps(found))


def _with(found, **evidence_or_sources):
    """The same closed task with something that came in later."""
    out = copy.deepcopy(found)
    out["sources"].update(evidence_or_sources.get("sources") or {})
    base = out["rec"]["baselines"][out["rec"]["baseline"]]
    out["rec"]["evidence"] += [dict(e, baseline=base["id"]) for e in evidence_or_sources.get("evidence") or []]
    out["ledger"] = dict(model.verification(base, out["rec"]["evidence"], out["ledger"]["context"]),
                         context=out["ledger"]["context"])
    return out


GAP = "Description cut at 3000 characters; criteria beyond it are missing"
BOTH_PROVED = [ran("t1", ["ac1"]), saw("Searched for a word nobody uses", ["ac2"], [UAT])]
SETTLED = dict(completeness="complete", evidence=BOTH_PROVED, checks=[UAT], sources=pull_request())
KNOWN = dict(completeness="partial", criteria=CRITERIA[:1], gaps=[GAP], checks=[UAT],
             evidence=[saw("Changed the page twice", ["ac1"], [UAT])])
FIXTURES = {
    # Everything is confirmed, proved and settled: only this may be completed as verified.
    "complete": case(**SETTLED),
    # H06: one known criterion proved, the scope partial, a listed check open.
    "partial": case(**dict(KNOWN, evidence=[saw("Changed the page twice")])),
    # The same with the check settled: the known work may be closed, with its label.
    "partial_settled": case(**KNOWN),
    # No requirement of the ticket could be read; the developer wrote one criterion.
    "unavailable": case(**dict(KNOWN, completeness="unavailable", gaps=[])),
    # Proved and settled on one commit, then the recorded commit moved.
    "stale": case(**dict(SETTLED, now={"head": HEAD2})),
    # One criterion has a failing result beside a passing one, on the same state of the code.
    "failed": case(**dict(SETTLED, evidence=BOTH_PROVED + [
        saw("Page three loses the filter", outcome="failed", minute=6)])),
    # Closed once, reopened with a reason, nothing checked again.
    "reopened": case(**dict(SETTLED, history=[{"from": "completed", "to": "awaiting_verification", "trigger": "reopen",
                                               "at": AT % 20, "note": "UAT reported a regression"}],
                            verifications=[{"id": "v_" + "2" * 64, "at": AT % 12, "rows": []}])),
    "closed_verified": closed("verified", **SETTLED),
    "closed_known_work": closed("known_work", rationale="The ticket's other half waits for the importer",
                                no_pr="Local training task", **KNOWN),
    # What b5a1203 saved for H06: no word about the open check or the scope.
    "closed_earlier": closed("earlier_rule", no_pr="Local training task",
                             **dict(KNOWN, evidence=[saw("Changed the page twice")])),
    # A closed task and a failing result that came later.
    "contradicted": _with(closed("verified", **SETTLED),
                          evidence=[saw("Page three loses the filter", outcome="failed", minute=30)]),
    # A closed task and a pull request opened later: news, no contradiction.
    "news": _with(closed("verified", **SETTLED), sources=pull_request(8, "open")),
}


def decision(name):
    """The real answer for one fixture."""
    return status.decide(**copy.deepcopy(FIXTURES[name]))


def codes(rows):
    return [r["code"] for r in rows]


# ---------------------------------------------------------------- the pure decision

EXPECTED = {  # name: (may be completed as verified, may be closed as known work, the label, what stops a closure)
    "complete": (True, False, "2 criteria verified", ["scope_complete"]),
    "partial": (False, False, "1 known criterion verified · full scope unconfirmed · 1 check open",
                ["check_open", "scope_partial"]),
    "partial_settled": (False, True, "1 known criterion verified · full scope unconfirmed", ["scope_partial"]),
    "unavailable": (False, True, "1 known criterion verified · requirements unavailable", ["scope_unavailable"]),
    "stale": (False, False, "0 of 2 criteria verified · 2 out of date · 1 check open",
              ["criterion_stale", "criterion_stale", "check_stale", "scope_complete"]),
    "failed": (False, False, "1 of 2 criteria verified · 1 failing", ["criterion_failing", "scope_complete"]),
    "reopened": (False, False, "2 criteria verified", ["review_again", "scope_complete"]),
    "closed_verified": (False, False, "Completed · 2 criteria verified", ["closed"]),
    "closed_known_work": (False, False, "Known work closed · 1 known criterion verified · full scope unconfirmed", ["closed"]),
    "closed_earlier": (False, False, "Completed under the earlier rule · 1 known criterion verified · full scope unconfirmed · "
                                     "1 listed check never settled", ["closed"]),
    "contradicted": (False, False, "Completed · 2 criteria verified · a later result contradicts it", ["closed"]),
    "news": (False, False, "Completed · 2 criteria verified · something came in since", ["closed"]),
}


class Decision(unittest.TestCase):
    maxDiff = None

    def test_every_fixture_gets_its_answer(self):
        self.assertEqual(set(EXPECTED), set(FIXTURES))
        for name, (verified, known, label, blockers) in EXPECTED.items():
            with self.subTest(name):
                d = decision(name)
                self.assertEqual((d["allowed"], d["label"], codes(d["blockers"])),
                                 ({"verified": verified, "known_work": known}, label, blockers))
                self.assertTrue(status.readable(d))
                self.assertEqual(d["digest"], model.digest({k: v for k, v in d.items() if k != "digest"}))
                self.assertEqual(json.loads(json.dumps(d)), d, "plain data")

    def test_the_decision_is_pure_and_repeats(self):
        for name, found in FIXTURES.items():
            before = copy.deepcopy(found)
            self.assertEqual(status.decide(**found), status.decide(**found), name)
            self.assertEqual(found, before, name)

    def test_it_never_raises_and_never_allows_what_it_cannot_read(self):
        good = FIXTURES["complete"]
        for bad in ((None, None, None), ({}, {}, {}), ([], "", 3), (good["rec"], None, None), (good["rec"], {}, {}),
                    (dict(good["rec"], baselines={}), good["ledger"], {}),
                    (dict(good["rec"], evidence=[dict(good["rec"]["evidence"][0], context=7, criteria=None)]), good["ledger"],
                     {"pr:shop:7": None}),
                    (dict(good["rec"], stage=None), good["ledger"], good["sources"])):
            d = status.decide(*bad)
            self.assertEqual((d["v"], d["allowed"], codes(d["blockers"])),
                             (1, {"verified": False, "known_work": False}, ["unreadable"]), str(bad)[:80])
        self.assertFalse(status.readable({"v": 2, "allowed": {}, "blockers": []}))
        self.assertFalse(status.readable(None))

    def test_every_code_has_a_sentence_and_a_repair(self):
        for table, fields in ((status.BLOCKERS, 3), (status.LIMITS, 2)):
            for code, row in table.items():
                with self.subTest(code):
                    self.assertEqual(len(row), fields)
                    text, repair = row[-2].format(ref="ac1", detail="something"), row[-1]
                    self.assertRegex(text, r"^[A-Za-z].*[.g1]$")
                    self.assertTrue(repair)
        for code, (stops, *_rest) in status.BLOCKERS.items():
            self.assertTrue(set(stops) <= set(status.CLOSURES) and stops, code)

    def test_h06_shows_the_known_part_and_the_gap(self):
        d = decision("partial")
        self.assertEqual({k: d["scope"][k] for k in ("state", "label", "gaps")},
                         {"state": "partial", "label": "Full scope unconfirmed", "gaps": [GAP]})
        self.assertEqual({k: d["counts"][k] for k in ("applicable", "verified", "excluded", "failing", "stale", "open_checks")},
                         {"applicable": 1, "verified": 1, "excluded": 0, "failing": 0, "stale": 0, "open_checks": 1})
        self.assertEqual(d["checks"][0]["text"], UAT)
        self.assertEqual((d["blockers"][0]["ref"], d["blockers"][0]["text"], d["blockers"][0]["stops"]),
                         (status.check_id(UAT), 'A listed check is open: "Run the UAT checklist".', ["verified", "known_work"]))
        self.assertEqual(d["blockers"][1]["stops"], ["verified"], "a partial scope alone doesn't stop a close of known work")
        proof = d["criteria"][0]["proof"]
        self.assertEqual({k: proof[k] for k in ("kind", "actor", "at", "revision", "limits", "basis", "method")},
                         {"kind": "acceptance", "actor": "developer", "at": AT % 5, "revision": HEAD1,
                          "limits": "Chrome, two accounts", "basis": "self-reported", "method": "Changed the page twice"})

    def test_ids_come_from_the_exact_text(self):
        """Pinned: a list saved by any version keeps these IDs."""
        self.assertEqual(status.check_id("Run the UAT checklist"), "k_3257aee8b192f92970308cd3")
        old = {"checks": ["Run the UAT checklist", " two  spaces ", "Run the UAT checklist"], "at": AT % 1,
               "implementation": "not claimed"}
        got = status.listed(old)
        self.assertEqual([c["text"] for c in got], old["checks"], "the texts stay as they were saved")
        self.assertEqual(len({c["id"] for c in got}), 3, "the same text twice is two checks")
        self.assertEqual([c["optional"] for c in got], [False] * 3, "an earlier list is mandatory")
        self.assertEqual(got[0]["id"], status.listed({"checks": ["Another one", "Run the UAT checklist"]})[1]["id"])
        for nothing in (None, {}, {"checks": None}, []):
            self.assertEqual(status.listed(nothing), [])

    def test_the_smaller_copy_is_small_whatever_the_record_holds(self):
        """A surface may answer with 64 KiB. A record may hold 500 criteria, each with a reason of 2000 bytes."""
        size = lambda x: len(json.dumps(x, ensure_ascii=False).encode("utf-8"))  # noqa: E731
        many = [{"id": "ac%d" % i, "text": "Behavior %d" % i} for i in range(1, 501)]
        why = "ein längerer Grund " * 95
        few = many[:1] + [dict(c, excluded=True, rationale=why) for c in many[1:]]
        left = case(completeness="partial", criteria=few,
                    checks=["Check %d %s" % (i, "x" * 480) for i in range(50)], evidence=[saw("Saw it", ["ac1"])],
                    plan={"dispositions": {"ac%d" % i: {"state": "deferred", "reason": why[:900]} for i in range(1, 400)}})
        runs = captured("r1", "passed", 5, "python -m unittest")
        done = closed("verified", criteria=many, sources=dict(runs, **pull_request()),
                      evidence=[dict(ran("r1", [c["id"] for c in many]), label="python -m unittest")])
        done["sources"].update(captured("r1", "failed", 5, "python -m unittest"))
        for name, found, lost in (("left out", left, {"criteria": 450, "checks": 0}),
                                  ("taken back", done, {"criteria": 450, "contradicted": 480})):
            with self.subTest(name):
                d = status.decide(**found)
                small = status.trim(d, criteria=50, checks=50, others=20)
                self.assertLessEqual(size(small), 32768)
                self.assertLessEqual(size(status.trim(d)), 32768)
                self.assertEqual((small["digest"], small["allowed"], small["label"]), (d["digest"], d["allowed"], d["label"]))
                for key, least in lost.items():
                    self.assertGreaterEqual(small["more"].get(key, 0), least, key)
        d = status.decide(**left)
        self.assertEqual([(x["code"], len(x["ids"])) for x in d["scope"]["left_out"]], [("excluded", 499), ("deferred", 399)],
                         "many of one kind are one entry; their reasons stay in the requirements and the plan")
        self.assertEqual(status.trim(d)["scope"]["left_out"][0]["ids"][-2:], ["ac21", "and 479 more"])
        rows = status.trim(status.decide(**case(criteria=few, evidence=[saw("Saw it", ["ac1"])])))["criteria"]
        self.assertEqual((len(rows), len(rows[-1]["reason"])), (20, 500), "long texts are cut before entries are dropped")
        self.assertEqual(len(status.decide(**done)["closed"]["contradicted"]), 500)

    def test_a_smaller_copy_keeps_what_is_open_and_says_what_it_left_out(self):
        many = case(criteria=[{"id": "ac%d" % i, "text": "Behavior %d" % i} for i in range(1, 61)],
                    evidence=[ran("t1", ["ac%d" % i for i in range(1, 41)])], checks=["Check %d" % i for i in range(50)])
        d = status.decide(**many)
        small = status.trim(d)
        self.assertEqual((len(small["criteria"]), len(small["checks"]), len(small["blockers"])), (20, 20, 10))
        self.assertEqual({c["state"] for c in small["criteria"]}, {"unverified"})
        self.assertEqual(small["more"], {"criteria": 40, "checks": 30, "blockers": 61})
        self.assertEqual((small["digest"], small["allowed"], small["counts"]), (d["digest"], d["allowed"], d["counts"]))
        self.assertLess(len(json.dumps(small)), 20000)
        # A surface may hand over a copy it already took something out of, as in privacy mode.
        bare = dict({k: d[k] for k in ("digest", "allowed", "blockers")}, scope={"state": "partial"}, closed={"as": "known_work"})
        self.assertEqual((status.trim(bare)["scope"]["left_out"], status.trim(bare)["closed"]["limits"]), ([], []))

    def test_an_optional_check_stops_nothing_until_it_fails(self):
        row = dict(completeness="complete", evidence=BOTH_PROVED, checks=[UAT], optional=[EXPORT], sources=pull_request())
        d = status.decide(**case(**row))
        self.assertEqual((d["allowed"]["verified"], d["checks"][1]["state"], d["counts"]["open_checks"]), (True, "open", 0))
        self.assertIn('An optional check was not done: "Compare the old export".', [x["text"] for x in d["limits"]])
        base = d["baseline"]
        aside = {"check": status.check_id(EXPORT), "as": "not_needed", "reason": "The export is gone", "by": "developer",
                 "at": AT % 7, "baseline": base, "plan": PLAN, "context": HERE}
        d = status.decide(**case(check_dispositions=[aside], **row))
        got = d["checks"][1]
        self.assertEqual((got["state"], got["by"], got["at"], got["reason"]),
                         ("not_needed", "developer", AT % 7, "The export is gone"))
        self.assertIn("not_needed", codes(d["limits"]))
        for change, why in ((dict(baseline="b_other"), "the requirements changed since"),
                            (dict(plan="p_other"), "the plan changed since"),
                            (dict(context=dict(HERE, head=HEAD2)), "it was seen on commit " + HEAD2)):
            got = status.decide(**case(check_dispositions=[dict(aside, **change)], **row))
            self.assertEqual((got["checks"][1]["state"], got["allowed"]["verified"]), ("stale", True), why)
            self.assertIn(why, got["checks"][1]["reason"])
        failing = dict(row, evidence=BOTH_PROVED + [saw("The export differs", [], [EXPORT], outcome="failed", minute=8)])
        d = status.decide(**case(check_dispositions=[aside], **failing))
        self.assertEqual((d["checks"][1]["state"], codes(d["blockers"])[0], d["allowed"]["verified"]),
                         ("failing", "check_failing", False), "a reason never covers a failing result")

    def test_what_a_plan_leaves_out_is_named_and_narrows_nothing(self):
        """Wave 4: the rest of a split plan, and criteria the plan defers or accepts, are neither proof nor a smaller scope."""
        plan = {"part": {"of": "p_" + "2" * 64, "before": [], "remaining": ["importer", "badge"], "needs": {}},
                "dispositions": {"ac2": {"state": "deferred", "reason": "The importer comes later"},
                                 "ac1": {"state": "earlier", "reason": "Done in part one"}}}
        d = status.decide(**case(evidence=[ran("t1", ["ac1"])], sources=pull_request(), plan=plan))
        self.assertEqual([(x["code"], x["ids"], x["reason"]) for x in d["scope"]["left_out"]],
                         [("deferred", ["ac2"], "The importer comes later"),
                          ("plan_steps", ["importer", "badge"], "this plan is one part of it")])
        self.assertEqual((d["allowed"]["verified"], codes(d["blockers"])[0], d["counts"]["applicable"]),
                         (False, "criterion_unverified", 2), "a deferred criterion still needs its proof")
        self.assertIn("2 steps stay in the full plan", " ".join(x["text"] for x in d["limits"]))
        proved = status.decide(**case(evidence=BOTH_PROVED, sources=pull_request(), plan=plan))
        self.assertTrue(proved["allowed"]["verified"])
        self.assertIn("plan_part", codes(proved["limits"]))

    def test_excluded_and_removed_criteria_stay_visible(self):
        rows = [CRITERIA[0], dict(CRITERIA[1], excluded=True, rationale="Not in this release")]
        found = case(criteria=rows, evidence=[ran("t1", ["ac1"])], sources=pull_request())
        base = found["rec"]["baselines"][found["rec"]["baseline"]]
        base["lineage"] = {"removed": [{"id": "ac9", "text": "Print it", "source": "Jira"}], "reason": "Moved to ABC-1002"}
        d = status.decide(**found)
        self.assertEqual((d["counts"]["applicable"], d["counts"]["excluded"]), (1, 1))
        self.assertEqual((d["criteria"][1]["state"], d["criteria"][1]["reason"]), ("excluded", "Not in this release"))
        self.assertEqual([(x["code"], x["ids"], x["reason"]) for x in d["scope"]["left_out"]],
                         [("excluded", ["ac2"], "Not in this release"), ("removed", ["ac9"], "Moved to ABC-1002")])

    def test_a_changed_requirement_ends_the_claim_of_a_complete_scope(self):
        """Only its words count: Jira's status and update time change with every step of the ticket."""
        words = {"summary": "a" * 16, "description": "b" * 16}
        card = lambda **now: {"requirements:ABC-1001": {"id": "requirements:ABC-1001", "kind": "requirements",  # noqa: E731
                                                        "version": "f" * 16, "words": dict(words, **now)}}
        row = dict(SETTLED, checks=[])
        kept = {status.decide(**case(**row))["baseline"]: words}
        same = status.decide(**case(requirement_words=kept, **dict(row, sources=dict(pull_request(), **card()))))
        self.assertEqual((same["allowed"]["verified"], same["scope"]["state"]), (True, "complete"))
        self.assertEqual([c for c in codes(same["limits"]) if "requir" in c], [])
        other = dict(pull_request(), **card(description="c" * 16))
        new = status.decide(**case(requirement_words=kept, **dict(row, sources=other)))
        self.assertEqual((new["allowed"], new["scope"]["state"], new["scope"]["confirmed"]),
                         ({"verified": False, "known_work": True}, "partial", "complete"))
        self.assertEqual(new["blockers"][0]["text"], "The description in Jira changed after you confirmed these requirements.")
        old = status.decide(**case(**dict(row, sources=other)))
        self.assertTrue(old["allowed"]["verified"], "an older task never recorded the words: said, not guessed")
        self.assertIn("requirements_unclear", codes(old["limits"]))
        cut = {k: dict(v, cut=True) for k, v in kept.items()}
        long = status.decide(**case(requirement_words=cut, **dict(row, sources=dict(pull_request(), **card()))))
        self.assertIn("requirements_unclear", codes(long["limits"]), "the part that was never saved may have changed")
        none = status.decide(**case(**row))
        self.assertIn("requirements_unread", codes(none["limits"]))


def captured(tid, outcome="failed", minute=30, label="python -m unittest tests.test_export", head=HEAD1, location="/work/shop"):
    """A run the hook captured on the ticket, as companionevidence.sources gives it: nobody linked it to anything."""
    context = {k: v for k, v in (("head", head), ("location", location)) if v}
    return {"test:" + tid: {"id": "test:" + tid, "kind": "test", "source_ref": "tests:" + tid, "observed_at": AT % minute,
                            "outcome": outcome, "label": label, "origin": "captured", "version": "1" * 16,
                            **({"context": context} if context else {})}}


SAME = "python -m unittest tests.test_shop"  # what `ran` ran


class Later(unittest.TestCase):
    """What is recorded after the proof or after the closure, although nobody linked it."""

    def test_on_a_closed_task(self):
        """Read from the ticket's live records: the background run skips closed tasks and nothing here is saved."""
        done = FIXTURES["closed_verified"]
        uat = {"release:uat": {"id": "release:uat", "kind": "release", "outcome": "warn", "release_kind": "uat-verify",
                               "label": "Verify ABC-1001 on UAT"}}
        taken = {"test:t1": dict(captured("t1", "unknown", 4, SAME)["test:t1"])}
        again = dict(captured("t8"), **captured("t9", "passed", 31))
        for name, came, codes_, against, target in (
                ("nothing", {}, [], False, None),
                ("another command failed", captured("t8"), ["run_failed"], False, "awaiting_verification"),
                ("the command that proved it failed", captured("t8", label=SAME), ["criterion_failing"], True,
                 "awaiting_verification"),
                ("... with no context captured", captured("t8", label=SAME, head=None, location=None), ["criterion_failing"],
                 True, "awaiting_verification"),
                ("... on a later commit", captured("t8", label=SAME, head=HEAD2), ["run_failed"], False, "awaiting_verification"),
                ("it failed, then passed", again, [], False, None),
                ("in another checkout", captured("t8", label=SAME, location="/work/other"), [], False, None),
                ("before the closure", captured("t8", minute=11), [], False, None),
                ("a pull request was opened", pull_request(8, "open"), ["pr_open"], False, "pr_review"),
                ("a UAT reminder", uat, ["uat_open"], False, "awaiting_verification"),
                ("the run took it back", taken, ["criterion_stale"], True, "awaiting_verification"),
                ("a pull request and a failing run", dict(pull_request(8, "draft"), **captured("t8", label=SAME)),
                 ["criterion_failing", "pr_open"], True, "awaiting_verification")):
            with self.subTest(name):
                got = status.decide(**_with(done, sources=came))
                closed_ = got["closed"]
                since = closed_["contradicted"]
                self.assertEqual((codes(since), any(r["contradicts"] for r in since)), (codes_, against))
                suffix = " · a later result contradicts it" if against else " · something came in since" if codes_ else ""
                self.assertEqual(got["label"], "Completed · 2 criteria verified" + suffix)
                self.assertEqual((closed_["reopen"] or {}).get("target"), target)
                self.assertEqual((closed_["as"], closed_["label"], codes(got["blockers"])),
                                 ("verified", "Completed · 2 criteria verified", ["closed"]), "the closure stays as it was")
                self.assertIn("later_results", codes(closed_["limits"]), "what a closed task can't see is said")
        said = lambda **came: status.decide(**_with(done, **came))["closed"]["contradicted"][0]["text"]  # noqa: E731
        self.assertEqual(said(sources=pull_request(8, "open")), "Pull request #8 is open since the closure.")
        self.assertEqual(said(sources=uat), "A UAT reminder came in since the closure: Verify ABC-1001 on UAT")
        self.assertEqual(said(sources=captured("t8")), 'A test run recorded after the closure failed: '
                                                       '"python -m unittest tests.test_export". It is linked to no criterion.')
        self.assertIn("failed on commit " + HEAD2, said(sources=captured("t8", label=SAME, head=HEAD2)))
        self.assertIn("is now recorded as unknown", said(sources=taken))

    def test_on_an_open_task(self):
        """A later failure of the very command that proved it takes the proof away; another failing run is only named."""
        d = status.decide(**_with(FIXTURES["complete"], sources=captured("t8", label=SAME)))
        self.assertEqual((d["allowed"]["verified"], codes(d["blockers"])[0]), (False, "criterion_failing"))
        self.assertEqual((d["criteria"][0]["reason"], d["criteria"][0]["evidence"]),
                         ("the same command failed in a later run", ["test:t1", "test:t8"]))
        fixed = dict(captured("t8", label=SAME), **captured("t9", "passed", 31, SAME))
        self.assertTrue(status.decide(**_with(FIXTURES["complete"], sources=fixed))["allowed"]["verified"], "it passes again")
        for earlier in (captured("t8", minute=3, label=SAME), captured("t8", label=SAME, head=HEAD2),
                        captured("t8", label=SAME, location="/work/other")):
            self.assertTrue(status.decide(**_with(FIXTURES["complete"], sources=earlier))["allowed"]["verified"])
        cut = common.truncate("python -m unittest " + "tests.test_shop " * 20, 200)  # they may differ where they were cut
        long = case(**dict(SETTLED, evidence=[ran("t1", ["ac1", "ac2"], [UAT], label=cut)]))
        d = status.decide(**_with(long, sources=captured("t8", label=cut)))
        self.assertEqual((d["allowed"]["verified"], "run_failed" in codes(d["limits"])), (True, True))
        other = status.decide(**_with(FIXTURES["complete"], sources=captured("t8")))
        self.assertTrue(other["allowed"]["verified"])
        self.assertIn('linked to no criterion: "python -m unittest tests.test_export".',
                      " ".join(x["text"] for x in other["limits"]))
        before = status.decide(**_with(FIXTURES["complete"], sources=captured("t8", minute=2)))
        self.assertNotIn("run_failed", codes(before["limits"]), "older than the proof")

    def test_a_newer_pass_elsewhere_cannot_clear_a_failure_here(self):
        failed = captured("t8", label=SAME)
        for place in ({"head": HEAD2}, {"location": "/work/other"}):
            with self.subTest(place):
                runs = {**failed, **captured("t9", "passed", 31, SAME, **place)}
                task = _with(FIXTURES["complete"], sources=runs)
                decision = status.decide(**task)
                self.assertFalse(decision["allowed"]["verified"])
                self.assertEqual(decision["criteria"][0]["evidence"], ["test:t1", "test:t8"])
                ledger = status.standing(task["rec"]["evidence"], task["sources"], HERE)
                self.assertEqual(next(r["outcome"] for r in ledger if r["id"] == "test:t1"), "failed")
                closed = status.decide(**_with(FIXTURES["closed_verified"], sources=runs))
                self.assertEqual(codes(closed["closed"]["contradicted"]), ["criterion_failing"])

    def test_a_ci_check_is_compared_within_its_pull_request(self):
        run = lambda n, outcome, minute, pr=7: {"ci:github:shop:%d:1" % n: {  # noqa: E731
            "id": "ci:github:shop:%d:1" % n, "kind": "ci", "source_ref": "git:shop:pr:%d:ci:%d" % (pr, n), "outcome": outcome,
            "label": "build (attempt %d)" % (1 if n == 1 else 2), "observed_at": AT % minute, "context": {"head": HEAD1}}}
        first = run(1, "passed", 4)["ci:github:shop:1:1"]
        proof = dict(first, context=HERE, baseline=None, criteria=["ac1", "ac2"], steps=[], coverage="complete",
                     mapped_by="developer")
        found = case(evidence=[proof], sources=dict(pull_request(), **run(1, "passed", 4)))
        self.assertTrue(status.decide(**found)["allowed"]["verified"])
        elsewhere = status.decide(**_with(found, sources=run(2, "failed", 9, pr=8)))
        self.assertTrue(elsewhere["allowed"]["verified"], "another pull request's check")
        d = status.decide(**_with(found, sources=run(2, "failed", 9)))
        self.assertEqual((d["allowed"]["verified"], d["criteria"][0]["reason"]), (False, "the same check failed in a later run"))
        newer = run(3, "passed", 10)
        newer["ci:github:shop:3:1"]["context"]["head"] = HEAD2
        d = status.decide(**_with(found, sources={**run(2, "failed", 9), **newer}))
        self.assertFalse(d["allowed"]["verified"])


# ---------------------------------------------------------------- the real actions

class Closing(Base):
    """A real task in verification and the actions a surface sends."""

    def again(self):
        self.tearDown()
        self.doCleanups()
        self.setUp()

    def ready(self, scope="complete", checks=(UAT,), optional=(), n=1):
        rec = self.observe(self.started(n=n, scope=scope))
        more = {"optional": list(optional)} if optional else {}
        return companion.request_verification(rec["id"], rec["revision"], list(checks), **more)

    def saw(self, rec, text="Changed the page twice", criteria=(), checks=(), outcome="passed", head=HEAD1, **more):
        return self.map(rec, criteria=list(criteria), checks=[status.check_id(c) for c in checks], coverage="complete",
                        manual=dict(kind="acceptance", outcome=outcome, text=text, revision=head, limits="Chrome only"), **more)

    def proved(self, scope="complete", checks=(UAT,), n=1):
        """Everything known is proved and settled; no pull request."""
        return self.saw(self.ready(scope, checks, n=n), criteria=["ac%d" % i for i in range(1, n + 1)], checks=checks)

    def close(self, rec, decision="I checked what is listed", **more):
        more.setdefault("pr_not_required", "Local training task")
        return companion.complete(rec["id"], rec["revision"], decision, **more)

    def known(self, rec, **more):
        return self.close(rec, closing="known_work", **dict({"rationale": "The ticket's text is cut"}, **more))

    def refused(self, code, fn, only=None):
        """`fn` is refused with `code`, nothing is saved, and with `only` nothing else stops the closure."""
        before = self.records()
        with self.assertRaises(status.Refused) as caught:
            fn()
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        if only is not None:
            self.assertEqual(codes(caught.exception.blockers), only)
        self.assertEqual(self.records(), before, "a refusal saves nothing")
        return caught.exception

    def records(self):
        out = {}
        for path in self.files():
            if not path.endswith(".writer.lock"):
                with open(path, "rb") as f:
                    out[path] = f.read()
        return out

    def seen(self, rec):
        return companion.resume(rec["id"])["closure"]

    def run_on_ticket(self, tid, outcome="failed", label="python -m unittest tests.test_export", **context):
        """A run the hook captured: with the commit and the folder at most, never linked."""
        tk = self.tk()
        tk["tests"][tid] = {"id": tid, "at": self.stamp(), "day": "2026-11-08", "session": "sess-9", "command": label,
                            "status": outcome, **({"context": context} if context else {})}
        common.write_json(store.ticket_path("ABC-1001"), tk)


class AC01NarrowClosure(Closing):
    def test_h06_the_generic_completion_is_refused_and_the_narrow_one_is_labelled(self):
        rec = self.saw(self.ready("partial"), criteria=["ac1"])
        d = self.seen(rec)
        self.assertEqual(d["label"], "1 known criterion verified · full scope unconfirmed · 1 check open")
        self.refused("check_open", lambda: self.close(rec), ["check_open", "scope_partial"])
        self.assertTrue(str(self.refused("check_open", lambda: self.known(rec), ["check_open"])).startswith("Not closed. Open"))
        rec = self.saw(rec, "Went through the list", checks=[UAT])
        self.refused("scope_partial", lambda: self.close(rec), ["scope_partial"])
        self.refused("rationale_missing", lambda: self.known(rec, rationale=" - "))
        rec = self.known(rec, decision="The filter part is done", rationale="The export waits for ABC-1002")
        kept = rec["completions"][-1]["closure"]
        self.assertEqual((rec["stage"], kept["as"], kept["rationale"], kept["label"]),
                         ("completed", "known_work", "The export waits for ABC-1002",
                          "Known work closed · 1 known criterion verified · full scope unconfirmed"))
        self.assertIn("scope_partial", codes(kept["limits"]))
        self.assertIn("no_pull_request", codes(kept["limits"]))

        shown = self.seen(rec)
        self.assertEqual((shown["closed"]["as"], shown["label"], shown["allowed"]),
                         ("known_work", kept["label"], {"verified": False, "known_work": False}))
        self.assertEqual(workflowstore.slim(workflowstore.load(rec["id"]))["closed"],
                         {"as": "known_work", "at": rec["completions"][-1]["at"], "label": kept["label"]})
        out = companion.rollup("ABC-1001")
        self.assertEqual((out["complete"], out["completed"], out["label"]),
                         (False, 0, "0 of 1 repositories completed; 1 closed for known work only, full scope unconfirmed"))
        self.assertEqual((rec["owner"], execution._held(dict(rec, id="w_" + "f" * 64))), (None, False),
                         "the working tree is free")
        self.assertEqual(rec["history"][-1]["note"], "known work closed by explicit decision; the full scope is not confirmed")

    def test_an_unavailable_scope_closes_known_work_only(self):
        rec = self.proved("unavailable")
        self.refused("scope_unavailable", lambda: self.close(rec), ["scope_unavailable"])
        rec = self.known(rec, rationale="Jira can't be reached; these are my own criteria")
        self.assertEqual(self.seen(rec)["label"], "Known work closed · 1 known criterion verified · requirements unavailable")
        self.assertIn("scope_unavailable", codes(rec["completions"][-1]["closure"]["limits"]))

    def test_a_reason_and_a_closure_belong_together(self):
        rec = self.proved("complete")
        self.refused("rationale_unexpected", lambda: self.close(rec, rationale="Something stays open"))
        self.refused("scope_complete", lambda: self.known(rec), ["scope_complete"])
        for other in ("done", None, "", ["verified"], True):
            self.refused("closure_unknown", lambda: self.close(rec, closing=other))


class AC02FullClosure(Closing):
    def test_it_still_finishes_with_a_merged_pull_request_or_a_reason(self):
        rec = self.proved(n=2)
        self.pr(state="merged", head=HEAD1)
        rec = self.close(rec, pr_not_required=None)
        done = rec["completions"][-1]
        self.assertEqual((rec["stage"], done["pr"], done["closure"]["as"], done["closure"]["label"]),
                         ("completed", {"merged": ["pr:scratch:7"]}, "verified", "Completed · 2 criteria verified"))
        self.assertNotIn("no_pull_request", codes(done["closure"]["limits"]))
        self.assertEqual(companion.rollup("ABC-1001")["label"], "1 of 1 repositories completed")
        self.again()
        rec = self.close(self.proved(), pr_not_required="Configuration-only repo")
        self.assertEqual((rec["stage"], rec["completions"][-1]["pr"]), ("completed", {"not_required": "Configuration-only repo"}))

    def test_each_gap_alone_stops_it(self):
        """Everything is in order but one thing, and exactly that one is named."""
        uat = {"reminders": [{"id": "uat-verify:scratch", "kind": "uat-verify", "severity": "warn", "text": "Verify it on UAT"}]}
        excluded = [{"id": "ac1", "text": "Expected behavior 1", "excluded": True, "rationale": "Not in this release"}]

        def no_criteria():
            with mock.patch("tests.test_companion_state.criteria", lambda n: excluded):
                return self.saw(self.ready(), checks=[UAT])
        for code, build, more in (
                ("scope_partial", lambda: self.proved("partial"), {}),
                ("scope_unavailable", lambda: self.proved("unavailable"), {}),
                ("no_criteria", no_criteria, {}),
                ("criterion_unverified", lambda: self.saw(self.ready(n=2), criteria=["ac1"], checks=[UAT]), {}),
                ("criterion_partial", lambda: self.map(self.saw(self.ready(), checks=[UAT]), criteria=["ac1"], coverage="partial",
                                                       manual=dict(kind="acceptance", outcome="passed", text="Looked at one page",
                                                                   revision=HEAD1, limits="One page")), {}),
                ("criterion_failing", lambda: self.saw(self.proved(), "Page three loses it", ["ac1"], outcome="failed"), {}),
                ("check_open", lambda: self.saw(self.ready(), criteria=["ac1"]), {}),
                ("check_failing", lambda: self.saw(self.proved(), "Item four fails", checks=[UAT], outcome="failed"), {}),
                ("pr_open", lambda: (self.proved(), self.pr(state="open"))[0], {}),
                ("pr_open", lambda: (self.proved(), self.pr(number=7, state="merged"), self.pr(number=8, state="draft"))[0], {}),
                ("uat_open", lambda: (self.proved(), self.put(release=uat))[0], {}),
                ("pr_reason_missing", self.proved, {"pr_not_required": None}),
                ("pr_reason_missing", self.proved, {"pr_not_required": "  - "}),
                ("pr_reason_missing", lambda: (self.proved(), self.pr(state="closed"))[0], {"pr_not_required": ""})):
            with self.subTest(code):
                self.again()
                rec = build()
                self.refused(code, lambda: self.close(rec, **more), [code])
                self.assertEqual(companion.get(rec["id"])["stage"], "awaiting_verification")

    def test_the_decision_itself_is_never_assumed(self):
        rec = self.proved()
        for nothing in (None, "", "   ", "...", 7, ["Done"]):
            self.refused("decision_missing", lambda: self.close(rec, decision=nothing))
        early = self.started("ABC-1002", self.repo_b, sid="sess-b")
        self.assertEqual(self.refused("wrong_stage", lambda: self.close(early)).args[0],
                         "complete only from verification or PR review; the task is in_development")

    def test_the_state_of_the_code_must_be_recorded(self):
        """The page's form records commit, branch and working tree only: then nothing can apply, and the answer says why."""
        rec = self.started(scope="complete")
        rec = companion.observe_context(rec["id"], rec["revision"], {"head": HEAD1, "worktree": "clean"})
        rec = companion.request_verification(rec["id"], rec["revision"], [UAT])
        rec = self.saw(rec, criteria=["ac1"], checks=[UAT])
        exc = self.refused("context_unknown", lambda: self.close(rec), ["context_unknown", "criterion_unverified", "check_open"])
        self.assertIn("missing: configuration and environment", str(exc))
        self.assertIn("missing in the result: configuration and environment", self.seen(rec)["criteria"][0]["reason"])
        rec = self.saw(self.observe(rec), "Once more", criteria=["ac1"], checks=[UAT])
        self.assertEqual(self.close(rec)["stage"], "completed")


class AC03FreshProof(Closing):
    def test_a_changed_revision_and_the_way_back(self):
        rec = companion.verify(*(lambda r: (r["id"], r["revision"]))(self.proved()))
        first = json.dumps(rec["verifications"][0], sort_keys=True)
        rec = self.observe(rec, HEAD2)
        why = "it was seen on commit %s, the current one is %s" % (HEAD1, HEAD2)
        d = self.seen(rec)
        self.assertEqual([(d[k][0]["state"], d[k][0]["reason"], d[k][0]["was"]["revision"]) for k in ("criteria", "checks")],
                         [("stale", why, HEAD1)] * 2, "each says why, and what had proved it")
        self.refused("criterion_stale", lambda: self.close(rec), ["criterion_stale", "check_stale"])
        rec = self.saw(rec, "Changed the page on the new commit", ["ac1"], [UAT], head=HEAD2)
        rec = self.close(rec)
        self.assertEqual((rec["stage"], len(rec["evidence"])), ("completed", 2))
        self.assertEqual(json.dumps(rec["verifications"][0], sort_keys=True), first, "history stays")

    def test_a_conflicting_result_is_not_outvoted(self):
        rec = self.saw(self.proved(), "Page three loses it", ["ac1"], outcome="failed")
        rec = self.saw(rec, "Now it stays", ["ac1"])
        reason = self.seen(rec)["criteria"][0]["reason"]
        self.assertEqual(reason, 'a result on the current state failed ("Page three loses it"); '
                                 "a passing one doesn't outweigh it")
        self.refused("criterion_failing", lambda: self.close(rec, decision="I looked again and it is fine"))

    def test_a_run_whose_record_changed_backs_nothing(self):
        rec = self.ready()
        self.captured_test(rec, "t1")
        rec = self.map(rec, evidence="test:t1", criteria=["ac1"], checks=[status.check_id(UAT)], coverage="complete")
        self.assertTrue(self.seen(rec)["allowed"]["verified"])
        for outcome, code in (("unknown", "criterion_stale"), ("failed", "criterion_failing")):
            self.captured_test(rec, "t1", status=outcome)
            self.refused(code, lambda: self.close(rec))
            self.assertEqual(self.seen(rec)["checks"][0]["reason"], "the run it came from is now recorded as " + outcome)

    def test_a_later_failure_of_the_same_command_takes_the_proof_away(self):
        rec = self.ready()
        self.captured_test(rec, "t1")
        rec = self.map(rec, evidence="test:t1", criteria=["ac1"], checks=[status.check_id(UAT)], coverage="complete")
        self.advance(minutes=3)
        self.run_on_ticket("t2", label="python -m unittest tests.test_shop")
        self.refused("criterion_failing", lambda: self.close(rec))
        self.advance(minutes=3)
        self.run_on_ticket("t3", "passed", label="python -m unittest tests.test_shop")
        self.assertEqual(self.close(rec)["stage"], "completed")

    def test_the_ledger_and_the_decision_never_disagree(self):
        """What the pages list, what a recheck saves and what a closure may claim, about a linked run that no longer holds."""
        rec = self.ready()
        self.captured_test(rec, "t1")
        rec = self.map(rec, evidence="test:t1", criteria=["ac1"], checks=[status.check_id(UAT)], coverage="complete")
        pinned = json.dumps(rec["evidence"], sort_keys=True)

        def told():
            led, res = evidence.ledger(rec, companion.context(rec), self.stamp()), companion.resume(rec["id"])
            return (led["rows"][0]["status"], led["measures"]["functional_verification"]["percent"],
                    res["measures"]["functional_verification"]["percent"], res["closure"]["criteria"][0]["state"])
        self.assertEqual(told(), ("Verified", 100.0, 100.0, "verified"))
        for outcome, said in (("unknown", ("Unverified", 0.0, 0.0, "stale")), ("failed", ("Missing", 0.0, 0.0, "failing"))):
            self.captured_test(rec, "t1", status=outcome)
            self.assertEqual(told(), said)
            rec = companion.verify(rec["id"], rec["revision"])
            row = rec["verifications"][-1]["rows"][0]
            self.assertEqual((row["status"], row["evidence"][0]["outcome"], row["invalidation"]),
                             (said[0], outcome, "the run it came from is now recorded as " + outcome), "the reason is recorded")
        self.captured_test(rec, "t1")
        self.advance(minutes=3)
        self.run_on_ticket("t2", label="python -m unittest tests.test_shop")
        self.assertEqual(told(), ("Missing", 0.0, 0.0, "failing"))
        self.assertEqual(json.dumps(rec["evidence"], sort_keys=True), pinned, "the saved copy stays as it was linked")

    def test_e8_a_new_requirement_asks_for_a_new_look_at_everything(self):
        rec = self.proved("partial")
        self.assertTrue(self.seen(rec)["allowed"]["known_work"])
        rec = companion.pause(rec["id"], rec["revision"], "A requirement was added")
        rows = [{"id": "ac1", "text": "Expected behavior 1"}, {"text": "The count is shown"}]
        rec = execution.requirements(rec["id"], rec["revision"], rows, "partial", "Added in the review")
        d = self.seen(rec)
        self.assertEqual(d["label"], "0 of 2 known criteria verified · 1 out of date · full scope unconfirmed · 1 check open")
        self.assertEqual([(c["id"], c["state"], c["reason"]) for c in d["criteria"]],
                         [("ac1", "stale", "its proof belongs to earlier requirements"),
                          ("ac2", "unverified", "no result is recorded for it")])
        self.assertEqual((d["checks"][0]["state"], d["checks"][0]["reason"]), ("stale", "the requirements changed since"))
        self.assertEqual(len(rec["evidence"]), 1, "the earlier result stays on record")

    def test_another_plan_asks_for_the_listed_checks_again(self):
        rec = self.proved()
        plan = dict(rec["plans"][rec["approved_plan"]], text="Another way", id="p_" + "9" * 64)
        rec["plans"][plan["id"]] = plan
        rec["approved_plan"] = plan["id"]
        rec = workflowstore.save(rec, rec["revision"], companion.authorize)
        d = self.seen(rec)
        self.assertEqual((d["criteria"][0]["state"], d["checks"][0]["state"], d["checks"][0]["reason"]),
                         ("verified", "stale", "the plan changed since"), "a criterion belongs to no plan")
        self.refused("check_stale", lambda: self.close(rec), ["check_stale"])

    def test_one_run_never_promotes_a_criterion_it_covers_in_part(self):
        """On the base, linking the run to ac2 as complete also turned the partial ac1 into a verified one."""
        rec = self.ready(n=2)
        self.captured_test(rec, "t1")
        rec = self.map(rec, evidence="test:t1", criteria=["ac1"], coverage="partial")
        rec = self.map(rec, evidence="test:t1", criteria=["ac2"], coverage="complete")
        states = lambda: {c["id"]: c["state"] for c in self.seen(rec)["criteria"]}  # noqa: E731
        self.assertEqual(states(), {"ac1": "partial", "ac2": "verified"})
        rec = self.map(rec, evidence="test:t1", criteria=["ac1"], coverage="complete")
        self.assertEqual(states(), {"ac1": "verified", "ac2": "verified"})
        rec = self.map(rec, evidence="test:t1", criteria=["ac2"], coverage="partial")
        self.assertEqual(states(), {"ac1": "verified", "ac2": "partial"}, "and taking one back leaves the other")
        rec = self.map(rec, evidence="test:t1", steps=["one"])
        self.assertEqual(states(), {"ac1": "verified", "ac2": "partial"}, "a step says nothing about the criteria")


class AC04OnlyResults(Closing):
    def test_a_score_a_statement_a_step_a_merge_and_jira_verify_nothing(self):
        rec = self.ready()
        rec = companion.action({"action": "manual_assessment", "workflow": rec["id"], "revision": rec["revision"],
                                "plan_id": rec["approved_plan"], "classifications": {"ac1": "Covered"}, "note": "All covered"})
        said = {"id": "d1", "kind": "decision", "title": "Claude reports it is done and verified", "date": "2026-11-08"}
        self.put(items=dict(self.tk()["items"], d1=said),
                 commits={"c1": {"sha": "c1", "subject": "ABC-1001 done", "date": self.stamp(), "repo_name": "scratch"}})
        self.pr(state="merged", head=HEAD1)
        common.write_json(common.hp("data", "jira", "ABC-1001.json"),
                          {"key": "ABC-1001", "fetched_at": self.stamp(), "card": {"summary": "Filter", "status": "Done"}})
        for source in ("decision:d1", "commit:c1", "pr:scratch:7"):
            rec = self.map(rec, evidence=source, criteria=["ac1"], coverage="complete")
            self.refused("check_not_proof", lambda: self.map(rec, evidence=source, checks=[status.check_id(UAT)]))
        looked = dict(kind="code_inspection", outcome="passed", text="The filter is in the diff", revision=HEAD1,
                      limits="Read only")
        rec = self.map(rec, steps=["one"], criteria=["ac1"], coverage="complete", manual=looked)
        self.refused("check_not_proof", lambda: self.map(rec, checks=[status.check_id(UAT)], manual=looked))
        d = self.seen(rec)
        self.assertEqual((companion.resume(rec["id"])["measures"]["plan_coverage"]["percent"],
                          companion.resume(rec["id"])["progress"]["completed"]), (100.0, ["one"]))
        self.assertEqual((d["counts"]["verified"], d["counts"]["open_checks"], d["criteria"][0]["reason"]),
                         (0, 1, "no result is recorded for it"))
        self.refused("criterion_unverified", lambda: self.close(rec, decision="Everything is verified, Jira says Done"),
                     ["criterion_unverified", "check_open"])

    def test_your_own_acceptance_stays_visible_with_all_its_facts(self):
        rec = self.saw(self.ready(), "Opened the list in two browsers", ["ac1"], [UAT])
        self.advance(minutes=2)
        rec = self.map(rec, criteria=["ac1"], coverage="complete", manual=dict(
            kind="acceptance", outcome="passed", text="Changed the page twice", revision=HEAD1, limits="Chrome only",
            actor="Reviewer"))
        want = {"kind": "acceptance", "actor": "Reviewer", "at": self.stamp(), "revision": HEAD1, "basis": "self-reported",
                "method": "Changed the page twice", "limits": "Chrome only"}
        proof = self.seen(rec)["criteria"][0]["proof"]
        self.assertEqual({k: proof[k] for k in want}, want)
        rec = self.close(rec)
        check = rec["completions"][-1]["closure"]["checks"][0]
        self.assertEqual((check["by"], check["at"], check["proof"]["method"], check["proof"]["limits"]),
                         ("developer", self.stamp(minutes=-2), "Opened the list in two browsers", "Chrome only"))
        self.assertIn("Your own observation is the proof of 1 criterion and 1 listed check, not a captured run.",
                      [x["text"] for x in self.seen(rec)["closed"]["limits"]])
        for missing in (dict(limits="-"), dict(text=" . "), dict(revision="latest"), dict(outcome="ok")):
            with self.assertRaises(ValueError):
                self.map(rec, checks=[status.check_id(UAT)], manual=dict(dict(
                    kind="acceptance", outcome="failed", text="It fails", revision=HEAD1, limits="Chrome"), **missing))

    def test_an_optional_check_needs_a_result_or_a_reason_and_a_mandatory_one_a_result(self):
        rec = self.saw(self.ready(optional=[EXPORT]), criteria=["ac1"], checks=[UAT])
        aside = lambda *checks, **more: self.map(rec, checks=[status.check_id(c) for c in checks],  # noqa: E731
                                                 **dict({"not_needed": "The export is gone"}, **more))
        self.refused("check_mandatory", lambda: aside(UAT))
        self.refused("check_mandatory", lambda: aside(EXPORT, UAT))
        self.refused("check_reason_missing", lambda: aside(EXPORT, not_needed=" -- "))
        self.refused("check_unknown", lambda: aside("Something else"))
        self.refused("check_unknown", lambda: aside())
        self.refused("check_unknown", lambda: aside(EXPORT, "Something else"))
        self.refused("check_unknown", lambda: self.saw(rec, criteria=["ac1"], checks=["Something else"]))  # not saved in part
        for mixed in (dict(criteria=["ac1"]), dict(steps=["one"]), dict(evidence="test:t1"), dict(coverage="complete"),
                      dict(manual={"kind": "acceptance"})):
            self.refused("mapping_mixed", lambda: aside(EXPORT, **mixed))
        rec = self.saw(rec, "The export differs", checks=[EXPORT], outcome="failed")
        self.refused("check_failing", lambda: aside(EXPORT))
        self.refused("check_failing", lambda: self.close(rec), ["check_failing"])
        self.again()
        rec = self.saw(self.ready(optional=[EXPORT]), criteria=["ac1"], checks=[UAT])
        rec = aside(EXPORT)
        row = rec["check_dispositions"][-1]
        self.assertEqual((row["as"], row["reason"], row["by"], row["at"]),
                         ("not_needed", "The export is gone", "developer", self.stamp()))
        self.assertEqual((row["baseline"], row["plan"], row["context"]["head"]), (rec["baseline"], rec["approved_plan"], HEAD1))
        rec = self.close(rec)
        self.assertEqual([c["state"] for c in rec["completions"][-1]["closure"]["checks"]], ["verified", "not_needed"])
        self.refused("check_closed", lambda: aside(EXPORT))
        self.refused("check_closed", lambda: self.saw(rec, "Once more", checks=[UAT]))
        self.assertEqual(self.saw(rec, "It fails now", checks=[UAT], outcome="failed")["stage"], "completed")

    def test_listed_checks_never_leave_the_list_without_a_result(self):
        rec = self.saw(self.ready(checks=[UAT, "Read the log"], optional=[EXPORT]), checks=["Read the log"])
        self.assertEqual(rec["verification_request"]["checks"], [UAT, "Read the log", EXPORT])
        rec = companion.pause(rec["id"], rec["revision"], "More work")
        rec["resume_stage"], rec["stage"] = "in_development", "in_development"  # back in development through a continuation
        rec = workflowstore.save(rec, rec["revision"], companion.authorize)
        ask = lambda checks, optional=None: companion.request_verification(rec["id"], rec["revision"], checks,  # noqa: E731
                                                                           optional=optional)
        self.refused("check_mandatory", lambda: ask(["New one"], [UAT]))
        self.refused("checks_too_many", lambda: ask(["Check %d" % i for i in range(48)]))
        self.refused("check_repeated", lambda: ask(["New one"], ["New one"]))
        self.refused("check_blank", lambda: ask(["New one", " ... "]))
        for nothing in ([], None, "New one", {"a": 1}):
            self.refused("checks_missing", lambda: ask(nothing))
        self.refused("checks_missing", lambda: ask(["New one"], "Compare the old export"))
        rec = ask(["New one"], ["Take a screenshot"])
        d = self.seen(rec)
        self.assertEqual([(c["text"], c["optional"], c["state"]) for c in d["checks"]],
                         [("New one", False, "open"), ("Take a screenshot", True, "open"), (UAT, False, "open"),
                          ("Read the log", False, "verified"), (EXPORT, True, "open")])
        self.assertEqual(rec["verification_request"]["earlier"], [status.check_id(c) for c in (UAT, "Read the log", EXPORT)])


def older(rec, **change):
    """A record as b5a1203 wrote it: no field this version added, and its completion without what it rests on."""
    out = {k: v for k, v in rec.items() if k not in ("reopenings", "check_dispositions", "requirement_words")}
    out = json.loads(json.dumps(out))
    for done in out["completions"]:
        done.pop("closure", None)
    if out["verification_request"]:
        out["verification_request"] = {k: out["verification_request"][k] for k in ("checks", "at", "implementation")}
    for e in out["evidence"]:
        e.pop("checks", None)
    out.update(change)
    return workflowstore.save(out, out["revision"], lambda r: None)


class AC05History(Closing):
    def finished(self, scope="partial"):
        """H06 as the earlier version left it: completed, with a listed check that nothing settled."""
        rec = self.proved(scope)
        done = self.known(rec) if scope == "partial" else self.close(rec)
        return older(done)

    def test_an_earlier_completion_is_shown_as_what_it_was(self):
        rec = self.finished()
        raw = self.records()
        for _ in range(3):
            d = self.seen(rec)
        self.assertEqual((d["closed"]["as"], d["label"]), ("earlier_rule", EXPECTED["closed_earlier"][2]))
        self.assertEqual(codes(d["closed"]["limits"]), ["earlier_rule", "scope_partial", "earlier_checks", "later_results"])
        self.assertEqual(self.records(), raw, "reading rewrites nothing")
        self.assertEqual(companion.rollup("ABC-1001")["label"], "1 of 1 repositories completed; 1 under the earlier rule")
        blank = older(companion.get(rec["id"]), completions=[], verifications=[])  # a finished task without a word about it
        self.assertEqual(self.seen(blank)["label"], "Completed under the earlier rule · what was checked is not recorded")
        self.assertIn("earlier_unknown", codes(self.seen(blank)["closed"]["limits"]))

    def test_a_new_claim_needs_a_reopening_and_a_new_review(self):
        rec = self.finished("complete")
        before = json.dumps(rec["completions"], sort_keys=True)
        self.refused("wrong_stage", lambda: self.close(rec))
        self.refused("explanation_missing", lambda: companion.reopen(rec["id"], rec["revision"], "awaiting_verification", " "))
        self.refused("target_unknown", lambda: companion.reopen(rec["id"], rec["revision"], "new", "Again"))
        rec = companion.reopen(rec["id"], rec["revision"], "awaiting_verification", "UAT reported a regression")
        self.assertEqual(json.dumps(rec["completions"], sort_keys=True), before, "the earlier decision stays byte for byte")
        self.refused("not_closed", lambda: companion.reopen(rec["id"], rec["revision"], "awaiting_verification", "Again"))
        self.assertEqual((rec["reopenings"][-1]["closed_as"], rec["reopenings"][-1]["reason"]),
                         ("earlier_rule", "UAT reported a regression"))
        exc = self.refused("review_again", lambda: self.close(rec), ["review_again", "check_open"])
        self.assertIn('The reason was: "UAT reported a regression"', str(exc))
        rec = companion.verify(rec["id"], rec["revision"])
        self.refused("check_open", lambda: self.close(rec), ["check_open"])
        rec = self.close(self.saw(rec, checks=[UAT]), decision="Checked again")
        self.assertEqual(len(rec["completions"]), 2)
        self.assertEqual(json.dumps(rec["completions"][:1], sort_keys=True), before)
        self.assertEqual(self.seen(rec)["closed"]["as"], "verified")

    def test_from_known_work_to_a_full_completion(self):
        """The long way round has no dead end: the rest of the ticket becomes known, and everything is proved for it again."""
        rec = self.known(self.proved("partial"))
        rec = companion.reopen(rec["id"], rec["revision"], "paused", "The full text is readable now")
        rows = [{"id": "ac1", "text": "Expected behavior 1"}, {"text": "The count is shown"}]
        rec = execution.requirements(rec["id"], rec["revision"], rows, "complete", "Read the whole ticket")
        rec = companion.save_plan(rec["id"], rec["revision"], plan_body([
            {"id": "count", "text": "Show the count", "criteria": ["ac1", "ac2"]}]))
        found = companion.resume(rec["id"])
        rec = execution.approve_continuation(rec["id"], rec["revision"], found["id"], True, "copy", plan_id=rec["child_plan"])
        self.advance(minutes=2)
        rec = self.associate(rec, "sess-2")
        rec = companion.request_verification(rec["id"], rec["revision"], ["Count the rows"])
        d = self.seen(rec)
        self.assertEqual([(c["text"], c["state"], c["reason"]) for c in d["checks"]],
                         [("Count the rows", "open", ""), (UAT, "stale", "the requirements changed since")])
        self.assertEqual((d["blockers"][0]["code"], d["reopened"]["closed_as"]), ("review_again", "known_work"))
        rec = companion.verify(rec["id"], rec["revision"])
        rec = self.saw(rec, "Checked the whole list", ["ac1", "ac2"], ["Count the rows", UAT])
        rec = self.close(rec)
        self.assertEqual([c["closure"]["as"] for c in rec["completions"]], ["known_work", "verified"])
        self.assertEqual(self.seen(rec)["label"], "Completed · 2 criteria verified")

    def test_a_reopening_by_the_earlier_version_asks_for_the_same_review(self):
        rec = self.finished("complete")
        self.advance(minutes=1)
        companion.move(rec, "awaiting_verification", "reopen", "Reported by QA")
        rec = older(rec)
        d = self.seen(rec)
        self.assertEqual((d["reopened"]["reason"], d["reopened"]["reviewed"], codes(d["blockers"])[0]),
                         ("Reported by QA", False, "review_again"))
        self.advance(minutes=1)
        self.assertTrue(self.seen(companion.verify(rec["id"], rec["revision"]))["reopened"]["reviewed"])

    def test_a_recheck_asks_nothing_of_a_closed_task(self):
        rec = self.finished("complete")
        self.assertEqual(rec["next_action"], "View completion evidence")
        rec = companion.verify(rec["id"], rec["revision"])
        self.assertEqual((rec["stage"], rec["next_action"]), ("completed", "View completion evidence"))

    def test_an_old_open_task_goes_on_with_its_old_list(self):
        rec = self.saw(self.ready(checks=[UAT, "Read the log"]), criteria=["ac1"])
        rec = older(rec)
        d = self.seen(rec)
        self.assertEqual([(c["id"], c["text"], c["state"], c["optional"]) for c in d["checks"]],
                         [(status.check_id(t), t, "open", False) for t in (UAT, "Read the log")])
        rec = self.saw(rec, checks=[UAT, "Read the log"])
        self.assertEqual(self.close(rec)["stage"], "completed")

    def test_repeated_upgrades_change_nothing_and_an_older_reader_still_reads(self):
        """The list summaries are derived: format 2 replaces format 1, and format 1 readers fall back to the record."""
        rec = self.known(self.proved("partial"))
        shard = workflowstore._shard(rec["id"])
        raw = {p: b for p, b in self.records().items() if ".summaries" not in p}
        with mock.patch.object(workflowstore, "SUMMARY", 1), mock.patch.object(
                workflowstore, "slim", lambda r, real=workflowstore.slim: {k: v for k, v in real(r).items() if k != "closed"}):
            self.assertEqual(workflowstore._read_shard(shard), {}, "the earlier version ignores the new format")
            self.assertEqual(workflowstore.summaries()(rec["id"])["stage"], "completed")
            self.assertEqual(workflowstore.write_summaries(), 1)
            self.assertNotIn("closed", workflowstore.summaries()(rec["id"]))
        for _ in range(2):
            self.assertEqual(workflowstore.summaries()(rec["id"])["closed"]["as"], "known_work", "read from the record")
        self.assertEqual((workflowstore.write_summaries(), workflowstore.write_summaries()), (1, 0), "rebuilt once")
        self.assertEqual(workflowstore._read_shard(shard)[rec["id"]]["slim"]["closed"]["as"], "known_work")
        self.assertEqual({p: b for p, b in self.records().items() if ".summaries" not in p}, raw)

    def test_a_closure_and_a_reopening_touch_the_task_only(self):
        """No worklog, Jira, Slack, host or model effect, and one optional review for each closure, as before."""
        rec = self.proved("partial")
        outside = lambda: {p: v for p, v in tree(self.home).items()  # noqa: E731
                           if os.sep + "workflows" + os.sep not in p}
        before = outside()
        with mock.patch.object(companionjobs, "spawn_runner") as spawn:
            rec = self.known(rec)
            rec = companion.reopen(rec["id"], rec["revision"], "awaiting_verification", "Look again")
            rec = companion.verify(rec["id"], rec["revision"])
            rec = self.known(rec)
            spawn.assert_not_called()
        self.assertEqual((outside(), self.forbidden, len(rec["completions"])), (before, [], 2))
        enable(self)
        with mock.patch.object(companionjobs, "spawn_runner") as spawn:
            rec = companion.reopen(rec["id"], rec["revision"], "awaiting_verification", "Look again")
            rec = self.saw(companion.verify(rec["id"], rec["revision"]), checks=[UAT])
            self.assertEqual(spawn.call_count, 0, "only a closure asks")
            self.refused("rationale_missing", lambda: self.known(rec, rationale=""))
            self.assertEqual(spawn.call_count, 0, "a refusal asks nothing")
            rec = self.known(rec)
            self.assertEqual(spawn.call_count, 1)

    def test_the_background_run_leaves_a_closed_task_alone_and_a_read_still_sees_it(self):
        rec = self.close(self.proved())
        self.advance(minutes=5)
        self.run_on_ticket("t9", head=HEAD1, location=rec["binding"]["location"])
        self.pr(number=9, state="open")
        self.assertEqual(self.tick(), 0, "nothing is ingested, moved or reopened")
        before = self.records()
        d = self.seen(rec)
        self.assertEqual([(r["code"], r["contradicts"]) for r in d["closed"]["contradicted"]],
                         [("run_failed", False), ("pr_open", False)])
        self.assertEqual((companion.get(rec["id"])["stage"], self.records()), ("completed", before))
        rec = self.saw(rec, "Page three loses it", ["ac1"], outcome="failed")
        d = self.seen(rec)
        self.assertTrue(d["label"].endswith("a later result contradicts it"))
        way = d["closed"]["reopen"]
        moved = self.seen(self.observe(rec, HEAD2))["closed"]
        self.assertIn("moved_on", codes(moved["limits"]), "another commit is no contradiction, but it is said")
        rec = self.observe(companion.get(rec["id"]))
        rec = companion.reopen(rec["id"], rec["revision"], way["target"], way["explanation"])
        self.assertEqual(codes(rec["reopenings"][-1]["against"]), ["criterion_failing", "run_failed", "pr_open"])
        self.assertEqual(self.seen(rec)["criteria"][0]["state"], "failing")


class InsideTheLock(Closing):
    """The decision is made on the published record and on what is recorded while the action holds the writer lock."""

    def late(self, change):
        """What another process saved while this request waited for the lock."""
        real = workflowio.lock

        @contextlib.contextmanager
        def lock(timeout=5.0):
            with real(timeout):
                change()
                yield
        return mock.patch.object(workflowio, "lock", lock)

    def test_what_changed_a_moment_ago_counts(self):
        rec = self.ready()
        self.captured_test(rec, "t1")
        rec = self.map(rec, evidence="test:t1", criteria=["ac1"], checks=[status.check_id(UAT)], coverage="complete")
        for code, change in (("pr_open", lambda: self.pr(state="open")),
                             ("criterion_failing", lambda: self.captured_test(rec, "t1", status="failed"))):
            self.assertTrue(self.seen(rec)["allowed"]["verified"])
            with self.late(change):
                self.refused(code, lambda: self.close(rec), [code] if code == "pr_open" else None)
            self.pr(state="merged")
            self.captured_test(rec, "t1")
        cfg = dict(self.cfg, profile=dict(self.cfg["profile"], repos=[self.repo_b]))
        with self.late(lambda: write_config(common.home(), cfg)), self.assertRaises(PermissionError):
            self.close(rec)
        write_config(common.home(), self.cfg)
        self.assertEqual(self.close(rec)["stage"], "completed")

    def test_a_run_that_just_failed_is_never_linked_as_passed(self):
        rec = self.ready()
        self.captured_test(rec, "t1")
        with self.late(lambda: self.captured_test(rec, "t1", status="failed")):
            rec = self.map(rec, evidence="test:t1", criteria=["ac1"], checks=[status.check_id(UAT)], coverage="complete")
        self.assertEqual((rec["evidence"][-1]["outcome"], self.seen(rec)["criteria"][0]["state"]), ("failed", "failing"))

    def test_a_recheck_and_a_reopening_see_it_too(self):
        rec = self.proved()
        with self.late(lambda: self.pr(state="open")):
            rec = companion.verify(rec["id"], rec["revision"])
        self.assertEqual(rec["next_action"], "Merge or close it on the Git host. The next branch check sees it.")
        self.pr(state="merged")
        rec = self.close(rec)
        self.advance(minutes=1)
        with self.late(lambda: self.run_on_ticket("t9")):
            rec = companion.reopen(rec["id"], rec["revision"], "awaiting_verification", "Look at it again")
        self.assertEqual([(r["code"], r["ref"]) for r in rec["reopenings"][-1]["against"]], [("run_failed", "test:t9")])

    def test_a_decision_that_no_longer_fits_asks_for_another_look(self):
        rec = self.proved()
        shown = self.seen(rec)["digest"]
        self.advance(minutes=1)
        self.run_on_ticket("t9")  # allowed as before, but there is something new to know
        self.assertTrue(self.seen(rec)["allowed"]["verified"])
        self.refused("closure_changed", lambda: self.close(rec, digest=shown))
        ctx, rows = companion.context(rec), evidence.current_sources(rec)[1]
        page = status.trim(status.decide(rec, evidence.ledger(rec, ctx, self.stamp()), rows))["digest"]
        self.assertEqual(page, self.seen(rec)["digest"], "the same from either ledger, whole or cut for an answer")
        self.assertEqual(self.close(rec, digest=page)["stage"], "completed")

    def test_a_failed_save_leaves_the_task_open_and_the_next_try_closes_it_once(self):
        rec = self.proved("partial")
        real = workflowio.durable_json

        def full(path, value):
            if path.endswith("head.json"):
                raise OSError(28, "No space left on device")
            real(path, value)
        with mock.patch.object(workflowio, "durable_json", full), self.assertRaisesRegex(workflowstore.NotSaved, "Not saved"):
            self.known(rec)
        again = companion.get(rec["id"])
        self.assertEqual((again["stage"], again["completions"], again["revision"]),
                         ("awaiting_verification", [], rec["revision"]))
        self.assertEqual(len(self.known(rec)["completions"]), 1)


class Dashboard(Http, Closing):
    """Where a user goes in: the page's protected POST, and what comes back."""

    def setUp(self):
        super().setUp()
        self.serve()
        self.key = self.token()

    def send(self, rec, action, **body):
        return self.post("companion", dict(body, action=action, workflow=rec["id"], revision=rec["revision"]), self.key)

    def page(self, rec, operation="detail"):
        code, body = self.http("GET", "/api/companion?operation=%s&workflow=%s" % (operation, rec["id"]))
        self.assertEqual(code, 200, body[:300])
        return json.loads(body)

    def test_ac01_an_older_page_gets_a_refusal_that_names_the_way(self):
        """What an unchanged client sends is a claim about the whole ticket."""
        rec = self.saw(self.ready("partial"), criteria=["ac1"])
        old = {"decision": "I checked the known criteria", "pr_not_required": "Local training task"}
        code, out = self.send(rec, "complete", **old)
        self.assertEqual((code, out["code"], codes(out["blockers"])), (400, "check_open", ["check_open", "scope_partial"]))
        self.assertIn("Settle the other gaps first; then you can close only the known work: as known_work", out["error"])
        code, out = self.send(rec, "record_evidence", mapping={"checks": [status.check_id(UAT)], "manual": {
            "kind": "acceptance", "outcome": "passed", "text": "Went through the list", "revision": HEAD1, "limits": "Chrome"}})
        self.assertEqual(code, 200)
        rec = companion.get(rec["id"])
        code, out = self.send(rec, "complete", **old)
        self.assertEqual((code, out["code"]), (400, "scope_partial"))
        self.assertTrue(out["error"].endswith("You can close only the known work instead: as known_work, with the reason why the "
                                              "rest stays unconfirmed."), out["error"])
        code, out = self.send(rec, "complete", **dict(old, **{"as": "known_work", "rationale": "The ticket's text is cut"}))
        self.assertEqual((code, out["stage"]), (200, "completed"))
        self.assertEqual(self.page(rec)["rollup"]["label"],
                         "0 of 1 repositories completed; 1 closed for known work only, full scope unconfirmed")

    def test_ac02_a_full_completion_and_a_gap(self):
        rec = self.proved()
        shown = self.seen(rec)
        body = {"as": "verified", "decision": "Checked", "pr_not_required": "Local training task", "digest": shown["digest"]}
        self.pr(state="open")
        code, out = self.send(rec, "complete", **body)
        self.assertEqual((code, out["code"], out["blockers"][0]["text"]), (400, "pr_open", "Pull request #7 is still open."))
        self.pr(state="merged")
        code, out = self.send(rec, "complete", **body)
        self.assertEqual((code, out["code"]), (400, "closure_changed"), "a merged pull request is news as well")
        code, out = self.send(rec, "complete", **dict(body, digest=self.seen(rec)["digest"], pr_not_required=None))
        self.assertEqual((code, out["stage"]), (200, "completed"))
        self.assertEqual((self.page(rec)["stage"], self.page(rec)["rollup"]["label"]),
                         ("completed", "1 of 1 repositories completed"))
        code, out = self.post("companion", {"action": "complete", "workflow": rec["id"], "revision": rec["revision"]}, "forged")
        self.assertEqual(code, 403, "the same protection as every action")

    def test_ac03_a_moved_commit_and_a_failing_result(self):
        rec = self.proved()
        code, _ = self.send(rec, "observe_context", observation={"head": HEAD2, "worktree": "clean", "config": "cfg-1",
                                                                  "environment": "local"})
        rec = companion.get(rec["id"])
        code, out = self.send(rec, "complete", decision="Done", pr_not_required="Local")
        self.assertEqual((code, codes(out["blockers"])), (400, ["criterion_stale", "check_stale"]))
        self.assertIn("ac1 Unverified (it was seen on commit %s, the current one is %s)" % (HEAD1, HEAD2), out["error"])
        self.assertEqual([r["status"] for r in self.page(rec, "verification")["rows"]], ["Unverified"])

    def test_ac04_a_statement_is_no_proof(self):
        rec = self.ready()
        self.put(items=dict(self.tk()["items"], d1={"id": "d1", "kind": "decision", "title": "Claude reports it is done",
                                                     "date": "2026-11-08"}))
        code, out = self.send(rec, "record_evidence", mapping={"checks": [status.check_id(UAT)], "evidence": "decision:d1"})
        self.assertEqual((code, out["code"]), (400, "check_not_proof"))
        code, out = self.send(rec, "record_evidence", mapping={"checks": [status.check_id(UAT)], "not_needed": "Trust me"})
        self.assertEqual((code, out["code"]), (400, "check_mandatory"))
        self.assertEqual(companion.get(rec["id"])["revision"], rec["revision"])

    def test_ac05_an_old_completion_reopens_once_and_keeps_its_decision(self):
        rec = older(self.known(self.proved("partial")))
        kept = json.dumps(rec["completions"], sort_keys=True)
        self.assertEqual(self.page(rec)["rollup"]["label"], "1 of 1 repositories completed; 1 under the earlier rule")
        body = {"target": "awaiting_verification", "explanation": "Close it under the new rule"}
        self.assertEqual([self.send(rec, "reopen", **body)[0] for _ in range(2)], [200, 409], "a double click reopens once")
        rec = companion.get(rec["id"])
        code, out = self.send(rec, "reopen", **body)
        self.assertEqual((code, out["code"]), (400, "not_closed"))
        self.assertEqual((json.dumps(rec["completions"], sort_keys=True), len(rec["reopenings"])), (kept, 1))

    def test_two_requests_at_once(self):
        """One gets the writer lock and is saved; the other is told that the task changed. Never both on one revision."""
        settle = {"mapping": {"checks": [status.check_id(UAT)], "manual": {
            "kind": "acceptance", "outcome": "failed", "text": "Item four fails", "revision": HEAD1, "limits": "Chrome"}}}
        moved = {"observation": {"head": HEAD2, "worktree": "clean", "config": "cfg-1", "environment": "local"}}
        won = set()
        for turn in range(6):
            self.again()
            rec = self.proved()
            other = ("record_evidence", settle) if turn % 2 else ("observe_context", moved)
            gate, got = threading.Barrier(2), {}

            def go(name, action, body):
                gate.wait(10)
                got[name] = self.send(rec, action, **body)
            threads = [threading.Thread(target=go, args=a) for a in (
                ("close", "complete", {"decision": "Done", "pr_not_required": "Local"}), ("other", *other))]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
            self.assertEqual(sorted(code for code, _ in got.values()), [200, 409], got)
            first = "close" if got["close"][0] == 200 else "other"
            won.add(first)
            saved = companion.get(rec["id"])
            self.assertEqual((saved["revision"], saved["stage"], len(saved["completions"])),
                             (rec["revision"] + 1, *(("completed", 1) if first == "close" else ("awaiting_verification", 0))))
            if first == "other":  # and the closure, sent again on the new revision, is refused for the reason that came in
                code, out = self.send(saved, "complete", decision="Done", pr_not_required="Local")
                self.assertEqual((code, out["code"]), (400, "check_failing" if turn % 2 else "criterion_stale"))
        self.assertTrue(won)


class Command(Closing):
    """`python -m chitragupta.companion action`, the same allowlist without the dashboard."""

    def run_action(self, body):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(body))), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = companion.main(["action"])
        return code, out.getvalue(), err.getvalue()

    def test_a_refusal_says_why_and_the_narrow_closure_works(self):
        rec = self.proved("partial")
        body = {"action": "complete", "workflow": rec["id"], "revision": rec["revision"], "decision": "Done",
                "pr_not_required": "Local"}
        code, _, err = self.run_action(body)
        self.assertEqual(code, 1)
        self.assertIn("The requirements are partial", err)
        self.assertIn("as known_work, with the reason why the rest stays unconfirmed", err)
        code, out, _ = self.run_action(dict(body, **{"as": "known_work", "rationale": "The ticket's text is cut"}))
        self.assertEqual((code, json.loads(out)["completions"][-1]["closure"]["as"]), (0, "known_work"))


class Read(Closing):
    """The decision where every surface reads it: companion.resume(wid)["closure"]."""

    def test_resume_carries_the_decision_and_stays_the_same_read(self):
        rec = self.observe(self.started())
        before = self.files()
        got = companion.resume(rec["id"])
        self.assertEqual(got["closure"]["allowed"], {"verified": False, "known_work": False})
        self.assertEqual(codes(got["closure"]["blockers"]), ["wrong_stage", "criterion_unverified", "scope_partial"])
        self.assertEqual(got["closure"]["label"], "0 of 1 known criterion verified · full scope unconfirmed")
        self.assertEqual(companion.resume(rec["id"]), got)
        self.assertEqual((self.files(), workflowstore.load(rec["id"])["revision"]), (before, rec["revision"]), "a read")
        plain = {k: v for k, v in got.items() if k not in ("id", "handoff", "ownership", "closure")}
        self.assertEqual(got["id"], "c_" + model.digest(plain), "it is no part of what a continuation approves")

    def test_the_words_of_a_requirement_are_told_from_the_rest_of_the_card(self):
        path = common.hp("data", "jira", "ABC-1001.json")
        card = lambda **more: common.write_json(path, {"key": "ABC-1001", "fetched_at": self.stamp(), "card": dict(  # noqa: E731
            {"summary": "Order filter", "description": "The filter stays.", "status": "Open", "updated": "1"}, **more)})
        card()
        rec = self.proved()
        self.assertEqual(set(rec["requirement_words"]), {rec["baseline"]})
        card(status="Done", updated="2")
        d = self.seen(rec)
        self.assertEqual((d["allowed"]["verified"], [c for c in codes(d["limits"]) if c.startswith("requirements")]), (True, []))
        card(description="The filter stays. The count is shown.", updated="3")
        d = self.seen(rec)
        self.assertEqual((d["scope"]["state"], d["blockers"][0]["code"]), ("partial", "requirements_changed"))
        self.refused("requirements_changed", lambda: self.close(rec), ["requirements_changed"])
        rec = self.known(rec, rationale="The new sentence waits for a decision")
        self.assertEqual(self.seen(rec)["label"], "Known work closed · 1 known criterion verified · full scope unconfirmed")

    def test_requirements_confirmed_again_keep_their_own_words(self):
        path = common.hp("data", "jira", "ABC-1001.json")
        card = lambda text: common.write_json(path, {"key": "ABC-1001", "fetched_at": self.stamp(), "card": {  # noqa: E731
            "summary": "Order filter", "description": text, "status": "Open"}})
        card("One")
        rec = self.create(scope="complete")
        first = rec["baseline"]
        card("Two")
        rec = execution.requirements(rec["id"], rec["revision"], rec["baselines"][first]["criteria"], "complete", "Read it again")
        words = rec["requirement_words"]
        self.assertEqual(set(words), {first, rec["baseline"]})
        self.assertNotEqual(words[first], words[rec["baseline"]])
        self.assertEqual(self.seen(rec)["scope"]["state"], "complete")
        rec = companion.action({"action": "accept_requirement", "workflow": rec["id"], "revision": rec["revision"],
                                "clarification": "Archived orders count too", "rationale": "Agreed"})
        previous = rec["baselines"][rec["baseline"]]["lineage"]["previous"]
        self.assertEqual(rec["requirement_words"][rec["baseline"]], words[previous], "a clarification is no other card")


if __name__ == "__main__":
    if "--json" in sys.argv:
        print(json.dumps({name: decision(name) for name in FIXTURES}, ensure_ascii=False, indent=1))
    else:
        unittest.main()
