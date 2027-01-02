"""Markdown rendering for the read-only MCP day and period tools."""
import os

from . import common


def _hm(minutes):
    return common.fmt_minutes(int(minutes or 0)) if minutes else "0m"


def _one(s, n=200):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def _cell(s, n=120):
    return _one(s, n).replace("|", "\\|")


def day_report(day, d, cfg, preview):
    L = ["# %s — %s tracked%s%s" % (day, _hm(d["total_minutes"]), " · " + d["day_kind"] if d.get("day_kind") else "",
                                    " · %d session(s)" % d["sessions"] if d.get("sessions") else "")]
    if d.get("summary"):
        L += ["", _one(d["summary"], 800)]
    if d["tickets"]:
        L += ["", "| Ticket | Title | Time | Did |", "|---|---|---|---|"]
        for r in d["tickets"]:
            L.append("| %s | %s | %s | %s |" % (r["key"], _cell(r["title"], 70), _hm(r["minutes"]), _cell("; ".join(x for x in r["did"] if x), 200)))
    for o in d["other"]:
        L.append("- other: %s · %s" % (_one(o["group"], 80), _hm(o["minutes"])))
    if d["commit_list"]:
        L += ["", "Commits:"] + ["- %s %s %s%s · %s" % (c["time"], c["repo"], c["short"], " [%s]" % c["ticket"] if c["ticket"] else "",
                                                        _one(c["subject"], 120)) for c in d["commit_list"][:40]]
    saved = d.get("worklog_saved")
    from . import worklogattr
    measured = worklogattr.measured(cfg)  # Jira-aware attribution (on or blocked): the entries come from the rules now
    if saved:
        L += ["", "## Jira worklog — %s%s" % (saved.get("status") or "saved", " at " + saved["sent_at"] if saved.get("sent_at") else "")]
        if saved.get("estimated"):
            L.append("(historical estimate padded to a target. Use the current draft below for ticket durations.)")
        elif measured:
            L.append("(the message as sent; the Jira entries are the attributed ones below)")
        for e in saved.get("entries") or []:
            L.append("- %s %s %s · %s" % (e["start"], e["ticket"], e["duration"], _one(e["description"], 160)))
        if saved.get("text"):
            L += ["", saved["text"].strip()]
    if measured or not saved or saved.get("estimated"):
        pv = preview(day, cfg)
        if measured:
            L += ["", "## Jira worklog — attributed now (what /cg:worklog drafts; take tickets and minutes from here)"]
        elif saved:
            L += ["", "## Jira worklog — current draft from recorded time"]
        else:
            L += ["", "## Jira worklog — not sent (preview: %s)" % (pv.get("kind") or "?")]
        for e in pv.get("entries") or []:
            L.append("- %s %s %s · %s" % (e["start"], e["ticket"], e["duration"], _one(e["description"], 160)))
        if pv.get("unassigned"):
            L.append("- Unassigned work inbox · " + _hm(pv["unassigned"]))
        for h in (pv.get("attribution") or {}).get("held") or [] if measured else []:
            L.append("- not in Jira: %s%s (%s: %s)" % (_hm(h.get("minutes") or 0), " " + h["ticket"] if h.get("ticket") else "",
                                                      h.get("state") or "held", _one(h.get("reason") or "", 200)))
        if pv.get("reason"):
            L.append(_one(pv["reason"], 300))
    p = common.hp("daily", day[:4], day[5:7], day + ".md")
    L.append("\nDaily file: %s" % (p if os.path.exists(p) else "(none yet)"))
    return "\n".join(L)


def period_report(per, frm, to, period, cal_rows, warnings, title):
    periods = sorted(per)
    keys = sorted({k for p in periods for k in per[p]}, key=lambda k: (k == "", k))
    rows = [(k, {p: per[p].get(k, 0) for p in periods}) for k in keys]
    rows.sort(key=lambda r: (r[0] == "", -sum(r[1].values()), r[0]))
    L = ["# Timesheet %s → %s (per %s, hours)" % (frm, to, period)]
    if not periods:
        L.append("No tracked time in this range.")
    else:
        L += ["", "| Ticket | Title | %s | Total |" % " | ".join(periods), "|---|---|%s---|" % ("---|" * len(periods))]
        for k, cells in rows:
            L.append("| %s | %s | %s | %.2f |" % (k or "(no ticket)", _cell(title(k), 50) if k else "Other work",
                                                " | ".join("%.2f" % (cells[p] / 60.0) if cells[p] else "" for p in periods),
                                                sum(cells.values()) / 60.0))
        L.append("| **Total** | | %s | %.2f |" % (" | ".join("%.2f" % (sum(per[p].values()) / 60.0) for p in periods),
                                                 sum(sum(per[p].values()) for p in periods) / 60.0))
    for d, info in warnings.items():
        L.append(d + (" Retained totals. Manual overlap unknown." if info["overlap_unknown"]
                      else " Overlapping manual entries need review."))
    cal = [c for c in cal_rows if frm <= c["date"] <= to]
    if cal:
        L += ["", "Calendar: " + ", ".join("%s %s%s" % (c["date"], c["kind"].replace("_", " "), " (%s)" % c["name"] if c["name"] else "")
                                           for c in sorted(cal, key=lambda c: c["date"]))]
    L.append("\nDay files: %s" % common.hp("data", "days", "<YYYY>", "<date>.json"))
    return "\n".join(L)
