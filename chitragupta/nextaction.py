"""The one next step of a task: its name, where it is done, why it comes first and what it holds up.

`decide(facts)` is pure (no file, clock, network or model) and never raises. The snapshot, the detail, the planner card,
Updates and Home, the command line, the native pane and the dashboard page all show its answer and decide nothing
themselves. It grants nothing: every action is checked again where it is carried out.

`companionviews.task_facts` collects the facts from saved records; docs/changes/A18.md lists every state with its answer,
written by `python -m tests.test_a18_next_action`.

    facts  identity (bool), empty (bool), ready (readiness.next or None), selection {state, ticket, workflow, reason, count},
           suggestion {ticket, workflow, ...} or None, reconcile (how many tasks wait for it), task (below) or None
    task   ticket, workflow, stage, resume_stage, archived, revision, saved_at, behind (records not processed yet),
           recovery [{state, reason, action, blocking}], owners [{workflow, ticket, state}] of the same working tree,
           handoff {dispatch, copied, problem, code, until, continuation} or None, attempt (sessionproof answer) or None,
           job {id, kind, state, since, updated, reserved, silent, reason} or None, release (text) or None, unread,
           plan (plan_state below) or None, child (child_state below) or None, steps {remaining, revalidate, done, text} or None,
           closure (verificationstatus.decide) or None, closed (a list's own mark of it: workflowstore.slim) or None,
           listed (bool): the facts of a list, which judges no proof
"""
from .verificationstatus import CLOSED_LABEL, readable

V = 1
# In this order: a group is looked at only when no group before it has anything.
GROUPS = ("scope", "conflict", "changed", "job", "notice", "stage", "closed")
NO_CLOSURE = "It can't be completed now: what is proven and what is still open could not be worked out."
IN_A_LIST = "Open the task to see what is proven and what is still open."
EXPIRED = "approval expired; review current context and approve again"  # companion.approved_text says the same
MOVED = "context changed after approval; review again"  # so does it here


class Action:
    """`label` names what you do; `short` is the same verb in at most 16 characters. `opens` names a control that only goes to
    the place, where the label is what a button there does. gesture: open (nothing changes), copy (the press copies after a
    fresh check) or select (changes only what you look at). `screen`: the pane's own screen, else it opens `dest`."""

    __slots__ = ("label", "short", "group", "screen", "dest", "section", "gesture", "opens", "then", "first", "kind")

    def __init__(self, label, short, group, dest=None, section=None, screen=None, gesture="open", opens=None, then="", first="",
                 kind=None):
        self.label, self.short, self.group, self.dest, self.section, self.screen = label, short or label, group, dest, section, screen
        self.gesture, self.opens, self.then, self.first = gesture, opens or label, then, first
        self.kind = kind or {"stage": "workflow", "closed": "workflow", "scope": "selection"}.get(group, "recovery")


_PLACE = "Nothing can be prepared, copied or linked before it is clear where this task lives."
_SETTLE = "A new handoff can only follow once the last one is settled, so no work is done twice."
ACTIONS = {
    # scope: whose work, which task
    "setup_profile": Action("Set up profile", None, "scope", "profile", kind="setup",
                            then="Confirm your commit email and accounts there."),
    "open_setup": Action("Open setup", None, "scope", "setup", kind="setup"),
    "choose_task": Action("Choose a task", None, "scope", screen="tasks", then="Choosing starts nothing."),
    "use_suggestion": Action("Use this task", "Use task", "scope", gesture="select", kind="planner",
                             then="It only changes what you look at. Nothing starts."),
    "setup_task": Action("Set up task", None, "scope", "setup_ticket", kind="setup_task",
                         then="Confirm its requirements there. Nothing is saved before you do."),
    # conflict: two possible truths, settled before anything else goes on
    "choose_attempt": Action("Choose an attempt", "Choose attempt", "conflict", screen="attempts", kind="selection",
                             then="Choosing only changes what you look at."),
    "resolve_location": Action("Resolve repository location", "Resolve location", "conflict", "task", "recovery", first=_PLACE),
    "confirm_location": Action("Confirm repository location", "Confirm location", "conflict", "task", "context", first=_PLACE),
    "resolve_identity": Action("Resolve repository identity", "Resolve identity", "conflict", "task", "context", first=_PLACE),
    "confirm_branch": Action("Confirm intended branch", "Confirm branch", "conflict", "task", "context", first=_PLACE),
    "resolve_branch": Action("Resolve deleted branch", "Resolve branch", "conflict", "task", "context", first=_PLACE),
    "resolve_blocker": Action("Resolve blocker", None, "conflict", "task", "recovery", first=_PLACE),
    "review_owner": Action("Review other task", "Review owner", "conflict", "task", "actions",
                           then="Pause or cancel it there. Its session keeps running.",
                           first="Only one task at a time may hold a working tree."),
    "associate_session": Action("Associate session", "Associate", "conflict", "handoff", "sessions", opens="Open captured sessions",
                                then="Press Associate session there: only you say that this work came from the handoff.",
                                first="It tells whether the handoff was used, so no work is done twice."),
    "record_outcome": Action("Record handoff outcome", "Record outcome", "conflict", "handoff", "outcome",
                             then="Say what you did with the copy. Nothing is sent again.", first=_SETTLE),
    "check_attempt": Action("Check last handoff", "Check handoff", "conflict", "handoff", "sessions",
                            then="Associate the session that ran it, or record what happened.", first=_SETTLE),
    # changed: what the next step rests on is no longer what it was
    "review_requirements": Action("Review changed requirements", "Review criteria", "changed", "plan", "requirements",
                                  then="Save a revised baseline with your reason there. Jira is never changed.",
                                  first="The plan, the approval and the evidence were made for the earlier requirements."),
    "revise_plan": Action("Revise plan", None, "changed", "plan", "steps", then="Save a new version there; it costs nothing.",
                          first="A plan for earlier requirements can't be approved."),
    "review_handoff": Action("Review handoff", None, "changed", "review", "approval",
                             then="Read it again, tick the acknowledgement and prepare it once more.",
                             first="An approval that ran out or no longer fits can't be copied."),
    "recheck_evidence": Action("Recheck evidence", None, "changed", "evidence", "ledger", screen="evidence",
                               then="Record there what you see now. No test is run for you.",
                               first="Evidence from an earlier state proves nothing about the current one."),
    "reopen_task": Action("Reopen task", None, "changed", "task", "actions",
                          opens="Go to reopening", then="Read what came in, then reopen it there with your reason. Nothing reopens by itself.",
                          first="It came in after the task was closed and speaks against it."),
    # job: a paid call is under way, or nobody knows how it ended
    "plan_progress": Action("View plan progress", "View progress", "job", "plan", "job",
                            then="You can cancel it there. Looking changes nothing.", first="The running job can change the plan."),
    "check_job": Action("Check plan job", None, "job", "plan", "job", then="Write the plan yourself for free, or retry there.",
                        first="Its cost may already count, and asking again could cost twice."),
    # notice: saved news that can change the next step
    "resolve_release": Action("Resolve release mapping", "Resolve release", "notice", "delivery", kind="delivery",
                              first="It decides which branch this work has to reach."),
    "review_changes": Action("Review changes", None, "notice", "task", "changes", screen="changes", kind="delta",
                             then="Reading marks nothing. Mark changes reviewed is a button of its own.",
                             first="They arrived after your last review and can change what is left to do."),
    # stage: the ordinary step
    "create_plan": Action("Create plan", None, "stage", "plan", "manual",
                          then="Write it yourself for free. Generating one is optional and shows its budget first."),
    "repair_plan": Action("Repair plan", None, "stage", "plan", "steps", then="Save the corrected steps there; it costs nothing."),
    "review_plan": Action("Review plan", None, "stage", "review", "approval", then="Nothing is evaluated or approved by opening it."),
    "prepare_handoff": Action("Prepare coding handoff", "Prepare handoff", "stage", "review", "approval",
                              opens="Go to the approval", then="Tick the acknowledgement, then prepare the text to copy. Nothing is submitted."),
    "copy_handoff": Action("Copy approved handoff", "Copy handoff", "stage", "handoff", "copy", gesture="copy",
                           opens="Open approved handoff", then="You paste it into an ordinary Claude turn yourself."),
    "review_next_step": Action("Review next step", None, "stage", "task", "continuation", screen="next_step",
                               then="Prepare continuation there when you want to go on. Nothing runs."),
    "request_verification": Action("Request verification", "Request checks", "stage", "task", "actions",
                                   opens="Go to the request", then="List the checks that remain, one per line."),
    "review_checks": Action("Review checks", None, "stage", "evidence", "ledger", screen="evidence",
                            then="Settle each open check there. No test is run for you."),
    "review_pr": Action("Review PR status", None, "stage", "delivery", screen="pr_status",
                        then="Nothing here comments on, approves or creates a pull request."),
    "review_uat": Action("Review UAT state", None, "stage", "delivery", then="Do there what the release reminder asks."),
    "record_context": Action("Record current context", "Record context", "stage", "evidence", "context",
                             opens="Go to the current context", then="Say which commit, working tree, configuration and environment you check on."),
    "confirm_requirements": Action("Confirm requirements", "Confirm criteria", "stage", "plan", "requirements",
                                   then="Pause the task first, then save the requirements it has to meet."),
    "complete_task": Action("Complete as verified", "Complete", "stage", "evidence", "closure",
                            opens="Go to closing", then="Write your decision there. It is saved as a new completion."),
    "close_known_work": Action("Close the known work", "Close known work", "stage", "evidence", "closure",
                               opens="Go to closing", then="Say why the rest may stay open. The task never reads as fully verified."),
    "view_task": Action("View task", None, "stage", "task", "recovery"),
    # closed: history
    "view_completion": Action("View evidence", None, "closed", "evidence", "closure", screen="evidence",
                              then="Reopening is a step of its own and needs a reason."),
    "view_archived": Action("View archived task", "View archive", "closed", "task", then="It is read-only; every version is kept."),
}
# companionevidence.recovery state (and the overlays of a saved task) -> action
RECOVERY = {"repository_missing": "resolve_location", "location_moved": "confirm_location",
            "different_repository": "resolve_identity", "detached_head": "confirm_branch", "branch_deleted": "resolve_branch",
            "blocked": "resolve_blocker", "requirements_changed": "review_requirements", "stale": "review_requirements",
            "execution_status_unknown": "record_outcome", "job": "check_job"}
VIEW = {"task": "resume", "plan": "plan", "review": "review", "evidence": "verify", "handoff": "handoff"}
# verificationstatus blocker -> the step that settles it, and its section of the Evidence tab. Every other code is a check.
_SETTLE_BY = {"pr_open": ("review_pr", None), "uat_open": ("review_uat", None), "context_unknown": ("record_context", None),
              "no_criteria": ("confirm_requirements", None), "check_failing": ("review_checks", "checks"),
              "check_open": ("review_checks", "checks")}
_OUTDATED = {"review_again": "ledger", "criterion_stale": "ledger", "check_stale": "checks"}
# Other ways to go on, offered beside the step; never instead of a blocker.
EDIT = ("edit_plan", "Edit plan", "Edit plan", "plan", "steps", "Change the steps yourself; it costs nothing.")
WAYS = {
    "candidate": ("review_candidate", "Compare the improvement", "Compare plans", "review", "candidates",
                  "A candidate replaces the selected version only when you select it."),
    "part": ("choose_part", "Choose a part", "Choose a part", "review", "parts",
             "Save the steps of one session as a version of their own; the full plan stays."),
    "again": ("copy_again", "Open the handoff to copy it again", "Copy again", "handoff", "copy", "It still holds until it runs out."),
}

STAGE = {"new": "Requirements saved; no plan yet", "planning": "Preparing plan", "planned": "Plan saved; review needed",
         "review_incomplete": "Plan review unfinished", "plan_reviewed": "Plan review recorded",
         "approved": "Approved; not started yet", "execution_ready": "Handoff prepared; start not confirmed",
         "in_development": "In development", "paused": "Paused", "awaiting_verification": "Checks remain", "pr_review": "PR review",
         "completed": "Closed", "legacy": "Recorded activity; no saved plan"}
HANDED = ("approved", "execution_ready")
PLANNING = ("new", "planning", "planned", "review_incomplete", "plan_reviewed")
JOB_OPEN = ("queued", "running", "cancel_requested")


# ---------------------------------------------------------------- words shared by every surface

def cut(text, limit=300):
    """One line of at most `limit` characters, cut at a word."""
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def sentence(*parts):
    """Parts joined as sentences: each starts with a capital, unless it starts with an ID, and ends with one full stop."""
    out = []
    for p in parts:
        p = " ".join(str(p or "").split()).rstrip(" ;,")
        if p:
            first = p.split(" ", 1)[0]
            out.append((p if any(c.isdigit() for c in first) else p[0].upper() + p[1:]) + ("" if p[-1] in ".!?" else "."))
    return " ".join(out)


def listed(ids, more=3):
    ids = [str(i) for i in ids]
    return ", ".join(ids[:more]) + (" and %d more" % (len(ids) - more) if len(ids) > more else "")


def usable(handoff):
    """The approval can be copied now, as far as the last read shows. The copy itself checks again."""
    h = handoff or {}
    return h.get("dispatch") == "prepared" and not h.get("problem")


def stage_label(stage, handoff=None, closed=None):
    """The stage in words. With the handoff's state it never calls an approval ready that ran out or was settled. `closed`:
    how a closed task was closed (verified, known_work, earlier_rule); only the first of them is `Completed`."""
    if stage == "completed" and closed in CLOSED_LABEL:
        return CLOSED_LABEL[closed]
    if stage not in HANDED or not handoff or not handoff.get("dispatch"):
        return STAGE.get(stage, str(stage or "").replace("_", " "))
    d, name = handoff["dispatch"], "Continuation" if handoff.get("continuation") else "Handoff"
    if d in ("dispatching", "unknown"):
        return name + " outcome unknown"
    if d in ("rejected", "cancelled"):
        return "%s %s" % (name, "not submitted" if d == "rejected" else "cancelled")
    if handoff.get("copied"):
        return name + " copied; " + ("outcome not recorded" if handoff.get("problem") else "not confirmed")
    if handoff.get("problem"):
        return "Approval ran out; not submitted" if handoff.get("code") == "expired" else "Approval no longer fits; not submitted"
    return name + " ready; not submitted"


def href(dest, section=None, ticket=None, workflow=None):
    """The dashboard address of a place, or None. The same routes as companionnav.route."""
    if dest in VIEW:
        return "#/companion?w=%s&view=%s%s" % (workflow, VIEW[dest], "&section=" + section if section else "") if workflow else None
    if dest == "delivery":
        return "#/tickets/%s?tab=branches" % ticket if ticket else None
    if dest == "setup_ticket":
        return "#/companion?ticket=%s" % ticket if ticket else None
    return {"profile": "#/profile?section=identity", "setup": "#/setup", "health": "#/health", "planner": "#/companion"}.get(dest)


def place(dest, section, ticket, workflow, screen=None):
    return {"screen": screen, "destination": dest, "view": VIEW.get(dest), "section": section, "workflow": workflow, "ticket": ticket,
            "href": href(dest, section, ticket, workflow)}


# ---------------------------------------------------------------- one task

class _Found:
    """An action with its reason, before it is chosen."""

    def __init__(self, action, reason, evidence=(), **over):
        self.id, self.reason, self.evidence, self.over = action, reason, list(evidence), over

    @property
    def spec(self):
        return ACTIONS[self.id]


def _problem(handoff):
    return str((handoff or {}).get("problem") or "").split(";")[0]


def _attempt(t):
    """The last handoff, while something about it is open: its session, its outcome, or both."""
    h, a = t.get("handoff") or {}, t.get("attempt") or {}
    if t["stage"] not in HANDED or not h.get("dispatch"):
        return None
    said = [a["text"]] if a.get("text") and a.get("code") != "dispatch_unknown" else []
    seen = ["attempt:%s" % a["code"]] if a.get("code") else []
    if a.get("result") == "matched":
        return _Found("associate_session", sentence(*said) + (" The approval ran out since; that only stops another copy."
                                                              if h.get("problem") else ""), seen)
    if a.get("code") == "worktree_owned":
        return _owner(t) or _Found("review_owner", "Another task holds this working tree.", seen)
    wait = "Wait for the next background run" if a.get("action") == "wait" and "background run" not in str(a.get("text")) else ""
    if h["dispatch"] in ("dispatching", "unknown"):
        return _Found("record_outcome", sentence("It is not known whether the last handoff was submitted, and nothing is sent again",
                                                 *said), seen)
    if h["dispatch"] == "prepared" and h.get("copied") and h.get("problem"):
        return _Found("record_outcome", sentence("You recorded a copy, and " + _problem(h), *said), seen)
    if h["dispatch"] == "prepared" and a.get("code") == "expired_unsubmitted":
        return _Found("record_outcome", sentence(*said), seen)
    if h["dispatch"] == "prepared" and h.get("copied"):
        return _Found("check_attempt", sentence("You recorded a copy", *(said or ["No captured session shows it yet"]), wait), seen)
    return None


def _owner(t):
    """Another task holds the working tree this step needs."""
    if not t.get("owners"):
        return None
    o = t["owners"][0]
    more = " and %d more" % (len(t["owners"]) - 1) if len(t["owners"]) > 1 else ""
    return _Found("review_owner", sentence("%s holds this working tree%s" % (o["ticket"], more), o.get("state")),
                  ["owner:" + str(o.get("workflow") or o["ticket"])], workflow=o.get("workflow"), ticket=o["ticket"])


def _needs_tree(t):
    """Whether the ordinary step takes the working tree: approving a reviewed plan, or going on with development."""
    work = t.get("resume_stage") if t["stage"] == "paused" else t["stage"]
    return t["stage"] == "plan_reviewed" or work == "in_development" and t["stage"] in ("paused", "in_development")


def _closure(t):
    return t["closure"] if readable(t.get("closure")) else None


def _verifying(t):
    return (t.get("resume_stage") if t["stage"] == "paused" else t["stage"]) in ("awaiting_verification", "pr_review")


def _outdated(t):
    """What was proven or decided before and no longer stands: the proof of a criterion or check belongs to an earlier state, a
    reopened task was not checked again, or something came in after the task was closed that speaks against it."""
    c = _closure(t)
    if not c:
        return None
    against = [r for r in (c.get("closed") or {}).get("contradicted") or [] if r.get("contradicts")]
    if t["stage"] == "completed" and against:
        return _Found("reopen_task", sentence(against[0].get("text")), ["closure:" + str(against[0].get("code"))])
    if not _verifying(t) or t["stage"] == "paused":
        return None
    old = [b for b in c["blockers"] if b.get("code") in _OUTDATED]
    if not old:
        return None
    again = old[0]["code"] == "review_again"
    rest = [b for b in old[1:] if b.get("code") != "review_again"]
    return _Found("recheck_evidence", sentence(old[0].get("text"), "%d more out of date" % len(rest) if rest and not again else "",
                                               old[0].get("repair")), ["closure:" + old[0]["code"]],
                  section=_OUTDATED[old[0]["code"]], **({"first": "It was closed once, so what is known has to be looked at again."}
                                                        if again else {}))


def _job(t):
    j = t.get("job")
    if not j or t["stage"] not in PLANNING:
        return None
    paid = "$%.2f stays reserved for it" % j["reserved"] if j.get("reserved") else ""
    name = "The improvement" if j.get("kind") == "improve" else "The plan"
    if j["state"] in JOB_OPEN and not j.get("silent"):
        if j["state"] == "cancel_requested":
            return _Found("plan_progress", sentence("Cancelling: the call was already sent, so its answer will not be used", paid,
                                                    "You can write a plan yourself meanwhile"), ["job:" + j["id"]])
        return _Found("plan_progress", sentence("%s is %s" % (name, "waiting to start" if j["state"] == "queued" else "being written"),
                                                paid), ["job:" + j["id"]])
    if j["state"] == "queued":
        return _Found("check_job", "The job never started, so nothing was sent.", ["job:" + j["id"]],
                      then="Ask for it again there, or write the plan yourself for free.", first="Nothing is coming from it.")
    if j["state"] in JOB_OPEN or j["state"] == "outcome_unknown":
        why = "The job stopped reporting" if j["state"] in JOB_OPEN else "The last call ended without an answer"
        return _Found("check_job", sentence(why + ", so it may have been accepted", paid, "Nothing is retried by itself"),
                      ["job:" + j["id"]])
    return None


def blockers(t):
    """Everything that has to be looked at before the ordinary step, most urgent first."""
    out, rows = [], [r for r in t.get("recovery") or [] if r.get("blocking")]
    say = lambda r: _Found(RECOVERY.get(r["state"], "resolve_blocker"), sentence(r.get("reason"), r.get("action")),  # noqa: E731
                           ["recovery:" + r["state"]])
    out += [say(r) for r in rows if ACTIONS[RECOVERY.get(r["state"], "resolve_blocker")].group == "conflict"
            and r["state"] != "execution_status_unknown"]
    out += [_owner(t) if _needs_tree(t) else None, _attempt(t)]
    out += [say(r) for r in rows if RECOVERY.get(r["state"]) == "review_requirements"][:1]
    plan, h = t.get("plan") or {}, t.get("handoff") or {}
    if plan.get("saved") and not plan.get("current", True) and t["stage"] in PLANNING:
        out.append(_Found("revise_plan", "The selected plan was written for the earlier requirements.", ["plan:baseline"]))
    child = t.get("child") or {}
    if child.get("needed") and not child.get("saved"):
        out.append(_Found("revise_plan", "The requirements changed since this work was approved.", ["plan:baseline"],
                          first="Work can only go on with a plan for the current requirements."))
    if t["stage"] in HANDED and not usable(h) and not _attempt(t):
        out.append(_renew(t, h))
    out += [_outdated(t), _job(t)]
    if t.get("release"):
        out.append(_Found("resolve_release", sentence(t["release"]), ["release:mapping"]))
    if t.get("unread"):
        n = t["unread"]
        out.append(_Found("review_changes", "%d saved change%s arrived since your last review." % (n, "" if n == 1 else "s"),
                          ["delta:%d" % n]))
    return [f for f in out if f]


def _renew(t, h):
    d, back = h.get("dispatch"), {"dest": "task", "section": "continuation"} if h.get("continuation") else {}
    if back:
        back["then"] = "Review the continuation again and prepare it once more."
    if d in ("rejected", "cancelled"):
        why = "The last handoff was %s" % ("not submitted" if d == "rejected" else "cancelled")
    elif not d:
        why = "No approval is saved for this task"
    else:
        why = _problem(h) or "The approval can't be used"
        a = t.get("attempt") or {}
        if a.get("code") in ("events_waiting", "capture_behind", "index_missing"):
            return _Found("review_handoff", sentence(why, "If you already pasted it, wait for the next background run and associate "
                                                          "the session instead"), ["handoff:" + str(h.get("code"))], **back)
        if a.get("complete") and a.get("result") == "waiting":
            why += "; no captured session shows that work started"
    return _Found("review_handoff", sentence(why, "Your plan is kept"), ["handoff:" + str(h.get("code") or d or "none")], **back)


def _plan_step(t):
    p, j = t.get("plan") or {}, t.get("job") or {}
    if not p.get("saved"):
        ended = {"failed": "The last plan job failed", "partial": "The generated plan was incomplete",
                 "cancelled": "The last plan job was cancelled"}.get(j.get("state"))
        return _Found("create_plan", sentence(ended, j.get("reason") if ended and j.get("state") != "cancelled" else "") if ended
                      else "The requirements are confirmed and no plan is saved yet.", ["checkpoint"])
    if p.get("errors"):
        e = p["errors"][0]
        rest = "%d more to repair" % p["more_errors"] if p.get("more_errors") else ""
        return _Found("repair_plan", sentence(e.get("text"), e.get("repair"), rest), ["plan:" + str(e.get("code"))])
    if t["stage"] == "plan_reviewed":
        return _Found("prepare_handoff", sentence("Your review is recorded", _gap(p), _parts(p)), ["checkpoint"])
    held = sentence("%s holds this working tree: pause or cancel it before you prepare a handoff" % t["owners"][0]["ticket"]) \
        if t.get("owners") else ""
    return _Found("review_plan", " ".join(x for x in (sentence(_gap(p) or "Every criterion has a step and a check", _parts(p)), held) if x),
                  ["checkpoint"])


def _gap(p):
    """The first open gap in its own words, and how many more there are. A gap never stops an approval."""
    if not p.get("gaps"):
        return ""
    more = p.get("more_gaps") or 0
    return p["gaps"][0]["text"].rstrip(". ") + (". %d more gap%s" % (more, "" if more == 1 else "s") if more else "")


def _parts(p):
    return "It is larger than one session usually holds" if (p.get("parts") or 1) > 1 else ""


def _develop(t):
    s = t.get("steps")
    if not s:
        return _Found("view_task", "No usable continuation is saved for this task.", ["checkpoint"])
    left, again = s.get("remaining") or [], [x for x in s.get("revalidate") or [] if x]
    if t["stage"] == "in_development" and not left and s.get("done"):
        return _Found("request_verification", "Every implementation step has evidence. List the checks that remain.", ["checkpoint"])
    first = next((x for x in left), None)
    if (t.get("child") or {}).get("saved"):
        return _Found("review_next_step", "Your revised plan is saved. Preparing the continuation approves it.", ["checkpoint"])
    named = "Next unfinished step: %s%s" % (first, ". " + s["text"] if s.get("text") else "") if first else "No step is left to implement"
    rest = "%d more after it" % (len(left) - 1) if len(left) > 1 else ""
    back = "%s to check again" % listed(again) if again else ""
    return _Found("review_next_step", sentence(named, rest, back), ["checkpoint"])


def _verify_step(t):
    """While a task is verified: close it when that is allowed, else the first thing that keeps it open."""
    c, pr = _closure(t), (t.get("resume_stage") if t["stage"] == "paused" else t["stage"]) == "pr_review"
    if c and t["stage"] != "paused":
        if c["allowed"].get("verified"):
            return _Found("complete_task", sentence(c.get("label"), "Everything that has to be proven is proven"), ["closure:verified"])
        if c["allowed"].get("known_work"):
            return _Found("close_known_work", sentence(c.get("label"), "What is known is settled, and no more than that can be claimed"),
                          ["closure:known_work"])
    stops = [b for b in (c or {}).get("blockers") or [] if b.get("code") not in _OUTDATED and b.get("code") != "wrong_stage"]
    # In PR review the open pull request comes before new proof: merging it changes the state any proof is for. A failure doesn't wait.
    top = next((b for b in stops if pr and str(b["code"]).endswith("_failing")), None) \
        or next((b for b in stops if pr and b["code"] == "pr_open"), stops[0] if stops else None)
    if top:
        action, section = _SETTLE_BY.get(top["code"], ("review_checks", "ledger"))
        return _Found(action, sentence(top.get("text"), top.get("repair")), ["closure:" + str(top["code"])],
                      **({"section": section} if section else {}))
    if pr:
        return _Found("review_pr", "An open pull request is recorded for this task.", ["checkpoint"])
    return _Found("review_checks", "" if c or t.get("coarse") else IN_A_LIST if t.get("listed") else NO_CLOSURE, ["checkpoint"])


def step(t):
    """The ordinary step of the task's stage."""
    stage = t["stage"]
    work = t.get("resume_stage") if stage == "paused" else stage
    if stage in PLANNING:
        return _plan_step(t)
    if stage in HANDED:
        until = " It can be copied for five minutes after the approval."
        return _Found("copy_handoff", ("Your approved continuation is ready. Nothing was submitted." if (t.get("handoff") or {}).get(
            "continuation") else "Your approved plan is ready to hand over. Nothing was submitted.") + until, ["checkpoint"])
    if stage == "completed":
        done = (_closure(t) or {}).get("closed") or t.get("closed") or {}
        news = [x.get("text") for x in done.get("contradicted") or [] if isinstance(x, dict)]
        left = [x.get("text") for x in done.get("limits") or [] if isinstance(x, dict)]
        return _Found("view_completion", sentence(done.get("label") or "This task is closed", *((
            "Something came in since", news[0]) if news else left[:1])), ["checkpoint"])
    if work in ("awaiting_verification", "pr_review"):
        return _verify_step(t)
    if work == "in_development":
        return _develop(t)
    return _Found("view_task", "This task is at a stage without a step of its own.", ["checkpoint"])


def closing(t):
    """Whether a task in verification can be closed now, for every surface that names it: {"allowed": action ids, "why": why
    not, "text"} or None. The decision is verificationstatus's; an answer nobody can read allows nothing."""
    c = _closure(t)
    if not _verifying(t) or t["stage"] == "paused" or t.get("coarse") or t.get("listed") and not c:
        return None
    if not c:
        return {"allowed": [], "label": "", "why": NO_CLOSURE}
    ids = [a for a, k in (("complete_task", "verified"), ("close_known_work", "known_work")) if c["allowed"].get(k)]
    top = next(iter(c["blockers"]), None)
    return {"allowed": ids, "label": c.get("label") or "", "why": "" if ids else sentence("It can't be closed now", (top or {}).get("text"))}


def settling(code, ticket, workflow):
    """The step that settles one closure blocker, as a control: its label and place. None when nothing can be opened for it."""
    if code in ("unreadable", "archived", "closed", "wrong_stage"):
        return None
    if code in _OUTDATED:
        action, section = "recheck_evidence", _OUTDATED[code]
    elif code in ("scope_partial", "scope_unavailable", "requirements_changed"):
        action, section = "confirm_requirements", None
    elif code == "scope_complete":
        return None
    else:
        action, section = _SETTLE_BY.get(code, ("review_checks", "ledger"))
    s = ACTIONS[action]
    return {"id": action, "label": s.label, "opens": s.opens, "gesture": s.gesture,
            "place": place(s.dest, section or s.section, ticket, workflow, s.screen)}


def _ways(t, lead):
    """Other valid ways to go on from the ordinary step."""
    p, out = t.get("plan") or {}, []
    add = lambda w: out.append(dict(zip(("id", "label", "short", "destination", "section", "text"), w)))  # noqa: E731
    if lead.id in ("review_plan", "prepare_handoff"):
        if p.get("candidates"):
            add(WAYS["candidate"])
        if (p.get("parts") or 1) > 1:
            add(WAYS["part"])
        if p.get("gaps") or lead.id == "review_plan":
            add(EDIT)
    elif lead.id == "check_attempt" or lead.id == "associate_session":
        s = ACTIONS["record_outcome"]
        add(("record_outcome", s.label, s.short, s.dest, s.section, s.then))
        if lead.id == "check_attempt":
            add(WAYS["again"])
    elif lead.id == "view_completion" and ((_closure(t) or {}).get("closed") or {}).get("reopen"):
        s = ACTIONS["reopen_task"]
        add(("reopen_task", s.label, s.short, s.dest, s.section, "It is filled in from what came in; nothing reopens by itself."))
    elif lead.id == "complete_task" or lead.id == "close_known_work":
        s = ACTIONS["review_checks"]
        add(("review_checks", s.label, s.short, s.dest, s.section, "Look at every check and its proof first."))
        if lead.id == "close_known_work":
            s = ACTIONS["confirm_requirements"]
            add(("confirm_requirements", s.label, s.short, s.dest, s.section,
                 "List what is still missing, so the whole ticket can be verified."))
    return [dict({k: w[k] for k in ("id", "label", "short", "text")}, place=place(w["destination"], w["section"], t["ticket"],
                                                                                 t["workflow"])) for w in out[:3]]


# ---------------------------------------------------------------- the answer

def _answer(found, ticket=None, workflow=None, **more):
    s, o = found.spec, found.over
    dest, section, flow, key = o.get("dest", s.dest), o.get("section", s.section), o.get("workflow", workflow), o.get("ticket", ticket)
    native = s.screen or s.gesture != "open"
    out = {"v": V, "id": found.id, "label": o.get("label", s.label), "short": o.get("short", s.short), "opens": o.get("opens", s.opens),
           "group": s.group, "kind": s.kind, "text": cut(found.reason), "then": o.get("then", s.then), "enabled": True, "disabled": "",
           "gesture": s.gesture, "place": place(dest, section, key, flow, s.screen), "waits": None, "first": "", "also": [], "ways": [],
           "fresh": None, "ticket": ticket, "workflow": workflow, "evidence": found.evidence,
           # what existing readers route by: a browser destination, or None when the pane acts itself
           "destination": None if native else dest, "section": None if native else section}
    out["target"] = None if s.gesture != "open" else out["place"]["href"]
    out.update(more)
    return out


def _brief(found, t):
    s, o = found.spec, found.over
    return {"id": found.id, "label": s.label, "short": s.short, "opens": s.opens, "text": cut(found.reason, 200),
            "place": place(o.get("dest", s.dest), o.get("section", s.section), o.get("ticket", t["ticket"]),
                           o.get("workflow", t["workflow"]), s.screen)}


def for_task(t):
    """The decision for one saved task."""
    if t.get("archived"):
        why = "It was archived and can't be changed. %s" % sentence(t["archived"] if isinstance(t["archived"], str) else "")
        return _answer(_Found("view_archived", why, ["checkpoint"]), t["ticket"], t["workflow"], fresh=_fresh(t))
    ordinary, found = step(t), blockers(t)
    lead = found[0] if found else ordinary
    out = _answer(lead, t["ticket"], t["workflow"], fresh=_fresh(t), closing=closing(t))
    if found:
        # The step that waits is named by what it is, not promised: a copy that can't be made is no waiting copy.
        waiting = None if ordinary.id == lead.id or ordinary.id == "copy_handoff" and not usable(t.get("handoff")) else ordinary
        out.update(first=lead.over.get("first", lead.spec.first), also=[_brief(f, t) for f in found[1:4] if f.id != lead.id],
                   waits=_brief(waiting, t) if waiting else None)
    else:
        out["ways"] = _ways(t, lead)
    j = t.get("job")
    if j and lead.id in ("plan_progress", "check_job"):
        out["job"] = {k: j.get(k) for k in ("id", "kind", "state", "since", "updated", "reserved")}
    return out


def _fresh(t):
    """When the shown facts were saved, whether captured records wait to be read, and until when an approval holds."""
    h = t.get("handoff") or {}
    return {"revision": t.get("revision"), "saved_at": t.get("saved_at"), "state": "behind" if t.get("behind") else "current",
            "waiting": t.get("behind") or 0, "until": h.get("until") if t["stage"] in HANDED and usable(h) else None}


def unknown(ticket=None, workflow=None):
    """The answer when the facts can't be read: look at the task, nothing is offered as ready."""
    f = _Found("view_task" if workflow else "choose_task", "The next step could not be worked out from the saved record.", ["unknown"])
    return _answer(f, ticket, workflow, enabled=bool(workflow), disabled="" if workflow else "Nothing is selected.")


def decide(facts):
    """See the module's text. Always an answer, except None when there is nothing to suggest."""
    sel, t = {}, None
    try:
        sel, t = facts.get("selection") or {}, facts.get("task")
        return _decide(facts, sel, t)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return unknown((t or sel or {}).get("ticket") if isinstance(t or sel, dict) else None,
                       (t or {}).get("workflow") if isinstance(t, dict) else None)


def _decide(facts, sel, t):
    if not facts.get("identity", True):
        return _answer(_Found("setup_profile", "Your identity and scope are not confirmed, so nothing is shown yet."))
    if t:
        return for_task(t)
    if facts.get("empty"):
        r = facts.get("ready") or {}
        return _answer(_Found("open_setup", sentence(r.get("title"), r.get("reason")) or
                              "No work is recorded yet. Setup shows what is missing."))
    if sel.get("state") == "ambiguous":
        why = "%s has %s saved attempts in different repositories." % (sel["ticket"], sel.get("count") or "several") \
            if sel.get("ticket") else "Several tasks show recent work. Nothing was chosen for you."
        found = _Found("choose_attempt", why, sel.get("evidence") or (), **(
            {} if sel.get("ticket") else {"label": "Choose a task", "short": "Choose a task", "opens": "Choose a task"}))
        out = _answer(found, sel.get("ticket"))
        out["place"]["href"] = out["target"] = "#/companion" + ("?ticket=" + sel["ticket"] if sel.get("ticket") else "")
        return out
    if sel.get("state") == "explicit" and sel.get("ticket"):
        return _answer(_Found("setup_task", "No task is saved for %s yet. Its requirements come first." % sel["ticket"],
                              ["ticket:" + sel["ticket"]]), sel["ticket"])
    if sel.get("gone"):
        n = facts.get("reconcile")
        why = sentence(sel.get("reason") or "The selected task is not available in this profile",
                       "%d saved task%s can be brought back on the Companion page" % (n, "" if n == 1 else "s") if n else "")
        out = _answer(_Found("choose_task", why))
        out["place"]["href"] = out["target"] = "#/companion"
        return out
    hint = facts.get("suggestion")
    if hint:
        name = "Use " + hint["ticket"]
        return _answer(_Found("use_suggestion", sentence(hint.get("basis")), [
            ("card:" if hint.get("source") == "planner" else "owner:") + (hint["ticket"] if hint.get("source") == "planner" else str(hint.get("workflow")))],
            label=name, opens=name), hint["ticket"], hint.get("workflow"))
    return None


def card(t, attempts=0):
    """The step a list names for one row: decide's answer from the facts a listing has, in one line. Without a task the
    ticket is set up first; several attempts are a choice. Facts without what only a full record shows (`coarse`) give the
    step of the saved stage and no reason; an approval is then never called ready."""
    if attempts > 1:
        d = _answer(_Found("choose_attempt", "It has %d saved attempts in different repositories." % attempts))
    elif t is None:
        d = _answer(_Found("setup_task", "No task is saved for it yet. Its requirements come first."))
    else:
        d = decide({"task": t})
    return {"id": d["id"], "label": d["label"], "short": d["short"], "opens": d["opens"], "gesture": d["gesture"],
            "text": "" if (t or {}).get("coarse") else d["text"], "view": d["place"]["view"], "section": d["place"]["section"],
            "destination": d["place"]["destination"], "workflow": d["place"]["workflow"], "href": d["place"]["href"]}


def saved(rec):
    """What a listing needs beyond a task's summary to name the same step (workflowstore.slim's `next`): the last approval,
    observation and plan job, what the selected plan leaves open, and what is left to implement. IDs, codes, counts, times
    and the sentences made from them, and beside an approval what you recorded about the code; no plan, requirement or evidence text."""
    from . import companionevidence as evidence, workflowmodel as model
    stage, last = rec["stage"], lambda name: (rec.get(name) or [])[-1:]
    pick = lambda row, names: {k: row.get(k) for k in names if row.get(k) is not None}  # noqa: E731
    work = rec.get("resume_stage") if stage == "paused" else stage
    out = {"v": V, "source_revision": rec["baselines"][rec["baseline"]].get("source_revision"),
           "unread": 0 if rec.get("revision", 0) <= 1 else len(evidence.unread(rec)),
           "approvals": [pick(a, ("id", "attempt", "at", "expires_at", "dispatch", "copied_at", "profile_generation",
                                  "resume_stage", "context_digest")) for a in last("approvals")] if stage in HANDED else [],
           # The whole observation only beside an approval: a list compares the context it was given for.
           "observations": [dict(o) if stage in HANDED else pick(o, ("location", "repo_id", "detached", "worktree", "branch"))
                            for o in last("observations")],
           "history": [{"at": h.get("at")} for h in last("history")], "jobs": {}, "plan": None, "steps": None,
           "child": child_state(rec)}
    if stage in PLANNING:
        out["plan"] = plan_state(rec, bare=True)
        jobs = sorted((str(j.get("at") or ""), k) for k, j in (rec.get("jobs") or {}).items()
                      if isinstance(j, dict) and j.get("kind") in ("generate", "improve"))
        out["jobs"] = {k: pick(rec["jobs"][k], ("kind", "status", "at")) for _, k in jobs[-1:]}
    plan = (rec.get("plans") or {}).get(rec.get("approved_plan") or rec.get("selected_plan"))
    if plan and work == "in_development":
        seen = dict(last("observations")[0] if last("observations") else {}, repo_id=rec["binding"]["repo_id"],
                    location=rec["binding"]["location"])
        groups = model.reconcile(plan, rec["evidence"], evidence.applicable(seen))
        out["steps"] = {"remaining": groups["pending"] + groups["uncertain"], "revalidate": groups["revalidate"],
                        "done": len(groups["completed"])}
    return out


def child_state(rec):
    """Of paused work: whether its approved plan was written for earlier requirements, and whether a revised version waits
    for the continuation that approves it. None otherwise."""
    plans, approved = rec.get("plans") or {}, rec.get("approved_plan")
    if rec["stage"] != "paused" or approved not in plans:
        return None
    current = lambda pid: (plans.get(pid) or {}).get("baseline") == rec["baseline"]  # noqa: E731
    return {"needed": not current(approved), "saved": current(rec.get("child_plan"))}


# Gaps whose sentence names something from the plan itself; every other one is made of step and criterion IDs.
_NAMED = {"unrecorded_file": "A file the plan names is not known from recorded work.", "unstated_section": "The generated plan leaves a section unanswered."}


UNJUDGED = {"code": "unreadable", "text": "The plan check could not run or gave an answer this version can't read.",
            "repair": "Save the plan as a new version; that runs the check again."}


def gap_text(row, bare):
    text = str(row.get("text") or row.get("code") or "Unnamed problem")
    return _NAMED.get(row.get("code"), text) if bare else text


def quality_of(version, baseline, plans=None):
    """planquality.report for a reader. A failing, foreign or unknown answer is one error, never a guess: an approval asks
    again and refuses then (handoffpacket.quality)."""
    from . import planquality
    try:
        q = planquality.report(version, baseline, plans=plans)
        if q["v"] == planquality.VERSION and q["plan"] == version["id"]:
            rows = {k: [r for r in q[k] if isinstance(r, dict)] for k in ("errors", "gaps", "parts")}
            return dict(q, **rows)
    except Exception:  # noqa: BLE001 - whatever it was, the plan can't be judged
        pass
    return {"state": "review_required", "errors": [dict(UNJUDGED)], "gaps": [], "parts": [], "split": None, "digest": ""}


def plan_state(rec, bare=False):
    """What the selected version leaves open before an approval, from its quality report: the first error and gap in their
    own words, how many there are, and the parts and candidates to choose from. None without a saved plan. `bare`: nothing
    from the plan's own text."""
    plans = rec.get("plans") or {}
    version = plans.get(rec.get("selected_plan"))
    if not version or rec["stage"] not in PLANNING:
        return None
    waiting = [p for p, c in (rec.get("candidates") or {}).items() if isinstance(c, dict) and c.get("state") == "candidate"
               and (plans.get(p) or {}).get("baseline") == rec["baseline"]]
    out = {"saved": True, "current": version["baseline"] == rec["baseline"], "candidates": len(waiting), "parts": 1,
           "errors": [], "gaps": [], "more_errors": 0, "more_gaps": 0}
    if out["current"]:
        q = quality_of(version, rec["baselines"][rec["baseline"]], plans)
        out["parts"] = len(q["parts"])
        for k in ("errors", "gaps"):
            out[k] = [{"code": r.get("code"), "text": gap_text(r, bare), "repair": str(r.get("repair") or "")} for r in q[k][:1]]
            out["more_" + k] = max(0, len(q[k]) - 1)
    return out
