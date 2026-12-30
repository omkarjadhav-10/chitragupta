"""Companion workflow service. Explicit local actions only; never executes a plan.

All reads reuse canonical ticket, profile and cached repository records. Every durable change is
one STATE-01 row under an expected revision, an appended checkpoint and a scope recheck inside
the short writer lock. Resume, packet and views never write. Task pause is not capture pause:
nothing here touches `.worklog/PAUSED`, Jira, a repository or a Claude session.
"""
import datetime as dt
import json
import os
import re
import sys

from . import activity, brief, common, handoffpacket, profile, store, verificationstatus as status, workflowmodel as model, \
    workflowstore

INTENT_TTL = dt.timedelta(minutes=5)
OWNER_TTL = dt.timedelta(minutes=30)
REOPEN = {"awaiting_verification", "pr_review", "paused"}
CHECKS = 50  # listed checks of one task
ACTIONS = {"new": ["Generate Plan"],
           "A": ["View Previous Plan", "Review Changes", "Improve Plan", "Execute Plan"],
           "handoff": ["Copy approved plan", "Record handoff outcome", "Associate captured session",
                       "Review approval again", "Cancel handoff"],
           "B": ["View Previous Plan", "Review Changes", "Improve Plan", "Resume Execution"],
           "C": ["Verify Requirements", "Review Changes", "Resume Execution"],
           "D": ["Open PR Review", "Review Changes", "Verify Requirements", "Resume Execution"],
           "completed": ["View Evidence", "Reopen"]}
NEXT = {"new": "Generate or save a plan", "A": "Review the saved plan, then Improve Plan or Execute Plan",
        "handoff": "Copy approved plan into a separate ordinary Claude turn",
        "B": "Inspect repository and review continuation", "C": "Review outstanding verification",
        "D": "Review existing PR", "completed": "View completion evidence"}


class OwnershipConflict(ValueError):
    """Another task holds an execution attempt on this clone/worktree: disclosed, never stopped."""

    def __init__(self, owners):
        names = ", ".join("%s (%s)" % (o["ticket"], o["state"]) for o in owners)
        super().__init__("Another task holds this working tree: %s. Pause or cancel it explicitly first; "
                         "Chitragupta never stops a running session." % names)
        self.owners = owners


def ticket(key, cfg=None):
    from .dashboard import api
    cfg = cfg if cfg is not None else common.load_config()
    if not isinstance(key, str) or not re.fullmatch(r"[A-Z][A-Z0-9]*-\d+", key):
        raise ValueError("invalid ticket key")
    if not api.scope_of(key, cfg).get("visible"):
        raise PermissionError("ticket is unavailable in the current profile")
    return common.read_json(store.ticket_path(key), {})


def authorize(record, cfg=None):
    """Check the binding and return the ticket already read for its scope check."""
    cfg = cfg if cfg is not None else common.load_config()
    binding = record["binding"]
    if binding["profile_generation"] != profile.signature(cfg):
        raise PermissionError("profile changed; workflow access needs reconciliation")
    tk = ticket(binding["ticket"], cfg)
    pol = profile.Policy(cfg)
    if not pol.repo_in_scope(binding["location"]):
        raise PermissionError("repository is outside the selected profile")
    if not any(a.get("instance", "") == binding["jira_instance"] for a in pol.p["jira_accounts"]):
        raise PermissionError("Jira instance is no longer authorized")
    return tk


def get(wid):
    record = workflowstore.load(wid)
    if not record:
        raise ValueError("workflow not found")
    authorize(record)
    return record


def source_revision(key):
    card = brief.jira_card(key) or {}
    # Cached cards may be truncated. Hash detects changes; it does not imply completeness.
    return model.digest({k: card.get(k) for k in ("description", "acceptance_criteria", "summary", "status", "updated")})


def requirement_words(key):
    """{part: digest} of the words on the cached Jira card that say what the ticket asks: its title, its description and the
    configured criteria fields. None without a readable card. Its status, dates and comments change all the time without a
    requirement changing, so unlike source_revision this leaves them out. `cut`: the description was longer than what is saved."""
    from . import companionplanning as planning
    card = brief.jira_card(key)
    if not card or card.get("found") is False or card.get("error"):
        return None
    words = {k: model.digest(card.get(k) or "")[:16] for k in ("summary", "description")}
    fields = planning.criteria_fields(common.load_config())
    raw = planning._issue(planning.cached(key)).get("fields") if fields else None
    words.update({f: model.digest(planning._plain_lines(raw[f]))[:16] for f in fields if f in (raw or {})})
    return dict(words, cut=True) if planning.fragments(card.get("description"))["truncated"] else words


def _keep_words(rec):
    """Remember, once for each baseline, which Jira wording it was confirmed from, so a later change of a requirement can be
    told from a mere change of the card (verificationstatus). Nothing is recorded when that is no longer known."""
    base, kept = rec["baselines"][rec["baseline"]], rec["requirement_words"]
    if base["id"] in kept:
        return
    words = next((kept[b] for b, other in rec["baselines"].items()
                  if b in kept and other["source_revision"] == base["source_revision"]), None)
    if words is None and base["source_revision"] == source_revision(rec["binding"]["ticket"]):
        words = requirement_words(rec["binding"]["ticket"])
    if words:
        kept[base["id"]] = words


def observation(record):
    obs = record.get("observations") or []
    return obs[-1] if obs else {}


def context(record):
    """Cached facts plus the latest developer-recorded observation. Unknown state stays unknown."""
    return _context_for_ticket(record, authorize(record))


def _context_for_ticket(record, tk):
    b = record["binding"]
    return recorded_context(record, tk, b["profile_generation"], source_revision(b["ticket"]), os.path.isdir(b["location"]))


def recorded_context(record, tk, generation, source, available):
    """Build the context from already authorized inputs. A list has checked scope for the whole answer."""
    b = record["binding"]
    led = activity.load(b["location"]) or {}
    if led.get("profile_sig") != generation:
        led = {}
    repo = led.get("repo") or {}
    obs = observation(record)
    return {"repo_id": repo.get("id") or b["repo_id"], "location": b["location"],
            "head": obs.get("head"), "branch": obs.get("branch"), "worktree": obs.get("worktree"),
            "config": obs.get("config"), "environment": obs.get("environment"),
            "observed_at": obs.get("at"), "observation": obs.get("label") or "none",
            "requirements_source": source,
            "ticket_evidence": model.digest({k: tk.get(k) for k in
                                            ("items", "files", "commits", "tests", "git", "release")}),
            "repository_available": available,
            "coverage": "partial",
            "reason": ("Developer-recorded observation; Chitragupta did not inspect the working tree" if obs
                       else "Cached evidence; current working tree requires interactive inspection")}


def move(rec, target, trigger, note=""):
    """One validated STATE-01 row, kept in the workflow's history."""
    before = rec["stage"]
    model.transition(rec, target, trigger)
    rec["overlays"]["cancelled"] = None  # the developer moved on; the cancellation stays in history
    rec["history"].append({"from": before, "to": target, "trigger": trigger, "at": common.now_iso(),
                           "note": str(note)[:500]})


def overlay(rec, name, reason, recovery):
    """Overlays keep the stage; each carries a reason and a recovery action."""
    rec["overlays"][name] = {"reason": reason, "recovery": recovery, "at": common.now_iso(), "stage": rec["stage"]}


def create(key, location, jira_instance, criteria, completeness="partial", assumptions=None, coverage=None):
    """`criteria` is the developer-confirmed list (companionplanning.confirmable); `coverage` keeps its source
    gaps and incomplete state. Nothing proposed becomes a baseline without this explicit action."""
    from . import companionevidence as evidence
    cfg = common.load_config()
    tk = ticket(key, cfg)
    if not isinstance(location, str) or not os.path.isabs(location):
        raise ValueError("select an absolute configured repository location")
    location = os.path.realpath(location)
    led = activity.load(location) or {}
    if led.get("profile_sig") != profile.signature(cfg):
        led = {}
    binding = {"ticket": key, "jira_instance": model.text(jira_instance, 300),
               "issue": str((tk.get("jira") or {}).get("id") or key),
               "repo_id": (led.get("repo") or {}).get("id") or activity.canonical_id({}, location),
               "location": location, "profile_generation": profile.signature(cfg)}
    wid = workflowstore.identity(binding)
    rec = model.normalize({"id": wid, "binding": binding, "stage": "new", "revision": 0, "plans": {}, "evaluations": {},
                           "selected_plan": None, "approved_plan": None, "approvals": [], "evidence": [],
                           "decisions": [], "jobs": {}, "acknowledged": {}, "ingested": {},
                           "summary": "No previous checkpoint", "next_action": "Generate or save a plan",
                           "reason": "created", "session": None})
    authorize(rec, cfg)
    baseline = model.baseline(criteria, completeness, source_revision(key), assumptions, coverage=coverage)
    rec.update(baseline=baseline["id"], baselines={baseline["id"]: baseline})
    _keep_words(rec)
    rec["context"] = context(rec)
    # FLOW-01 first use: what already exists is labeled imported history, not a flood of new work.
    _, rows = evidence.current_sources(rec)
    rec["imported"] = {sid: row["version"] for sid, row in rows.items()}
    rec["ingested"] = dict(rec["imported"])
    rec["ingested_at"] = common.now_iso()
    saved = workflowstore.save(rec, 0, authorize)
    try:
        workflowstore.attach_ticket(saved)
    except (OSError, ValueError) as exc:  # the head is authoritative; recovery re-attaches idempotently
        common.log("companion", "ticket reference pending recovery for %s: %s" % (saved["id"][:14], exc))
    return saved


def _open(wid, revision, archived_ok=False):
    rec = get(wid)
    if not isinstance(revision, int) or isinstance(revision, bool) or rec["revision"] != revision:
        raise workflowstore.Conflict(rec, {"expected_revision": revision})
    if rec.get("archived") and not archived_ok:
        raise ValueError("workflow archived; its history is kept read-only. Start a new attempt instead.")
    return rec


def _change(wid, revision, fn, reason, archived_ok=False):
    rec = _open(wid, revision, archived_ok)
    fn(rec)
    _keep_words(rec)
    rec["reason"] = reason
    return workflowstore.save(rec, revision, authorize)


def _decided(wid, revision, fn, reason):
    """_change for an action that rests on what is recorded right now: `fn` runs inside the writer lock, on the published
    record, so a result, a pull request or a setting that changed a moment ago counts. A refusal saves nothing."""
    rec = _open(wid, revision)

    def decide(r):
        authorize(r)
        fn(r)
        _keep_words(r)
        r["reason"] = reason
    return workflowstore.save(rec, revision, decide)


def _said(value, limit, code):
    """A text you have to give: at least one word, or the action is refused with `code`."""
    if not model.meaningful(value):
        raise status.Refused(code)
    return model.text(value, limit)


# ---------------------------------------------------------------- execution intents and ownership

def latest_intent(rec):
    return rec["approvals"][-1] if rec.get("approvals") else None


def attempt_id(intent):
    return intent.get("attempt") or intent["id"]


def intent_state(approval, now=None):
    """Displayed dispatch state: an unacknowledged dispatch past its expiry is unknown, never stopped."""
    state = approval.get("dispatch", "prepared")
    expires = common.parse_ts(approval.get("expires_at"))
    if state == "dispatching" and (not expires or (now or common.now()) > expires):
        return "unknown"
    return state


def intent_expired(approval):
    expires = common.parse_ts(approval.get("expires_at"))
    return not expires or common.now() > expires


def approved_text(rec, approval, current=None):
    """(why the intent can no longer be copied or dispatched (A64) or None, the exact approved text). The reason is a
    string with a `code`."""
    why = handoffpacket.Reason
    state = intent_state(approval)
    if state != "prepared":
        return why("handoff_" + state, "handoff is %s" % state), None
    if intent_expired(approval):
        return why("expired", "approval expired; review current context and approve again"), None
    if approval.get("profile_generation", rec["binding"]["profile_generation"]) != rec["binding"]["profile_generation"]:
        return why("profile_changed", "profile changed after approval; review again"), None
    if approval["plan"] != rec.get("approved_plan") or approval["plan"] not in rec["plans"] \
            or model.digest(rec["plans"][approval["plan"]]) != approval["plan_digest"]:
        return why("plan_changed", "approved plan changed; review again"), None
    if approval["baseline"] != rec["baseline"]:
        return why("baseline_changed", "requirements baseline changed after approval; review again"), None
    current = current or context(rec)
    if model.digest(current) != approval["context_digest"]:
        return why("context_changed", "context changed after approval; review again"), None
    if not current["repository_available"]:
        return why("repository_unavailable", "repository unavailable; resolve its location before handoff"), None
    try:
        return None, handoffpacket.rebuild(rec, approval)
    except handoffpacket.Refusal as exc:
        return why(exc.code, str(exc)), None


def intent_problem(rec, approval, current=None):
    """Why an intent can no longer be copied or dispatched (A64), or None."""
    return approved_text(rec, approval, current)[0]


def dispatch(intent, state, why=""):
    model.dispatch(intent, state)
    intent.setdefault("dispatch_history", []).append({"state": state, "at": common.now_iso(), "reason": str(why)[:300]})


def require_settled(rec):
    """An ambiguous delivery needs an explicit developer decision before any other handoff (A63)."""
    intent = latest_intent(rec)
    if intent and intent_state(intent) in {"dispatching", "unknown"}:
        raise ValueError("Execution status unknown for attempt %s: record whether it was submitted (associate its "
                         "captured session, or mark it rejected or cancelled). Nothing is resent automatically."
                         % attempt_id(intent))


def supersede(rec, why):
    """Old approval stays historical, never inherited; a pending intent is cancelled, not deleted."""
    require_settled(rec)
    intent = latest_intent(rec)
    if intent and intent.get("dispatch") == "prepared":
        dispatch(intent, "cancelled", why)
    rec["approved_plan"] = None


def owner_state(rec, now=None):
    owner = rec.get("owner")
    if not owner:
        return None
    seen = common.parse_ts(owner.get("observed_at"))
    expired = not seen or (now or common.now()) - seen > OWNER_TTL
    return dict(owner, state="unknown" if expired else "active",
                label="Execution status unknown" if expired else "Observed execution activity; completion unknown")


def location_owners(rec):
    """Other tasks holding an execution attempt on the same clone/worktree (A67). Disclosed, never stopped."""
    out, here = [], common.norm_path(rec["binding"]["location"])
    for wid in workflowstore.ids():
        if wid == rec["id"]:
            continue
        try:
            other = workflowstore.load(wid)
        except ValueError:
            continue
        if not other or other.get("archived") or other["stage"] in {"paused", "completed"} \
                or common.norm_path(other["binding"]["location"]) != here:
            continue
        intent = latest_intent(other)
        own = owner_state(other)
        if not own and not (intent and intent_state(intent) in {"dispatching", "unknown"}):
            continue
        try:
            authorize(other)
            name, ref = other["binding"]["ticket"], wid
        except (PermissionError, ValueError):
            name, ref = "another task outside the current profile", None
        out.append({"workflow": ref, "ticket": name, "stage": other["stage"] if ref else None,
                    "attempt": attempt_id(intent) if intent and ref else None,
                    "state": (own or {}).get("label") or "Execution status unknown"})
    return out


def _evaluation(rec, plan_id):
    rows = [k for k, e in (rec.get("evaluations") or {}).items() if isinstance(e, dict) and e.get("plan") == plan_id]
    return rows[-1] if rows else "unavailable"


def new_intent(rec, plan_id, context_digest, session, **extra):
    """Exact approval/intent: plan and context digests, profile generation, target, checkpoint revision,
    unique attempt and a five-minute expiry. An audit record, never a stored permission. It also binds the exact text
    a copy may carry (handoffpacket): a plan that fails its quality check or can't be handed over whole gets no
    approval, for a first approval and a continuation alike."""
    covers = handoffpacket.bind(rec, plan_id, extra.get("continuation"), extra.get("resume_stage"))
    at = common.now()
    stamp = at.isoformat(timespec="seconds")
    plan_digest = model.digest(rec["plans"][plan_id])
    who = model.text(session, 200)
    intent = {"plan": plan_id, "plan_digest": plan_digest, "baseline": rec["baseline"],
              "context_digest": context_digest, "session": who, "at": stamp,
              "expires_at": (at + INTENT_TTL).isoformat(timespec="seconds"),
              "evaluation": _evaluation(rec, plan_id), "risks_acknowledged": True, "dispatch": "prepared",
              "profile_generation": rec["binding"]["profile_generation"],
              "target": {"repo_id": rec["binding"]["repo_id"], "location": rec["binding"]["location"], "session": who},
              "checkpoint_revision": rec["revision"] + 1, "packet": covers,
              "attempt": "x_" + model.digest([rec["id"], rec["revision"], plan_digest, context_digest])[:32],
              "dispatch_history": [{"state": "prepared", "at": stamp, "reason": "approval saved; not submitted"}]}
    intent.update(extra)
    intent["id"] = "a_" + model.digest(intent)
    return intent


def renewable(rec, current):
    """In approved/execution_ready a new intent may replace one that can no longer be used."""
    prior = latest_intent(rec)
    if prior is None:
        raise ValueError("no prior handoff to renew")
    problem = intent_problem(rec, prior, current)
    if problem is None:
        raise ValueError("an approved handoff is already prepared (attempt %s); copy or cancel it" % attempt_id(prior))
    if prior.get("dispatch") == "prepared" and prior.get("copied_at"):
        raise ValueError("the previous handoff was copied; record whether it was submitted before preparing another")
    if prior.get("dispatch") == "prepared":
        dispatch(prior, "cancelled", "superseded: " + problem)
    return prior


# ---------------------------------------------------------------- planning and approval

def plan_order(rec):
    """Plan IDs, oldest first. Checkpoints are stored with sorted keys, so `plans` loses its insertion order: the
    order is kept in `plan_order`; versions saved before it was kept follow, each after its parent, then by ID."""
    plans = rec.get("plans") or {}
    out = [p for p in dict.fromkeys(rec.get("plan_order") or []) if p in plans]
    pending = sorted(p for p in plans if p not in out)
    while pending:
        ready = [p for p in pending if (plans[p].get("parent") or "") not in pending]
        out += ready or pending
        pending = [p for p in pending if p not in out]
    return out


def add_plan(rec, version):
    """Keep one immutable plan version and its place in the version order (a re-saved identical text keeps its
    first place)."""
    order = plan_order(rec)
    rec["plans"][version["id"]] = version
    if version["id"] not in order:
        order.append(version["id"])
    rec["plan_order"] = order


def save_plan(wid, revision, body):
    def change(rec):
        stage = rec["stage"]
        if stage == "paused" and rec.get("approved_plan"):
            # A deliberate revision during execution is a child version; the approved plan stays approved
            # until Resume Execution approves exactly this child.
            version = model.plan(body, rec["baselines"][rec["baseline"]], rec["approved_plan"])
            add_plan(rec, version)
            rec["child_plan"] = version["id"]
            rec["next_action"] = "Review the child plan; Resume Execution approves it explicitly"
            return
        if stage in model.ACTIVE | {"paused", "completed", "execution_ready"}:
            raise ValueError("pause/reconcile execution before revising its approved plan")
        if stage == "approved":
            supersede(rec, "plan revised before dispatch")
        version = model.plan(body, rec["baselines"][rec["baseline"]], rec["selected_plan"])
        add_plan(rec, version)
        rec["selected_plan"] = version["id"]
        if stage == "new":
            move(rec, "planning", "generate", "developer saved a plan")
        if rec["stage"] == "planning":
            move(rec, "planned", "plan_saved")
        else:
            move(rec, "review_incomplete", "improve", "new plan version selected")
        rec["next_action"] = "Review saved plan"
    from . import companionjobs, geminireview
    saved = _change(wid, revision, change, "plan saved")
    if saved["stage"] == "paused":
        return saved
    return companionjobs.auto_review(saved, geminireview.PLAN)


def select_plan(wid, revision, plan_id):
    def change(rec):
        if plan_id not in rec["plans"] or rec["plans"][plan_id]["baseline"] != rec["baseline"]:
            raise ValueError("plan belongs to another requirement baseline")
        if rec["stage"] == "approved":
            supersede(rec, "another plan selected before dispatch")
        move(rec, "review_incomplete", "improve", "plan selected")
        rec["selected_plan"] = plan_id
    from . import companionjobs, geminireview
    saved = _change(wid, revision, change, "plan selected")
    return companionjobs.auto_review(saved, geminireview.PLAN)


def review(wid, revision, note):
    def change(rec):
        if not rec["selected_plan"]:
            raise ValueError("save a plan first")
        if rec["stage"] == "planned":
            move(rec, "review_incomplete", "open_review", "developer opened review")
        move(rec, "plan_reviewed", "review", "manual review recorded")
        rec["decisions"].append({"text": model.text(note, 4000), "source": "developer",
                                 "at": common.now_iso(), "plan": rec["selected_plan"]})
    return _change(wid, revision, change, "manual review")


def approve(wid, revision, plan_id, context_digest, acknowledged_risks, session, text_digest=None):
    """Save the exact intent before anything is prepared; never dispatch. Copy stays Prepared, not Started.

    `text_digest`: the handoff text the review showed. When given, exactly that text is approved."""
    def change(rec):
        require_settled(rec)
        current = context(rec)
        if model.digest(current) != context_digest:
            raise ValueError("context changed; review changes before execution")
        if current["requirements_source"] != rec["baselines"][rec["baseline"]]["source_revision"]:
            raise ValueError("Jira requirements changed; review a new baseline first")
        if not current["repository_available"]:
            raise ValueError("repository unavailable; resolve its location before handoff")
        if plan_id != rec["selected_plan"] or plan_id not in rec["plans"]:
            raise ValueError("approve the exact selected saved plan")
        if rec["plans"][plan_id]["baseline"] != rec["baseline"]:
            raise ValueError("selected plan needs revision against the current requirements")
        if acknowledged_risks is not True:
            raise ValueError("acknowledge unresolved risks, Jev unavailability and unknown working-tree state")
        owners = location_owners(rec)
        if owners:
            raise OwnershipConflict(owners)
        if rec["stage"] in {"approved", "execution_ready"}:
            prior = renewable(rec, current)
            if prior.get("continuation") or plan_id != rec["approved_plan"]:
                raise ValueError("renew a continuation through Resume Execution")
        else:
            move(rec, "approved", "execute", "exact shown version approved")
        intent = new_intent(rec, plan_id, context_digest, session)
        if text_digest is not None and text_digest != intent["packet"]["digest"]:
            raise ValueError("the handoff text changed since this review; reload and review it again")
        rec["approvals"].append(intent)
        rec["approved_plan"] = plan_id
        rec["context"] = current
        rec["next_action"] = "Copy approved plan into a separate ordinary Claude turn"
    return _change(wid, revision, change, "exact plan approved; not submitted")


def handoff_copy(rec):
    """The complete copy of the current approval, from this one read of the record, or handoffpacket.Refusal."""
    approval = latest_intent(rec)
    if not rec["approved_plan"] or rec["stage"] not in {"approved", "execution_ready"} or not approval:
        raise handoffpacket.Refusal("no_approval", "no current approved handoff")
    problem, text = approved_text(rec, approval)
    if problem:
        raise handoffpacket.Refusal(problem.code, str(problem))
    # No prompt injection or tool execution occurs here. The user chooses to submit later.
    return handoffpacket.with_head(rec, approval, attempt_id(approval), text)


def packet(wid):
    """Read-only copy packet for the current intent. Never submits or records anything."""
    return handoff_copy(get(wid))


# ---------------------------------------------------------------- lifecycle

def pause(wid, revision, summary):
    def change(rec):
        previous = rec["stage"]
        move(rec, "paused", "pause", "explicit task pause; capture continues")
        # Explicit pause is the reconciliation that releases ownership; it never claims a session stopped.
        rec.update(resume_stage=previous, summary=model.text(summary, 4000), next_action="Review continuation",
                   execution_status="unknown", owner=None)
        _graph_checkpoint(rec)
    return _change(wid, revision, change, "task paused; capture continues")


def _graph_checkpoint(rec):
    """Where the ticket's Evidence Graph journal stands now ({seq, at, profile_generation}), so Resume can say what
    changed since. Reads only; no graph, or any failure, leaves the field as it was. `resume` never reads the graph."""
    try:
        from . import graphviews
        mark = graphviews.checkpoint(rec["binding"]["ticket"])
    except Exception:
        return
    if mark:
        rec["graph_checkpoint"] = mark


def request_verification(wid, revision, checks, implementation_complete=False, optional=None):
    """in_development -> awaiting_verification with the remaining checks listed. `checks` are mandatory; `optional` ones may be
    set aside later with a reason. A check listed earlier stays listed, and a mandatory one stays mandatory, so none leaves the
    list without a result. Completion is claimed only when current evidence supports every approved implementation step."""
    from . import companionevidence as evidence

    def change(rec):
        spare = [] if optional is None else optional
        if not isinstance(checks, list) or not isinstance(spare, list) or not 1 <= len(checks) + len(spare) <= CHECKS:
            raise status.Refused("checks_missing")
        texts = [model.text(c, 500) for c in checks + spare]
        if not all(model.meaningful(t) for t in texts):
            raise status.Refused("check_blank")
        if len(set(texts)) < len(texts):
            raise status.Refused("check_repeated")
        ids, earlier = [status.check_id(t) for t in texts], status.listed(rec["verification_request"])
        if {c["id"] for c in earlier if not c["optional"]} & set(ids[len(checks):]):
            raise status.Refused("check_mandatory", "a check listed as mandatory earlier can't become optional")
        kept = [c for c in earlier if c["id"] not in ids]
        if len(texts) + len(kept) > CHECKS:
            raise status.Refused("checks_too_many")
        claim = "not claimed"
        if implementation_complete is True:
            plan = rec["plans"].get(rec.get("approved_plan") or "")
            groups = model.reconcile(plan, rec["evidence"], evidence.applicable(context(rec))) if plan else None
            if not groups or groups["pending"] or groups["uncertain"]:
                raise status.Refused("implementation_unproven")
            claim = "evidenced"
        move(rec, "awaiting_verification", "request_verification", "remaining checks listed")
        loose = ids[len(checks):] + [c["id"] for c in kept if c["optional"]]
        rec["verification_request"] = dict({"checks": texts + [c["text"] for c in kept], "at": common.now_iso(),
                                            "implementation": claim}, **({"optional": loose} if loose else {}),
                                           **({"earlier": [c["id"] for c in kept]} if kept else {}))
        rec["next_action"] = "Verify requirements; implementation completion " + claim
    return _change(wid, revision, change, "verification requested")


def closure(rec, current=None, rows=None):
    """What closing this task may claim, on what is recorded right now (verificationstatus.decide). Reads only."""
    from . import companionevidence as evidence
    applicable = evidence.applicable(current or context(rec))
    rows = evidence.current_sources(rec)[1] if rows is None else rows
    return status.decide(rec, evidence.judged(rec, rows, applicable), rows)


def complete(wid, revision, decision, pr_not_required=None, closing=status.VERIFIED, rationale=None, digest=None):
    """Close a task on your explicit decision: as `verified`, when the whole confirmed scope is proved, or as `known_work`, when
    everything known is and `rationale` says why the rest stays unconfirmed. What each needs is decided by
    verificationstatus.decide, inside the writer lock, and the completion keeps the answer it rests on. Without a merged PR,
    `pr_not_required` says why none is needed. `digest`: the decision you were shown; it must still be the current one. Jira
    Done, a merge, a score or a text alone never completes."""
    from . import companionevidence as evidence

    def change(rec):
        note = _said(decision, 2000, "decision_missing")
        if closing not in status.CLOSURES:
            raise status.Refused("closure_unknown")
        why = _said(rationale, 2000, "rationale_missing") if closing == status.KNOWN_WORK else ""
        if not why and rationale not in (None, ""):
            raise status.Refused("rationale_unexpected")
        if rec["stage"] not in status.CLOSABLE:
            raise status.Refused("wrong_stage", "complete only from verification or PR review; the task is " + rec["stage"])
        ctx, rows = context(rec), evidence.current_sources(rec)[1]
        found = closure(rec, ctx, rows)
        reason = model.text(pr_not_required, 1000).strip() if model.meaningful(pr_not_required) else ""
        stops = status.stopping(found, closing) + ([] if reason else status.asking(found))
        if stops:
            raise status.refusal(stops, closing)
        if digest is not None and digest != found["digest"]:
            raise status.Refused("closure_changed")
        result, merged = evidence.ledger(rec, ctx, common.now_iso(), note, rows=rows), found["pr"]["merged"]
        rec["verifications"].append(result)
        rec["completions"].append({"at": common.now_iso(), "decision": note, "verification": result["id"],
                                   "revision": rec["revision"] + 1,
                                   "pr": {"merged": merged} if merged else {"not_required": reason},
                                   "requirements_completeness": rec["baselines"][rec["baseline"]]["completeness"],
                                   "closure": status.closure(found, closing, why, "" if merged else reason)})
        move(rec, "completed", "complete", "explicit completion decision" if closing == status.VERIFIED else
             "known work closed by explicit decision; the full scope is not confirmed")
        rec.update(owner=None, next_action="View completion evidence")
    from . import companionjobs, geminireview
    saved = _decided(wid, revision, change, "completed with current evidence" if closing == status.VERIFIED else
                     "known work closed; the full scope is not confirmed")
    return companionjobs.auto_review(saved, geminireview.COMPLETION)


def reopen(wid, revision, target, explanation):
    """completed -> verification, PR review or paused development-needed. The completion stays as it was decided; what spoke
    against it then is kept with your reason. A new closure needs a new review: one recheck of the saved evidence."""
    def change(rec):
        why = _said(explanation, 2000, "explanation_missing")
        if target not in REOPEN:
            raise status.Refused("target_unknown")
        if rec["stage"] != "completed":
            raise status.Refused("not_closed", "only a closed task can be reopened; the task is " + rec["stage"])
        was = closure(rec)["closed"] or {}
        move(rec, target, "reopen", why)
        rec["reopenings"].append({"at": rec["history"][-1]["at"], "to": target, "reason": why, "closed_as": was.get("as"),
                                  "closed_at": was.get("at"), "against": (was.get("contradicted") or [])[:20],
                                  "verifications": len(rec["verifications"])})
        if target == "paused":
            rec["resume_stage"] = "in_development"
        rec["next_action"] = "Review why the task reopened; nothing runs automatically"
    return _decided(wid, revision, change, "reopened; completion history kept")


def cancel(wid, revision, reason=""):
    """Idempotent. Cancels a pending intent or job reference and keeps the durable stage and versions;
    it never rolls back repository work."""
    rec = get(wid)
    intent = latest_intent(rec)
    pending = bool(intent) and intent_state(intent) in model.OPEN_DISPATCH
    jobs = sorted(k for k, j in (rec.get("jobs") or {}).items()
                  if isinstance(j, dict) and j.get("status") in {"queued", "reserved", "running"})
    if not pending and not jobs and rec["stage"] != "planning" and rec["overlays"].get("cancelled"):
        return rec

    def change(rec):
        why = model.text(reason, 1000) if isinstance(reason, str) and reason.strip() else "cancelled by developer"
        intent = latest_intent(rec)
        if intent and intent_state(intent) in model.OPEN_DISPATCH:
            if intent.get("dispatch") == "dispatching" and intent_state(intent) == "unknown":
                dispatch(intent, "unknown", "no acknowledgement before expiry")
            dispatch(intent, "cancelled", why)
            rec["overlays"]["execution_status_unknown"] = None
        for key in jobs:
            rec["jobs"][key] = dict(rec["jobs"][key], status="cancelled", cancelled_at=common.now_iso())
        if rec["stage"] == "planning":
            move(rec, "new", "planning_failed", "planning cancelled")
        overlay(rec, "cancelled", why, "Nothing was rolled back; review the kept versions and choose the next action")
    return _change(wid, revision, change, "operation cancelled; nothing rolled back")


def archive(wid, revision, reason):
    """Retains every version and checkpoint; archive is not completion."""
    def change(rec):
        why = model.text(reason, 1000) if isinstance(reason, str) else ""
        if not why.strip():
            raise ValueError("record why this workflow is archived")
        intent = latest_intent(rec)
        if rec.get("owner") or (intent and intent_state(intent) in {"dispatching", "unknown"}):
            raise ValueError("pause or reconcile the execution attempt before archiving")
        if intent and intent.get("dispatch") == "prepared":
            dispatch(intent, "cancelled", "archived")
        rec["archived"] = {"at": common.now_iso(), "reason": why, "stage": rec["stage"]}
        rec["next_action"] = "Archived; history kept. Not a completion."
    return _change(wid, revision, change, "archived; not completed")


# ---------------------------------------------------------------- evidence actions

def observe_context(wid, revision, body):
    """Developer-recorded context (head, worktree, config, environment). Chitragupta inspects nothing."""
    from . import companionevidence as evidence

    def change(rec):
        rec["observations"] = (rec["observations"] + [evidence.observation(body, common.now_iso())])[-evidence.OBSERVATIONS:]
        rec["context"] = context(rec)
    return _change(wid, revision, change, "developer-recorded context observation")


def record_evidence(wid, revision, body):
    """Map an existing source, or a self-reported scoped observation, to criteria, plan steps or listed checks, or set an
    optional listed check aside with a reason. The source is read inside the writer lock."""
    from . import companionevidence as evidence

    def change(rec):
        if not isinstance(body, dict):
            raise ValueError("evidence mapping must be an object")
        _, rows = evidence.current_sources(rec)
        mapping = body
        if "proposal" in body:
            from .graphsuggestions import reviewed_mapping
            mapping = reviewed_mapping(rec, rows, body)
        evidence.map_evidence(rec, rows, mapping, context(rec), common.now_iso())
    return _decided(wid, revision, change, "evidence mapped by developer")


def verify(wid, revision, note=""):
    """FLOW-16: recompute the ledger and keep it as an immutable result; earlier results are never erased."""
    from . import companionevidence as evidence

    def change(rec):
        if rec["stage"] not in model.ACTIVE | {"paused", "completed"}:
            raise ValueError("verify requirements after development starts or while resuming verification")
        ctx, rows = context(rec), evidence.current_sources(rec)[1]
        rec["verifications"].append(evidence.ledger(rec, ctx, common.now_iso(), note if isinstance(note, str) else "", rows=rows))
        if rec["stage"] != "completed":  # a recheck asks nothing of a closed task; only you reopen it
            found = closure(rec, ctx, rows)
            rec["next_action"] = "Decide on completion" if any(found["allowed"].values()) else found["blockers"][0]["repair"]
    return _decided(wid, revision, change, "requirements ledger recorded")


# ---------------------------------------------------------------- read-only projections

def situation(rec):
    stage = rec.get("resume_stage") if rec["stage"] == "paused" else rec["stage"]
    if rec["stage"] == "new":
        return "new", "new"
    if stage in {"planning", "planned", "review_incomplete", "plan_reviewed"}:
        return "A", stage
    if stage in {"approved", "execution_ready"}:
        return "handoff", stage
    return {"in_development": "B", "awaiting_verification": "C", "pr_review": "D",
            "completed": "completed"}.get(stage, "B"), stage


def others(rec, workflows=None):
    """Ticket switch (E): other visible tasks still in an active stage. Selection alone changes nothing.

    Reads the views' slim index (one scope check per read, cached per head), not every full record."""
    if workflows is None:
        from .companionviews import index
        workflows = index(common.load_config())
    slims = [s for rows in workflows.values() for s in rows]
    return [{"workflow": s["id"], "ticket": s["binding"]["ticket"], "stage": s["stage"]}
            for s in sorted(slims, key=lambda s: s["id"])
            if s["id"] != rec["id"] and s["stage"] in model.ACTIVE and not s.get("archived")][:10]


def resume(wid):
    """Read-only deterministic candidate; same inputs yield the same ID, no growing history.

    Rebuilt from durable records only (no conversation history). Never acknowledges, dispatches,
    generates, evaluates or scans a repository."""
    return resume_record(get(wid))[0]


def resume_record(rec, workflows=None):
    """Candidate, ticket and ledger from one revision. Views can reuse their authorized workflow index."""
    from . import companionevidence as evidence
    wid = rec["id"]
    tk = authorize(rec)
    current = _context_for_ticket(rec, tk)
    _, rows = evidence.current_sources(rec, tk=tk)
    applicable = evidence.applicable(current)
    plan_id = rec["approved_plan"] or rec["selected_plan"]
    plan = rec["plans"].get(plan_id) if plan_id else None
    progress = model.reconcile(plan, rec["evidence"], applicable) if plan else None
    ledger = evidence.judged(rec, rows, applicable)
    sit, stage = situation(rec)
    delta = evidence.delta(rec, rows)
    recovery = evidence.recovery(rec, current, tk, rows, bool(brief.jira_card(rec["binding"]["ticket"])))
    actions = [a for a in ACTIONS[sit] if (a != "Review Changes" or delta["total"])
               and (a not in {"View Previous Plan", "Improve Plan", "Execute Plan"} or plan_id)]
    if sit == "A" and not plan_id:
        actions = ["Generate Plan"]
    next_action = NEXT[sit] if (sit != "A" or plan_id) else NEXT["new"]
    prs = [{k: r.get(k) for k in ("id", "outcome", "review", "head", "branch", "label")}
           for r in rows.values() if r["kind"] == "pr"]
    # Current-head CI per open PR (FLOW-03): an earlier head's pass never stands in for this one.
    ci = [{k: c.get(k) for k in ("pr", "state", "text", "head")} for c in evidence.ci_summary(tk, rec["binding"])][:10]
    intent = latest_intent(rec)
    # A prepared continuation keeps the work it continues, so an expired one can be reviewed and approved again whole.
    work = sit if sit != "handoff" else {"in_development": "B", "awaiting_verification": "C", "pr_review": "D"}.get(
        (intent or {}).get("resume_stage"))
    continuation = None
    if plan and work in {"B", "C", "D"}:
        cited = lambda s: sorted(e["id"] for e in rec["evidence"] if s in e.get("steps", []))[:10]
        continuation = {"carry_forward": [{"step": s, "evidence": cited(s)} for s in progress["completed"]],
                        "remaining": progress["pending"] + progress["uncertain"] if work == "B" else [],
                        "revalidate": progress["revalidate"], "verification": progress["verification"],
                        "criteria": ledger["gaps"], "obligations": rec.get("obligations") or []}
        if work == "D":
            head = applicable.get("head")
            continuation["requested_changes"] = sorted(p["id"] for p in prs if p["review"] == "changes_requested")
            continuation["head_gaps"] = sorted(p["id"] for p in prs if p["outcome"] in {"open", "draft"}
                                               and (not p["head"] or not head or p["head"] != head))
            continuation["ci"] = [c["text"] for c in ci] or ["CI checks unavailable: no open pull request recorded"]
            continuation["scope"] = "Resume Execution only for explicitly selected requested work"
        elif work == "C":
            continuation["scope"] = "Verification work only; implementation is not restarted"
    blocking = [r for r in recovery if r["blocking"]]
    if blocking:
        next_action = blocking[0]["action"]
    handoff = {"direct": False, "reason": "Direct session continuation is unsupported; use the reviewed copy"}
    if intent:
        state = intent_state(intent)
        problem = intent_problem(rec, intent, current) if state == "prepared" else None
        handoff.update(attempt=attempt_id(intent), dispatch=state, copied=bool(intent.get("copied_at")), problem=problem,
                       code=getattr(problem, "code", None))
        renew = "Resume Execution" if intent.get("resume_stage") else "Execute Plan"
        if sit != "handoff":
            pass
        elif state in {"dispatching", "unknown"} or (problem and intent.get("copied_at")):
            actions = ["Record handoff outcome", "Associate captured session"]
            next_action = "Record whether the handoff was submitted; nothing is resent automatically"
        elif problem or state in {"rejected", "cancelled"}:
            actions = (["Review approval again"] if rec["stage"] == "approved" else []) + [renew]
            next_action = "Review approval again: " + (problem or "the last handoff was " + state)
        elif rec["stage"] != "approved":
            actions = [a for a in actions if a != "Review approval again"]
    switch = others(rec, workflows)
    if switch and rec["stage"] not in model.ACTIVE:
        actions = actions + ["Pause current task"]
    impl = model.progress(plan, progress) if plan else None
    candidate = {"workflow": wid, "revision": rec["revision"], "stage": stage, "durable_stage": rec["stage"],
                 "situation": sit, "plan": plan_id, "approved_plan": rec["approved_plan"],
                 "child_plan": rec.get("child_plan"), "progress": progress,
                 "measures": {"implementation_progress": impl,
                              "functional_verification": {k: ledger[k] for k in ("percent", "numerator", "denominator", "gaps")},
                              "plan_coverage": evidence.plan_coverage(rec, plan_id)},
                 "continuation": continuation, "changes": [k for k in current if current[k] != rec["context"].get(k)],
                 "delta": delta, "context": current, "context_digest": model.digest(current), "recovery": recovery,
                 "available_actions": actions, "next_action": next_action, "prs": prs[:20],
                 "unread": delta_ids(rec)[:evidence.UNREAD_LIMIT], "unread_total": delta["total"],
                 "checkpoint": {"revision": rec["revision"], "at": rec.get("updated_at"),
                                "ingested_at": rec.get("ingested_at")},
                 "switch": switch, "summary": rec.get("summary"), "ci": ci, "execution": "not authorized by resume"}
    candidate["id"] = "c_" + model.digest(candidate)
    candidate["handoff"] = handoff  # time-dependent labels stay outside the candidate identity
    candidate["ownership"] = owner_state(rec)
    # What closing the task may claim now; no part of what a continuation approves, so outside its identity too.
    candidate["closure"] = status.decide(rec, ledger, rows)
    return candidate, tk, ledger


def delta_ids(rec):
    from . import companionevidence as evidence
    return evidence.unread(rec)


def acknowledge(wid, revision, event_ids):
    """Mark changes reviewed: the only action that advances the acknowledged cursor."""
    def change(rec):
        if not isinstance(event_ids, list) or not all(isinstance(x, str) for x in event_ids) \
                or not set(event_ids).issubset(rec["ingested"]):
            raise ValueError("acknowledge only displayed ingested evidence IDs")
        for sid in event_ids:
            rec["acknowledged"][sid] = rec["ingested"][sid]
        _graph_checkpoint(rec)
    return _change(wid, revision, change, "changes explicitly reviewed", archived_ok=True)


def checkpoint(wid, revision, summary=""):
    """Explicit reconciliation of canonical records; no second hook or collector. Never acknowledges."""
    from . import companionevidence as evidence

    def change(rec):
        tk, rows = evidence.current_sources(rec)
        evidence.ingest(rec, tk, rows)
        rec["ingested_at"] = common.now_iso()
        rec["context"] = context(rec)
        rec["summary"] = model.text(summary, 4000)
        _graph_checkpoint(rec)
    return _change(wid, revision, change, "canonical evidence checkpoint")


def rollup(key):
    """Per-repository workflows of one ticket; a workflow outside the profile is counted, never shown."""
    rows, hidden = [], 0
    for wid in workflowstore.ids():
        try:
            rec = workflowstore.load(wid)
        except ValueError:
            continue
        if not rec or rec["binding"]["ticket"] != key:
            continue
        try:
            authorize(rec)
            rows.append(rec)
        except PermissionError:
            hidden += 1
    out = model.rollup(rows)
    out["hidden"] = hidden
    if hidden:
        out["label"] += "; %d repository workflow not visible in this profile" % hidden
    return out


def reconcile_profile():
    """Explicit reconciliation after a profile change (ARCH-05A: revoke first, then reconcile). A task bound to an
    earlier profile generation is re-bound to the current one only when the current profile authorizes it in full
    (ticket, repository, Jira instance): one checkpoint each, history kept. Anything outside the profile stays hidden
    and unchanged. A handoff approved before the change stays unusable ("profile changed after approval")."""
    cfg = common.load_config()
    sig = profile.signature(cfg)
    done, left = 0, 0
    for wid in workflowstore.ids():
        try:
            rec = workflowstore.load(wid)
        except ValueError:
            continue
        if not rec or rec.get("archived") or rec["binding"]["profile_generation"] == sig:
            continue
        old, revision = rec["binding"]["profile_generation"], rec["revision"]
        rec["binding"] = dict(rec["binding"], profile_generation=sig)
        try:
            authorize(rec, cfg)
        except PermissionError:
            left += 1
            continue
        rec["reconciled"] = (rec.get("reconciled") or [])[-19:] + [{"from": old, "to": sig, "at": common.now_iso()}]
        rec["reason"] = "profile change reconciled"
        try:
            workflowstore.save(rec, revision, lambda r: authorize(r, cfg))
            done += 1
        except (PermissionError, workflowstore.Conflict):
            left += 1
    return {"reconciled": done, "left_out": left,
            "notice": "%d task%s reconciled with your profile; %d outside it stay hidden and unchanged."
                      % (done, "" if done == 1 else "s", left)}


def action(body):
    """Small action allowlist shared by protected editor and explicit CLI; not MCP.

    Selection, pinning and focus are UI-local and never durable actions."""
    if not isinstance(body, dict):
        raise ValueError("action must be an object")
    name = body.get("action")
    if name == "create":
        return create(body.get("ticket"), body.get("location"), body.get("jira_instance"), body.get("criteria"),
                      body.get("completeness", "partial"), body.get("assumptions"), body.get("coverage"))
    if name == "reconcile_profile":
        return reconcile_profile()
    wid, rev = body.get("workflow"), body.get("revision")
    simple = {"save_plan": lambda: save_plan(wid, rev, body.get("plan")),
              "review": lambda: review(wid, rev, body.get("note", "")),
              "select_plan": lambda: select_plan(wid, rev, body.get("plan_id")),
              "approve": lambda: approve(wid, rev, body.get("plan_id"), body.get("context_digest"),
                                         body.get("acknowledged_risks"), body.get("session", "copy-fallback"),
                                         body.get("text_digest")),
              "pause": lambda: pause(wid, rev, body.get("summary", "")),
              "checkpoint": lambda: checkpoint(wid, rev, body.get("summary", "")),
              "acknowledge": lambda: acknowledge(wid, rev, body.get("events")),
              "request_verification": lambda: request_verification(wid, rev, body.get("checks"),
                                                                   body.get("implementation_complete") is True,
                                                                   body.get("optional")),
              "complete": lambda: complete(wid, rev, body.get("decision"), body.get("pr_not_required"),
                                           body.get("as", status.VERIFIED), body.get("rationale"), body.get("digest")),
              "reopen": lambda: reopen(wid, rev, body.get("target"), body.get("explanation")),
              "cancel": lambda: cancel(wid, rev, body.get("reason", "")),
              "archive": lambda: archive(wid, rev, body.get("reason")),
              "observe_context": lambda: observe_context(wid, rev, body.get("observation")),
              "record_evidence": lambda: record_evidence(wid, rev, body.get("mapping")),
              "verify": lambda: verify(wid, rev, body.get("note", ""))}
    if name in simple:
        return simple[name]()
    if name in {"associate_execution", "resume_execution", "requirements", "review_again", "record_dispatch",
                "dismiss_handoff"}:
        from . import companionexecution
        return companionexecution.action(body)
    if name in {"generate_plan", "improve_plan", "cancel_job", "select_candidate", "manual_assessment",
                "accept_requirement", "evaluate_plan", "gemini_plan", "gemini_completion"}:
        from . import companionjobs
        return companionjobs.action(body)
    if name in {"draft_generate", "draft_save"}:  # FLOW-04: deterministic drafts, local only
        from . import companiondrafts
        return companiondrafts.action(body)
    if name in {"attention_ack", "attention_snooze", "attention_unsnooze"}:  # FLOW-07: presentation only
        from . import companionattention
        return companionattention.action(body)
    raise ValueError("unknown companion action")


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        if args == ["action"]:
            raw = sys.stdin.read(262145)
            if len(raw.encode("utf-8")) > 262144:
                raise ValueError("action exceeds 256 KiB")
            result = action(json.loads(raw))
        elif len(args) == 2 and args[0] in {"resume", "show", "handoff", "recover"}:
            result = {"resume": resume, "show": get, "handoff": packet, "recover": workflowstore.recover}[args[0]](args[1])
        elif args == ["planner"]:
            from .companionviews import snapshot
            result = snapshot({})
        else:
            raise ValueError("usage: python -m chitragupta.companion planner|show ID|resume ID|handoff ID|recover ID"
                             "|action < JSON")
        print(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, PermissionError, OSError, workflowstore.Conflict) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    # Windows can default to a legacy code page when a client pipes the CLI's JSON.
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    sys.exit(main())
