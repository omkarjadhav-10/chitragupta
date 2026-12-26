"""A14: what a plan leaves open, before anyone approves it (H05, U03; review cases E1, E2, E4, E5, E6).

CASES holds plain data (synthetic) that other tests may import: `saved(name)` gives (version, baseline) as they are
stored. The report is pure; the service tests use isolated homes, injected callers and a process tripwire.
"""
import copy
import json
import unittest

from chitragupta import planquality as quality, workflowmodel as model

AC = {"ac1": "Orders can be filtered by status", "ac2": "The chosen filter persists", "ac3": "A badge shows the filter",
      "ac4": "Export respects the filter", "ac5": "Print respects the filter"}


def rows(*ids, **over):
    return [dict({"id": cid, "text": AC[cid]}, **over.get(cid, {})) for cid in ids]


def body(steps, **more):
    return dict({"text": "Filter orders by status and keep the choice.",
                 "approach": "Extend the order list query.", "components": "src/orders/list.py",
                 "database": "Not applicable: no schema change.", "risks": "A slow query on large accounts.",
                 "testing": "Filter by open; an empty result.", "verification": "Run the order list tests.",
                 "steps": steps}, **more)


def step(sid, text, criteria=(), after=(), check=False, **more):
    return dict({"id": sid, "text": text, "kind": "verification" if check else "implementation",
                 "criteria": list(criteria), "depends_on": list(after)}, **more)


def branches(n=5, each=3):
    """One shared prerequisite, then an independent branch per criterion with its own check: too large for a session."""
    steps = [step("setup", "Add the shared query helper", supporting="Every branch reads orders through it")]
    for i in range(1, n + 1):
        for j in range(1, each + 1):
            steps.append(step("b%d-%d" % (i, j), "Build part %d of branch %d" % (j, i), ["ac%d" % i],
                              ["setup"] if j == 1 else ["b%d-%d" % (i, j - 1)]))
        steps.append(step("b%d-check" % i, "Check branch %d" % i, ["ac%d" % i], ["b%d-%d" % (i, each)], check=True))
    return steps


BOTH = [step("one", "Add the filter", ["ac1"]), step("two", "Store the choice", ["ac2"], ["one"]),
        step("check", "Check the filter and the stored choice", ["ac1", "ac2"], ["one", "two"], check=True)]
# name: criteria, completeness, plan body. `legacy` bodies are stored as an earlier version saved them.
CASES = {
    "full": {"criteria": rows("ac1", "ac2"), "completeness": "complete", "plan": body(BOTH)},
    "blank": {"criteria": rows("ac1", "ac2"), "completeness": "complete", "legacy": True,
              "plan": body([dict(BOTH[0], text=" \t\n "), BOTH[1], BOTH[2]])},
    "uncovered": {"criteria": rows("ac1", "ac2"), "completeness": "complete", "plan": body([
        step("one", "Add the filter", ["ac1"]), step("check", "Check the filter", ["ac1"], ["one"], check=True)])},
    "partial": {"criteria": rows("ac1", "ac2"), "completeness": "partial", "plan": body(BOTH)},
    "supporting": {"criteria": rows("ac1", "ac2"), "completeness": "complete", "plan": body(
        [step("setup", "Move the query into one place", supporting="The filter and its storage read it from there"),
         dict(BOTH[0], depends_on=["setup"])] + BOTH[1:])},
    "branches": {"criteria": rows("ac1", "ac2", "ac3", "ac4", "ac5"), "completeness": "complete",
                 "plan": body(branches())},
    "legacy": {"criteria": rows("ac1"), "completeness": "partial", "legacy": True,
               "plan": body([step("a", "   "), step("b", "Add the filter", ["ac1"], ["a"])])},
}


def saved(name):
    """(version, baseline) of a case, as stored. A legacy plan is built without today's validation."""
    case = copy.deepcopy(CASES[name])
    base = model.baseline(case["criteria"], case["completeness"], source_revision="r1")
    if not case.get("legacy"):
        return model.plan(case["plan"], base), base
    plan = case["plan"]
    out = {"schema_version": 1, "text": plan["text"], "sections": {s: plan[s] for s in model.REQUIRED_SECTIONS},
           "steps": plan["steps"], "baseline": base["id"], "parent": None, "source": "developer", "assumptions": []}
    return dict(out, id="p_" + model.digest(out)), base


def codes(found, *fields):
    return [tuple(r[f] for f in ("code",) + fields) for r in found]


class Report(unittest.TestCase):
    """The C8 answer for each fixture."""
    KEYS = {"v", "plan", "baseline", "parent", "state", "errors", "gaps", "criteria", "supporting", "assumptions", "omitted",
            "requirements", "part", "parts", "deferred", "split", "limits", "digest"}

    def test_every_fixture_has_its_state_and_the_same_fields(self):
        states = {"full": "ready", "blank": "blocked", "uncovered": "gaps", "partial": "gaps", "supporting": "ready",
                  "branches": "gaps", "legacy": "blocked"}
        self.assertEqual(set(states), set(CASES))
        for name, state in states.items():
            version, base = saved(name)
            before = json.dumps([version, base], sort_keys=True)
            out = quality.report(version, base)
            self.assertEqual((out["state"], set(out), out["v"], out["plan"], out["baseline"]),
                             (state, self.KEYS, 1, version["id"], base["id"]), name)
            self.assertEqual(out, quality.report(version, base), name)
            self.assertEqual(json.dumps([version, base], sort_keys=True), before, "judging changes nothing")
            self.assertEqual(quality.usable(out), state in ("ready", "gaps"), name)
            self.assertEqual(out["digest"], model.digest({k: v for k, v in out.items() if k != "digest"}))

    def test_a_blank_step_of_a_saved_plan_names_itself_and_its_repair(self):
        out = quality.report(*saved("legacy"))
        self.assertEqual(codes(out["errors"], "step"), [("blank_step", "a"), ("unlinked_step", "a")])
        for row in out["errors"]:
            self.assertIn("Step a ", row["text"])
            self.assertTrue(row["repair"].endswith("."))
        self.assertEqual(out["parts"][0]["steps"], ["a", "b"], "a broken plan is never split")

    def test_an_uncovered_criterion_is_named(self):
        out = quality.report(*saved("uncovered"))
        self.assertEqual(codes(out["gaps"], "criterion"), [("not_covered", "ac2")])
        self.assertEqual([(c["id"], c["status"], c["implementation"], c["verification"]) for c in out["criteria"]],
                         [("ac1", "planned", ["one"], ["check"]), ("ac2", "not_covered", [], [])])

    def test_partial_requirements_are_labelled_and_stay_apart(self):
        out, whole = quality.report(*saved("partial")), quality.report(*saved("full"))
        self.assertEqual(codes(out["gaps"]), [("partial_requirements",)])
        self.assertEqual((out["requirements"]["completeness"], out["requirements"]["confirmed"]), ("partial", 2))
        self.assertNotEqual(out["requirements"]["label"], whole["requirements"]["label"])

    def test_a_supporting_step_with_a_reason_passes(self):
        out = quality.report(*saved("supporting"))
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["supporting"], [{"step": "setup", "leads_to": ["one", "two", "check"],
                                              "reason": "The filter and its storage read it from there"}])

    def test_what_cannot_be_judged_needs_a_review(self):
        version, base = saved("full")
        other = model.baseline(rows("ac1"), "complete")
        cases = {"unreadable_plan": (None, base), "unreadable_requirements": (version, {}),
                 "newer_format": (dict(version, schema_version=9), base), "other_requirements": (version, other)}
        for code, args in cases.items():
            out = quality.report(*args)
            self.assertEqual((out["state"], codes(out["errors"]), set(out)), ("review_required", [(code,)], self.KEYS))
            self.assertFalse(quality.usable(out))
        self.assertEqual(codes(quality.report(dict(version, steps=[{"id": "a", "criteria": 5}]), base)["errors"]),
                         [("unreadable_plan",)])
        for bad in (["nine"], [], "g_" + "0" * 24, 7):
            self.assertEqual(codes(quality.report(version, base, select=bad)["errors"]), [("unknown_selection",)])
        for bad in (None, {}, dict(quality.report(version, base), v=2), {"state": "ready"}):
            self.assertFalse(quality.usable(bad))


if __name__ == "__main__":
    unittest.main()
