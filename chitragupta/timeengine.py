"""Pure, half-open activity intervals. No file, dashboard or provider dependencies."""
import datetime as dt
import math
from bisect import bisect_right
from fractions import Fraction
from operator import itemgetter

TURN_TAIL_MINUTES = 5
IDLE_MINUTES = 15
_US = dt.timedelta(microseconds=1)
CONFLICT = ("review",)


def time_params(cfg):
    jw = (cfg or {}).get("jira_worklog") or {}
    tail = jw.get("turn_tail_minutes")
    idle = jw.get("idle_minutes")
    if idle is None:
        idle = jw.get("block_gap_minutes") or IDLE_MINUTES
    return max(0, TURN_TAIL_MINUTES if tail is None else int(tail)), max(0, int(idle))


def _dt_of(ts):
    if isinstance(ts, dt.datetime):
        return ts
    from . import common
    return common.parse_ts(ts) if isinstance(ts, str) else None


def active_intervals(events, tail=TURN_TAIL_MINUTES, idle=IDLE_MINUTES, key=None):
    """Keep the prompt's attribution across idle splits. Only retain one reference per event."""
    per = {}
    key = key or (lambda e: e.get("_t"))
    for e in events:
        if e.get("event") in ("session-start", "session-end"):
            continue
        per.setdefault(e.get("session_id"), []).append(e)
    out = []
    gap, allowance = dt.timedelta(minutes=max(0, idle)), dt.timedelta(minutes=max(0, tail))
    for events in per.values():
        # Parse each stamp only once. Preserve the source order of simultaneous events.
        timed = [(ts, e) for e in events if (ts := _dt_of(e.get("ts"))) is not None]
        timed.sort(key=itemgetter(0))
        start = prev = None
        for ts, e in timed:
            prompt = e.get("event") == "user-prompt"
            if start is None or prompt or ts - prev > gap:
                if start is not None and prev + allowance > start:
                    out.append((start, prev + allowance, ticket))
                if prompt or start is None:
                    ticket = key(e)
                start = ts
            prev = ts
        if start is not None and prev + allowance > start:
            out.append((start, prev + allowance, ticket))
    return out


def clipped(intervals, bounds):
    start, end = bounds
    return [(max(a, start), min(b, end), k) for a, b, k in intervals if b > start and a < end and b > a]


def union_minutes(intervals, segments=False, *, manual=()):
    """Divide each instant once among distinct active keys.

    A cumulative share clock advances by elapsed microseconds / number of keys.
    Only first entry and final exit touch a key's balance. No membership lists
    or per-key visits at every boundary unless segments were explicitly requested.
    """
    points = []
    for a, b, key in intervals:
        if b > a:
            points.append((a, 1, key))
            points.append((b, -1, key))
    # Manual windows pause the automatic share clock, including unassigned time.
    overrides = {}
    for a, b, key in manual:
        if b > a:
            points.extend(((a, 2, key), (b, -2, key)))
    points.sort(key=itemgetter(0, 1))
    active, entered, totals, pieces = {}, {}, {}, []
    prev, clock = None, 0
    for x, change, key in points:
        if overrides and x > prev:
            owner = next(iter(overrides)) if len(overrides) == 1 else CONFLICT
            totals[owner] = totals.get(owner, 0) + (x - prev) // _US
            if segments:
                pieces.append((prev, x, [owner]))
        elif active and x > prev:
            us = (x - prev) // _US
            n = len(active)
            clock += Fraction(us, n) if us % n else us // n
            if segments:
                pieces.append((prev, x, sorted(active, key=str)))
        if abs(change) == 2:
            overrides[key] = overrides.get(key, 0) + change
            if not overrides[key]:
                del overrides[key]
            prev = x
            continue
        if key not in active:
            entered[key] = clock
            active[key] = 0
        active[key] += change
        if not active[key]:
            totals[key] = totals.get(key, 0) + (clock - entered.pop(key))
            del active[key]
        prev = x
    result = {k: float(v / 60_000_000) for k, v in totals.items()}
    return (result, pieces) if segments else result


def rounded_minutes(amounts):
    """Largest remainders, ties favour round-to-even then stable ticket order."""
    whole = {k: math.floor(v) for k, v in amounts.items()}
    left = round(round(math.fsum(amounts.values()), 9)) - sum(whole.values())
    if left:
        order = sorted(whole, key=lambda k: (-round(amounts[k] - whole[k], 9), -(whole[k] % 2), str(k)))
        for k in order[:left]:
            whole[k] += 1
    return whole


def captured(events, cfg, bounds, key):
    return clipped(active_intervals(events, *time_params(cfg), key=key), bounds)


def coverage(windows):
    """Index sorted disjoint windows. Return their covered seconds between any two instants."""
    starts, ends, prefix = [], [], [0]
    for a, b in windows:
        starts.append(a)
        ends.append(b)
        prefix.append(prefix[-1] + (b - a) // _US)

    def before(t):
        i = bisect_right(starts, t)
        return prefix[i] - max(0, (ends[i - 1] - t) // _US) if i else 0

    return lambda a, b: max(0, before(b) - before(a)) / 1_000_000


def overlapping_entries(rows):
    """All manual row indexes intersecting another timed entry, including nested entries."""
    windows = sorted((m["start_dt"], m["start_dt"] + dt.timedelta(minutes=m["minutes"]), i)
                     for i, m in enumerate(rows) if m.get("start_dt") and m["minutes"] > 0)
    blocked = set()
    end = None
    for a, b, i in windows:
        if end and a < end:
            blocked.update((owner, i))
        if not end or b > end:
            end, owner = b, i
    return blocked


def by_ticket(amounts):
    totals = {}
    for key, m in amounts.items():
        t = key if isinstance(key, str) else ""
        totals[t] = totals.get(t, 0) + m
    return totals


def combined(saved, spans, windows, additions):
    """Reconcile only when retained activity still explains the stored day."""
    unknown = False
    if windows:
        raw = by_ticket(rounded_minutes(union_minutes(spans)))
        unknown = any(raw.get(k, 0) != saved.get(k, 0) for k in raw.keys() | saved.keys())
        values = union_minutes([] if unknown else spans, manual=windows)
        conflict = values.get(CONFLICT, 0)
        totals = by_ticket(rounded_minutes(values))
        if unknown:
            for k, m in saved.items():
                totals[k] = totals.get(k, 0) + m
    else:
        totals, conflict = dict(saved), 0
    for k, m in additions:
        totals[k] = totals.get(k, 0) + m
    return totals, {"overlap_unknown": unknown, "conflict_minutes": round(conflict)}
