"""A personal ticket network projected from saved Jira completions and ticket evidence."""
from collections import defaultdict
from itertools import combinations
import os
import re

from .. import common, companionplanning, profile, progress, relevance, store, supersede
from . import api


def _completion_days(cfg, policy, records):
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
    return days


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
    days = _completion_days(cfg, policy, visible)
    pairs, signals = defaultdict(set), defaultdict(set)
    for key in sorted(days):
        tk = visible[key]
        result["nodes"].append({"key": key, "day": days[key], "title": store.display_title(tk) or tk.get("title_hint") or "",
                                "summary": str(tk.get("tldr") or "")[:500], "notes": _findings(tk)})
        for signal in _signals(tk):
            signals[signal].add(key)
        card = api.read_json_cached(common.hp("data", "jira", key + ".json"))
        if not isinstance(card, dict) or card.get("error"):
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
    return result
