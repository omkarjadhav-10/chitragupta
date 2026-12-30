"""Pure workflow validation, advisory coverage and conservative evidence applicability.

No collectors, tool execution or I/O. Historical observations never become current
because a plan/checklist/model says they are complete.
"""
import copy
import hashlib
import json
import math
import re

from .redact import redact

SCHEMA = 1
STAGES = {"new", "planning", "planned", "review_incomplete", "plan_reviewed", "approved",
          "execution_ready", "in_development", "paused", "awaiting_verification", "pr_review", "completed"}
ACTIVE = {"in_development", "awaiting_verification", "pr_review"}
COVERAGE = {"Covered": 1.0, "Partial": 0.5, "Missing": 0.0, "Unverified": 0.0}
ID = re.compile(r"^[a-z][a-z0-9_-]{0,79}$")
# Why a plan leaves a criterion open: a later part has it, an earlier part had it, or the developer accepts the gap.
DISPOSITIONS = ("deferred", "earlier", "accepted")
REQUIRED_SECTIONS = ("approach", "components", "database", "risks", "testing", "verification")
# STATE-01, row by row: (from, trigger, to). Only `new` enters planning, so its failure/cancel returns to `new`.
# Overlays never replace a stage; Resume Task and cancel are not transitions.
RULES = (
    ({"new"}, "generate", "planning"),
    ({"planning"}, "plan_saved", "planned"),
    ({"planning"}, "planning_failed", "new"),
    ({"planned"}, "open_review", "review_incomplete"),
    ({"review_incomplete"}, "review", "plan_reviewed"),
    ({"planned", "review_incomplete", "plan_reviewed", "approved"}, "improve", "review_incomplete"),
    ({"planned", "review_incomplete", "plan_reviewed"}, "execute", "approved"),
    ({"approved"}, "prepare", "execution_ready"),
    ({"execution_ready"}, "start", "in_development"),
    ({"execution_ready"}, "start", "awaiting_verification"),
    ({"execution_ready"}, "start", "pr_review"),
    ({"in_development", "awaiting_verification", "pr_review"}, "pause", "paused"),
    ({"paused"}, "resume_execution", "execution_ready"),
    ({"in_development"}, "request_verification", "awaiting_verification"),
    ({"in_development", "awaiting_verification"}, "observed_pr", "pr_review"),
    ({"awaiting_verification", "pr_review"}, "continuation", "execution_ready"),
    ({"awaiting_verification", "pr_review"}, "complete", "completed"),
    ({"completed"}, "reopen", "awaiting_verification"),
    ({"completed"}, "reopen", "pr_review"),
    ({"completed"}, "reopen", "paused"),
)
TRANSITIONS = {}
for _from, _trigger, _to in RULES:
    for _stage in _from:
        TRANSITIONS.setdefault(_stage, set()).add(_to)
TRANSITIONS.setdefault("completed", set())
OVERLAYS = ("blocked", "stale", "cancelled", "execution_status_unknown")
# Dispatch states of one approval/intent. The copy fallback stays `prepared`; only captured activity starts it.
DISPATCH = {"prepared": {"dispatching", "rejected", "unknown", "cancelled", "started"},
            "dispatching": {"started", "rejected", "unknown", "cancelled"},
            "unknown": {"started", "rejected", "cancelled"},
            "started": set(), "rejected": set(), "cancelled": set()}
OPEN_DISPATCH = {"prepared", "dispatching", "unknown"}
CONTEXT_KEYS = ("repo_id", "location", "head", "worktree", "config", "environment")
VERIFYING = {"test", "ci", "acceptance"}
MANUAL = {"acceptance", "code_inspection"}
DEFAULTS = {"history": [], "observations": [], "verifications": [], "completions": [], "obligations": [],
            "verification_request": None, "archived": None, "owner": None, "ingested_at": None,
            "legacy_ingested": [], "imported": {}, "child_plan": None, "pr_applied": [], "graph_checkpoint": None,
            "reopenings": [], "check_dispositions": [], "requirement_words": {}}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _sendable(value, what):
    """Refuse what no saved text may hold. The answer names the field and shows the masked place, never the value."""
    if redact(value) != value:
        from .handoffpacket import masked_line
        raise ValueError("%s contains something that looks like a secret or personal data: \"%s\". Remove it, then save again"
                         % (what, masked_line(value)))
    bad = _CONTROLS.search(value)
    if bad:
        line = value[:bad.start()].count("\n") + 1
        raise ValueError("%s contains a control character in line %d. Remove it, then save again" % (what, line))


def text(value, limit=16000, what="This text"):
    """`what` names the field in a refusal, in the words of the form."""
    if not isinstance(value, str) or len(value.encode("utf-8")) > limit:
        raise ValueError("%s is missing or exceeds its size limit" % what)
    _sendable(value, what)  # exact accepted text is kept; a developer's approved plan is never redacted silently
    return value


def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("invalid workflow identifier")
    return value


def bounded(value, limit=32768, what="A structured detail"):
    """An optional structured field (lineage, source coverage, plan details): JSON, finite, sanitized, size-capped."""
    if not isinstance(value, dict):
        raise ValueError("structured detail must be an object")
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    if len(raw.encode("utf-8")) > limit:
        raise ValueError("structured detail exceeds its size limit")
    _sendable(raw, what)
    return json.loads(raw)


def _lineage_row(row, out):
    """Optional criterion lineage: cited source fragment, content digest and compound parent."""
    fragment = row.get("fragment")
    if fragment is not None:
        if not isinstance(fragment, dict) or not isinstance(fragment.get("index", 0), int) \
                or not re.fullmatch(r"[a-f0-9]{8,64}", str(fragment.get("digest") or "")):
            raise ValueError("invalid criterion source fragment")
        out["fragment"] = {"field": text(str(fragment.get("field") or ""), 100), "index": fragment.get("index", 0),
                           "digest": fragment["digest"]}
    if row.get("digest") is not None:
        if not re.fullmatch(r"[a-f0-9]{8,64}", str(row["digest"])):
            raise ValueError("invalid criterion digest")
        out["digest"] = row["digest"]
    if row.get("parent") is not None:
        out["parent"] = identifier(row["parent"])


def baseline(criteria, completeness="partial", source_revision="", assumptions=None, lineage=None, coverage=None):
    if not isinstance(criteria, list) or len(criteria) > 500:
        raise ValueError("requirements must be a list of at most 500 criteria")
    if completeness not in {"complete", "partial", "unavailable"}:
        raise ValueError("invalid requirements completeness")
    rows, seen = [], set()
    for row in criteria:
        cid = identifier(row.get("id"))
        if cid in seen:
            raise ValueError("duplicate criterion")
        seen.add(cid)
        weight = row.get("weight", 1)
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(weight) or weight <= 0:
            raise ValueError("criterion weights must be positive finite numbers")
        wording = text(row.get("text"), 8000, "Criterion " + cid)
        if not wording.strip():
            raise ValueError("empty criterion")
        excluded = row.get("excluded", False)
        if not isinstance(excluded, bool):
            raise ValueError("excluded must be boolean")
        rationale = text(row.get("rationale", ""), 2000, "The reason why %s is left out" % cid)
        if excluded and not rationale.strip():
            raise ValueError("excluded criterion needs developer rationale")
        rows.append({"id": cid, "text": wording, "weight": weight, "excluded": excluded,
                     "rationale": rationale, "source": text(row.get("source", "local clarification"), 2000)})
        _lineage_row(row, rows[-1])
    if not math.isfinite(sum(row["weight"] for row in rows)):
        raise ValueError("total criterion weight must remain finite")
    out = {"schema_version": SCHEMA, "criteria": rows, "completeness": completeness,
           "source_revision": text(source_revision, 200), "assumptions": [text(s, 2000, "Assumption %d" % n) for n, s in
                                                                         enumerate(assumptions or [], 1)],
           "rubric": "coverage-v1"}
    # Optional: absent fields keep the identity of baselines saved before them.
    if lineage is not None:
        out["lineage"] = bounded(lineage)
    if coverage is not None:
        out["coverage"] = bounded(coverage)
    out["id"] = "b_" + digest(out)
    return out


class PlanRefused(ValueError):
    """A plan nobody could act on. `problems` names each bad step with its repair (step_problems rows)."""

    def __init__(self, problems):
        self.problems = problems
        super().__init__("Plan not saved. " + " ".join(p["text"] + " " + p["repair"] for p in problems[:5]) +
                         (" (and %d more)" % (len(problems) - 5) if len(problems) > 5 else ""))


def meaningful(value):
    """Displayable words: at least one letter or digit. Spaces, invisible characters or a dash alone say nothing."""
    return isinstance(value, str) and any(ch.isalnum() for ch in value)


def shown(value):
    """An ID as a message may show it: short, and without anything but ID characters."""
    return re.sub(r"[^\w.-]", "?", str(value))[:40]


def ancestors(steps):
    """{step: every step it depends on, directly or not}, for known steps only. A cycle ends the walk."""
    direct = {s["id"]: [d for d in s.get("depends_on") or [] if isinstance(d, str)] for s in steps}
    out = {}
    for sid in direct:
        seen, stack = set(), list(direct[sid])
        while stack:
            dep = stack.pop()
            if dep in direct and dep not in seen:
                seen.add(dep)
                stack += direct[dep]
        out[sid] = seen
    return out


def step_problems(steps, requirements, part=None):
    """Why nobody could act on these steps: [{"code", "step", "criterion", "text", "repair"}], in step order. Pure.

    plan() refuses every code except `unlinked_step`: such a plan may be saved as a draft, but planquality.report
    blocks its approval. A baseline without an applicable criterion has nothing a step could link to. In a saved part a
    supporting step may serve the steps that remain."""
    known = {c["id"] for c in requirements["criteria"]}
    linkable = any(not c["excluded"] for c in requirements["criteria"])
    place, rows = {}, []
    for i, step in enumerate(steps):
        place.setdefault(step["id"], i)
    above = ancestors(steps)
    linked = {s["id"] for s in steps if any(isinstance(c, str) and c in known for c in s.get("criteria") or [])}
    needed = {sid for other in linked for sid in above[other]}

    def add(code, step, text, repair, criterion=None):
        rows.append({"code": code, "step": step, "criterion": criterion, "text": "Step %s %s." % (shown(step), text),
                     "repair": repair})
    for i, step in enumerate(steps):
        sid = step["id"]
        if place[sid] != i:
            add("duplicate_step", sid, "appears twice", "Give each step its own ID.")
        if not meaningful(step.get("text")):
            add("blank_step", sid, "has no text", "Say what to do in it, or remove it.")
        for dep in step.get("depends_on") or []:
            if not isinstance(dep, str) or dep not in place:
                add("unknown_dependency", sid, "depends on %s, which is not a step of this plan" % shown(dep),
                    "Name an earlier step, or remove the dependency.")
            elif dep == sid:
                add("dependency_cycle", sid, "depends on itself", "Remove that dependency.")
            elif sid in above[dep]:
                add("dependency_cycle", sid, "depends on %s, which waits for %s" % (shown(dep), shown(sid)),
                    "Remove one of the two dependencies.")
            elif place[dep] > i:
                add("later_dependency", sid, "depends on %s, which comes later" % shown(dep),
                    "Move %s before %s." % (shown(dep), shown(sid)))
        for cid in step.get("criteria") or []:
            if not isinstance(cid, str) or cid not in known:
                add("unknown_criterion", sid, "names %s, which is not a confirmed criterion" % shown(cid),
                    "Link a criterion of the current requirements, or remove the link.",
                    cid if isinstance(cid, str) else None)
        reason = step.get("supporting")
        if reason is not None and not meaningful(reason):
            add("supporting_no_reason", sid, "is marked supporting without a reason",
                "Say why the plan needs it, or remove the mark.")
        elif linkable and sid not in linked:
            if reason is None:
                add("unlinked_step", sid, "is linked to no criterion",
                    "Link the criterion it serves, mark it supporting with a reason, or remove it.")
            elif sid not in needed and not (part or {}).get("remaining"):
                add("supporting_no_path", sid, "is marked supporting, but no step linked to a criterion depends on it",
                    "Add it to the dependencies of the step that needs it, or link a criterion.")
    return rows


def _dispositions(value, criteria):
    """{criterion: {"state", "reason"}}: what the developer decided about a criterion this plan leaves open."""
    if not isinstance(value, dict) or not all(isinstance(row, dict) for row in value.values()):
        raise ValueError("dispositions must map a criterion ID to its state and reason")
    out = {}
    for cid, row in value.items():
        if cid not in criteria:
            raise ValueError("a disposition names %s, which is not a confirmed criterion" % shown(cid))
        if row.get("state") not in DISPOSITIONS:
            raise ValueError("the disposition of %s must be one of: %s" % (cid, ", ".join(DISPOSITIONS)))
        if not meaningful(row.get("reason")):
            raise ValueError("say why %s stays open in this plan" % cid)
        out[cid] = {"state": row["state"], "reason": text(row["reason"], 1000, "The reason why %s stays open" % cid)}
    return out


def _part(value, steps):
    """The rest of a split plan: {"of": plan, "before": [ids], "remaining": [ids], "needs": {step: [ids]}}."""
    if not isinstance(value, dict) or not re.fullmatch(r"p_[a-f0-9]{64}", str(value.get("of") or "")):
        raise ValueError("a part must name the saved plan it was taken from")
    out = {"of": value["of"]}
    for key in ("before", "remaining"):
        ids = value.get(key) or []
        if not isinstance(ids, list) or len(ids) > 200:
            raise ValueError("a part must list its earlier and its remaining steps")
        out[key] = [identifier(sid) for sid in ids]
    own, others = {s["id"] for s in steps}, out["before"] + out["remaining"]
    if len(set(others)) != len(others) or own & set(others):
        raise ValueError("a step belongs to one part only")
    needs = value.get("needs") or {}
    if not isinstance(needs, dict) or not all(sid in own and isinstance(deps, list) and deps
                                              and all(d in out["before"] for d in deps)
                                              for sid, deps in needs.items()):
        raise ValueError("a part may only need steps of an earlier part")
    out["needs"] = {sid: list(deps) for sid, deps in needs.items()}
    return out


def plan(body, requirements, parent=None, source="developer"):
    """One immutable plan version. Every writer comes through here, so a blank step, a bad dependency or an unknown
    criterion is refused for a manual and for a generated plan alike. Saved versions are never validated again."""
    if source not in {"developer", "claude"} or not isinstance(body, dict):
        raise ValueError("invalid plan source/body")
    sections = {s: text(body.get(s), 8000, "The plan section " + s.capitalize()) for s in REQUIRED_SECTIONS}
    if any(not value.strip() for value in sections.values()):
        raise ValueError("all plan sections required; record unknown/not applicable explicitly")
    raw = body.get("steps")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 200:
        raise ValueError("plan needs 1 to 200 structured steps")
    steps = []
    for number, step in enumerate(raw, 1):
        if not isinstance(step, dict) or not isinstance(step.get("id"), str) or not ID.fullmatch(step["id"]):
            raise ValueError("step %d needs an ID that starts with a letter: lowercase letters, digits, - or _" % number)
        deps, maps = step.get("depends_on", []), step.get("criteria", [])
        if not isinstance(deps, list) or not isinstance(maps, list):
            raise ValueError("step %s: dependencies and criteria must be lists" % step["id"])
        kind = step.get("kind", "implementation")
        if kind not in ("implementation", "verification"):
            raise ValueError("step %s: the kind must be implementation or verification" % step["id"])
        wording = "" if step.get("text") is None else step["text"]
        steps.append({"id": step["id"], "text": text(wording, 4000, "Step " + step["id"]), "kind": kind, "criteria": maps, "depends_on": deps})
        if step.get("supporting") is not None:  # optional: absent fields keep the identity of earlier plans
            steps[-1]["supporting"] = text(step["supporting"], 1000, "Why step %s is needed" % step["id"])
    part = _part(body["part"], steps) if body.get("part") else None
    problems = [p for p in step_problems(steps, requirements, part) if p["code"] != "unlinked_step"]
    if problems:
        raise PlanRefused(problems)
    out = {"schema_version": SCHEMA, "text": text(body.get("text"), 64000, "The plan text"), "sections": sections,
           "steps": steps, "baseline": requirements["id"], "parent": parent, "source": source,
           "assumptions": [text(s, 2000, "Assumption %d" % n) for n, s in enumerate(body.get("assumptions", []), 1)]}
    if body.get("details") is not None:  # structured files/tests/mapping/unknowns of a generated plan
        out["details"] = bounded(body["details"], 65536, "A detail of the plan")
    if body.get("dispositions"):
        out["dispositions"] = _dispositions(body["dispositions"], {c["id"] for c in requirements["criteria"]})
    if part:
        out["part"] = part
    if not out["text"].strip():
        raise ValueError("empty plan")
    out["id"] = "p_" + digest(out)
    return out


def score(requirements, classifications, available=True):
    """Confidence never participates. Partial answers retain the entire denominator."""
    numerator, denominator = 0.0, 0.0
    counts = dict.fromkeys(COVERAGE, 0)
    for criterion in requirements["criteria"]:
        if criterion["excluded"]:
            continue
        status = classifications.get(criterion["id"], "Unverified")
        if status not in COVERAGE:
            status = "Unverified"
        weight = criterion["weight"]
        numerator += weight * COVERAGE[status]
        denominator += weight
        counts[status] += 1
    return {"percent": round(numerator / denominator * 100, 1) if denominator and available else None,
            "numerator": numerator, "denominator": denominator, "counts": counts,
            "label": "Coverage of available criteria" if requirements["completeness"] != "complete" else "Plan coverage",
            "state": "available" if available else "unavailable", "baseline": requirements["id"]}


def _unknown(value):
    # A dirty tree has no captured fingerprint: it can never equal an unchanged state.
    return not isinstance(value, str) or value.strip().lower() in {"", "unknown", "dirty"}


def applies(observation, current):
    """(current|historical|unknown, reason). Unknown state is never reconstructed or treated as unchanged."""
    saved = observation.get("context") or {}
    missing = [k for k in CONTEXT_KEYS if _unknown(saved.get(k)) or _unknown(current.get(k))]
    changed = [k for k in CONTEXT_KEYS if k not in missing and saved[k] != current[k]]
    if changed:  # a known later change is the more specific reason; neither state can verify
        return "historical", "changed since observation: " + ", ".join(changed)
    if missing:
        return "unknown", "not captured: " + ", ".join(missing)
    return "current", ""


def applicability(observation, current):
    """Unknown dirty/config/env state cannot equal unchanged. No later reconstruction."""
    return applies(observation, current)[0]


def scoped(e):
    """Captured rows need a source and time; manual rows also actor, revision and limits (self-reported)."""
    if not (e.get("source_ref") and e.get("observed_at")):
        return False
    return e.get("kind") not in MANUAL or bool(e.get("actor") and e.get("revision") and e.get("limits"))


def reconcile(saved_plan, evidence, current):
    """Evidence-backed step state. A blank checklist never reopens evidenced work; a historical pass
    never survives a later change: that step is uncertain and listed for revalidation."""
    groups = {"completed": [], "pending": [], "uncertain": [], "verification": [], "revalidate": []}
    for step in saved_plan["steps"]:
        if step["kind"] == "verification":
            groups["verification"].append(step["id"])
            continue
        observations = [e for e in evidence if step["id"] in e.get("steps", [])]
        current_rows = [e for e in observations if applicability(e, current) == "current"]
        valid = [e for e in current_rows if e.get("kind") in VERIFYING | MANUAL
                 and scoped(e) and e.get("outcome") == "passed"]
        failures = [e for e in current_rows if e.get("outcome") == "failed"]
        key = "completed" if valid and not failures else "uncertain" if observations else "pending"
        groups[key].append(step["id"])
        if key == "uncertain" and not current_rows and any(e.get("outcome") == "passed" for e in observations):
            groups["revalidate"].append(step["id"])
    return groups


def progress(saved_plan, groups):
    """Evidenced implementation steps / approved implementation steps. Verification steps never count."""
    total = sum(1 for s in saved_plan["steps"] if s["kind"] == "implementation")
    return {"numerator": len(groups["completed"]), "denominator": total,
            "pending": len(groups["pending"]), "uncertain": len(groups["uncertain"]),
            "label": "evidenced implementation steps / approved implementation steps"}


def verification(requirements, evidence, current, *, describe_evidence=False):
    """Requirement ledger. Verified needs current, scoped test/CI/acceptance evidence mapped to the
    criterion on this baseline. Plan coverage, Jev confidence, PRs, commits and old passes never verify. A row with
    `withdrawn` (verificationstatus.standing) no longer holds: that is the reason its line gives."""
    rows = []
    for criterion in requirements["criteria"]:
        refs = [e for e in evidence if criterion["id"] in e.get("criteria", [])
                and e.get("baseline") == requirements["id"]]
        applicable = [e for e in refs if applicability(e, current) == "current" and scoped(e)
                      and e.get("kind") in VERIFYING]
        passed = [e for e in applicable if e.get("outcome") == "passed"]
        failed = any(e.get("outcome") == "failed" for e in applicable)
        status = ("Missing" if failed else "Verified" if any(e.get("coverage") == "complete" for e in passed)
                  else "Partial" if passed else "Unverified")
        cited, invalidated = [], set()
        for e in refs:
            state, reason = applies(e, current)
            reason = e.get("withdrawn") or reason
            if state != "current" or e.get("withdrawn"):
                invalidated.add(reason)
            cited.append({"id": e["id"], "applicability": state, "reason": reason, "kind": e.get("kind"),
                          "outcome": e.get("outcome"), "observed_at": e.get("observed_at"),
                          "revision": (e.get("context") or {}).get("head"),
                          "basis": "self-reported" if e.get("kind") in MANUAL else "captured"})
            if describe_evidence:
                cited[-1].update(label=e.get("label", ""), limits=e.get("limits", ""))
        rows.append({"criterion": criterion["id"], "status": status, "excluded": criterion["excluded"],
                     "failing": failed, "evidence": cited,
                     "basis": sorted({c["basis"] for c in cited if c["applicability"] == "current"}),
                     "applicable_revision": current.get("head") if not _unknown(current.get("head")) else None,
                     "observed_at": max((e.get("observed_at") or "" for e in applicable), default=None) or None,
                     "invalidation": "; ".join(sorted(invalidated)) if status != "Verified" else ""})
    denominator = sum(c["weight"] for c in requirements["criteria"] if not c["excluded"])
    verified = {r["criterion"] for r in rows if r["status"] == "Verified" and not r["excluded"]}
    numerator = sum(c["weight"] for c in requirements["criteria"] if c["id"] in verified)
    return {"rows": rows, "percent": round(100 * numerator / denominator, 1) if denominator else None,
            "numerator": numerator, "denominator": denominator,
            "gaps": [r["criterion"] for r in rows if r["status"] != "Verified" and not r["excluded"]]}


def transition(record, target, trigger=None):
    """Validate one STATE-01 row. Without a trigger only the edge is checked (read-side callers)."""
    stage = record["stage"]
    allowed = [r for r in RULES if stage in r[0] and r[2] == target and (trigger is None or r[1] == trigger)]
    if not allowed:
        nxt = ", ".join(sorted(TRANSITIONS.get(stage, ()))) or "none"
        raise ValueError("unsupported workflow transition: %s to %s%s; allowed next stages: %s. Nothing was changed."
                         % (stage, target, " by " + trigger if trigger else "", nxt))
    record["stage"] = target


def dispatch(approval, state):
    """Advance an intent's dispatch state; terminal states never reopen and nothing is resent."""
    old = approval.get("dispatch", "prepared")
    if state not in DISPATCH.get(old, set()):
        raise ValueError("handoff is %s; it cannot become %s. Record a new reviewed approval instead." % (old, state))
    approval["dispatch"] = state


def normalize(record):
    """Older records tolerate absent fields; legacy cursor lists become {stable ID: version}."""
    out = dict(record)
    for key, value in DEFAULTS.items():
        if out.get(key) is None and value is not None:
            out[key] = copy.deepcopy(value)
        out.setdefault(key, copy.deepcopy(value))
    for key in ("ingested", "acknowledged"):
        value = out.get(key)
        out[key] = ({str(x): "" for x in value} if isinstance(value, list)
                    else dict(value) if isinstance(value, dict) else {})
    overlays = out.get("overlays") if isinstance(out.get("overlays"), dict) else {}
    out["overlays"] = {k: overlays.get(k) for k in OVERLAYS}
    return out


def closed_as(record):
    """How a closed task was closed, from a record or its summary (workflowstore.slim): None while it is open, "verified",
    "known_work", or "earlier_rule" when its completion doesn't say, as every one saved before closures were recorded."""
    if record.get("stage") != "completed":
        return None
    mark = record.get("closed")
    if not isinstance(mark, dict):
        done = (record.get("completions") or [None])[-1]
        mark = done.get("closure") if isinstance(done, dict) else None
    how = mark.get("as") if isinstance(mark, dict) else None
    return how if how in ("verified", "known_work") else "earlier_rule"


def rollup(workflows):
    """Per-repository workflows of one ticket. Never hides an unfinished repository, nor one that is closed for its known work
    only: that is no completion. One completed under the earlier rule counts as it was decided then, and the label says so."""
    rows = [{"repo_id": w["binding"]["repo_id"], "location": w["binding"]["location"], "stage": w["stage"],
             "workflow": w["id"], "archived": bool(w.get("archived")), "closed_as": closed_as(w)} for w in workflows]
    open_rows = [r for r in rows if r["stage"] != "completed"]  # archived is not completion
    known, earlier = ([r for r in rows if r["closed_as"] == how] for how in ("known_work", "earlier_rule"))
    done = len(rows) - len(open_rows) - len(known)
    label = "%d of %d repositories completed" % (done, len(rows)) if rows else "No workflows"
    label += "; %d closed for known work only, full scope unconfirmed" % len(known) if known else ""
    label += "; %d under the earlier rule" % len(earlier) if earlier else ""
    return {"total": len(rows), "completed": done, "unfinished": open_rows, "repositories": rows, "known_work": known,
            "complete": bool(rows) and done == len(rows), "label": label}
