"""A personal ticket network: every visible ticket in your worklog, whatever its Jira status, and its connections.

A node is a ticket record in your personal projection (dashboard.api.scope_index: visible, not a parent kept only as
context); "outside" tickets are never on it, and the tracking start does not hide older ones. Each node carries:
  minutes   recorded session minutes across the whole ticket timeline, as in the Tickets list;
  status    the current Jira status name: the newest of the cached card's read (mcpjobs.card_completion) and the
            saved evening Jira history's last status move; "" when neither knows one;
  stage     stage_of(status): done | in_release | in_progress | not_started | unknown (labels only: the configured
            done statuses decide "done"; progress counts do not change);
  day       where the map dates it, with day_kind and source:
              "completed"      a done ticket: the last move into a done status in the evening history, else in the
                               completions job's changelog, else the resolution date (else the status category change);
              "reached status" another stage: the newest status move, when it is into the current status (the
                               completions job's changelog, else the evening history);
              "last worked"    otherwise the last day of your recorded work on it (its timeline, its last active
                               day, its notes), else its first; "" when nothing is dated;
            source is "evening history", "Jira card" or "worklog" (the last-worked fallback);
  basis     why it is yours, when a contribution is found (at completion for a done ticket, up to today otherwise):
              "included"          you included it in your profile;
              "assigned at Done"  (done) assigned to your confirmed Jira account when completed (recorded ownership
                                  history, Jira's assignee changelog, or, with neither covering that time, the card's
                                  current assignee);
              "assigned now"      (not done) assigned to your confirmed Jira account now, by the same rule;
              "was assigned"      assigned to you at some earlier time (the same two histories);
              "your work"         your own work is recorded on it (progress.own_work): commits authored by a confirmed
                                  email on the ticket or a ticket branch, time you logged in Jira, or at least
                                  progress.contribution_minutes of your session time on it (up to the completion day
                                  for a done ticket);
              "in your worklog"   none of those: it is in your worklog, which is what you covered."""
from collections import defaultdict
from itertools import combinations
import hashlib
import math
import os
import re

from .. import common, companionplanning, profile, progress, relevance, store, supersede
from . import api

BASIS = ("assigned at Done", "assigned now", "was assigned", "your work", "included", "in your worklog")
STAGES = ("done", "in_release", "in_progress", "not_started", "unknown")
DAY_KINDS = ("completed", "reached status", "last worked")
PAIR_LIMIT = 8  # Larger sets of tickets share one resource node instead of pairwise links.

# stage_of's status-name rules, checked in this order (lower-cased name, word boundaries). Generic workflow words only.
_NOT_STARTED_FIRST = re.compile(r"\bready for (development|dev)\b|\bselected for development\b")
_RELEASE = re.compile(r"releas|\buat\b|\bqa\b|\btest|deploy|review|\bstaging\b|\bmerged?\b|"
                      r"\b(development|dev|code) complete|\bready for\b")
_IN_PROGRESS = re.compile(r"\bin (development|progress)\b|progress|scoping|refine|\bhold\b|block|analys|implement|"
                          r"\bdoing\b|reopen")
_NOT_STARTED = re.compile(r"\bto ?do\b|\bdraft\b|\bbacklog\b|^(open|new)$")


def stage_of(status, done_statuses, category=""):
    """The map's stage of a Jira status name -> one of STAGES. Conservative, in this order:
      unknown      no status;
      done         a configured done status (progress.done_statuses);
      not_started  "ready for development", "selected for development";
      in_release   finished on the developer's side but not closed: "release", "UAT", "QA", "test", "deploy",
                   "review", "staging", "merged", "development/dev/code complete", "ready for ..." (a workflow may
                   file these under Jira's done category, so the name decides first);
      in_progress  "in development", "in progress", "scoping", "refined", "hold", "blocked", "analysis", ...;
      not_started  "to do", "draft", "backlog", exactly "open" or "new";
    then Jira's status category, when the card carries it for this status (done -> done, to do / new -> not_started),
    and in_progress for any other name."""
    name = " ".join(str(status or "").strip().lower().split())
    if not name:
        return "unknown"
    if name in done_statuses:
        return "done"
    for rule, stage in ((_NOT_STARTED_FIRST, "not_started"), (_RELEASE, "in_release"), (_IN_PROGRESS, "in_progress"),
                        (_NOT_STARTED, "not_started")):
        if rule.search(name):
            return stage
    cat = " ".join(str(category or "").strip().lower().split())
    if cat == "done":
        return "done"
    if cat in ("to do", "new"):
        return "not_started"
    return "in_progress"


def _category(card, status):
    """Jira's status category on the cached card's issue, when that issue's status is `status`; else ""."""
    from .. import mcpjobs, release
    iss = mcpjobs.unwrap((card or {}).get("raw"))
    st = mcpjobs.field_value(release._getter(iss)[0]("status")) if isinstance(iss, dict) else None
    if not isinstance(st, dict) or not _same(st.get("name"), status):
        return ""
    cat = st.get("category") if st.get("category") is not None else st.get("statusCategory")
    if isinstance(cat, dict):
        cat = cat.get("name") or {"done": "Done", "new": "To Do", "indeterminate": "In Progress"}.get(cat.get("key"))
    return str(cat or "")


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


def _basis(cfg, policy, key, tk, when, day, card, view, logged, min_minutes, done=True):
    """Why a ticket completed at `when` (profile day `day`) is yours on the map -> (basis, evidence, None), or
    (None, [], gap) with gap "unknown" (no assignee read yet and no other contribution) or "none". A ticket not done
    (`done` False) is asked the same as of now: `when` is now and `day` today, and "assigned now" replaces
    "assigned at Done"."""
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
        return ("assigned at Done" if done else "assigned now"), [], None
    if progress.was_assigned(policy, key, tk, when, changes or ()):
        return "was assigned", [], None
    work = progress.own_work(policy, tk, day, _jira_minutes(policy, card, logged, day, cfg), min_minutes)
    if work:
        return "your work", work, None
    return None, [], ("unknown" if unknown else "none")


def _newest(moves):
    """The newest dated status move of [{"at", "to"}], or None."""
    moves = [m for m in moves or [] if isinstance(m, dict) and common.parse_ts(m.get("at"))]
    return max(moves, key=lambda m: common.parse_ts(m["at"])) if moves else None


def _same(a, b):
    return " ".join(str(a or "").lower().split()) == " ".join(str(b or "").lower().split())


def _reached(moves, status):
    """When a ticket entered `status`: the newest status move, when it is into that status; else None."""
    last = _newest(moves)
    return last["at"] if last and status and _same(last.get("to"), status) else None


def _last_worked(tk):
    """The last day of your recorded work on a ticket record (its timeline, its last active day, its current dated
    notes), else its first day; "" when nothing is dated."""
    day = re.compile(r"\d{4}-\d{2}-\d{2}")
    days = [str(d)[:10] for d, v in (tk.get("timeline") or {}).items() if isinstance(v, dict)]
    days.append(str(tk.get("last") or "")[:10])
    days += [str(r.get("date") or "")[:10] for r in (tk.get("items") or {}).values()
             if isinstance(r, dict) and supersede.is_current(r)]
    days = [d for d in days if day.fullmatch(d)]
    if days:
        return max(days)
    first = str(tk.get("first") or "")[:10]
    return first if day.fullmatch(first) else ""


def _current_status(f, evening):
    """The current Jira status name: the newer of the cached card's newest read (mcpjobs.card_completion: the
    completions job's block or the card's issue, else the card's own summary) and the last status move in the saved
    evening history; a card read without a time counts as the older one. "" when neither knows one."""
    status = str((f or {}).get("status") or "").strip()
    at = common.parse_ts((f or {}).get("at"))
    last = _newest(evening)
    if last and str(last.get("to") or "").strip() and (not status or at is None or common.parse_ts(last["at"]) > at):
        return str(last["to"]).strip()
    return status


def _card_done(cfg, policy, key, tk, card, f, statuses, why, logged, min_minutes):
    """A done card's completion -> (day, basis, evidence) (basis None when no contribution of yours is found), or None
    when the card carries no completion time. Counts in `why` what may still change either: a card waiting to be read
    again for its date, assignee or assignee history, a card Jira gave no date, or no contribution found."""
    from .. import kbjobs
    when = _done_at(card, statuses) or f["resolutiondate"] or f["statuscategorychangedate"]
    day = profile.day_of(when, cfg) if isinstance(when, str) and when else None
    if not day:
        if f["date_read"]:
            why["jira_no_date"] += 1
            return None
        why["waiting"] += 1  # read again for both fields at once (kbjobs.card_needs, mcpjobs.jira_completions)
        why["no_date"] += 1
        why["no_assignee"] += 1 if not f["assignee_read"] and policy.jira_account() else 0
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
    return day, None, []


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


def _empty_reason(why, records=0):
    """Why the map is empty (no visible ticket in your worklog), as facts and a sentence (never a blank page)."""
    files, last_history, last_any = _evening_state()
    failure = _last_failure()
    lines = ["No ticket in your worklog yet." if not records else
             "None of the %d ticket record%s carries your own work (only tickets of yours are shown)." % (
                 records, "" if records == 1 else "s")]
    lines.append("Evening Jira history was last saved for %s." % last_history if last_history else
                 "No evening Jira history has been saved yet.")
    if failure:
        lines.append("The evening Jira job last failed (%s): %s" % (failure["at"][:16].replace("T", " "),
                                                                    failure["error"]))
    return {"text": " ".join(lines), "ticket_records": records, "done_cards": why["done"],
            "waiting_for_reread": why["waiting"], "waiting_for_date": why["no_date"],
            "waiting_for_assignee": why["no_assignee"], "waiting_for_history": why["no_history"],
            "no_date_in_jira": why["jira_no_date"], "not_yours": why["not_yours"], "outside_window": why["outside"],
            "evening_files": files, "last_history_day": last_history, "last_evening_day": last_any,
            "evening_failure": failure}


def _evening(records):
    """From the saved evening files: ({key: [{"at", "to"}]} status moves, from files that read status history, and
    {key: [(started, minutes)]} your Jira worklogs), for the given records."""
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
            key = str(change.get("ticket") or "").upper() if isinstance(change, dict) else ""
            if key in records and common.parse_ts(change.get("time")):
                moves[key].append({"at": change.get("time"), "to": str(change.get("to") or "").strip()})
    return moves, logged


def _place(cfg, policy, key, tk, evening, logged, statuses, min_minutes, why):
    """One node's placement -> {"status", "stage", "day", "day_kind", "source", "basis", "evidence"} (see the module
    docstring)."""
    from .. import mcpjobs
    card = _card(key)
    f = mcpjobs.card_completion(card) if card is not None else None
    status = _current_status(f, evening)
    stage = stage_of(status, statuses, _category(card, status))
    placed = None  # (day, day_kind, source, basis, evidence)
    if stage == "done":
        why["done"] += 1
        done_moves = sorted({(profile.day_of(m["at"], cfg), m["at"]) for m in evening
                             if m["to"].lower() in statuses and profile.day_of(m["at"], cfg)}, reverse=True)
        for day, when in done_moves:  # the latest completion that shows a contribution of yours
            basis, evidence, _ = _basis(cfg, policy, key, tk, when, day, card, None, logged, min_minutes)
            if basis:
                placed = (day, "completed", "evening history", basis, evidence)
                break
        got = _card_done(cfg, policy, key, tk, card, f, statuses, why, logged, min_minutes) \
            if placed is None and card is not None else None
        if got and got[1]:
            placed = (got[0], "completed", "Jira card", got[1], got[2])
        elif placed is None and done_moves:  # dated, but no contribution found at any completion
            placed = (done_moves[0][0], "completed", "evening history", None, [])
        elif got:
            placed = (got[0], "completed", "Jira card", None, [])
    else:
        basis, evidence, gap = _basis(cfg, policy, key, tk, common.now_iso(), profile.today(cfg), card, f, logged,
                                      min_minutes, done=False)
        if gap == "unknown":
            why["pending_assignee"] += 1
        for moves, source in ((_comp(card).get("status_history"), "Jira card"), (evening, "evening history")):
            when = _reached(moves, status)
            if when and profile.day_of(when, cfg):
                placed = (profile.day_of(when, cfg), "reached status", source, basis, evidence)
                break
        placed = placed or (None, None, None, basis, evidence)
    day, kind, source, basis, evidence = placed or (None, None, None, None, [])
    if not day:
        day, kind, source = _last_worked(tk), "last worked", "worklog"
    if not basis:
        basis, evidence = "in your worklog", []
    return {"status": status, "stage": stage, "day": day, "day_kind": kind, "source": source, "basis": basis,
            "evidence": list(evidence or [])}


def _placements(cfg, policy, records, why=None):
    """{key: placement} for every given record (see _place); `why` collects what may still change a basis."""
    ps = profile.progress_settings(cfg)
    statuses, min_minutes = set(ps["done_statuses"]), ps["contribution_minutes"]
    moves, logged = _evening(records)
    why = why if why is not None else {}
    for k in ("done", "waiting", "no_date", "jira_no_date", "no_assignee", "no_history", "not_yours", "outside",
              "pending_assignee"):
        why.setdefault(k, 0)
    why["min_minutes"] = min_minutes
    return {key: _place(cfg, policy, key, records[key], moves.get(key) or [], logged.get(key), statuses, min_minutes,
                        why) for key in sorted(records)}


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


def _counts(nodes, why):
    """Per-stage, per-basis and per-day-kind counts, and what may still add an ownership label: cards waiting to be read
    again (for a done card's date, an assignee, a done card's assignee history), done cards Jira gave no date, and done
    tickets with no contribution of yours found (shown as "in your worklog")."""
    out = {"total": len(nodes), "stages": {s: 0 for s in STAGES}, "basis": {b: 0 for b in BASIS},
           "day_kinds": {k: 0 for k in DAY_KINDS}}
    for n in nodes:
        out["stages"][n["stage"]] = out["stages"].get(n["stage"], 0) + 1
        out["basis"][n["basis"]] = out["basis"].get(n["basis"], 0) + 1
        out["day_kinds"][n["day_kind"]] = out["day_kinds"].get(n["day_kind"], 0) + 1
    # done cards that may still gain an ownership label (or a completion day) once read again, and the ones that won't
    out.update(waiting_for_reread=why["waiting"] + why["pending_assignee"], waiting_for_date=why["no_date"],
               waiting_for_assignee=why["no_assignee"] + why["pending_assignee"],
               waiting_for_history=why["no_history"], no_date_in_jira=why["jira_no_date"],
               no_contribution=why["not_yours"])
    return out


def _visible_records(cfg, records):
    scope = api.scope_index(cfg, records)
    return {k: r for k, r in records.items() if scope[k]["visible"] and scope[k]["basis"] != "context"}


def history(cfg):
    """Summarise scoped ticket time without constructing graph links or returning ticket bodies."""
    visible = _visible_records(cfg, api._ticket_records())
    placements = _placements(cfg, profile.Policy(cfg), visible)
    days, months, completed = set(), defaultdict(int), []
    total = 0
    for key, row in placements.items():
        tk = visible[key]
        duration = api._ticket_minutes(tk)
        total += duration
        for date, entry in (tk.get("timeline") or {}).items():
            if isinstance(entry, dict) and isinstance(entry.get("minutes"), int) and entry["minutes"] > 0:
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(date)):
                    days.add(date)
        # Neither a last-worked fallback nor a ticket without contribution evidence is a completion.
        if row["day_kind"] == "completed" and row["basis"] != "in your worklog":
            months[row["day"][:7]] += 1
            completed.append((row["day"], key, duration))
    completed.sort(reverse=True)
    return {"minutes": total, "days": len(days), "first": min(days, default=""),
            "tickets": len(visible), "completed": len(completed), "months": dict(months),
            "recent": [{"day": d, "key": k, "minutes": n, "title": store.display_title(visible[k])}
                       for d, k, n in completed[:3]]}


def ticket_map(cfg):
    """Visible tickets, pairwise edges and groups of tickets sharing a common endpoint or table.

    Only tickets contribute to counts. A group's key identifies the exact resource across filters and refreshes
    without putting the service, path or database name in the address.
    """
    policy = profile.Policy(cfg)
    result = {"nodes": [], "edges": [], "groups": [], "account": bool(policy.jira_account())}
    records = api._ticket_records()
    visible = _visible_records(cfg, records)
    why = {}
    placed = _placements(cfg, policy, visible, why)
    pairs, signals = defaultdict(set), defaultdict(list)
    for key in sorted(placed):
        tk = visible[key]
        result["nodes"].append(dict({"key": key, "title": store.display_title(tk) or tk.get("title_hint") or "",
                                     "minutes": api._ticket_minutes(tk),
                                     "summary": str(tk.get("tldr") or "")[:500], "notes": _findings(tk)},
                                    **placed[key]))
        # Visit each signal once per ticket. The outer loop already gives us sorted, distinct member keys.
        for signal in set(_signals(tk)):
            signals[signal].append(key)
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
                if other not in placed or other == key:
                    continue
                a, b = sorted((key, other))
                # Express both copies of a directional Jira link in the same direction.
                label_key = direction if key == a else {"inward": "outward", "outward": "inward"}[direction]
                label = (link.get("type") or {}).get(label_key) or "is linked to"
                pairs[a, b].add(("Jira link", "%s %s %s" % (a, label, b)))
    for signal, keys in signals.items():
        if len(keys) > PAIR_LIMIT:
            kind, text = signal
            group_key = hashlib.sha256((kind + "\0" + text).encode()).hexdigest()[:16]
            result["groups"].append({"key": group_key, "kind": kind, "text": text, "tickets": keys})
        elif len(keys) >= 2:
            for pair in combinations(keys, 2):
                pairs[pair].add(signal)
    result["groups"].sort(key=lambda g: (g["kind"], g["text"]))
    result["edges"] = [{"a": a, "b": b, "reasons": [{"kind": k, "text": t} for k, t in sorted(reasons)]}
                       for (a, b), reasons in sorted(pairs.items())]
    result["counts"] = _counts(result["nodes"], why)
    if not result["account"]:
        result["hint"] = "Confirm your Jira account in Profile to add ownership labels (assigned to you at Done, " \
                         "assigned now, was assigned)."
    if not result["nodes"]:
        result["empty"] = _empty_reason(why, len(records))
    return result
