"""What a saved plan version leaves open, before anyone approves it: the C8 report. Pure: no I/O, clock or model.

`report` judges one saved version against one requirement baseline. Errors block an approval, gaps never do, and
neither a score nor an evaluation is an input, so nothing can hide them. A version that can't be judged answers
`review_required`. `split` groups the steps into parts that fit one session; a part is only a suggestion until
`part_body` has been reviewed and saved as a version of its own. `changes` compares two versions.
"""
import json

from . import workflowmodel as model

VERSION = 1
PART_STEPS = 12  # a suggestion larger than this is split; it never limits what may be saved or approved
PART_BYTES = 48 * 1024
MAX_BYTES = 256 * 1024  # what one saved plan action may carry; no handoff can be larger
UNIT = "UTF-8 bytes of the criteria, sections and steps as JSON"
ERRORS = {  # code: (sentence, repair). Step problems carry their own words (workflowmodel.step_problems).
    "no_steps": ("The plan has no steps.", "Add at least one step and save a new version."),
    "too_large": ("The plan needs %d bytes, more than the %d one handoff may hold.",
                  "Save one of its parts as a version of its own; the full plan stays saved."),
}
STEP_ERRORS = ("blank_step", "duplicate_step", "unknown_dependency", "later_dependency", "dependency_cycle",
               "unknown_criterion", "unlinked_step", "supporting_no_reason", "supporting_no_path")
REVIEW = {  # why a version can't be judged at all
    "unreadable_plan": ("This plan version can't be read.", "Open the task again, or save a new version."),
    "unreadable_requirements": ("The requirements of this plan can't be read.",
                                "Open the task again, or confirm the requirements again."),
    "newer_format": ("This plan was saved by a newer Chitragupta.", "Update Chitragupta, then review the plan."),
    "other_requirements": ("The plan was written for other requirements than the current ones.",
                           "Compare it with the current requirements and save a new version."),
    "missing_source": ("The full plan this part was taken from is not in this task.",
                       "Review the full plan and save the part again."),
    "unknown_selection": ("The selected part is not in this plan.", "Choose one of the suggested parts again."),
}
GAPS = {
    "not_covered": ("%s has no implementation and no verification step.",
                    "Add both steps for %s, or record why this plan leaves it open."),
    "no_implementation": ("%s has no implementation step.",
                          "Add the step that delivers %s, or record why this plan leaves it open."),
    "no_verification": ("%s has no verification step.",
                        "Add a step that checks %s, or record how it will be checked."),
    "no_criteria": ("There is no confirmed criterion, so nothing says what this plan must deliver.",
                    "Confirm at least one criterion of the ticket."),
    "partial_requirements": ("The requirements are incomplete. This plan can cover only the confirmed ones.",
                             "Check the ticket for requirements that are missing here."),
    "requirements_unavailable": ("The ticket's requirements were not available when this baseline was confirmed.",
                                 "Read the ticket and confirm its requirements."),
    "excluded_only": ("Step %s serves only an excluded criterion.", "Remove step %s, or include the criterion again."),
    "unstated_section": ("The generated plan says nothing about: %s.", "Write it down, or say that it doesn't apply."),
    "unrecorded_file": ("%s is named as an existing file, but no recorded work shows it.",
                        "Check that the file exists before the session starts."),
    "unaccounted_step": ("Step %s of the full plan is in no part.",
                         "Add step %s to this part or to its remaining steps, or say why it is gone."),
    "more_than_one_session": ("The plan is larger than one session usually holds.",
                              "Save the suggested part as a version of its own, or approve the full plan."),
}
REQUIREMENTS = {"complete": "Confirmed requirements", "partial": "Confirmed so far; the ticket has more or unclear ones",
                "unavailable": "The ticket's requirements were not available"}


def _row(code, table, step=None, criterion=None, about=None, args=None):
    said, repair = table[code]
    given = args if args is not None else (about,) if about is not None else ()
    return {"code": code, "step": step, "criterion": criterion, "text": said % given if "%" in said else said,
            "repair": repair % about if "%s" in repair else repair}


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8"))


def _links(version, kind):
    out = {}
    for step in version["steps"]:
        if step.get("kind", "implementation") == kind:
            for cid in dict.fromkeys(step.get("criteria") or []):
                out.setdefault(cid, []).append(step["id"])
    return out


# ---------------------------------------------------------------- criteria and gaps

def criteria(version, baseline):
    """Per criterion, the steps that deliver it and the steps that check it, with what the plan says about a gap."""
    build, check = _links(version, "implementation"), _links(version, "verification")
    said, rows = version.get("dispositions") or {}, []
    for c in baseline["criteria"]:
        cid = c["id"]
        status = ("excluded" if c["excluded"] else "planned" if cid in build and cid in check
                  else "no_verification" if cid in build else "no_implementation" if cid in check else "not_covered")
        note = said.get(cid) or {}
        if c["excluded"]:
            note = {"state": "excluded", "reason": c.get("rationale") or ""}
        rows.append({"id": cid, "text": c["text"], "status": status, "implementation": build.get(cid, []),
                     "verification": check.get(cid, []), "disposition": note.get("state"), "reason": note.get("reason")})
    return rows


def criterion_gaps(version, baseline):
    out = []
    for row in criteria(version, baseline):
        if row["status"] in GAPS:
            gap = _row(row["status"], GAPS, criterion=row["id"], about=row["id"])
            gap.update(disposition=row["disposition"], reason=row["reason"])
            out.append(gap)
    return out


def _gaps(version, baseline, plans):
    out = criterion_gaps(version, baseline)
    live = {c["id"] for c in baseline["criteria"] if not c["excluded"]}
    if not live:
        out.append(_row("no_criteria", GAPS))
    if baseline["completeness"] != "complete":
        out.append(_row("partial_requirements" if baseline["completeness"] == "partial" else "requirements_unavailable",
                        GAPS))
    if live:
        out += [_row("excluded_only", GAPS, step=s["id"], about=s["id"]) for s in version["steps"]
                if s.get("criteria") and not live & set(s["criteria"])]
    details = version.get("details") or {}
    if details.get("unknown"):
        out.append(_row("unstated_section", GAPS, about=", ".join(map(str, details["unknown"]))))
    out += [_row("unrecorded_file", GAPS, about=str(path)) for path in details.get("relabelled") or []]
    part = version.get("part")
    if part and plans is not None:
        here = {s["id"] for s in version["steps"]} | set(part["before"]) | set(part["remaining"])
        out += [_row("unaccounted_step", GAPS, step=s["id"], about=s["id"]) for s in plans[part["of"]]["steps"]
                if s["id"] not in here]
    return out


# ---------------------------------------------------------------- parts of one session

def essential(version, baseline, steps):
    """What a session needs for these steps, whatever is left for later: never shortened."""
    chosen = [s for s in version["steps"] if s["id"] in steps]
    linked = {cid for s in chosen for cid in s.get("criteria") or []}
    return {"criteria": [{"id": c["id"], "text": c["text"]} for c in baseline["criteria"] if c["id"] in linked],
            "sections": version["sections"], "assumptions": version.get("assumptions") or [], "steps": chosen}


def split(version, baseline):
    """The steps as ordered groups of one session each, every step in exactly one of them. A plan that fits is one
    group. Otherwise the steps of a criterion stay together with what they depend on, and a check of several criteria
    comes with the last of them. No step comes before one it depends on. The same plan always gives the same groups."""
    steps = version["steps"]
    order = [s["id"] for s in steps]

    def fits(ids):
        return len(ids) <= PART_STEPS and _size(essential(version, baseline, set(ids))) <= PART_BYTES
    if fits(order):
        return [order]
    rank = {c["id"]: i for i, c in enumerate(c for c in baseline["criteria"] if not c["excluded"])}
    above, home = model.ancestors(steps), {}
    for s in steps:
        at = [rank[c] for c in s.get("criteria") or [] if c in rank]
        home[s["id"]] = len(rank) if not at else max(at) if s.get("kind") == "verification" else min(at)
    units, used = [], set()
    for i in range(len(rank) + 1):
        wanted = {sid for sid in order if home[sid] == i}
        wanted |= {dep for sid in wanted for dep in above[sid]}
        unit = [sid for sid in order if sid in wanted - used]
        used.update(unit)
        if unit:
            units.append(unit)
    groups = []
    for unit in units:
        joined = sorted(groups[-1] + unit, key=order.index) if groups else unit
        if groups and fits(joined):
            groups[-1] = joined
            continue
        chunk = []
        for sid in unit:  # the plan's own order: a step never comes before its dependency
            if chunk and not fits(chunk + [sid]):
                groups.append(chunk)
                chunk = []
            chunk.append(sid)
        groups.append(chunk)
    return groups


def _preview(version, baseline, groups, index):
    ids = set(groups[index])
    chosen = [s for s in version["steps"] if s["id"] in ids]
    where = {sid: n for n, group in enumerate(groups, 1) for sid in group}
    words = " ".join(s["text"] for s in chosen)
    named = [f["path"] for f in (version.get("details") or {}).get("files") or []]
    outside = {}
    for s in chosen:
        for dep in s.get("depends_on") or []:
            if dep not in ids:
                outside.setdefault(dep, []).append(s["id"])
    whole = len(ids) == len(version["steps"])
    return {"id": "g_" + model.digest([version["id"], groups[index]])[:24], "number": index + 1, "of": len(groups),
            "whole": whole, "steps": [s["id"] for s in chosen],
            "references": [{"step": dep, "part": where.get(dep), "needed_by": by} for dep, by in outside.items()],
            "criteria": sorted({c for s in chosen for c in s.get("criteria") or []}),
            "checks": [s["id"] for s in chosen if s.get("kind") == "verification"],
            "files": [p for p in named if whole or p in words or p.rsplit("/", 1)[-1] in words],
            "bytes": _size(essential(version, baseline, ids))}


def _select(version, baseline, groups, select):
    """(groups, index) of what the caller asked for: nothing = the first group, a group's ID, or a list of steps."""
    if select is None:
        return groups, 0
    if isinstance(select, str):
        for i in range(len(groups)):
            if _preview(version, baseline, groups, i)["id"] == select:
                return groups, i
        return None
    order = [s["id"] for s in version["steps"]]
    if not isinstance(select, (list, tuple)) or not select or not all(isinstance(s, str) for s in select) \
            or not set(select) <= set(order):
        return None
    chosen = [sid for sid in order if sid in set(select)]
    rest = [sid for sid in order if sid not in set(select)]
    return [chosen] + ([rest] if rest else []), 0


def part_body(version, baseline, select):
    """The body of a new version that holds only the selected steps, for the developer to review, edit and save. It
    names the full plan, the steps before and after it and what each criterion waits for. Nothing is saved here."""
    out = report(version, baseline, select=select)
    if out["state"] in ("blocked", "review_required"):
        raise ValueError(" ".join(e["text"] + " " + e["repair"] for e in out["errors"][:3]))
    part = out["part"]
    ids, order = set(part["steps"]), [s["id"] for s in version["steps"]]
    known, above = version.get("part") or {}, model.ancestors(version["steps"])
    needed = {dep for sid in ids for dep in above[sid]} - ids
    first = min(order.index(sid) for sid in part["steps"])
    if not isinstance(select, (list, tuple)):  # an offered group: every group before it comes first
        earlier = {sid for p in out["parts"][:part["number"] - 1] for sid in p["steps"]}
    else:
        earlier = needed | {sid for sid in order[:first]}
    before = [sid for sid in order if sid in earlier]
    after = [sid for sid in order if sid not in earlier | ids]
    steps, needs = [], {sid: list(deps) for sid, deps in (known.get("needs") or {}).items() if sid in ids}
    for s in version["steps"]:
        if s["id"] in ids:
            missing = [d for d in s.get("depends_on") or [] if d not in ids]
            if missing:
                needs[s["id"]] = needs.get(s["id"], []) + missing
            steps.append(dict(s, depends_on=[d for d in s.get("depends_on") or [] if d in ids]))
    linked = {cid for s in steps for cid in s.get("criteria") or []}
    said, source = dict(version.get("dispositions") or {}), known.get("of") or version["id"]
    for row in out["criteria"]:
        if row["id"] in linked or row["status"] == "excluded" or row["id"] in said:
            continue
        where = row["implementation"] + row["verification"]
        if any(sid in after for sid in where):
            said[row["id"]] = {"state": "deferred", "reason": "Planned in the remaining steps: %s" % ", ".join(
                sid for sid in where if sid in after)}
        elif where:
            said[row["id"]] = {"state": "earlier", "reason": "Planned in the earlier steps: %s" % ", ".join(where)}
    lines = ["Part %d of plan %s." % (part["number"], source[:14]), "", "Steps"]
    lines += ["%d. [%s] %s" % (i, s["id"], s["text"]) for i, s in enumerate(steps, 1)]
    if needs:
        lines += ["", "Needs from an earlier part"] + ["- %s needs %s" % (k, ", ".join(v)) for k, v in needs.items()]
    if after:
        lines += ["", "Left for later: " + ", ".join(after)]
    lines += ["", "The approach, risks, tests and verification of the full plan apply. Its own text stays in that plan."]
    return dict(version["sections"], text="\n".join(lines), steps=steps,
                assumptions=list(version.get("assumptions") or []), dispositions=said,
                part={"of": source, "before": list(known.get("before") or []) + before,
                      "remaining": after + list(known.get("remaining") or []), "needs": needs})


# ---------------------------------------------------------------- two versions side by side

def _plain(value):
    return " ".join(str(value or "").split()).lower()


def _listed(rows, section):
    """{plain wording: wording} of a generated plan's list, else of the lines of its section."""
    found = [" ".join(str(r).split()).lstrip("-* ")[:300] for r in rows or section.splitlines() if model.meaningful(r)]
    return {_plain(r): r for r in found if not _plain(r).startswith("unknown:")}


def _tests(version):
    rows = [t.get("scenario") for t in (version.get("details") or {}).get("tests") or [] if isinstance(t, dict)]
    return _listed(rows, version["sections"]["testing"])


def _risks(version):
    return _listed((version.get("details") or {}).get("risks"), version["sections"]["risks"])


def _core(version):
    """What a version asks for, without its wording of the whole text, its origin or its parent."""
    return [[[s["id"], _plain(s["text"]), s.get("kind", "implementation"), sorted(s.get("criteria") or []),
              sorted(s.get("depends_on") or []), _plain(s.get("supporting"))] for s in version["steps"]],
            {k: _plain(v) for k, v in version["sections"].items()}, [_plain(a) for a in version.get("assumptions") or []],
            version.get("dispositions") or {}, version.get("part")]


def changes(old, new, old_baseline, new_baseline=None):
    """What a new version adds, removes and leaves open against an earlier one: for a person who chooses. Pure.

    `unhelpful` is an improvement without a change, or one that closes none of the open criterion gaps. No score takes
    part. Lists are cut at 20 with their full count in `counts`."""
    was, now = {s["id"]: s for s in old["steps"]}, {s["id"]: s for s in new["steps"]}
    links = {c["id"]: c for c in criteria(old, old_baseline)}
    mapping = [{"criterion": c["id"], "from": [links[c["id"]][k] for k in ("implementation", "verification")]
                if c["id"] in links else None, "to": [c["implementation"], c["verification"]]}
               for c in criteria(new, new_baseline or old_baseline)]
    before, after = _tests(old), _tests(new)
    check = lambda steps, other: [{"step": s["id"], "text": s["text"][:300], "criteria": s.get("criteria") or []}  # noqa: E731
                                  for s in steps.values() if s.get("kind") == "verification" and
                                  (other.get(s["id"]) or {}).get("kind") != "verification"]
    known_risks = _risks(old)
    open_ = [{(g["code"], g["criterion"]): g for g in criterion_gaps(v, b)}
             for v, b in ((old, old_baseline), (new, new_baseline or old_baseline))]
    lists = {
        "mapping": [m for m in mapping if m["from"] != m["to"]],
        "steps_added": [sid for sid in now if sid not in was], "steps_removed": [sid for sid in was if sid not in now],
        "steps_changed": [sid for sid in now if sid in was and _core(dict(new, steps=[now[sid]]))[0]
                          != _core(dict(old, steps=[was[sid]]))[0]],
        "checks_added": check(now, was), "checks_removed": check(was, now),
        "tests_added": [t for k, t in after.items() if k not in before],
        "tests_removed": [t for k, t in before.items() if k not in after],
        "risks_added": [r for k, r in _risks(new).items() if k not in known_risks],
        "gaps_closed": [g["text"] for k, g in open_[0].items() if k not in open_[1]],
        "gaps_new": [g["text"] for k, g in open_[1].items() if k not in open_[0]],
        "gaps_unchanged": [g["text"] for k, g in open_[1].items() if k in open_[0]]}
    same = _core(old) == _core(new) and (new.get("source") == "claude" or _plain(old["text"]) == _plain(new["text"]))
    asked = {k for k, g in open_[0].items() if not g["disposition"]}  # a gap you explained is no reason to try again
    repeated = bool(asked) and asked <= set(open_[1])
    lost = len(lists["checks_removed"]) + len(lists["tests_removed"])
    worse = {c for _, c in open_[1]} - {c for _, c in open_[0]}  # a criterion that was planned before
    said = ["The improvement leaves the same gap open: %s" % next(open_[1][k]["text"] for k in open_[1] if k in asked)] if repeated else []
    if lost:
        said.append("It removes %d check%s or test%s of the earlier plan." % ((lost,) + (("", "") if lost == 1 else ("s", "s"))))
    if worse:
        said.append("It leaves open what was planned before: %s." % ", ".join(sorted(worse)))
    return dict({k: v[:20] for k, v in lists.items()}, counts={k: len(v) for k, v in lists.items()}, no_change=same,
                repeated_gaps=repeated, regression=bool(lost or worse), unhelpful=same or repeated,
                summary="The improvement changes nothing." if same else " ".join(said))


# ---------------------------------------------------------------- the C8 report

def _derived(details):
    """What was filled in from the generated plan's own mapping or dependencies, not stated for the step."""
    found = details.get("derived") or {}
    return ["Step %s is linked to %s because the plan's criterion mapping names it there." % (sid, ", ".join(cids))
            for sid, cids in (found.get("links") or {}).items()] + [
        "Step %s is marked supporting because a linked step depends on it." % sid for sid in found.get("supporting") or []]


def _answer(version, baseline, state, errors, **more):
    ids = [v.get("id") if isinstance(v, dict) and isinstance(v.get("id"), str) else None for v in (version, baseline)]
    out = {"v": VERSION, "plan": ids[0], "baseline": ids[1],
           "parent": version.get("parent") if isinstance(version, dict) else None, "state": state, "errors": errors,
           "gaps": [], "criteria": [], "supporting": [], "assumptions": [], "omitted": [], "requirements": None,
           "part": None, "parts": [], "deferred": [], "split": None, "limits": None}
    out.update(more)
    out["digest"] = model.digest(out)
    return out


def _review(version, baseline, code):
    return _answer(version, baseline, "review_required", [_row(code, REVIEW)])


def _unreadable(version, baseline, plans):
    """The code of what makes this version impossible to judge, or None."""
    if not isinstance(version, dict) or not isinstance(version.get("id"), str) or not isinstance(version.get("steps"), list) \
            or not isinstance(version.get("sections"), dict) \
            or not all(isinstance(s, dict) and isinstance(s.get("id"), str) for s in version["steps"]):
        return "unreadable_plan"
    if not isinstance(baseline, dict) or not isinstance(baseline.get("id"), str) \
            or not isinstance(baseline.get("criteria"), list) or baseline.get("completeness") not in REQUIREMENTS:
        return "unreadable_requirements"
    if any(not isinstance(v.get("schema_version"), int) or v["schema_version"] > model.SCHEMA for v in (version, baseline)):
        return "newer_format"
    if version.get("baseline") != baseline["id"]:
        return "other_requirements"
    if version.get("part") and plans is not None and version["part"]["of"] not in plans:
        return "missing_source"
    return None


def report(version, baseline, *, plans=None, select=None, max_bytes=MAX_BYTES):
    """The C8 plan quality report of one saved version (docs/session-plans.md lists the fields and codes).

    `plans` ({id: version} of the task) lets a saved part be compared with the plan it came from. `select` (a part's ID
    or a list of steps) chooses the part to show; without it that is the full plan, or its first part when the plan is
    larger than one session. The report never raises: what it can't judge is `review_required`."""
    try:
        code = _unreadable(version, baseline, plans)
        return _review(version, baseline, code) if code else _judge(version, baseline, plans, select, max_bytes)
    except (AttributeError, IndexError, KeyError, RecursionError, TypeError, ValueError):
        return _review(version, baseline, "unreadable_plan")


def _judge(version, baseline, plans, select, max_bytes):
    steps = version["steps"]
    errors = model.step_problems(steps, baseline, version.get("part")) if steps else [_row("no_steps", ERRORS)]
    sound = not errors
    order = [s["id"] for s in steps]
    groups = split(version, baseline) if sound else [order]
    parts = [_preview(version, baseline, groups, i) for i in range(len(groups))] if steps else []
    found = _select(version, baseline, groups, select) if steps else None
    if select is not None and found is None:
        return _review(version, baseline, "unknown_selection")
    part = _preview(version, baseline, *found) if found else None
    gaps = _gaps(version, baseline, plans)
    if len(groups) > 1:
        gaps.append(_row("more_than_one_session", GAPS))
    used = part["bytes"] if part and select is not None else _size(essential(version, baseline, set(order)))
    if used > max_bytes:
        errors.append(_row("too_large", ERRORS, args=(used, max_bytes)))
    above, saved = model.ancestors(steps), version.get("part")
    linked = [s["id"] for s in steps if s.get("criteria")]
    details, deferred = version.get("details") or {}, [sid for sid in order if part and sid not in set(part["steps"])]
    omitted = [dict(o) for o in (details.get("context") or {}).get("omitted") or []]
    if deferred:
        omitted.append({"what": "steps", "count": len(deferred), "reason": "Not in the shown part: " + ", ".join(deferred)})
    if saved and saved["remaining"]:
        omitted.append({"what": "steps", "count": len(saved["remaining"]),
                        "reason": "Left in the full plan: " + ", ".join(saved["remaining"])})
    count = lambda wanted: sum(1 for c in baseline["criteria"] if c["excluded"] is wanted)  # noqa: E731
    return _answer(
        version, baseline, "blocked" if errors else "gaps" if gaps else "ready", errors, gaps=gaps,
        criteria=criteria(version, baseline),
        supporting=[{"step": s["id"], "reason": s["supporting"], "leads_to": [x for x in linked if s["id"] in above[x]]}
                    for s in steps if s.get("supporting") and not s.get("criteria")],
        assumptions=[{"text": a, "source": source} for source, rows in (
            ("plan", version.get("assumptions")), ("requirements", baseline.get("assumptions")),
            ("missing information", details.get("missing")), ("derived", _derived(details))) for a in rows or []],
        omitted=omitted, part=part, parts=parts,
        deferred=deferred + (list(saved["remaining"]) if saved else []), split=dict(saved) if saved else None,
        requirements={"completeness": baseline["completeness"], "label": REQUIREMENTS[baseline["completeness"]],
                      "confirmed": count(False), "excluded": count(True),
                      "missing": list((baseline.get("coverage") or {}).get("gaps") or [])},
        limits={"bytes": used, "max_bytes": max_bytes, "unit": UNIT, "steps": len(steps), "part_steps": PART_STEPS,
                "part_bytes": PART_BYTES, "one_session": len(groups) == 1})


def usable(out):
    """True only for a report of a known format that lets an approval go on."""
    return isinstance(out, dict) and out.get("v") == VERSION and out.get("state") in ("ready", "gaps") \
        and out.get("errors") == []
