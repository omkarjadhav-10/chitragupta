"""A personal ticket network projected from saved Jira completions and ticket evidence.

A completion comes from the saved evening Jira status history first ("evening history"); a visible ticket whose cached
Jira card is in a done status, with a resolution date in the tracked window, counts too ("Jira card") when it was yours
then, or, with no ownership recorded before that date, when the card's assignee is your confirmed Jira account."""
from collections import defaultdict
from itertools import combinations
import os
import re

from .. import common, companionplanning, profile, progress, relevance, store, supersede
from . import api


def _card(key):
    card = api.read_json_cached(common.hp("data", "jira", key + ".json"))
    return card if isinstance(card, dict) and not card.get("error") else None


def _card_completion(cfg, policy, key, tk, card, statuses, start, today, why):
    """The completion day when the cached card shows a completion of yours inside start..today; else None, counting
    in `why` the gap that keeps a done card off the map (waiting for a re-read, outside the window, not yours)."""
    from .. import mcpjobs
    if card is None:
        return None
    f = mcpjobs.card_completion(card)  # the newest read: the completions job's block, else the card's issue
    if f["status"].lower() not in statuses:
        return None
    when = f["resolutiondate"] or f["statuscategorychangedate"]
    no_owner = not f["assignee_read"]
    if not isinstance(when, str) or not when:
        if f["date_read"]:
            why["jira_no_date"] += 1
            return None
        why["waiting"] += 1  # read again for both fields at once (kbjobs.card_needs, mcpjobs.jira_completions)
        why["no_date"] += 1
        why["no_assignee"] += 1 if no_owner and policy.jira_account() else 0
        return None
    day = profile.day_of(when, cfg)
    if not day or not (start <= day <= today):
        why["outside"] += 1
        return None
    mine = progress.ticket_owned_at(policy, key, tk, when)
    if mine is None:  # nothing recorded before the completion: the card's current assignee decides
        if no_owner:
            why["waiting"] += 1
            why["no_assignee"] += 1
            return None
        mine = policy.person_mine(f["assignee"]) is True
    if not mine:
        why["not_yours"] += 1
        return None
    return day


def _evening_state():
    """(files with status history, the last day one was saved, the last day of any evening file)."""
    folder = common.hp("data", "jira", "_evening")
    names = sorted(n for n in api._listdir(folder) if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", n))
    with_history = [n for n in names if (api.read_json_cached(os.path.join(folder, n)) or {}).get("changelogs") is not None]
    return len(with_history), (with_history[-1][:10] if with_history else None), (names[-1][:10] if names else None)


def _last_failure():
    """The evening Jira job's last failure, from health (jira_worklog.jira_skipped or mcp.job_errors), when it is
    newer than its last success; else None. -> {"at", "error"}"""
    h = api.read_json_cached(common.wl("health.json"))
    h = h if isinstance(h, dict) else {}
    jw = h.get("jira_worklog") if isinstance(h.get("jira_worklog"), dict) else {}
    cands = []
    skipped = str(jw.get("jira_skipped") or "")
    if skipped:
        at, _, err = skipped.partition(" ")
        cands.append({"at": at, "error": err})
    je = ((h.get("mcp") or {}).get("job_errors") or {}).get("jira-evening") if isinstance(h.get("mcp"), dict) else None
    if isinstance(je, dict) and je.get("error"):
        cands.append({"at": str(je.get("at") or ""), "error": str(je["error"])})
    if not cands:
        return None
    last = max(cands, key=lambda c: c["at"])
    ok = str(jw.get("jira_facts") or "")
    return None if ok and ok >= last["at"] else {"at": last["at"], "error": last["error"][:300]}


def _empty_reason(why):
    """Why the map is empty, as facts and one sentence per gap (never a blank page)."""
    files, last_history, last_any = _evening_state()
    failure = _last_failure()
    waiting = why["waiting"]
    lines = []
    if waiting:
        lines.append("Waiting for %d done Jira card%s to be read again for %s." % (
            waiting, "" if waiting == 1 else "s", "their assignee and resolution date" if why["no_date"] and
            why["no_assignee"] else ("their resolution date" if why["no_date"] else "their assignee")))
    if why["jira_no_date"]:
        lines.append("%d done card%s carry no resolution date in Jira." % (why["jira_no_date"],
                                                                          "" if why["jira_no_date"] == 1 else "s"))
    if why["not_yours"]:
        lines.append("%d done ticket%s were not assigned to your Jira account when completed." % (
            why["not_yours"], "" if why["not_yours"] == 1 else "s"))
    if why["outside"]:
        lines.append("%d done ticket%s were completed before your tracking start." % (
            why["outside"], "" if why["outside"] == 1 else "s"))
    if last_history:
        lines.append("Evening Jira history was last saved for %s." % last_history)
    else:
        lines.append("No evening Jira history has been saved yet.")
    if failure:
        lines.append("The evening Jira job last failed (%s): %s" % (failure["at"][:16].replace("T", " "),
                                                                    failure["error"]))
    return {"text": " ".join(lines), "done_cards": why["done"], "waiting_for_reread": waiting,
            "waiting_for_date": why["no_date"], "waiting_for_assignee": why["no_assignee"],
            "no_date_in_jira": why["jira_no_date"], "not_yours": why["not_yours"], "outside_window": why["outside"],
            "evening_files": files, "last_history_day": last_history, "last_evening_day": last_any,
            "evening_failure": failure}


def _completion_days(cfg, policy, records, why=None):
    """{key: (day, source)}: evening history first, the cached card where history has none."""
    today = profile.today(cfg)
    start = profile.tracking_start(cfg) or ""
    statuses = set(profile.progress_settings(cfg)["done_statuses"])
    days = {}
    folder = common.hp("data", "jira", "_evening")
    for name in api._listdir(folder):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", name):
            continue
        saved = api.read_json_cached(os.path.join(folder, name))
        if not isinstance(saved, dict) or saved.get("changelogs") is None:
            continue
        facts = saved.get("facts") or {}
        changes = facts.get("status_history")
        for change in (changes if changes is not None else facts.get("status_changes")) or []:
            key = str(change.get("ticket") or "").upper()
            if key not in records or str(change.get("to") or "").strip().lower() not in statuses:
                continue
            when = change.get("time")
            day = profile.day_of(when, cfg)
            if day and start <= day <= today and day >= days.get(key, ""):
                if progress.ticket_owned_at(policy, key, records[key], when):
                    days[key] = day
    out = {k: (d, "evening history") for k, d in days.items()}
    why = why if why is not None else {}
    for k in ("done", "waiting", "no_date", "jira_no_date", "no_assignee", "not_yours", "outside"):
        why.setdefault(k, 0)
    from .. import kbjobs
    for key in sorted(records):
        card = _card(key)
        if card is not None and kbjobs.card_status(card).lower() in statuses:
            why["done"] += 1
        if key in out:
            continue
        day = _card_completion(cfg, policy, key, records[key], card, statuses, start, today, why)
        if day:
            out[key] = (day, "Jira card")
    return out


def _findings(tk):
    """One recent, current note of each kind. A repro note is not proof of a test pass."""
    out = {}
    rows = [r for r in (tk.get("items") or {}).values() if supersede.is_current(r)]
    for row in sorted(rows, key=lambda r: (r.get("date") or "", r.get("time") or ""), reverse=True):
        kind = row.get("kind")
        value = row.get("title") or row.get("detail")
        if kind in ("root_cause", "fix", "repro_test") and value:
            out.setdefault(kind, str(value)[:320])
    return out


def _signals(tk):
    for kind in ("apis", "tables"):
        for row in (tk.get(kind) or {}).values():
            if not relevance.eligible(row) or row.get("relevance", "core") not in ("core", "supporting"):
                continue
            if kind == "apis":
                host = str(row.get("host_or_service") or row.get("host") or "").strip().lower()
                path = str(row.get("path") or "")
                method = str(row.get("method") or "").upper()
                if host and method and method != "ANY" and path.startswith("/") and "?" not in path:
                    yield "Shared endpoint", "%s %s %s" % (host, method, path)
            else:
                name = str(row.get("name") or "").strip().lower()
                db = str(row.get("db") or "").strip().lower()
                if name and db:
                    yield "Shared table", "%s / %s" % (db, name)


def ticket_map(cfg):
    policy = profile.Policy(cfg)
    result = {"nodes": [], "edges": [], "account": bool(policy.jira_account())}
    if not result["account"]:
        return result
    records = api._ticket_records()
    scope = api.scope_index(cfg, records)
    visible = {k: r for k, r in records.items() if scope[k]["visible"] and scope[k]["basis"] != "context"}
    why = {}
    found = _completion_days(cfg, policy, visible, why)
    days = {k: d for k, (d, _) in found.items()}
    pairs, signals = defaultdict(set), defaultdict(set)
    for key in sorted(days):
        tk = visible[key]
        result["nodes"].append({"key": key, "day": days[key], "title": store.display_title(tk) or tk.get("title_hint") or "",
                                "summary": str(tk.get("tldr") or "")[:500], "notes": _findings(tk),
                                "source": found[key][1]})
        for signal in _signals(tk):
            signals[signal].add(key)
        card = _card(key)
        if card is None:
            continue
        issue = companionplanning._issue(card)
        fields = issue.get("fields") or issue
        for link in fields.get("issuelinks") or []:
            if not isinstance(link, dict):
                continue
            for direction in ("inward", "outward"):
                other = (link.get(direction + "Issue") or {}).get("key")
                if other not in days or other == key:
                    continue
                a, b = sorted((key, other))
                # Express both copies of a directional Jira link in the same direction.
                label_key = direction if key == a else {"inward": "outward", "outward": "inward"}[direction]
                label = (link.get("type") or {}).get(label_key) or "is linked to"
                pairs[a, b].add(("Jira link", "%s %s %s" % (a, label, b)))
    for signal, keys in signals.items():
        if 2 <= len(keys) <= 8:  # ubiquitous infrastructure would produce an all-to-all clique
            for pair in combinations(sorted(keys), 2):
                pairs[pair].add(signal)
    result["edges"] = [{"a": a, "b": b, "reasons": [{"kind": k, "text": t} for k, t in sorted(reasons)]}
                       for (a, b), reasons in sorted(pairs.items())]
    if not result["nodes"]:
        result["empty"] = _empty_reason(why)
    return result
