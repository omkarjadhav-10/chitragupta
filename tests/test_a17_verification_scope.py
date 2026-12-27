"""A17 (H06): what closing a Companion task may claim. The pure decision, the actions that use it and the records they leave.

`FIXTURES[name]` holds the plain input of verificationstatus.decide ({"rec", "ledger", "sources"}) for every state a surface has to
show, and `decision(name)` the real answer. All synthetic; `python -m tests.test_a17_verification_scope --json` prints the answers.
"""
import copy
import json
import sys
import unittest

from tests.test_companion_state import HEAD1, HEAD2, Base
from chitragupta import companion, verificationstatus as status, workflowmodel as model, workflowstore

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
    "failed": case(**dict(SETTLED, evidence=BOTH_PROVED + [saw("Page three loses the filter", outcome="failed", minute=6)])),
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
    "contradicted": _with(closed("verified", **SETTLED), evidence=[saw("Page three loses the filter", outcome="failed", minute=30)]),
}


def decision(name):
    """The real answer for one fixture."""
    return status.decide(**copy.deepcopy(FIXTURES[name]))


def codes(rows):
    return [r["code"] for r in rows]


# ---------------------------------------------------------------- the pure decision

EXPECTED = {  # name: (may be completed as verified, may be closed as known work, the label, what stops a closure)
    "complete": (True, False, "2 criteria verified", ["scope_complete"]),
    "partial": (False, False, "1 known criterion verified · full scope unconfirmed · 1 check open", ["check_open", "scope_partial"]),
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
        self.assertEqual((d["scope"]["state"], d["scope"]["label"], d["scope"]["gaps"]), ("partial", "Full scope unconfirmed", [GAP]))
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
        self.assertEqual(status.check_id("Run the UAT checklist"), "k_" + model.digest(["Run the UAT checklist", 0])[:24])
        old = {"checks": ["Run the UAT checklist", " two  spaces ", "Run the UAT checklist"], "at": AT % 1,
               "implementation": "not claimed"}
        got = status.listed(old)
        self.assertEqual([c["text"] for c in got], old["checks"], "the texts stay as they were saved")
        self.assertEqual(len({c["id"] for c in got}), 3, "the same text twice is two checks")
        self.assertEqual([c["optional"] for c in got], [False] * 3, "an earlier list is mandatory")
        self.assertEqual(got[0]["id"], status.listed({"checks": ["Another one", "Run the UAT checklist"]})[1]["id"])
        for nothing in (None, {}, {"checks": None}, []):
            self.assertEqual(status.listed(nothing), [])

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


class Read(Base):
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


if __name__ == "__main__":
    if "--json" in sys.argv:
        print(json.dumps({name: decision(name) for name in FIXTURES}, ensure_ascii=False, indent=1))
    else:
        unittest.main()
