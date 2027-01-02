"""Group held activity and present a worklog. Eligibility decisions remain in worklogattr."""
from bisect import bisect_right

from . import common, timesheet as T
from .redact import redact


def _hhmm(t):
    return t.astimezone().strftime("%H:%M") if t else "?"


# What settles the time a row keeps out of Jira (its reason code): a later read (SETTLES), or a line or setting of
# yours (NEEDS_YOU). Any other code (and a held row) is kept out as decided.
SETTLES = ("jira_read", "jira_partial", "jira_missing", "history", "assignee",
           "pr_wait", "pr_stale", "pr_other_day", "pr_author", "pr_repo")
NEEDS_YOU = ("choose", "commit_conflict", "named", "not_yours_named", "not_moved", "pr_partial", "pr_link", "pr_day", "branch_unverified",
             "created", "blocked")


def pick_line(day, at, ticket, folder=None):
    """An `active:` line ready to paste into /cg:log: the work day, the time, the ticket and the worktree."""
    return "`active: %s %s %s%s`" % (day, _hhmm(at), ticket, " in %s" % folder if folder else "")


def _confirm_hint(t, at, day, folder=None, prev=None):
    back = " (and another for %s from when you went back to it)" % prev if prev else ""
    return "if you switched to %s, add %s with /cg:log%s" % (t, pick_line(day, at, t, folder), back)


# --------------------------------------------------------------------------- minutes

GROUPS = (("you", "Needs you"), ("settles", "Settles by itself"), ("kept", "Kept out"))


def _group_of(state, code):
    if state != "pending":
        return "kept"
    return "you" if code in NEEDS_YOU else "settles"


def _group_reason(code, rows, minutes):
    """(reason, hint) of rows kept out for one cause: one text without each interval's own time, and the line that
    settles it, ready to paste, at the earliest time."""
    first = rows[0]
    p = first.get("params") or {}
    day, folder, at = p.get("day"), p.get("folder"), first["start"]
    if code == "jira_read":
        return "waiting for a Jira read after the last one at %s" % p.get("last", "?"), None
    if code == "choose" and day:
        cands = list(dict.fromkeys(k for r in rows for k in (r.get("params") or {}).get("candidates") or []))
        hint = "add %s with /cg:log" % " or ".join(pick_line(day, p.get("pick_at") or at, k, folder) for k in cands[:3])
        what = "two picks at %s name different tickets" % p["twice"] if p.get("twice") else "choose the active ticket"
        return "%s: %s: %s" % (what, common.truncate(", ".join(cands), 120), hint), hint
    if code == "named" and day:
        hint = _confirm_hint(p.get("ticket"), at, day, folder, p.get("prev"))
        return "you named %s %s: %s" % (p.get("ticket"), "while %s was active" % p["prev"] if p.get("prev") else
                                        "with no active ticket selected", hint), hint
    if code in ("not_yours_named", "status_other") and day:
        end = max(r["end"] for r in rows)
        whole = abs((end - at).total_seconds() / 60 - minutes) < 1.5  # one stretch: the line can carry its start
        line = "`time: %s %s%s %s <what you did>`" % (day, (_hhmm(at) + " ") if whole else "", T.jira_dur(minutes),
                                                      p.get("cur") or (code == "status_other" and p.get("ticket")) or "<KEY>")
        if code == "status_other":
            hint = "to log it anyway, or for another ticket, add %s with /cg:log" % line
            return "%s: %s" % (first["reason"], hint), hint
        hint = "if it was for %s, add %s with /cg:log" % (p.get("cur") or "a ticket of yours", line)
        return "%s, and this work doesn't say it was for %s: %s" % (
            p.get("about") or "not your ticket", p.get("cur") or "your active ticket", hint), hint
    return first["reason"], p.get("hint")


def summarize(rows, idle_minutes):
    """Minutes per row (overlaps split evenly, each minute once: timesheet.union_minutes over every row, allocated or
    not) and the allocated blocks. Each block carries `alloc` (its allocated windows, so only evidence from them can
    describe it) and `inspected` ([(start, end, [tickets observed])] where it covered inspecting other work). Time
    kept out is grouped by cause (the rows' reason code and ticket, and the folder a pick would name), with its
    minutes summed and its earliest time. -> (blocks, not_in_jira [{"state", "ticket", "minutes", "reason", "code",
    "group" (you | settles | kept), "since" (HH:MM), "hint" (the line that settles it, ready to paste, or None)}])."""
    # Keep one share per pending identity, even for repeated timestamps and
    # overlapping point windows. A second copy must neither dilute allocated
    # time nor charge the same union twice to the held group.
    keyed, pending = [], {}
    for r in rows:
        if r["state"] == "allocated":
            k = r["ticket"]
        else:
            ident = (r.get("id"), r["state"], r.get("ticket"), r.get("code"), r.get("reason"))
            k = pending.setdefault(ident, "~%d" % len(pending))
        keyed.append((r["start"], r["end"], k))
    mins, segments = T.union_minutes(keyed, segments=True)
    blocks = [b for b in T.interval_blocks(keyed, idle_minutes, segments=segments) if not str(b["ticket"]).startswith("~")]
    by_ticket = {}
    for b in blocks:
        by_ticket.setdefault(b["ticket"], []).append(b)
    for r in rows:
        if r["state"] != "allocated":
            continue
        candidates = by_ticket.get(r["ticket"], ())
        i = bisect_right(candidates, r["start"], key=lambda b: b["start"]) - 1
        if i >= 0 and r["start"] <= candidates[i]["end"]:
            b = candidates[i]
            b.setdefault("alloc", []).append((r["start"], r["end"]))
            if r.get("inspected"):
                b.setdefault("inspected", []).append((r["start"], r["end"], list(r.get("inspect_of") or [])))
    groups = {}
    for r, (_, _, share) in zip(rows, keyed):
        if r["state"] == "allocated":
            continue
        code = r.get("code")
        folder = (r.get("params") or {}).get("folder") if code in NEEDS_YOU else None
        k = (r["state"], code or "", r.get("ticket") or "", folder or "", "" if code else r["reason"])
        g = groups.setdefault(k, {"rows": [], "minutes": 0.0})
        g["rows"].append(r)
        g["minutes"] += mins.pop(share, 0.0)
    out = []
    for (state, code, ticket, _f, _r), g in groups.items():
        if g["minutes"] < 1:
            continue
        g["rows"].sort(key=lambda r: (r["start"], r.get("id") or ""))
        m = int(g["minutes"] + 1e-6)
        reason, hint = _group_reason(code, g["rows"], m) if code else (g["rows"][0]["reason"], None)
        out.append({"state": state, "ticket": ticket or None, "minutes": m, "reason": reason, "code": code or None,
                    "group": _group_of(state, code), "since": _hhmm(g["rows"][0]["start"]), "hint": hint,
                    "_at": g["rows"][0]["start"]})
    rank = {g: n for n, (g, _) in enumerate(GROUPS)}
    out.sort(key=lambda h: (rank[h["group"]], h["_at"], h["ticket"] or "", h["code"] or ""))
    for h in out:
        del h["_at"]
    return blocks, out


def note_text(held):
    """The closing-note sentence for time kept out of Jira (local: the DM to yourself, the preview, the draft table):
    what needs you first, each with the line that settles it, then what settles by itself, then what is kept out."""
    parts, total = {}, 0
    for h in held or []:
        g = h.get("group") or _group_of(h.get("state"), h.get("code"))
        who = " on %s" % h["ticket"] if h.get("ticket") else ""
        since = " from %s" % h["since"] if h.get("since") else ""
        parts.setdefault(g, []).append("%s%s%s (%s)" % (T.jira_dur(h["minutes"]), who, since, h["reason"]))
        total += int(h.get("minutes") or 0)
    if not parts:
        return ""
    body = " ".join("%s: %s." % (label, "; ".join(parts[g])) for g, label in GROUPS if parts.get(g))
    return "Not in the Jira entries (%s): %s" % (T.jira_dur(total), body)


def _attr_row(r):
    """An attribution row as JSON-ready data (times as HH:MM and ISO)."""
    return {"start": r["start"].isoformat(timespec="seconds"), "end": r["end"].isoformat(timespec="seconds"),
            "from": common.hhmm(r["start"]), "to": common.hhmm(r["end"]), "kind": r.get("kind"),
            "observed": r.get("observed"), "ticket": r.get("ticket"), "state": r.get("state"),
            "reason": r.get("reason"), "context": r.get("ctx"), "branch": r.get("branch") or ""}


def preview_view(res, ts):
    """build()'s result as plain JSON-ready data for a preview: the exact text plus the per-entry fields, the Jira
    data's time ("Jira data as of HH:MM") and which descriptions are still condensed at 20:00. Per entry
    `description_masked` says the public pass changed its description (never a Jira comment then) and `start_known`
    whether its start is real (a measured `time:` line without a start shows day_start). `gross`: each ticket's measured plus manual minutes before your time already in Jira is taken off."""
    msg = res.get("kind") == "message"
    measured = bool(res.get("measured"))
    entries = []
    for e in res.get("entries") or []:
        m = int(e.get("minutes") or 0)
        desc = e.get("desc") or ""
        shown = redact(desc, mode="public") if msg else desc
        entries.append({"ticket": e.get("ticket"), "start": e.get("start_hhmm") or "", "minutes": m,
                        "duration": T.jira_dur(m), "description": shown, "description_masked": shown != desc,
                        "start_known": e.get("start") is not None or not measured,
                        "manual": bool(e.get("manual")), "pending_condense": bool(e.get("pending_condense")),
                        "needs_description": bool(e.get("needs_description"))})
    at = res.get("facts_at")
    return {"kind": res.get("kind"), "reason": res.get("reason"), "text": res.get("text") or "", "note": res.get("note") or "",
            "target": res.get("target"), "tracked": res.get("tracked") or {}, "day_kind": res.get("day_kind"),
            "entries": entries, "delivery": res.get("delivery") or "", "send_at": ts.get("send_at"),
            "facts": bool(res.get("facts")), "facts_at": at, "facts_source": res.get("facts_source"),
            "facts_as_of": ("Jira data as of %s" % common.hhmm(at)) if at else "",
            "pending_condense": bool(res.get("pending_condense")), "condensed": not res.get("pending_condense"),
            "measured": measured, "unassigned": res.get("unassigned") or 0,
            "attribution": res.get("attribution") or {"on": False},
            "rounding_seconds": res.get("rounding_seconds", 0), "manual_review": res.get("manual_review", []),
            "logged_minutes": res.get("logged_minutes") if res.get("facts") else None,
            "manual_windows": res.get("manual_windows") or [],
            "gross": {k: int(v) for k, v in (res.get("gross") or {}).items()} if measured else {}}
