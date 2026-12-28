"""Candidate evidence links. Only a reviewed Companion action can pin a current source."""
import re

from . import companionevidence as ev, graphbuild, graphviews as gv, workflowmodel

_MENTION = re.compile(r"(?i)(?<![a-z0-9])ac[-_ ]?([1-9][0-9]{0,3})(?![a-z0-9])")


def candidates(rec, rows):
    binding = rec["binding"]
    base = rec.get("baseline")
    plan_id = rec.get("approved_plan") or rec.get("selected_plan")
    plan = (rec.get("plans") or {}).get(plan_id) or {}
    if rec.get("archived") or not base:
        return
    criteria = {c["id"]: c["text"] for c in rec["baselines"][base]["criteria"]}
    paths = {f.get("path", "").replace("\\", "/") for f in (plan.get("details") or {}).get("files", [])
             if isinstance(f, dict) and isinstance(f.get("path"), str)}
    steps = [{"id": s["id"], "text": gv._text(s["text"], False, 150)} for s in plan.get("steps", [])
             if s.get("kind") == "implementation" and plan.get("baseline") == base]
    marker = ev.requirement_marker(binding["ticket"])
    for sid, source in sorted(rows.items()):
        kind = source["kind"]
        if kind not in ("file", "test", "commit"):
            continue
        context = source.get("context") or {}
        if kind == "test":
            if context.get("repo_id") != binding["repo_id"] or not _same(context.get("location"), binding["location"]):
                continue
        elif kind == "file":
            if not _same(source.get("checkout"), binding["location"]) or source.get("outcome") != "changed":
                continue
        elif not source.get("repo") or not graphbuild._full_sha(sid.removeprefix("commit:")):
            continue
        pins = [p for p in rec.get("evidence", []) if p.get("id") == sid and p.get("baseline") == base]
        if any(p.get("version") == source["version"] for p in pins):
            continue
        label = source.get("label") or ""
        targets = {"ac" + match for match in _MENTION.findall(label)} & set(criteria)
        reason = "Source explicitly names this criterion"
        if not targets and kind == "test":
            targets = {c for p in pins for c in p.get("criteria", []) if c in criteria}
            reason = "Earlier captured version was mapped to this criterion"
        if kind == "file":
            if not steps or sid[5:].replace("\\", "/") not in paths:
                continue
            targets = {None}
            reason = "Exact path in the selected plan. Choose a step after review."
        for cid in sorted(targets):
            digest = workflowmodel.digest([rec["id"], rec["revision"], base, plan_id, marker, source, cid])
            yield ({"proposal": digest, "workflow": rec["id"], "revision": rec["revision"],
                    "repository": gv._repository(binding["location"], 0), "label": gv._text(label, False, 180),
                    "outcome": source.get("outcome"), "reason": reason, "criterion": cid,
                    "target": gv._text(criteria[cid], False, 200) if cid else "Plan file",
                    "steps": steps[:30] if not cid else []}, sid)


def _same(left, right):
    return bool(left and right and graphbuild._place(left) == graphbuild._place(right))


def reviewed_mapping(rec, rows, body):
    """Recompute under the authorized record revision, ignoring any client-supplied mapping."""
    for candidate, sid in candidates(rec, rows):
        if candidate["proposal"] != body.get("proposal"):
            continue
        if candidate["criterion"]:
            return {"criteria": [candidate["criterion"]], "evidence": sid, "coverage": "partial"}
        if body.get("step") in {s["id"] for s in candidate["steps"]}:
            return {"steps": [body["step"]], "evidence": sid, "coverage": "partial"}
    raise ValueError("This suggestion changed or is unavailable. Review the current source and target.")
