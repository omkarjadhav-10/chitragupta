"""On-demand, read-only explanation of a saved day and the current draft."""
import datetime as dt
import re
from itertools import islice

from .. import common, store, timeengine as E, timesheet as T, timeviews


def _safe_label(value, policy):
    from ..redact import redact
    if not isinstance(value, str) or not re.fullmatch(r"[\w./-]{1,96}", value) or ".." in value:
        return ""
    if re.search(r"(?i)secret|password|token|credential|[a-zA-Z0-9]{28,}", value):
        return ""
    if any(not policy.project_in_scope(match.group().upper()) for match in common._TICKET_ANY_I.finditer(value)):
        return ""
    return redact(value, mode="public")


def _review_totals(day, cfg, preview):
    """Run the review calculation in memory. Neither ensure() nor a post preflight is a read."""
    from .. import jirapost as J
    info = J.source_info(day, cfg, pv=preview)
    ledger = J.load_ledger()
    groups = J.ledger_groups(day, ledger)
    fresh = J.build(day, cfg, info=info, led=ledger)
    saved = J.load(day, cfg) or {"day": day, "entries": []}
    basis = (saved.get("basis") or {}).get("scope")
    receipted = None
    if basis and J._observed_scope(basis) == J._observed_scope(info["scope"]):
        from .. import profile
        policy = profile.Policy(cfg)
        receipted = sum(g["minutes"] for (key, _), g in groups.items()
                         if g["state"] == "posted" and J.B.in_scope(policy, key))
    draft = J.reconcile(saved, fresh, info, cfg, ledger)
    remaining = 0 if draft.get("blocked") else sum(
        e["minutes"] for e in draft["entries"] if not J.frozen_entry(day, e, groups))
    return remaining, receipted


def time_breakdown(day, cfg=None, offset=0, limit=40):
    from .. import agent, jiraworklog, profile
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or offset < 0 or not 1 <= limit <= 100:
        raise ValueError("invalid day or page")
    dt.date.fromisoformat(day)
    a = agent.Agent()
    policy = profile.Policy(cfg or a.cfg)
    cfg = a.cfg
    current = profile.Policy(cfg)
    bounds = common.day_bounds(day, cfg)
    raw, stamps = [], []
    blocks = []

    def observe(events):
        for e in events:
            if e.get("event") not in ("session-start", "session-end"):
                when = common.parse_ts(e.get("ts"))
                if when and bounds[0] <= when < bounds[1]:
                    if not stamps:
                        stamps.extend((when, when))
                    stamps[:] = min(stamps[0], when), max(stamps[1], when)
        for start, end, (key, e) in a.captured_spans(day, events, detail=True):
            raw.append((start, end, key))
            repo = str(e.get("repo_root") or "").replace("\\", "/").rstrip("/").split("/")[-1]
            reason = e.get("_src")
            if reason not in ("branch", "prompt", "carry", "carry-recent", "explicit", "parent"):
                reason = "session ticket" if isinstance(key, str) else "no ticket"
            blocks.append((start, end, "session", key, reason, repo, e.get("branch")))

    dd = a.store.day(day)
    saved = timeviews.saved_minutes(dd)
    provisional = None
    with a.jwl.snapshot(stored=False) as snap:
        snap["observe_day"] = (day, observe)
        a.jwl._timeline(day)
        cal = a.jwl.calendar()
        result = a.jwl.preview(day, delivery=False)
        pv = jiraworklog.preview_view(result, a.jwl.ts)
        until = result.get("until")
        comments = (jiraworklog.evening_cache(day).get("facts") or {}).get("comments") if pv["facts"] else None
        evidence = a.jwl.intervals(day, until, comments)
        if not saved and evidence:
            provisional = a.jwl.local_worklog(day, until)["minutes"] or None
    windows, additions = timeviews.adjustments(day, (cal.get("time") or {}).get(day) or [], cfg)
    totals, info = E.combined(saved, raw, windows, additions)
    measured = E.by_ticket(E.rounded_minutes(E.union_minutes(raw)))
    retained = any(saved.get(k, 0) != measured.get(k, 0) for k in saved.keys() | measured.keys())
    union = T._merged((x, y) for x, y, _ in raw)
    raw_seconds = sum((y - x).total_seconds() for x, y, _ in raw)
    unique = sum((y - x).total_seconds() for x, y in union)
    idle = 0
    for (_, end), (start, _) in zip(union, union[1:]):
        idle += (start - end).total_seconds()
        blocks.append((end, start, "gap", "", "Outside the captured intervals", "", ""))
    manual_union = T._merged((x, y) for x, y, _ in windows)
    covered = E.coverage(manual_union)
    covered_seconds = sum(covered(x, y) for x, y in union)
    duplicate_manual = sum((y - x).total_seconds() for x, y, _ in windows) - sum(
        (y - x).total_seconds() for x, y in manual_union)
    for x, y, k in windows:
        blocks.append((x, y, "manual", k, "Replaces automatic time in this window", "", ""))
    att = pv["attribution"]
    points = []
    for iv in evidence:
        if iv["kind"] == "turn" and (iv.get("session") or "").startswith("time:"):
            blocks.append((iv["start"], iv["end"], "local", iv["observed"], "Time-only worklog evidence", "", ""))
        elif iv["kind"] != "turn":
            points.append((iv["start"], iv["end"], None))
            blocks.append((iv["start"], iv["end"], iv["kind"], iv["observed"], "Estimated before event", "", ""))
    for r in att.get("intervals", []):
        blocks.append((common.parse_ts(r["start"]), common.parse_ts(r["end"]), "jira", r["ticket"],
                       {"allocated": "Eligible before adjustments and rounding", "pending": "Waiting for Jira evidence",
                        "held": "Excluded by attribution rules"}.get(r["state"], "Review needed"), "", r["branch"]))
    extra = sum(E.union_minutes(raw + points).values()) * 60 - unique if points else 0
    target = T.daily_target(T.day_kind(day, cal, a.jwl.ts), a.jwl.ts)
    combined = sum(totals.values())
    manual = sum(m for _, m in additions) + sum((y - x).total_seconds() / 60 for x, y, _ in windows)

    def visible(key):
        return key if (isinstance(key, str) and store.TICKET_RX.fullmatch(key)
                       and policy.project_in_scope(key) and current.project_in_scope(key)) else ""

    # Keep detailed rows out of the default response. Resolve labels only for this page.
    blocks.sort(key=lambda row: (row[0], row[1], row[2], str(row[3])))
    page, through = [], {}
    for i, (x, y, kind, key, why, repo, branch) in enumerate(islice(blocks, min(len(blocks), offset + limit))):
        prior = through.get(kind, x)
        through[kind] = max(y, prior)
        if i < offset:
            continue
        k = visible(key)
        page.append({"start": x.isoformat(), "end": y.isoformat(), "seconds": (y - x).total_seconds(),
                     "source": kind, "ticket": k, "reason": why, "overlap": max(0, (min(y, prior) - x).total_seconds()),
                     "manual_seconds": covered(x, y) if kind in ("session", "jira") else 0,
                     "repo": _safe_label(repo, policy) if k else "", "branch": _safe_label(branch, policy) if k else ""})
    try:
        remaining, receipted = _review_totals(day, cfg, pv)
    except (common.Unreadable, OSError, ValueError, RuntimeError):
        remaining = receipted = None
    return dict(info, day=day, retained=retained and not provisional, provisional=provisional, receipted=receipted,
                first=stamps[0].isoformat() if stamps else None,
                last=stamps[1].isoformat() if stamps else None, captured=sum(saved.values()),
                raw_seconds=raw_seconds, unique_seconds=unique, overlap_seconds=raw_seconds - unique, idle_seconds=idle,
                manual_overlap_seconds=None if info["overlap_unknown"] else covered_seconds + duplicate_manual,
                manual=manual, untimed=sum(m for _, m in additions), combined=combined,
                manual_review=len(pv["manual_review"]), estimated_seconds=max(0, round(extra, 6)),
                unassigned=totals.get("", 0), tickets={k: m for k, m in totals.items() if visible(k)},
                target=target, left=max(0, target - combined), eligible=sum(pv["gross"].values()) if att.get("on") else None,
                logged=pv["logged_minutes"], remaining=remaining, rounding_seconds=pv["rounding_seconds"],
                held=sum(h["minutes"] for h in att.get("held", [])), blocks=page, count=len(blocks),
                next=offset + limit if len(blocks) > offset + limit else None, tail=T.time_params(cfg)[0],
                idle=T.time_params(cfg)[1])
