"""Performance reviews from the personal activity ledgers and explicit, local impact notes.

All dates are inclusive profile days. Reuse Progress's day and ownership decisions. Never read
a private reflection, session transcript or worklog draft into a manager-facing report.
"""
import datetime as dt
import re
import secrets
from urllib.parse import urlsplit

from . import common, profile, progress, store
from .redact import redact
from .safety import paths

AREAS = ("Delivery", "Quality", "Ownership", "Collaboration", "Learning")
METRICS = {"tickets_completed": "Tickets completed", "prs_merged": "PRs merged",
           "prs_raised": "PRs raised", "commits": "Authored commits"}
MAX_DAYS = 366


def _date(value):
    if not isinstance(value, str) or not progress.DAY.fullmatch(value):
        raise ValueError("Use YYYY-MM-DD for each date.")
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise ValueError("Choose a valid calendar date.") from None


def _range(today, start, end, period):
    last = _date(end) if end else _date(today)
    if period not in ("quarter", "year", "month", "90", "365", "custom"):
        raise ValueError("Choose a month, quarter, year, 90 or 365 days, or a custom range.")
    if last.isoformat() > today:
        raise ValueError("The review cannot include future days.")
    if last.year < 2:
        raise ValueError("Choose a later date.")
    if start:
        first = _date(start)
    elif period == "custom":
        raise ValueError("Choose a start date.")
    elif period in ("90", "365"):
        first = last - dt.timedelta(days=int(period) - 1)
    else:
        month = {"year": 1, "quarter": 1 + 3 * ((last.month - 1) // 3), "month": last.month}[period]
        first = last.replace(month=month, day=1)
    if not 0 <= (last - first).days < MAX_DAYS:
        raise ValueError("Choose an end on or after the start, up to 366 days inclusive.")
    return first.isoformat(), last.isoformat()


def _cleaner(cfg):
    ids = profile.identity_strings(profile.load(cfg))

    def clean(value):
        text = str(value or "")
        for needle in ids:
            text = re.sub(re.escape(needle), "[private]", text, flags=re.I)
        text = redact(text, mode="public")
        return " ".join(text.split())
    return clean


# A new, independent local collection. No updates to legacy files, reflection text or ticket formats.
def _path(month):
    return common.hp("data", "pbc", month + ".json")


def _read(month):
    path = _path(month)
    data = common.read_json(path, {"v": 1, "items": {}}, strict=True)
    if (common.path_mark(path) or not isinstance(data, dict) or data.get("v") != 1
            or not isinstance(data.get("items"), dict)
            or not all(_valid_note(month, k, v) for k, v in data["items"].items())):
        raise ValueError("Cannot read the impact notes for %s. Check the local file." % month)
    return data


def _valid_note(month, key, row):
    if not isinstance(row, dict) or row.get("id") != key or row.get("area") not in AREAS:
        return False
    if not all(isinstance(row.get(k), str) for k in ("revision", "work", "impact", "reference")):
        return False
    try:
        return (_date(row.get("date")).isoformat()[:7] == month
                and all(re.fullmatch("[a-f0-9]{24}", s) for s in (key, row["revision"])))
    except ValueError:
        return False


class Conflict(ValueError):
    """Another page edited the same impact note."""


def change(body, cfg, now=None):
    """Explicit dashboard write only. Serialize editors and check the version the person reviewed."""
    day = _date(body.get("date")).isoformat()
    if day > profile.day_of(now or common.now(), cfg):
        raise ValueError("Choose today or an earlier day.")
    op = body.get("op")
    if op not in ("add", "edit", "remove"):
        raise ValueError("Choose add, edit or remove.")
    key = secrets.token_hex(12) if op == "add" else body.get("id")
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{24}", key):
        raise ValueError("Choose an impact note.")
    note = {"date": day, "id": key, "revision": secrets.token_hex(12)}
    if op != "remove":
        if body.get("area") not in AREAS:
            raise ValueError("Choose a contribution area.")
        note["area"] = body["area"]
        clean = _cleaner(cfg)
        for field, limit in (("work", 300), ("impact", 500), ("reference", 100)):
            text = body.get(field, "")
            if not isinstance(text, str) or len(text) > limit or any(ord(c) < 32 and c not in "\n\t" for c in text):
                raise ValueError("Use up to %d characters for %s." % (limit, field))
            note[field] = clean(text)
            if not note[field] and field != "reference":
                raise ValueError("Describe your contribution and its result.")
    with paths.file_lock(common.wl("pbc.lock"), timeout=2) as held:
        data = _read(day[:7])
        items = data["items"]
        if op != "add":
            old = items.get(key)
            if not old or old["date"] != day or old["revision"] != body.get("revision"):
                raise Conflict("This note changed. Refresh and check it before editing again.")
        if op == "remove":
            del items[key]
        else:
            items[key] = note
        if not held():
            raise Conflict("Could not save safely. Please retry.")
        common.write_json(_path(day[:7]), data)


def _notes(start, end, months, clean):
    rows = []
    for month in months:
        for row in _read(month)["items"].values():
            if start <= row["date"] <= end:
                rows.append({**{k: row[k] for k in ("date", "area", "id", "revision")},
                             **{k: clean(row[k]) for k in ("work", "impact", "reference")}})
    return sorted(rows, key=lambda n: (n["date"], n["area"], n["work"]), reverse=True)


def _totals(days):
    totals = {k: progress.sum_metric(days, (k, "value")) for k in METRICS}
    # A reopened ticket may move to Done more than once during the review.
    done = totals["tickets_completed"]
    if done["value"] is not None:
        done["value"] = len({t["key"] for day in days for t in day["evidence"]["tickets_completed"]})
    for k, total in totals.items():
        total["complete_days"] = sum(d[k]["status"] in progress.COMPLETE for d in days)
    return totals


def _link(url, clean):
    """Only a simple HTTPS link for the local drilldown. No query, credentials or links in exports."""
    if not isinstance(url, str) or not url.startswith("https://") or re.search(r"[\s\\?#@]", url):
        return ""
    try:
        return url if urlsplit(url).hostname and clean(url) == url else ""
    except ValueError:
        return ""


def _evidence(ctx, days, clean):
    from .dashboard import api
    scope = api.scope_index(ctx.cfg)
    groups = {}

    def group(key):
        key = key if isinstance(key, str) and store.TICKET_RX.fullmatch(key) else ""
        if key not in groups:
            visible = (scope.get(key) or {}).get("basis") in ("current", "history")
            title = store.display_title(ctx.ticket_record(key)) if visible else ""
            groups[key] = {"key": key, "title": clean(title), "visible": visible,
                           "completed": [], "prs": [], "commits": []}
        return groups[key]

    prefixes = ctx.cfg.get("ticket_prefixes") or []
    for day in reversed(days):
        date, ev = day["date"], day["evidence"]
        for t in ev["tickets_completed"]:
            group(t["key"])["completed"].append(date)
        if day["commits"]["value"] is not None:
            for c in ev["commits"]:
                if c["role"] not in ("author", "coauthor"):
                    continue
                keys = set(common.find_tickets(c["subject"], prefixes))
                ticket = c["ticket"] if len(keys) <= 1 else ""
                group(ticket)["commits"].append({"date": date, "repo": clean(c["repo"]), "sha": c["sha"],
                                                 "subject": clean(c["subject"]), "role": c["role"], "shared": c["shared"]})
    # One PR row can support two distinct events. A merge may be in range even if the opening was earlier.
    def pr_key(p):
        return p["repo_id"], str(p["number"])

    raised = {pr_key(p): d["date"] for d in days if d["prs_raised"]["value"] is not None
              for p in ctx.raised.get(d["date"], ())}
    merged = {pr_key(p): d["date"] for d in days if d["prs_merged"]["value"] is not None
              for p in ctx.merged.get(d["date"], ())}
    for p in ctx.prs():
        opened, finished = raised.get(pr_key(p)), merged.get(pr_key(p))
        if not (opened or finished):
            continue
        link = ctx.pr_link(p)
        group(link["ticket"])["prs"].append({
            "repo": clean(p["repo"]), "number": p["number"], "title": clean(p.get("title")),
            "url": _link(p.get("url"), clean), "raised": opened, "merged": finished,
            "draft": bool(p.get("draft")), "link": link["state"]})
    for g in groups.values():
        g["prs"].sort(key=lambda p: (p["merged"] or "", p["raised"] or "", p["repo"], str(p["number"])), reverse=True)
    return sorted(groups.values(), key=lambda g: (not g["key"], not g["completed"],
                                                  not any(p["merged"] for p in g["prs"]), g["key"]))


def _number(total):
    if total["value"] is None:
        return "unknown"
    if total["status"] in progress.COMPLETE:
        return str(total["value"])
    if total["value"] == 0:
        return "none observed (%s)" % total["status"]
    return "at least %d (%s)" % (total["value"], total["status"])


def _text(report):
    lines = ["Performance review | %s to %s" % (report["start"], report["end"])]
    if report["notes"]:
        lines += ["", "Impact and outcomes (self-reported)"]
        for n in report["notes"]:
            ref = " [%s]" % n["reference"] if n["reference"] else ""
            lines += ["- %s | %s%s | %s" % (n["date"], n["area"], ref, n["work"]), "  Result: " + n["impact"]]
    lines += ["", "Recorded contributions"]
    lines += ["- %s: %s" % (label, _number(report["totals"][k])) for k, label in METRICS.items()]
    if report["team_shares"]:
        count = len(report["team_shares"])
        lines += ["- Shared investigation notes for %d %s (%s)" % (
            count, "ticket" if count == 1 else "tickets", ", ".join(row["key"] for row in report["team_shares"]))]
    proof, highlights = [], []
    for g in report["groups"]:
        prs, commits = g["prs"], g["commits"]
        name = " ".join(filter(None, (g["key"], g["title"]))) or "Other contributions"
        proof += ["", name]
        if g["completed"]:
            proof.append("- Completed on " + ", ".join(g["completed"]))
        for p in prs:
            events = (["raised " + p["raised"]] if p["raised"] else []) + (["merged " + p["merged"]] if p["merged"] else [])
            proof.append("- %s #%s | %s | %s" % (p["repo"], p["number"], ", ".join(events), p["title"]))
        for c in commits:
            role = "co-author" if c["role"] == "coauthor" else "shared author" if c["shared"] else "author"
            proof.append("- %s | %s %s | %s | %s" % (c["date"], c["repo"], c["sha"], role, c["subject"]))
        merged = [p for p in prs if p["merged"]]
        if not g["key"]:
            highlights.extend("- %s (merged %s #%s)" % (p["title"] or name, p["repo"], p["number"]) for p in merged)
            continue
        if g["completed"] or merged:
            facts = (["completed " + g["completed"][0]] if g["completed"] else [])
            facts += ["merged %s #%s" % (p["repo"], p["number"]) for p in merged]
            highlights.append("- %s (%s)" % (name, ", ".join(facts)))
    if highlights:
        lines += ["", "Completed tickets and merged pull requests"] + highlights
    lines += ["", "Coverage", "Git import window starts " + report["coverage"]["start"] +
              ". Jira completion requires a recorded transition while the ticket was mine."]
    for k, label in METRICS.items():
        t = report["totals"][k]
        if t["status"] not in progress.COMPLETE:
            lines.append("- %s: %d of %d days fully covered." % (label, t["complete_days"], report["days"]))
    if not report["groups"] and not report["notes"] and not report["team_shares"]:
        lines.append("No supporting evidence is recorded for this period.")
    return "\n".join(lines) + "\n", ("\nSupporting evidence\n" + "\n".join(proof) + "\n") if proof else ""


def report(cfg=None, start=None, end=None, now=None, period="quarter"):
    ctx = progress.Ctx(cfg, now, confirmed_prs_only=True)
    start, end = _range(ctx.today, start, end, period)
    clean = _cleaner(ctx.cfg)
    days = [progress.day_metrics(ctx, day, evidence=True) for day in progress._days(start, end)]
    months = {}
    for d in days:
        months.setdefault(d["date"][:7], []).append(d)
    result = {"start": start, "end": end, "today": ctx.today, "days": len(days),
              "coverage": ctx.cov, "totals": _totals(days), "areas": list(AREAS),
              "months": [{"month": m, "totals": _totals(rows)} for m, rows in months.items()],
              "notes": _notes(start, end, months, clean), "groups": _evidence(ctx, days, clean)}
    from . import teamnotes
    result["team_shares"] = teamnotes.contributions(ctx.cfg, start, end)
    result["summary"], result["appendix"] = _text(result)
    return result
