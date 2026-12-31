"""Explicit Worklog actions. Only worklog-post accepts a confirmation, never Jira arguments from a browser."""
import re

from .writes import action, record_action

STALE = "This draft changed. Reload the entries and review the latest version."
UNCERTAIN = "Jira may have received this entry. Check the issue and reload the entries before trying again."


def _entry(draft, e, groups):
    from .. import jirapost as post
    eid = post.entry_id(e)
    group = groups.get(post.parse_entry_id(eid)) or {}
    return {"entry": eid, "ticket": e["issue_key"], "start": e["start"], "started": e["started"],
            "duration": e["time_spent"], "comment": e["comment"], "edited": bool(e.get("edited")),
            "needs_comment": bool(e.get("needs_comment")), "needs_timing": bool(e.get("needs_timing")),
            "state": group.get("state", "draft"), "worklog_id": group.get("worklog_id", ""),
            "matched": group.get("status") == "skipped-duplicate",
            "revision": post.review_revision(draft, e, group)}


def _draft(draft, cfg):
    from .. import jirapost as post, profile, worklogbalance
    groups = post.ledger_groups(draft["day"])
    pol = profile.Policy(cfg)
    entries = [_entry(draft, e, groups) for e in draft["entries"] if worklogbalance.in_scope(pol, e["issue_key"])]
    notes = (draft.get("jira_notes") or []) + (draft.get("posted_notes") or [])
    return {"day": draft["day"], "entries": entries, "enabled": post.dashboard_enabled(cfg),
            "jira_on": post.state(cfg) != "jira-off", "blocked": draft.get("blocked"),
            "estimated": bool(draft.get("estimate_note")),
            "notes": [n for n in notes if worklogbalance.in_scope(pol, n.partition(":")[0].partition("#")[0])],
            "held": [{"ticket": h.get("ticket"), "minutes": h.get("minutes"), "reason": h.get("reason")}
                     for h in draft.get("held") or [] if not h.get("ticket") or worklogbalance.in_scope(pol, h["ticket"])]}


def _rephrase(agent, ticket, text):
    from .. import extract, jirapost, jiraworklog, modelbudget
    if modelbudget.budget_left(agent.health, agent.cfg) <= 0:
        return 409, {"error": "Today's model budget is used up. You can still edit the description by hand."}
    # No transcript, other entries, examples from the data home, or tools in the model call.
    try:
        prompt = "Rephrase this work description. Preserve its meaning and use only the facts supplied.\nEntries:\n0. "
        out, cost = extract.call_claude("worklog_condense", prompt + " | ".join(text.splitlines()),
                                       agent.cfg, timeout=jiraworklog.WORDING_S)
        agent.jwl._cost("describe", cost)
        lines = out.get("descriptions")
        if isinstance(lines, list) and len(lines) == 1 and lines[0].get("i") == 0:
            answer = lines[0].get("text")
            if isinstance(answer, str) and not jiraworklog.unsupported_claims(answer, text):
                return 200, {"suggestion": jirapost.clean_comment(answer, ticket, dashboard=True)}
    except Exception:  # model errors can contain stderr, input or credentials
        pass
    return 422, {"error": "Couldn't suggest a safe rewrite. Your wording is unchanged. Edit it by hand or try again."}


def _edit(agent, name, body):
    from .. import jirapost as post
    from ..safety import approval
    cfg = agent.cfg
    day = post.days_of(body["day"], None, cfg)[0]
    draft = post.ensure_range([day], cfg, stored=False)[0]
    view = _draft(draft, cfg)
    if name == "worklog-draft":
        return 200, view
    row = next((e for e in view["entries"] if e["entry"] == body["entry"]), None)
    if not row or row["revision"] != body["revision"] or row["state"] == "posted":
        return 409, {"error": STALE, "code": "stale"}
    unresolved = row["state"] == "unresolved"
    if unresolved and (name == "worklog-rephrase" or
                       any(body[k] != row[k] for k in ("start", "duration", "comment"))):
        return 409, {"error": UNCERTAIN, "code": "stale"}
    text = post.clean_comment(body["comment"], row["ticket"], dashboard=True)
    if name == "worklog-rephrase":
        return _rephrase(agent, row["ticket"], text)
    start, duration = body["start"], body["duration"]
    if not post.HHMM.fullmatch(start) or not start.isascii():
        return 422, {"error": "Enter a start time in 24-hour format (HH:MM)."}
    minutes = post.parse_minutes(duration)
    if not 0 < (minutes or 0) <= post.MAX_MINUTES:
        return 422, {"error": "Enter a duration from 1m to 16h, such as 1h 30m."}
    if row["needs_comment"] and text == row["comment"]:
        return 422, {"error": "Some activity has no description. Add the missing work before reviewing this entry."}
    # Only explicit changes should override later time measurements and newly generated descriptions.
    changes = {}
    if text != row["comment"]:
        changes["comment"] = text
    if start != row["start"] or row["needs_timing"]:
        changes["start"] = start
    if minutes != post.parse_minutes(row["duration"]):
        changes["time_spent"] = duration
    if changes and not unresolved:
        post.edit(day, row["entry"], cfg, **changes)
        # Reconciliation can change the timing after an edit. Show what would actually be posted.
        draft = post.ensure_range([day], cfg, stored=False)[0]
        view = _draft(draft, cfg)
        row = next((e for e in view["entries"] if e["entry"] == body["entry"]), None)
        if not row or row["state"] in ("posted", "unresolved"):
            return 409, {"error": STALE, "code": "stale"}
    if view["enabled"] and not row["needs_comment"] and (unresolved or not row["needs_timing"]):
        view["confirmation"] = approval.issue_review(day, draft["hash"], row["entry"], row["revision"])
    return 200, view


def _submit(token):
    from .. import jirapost, mcpjobs
    with mcpjobs.asked_for():
        result = jirapost.post(None, confirmation=token, wait_s=3)
    if result.get("error") or len(result["results"]) != 1:
        message = result.get("error") or STALE
        if "/cg:worklog" in message or "you typed" in message:
            message = STALE
        return 409, {"error": message, "code": "stale"}
    row = result["results"][0]
    why = row["why"].split("; nothing reached Jira")[0].split(jirapost.REVIEW)[0]
    return 200, {"ok": result["ok"], "entry": row["entry"], "status": row["status"],
                 "worklog_id": row["worklog_id"], "why": why}


def _worklog_action(name, fields, cap):
    @action(name, cap=cap)
    def handle(body):
        from .. import jirapost, jiraworklog
        from .actions import _day
        ok = False
        try:
            if set(body) != fields or not all(isinstance(v, str) for v in body.values()):
                return 400, {"error": "Invalid worklog request."}
            if name == "worklog-post":
                if not re.fullmatch(r"[A-Za-z0-9_-]{43}", body["confirmation"]):
                    return 400, {"error": "Review the entry before posting."}
                status, answer = _submit(body["confirmation"])
            else:
                if not _day(body) or len(body.get("comment", "")) > jirapost.MAX_COMMENT:
                    return 422, {"error": "Use a valid work day and a description of at most 1,000 characters."}
                result = jiraworklog._locked(3, lambda agent: {"response": _edit(agent, name, body)})
                if "response" not in result:
                    return 409, {"error": "Chitragupta is busy. Try again in a minute."}
                status, answer = result["response"]
            ok = status == 200 and answer.get("ok", True)
            return status, answer
        except jirapost.DraftError as exc:
            return 422, {"error": str(exc)}
        except Exception:  # A transport or receipt failure is never proof that nothing reached Jira.
            return 500, {"error": UNCERTAIN if name == "worklog-post" else
                         "Couldn't open or save this draft. Check the data home and Health."}
        finally:
            record_action(name, ok)


_EDIT = {"day", "entry", "revision", "comment"}
_worklog_action("worklog-draft", {"day"}, 128)
_worklog_action("worklog-rephrase", _EDIT, 8192)
_worklog_action("worklog-prepare", _EDIT | {"start", "duration"}, 8192)
_worklog_action("worklog-post", {"confirmation"}, 128)
