"""Jira worklog timesheet: recorded intervals and manual time form entries. The daily target is separate.

Everything here is deterministic. Inputs are plain dicts so the golden tests can drive it directly:
  block  {ticket, start: datetime|None, end: datetime|None, minutes, lines: [str]}
  manual {ticket, start: "HH:MM"|None, minutes, text}
"""
import datetime as _dt
import re

DEFAULTS = {
    "enabled": True, "send_at": "20:00", "day_start": "10:30", "hours_per_day": 8,
    "lunch": {"minutes": 60, "preferred": "14:00", "window": ["12:30", "15:00"]},
    "step_minutes": 30, "max_entries": 6, "stretch_note_below_minutes": 360,
    "workdays": ["Mon", "Tue", "Wed", "Thu", "Fri"], "unassigned_time": "distribute", "leave_ticket": None,
    "model": "haiku", "block_gap_minutes": 20, "point_minutes": 15, "late_days": 3, "correction_debounce_minutes": 15,
    "slack": {"self_user_id": "", "send_tool": "", "mcp_config": ".worklog/mcp/slack.json"},
    "example_ticket": "ABC-1234",  # ticket key shown in the "nothing tracked" nudge
}
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def settings(cfg):
    out = dict(DEFAULTS)
    for k, v in ((cfg or {}).get("jira_worklog") or {}).items():
        out[k] = dict(DEFAULTS[k], **v) if isinstance(v, dict) and isinstance(DEFAULTS.get(k), dict) else v
    out["day_starts_at"] = (cfg or {}).get("day_starts_at") or "04:00"  # the work-day boundary (common.day_offset)
    return out


def day_minutes(ts):
    """A full day's target in minutes from hours_per_day, exactly (7.5 -> 450); 8 hours when it is not a number."""
    try:
        h = float((ts or {}).get("hours_per_day"))
    except (TypeError, ValueError):
        return DEFAULTS["hours_per_day"] * 60
    return int(round(h * 60)) if h > 0 else DEFAULTS["hours_per_day"] * 60


MAX_MINUTES = 16 * 60  # one time: entry at most (jirapost.MAX_MINUTES: the most one Jira entry takes)


def hhmm_ok(s):
    """True for a real clock time "H:MM" / "HH:MM" (00:00-23:59)."""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(s or ""))
    return bool(m and int(m.group(1)) <= 23 and int(m.group(2)) <= 59)


def at_clock(day, hhmm, ts=None):
    """The moment of "HH:MM" on work day `day`: before the work-day boundary is after midnight (the next date).
    ValueError for a time that is not a real clock time (hhmm_ok)."""
    if not hhmm_ok(hhmm):
        raise ValueError("not a clock time: %r" % (hhmm,))
    h, m = map(int, hhmm.split(":"))
    d = _dt.date.fromisoformat(day)
    if ts and h * 60 + m < mins(ts.get("day_starts_at") or "00:00"):
        d += _dt.timedelta(days=1)
    return _dt.datetime.combine(d, _dt.time(h, m)).astimezone()


# --------------------------------------------------------------------------- formatting

def mins(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def clock(m):
    return "%02d:%02d" % ((m // 60) % 24, m % 60)


def jira_dur(m):
    """Jira time-spent syntax: 2h, 1h 30m, 30m."""
    h, r = divmod(int(m), 60)
    parts = (["%dh" % h] if h else []) + (["%dm" % r] if r else [])
    return " ".join(parts) or "0m"


def tracked_dur(m):
    """Exact tracked time in the closing note: 4h 26m, 1h 06m, 45m."""
    m = int(round(m))
    return "%dm" % m if m < 60 else "%dh %02dm" % divmod(m, 60)


def and_list(xs):
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def day_label(day):
    d = _dt.date.fromisoformat(day) if isinstance(day, str) else day
    return "%d %s" % (d.day, d.strftime("%b"))


def header(day, send_day, tag="", correction=False):
    """Header by message age. tag: '', 'half day', 'weekend', 'holiday', 'leave day'."""
    d = _dt.date.fromisoformat(day)
    s = _dt.date.fromisoformat(send_day)
    lab = day_label(d)
    if correction:
        return "Corrected update for %s%s:" % (lab, " (%s)" % tag if tag else "")
    age = (s - d).days
    if age <= 0:
        return "Today's update (%s%s):" % (lab, ", " + tag if tag else "")
    if age == 1:
        return "Yesterday's update (%s%s):" % (lab, ", " + tag if tag else "")
    if age == 2:
        return "Update for %s%s, the day before yesterday:" % (lab, " (%s)" % tag if tag else "")
    return "Update for %s%s:" % (lab, " (%s)" % tag if tag else "")


def table(rows):
    """rows: [(start, ticket, time)] -> box-drawing table; headers centred, values left-aligned."""
    heads = ("Start", "Ticket", "Time")
    w = [max([len(heads[i])] + [len(r[i]) for r in rows]) + 2 for i in range(3)]

    def line(l, mid, r):
        return l + mid.join("─" * x for x in w) + r

    def centre(s, x):
        left = (x - len(s)) // 2
        return " " * left + s + " " * (x - len(s) - left)

    out = [line("┌", "┬", "┐"), "│" + "│".join(centre(h, w[i]) for i, h in enumerate(heads)) + "│"]
    for r in rows:
        out.append(line("├", "┼", "┤"))
        out.append("│" + "│".join((" " + r[i]).ljust(w[i]) for i in range(3)) + "│")
    out.append(line("└", "┴", "┘"))
    return out


# --------------------------------------------------------------------------- the time model: turns, union, blocks

TURN_TAIL_MINUTES = 5
IDLE_MINUTES = 15


def time_params(cfg):
    """(turn_tail_minutes, idle_minutes) from jira_worklog; idle falls back to block_gap_minutes when only that is set."""
    jw = (cfg or {}).get("jira_worklog") or {}
    tail = jw.get("turn_tail_minutes")
    idle = jw.get("idle_minutes") or jw.get("block_gap_minutes") or IDLE_MINUTES
    return (TURN_TAIL_MINUTES if tail is None else int(tail)), int(idle)


def _dt_of(ts):
    if isinstance(ts, _dt.datetime):
        return ts
    from . import common
    return common.parse_ts(ts)


def active_intervals(events, tail=TURN_TAIL_MINUTES, idle=IDLE_MINUTES, key=None):
    """Active time of a day's events as [(start, end, ticket)]. A turn runs from a user prompt to the last event before
    that session's next prompt (events before a session's first prompt form a turn of their own); it is split at gaps
    longer than `idle` minutes, and each piece ends `tail` minutes after its last event (reading the answer).
    session-start and session-end are not activity. The ticket is the turn's (the prompt event's `_t`, see
    agent.attribute), or key(prompt event) when `key` is given."""
    key = key or (lambda e: e.get("_t"))
    per = {}
    for e in events:
        if e.get("event") in ("session-start", "session-end"):
            continue
        ts = _dt_of(e.get("ts"))
        if ts:
            per.setdefault(e.get("session_id"), []).append((ts, e))
    out = []
    gap, tl = _dt.timedelta(minutes=idle), _dt.timedelta(minutes=tail)
    for lst in per.values():
        lst.sort(key=lambda x: x[0])
        turns = []
        for ts, e in lst:
            if e.get("event") == "user-prompt" or not turns:
                turns.append((key(e), [ts]))
            else:
                turns[-1][1].append(ts)
        for t, st in turns:
            a = prev = st[0]
            for x in st[1:]:
                if x - prev > gap:
                    out.append((a, prev + tl, t))
                    a = x
                prev = x
            out.append((a, prev + tl, t))
    return out


def union_minutes(intervals, segments=False):
    """Minutes per ticket of [(start, end, ticket)]: overlapping time counts once and is split evenly between the
    tickets active then (two intervals of one ticket overlap without splitting). With segments=True also returns the
    pieces [(start, end, [tickets])]."""
    pts = []
    for a, b, t in intervals:
        if b > a:
            pts += [(a, 1, t), (b, -1, t)]
    pts.sort(key=lambda p: (p[0], p[1]))
    active, out, segs, prev = {}, {}, [], None
    for x, d, t in pts:
        if prev is not None and active and x > prev:
            keys = sorted(active, key=str)
            span = (x - prev).total_seconds() / 60
            for k in keys:
                out[k] = out.get(k, 0.0) + span / len(keys)
            segs.append((prev, x, keys))
        active[t] = active.get(t, 0) + d
        if active[t] <= 0:
            del active[t]
        prev = x
    return (out, segs) if segments else out


def interval_blocks(intervals, join_minutes=IDLE_MINUTES):
    """Blocks for the timesheet from [(start, end, ticket)]: per ticket, its intervals less than join_minutes apart
    form one block; a block's minutes are that ticket's share of the union (union_minutes), so the day's blocks add up
    to wall-clock time: [{ticket, start, end, minutes, spans, lines, shares}] ordered by start. `shares` lists the
    pieces of the union the block has a share of, [(start, end, 1/n)] with n keys active then, so a manual window can
    take exactly the block's share of its minutes (_window_cuts)."""
    _, segs = union_minutes(intervals, segments=True)
    per = {}
    for a, b, t in sorted(intervals, key=lambda i: i[0]):
        bl = per.setdefault(t, [])
        if bl and (a - bl[-1]["end"]).total_seconds() < join_minutes * 60:
            bl[-1]["end"] = max(bl[-1]["end"], b)
        else:
            bl.append({"ticket": t, "start": a, "end": b, "minutes": 0.0, "shares": []})
    for a, b, keys in segs:
        share = (b - a).total_seconds() / 60 / len(keys)
        for k in keys:
            for blk in per.get(k) or []:
                if blk["start"] <= a and b <= blk["end"]:
                    blk["minutes"] += share
                    blk["shares"].append((a, b, 1.0 / len(keys)))
                    break
    out = []
    for bl in per.values():
        for b in bl:
            if b["minutes"] > 0:
                b["spans"] = [(b["start"], b["end"])]
                b["lines"] = []
                out.append(b)
    out.sort(key=lambda b: b["start"])
    return out


def merge_consecutive(items):
    out = []
    for it in items:
        if out and not it.get("manual") and not out[-1].get("manual") and out[-1]["ticket"] == it["ticket"]:
            _absorb(out[-1], it)
        else:
            out.append(dict(it))
    return out


def _absorb(dst, src):
    dst["minutes"] = dst["minutes"] + src["minutes"]
    dst["lines"] = list(dst.get("lines") or []) + [l for l in src.get("lines") or [] if l not in (dst.get("lines") or [])]
    dst["spans"] = list(dst.get("spans") or []) + list(src.get("spans") or [])
    dst["notes"] = list(dst.get("notes") or []) + [x for x in src.get("notes") or [] if x not in (dst.get("notes") or [])]
    if src.get("start") is not None and (dst.get("start") is None or src["start"] < dst["start"]):
        dst["start"] = src["start"]
    dst["known"] = dst.get("known", True) and src.get("known", True)


# --------------------------------------------------------------------------- allocation

def allocate(blocks, manual, target, step=30, max_entries=6, unassigned_ticket=None):
    """-> entries [{ticket, minutes, manual, text, lines, known, spans}] in work order, summing to target (when
    target is a multiple of step plus the manual minutes)."""
    items = []
    for b in blocks:
        t = b.get("ticket") or unassigned_ticket
        if not t:
            continue  # no-ticket time: distributed proportionally by the scaling below
        items.append({"ticket": t, "minutes": float(b["minutes"]), "manual": False, "lines": list(b.get("lines") or []),
                      "notes": list(b.get("notes") or []),
                      "start": b.get("start"), "known": b.get("start") is not None, "spans": list(b.get("spans") or [])})
    for m in manual:
        items.append({"ticket": m["ticket"], "minutes": int(m["minutes"]), "manual": True, "text": m.get("text") or "",
                      "lines": [], "start": m.get("start_dt"), "known": m.get("start_dt") is not None, "spans": []})
    known = sorted([i for i in items if i["known"]], key=lambda i: i["start"])
    unknown = sorted([i for i in items if not i["known"]], key=lambda i: (i["ticket"], i["manual"]))
    items = merge_consecutive(known + unknown)

    avail = target - sum(i["minutes"] for i in items if i["manual"])
    if avail <= 0:
        return [i for i in items if i["manual"]]
    # small blocks: join a same-ticket block, keep 30 min when described, else drop (time redistributed)
    while True:
        auto = [i for i in items if not i["manual"]]
        free = [i for i in auto if not i.get("fixed")]
        total = sum(i["minutes"] for i in free)
        if not free or total <= 0:
            break
        room = avail - step * sum(1 for i in auto if i.get("fixed"))
        small = None
        for i in free:
            if i["minutes"] * room / total < step:
                small = i
                break
        if small is None:
            break
        same = [j for j in auto if j is not small and j["ticket"] == small["ticket"]]
        if same:
            k = items.index(small)
            dst = min(same, key=lambda j: abs(items.index(j) - k))
            _absorb(dst, small)
            items.remove(small)
            items = merge_consecutive(items)
        elif small["lines"]:
            small["fixed"] = True
        else:
            items.remove(small)
            items = merge_consecutive(items)
    # too many entries: merge same-ticket fragments, smallest first
    while len(items) > max_entries:
        frag = [i for i in items if not i["manual"] and
                sum(1 for j in items if not j["manual"] and j["ticket"] == i["ticket"]) > 1]
        if not frag:
            break
        small = min(frag, key=lambda i: i["minutes"])
        k = items.index(small)
        dst = min([j for j in items if j is not small and not j["manual"] and j["ticket"] == small["ticket"]],
                  key=lambda j: abs(items.index(j) - k))
        _absorb(dst, small)
        items.remove(small)
        items = merge_consecutive(items)
    # largest-remainder rounding to whole steps
    auto = [i for i in items if not i["manual"]]
    fixed = [i for i in auto if i.get("fixed")]
    free = [i for i in auto if not i.get("fixed")]
    for i in fixed:
        i["minutes"] = step
    units = int(round((avail - step * len(fixed)) / step))
    total = sum(i["minutes"] for i in free)
    if free and total > 0:
        exact = [i["minutes"] * units / total for i in free]
        base = [int(x) for x in exact]
        order = sorted(range(len(free)), key=lambda k: (-(exact[k] - base[k]), k))
        for k in order[:units - sum(base)]:
            base[k] += 1
        for i, u in zip(free, base):
            i["minutes"] = u * step
    items = [i for i in items if i["minutes"] > 0]
    return merge_consecutive(items)


def _overlap_minutes(wins, others):
    tot = 0.0
    for a, b in wins:
        for c, d in others:
            lo, hi = max(a, c), min(b, d)
            if hi > lo:
                tot += (hi - lo).total_seconds() / 60
    return tot


def _merged(wins):
    """Windows [(start, end)] with overlaps joined, in order."""
    out = []
    for a, b in sorted(w for w in wins if w[1] > w[0]):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _block_wins(b):
    if b.get("alloc") or b.get("spans"):
        return b.get("alloc") or b["spans"]
    start = b.get("start")
    return [(start, b.get("end") or start + _dt.timedelta(minutes=b["minutes"]))] if start else []


def _window_cuts(blocks, mwins):
    """{block index: the minutes of that block's own share inside the manual windows `mwins`}, at most its minutes.
    A block's share of each piece of time is its `shares` (interval_blocks: 1/n when n rows were active then, held and
    pending rows included), so a manual window takes from each block exactly its share of the window: never the raw
    overlap, and never time the block only had outside the window. Blocks without `shares` (built by hand) share
    the time among themselves (union_minutes over their windows)."""
    live = [i for i, b in enumerate(blocks) if float(b.get("minutes") or 0) > 0]
    shares = {i: list(blocks[i]["shares"]) for i in live if blocks[i].get("shares") is not None}
    keyed = [(s, e, i) for i in live if i not in shares for s, e in _block_wins(blocks[i])]
    if keyed:
        for a, z, keys in union_minutes(keyed, segments=True)[1]:
            for k in keys:
                shares.setdefault(k, []).append((a, z, 1.0 / len(keys)))
    out = {}
    for i, sh in shares.items():
        v = sum(_overlap_minutes([(a, z)], mwins) * f for a, z, f in sh)
        if v > 0:
            out[i] = min(float(blocks[i]["minutes"]), v)
    return out


def measured_entries(blocks, manual, already=None, gross=None, unassigned=None):
    """One entry per ticket, its allocated minutes as measured (whole minutes, rounded
    down per ticket), at its first real start. Nothing is stretched to a target, spread from other time, rounded up to
    a step or moved to a placeholder ticket. Manual time entries stay as you wrote them, and a manual entry with a
    start takes its window's automatic minutes away (each minute counts once: each parallel block loses only its own
    share of the window). Minutes already logged in Jira that day by you (`already`) are taken off the ticket's
    time: its automatic minutes first, then its manual entries. `gross` (a dict, optional) receives each ticket's
    minutes before that: automatic plus manual. `unassigned` receives the remaining unticketed shares after timed
    manual entries. -> entries in work order."""
    import math
    per, order = {}, []
    mwins = _merged([(m["start_dt"], m["start_dt"] + _dt.timedelta(minutes=int(m["minutes"]))) for m in manual or []
                     if m.get("start_dt") and int(m.get("minutes") or 0) > 0])
    cuts = _window_cuts(blocks, mwins) if mwins else {}
    for i, b in enumerate(blocks):
        t = b.get("ticket")
        if not t:
            if unassigned is not None:
                unassigned.append(max(0, float(b.get("minutes") or 0) - cuts.get(i, 0)))
            continue
        if float(b.get("minutes") or 0) <= 0:
            continue
        if cuts.get(i, 0) > 0:
            b = dict(b, minutes=float(b["minutes"]) - cuts[i])
            if b["minutes"] <= 1e-6:
                continue
        if t not in per:
            per[t] = {"ticket": t, "minutes": 0.0, "manual": False, "lines": [], "notes": [], "start": b.get("start"),
                      "known": b.get("start") is not None, "spans": []}
            order.append(t)
        _absorb(per[t], dict(b, known=b.get("start") is not None))
    left = {}
    for t, m in already or []:
        left[t] = left.get(t, 0) + int(m)
    gross = {} if gross is None else gross
    items = []
    for t in order:
        e = per[t]
        m = int(math.floor(e["minutes"] + 1e-6))
        gross[t] = gross.get(t, 0) + m
        take = min(m, max(0, left.get(t, 0)))
        left[t] = left.get(t, 0) - take
        e["minutes"] = m - take
        if e["minutes"] > 0:
            items.append(e)
    for m in manual or []:
        mins = int(m["minutes"])
        gross[m["ticket"]] = gross.get(m["ticket"], 0) + mins
        take = min(max(0, mins), max(0, left.get(m["ticket"], 0)))
        left[m["ticket"]] = left.get(m["ticket"], 0) - take
        if take and mins - take <= 0:
            continue  # already in Jira in full
        items.append({"ticket": m["ticket"], "minutes": mins - take, "manual": True, "text": m.get("text") or "",
                      "lines": [], "start": m.get("start_dt"), "known": m.get("start_dt") is not None, "spans": []})
    known = sorted([i for i in items if i["known"]], key=lambda i: i["start"])
    return known + [i for i in items if not i["known"]]


def _less_already(blocks, manual, already, unassigned_ticket=None):
    """estimate()'s manual entries without the minutes already logged in Jira that day (`already`, [(ticket,
    minutes)]), taken off as measured_entries does: a ticket's minutes in Jira count against its tracked automatic
    minutes first, then against its manual entries in order (one fully in Jira is dropped, one partly in is
    shortened). The day's target already has `already` taken off, so this only keeps a logged meeting from being
    listed again in full."""
    import math
    left = {}
    for t, m in already or []:
        left[t] = left.get(t, 0) + int(m)
    auto = {}
    for b in blocks:
        t = b.get("ticket") or unassigned_ticket
        if t in left:
            auto[t] = auto.get(t, 0.0) + float(b.get("minutes") or 0)
    for t, m in auto.items():
        left[t] -= min(left[t], int(math.floor(m + 1e-6)))
    out = []
    for m in manual:
        mins = int(m["minutes"])
        take = min(max(0, mins), max(0, left.get(m["ticket"], 0)))
        if take:
            left[m["ticket"]] -= take
            if mins - take <= 0:
                continue  # already in Jira in full
            m = dict(m, minutes=mins - take)
        out.append(m)
    return out


def layout(entries, day_start="10:30", lunch=None, with_lunch=True):
    """Assign HH:MM starts, back to back, with the lunch on the boundary nearest the preferred time inside the
    window, else inside the entry spanning the preferred time (no split)."""
    lunch = lunch or DEFAULTS["lunch"]
    t = mins(day_start)
    ends, cur = [], t
    for e in entries:
        cur += e["minutes"]
        ends.append(cur)
    lunch_after, lunch_inside = None, None
    if with_lunch and entries:
        pref, lo, hi = mins(lunch["preferred"]), mins(lunch["window"][0]), mins(lunch["window"][1])
        cands = [(abs(b - pref), b, k) for k, b in enumerate(ends[:-1]) if lo <= b <= hi]
        if cands:
            lunch_after = min(cands)[2]
        else:
            start = t
            for k, e in enumerate(entries):
                if start < pref < start + e["minutes"]:
                    lunch_inside = k
                    break
                start += e["minutes"]
    cur = t
    for k, e in enumerate(entries):
        e["start_hhmm"] = clock(cur)
        cur += e["minutes"]
        if k == lunch_after or k == lunch_inside:
            cur += lunch["minutes"]
    return entries


# --------------------------------------------------------------------------- the message

def closing_note(entries, tracked, padded, target_label, already=None, threshold=360, unassigned=0):
    parts = []
    if already:
        parts.append("Already in Jira: %s." % and_list("%s %s" % (t, jira_dur(m)) for t, m in already))
    total = sum(tracked.values()) + unassigned
    if padded and total < threshold:
        per = ["%s on %s" % (tracked_dur(m), t) for t, m in sorted(tracked.items(), key=lambda kv: (-kv[1], kv[0])) if m > 0]
        if unassigned > 0:
            per.append("%s without a ticket" % tracked_dur(unassigned))
        about = int(round(total / 30.0)) * 30
        parts.append("Only about %s was recorded that day%s. I stretched these to make %s." % (
            jira_dur(about), (": " + and_list(per)) if per else "", target_label))
    if any(not e.get("known", True) for e in entries):
        if len(entries) == 2:
            parts.append("The worklog doesn't say which ticket came first, so swap the start times if you did %s earlier."
                         % entries[1]["ticket"])
        elif len(entries) > 2:
            parts.append("The worklog doesn't say which order these came in, so reorder the start times if needed.")
    return " ".join(parts)


def render_message(hdr, entries, note=""):
    if not entries:
        return hdr + ("\n\n" + note if note else "")
    rows = [(e["start_hhmm"], e["ticket"], jira_dur(e["minutes"])) for e in entries]
    L = [hdr, "", "```"] + table(rows) + ["```", ""]
    for e in entries:
        L += ["%s · %s · %s" % (e["ticket"], e["start_hhmm"], jira_dur(e["minutes"])), e.get("desc") or "", ""]
    L = L[:-1]
    if note:
        L += ["", note]
    return "\n".join(L)


def nudge(day, send_day, example_ticket="ABC-1234"):
    lab = day_label(day)
    return ("Nothing was tracked for %s, so there is no worklog for it.\n"
            "On leave? Tell Claude \"I was on leave on %s\" (or add `leave: %s` to inbox.md).\n"
            "Worked without Claude Code? Tell Claude \"log 2h on %s on %s: what you did\"." % (
                lab, lab, day, example_ticket, lab))


# --------------------------------------------------------------------------- calendar and inbox grammar

_DATE = r"\d{4}-\d{2}-\d{2}"
_DUR = r"(?:\d+(?:\.\d+)?\s*h(?:\s*\d+\s*m)?|\d+\s*m)"
DIRECTIVE = re.compile(r"^\s*(?:[-*]\s*)?(time|untime|leave|half-day|holiday|workday|clear|resend|active)\s*:\s*(.*)$",
                       re.I)
MARKS = ("leave", "half_day", "holiday", "workday")  # the calendar marks a clear: line removes
_TIME = re.compile(r"^(?:(" + _DATE + r")\s+)?(?:(\d{1,2}:\d{2})\s+)?(" + _DUR + r")\s+([A-Za-z][A-Za-z0-9]{1,9}-\d+)\s*:?\s*(.*)$", re.I)
# `untime: [day] [HH:MM] [duration] KEY [anything]`: removes that day's time: entries of KEY with that start and
# duration (each only when given), so the time: line itself with "un" in front removes it
_UNTIME = re.compile(r"^(?:(" + _DATE + r")\s+)?(?:(\d{1,2}:\d{2})\s+)?(?:(" + _DUR + r")\s+)?([A-Za-z][A-Za-z0-9]{1,9}-\d+)"
                     r"(?:\b.*)?$", re.I)
# `active: [day] [HH:MM] KEY [in <worktree>]`: the worktree scopes the pick to that working context (/cg:log adds the
# folder it runs in); without it the pick applies to every context of the day
_ACTIVE = re.compile(r"^(?:(" + _DATE + r")\s+)?(?:(\d{1,2}:\d{2})\s+)?([A-Za-z][A-Za-z0-9]{1,9}-\d+)"
                     r"(?:\s+in\s+(\S.*?))?\s*$")
MAX_RANGE_DAYS = 62  # a leave: / holiday: … range covers at most this many days


def parse_dur(s):
    s = s.lower().replace(" ", "")
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+)m)?", s)
    if not m or not (m.group(1) or m.group(2)):
        return None
    return int(round(float(m.group(1) or 0) * 60)) + int(m.group(2) or 0)


def _date(s):
    """A real calendar date "YYYY-MM-DD" -> its ISO text; ValueError("<s> is not a date") otherwise (2026-02-30)."""
    try:
        return _dt.date.fromisoformat(s).isoformat()
    except (TypeError, ValueError):
        raise ValueError("%s is not a date" % s)


def _dates(spec):
    """"<day>[ .. <day>] [name]" -> ([days], name); (None, spec) when it does not start with a date. Spaces around
    ".." are fine. ValueError (with the reason) for an impossible date, a range that ends before it starts or one
    longer than MAX_RANGE_DAYS."""
    spec = spec.strip()
    m = re.match(r"(" + _DATE + r")(?:\s*\.\.\s*(" + _DATE + r"))?(?=\s|$)", spec)
    if not m:
        return None, spec
    a = _dt.date.fromisoformat(_date(m.group(1)))
    b = _dt.date.fromisoformat(_date(m.group(2))) if m.group(2) else a
    if b < a:
        raise ValueError("the range %s ends before it starts" % m.group(0))
    if (b - a).days >= MAX_RANGE_DAYS:
        raise ValueError("the range %s is longer than %d days" % (m.group(0), MAX_RANGE_DAYS))
    out = [(a + _dt.timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]  # never steps past b (9999-12-31)
    return out, spec[m.end():].strip()


def _invalid(line, reason):
    return {"kind": "invalid", "line": line, "reason": reason}


def _clock_and_day(line, day, start, today):
    """Checks shared by time:, untime: and active: -> (day, start, None) or (None, None, the invalid directive)."""
    try:
        day = _date(day) if day else today
    except ValueError as ex:
        return None, None, _invalid(line, str(ex))
    if start and not hhmm_ok(start):
        return None, None, _invalid(line, "%s is not a clock time (00:00 to 23:59)" % start)
    return day, start and start.zfill(5), None


def parse_directive(line, today):
    """One inbox line -> {kind, days:[...], ...} or None. `today` = current work day (for a time: line without date).
    A line that names a directive but can't be used -> {"kind": "invalid", "line", "reason"}: an impossible date or
    range, a start that is not a clock time, or a duration of 0 or over MAX_MINUTES (16h)."""
    m = DIRECTIVE.match(line or "")
    if not m:
        return None
    kind, rest = m.group(1).lower(), m.group(2).strip()
    if kind == "time":
        t = _TIME.match(rest)
        if not t:
            return _invalid(line, "a time: line is [day] [HH:MM] <duration> <KEY> <what you did>")
        day, start, bad = _clock_and_day(line, t.group(1), t.group(2), today)
        if bad:
            return bad
        minutes = parse_dur(t.group(3))
        if not minutes or minutes > MAX_MINUTES:
            return _invalid(line, "the duration must be more than 0 and at most %s" % jira_dur(MAX_MINUTES))
        return {"kind": "time", "days": [day], "start": start, "minutes": minutes, "ticket": t.group(4).upper(),
                "text": t.group(5).strip()}
    if kind == "untime":  # removes time: entries (yours or ones the extraction found)
        t = _UNTIME.match(rest)
        if not t:
            return _invalid(line, "an untime: line is [day] [HH:MM] [duration] <KEY>")
        day, start, bad = _clock_and_day(line, t.group(1), t.group(2), today)
        if bad:
            return bad
        minutes = parse_dur(t.group(3)) if t.group(3) else None
        if t.group(3) and not minutes:
            return _invalid(line, "the duration must be more than 0")
        return {"kind": "untime", "days": [day], "start": start, "minutes": minutes, "ticket": t.group(4).upper()}
    if kind == "active":  # your pick of the active In Development ticket (worklogattr), from that time on
        t = _ACTIVE.match(rest)
        if not t:
            return _invalid(line, "an active: line is [day] [HH:MM] <KEY> [in <folder>]")
        day, start, bad = _clock_and_day(line, t.group(1), t.group(2), today)
        if bad:
            return bad
        return {"kind": "active", "days": [day], "start": start, "ticket": t.group(3).upper(),
                "ctx": (t.group(4) or "").strip() or None}
    try:
        days, tail = _dates(rest)
    except ValueError as ex:
        return _invalid(line, str(ex))
    if not days:
        return _invalid(line, "%s: needs a day as YYYY-MM-DD (or a range like 2026-10-20..2026-10-22)" % kind)
    return {"kind": kind, "days": days, "name": tail}


def untime_matches(d, entry):
    """Does this removal match an entry on the same work day? Start and duration are optional filters."""
    return (isinstance(entry, dict) and str(entry.get("ticket") or "").upper() == d["ticket"]
            and (not d.get("start") or str(entry.get("start") or "").zfill(5) == d["start"])
            and (not d.get("minutes") or int(entry.get("minutes") or 0) == d["minutes"]))


def apply_directive(cal, d):
    """Update data/calendar.json content (dict) with a parsed directive. Returns the days it affects ([] for an
    untime: line that matched no entry)."""
    for k in ("leave", "half_day", "holiday", "workday", "time"):
        cal.setdefault(k, {})
    kind = d["kind"]
    if kind == "active":
        lst = cal.setdefault("active", {}).setdefault(d["days"][0], [])
        rec = {"ticket": d["ticket"], "start": d.get("start")}
        if d.get("ctx"):
            rec["ctx"] = d["ctx"]
        if rec not in lst:
            lst.append(rec)
    elif kind == "time":
        day = d["days"][0]
        lst = cal["time"].setdefault(day, [])
        rec = {"ticket": d["ticket"], "start": d.get("start"), "minutes": d["minutes"], "text": d["text"]}
        if rec not in lst:
            lst.append(rec)
    elif kind == "untime":  # the day's time: entries of that ticket, with that start and duration when given
        day = d["days"][0]
        lst = cal["time"].get(day) or []

        keep = [r for r in lst if not untime_matches(d, r)]
        if len(keep) == len(lst):
            return []  # nothing matched: no day changed
        if keep:
            cal["time"][day] = keep
        else:
            cal["time"].pop(day, None)
    elif kind in ("leave", "half-day", "holiday", "workday"):
        key = kind.replace("-", "_")
        for day in d["days"]:
            for other in MARKS:  # one mark per day: the newest line wins
                cal[other].pop(day, None)
            cal[key][day] = d.get("name") or True
    elif kind == "clear":  # undo a mark; time: entries stay (they are hours you logged, not a mark)
        for day in d["days"]:
            for k in MARKS:
                cal[k].pop(day, None)
    return d["days"]


def day_kind(day, cal, ts):
    """'workday' | 'half_day' | 'leave' | 'holiday' | 'weekend'."""
    cal = cal or {}
    if day in (cal.get("leave") or {}):
        return "leave"
    if day in (cal.get("holiday") or {}):
        return "holiday"
    if day in (cal.get("half_day") or {}):
        return "half_day"
    wd = WEEKDAYS[_dt.date.fromisoformat(day).weekday()]
    if day in (cal.get("workday") or {}) or wd in ts["workdays"]:
        return "workday"
    return "weekend"


TAGS = {"workday": "", "half_day": "half day", "weekend": "weekend", "holiday": "holiday", "leave": "leave day"}


# --------------------------------------------------------------------------- compose a day

def _start_ok(day, m):
    """A stored time: entry's start is a real clock time. One that is not (24:00, typed into the calendar by hand) is
    logged and dropped, so the entry counts without a start instead of breaking the day's message."""
    if hhmm_ok(m.get("start")):
        return True
    from . import common
    common.log("agent", "time: entry of %s on %s has start %r, which is not a clock time; it counts without a start"
               % (m.get("ticket"), day, m.get("start")))
    m["start"] = None
    return False


def compose(day, send_day, blocks, manual, cal, ts, already=None, correction=False, describe=None, unassigned_minutes=0,
            placeholders=(), measured=False, held=None):
    """Compose the real worklog. `measured` indicates Jira-aware allocation, not permission to pad other days.
    Without it the observed ticket is an estimate of ownership. Its time still comes only from its own intervals.
    `unassigned_minutes` is for retained totals when the underlying intervals are no longer available."""
    if placeholders:
        ph = {str(p).upper() for p in placeholders}
        blocks = [b for b in blocks if str(b.get("ticket") or "").upper() not in ph]
        manual = [m for m in manual if str(m.get("ticket") or "").upper() not in ph]
    return compose_measured(day, send_day, blocks, manual, cal, ts, already, correction, describe, held or [],
                            unassigned_minutes=unassigned_minutes, attributed=measured)


def estimate(day, send_day, blocks, manual, cal, ts, already=None, correction=False, describe=None, unassigned_minutes=0):
    """Legacy target-based planning layout, kept separate from the preview, sender and postable draft."""
    kind = day_kind(day, cal, ts)
    step = int(ts["step_minutes"])
    unassigned_ticket = ts["unassigned_time"] if ts.get("unassigned_time") not in (None, "", "distribute") else None
    tracked = {}
    for b in blocks:
        if b.get("ticket") or unassigned_ticket:
            t = b.get("ticket") or unassigned_ticket
            tracked[t] = tracked.get(t, 0) + b["minutes"]
    for m in manual:
        tracked[m["ticket"]] = tracked.get(m["ticket"], 0) + m["minutes"]
    unassigned = 0 if unassigned_ticket else sum(b["minutes"] for b in blocks if not b.get("ticket"))
    unassigned += unassigned_minutes
    have = any(v > 0 for v in tracked.values())
    tag = TAGS[kind]
    hours = day_minutes(ts)
    if kind == "leave" and not have:
        if ts.get("leave_ticket"):
            manual = [{"ticket": ts["leave_ticket"], "minutes": hours, "text": "Leave"}]
            tracked = {}
            have, padded, target = True, False, hours
        else:
            return {"kind": "none", "reason": "leave"}
    elif kind in ("weekend", "holiday", "leave"):
        if not have:
            return {"kind": "none", "reason": kind}
        target = int(round(sum(tracked.values()) / step)) * step
        padded = False
        if target <= 0:
            return {"kind": "none", "reason": kind + " (under %d min)" % (step // 2)}
    else:
        if not have:
            return {"kind": "nudge", "text": nudge(day, send_day, ts.get("example_ticket") or "ABC-1234")}
        target = hours // 2 if kind == "half_day" else hours
        padded = True
    full_target = target
    already = [(t, m) for t, m in (already or []) if m > 0]
    target -= sum(m for _, m in already)
    for m in manual:
        if m.get("start") and _start_ok(day, m):
            m["start_dt"] = _dt.datetime.combine(_dt.date.fromisoformat(day), _dt.time(*map(int, m["start"].split(":")))).astimezone()
    if target <= 0:
        note = closing_note([], {}, False, "", already) + " That covers the full %s, so there is nothing left to log." % (
            jira_dur(full_target))
        return {"kind": "message", "text": header(day, send_day, tag, correction) + "\n\n" + note, "entries": [], "note": note}
    manual = _less_already(blocks, manual, already, unassigned_ticket)
    entries = allocate(blocks, manual, target, step, int(ts["max_entries"]), unassigned_ticket)
    if not entries:  # e.g. a weekend with only slivers of ticket time: every block rounds below one step
        return {"kind": "none", "reason": "%s (no ticket block reaches %d min)" % (kind, step)}
    auto = [e for e in entries if not e.get("manual")]
    off = target - sum(e["minutes"] for e in entries)
    if padded and off:  # e.g. half of 7h 30m, or a 45m time: line: the largest entry evens the day out
        big = max(auto, key=lambda e: e["minutes"]) if auto else None
        if big and big["minutes"] + off >= step:  # never below one step: else the entries stay and the note says so
            big["minutes"] += off
            off = 0
    layout(entries, ts["day_start"], ts["lunch"], with_lunch=target > 240)
    if describe:
        describe(entries)
    for e in entries:
        if e.get("manual"):
            e["desc"] = e.get("text") or e.get("desc") or ""
    label = jira_dur(full_target)
    note = closing_note(entries, tracked, padded, label, already, int(ts["stretch_note_below_minutes"]), unassigned)
    if padded and off:
        who = ("your time: entries stay as written, and no other entry" if any(e.get("manual") for e in entries)
               else "no entry")
        note = (note + " " if note else "") + (
            "These entries come to %s, not the %s to log: %s can take the difference without going below %s."
            % (jira_dur(target - off), jira_dur(target), who, jira_dur(step)))
    text = render_message(header(day, send_day, tag, correction), entries, note)
    return {"kind": "message", "text": text, "entries": entries, "note": note, "target": full_target, "measured": False,
            "tracked": {k: round(v) for k, v in tracked.items()}, "unassigned": round(unassigned), "day_kind": kind}


def daily_target(kind, ts):
    full = day_minutes(ts)
    return {"workday": full, "extra_workday": full, "half_day": full // 2}.get(kind, 0)


def compose_measured(day, send_day, blocks, manual, cal, ts, already=None, correction=False, describe=None, held=(),
                     *, unassigned_minutes=0, attributed=True):
    """The entries use recorded minutes (measured_entries), one
    per ticket, plus your manual entries; the closing note says how much tracked time is in them and what was kept
    out and why. A leave day with leave_ticket set still gets its leave entry."""
    kind = day_kind(day, cal, ts)
    tag = TAGS[kind]
    tracked = {}
    for b in blocks:
        if b.get("ticket"):
            tracked[b["ticket"]] = tracked.get(b["ticket"], 0) + b["minutes"]
    for m in manual:
        tracked[m["ticket"]] = tracked.get(m["ticket"], 0) + m["minutes"]
    have = any(v > 0 for v in tracked.values())
    if kind == "leave" and not have and ts.get("leave_ticket"):
        manual = [{"ticket": ts["leave_ticket"], "minutes": day_minutes(ts), "text": "Leave"}]
    elif not have and not held and not unassigned_minutes and not any(
            not b.get("ticket") and b.get("minutes", 0) > 0 for b in blocks):
        if kind == "workday" or kind == "half_day":
            return {"kind": "nudge", "text": nudge(day, send_day, ts.get("example_ticket") or "ABC-1234")}
        return {"kind": "none", "reason": kind}
    for m in manual:
        if m.get("start") and _start_ok(day, m):
            m["start_dt"] = at_clock(day, m["start"], ts)
    already = [(t, m) for t, m in (already or []) if m > 0]
    gross, remaining = {}, []
    entries = measured_entries(blocks, manual, already, gross=gross, unassigned=remaining)
    unassigned = round(sum(remaining) + unassigned_minutes)
    for e in entries:
        e["start_hhmm"] = clock(e["start"].hour * 60 + e["start"].minute) if e.get("start") else ts["day_start"]
    if describe and entries:
        describe(entries)
    for e in entries:
        if e.get("manual"):
            e["desc"] = e.get("text") or e.get("desc") or ""
    total = sum(e["minutes"] for e in entries)
    parts = []
    if already:
        parts.append("Already in Jira: %s." % and_list("%s %s" % (t, jira_dur(m)) for t, m in already))
    if entries and not attributed:
        parts.append("Recorded time and manual entries total %s. Jira attribution is off. Check the ticket assignments."
                     % jira_dur(total))
    else:
        parts.append("These entries carry measured time only (%s in all)." % tracked_dur(total) if entries else
                     "No time is ready for a Jira entry yet.")
    if unassigned:
        parts.append("%s tracked without a ticket. Review it in the Worklog inbox." % jira_dur(unassigned))
    from .worklogattr import note_text
    nt = note_text(held)
    if nt:
        parts.append(nt)
    note = " ".join(parts)
    text = render_message(header(day, send_day, tag, correction), entries, note)
    return {"kind": "message", "text": text, "entries": entries, "note": note, "target": daily_target(kind, ts), "measured": True,
            "held": list(held or []), "tracked": {k: round(v) for k, v in tracked.items()}, "unassigned": unassigned,
            "day_kind": kind, "gross": gross,
            # Keep the original window even when Jira already covers part or all of the manual entry.
            "manual_windows": [(m["ticket"], m["start_dt"].isoformat(), int(m["minutes"]))
                               for m in manual if m.get("start_dt")]}
