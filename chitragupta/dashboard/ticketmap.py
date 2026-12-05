"""A personal ticket network projected from saved Jira completions and ticket evidence.

A completion comes from the saved evening Jira status history first ("evening history"); a visible ticket whose cached
Jira card is in a done status, completed in the tracked window, counts too ("Jira card"): its completion time is the
last move into a done status in the completions job's changelog, else the resolution date (else the status category
change). A completed ticket is on the map when you contributed to it; each node says why (`basis`):
  "included"          you included it in your profile;
  "assigned at Done"  assigned to your confirmed Jira account when completed (recorded ownership history, Jira's
                      assignee changelog, or, with neither covering that time, the card's current assignee);
  "was assigned"      assigned to you at some earlier time before completion (the same two histories);
  "your work"         your own work is recorded on it (progress.own_work): commits authored by a confirmed email on
                      the ticket or a ticket branch, time you logged in Jira up to the completion day, or at least
                      progress.contribution_minutes of your session time on it up to the completion day.
A ticket only viewed or mentioned in your sessions stays off."""
from collections import defaultdict
from itertools import combinations
import math
import os
import re

from .. import common, companionplanning, profile, progress, relevance, store, supersede
from . import api

BASIS = ("assigned at Done", "was assigned", "your work", "included")


def _card(key):
    card = api.read_json_cached(common.hp("data", "jira", key + ".json"))
    return card if isinstance(card, dict) and not card.get("error") else None


def _comp(card):
    """The completions job's block of a cached card ({} when there is none)."""
    comp = (card or {}).get("completion")
    return comp if isinstance(comp, dict) else {}


def _done_at(card, statuses):
    """The last move into a done status in the completions job's status changelog, when it is the newest status move
    there (the ticket is still done as far as that read knows); else None."""
    moves = [m for m in _comp(card).get("status_history") or [] if isinstance(m, dict) and common.parse_ts(m.get("at"))]
    if not moves:
        return None
    last = max(moves, key=lambda m: common.parse_ts(m["at"]))
    return last["at"] if str(last.get("to") or "").strip().lower() in statuses else None


def _jira_minutes(policy, card, logged, until_day, cfg):
    """Minutes you logged in Jira on a ticket on days up to `until_day`: the evening facts' worklogs of yours (`logged`:
    [(started, minutes)]) and your worklogs on the card's evening copy (author compared with your confirmed account)."""
    total, seen = 0, set()
    rows = [(started, minutes) for started, minutes in logged or []]
    ev = (card or {}).get("evening") if isinstance((card or {}).get("evening"), dict) else {}
    for w in ((ev.get("worklog") or {}).get("worklogs") or []) if isinstance(ev.get("worklog"), dict) else []:
        if isinstance(w, dict) and policy.person_mine(w.get("author")) is True:
            try:
                rows.append((w.get("started"), int(math.ceil(max(0, int(w.get("timeSpentSeconds") or 0)) / 60.0))))
            except (TypeError, ValueError):
                continue
    for started, minutes in rows:  # one worklog may be in several evening files and on the card: counted once
        at, day = common.parse_ts(started), profile.day_of(started, cfg)
        if at is None or at in seen or not day or day > until_day:
            continue
        seen.add(at)
        try:
            total += max(0, int(minutes or 0))
        except (TypeError, ValueError):
            continue
    return total


def _basis(cfg, policy, key, tk, when, day, card, view, logged, min_minutes):
    """Why a ticket completed at `when` (profile day `day`) is yours on the map -> (basis, evidence, None), or
    (None, [], gap) with gap "unknown" (no assignee read yet and no other contribution) or "none"."""
    if str(key).upper() in policy.p["include"]:
        return "included", [], None
    comp = _comp(card)
    changes = comp.get("assignee_history") if isinstance(comp.get("assignee_history"), list) else None
    mine = progress.ticket_owned_at(policy, key, tk, when)
    if mine is None and changes:
        mine = progress.assigned_at(policy, changes, when)
    unknown = False
    if mine is None and view is not None:  # nothing recorded for that time: the card's current assignee decides
        if view["assignee_read"]:
            mine = policy.person_mine(view["assignee"]) is True
        else:
            unknown = True
    if mine:
        return "assigned at Done", [], None
    if progress.was_assigned(policy, key, tk, when, changes or ()):
        return "was assigned", [], None
    work = progress.own_work(policy, tk, day, _jira_minutes(policy, card, logged, day, cfg), min_minutes)
    if work:
        return "your work", work, None
    return None, [], ("unknown" if unknown else "none")


def _card_completion(cfg, policy, key, tk, card, statuses, start, today, why, logged=(), min_minutes=30):
    """(day, basis, evidence) when the cached card shows a completion inside start..today that you contributed to;
    else None, counting in `why` the gap that keeps a done card off the map (waiting for a re-read, outside the window,
    no contribution found)."""
    from .. import kbjobs, mcpjobs
    if card is None:
        return None
    f = mcpjobs.card_completion(card)  # the newest read: the completions job's block, else the card's issue
    if f["status"].lower() not in statuses:
        return None
    when = _done_at(card, statuses) or f["resolutiondate"] or f["statuscategorychangedate"]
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
    basis, evidence, gap = _basis(cfg, policy, key, tk, when, day, card, f, logged, min_minutes)
    if basis:
        return day, basis, evidence
    if gap == "unknown":
        why["waiting"] += 1
        why["no_assignee"] += 1
    elif "assignee_history" in kbjobs.card_needs(card, cfg, policy, statuses):
        why["waiting"] += 1  # Jira's assignee history may still show it was yours (mcpjobs.jira_completions)
        why["no_history"] += 1
    else:
        why["not_yours"] += 1
    return None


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
        parts = [p for p, n in (("resolution date", why["no_date"]), ("assignee", why["no_assignee"]),
                                ("assignee history", why["no_history"])) if n]
        lines.append("Waiting for %d done Jira card%s to be read again for their %s." % (
            waiting, "" if waiting == 1 else "s", " and ".join(parts) if len(parts) < 3 else
            ", ".join(parts[:-1]) + " and " + parts[-1]))
    if why["jira_no_date"]:
        n = why["jira_no_date"]
        lines.append("%d done card%s no resolution date in Jira." % (n, " carries" if n == 1 else "s carry"))
    if why["not_yours"]:
        lines.append("%d done ticket%s show no contribution of yours: never assigned to your Jira account before "
                     "completion, with no commits, Jira worklogs or %d minutes of your session time on %s." % (
                         why["not_yours"], "" if why["not_yours"] == 1 else "s", why["min_minutes"],
                         "it" if why["not_yours"] == 1 else "them"))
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
            "waiting_for_history": why["no_history"],
            "no_date_in_jira": why["jira_no_date"], "not_yours": why["not_yours"], "outside_window": why["outside"],
            "evening_files": files, "last_history_day": last_history, "last_evening_day": last_any,
            "evening_failure": failure}


def _completion_days(cfg, policy, records, why=None):
    """{key: (day, source, basis, evidence)}: evening history first, the cached card where history has none (or
    where no completion in it shows a contribution of yours)."""
    today = profile.today(cfg)
    start = profile.tracking_start(cfg) or ""
    ps = profile.progress_settings(cfg)
    statuses, min_minutes = set(ps["done_statuses"]), ps["contribution_minutes"]
    moves, logged = defaultdict(list), defaultdict(list)
    folder = common.hp("data", "jira", "_evening")
    for name in api._listdir(folder):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", name):
            continue
        saved = api.read_json_cached(os.path.join(folder, name))
        if not isinstance(saved, dict):
            continue
        facts = saved.get("facts") or {}
        for w in facts.get("worklogs") or []:  # yours only (mcpjobs.evening_facts)
            key = str((w or {}).get("ticket") or "").upper() if isinstance(w, dict) else ""
            if key in records:
                logged[key].append((w.get("started"), w.get("minutes")))
        if saved.get("changelogs") is None:
            continue
        changes = facts.get("status_history")
        for change in (changes if changes is not None else facts.get("status_changes")) or []:
            key = str(change.get("ticket") or "").upper()
            if key not in records or str(change.get("to") or "").strip().lower() not in statuses:
                continue
            day = profile.day_of(change.get("time"), cfg)
            if day and start <= day <= today:
                moves[key].append((day, change.get("time")))
    out = {}
    for key, found in moves.items():
        card = _card(key)
        for day, when in sorted(found, reverse=True):  # the latest completion that shows a contribution of yours
            basis, evidence, _ = _basis(cfg, policy, key, records[key], when, day, card, None, logged.get(key),
                                        min_minutes)
            if basis:
                out[key] = (day, "evening history", basis, evidence)
                break
    why = why if why is not None else {}
    for k in ("done", "waiting", "no_date", "jira_no_date", "no_assignee", "no_history", "not_yours", "outside"):
        why.setdefault(k, 0)
    why["min_minutes"] = min_minutes
    from .. import kbjobs
    for key in sorted(records):
        card = _card(key)
        if card is not None and kbjobs.card_status(card).lower() in statuses:
            why["done"] += 1
        if key in out:
            continue
        got = _card_completion(cfg, policy, key, records[key], card, statuses, start, today, why, logged.get(key),
                               min_minutes)
        if got:
            out[key] = (got[0], "Jira card", got[1], got[2])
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
    days = {k: v[0] for k, v in found.items()}
    pairs, signals = defaultdict(set), defaultdict(set)
    for key in sorted(days):
        tk = visible[key]
        result["nodes"].append({"key": key, "day": days[key], "title": store.display_title(tk) or tk.get("title_hint") or "",
                                "summary": str(tk.get("tldr") or "")[:500], "notes": _findings(tk),
                                "source": found[key][1], "basis": found[key][2], "evidence": found[key][3]})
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
