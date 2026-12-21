"""Home's short-lived, read-only Jira assignment search. Independent of worklog eligibility."""
import hashlib
import json
import re

from .. import common, configstore, jiraserver, mcpjobs, profile, store

TTL = 300


def path():
    return common.wl("cache", "jira-active.json")


def scope(cfg):
    if not configstore.on(cfg, "dashboard.preview_buttons"):
        return None, "Enable preview buttons in Settings to check Jira."
    if not mcpjobs.enabled(cfg, "jira") or not configstore.on(cfg, "mcp.jira.cards"):
        return None, "Enable Jira and ticket cards in Settings."
    pol = profile.Policy(cfg)
    source = jiraserver.resolve(cfg)
    instance = source.get("instance")
    ids = sorted({a["id"] for a in pol.accounts("jira") if a.get("id") and
                  (not instance or not a.get("instance") or a["instance"] == instance)})
    if not ids:
        return None, "Confirm your Jira account in Profile."
    if source.get("status") != "resolved":
        return None, "Check your Jira connection in Settings."
    projects = sorted(set(pol.p["projects"]))
    if any(not re.fullmatch(r"[A-Z][A-Z0-9_]{0,19}", p) for p in projects):
        return None, "Check your Jira projects in Profile."
    return {"ids": ids, "projects": projects, "source": source["source"], "server": source["server"],
            "done": sorted(profile.progress_settings(cfg)["done_statuses"])}, ""


def _signature(binding):
    # Discard snapshots from earlier versions that combined multiple Jira accounts.
    return hashlib.sha256(json.dumps([mcpjobs.ACTIVE_FILTER, binding], sort_keys=True).encode()).hexdigest()


def view(cfg, now):
    binding, reason = scope(cfg)
    empty = {"current": [], "count": 0}
    if not binding:
        return dict(empty, state="setup", message=reason)
    rec = common.read_json(path(), {}) or {}
    if not isinstance(rec, dict) or rec.get("binding") != _signature(binding):
        return dict(empty, state="due")
    if rec.get("failed"):
        return dict(empty, state="failed", message="Jira assignments could not be verified.")
    at = common.parse_ts(rec.get("at"))
    age = (now - at).total_seconds() if at else TTL
    if not 0 <= age < TTL:
        return dict(empty, state="due")
    if not isinstance(rec.get("rows"), list):
        return dict(empty, state="due")
    from .api import read_json_cached
    pol = profile.Policy(cfg)
    rows = []
    for item in rec["rows"]:
        if not isinstance(item, dict) or not store.TICKET_RX.fullmatch(str(item.get("key") or "")):
            return dict(empty, state="due")
        key = item["key"]
        tk = read_json_cached(store.ticket_path(key), {}) or {}
        # A newer local Jira read can invalidate a previously good assignment.
        own = tk.get("ownership") or {}
        checked = common.parse_ts(own.get("checked_at"))
        if checked and checked > at and pol.ownership_of(tk)[0] != "you":
            return dict(empty, state="due")
        # A card or completion can arrive before the ticket's ownership record, or
        # for an assignment that has never had a local ticket at all.
        card = mcpjobs.card_completion(read_json_cached(common.hp("data", "jira", key + ".json"), {}))
        observed = common.parse_ts(card["at"])
        if observed and observed > at:
            if card["status"] and card["status"] != item["status"]:
                return dict(empty, state="due")
            if card["assignee_read"] and not mcpjobs.active_assignee(card["assignee"], binding):
                return dict(empty, state="due")
        rows.append({"key": key, "title": item["title"], "status": item["status"],
                     "linked": bool(tk) and pol.ticket_state(key, tk)[0] == "assigned"})
    return dict(current=rows, count=len(rows), state="ready", checked_at=rec["at"],
                expires_in=TTL-age, partial=rec["partial"])


def refresh(agent, force):
    from .. import jiraworklog
    cfg = agent.cfg
    binding, reason = scope(cfg)
    if not binding:
        return {"ok": False, "skipped": reason}
    if not force and view(cfg, common.now())["state"] == "ready":
        return {"ok": True}
    if jiraworklog._over_budget(agent):
        return {"ok": False, "skipped": jiraworklog._BUDGET}
    try:
        rows, partial = mcpjobs.jira_active(cfg, agent.health, binding)
    except mcpjobs.JobError:
        rows = None
    if not jiraworklog._held(agent.lock) or scope(common.load_config())[0] != binding:
        return {"ok": False, "skipped": "The agent or Jira settings changed. Refresh again."}
    if rows is None:
        common.write_json(path(), {"binding": _signature(binding), "failed": True})
        return {"ok": False, "skipped": "Jira assignments could not be verified."}
    common.write_json(path(), {"binding": _signature(binding), "at": common.now_iso(), "rows": rows, "partial": partial})
    return {"ok": True}
