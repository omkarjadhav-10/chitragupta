"""What closing a Companion task may claim: one pure decision over the saved record, its requirement ledger and the ticket's
current sources. No file, clock, model or network, and it never raises. The rules for people: docs/verification-scope.md.

Two closures exist. `verified`: the whole confirmed scope is proved. `known_work`: everything known is proved, and what is not
confirmed is named. Both need the developer's explicit decision; nothing here closes, reopens or saves anything.
`companion.complete` asks the same question again inside the writer lock, and every surface reads the answer from
`companion.resume(wid)["closure"]` instead of working one out.

Only a result proves something: a test or CI run, or an acceptance observation with its actor, time, revision and limits, seen
on the recorded state of the code. A score, a plan step, a merged pull request, a decision text or a Jira status never does.
A listed check stays text until such a result names it. Its ID comes from its exact text, so lists saved before this module
existed get the same IDs.
"""
import datetime as _dt
import json
import re

from . import workflowmodel as model

V = 1
VERIFIED, KNOWN_WORK, EARLIER = "verified", "known_work", "earlier_rule"
CLOSURES = (VERIFIED, KNOWN_WORK)
CLOSED_LABEL = {VERIFIED: "Completed", KNOWN_WORK: "Known work closed", EARLIER: "Completed under the earlier rule"}
CLOSABLE = ("awaiting_verification", "pr_review")  # the stages a task can be closed from
CUT = "[truncated]"  # how common.truncate ends a command that testruns.record could not keep whole
SIZE = 32768  # bytes of JSON a cut decision may take (trim): half of what a surface answers with
PARTS = {"head": "commit", "worktree": "clean working tree", "config": "configuration", "environment": "environment",
         "repo_id": "repository", "location": "folder"}
STAGE_REPAIR = {"in_development": "Request verification and list what is left to check.",
                "paused": "Prepare the continuation of the task first.",
                "approved": "Link the session that ran the approved copy first.",
                "execution_ready": "Link the session that ran the approved copy first."}
AGAIN = "Check it again on the current state of the code and record the result."
FIX = "Fix it, record the new state of the code and check it again. A note can't settle a failing result."
CONFIRM = "Pause the task and confirm the full requirements, or close only the known work."
# Why a closure is refused. code: (the closures it stops, a sentence, what to do). Listed in the order they are shown:
# what stops every closure first, then what stops only one of them.
BLOCKERS = {
    "unreadable": (CLOSURES, "What is recorded about this task can't be read, so nothing can be claimed for it.",
                   "Reload it. If this stays, recover the task (Companion guide, Storage and recovery)."),
    "archived": (CLOSURES, "The task is archived.", "Its history stays readable. Start a new attempt for further work."),
    "closed": (CLOSURES, "The task is closed.", "Reopen it with a reason before you make a new claim."),
    "wrong_stage": (CLOSURES, "Only work in verification or PR review can be closed; this task is {detail}.",
                    "Plan the work, approve the plan and link the session that ran it first."),
    "review_again": (CLOSURES, "The task was reopened and nothing was checked again since. The reason was: {detail}",
                     "Look at that reason, record what you find, then recheck the saved evidence."),
    "criterion_failing": (CLOSURES, "{ref} fails: {detail}.", FIX),
    "check_failing": (CLOSURES, "A listed check fails: {detail}.", FIX),
    "no_criteria": (CLOSURES, "No criterion applies, so nothing says what this task must do.",
                    "Pause the task and confirm at least one requirement."),
    "context_unknown": (CLOSURES, "The current state of the code is not fully recorded; missing: {detail}.",
                        "Record the current context: commit, clean working tree, configuration and environment."),
    "criterion_stale": (CLOSURES, "The proof of {ref} no longer applies: {detail}.", AGAIN),
    "criterion_partial": (CLOSURES, "{ref} is proved only in part.", "Record a result that covers the whole criterion."),
    "criterion_unverified": (CLOSURES, "{ref} is not proved: {detail}.",
                             "Map a test or CI run to it, or record an acceptance observation on the current commit."),
    "check_stale": (CLOSURES, "A listed check is out of date: {detail}.", AGAIN),
    "check_open": (CLOSURES, "A listed check is open: {detail}.",
                   "Record its result: a test or CI run, or your own acceptance observation."),
    "pr_open": (CLOSURES, "Pull request {detail} is still open.",
                "Merge or close it on the Git host. The next branch check sees it."),
    "uat_open": (CLOSURES, "UAT is not settled: {detail}", "Do what the release reminder asks. A note can't settle it."),
    "requirements_changed": ((VERIFIED,), "The {detail} in Jira changed after you confirmed these requirements.", CONFIRM),
    "scope_partial": ((VERIFIED,), "The requirements are partial: what else the ticket asks is not confirmed.", CONFIRM),
    "scope_unavailable": ((VERIFIED,), "The ticket's own requirements were not available; only your own criteria are known.",
                          CONFIRM),
    "scope_complete": ((KNOWN_WORK,), "The requirements are confirmed as complete, so no part of the scope is left open.",
                       "Complete the task as verified."),
}
SCOPE = ("requirements_changed", "scope_partial", "scope_unavailable")  # what stops only a claim about the whole ticket
# What stays unknown, also after a closure. code: (a sentence, what would settle it).
LIMITS = {
    "scope_partial": ("What else the ticket asks is not confirmed.", "Confirm the full requirements."),
    "scope_unavailable": ("What the ticket itself asks is not known; only your own criteria were checked.",
                          "Confirm the requirements once the ticket can be read."),
    "requirements_changed": ("The {detail} in Jira changed after these requirements were confirmed; the proof is for the "
                             "earlier wording.", "Compare the requirements with Jira and confirm them again."),
    "requirements_unclear": ("The saved Jira card is not the one these requirements were confirmed from, and whether the "
                             "wording differs is not known.", "Compare the requirements with Jira."),
    "requirements_unread": ("No Jira card is saved here, so a later change of the requirements can't be seen.",
                            "The background run saves the card once the Jira connection works."),
    "plan_part": ("The plan is one part of a larger one; {detail} stay in the full plan.",
                  "Plan the next part as a version of its own."),
    "self_reported": ("Your own observation is the proof of {detail}, not a captured run.",
                      "Map a captured test or CI run where there is one."),
    "optional_open": ("An optional check was not done: {detail}.", "Record its result, or say why it is not needed."),
    "not_needed": ("You set an optional check aside: {detail}.", "Record its result if it matters after all."),
    "no_pull_request": ("Closed without a merged pull request: {detail}", "Nothing to do if none was needed."),
    "run_failed": ("A captured run failed after the newest proof was recorded and is linked to no criterion: {detail}.",
                   "Link it if it matters for this task, or run it again."),
    "moved_on": ("The recorded state of the code changed after this closure; the proof is for the earlier one.",
                 "Reopen the task if that change matters for it."),
    "later_results": ("Later results are seen here only when they were recorded on this ticket.",
                      "Record what you learn elsewhere, or reopen the task."),
    "earlier_rule": ("It was completed before Chitragupta asked for a confirmed scope and settled checks.",
                     "Reopen the task and check it again to make a new claim."),
    "earlier_checks": ("Listed then and never settled: {detail}.", "Reopen the task to settle them."),
    "earlier_unknown": ("What was checked then is not recorded.", "Reopen the task and check it again."),
}
# Why an action's input is refused (the `code` of a 400 answer). A closure is refused with a BLOCKERS code as well.
REFUSALS = {
    "decision_missing": "record an explicit completion decision",
    "closure_unknown": "close the task as verified or as known_work",
    "rationale_missing": "say why the rest of the ticket stays unconfirmed",
    "rationale_unexpected": "a reason for open scope belongs to a closure as known_work",
    "pr_reason_missing": "no merged PR observed; record why a PR is not required",
    "closure_changed": "what is known about this task changed since you read it; reload it and decide again",
    "check_unknown": "that is not a listed check of this task; reload the task",
    "check_not_proof": "only a test or CI run, or an acceptance observation, settles a listed check",
    "check_mandatory": "a mandatory check is settled only by a result; it can't be set aside",
    "check_failing": "a result of this check failed; it can't be set aside",
    "check_reason_missing": "say why this check is not needed",
    "check_closed": "the task is closed; reopen it before you settle a check",
    "mapping_mixed": "setting a check aside is a decision of its own; it takes no evidence, criterion or step",
    "checks_missing": "list the remaining checks (1 to 50)",
    "check_blank": "a remaining check is empty",
    "check_repeated": "a check is listed twice",
    "checks_too_many": "a task can list at most 50 checks, those listed earlier included; settle or merge some first",
    "implementation_unproven": "current evidence does not support completed implementation; request verification without "
                               "claiming it",
    "explanation_missing": "explain why the completed task reopens",
    "target_unknown": "reopen to awaiting_verification, pr_review or paused",
    "not_closed": "only a closed task can be reopened",
}


class Refused(ValueError):
    """An action the rules don't allow. `code` is a REFUSALS or BLOCKERS code; `blockers`: what stops the asked closure."""

    def __init__(self, code, message="", blockers=()):
        super().__init__(message or REFUSALS[code])
        self.code, self.blockers = code, list(blockers)


# ---------------------------------------------------------------- listed checks

def check_id(text, nth=0):
    """The stable ID of a listed check: its exact text, and its place among checks with the same text."""
    return "k_" + model.digest([text, nth])[:24]


def listed(request):
    """[{"id", "text", "optional"}] of a verification request, in its order. The texts stay exactly as saved; a list from
    before the IDs existed gets the same ones, and all of its checks are mandatory."""
    request = request if isinstance(request, dict) else {}
    optional, seen, out = set(request.get("optional") or []), {}, []
    for text in request.get("checks") or []:
        text = text if isinstance(text, str) else str(text)
        nth = seen[text] = seen.get(text, -1) + 1
        kid = check_id(text, nth)
        out.append({"id": kid, "text": text, "optional": kid in optional})
    return out


# ---------------------------------------------------------------- the decision

def decide(rec, ledger, sources):
    """May this task be closed now, and what would stay unconfirmed? Pure, and it never raises.

    rec      the normalized workflow record (workflowstore.load)
    ledger   companionevidence.judged: the requirement ledger of its current baseline, with `context`: the recorded state
             of the code
    sources  companionevidence.sources rows of its ticket: pull requests, release reminders, runs, the Jira card

    The fields and codes are listed in docs/verification-scope.md. `allowed` follows from `blockers` alone. A failure gives
    a decision that allows nothing."""
    try:
        return _seal(_decide(rec, ledger, sources or {}))
    except Exception as exc:  # noqa: BLE001 - a surface must always get an answer, and never a permission
        return _seal(_unreadable(type(exc).__name__))


def readable(found):
    """Whether a surface may use this decision: a known format that says what is allowed."""
    return isinstance(found, dict) and found.get("v") == V and isinstance(found.get("allowed"), dict) \
        and isinstance(found.get("blockers"), list)


def stopping(found, how):
    """The blockers of one closure, most important first."""
    return [b for b in found["blockers"] if how in b["stops"]]


def asking(found):
    """What a closure still has to say when it comes without a reason for a missing pull request: [] or one blocker row."""
    if not found["pr"]["reason_needed"]:
        return []
    other = found["pr"]["other"]
    text = ("PR not merged: %s; record why a PR is not required" % ", ".join(other)) if other else REFUSALS["pr_reason_missing"]
    return [{"code": "pr_reason_missing", "ref": None, "detail": "", "text": text, "stops": list(CLOSURES),
             "repair": "Say why this task needs no merged pull request."}]


def _seal(found):
    found["allowed"] = {how: not stopping(found, how) for how in CLOSURES}
    found["digest"] = model.digest(found)
    return found


def _blocker(code, ref=None, detail="", repair=None):
    stops, text, usual = BLOCKERS[code]
    return {"code": code, "ref": ref, "detail": detail, "text": text.format(ref=ref, detail=detail),
            "repair": repair or usual, "stops": list(stops)}


def _limit(code, detail="", refs=()):
    text, repair = LIMITS[code]
    return {"code": code, "text": text.format(detail=detail), "repair": repair, "refs": list(refs)}


def _unreadable(why):
    return {"v": V, "baseline": None, "revision": None, "label": "Nothing can be claimed: the record can't be read",
            "scope": {"state": "unavailable", "confirmed": None, "label": "Requirements unavailable", "gaps": [], "left_out": []},
            "counts": dict.fromkeys(("applicable", "verified", "excluded", "failing", "stale", "partial", "unverified",
                                     "checks", "open_checks"), 0),
            "criteria": [], "checks": [], "blockers": [_blocker("unreadable", detail=why)], "limits": [],
            "needs": {how: [] for how in CLOSURES}, "pr": _pull_requests({}), "reopened": None, "closed": None}


def _decide(rec, ledger, sources):
    base = rec["baselines"][rec["baseline"]]
    current = dict(ledger.get("context") or {})
    plan_id = rec.get("approved_plan") or rec.get("selected_plan")
    news = {} if rec["stage"] == "completed" else None
    runs = _newest_runs(sources, current, news)
    results = _Results(rec, base["id"], current, sources, runs)
    known = {c["id"]: c for c in base["criteria"]}
    criteria = [_criterion(row, known[row["criterion"]], results) for row in ledger["rows"]]
    checks = [_check(c, rec, base["id"], plan_id, current, results) for c in listed(rec.get("verification_request"))]
    drift, parts = _drift(rec, base, sources)
    scope = _scope(rec, base, (rec.get("plans") or {}).get(plan_id) or {}, drift, parts)
    counts = _counts(criteria, checks)
    prs = _pull_requests(sources)
    uat = sorted((r["id"], r.get("label") or "") for r in sources.values() if r.get("kind") == "release"
                 and r.get("outcome") == "warn" and str(r.get("release_kind") or "").startswith("uat"))
    reopened = _reopened(rec)
    state, open_ = _state_blockers(rec, reopened), _proof_blockers(criteria, checks, counts, current)
    open_ += [_blocker("pr_open", ref, "#" + ref.rsplit(":", 1)[-1]) for ref in prs["open"]]
    open_ += [_blocker("uat_open", ref, words) for ref, words in uat]
    if drift == "changed" and base["completeness"] == "complete":
        open_.append(_blocker("requirements_changed", base["id"], parts))
    else:
        open_.append(_blocker("scope_" + scope["state"], base["id"]))
    asks = ["decision"] + (["pr_not_required"] if prs["reason_needed"] else [])
    out = {"v": V, "baseline": base["id"], "revision": rec.get("revision"), "scope": scope, "counts": counts,
           "criteria": criteria, "checks": checks,
           "blockers": state if rec.get("archived") or rec["stage"] == "completed" else state + open_,
           "limits": _limits(scope, drift, parts, criteria, checks, _unlinked(runs, results, _proved_at(criteria))),
           "needs": {VERIFIED: asks, KNOWN_WORK: asks[:1] + ["rationale"] + asks[1:]}, "pr": prs, "reopened": reopened,
           "label": label(counts, scope["state"])}
    out["closed"] = _closed(rec, out, open_, news, results, current)
    if out["closed"]:
        since = out["closed"]["contradicted"]
        out["label"] = out["closed"]["label"] + (" · a later result contradicts it" if any(r["contradicts"] for r in since)
                                                 else " · something came in since" if since else "")
    return out


# ---------------------------------------------------------------- results against the recorded state of the code

def _join(words):
    words = list(words)
    return " and ".join([", ".join(words[:-1]), words[-1]] if len(words) > 1 else words)


def _quote(text, limit=160):
    text = " ".join(str(text or "").split())
    return '"%s"' % (text if len(text) <= limit else text[:limit - 1].rstrip() + "…")


def _missing(context):
    return [PARTS[k] for k in PARTS if model._unknown((context or {}).get(k))]


def _fits(saved, current):
    """workflowmodel.applies with a reason a person can act on: (current | historical | unknown, why)."""
    saved = saved if isinstance(saved, dict) else {}
    state = model.applies({"context": saved}, current)[0]
    if state == "historical":
        changed = [k for k in PARTS if not model._unknown(saved.get(k)) and not model._unknown(current.get(k))
                   and saved[k] != current[k]]
        rest = _join(PARTS[k] for k in changed if k != "head")
        if "head" not in changed:
            return state, "the %s changed since" % rest
        if _same_commit(saved["head"], current["head"]):
            return state, "its commit and the current one are written in different lengths; record the full commit ID for both"
        return state, "it was seen on commit %s, the current one is %s%s" % (
            saved["head"][:12], current["head"][:12], ", and the %s changed too" % rest if rest else "")
    if state == "unknown":
        own = _missing(saved)
        return state, ("missing in the result: " + _join(own) if own else
                       "missing in the recorded state of the code: " + _join(_missing(current)))
    return state, ""


def _same_commit(a, b):
    return isinstance(a, str) and isinstance(b, str) and min(len(a), len(b)) >= 7 and (a.startswith(b) or b.startswith(a))


def _elsewhere(context, current, commits=True):
    """Whether a run is known to come from another folder, repository or (with `commits`) commit than the recorded one."""
    context, both = context if isinstance(context, dict) else {}, lambda k: context.get(k) and current.get(k)
    return any(both(k) and context[k] != current[k] for k in ("location", "repo_id")) or \
        bool(commits and both("head") and not _same_commit(context["head"], current["head"]))


def _what(row):
    """What a captured run ran: (kind, the command) or (kind, the check, its pull request), without the attempt number. A
    command longer than what is saved is like no other run: two of them may differ where they were cut."""
    label = str(row.get("label") or "")
    if row.get("kind") == "ci":
        return "ci", re.sub(r" \(attempt \d+\)$", "", label), str(row.get("source_ref") or "").rsplit(":ci:", 1)[0]
    return row.get("kind"), label, row.get("id") if label.endswith(CUT) or not label else ""


def _withdrawn(row, state, sources, runs):
    """A saved captured run that says passed proves nothing once its source says otherwise, or once a later run of the same
    command or check failed on the same state of the code: (outcome now, why, that later run or None). None while it holds."""
    if row.get("kind") in model.MANUAL or row.get("outcome") != "passed":
        return None
    now, last = (sources.get(row.get("id")) or {}).get("outcome"), runs.get(_what(row))
    if now not in (None, "passed"):
        return now, "the run it came from is now recorded as " + str(now), None
    if state == "current" and last and last["outcome"] == "failed" \
            and _instant(last["observed_at"]) > _instant(row.get("observed_at")):
        return "failed", "the same %s failed in a later run" % ("check" if row["kind"] == "ci" else "command"), last["id"]
    return None


def standing(evidence, sources, current):
    """The saved results as they stand now, for the requirement ledger (workflowmodel.verification): a captured run that no
    longer holds has the outcome it has now, and `withdrawn` says why. A copy; what was linked stays saved as it was."""
    runs, out = _newest_runs(sources, current), []
    for e in evidence or []:
        gone = isinstance(e, dict) and e.get("kind") in model.VERIFYING and \
            _withdrawn(e, _fits(e.get("context"), current)[0], sources, runs)
        out.append(dict(e, outcome=gone[0], withdrawn=gone[1]) if gone else e)
    return out


def _newest_runs(sources, current, news=None):
    """Newest run per command or check on this checkout and commit. Filter before ranking so a newer pass
    elsewhere can't hide a failure here. Closed tasks also show news from other commits in this checkout."""
    out = {}
    for row in sources.values():
        if row.get("kind") not in ("test", "ci") or row.get("outcome") not in ("passed", "failed") or not row.get("observed_at"):
            continue
        what, ctx = _what(row), row.get("context")
        if news is not None and not _elsewhere(ctx, current, commits=False):
            if what not in news or _instant(row["observed_at"]) > _instant(news[what]["observed_at"]):
                news[what] = row
        if not _elsewhere(ctx, current) and (what not in out or _instant(row["observed_at"]) > _instant(out[what]["observed_at"])):
            out[what] = row
    return out


def _unlinked(runs, results, since):
    """Captured runs that failed after `since` here and are linked to nothing: known, and nobody has said what they mean."""
    return [] if since is None else sorted(
        (row for row in runs.values() if row["outcome"] == "failed" and row["id"] not in results.linked
         and row["id"] not in results.contested and _instant(row["observed_at"]) > since), key=lambda row: row["id"])


def _proved_at(criteria):
    """When the newest proof was seen, or None while nothing is proved."""
    return max((_instant(c["proof"]["at"]) for c in criteria if c["proof"]), default=None)


def _instant(value):
    try:
        return _dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (ValueError, OSError, OverflowError):
        return 0.0


class _Results:
    """The saved results of a record, each judged once: does it apply to the recorded state of the code, and does the source
    it was copied from still say the same? Only kinds that can prove something are kept."""

    def __init__(self, rec, baseline, current, sources, runs):
        self.criteria, self.earlier, self.checks = {}, {}, {}  # of this baseline, of earlier ones, by listed check
        self.linked, self.ran = set(), set()  # the IDs of all results, and what the passing captured ones ran
        self.back, self.contested = set(), set()  # results their source took back, and later runs that contest one
        for n, e in enumerate(rec.get("evidence") or []):
            if not isinstance(e, dict) or e.get("kind") not in model.VERIFYING:
                continue
            self.linked.add(e.get("id"))
            state, why = _fits(e.get("context"), current)
            if state == "current" and not model.scoped(e):
                state, why = "unknown", "its actor, time, revision or limits are not recorded"
            r = {"e": e, "state": state, "why": why, "outcome": e.get("outcome"), "order": (_instant(e.get("observed_at")), n)}
            if e["kind"] not in model.MANUAL:
                self._ask_the_source(r, sources, runs)
            place = self.criteria if e.get("baseline") == baseline else self.earlier
            for cid in e.get("criteria") or []:
                place.setdefault(cid, []).append(r)
            marks = e.get("checks") if isinstance(e.get("checks"), dict) else {}
            for kid, mark in marks.items():
                self.checks.setdefault(kid, []).append((r, mark if isinstance(mark, dict) else {}))

    def _ask_the_source(self, r, sources, runs):
        if r["outcome"] == "passed":
            self.ran.add(_what(r["e"]))
        gone = _withdrawn(r["e"], r["state"], sources, runs)
        if gone:
            now, r["why"], r["later"] = gone
            r["outcome"], r["taken"] = "failed" if now == "failed" else "taken back", True
            if r["later"]:
                self.contested.add(r["later"])
            else:
                self.back.add(r["e"].get("id"))


def _newest(rows):
    return max(rows, key=lambda r: r["order"])


def _strongest(rows):
    """A captured run before an observation of your own, then the newest."""
    return max(rows, key=lambda r: (r["e"]["kind"] not in model.MANUAL, r["order"]))


def _proof(r):
    e = r["e"]
    manual = e["kind"] in model.MANUAL
    return {"evidence": e.get("id"), "kind": e["kind"], "basis": "self-reported" if manual else "captured",
            "actor": e.get("actor") or e.get("mapped_by"), "at": e.get("observed_at"),
            "revision": (e.get("context") or {}).get("head") or e.get("revision"), "method": e.get("label") or "",
            "limits": e.get("limits") or ""}


def _story(r):
    """Why this result proves nothing: it doesn't apply, it failed on an earlier state, or it never passed."""
    if r["outcome"] == "passed" or r.get("taken"):
        return r["why"]
    first = "it failed when it was last checked" if r["outcome"] == "failed" else \
        "the recorded result is %s, not passed" % _quote(r["outcome"] or "unknown")
    return first + ("; " + r["why"] if r["why"] else "")


def _failed(rows, passed):
    r = _newest(rows)
    why = r["why"] if r.get("taken") else "a result on the current state failed (%s)" % _quote(r["e"].get("label"))
    return why + ("; a passing one doesn't outweigh it" if passed else "")


def _criterion(row, criterion, results):
    cid = row["criterion"]
    out = {"id": cid, "state": "unverified", "reason": "", "evidence": [], "proof": None, "was": None}
    if row.get("excluded"):
        return dict(out, state="excluded", reason=criterion.get("rationale") or "")
    mine, earlier = results.criteria.get(cid, []), results.earlier.get(cid, [])
    live = [r for r in mine if r["state"] == "current"]
    bad, good = [r for r in live if r["outcome"] == "failed"], [r for r in live if r["outcome"] == "passed"]
    whole = [r for r in good if r["e"].get("coverage") == "complete"]
    old = [r for r in mine if r.get("taken") or (r["state"] == "historical" and r["outcome"] == "passed")]
    if bad or row.get("failing"):
        return dict(out, state="failing", reason=_failed(bad, good) if bad else "a current result failed",
                    evidence=[i for r in bad for i in (r["e"].get("id"), r.get("later")) if i])
    if whole and row.get("status") == "Verified":  # never more than the ledger says
        best = _strongest(whole)
        return dict(out, state="verified", evidence=[r["e"].get("id") for r in whole], proof=_proof(best))
    if good:
        return dict(out, state="partial", reason="the recorded result covers only a part of it",
                    evidence=[r["e"].get("id") for r in good])
    if old:
        r = _newest(old)
        return dict(out, state="stale", reason=r["why"], evidence=[r["e"].get("id")], was=_proof(r))
    if any(r["outcome"] == "passed" for r in earlier):
        r = _newest([r for r in earlier if r["outcome"] == "passed"])
        return dict(out, state="stale", reason="its proof belongs to earlier requirements", evidence=[r["e"].get("id")],
                    was=_proof(r))
    if mine:
        r = _newest(mine)
        return dict(out, reason=_story(r), evidence=[r["e"].get("id")])
    return dict(out, reason="no result is recorded for it")


def _check(check, rec, baseline, plan, current, results):
    """One listed check. A result settles it for the requirements, the plan and the state of the code it was recorded for; a
    decision that it isn't needed settles an optional one in the same way. A failing result is never set aside."""
    out = dict(check, state="open", by=None, at=None, reason="", evidence=None, proof=None, was=None)
    good, bad, old, vague = [], [], [], []
    for r, mark in results.checks.get(check["id"], []):
        if r["state"] == "current" and r["outcome"] == "failed":
            bad.append(r)
        elif r["outcome"] != "passed":
            (old if r.get("taken") else vague).append((r, mark, _story(r)))
        elif r["e"].get("baseline") != baseline:
            old.append((r, mark, "the requirements changed since"))
        elif mark.get("plan") != plan:
            old.append((r, mark, "the plan changed since"))
        elif r["state"] == "current":
            good.append((r, mark))
        else:
            (old if r["state"] == "historical" else vague).append((r, mark, r["why"]))
    said = lambda r, mark: {"by": mark.get("by"), "at": mark.get("at"), "evidence": r["e"].get("id")}  # noqa: E731
    if bad:
        return dict(out, state="failing", reason=_failed(bad, good), evidence=_newest(bad)["e"].get("id"))
    if good:
        r, mark = max(good, key=lambda x: (x[0]["e"]["kind"] not in model.MANUAL, x[0]["order"]))
        return dict(out, state="verified", proof=_proof(r), reason=r["e"].get("label") or "", **said(r, mark))
    aside = [d for d in rec.get("check_dispositions") or [] if isinstance(d, dict) and d.get("check") == check["id"]]
    if aside and check["optional"]:
        d = aside[-1]
        fits, why = _fits(d.get("context"), current)
        why = "the requirements changed since" if d.get("baseline") != baseline else \
            "the plan changed since" if d.get("plan") != plan else why if fits == "historical" else ""
        return dict(out, state="stale" if why else "not_needed", by=d.get("by"), at=d.get("at"),
                    reason="you set it aside (%s), but %s" % (_quote(d.get("reason")), why) if why else d.get("reason") or "")
    if old:
        r, mark, why = max(old, key=lambda x: x[0]["order"])
        return dict(out, state="stale", reason=why, was=_proof(r), **said(r, mark))
    if vague:
        r, mark, why = max(vague, key=lambda x: x[0]["order"])
        return dict(out, reason=why, evidence=r["e"].get("id"))
    return out


def _counts(criteria, checks):
    n = lambda state: sum(1 for c in criteria if c["state"] == state)  # noqa: E731
    out = {state: n(state) for state in ("verified", "excluded", "failing", "stale", "partial", "unverified")}
    return dict(out, applicable=len(criteria) - out["excluded"], checks=len(checks),
                open_checks=sum(1 for c in checks if _pending(c)))


def _pending(check):
    """Whether a check stands in the way: a mandatory one until a result settles it, an optional one only when it fails."""
    return check["state"] == "failing" or not check["optional"] and check["state"] in ("open", "stale")


# ---------------------------------------------------------------- scope

def _drift(rec, base, sources):
    """What the saved Jira card says about the wording these requirements were confirmed from: ("same" | "changed" |
    "unclear" | "unread", the changed parts). The card's status and update time change all the time and say nothing, so the
    words themselves are compared (companion.requirement_words, kept for each baseline since this version). A description
    longer than what is saved may have changed further down."""
    row = sources.get("requirements:" + str((rec.get("binding") or {}).get("ticket")))
    if not row:
        return "unread", ""
    if row.get("version") == model.digest([base.get("source_revision")])[:16]:
        return "same", ""
    then, now = (rec.get("requirement_words") or {}).get(base["id"]), row.get("words")
    if not isinstance(then, dict) or not isinstance(now, dict):
        return "unclear", ""
    changed = [k for k in sorted(then) if k != "cut" and k in now and now[k] != then[k]]
    if not changed:
        return "unclear" if then.get("cut") or now.get("cut") else "same", ""
    names = {"summary": "title", "description": "description"}
    return "changed", _join(dict.fromkeys(names.get(k, "criteria field") for k in changed))


def _scope(rec, base, plan, drift, parts):
    state = base["completeness"]
    gaps = [str(g) for g in ((base.get("coverage") or {}).get("gaps") or [])[:20]]
    if state == "complete" and drift == "changed":  # complete for a wording Jira no longer has
        state = "partial"
        gaps.insert(0, "Confirmed as complete, but the %s in Jira changed since." % parts)
    elif state == "partial" and not gaps:
        gaps.append("Confirmed as partial; what is missing was not recorded.")
    elif state == "unavailable" and not gaps:
        gaps.append("The ticket's requirements could not be read when the criteria were confirmed.")
    return {"state": state, "confirmed": base["completeness"], "gaps": gaps, "left_out": _left_out(rec, base, plan),
            "label": {"complete": "Requirements confirmed as complete", "partial": "Full scope unconfirmed",
                      "unavailable": "Requirements unavailable"}[state]}


def _each(code, what, where, rows, few=20):
    """One entry for each criterion with its reason, or one for all of them when they are many."""
    if len(rows) > few:
        return [{"code": code, "what": what.replace("criterion", "criteria", 1), "ids": [cid for cid, _ in rows],
                 "reason": "each has its own reason in the " + where}]
    return [{"code": code, "what": what, "ids": [cid], "reason": reason or ""} for cid, reason in rows]


def _left_out(rec, base, plan):
    """What nobody claims to have done or checked, with the reason someone gave. None of it narrows what the ticket asks, and
    none of it is proof."""
    out = _each("excluded", "criterion excluded from the requirements", "requirements",
                [(c["id"], c.get("rationale")) for c in base["criteria"] if c.get("excluded")])
    here = {c["id"] for c in base["criteria"]} | {c.get("parent") for c in base["criteria"]}
    for lineage in [b["lineage"] for b in rec["baselines"].values() if isinstance(b.get("lineage"), dict)]:
        gone = [c["id"] for c in lineage.get("removed") or [] if isinstance(c, dict) and c.get("id") not in here]
        if gone:
            out.append({"code": "removed", "what": "criteria the requirements no longer have", "ids": gone,
                        "reason": str(lineage.get("reason") or "")})
    for state in ("deferred", "accepted"):
        out += _each(state, "criterion the plan leaves open (%s)" % state, "plan",
                     [(cid, row.get("reason")) for cid, row in sorted((plan.get("dispositions") or {}).items())
                      if row.get("state") == state])
    rest = (plan.get("part") or {}).get("remaining") or []
    if rest:
        out.append({"code": "plan_steps", "what": "steps that stay in the full plan", "ids": list(rest),
                    "reason": "this plan is one part of it"})
    return out


def _limits(scope, drift, parts, criteria, checks, unlinked):
    out = [] if scope["confirmed"] == "complete" else [_limit("scope_" + scope["confirmed"])]
    if drift != "same":
        out.append(_limit("requirements_" + drift, parts))
    for row in scope["left_out"]:
        if row["code"] == "plan_steps":
            out.append(_limit("plan_part", "%d step%s" % (len(row["ids"]), "" if len(row["ids"]) == 1 else "s"), row["ids"]))
    own = [c for c in criteria + checks if (c["proof"] or {}).get("basis") == "self-reported"]
    if own:
        kinds = [(sum(1 for c in own if "text" not in c), "criterion", "criteria"),
                 (sum(1 for c in own if "text" in c), "listed check", "listed checks")]
        out.append(_limit("self_reported", _join("%d %s" % (n, one if n == 1 else many) for n, one, many in kinds if n),
                          [c["id"] for c in own]))
    for c in checks:
        if c["optional"] and c["state"] in ("open", "stale"):
            out.append(_limit("optional_open", _quote(c["text"]), [c["id"]]))
        elif c["state"] == "not_needed":
            out.append(_limit("not_needed", "%s (%s)" % (_quote(c["text"]), _quote(c["reason"])), [c["id"]]))
    if unlinked:
        out.append(_limit("run_failed", _join(_quote(r.get("label")) for r in unlinked[:3]) + (
            " and %d more" % (len(unlinked) - 3) if len(unlinked) > 3 else ""), [r["id"] for r in unlinked]))
    return out


def label(counts, scope):
    """One line that never claims more than is known: "1 known criterion verified · full scope unconfirmed"."""
    n, done = counts["applicable"], counts["verified"]
    known = "" if scope == "complete" else "known "
    if not n:
        parts = ["No criterion applies"]
    elif done == n:
        parts = ["%d %s verified" % (n, known + ("criterion" if n == 1 else "criteria"))]
    else:
        parts = ["%d of %d %s verified" % (done, n, known + ("criterion" if n == 1 else "criteria"))]
    parts += ["%d %s" % (counts[k], word) for k, word in (("failing", "failing"), ("stale", "out of date")) if counts[k]]
    parts += {"complete": [], "partial": ["full scope unconfirmed"], "unavailable": ["requirements unavailable"]}[scope]
    if counts["open_checks"]:
        parts.append("%d check%s open" % (counts["open_checks"], "" if counts["open_checks"] == 1 else "s"))
    return " · ".join(parts)


# ---------------------------------------------------------------- what stops a closure

def _state_blockers(rec, reopened):
    if rec.get("archived"):
        return [_blocker("archived")]
    stage = rec["stage"]
    if stage == "completed":
        return [_blocker("closed")]
    if stage not in CLOSABLE:
        return [_blocker("wrong_stage", detail=stage.replace("_", " "), repair=STAGE_REPAIR.get(stage))]
    if reopened and not reopened["reviewed"]:
        return [_blocker("review_again", detail=_quote(reopened["reason"], 300))]
    return []


def _proof_blockers(criteria, checks, counts, current):
    crit = lambda state: [_blocker("criterion_" + state, c["id"], c["reason"]) for c in criteria  # noqa: E731
                          if c["state"] == state]
    text = lambda c: _quote(c["text"]) + ("; " + c["reason"] if c["reason"] else "")  # noqa: E731
    chk = lambda state: [_blocker("check_" + state, c["id"], text(c)) for c in checks  # noqa: E731
                         if c["state"] == state and _pending(c)]
    out = crit("failing") + chk("failing")
    if not counts["applicable"]:
        out.append(_blocker("no_criteria"))
    elif _missing(current):
        out.append(_blocker("context_unknown", detail=_join(_missing(current))))
    return out + crit("stale") + crit("partial") + crit("unverified") + chk("stale") + chk("open")


def _pull_requests(sources):
    prs = sorted((r for r in sources.values() if r.get("kind") == "pr"), key=lambda r: r["id"])
    at = lambda *states: [r["id"] for r in prs if r.get("outcome") in states]  # noqa: E731
    merged, live = at("merged"), at("open", "draft")
    other = [r["id"] for r in prs if r.get("outcome") not in ("merged", "open", "draft")]
    return {"state": "open" if live else "merged" if merged else "not_merged" if other else "none", "merged": merged,
            "open": live, "other": other, "reason_needed": not merged}


# ---------------------------------------------------------------- closed and reopened tasks

def _reopened(rec):
    """The last reopening, while no closure has answered it: when, to which stage, why, how the task had been closed, and
    whether the saved evidence was rechecked since. A version before this one left only the history row."""
    if rec["stage"] == "completed":
        return None
    trail = [h for h in rec.get("history") or [] if isinstance(h, dict) and h.get("trigger") == "reopen"]
    if not trail:
        return None
    last = (rec.get("reopenings") or [None])[-1]
    results = [v for v in rec.get("verifications") or [] if isinstance(v, dict)]
    if isinstance(last, dict) and last.get("at") == trail[-1].get("at"):
        return {"at": last["at"], "to": last.get("to"), "reason": last.get("reason") or "", "closed_as": last.get("closed_as"),
                "reviewed": len(results) > (last.get("verifications") or 0)}
    at = _instant(trail[-1].get("at"))
    return {"at": trail[-1].get("at"), "to": trail[-1].get("to"), "reason": trail[-1].get("note") or "", "closed_as": EARLIER,
            "reviewed": any(_instant(v.get("at")) > at for v in results)}


def _earlier(rec, done):
    """(label, limits) of a completion saved before closures recorded what they rest on: read from what was saved then."""
    limits, scope = [_limit("earlier_rule")], done.get("requirements_completeness")
    result = next((v for v in rec.get("verifications") or [] if isinstance(v, dict) and v.get("id") == done.get("verification")
                   and done.get("verification")), None)
    if scope not in ("complete", "partial", "unavailable") or not result:
        return CLOSED_LABEL[EARLIER] + " · what was checked is not recorded", limits + [_limit("earlier_unknown")]
    rows = [r for r in result.get("rows") or [] if not r.get("excluded")]
    counts = {"applicable": len(rows), "verified": sum(1 for r in rows if r.get("status") == "Verified"),
              "failing": 0, "stale": 0, "open_checks": 0}
    if scope != "complete":
        limits.append(_limit("scope_" + scope))
    checks = listed(rec.get("verification_request"))
    if checks:
        limits.append(_limit("earlier_checks", _join(_quote(c["text"]) for c in checks[:5]) + (
            " and %d more" % (len(checks) - 5) if len(checks) > 5 else ""), [c["id"] for c in checks]))
    return CLOSED_LABEL[EARLIER] + " · " + label(counts, scope) + (
        " · %d listed check%s never settled" % (len(checks), "" if len(checks) == 1 else "s") if checks else ""), limits


def _last(rec):
    done = (rec.get("completions") or [None])[-1]
    return done if isinstance(done, dict) else {}


def _since(done, confirmed, found, open_, runs, results, current):
    """What came in after a closure, read from the live records: [{"code", "ref", "text", "contradicts"}]. Only a failing or
    taken-back result, or a requirement worded differently now, speaks against it. A pull request or a reminder is news."""
    row = lambda b, against, text=None: {"code": b["code"], "ref": b["ref"], "text": text or b["text"],  # noqa: E731
                                         "contradicts": against}
    back = {c["id"] for c in found["criteria"] + found["checks"] if (c["was"] or {}).get("evidence") in results.back}
    out = [row(b, True) for b in open_ if b["code"] in ("criterion_failing", "check_failing")
           or b["code"] in ("criterion_stale", "check_stale") and b["ref"] in back
           or b["code"] == "requirements_changed" and confirmed == "complete"]
    at = _instant(done.get("at"))
    for what, run in sorted(runs.items(), key=lambda kv: kv[1]["id"]) if at else ():
        if run["outcome"] != "failed" or run["id"] in results.linked or run["id"] in results.contested \
                or _instant(run["observed_at"]) <= at:
            continue  # passed, said already or earlier
        same, moved = what in results.ran, _elsewhere(run.get("context"), current)
        out.append({"code": "run_failed", "ref": run["id"], "contradicts": same and not moved, "text":
                    "%s recorded after the closure failed%s: %s.%s" % (
                        "A CI check" if run["kind"] == "ci" else "A test run",
                        " on commit " + run["context"]["head"][:12] if moved else "", _quote(run.get("label")),
                        "" if same else " It is linked to no criterion.")})
    out += [row(b, False, "Pull request %s is open since the closure." % b["detail"]) for b in open_ if b["code"] == "pr_open"]
    out += [row(b, False, "A UAT reminder came in since the closure: " + b["detail"]) for b in open_ if b["code"] == "uat_open"]
    return sorted(out, key=lambda r: not r["contradicts"])


def _closed(rec, found, open_, runs, results, current):
    """How a closed task was closed, from what was saved then, and what has come in since. Nothing reopens by itself: `reopen`
    is only what the developer may send."""
    how = model.closed_as(rec)
    if how is None:
        return None
    done = _last(rec)
    kept = done.get("closure") if how != EARLIER else None
    words, limits = (kept.get("label") or CLOSED_LABEL[how], list(kept.get("limits") or [])) if kept else _earlier(rec, done)
    confirmed = (kept.get("scope") or {}).get("state") if kept else done.get("requirements_completeness")
    since = _since(done, confirmed, found, open_, runs, results, current)
    limits += [x for x in found["limits"] if x["code"] == "requirements_changed" and confirmed != "complete"
               and x["code"] not in {y["code"] for y in limits}]
    if any(c["state"] == "stale" and (c["was"] or {}).get("evidence") not in results.back for c in found["criteria"]):
        limits.append(_limit("moved_on"))
    limits.append(_limit("later_results"))
    return {"as": how, "at": done.get("at"), "label": words, "decision": done.get("decision") or "",
            "rationale": (kept or {}).get("rationale") or "", "scope": confirmed, "counts": (kept or {}).get("counts"),
            "pr": done.get("pr"), "limits": limits, "contradicted": since,
            "reopen": {"target": "pr_review" if since[0]["code"] == "pr_open" else "awaiting_verification",
                       "explanation": " ".join(r["text"] for r in since)[:1500]} if since else None}


def closure(found, how, rationale="", no_pr=""):
    """What a completion keeps of the decision it rests on (completions[].closure), so a later reading needs no guess."""
    limits = found["limits"] + ([_limit("no_pull_request", no_pr)] if no_pr else [])
    return {"v": V, "as": how, "rationale": rationale, "label": CLOSED_LABEL[how] + " · " + found["label"],
            "digest": found["digest"], "scope": dict(found["scope"]), "counts": dict(found["counts"]),
            "checks": found["checks"], "limits": limits}


def summary(rec):
    """How a task was closed, for lists (workflowstore.slim): {"as", "at", "label"}, or None while it is open. From the record
    alone, so it says nothing about later evidence."""
    how = model.closed_as(rec)
    if how is None:
        return None
    try:
        done = _last(rec)
        words = done["closure"]["label"] if how != EARLIER else _earlier(rec, done)[0]
        return {"as": how, "at": done.get("at"), "label": words}
    except (AttributeError, KeyError, TypeError, ValueError):
        return {"as": how, "at": None, "label": CLOSED_LABEL[how]}


# ---------------------------------------------------------------- for the callers

_LEDGER = {"criterion_failing": "Missing", "criterion_partial": "Partial", "criterion_stale": "Unverified",
           "criterion_unverified": "Unverified"}


def refusal(blockers, how=VERIFIED):
    """The Refused of a closure that these blockers stop. The message names up to ten of them and, when the open scope is one,
    how to close what is known: that is all a client from before this rule can show."""
    def phrase(b):
        if b["code"] in _LEDGER:
            return "%s %s%s" % (b["ref"], _LEDGER[b["code"]], " (%s)" % b["detail"] if b["detail"] else "")
        return {"pr_open": "open PR %s" % b["ref"], "uat_open": "release: " + b["detail"][:120]}.get(
            b["code"], b["text"].rstrip("."))
    text = "Not %s. Open mandatory gaps: " % ("completed" if how == VERIFIED else "closed") + \
        "; ".join(map(phrase, blockers[:10])) + \
        (" (and %d more)" % (len(blockers) - 10) if len(blockers) > 10 else "")
    if how == VERIFIED and any(b["code"] in SCOPE for b in blockers):
        text += (". You can close only the known work instead" if all(b["code"] in SCOPE for b in blockers) else
                 ". Settle the other gaps first; then you can close only the known work") + \
            ": as known_work, with the reason why the rest stays unconfirmed."
    return Refused(blockers[0]["code"], text, blockers)


def trim(found, criteria=20, checks=20, others=10, size=SIZE):
    """The decision for a bounded answer, at most `size` bytes: its long lists cut, `more` with how many entries each lost, and
    long texts shortened. What is open comes first in `criteria` and `checks`. The digest stays that of the whole decision."""
    while True:
        out = _cut(found, criteria, checks, others)
        if criteria + checks + others <= 3 or len(json.dumps(out, ensure_ascii=False).encode("utf-8")) <= size:
            return out
        criteria, checks, others = (max(1, n // 2) for n in (criteria, checks, others))


def _cut(found, criteria, checks, others):
    more, scope, done = {}, found.get("scope") or {}, found.get("closed")

    def some(name, rows, limit):
        rows = rows or []
        if len(rows) > limit:
            more[name] = len(rows) - limit
            if name in ("criteria", "checks"):
                rows = sorted(rows, key=lambda r: r["state"] in ("verified", "excluded", "not_needed"))
        return [_short(r) for r in rows[:limit]]
    out = dict(found, criteria=some("criteria", found.get("criteria"), criteria),
               checks=some("checks", found.get("checks"), checks), blockers=some("blockers", found.get("blockers"), others),
               limits=some("limits", found.get("limits"), others),
               scope=dict(scope, gaps=some("gaps", scope.get("gaps"), others),
                          left_out=some("left_out", scope.get("left_out"), others)))
    if done:
        out["closed"] = dict(done, limits=some("closed_limits", done.get("limits"), others),
                             contradicted=some("contradicted", done.get("contradicted"), others))
    return dict(out, more=more)


def _short(value, room=500, few=20):
    """A copy with long texts and long lists of IDs cut. `ids`, which only people read, say how many are missing."""
    if isinstance(value, str):
        return value if len(value) <= room else value[:room - 1].rstrip() + "…"
    if isinstance(value, list):
        return [_short(v) for v in value[:few]]
    if not isinstance(value, dict):
        return value
    out = {k: _short(v) for k, v in value.items()}
    if len(value.get("ids") or []) > few:
        out["ids"].append("and %d more" % (len(value["ids"]) - few))
    return out
