"""Calendar, timesheet and CSV projections from the shared daily reader."""
import csv
import datetime as _dt
import io
import re

from .. import common, store
from .readcache import read_json_cached


def day_data(day):
    return read_json_cached(common.hp("data", "days", day[:4], day + ".json"))


def _title(key):
    tk = read_json_cached(common.hp("data", "tickets", key + ".json"))
    return store.display_title(tk or {})


def _iso_week(day):
    y, w, _ = _dt.date.fromisoformat(day).isocalendar()
    return "%04d-W%02d" % (y, w)


def _period(day, period):
    return _iso_week(day) if period == "week" else day[:7]


def calendar_days(cal=None, *, manual_limit=None):
    cal = cal if cal is not None else read_json_cached(common.hp("data", "calendar.json"))
    out = []
    for kind in ("leave", "half_day", "holiday", "workday"):
        for day, name in sorted(((cal or {}).get(kind) or {}).items()):
            out.append({"date": day, "kind": kind, "name": name if isinstance(name, str) else ""})
    manual = []
    out.sort(key=lambda r: r["date"], reverse=True)
    if manual_limit == 0:
        return out, manual
    for day, lst in sorted(((cal or {}).get("time") or {}).items(), reverse=True):
        for m in lst or []:
            manual.append({"date": day, "ticket": m.get("ticket"), "start": m.get("start"), "minutes": m.get("minutes"),
                           "text": m.get("text")})
            if manual_limit is not None and len(manual) >= manual_limit:
                return out, manual
    return out, manual


PERIOD_KEY = {"week": re.compile(r"^\d{4}-W(0[1-9]|[1-4]\d|5[0-3])$"), "month": re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")}


def timesheet(period="week", limit=12, cfg=None, only=None):
    """Minutes per ticket per ISO week (YYYY-Www) or month (YYYY-MM), newest `limit` periods; calendar entries.
    `only` (a YYYY-Www or YYYY-MM key of that period kind) keeps just that one period, recorded or not; ValueError
    when it doesn't match the period kind."""
    period = "month" if period == "month" else "week"
    if only is not None and not PERIOD_KEY[period].match(str(only)):
        raise ValueError("bad %s (%s)" % (period, "YYYY-Www" if period == "week" else "YYYY-MM"))
    from ..timeviews import DayTotals
    titles = {}
    cal = read_json_cached(common.hp("data", "calendar.json")) or {}
    cal_rows, manual = calendar_days(cal, manual_limit=50)
    reader = DayTotals(cfg or common.load_config(), cal)
    dates, periods = [], []
    if only and period == "month":
        candidates = reader.dates(only + "-01", only + "-31")
    elif only:
        try:
            monday = _dt.date.fromisocalendar(int(only[:4]), int(only[-2:]), 1)
            sunday = min(monday.toordinal() + 6, _dt.date.max.toordinal())
            candidates = reader.dates(monday.isoformat(), _dt.date.fromordinal(sunday).isoformat())
        except ValueError:
            candidates = ()  # preserve the empty report for a nonexistent week 53
    else:
        candidates = reader.dates()
    for day in candidates:
        p = _period(day, period)
        if only and p != only:
            continue
        if not periods or periods[-1] != p:
            if len(periods) >= max(1, int(limit)):
                break
            periods.append(p)
        dates.append(day)
    if only:
        periods = [only]
    per, warnings = reader.periods(dates, lambda d: _period(d, period), day_data)
    keys = sorted({k for p in periods for k in per.get(p, {})}, key=lambda k: (k == "", k))
    for k in keys:
        if k:
            titles[k] = _title(k)
    rows = []
    for k in keys:
        cells = {p: per.get(p, {}).get(k, 0) for p in periods}
        rows.append({"ticket": k, "title": titles.get(k, "") if k else "Other work (no ticket)", "minutes": cells,
                     "total": sum(cells.values())})
    rows.sort(key=lambda r: (r["ticket"] == "", -r["total"], r["ticket"]))
    totals = {p: sum(per.get(p, {}).values()) for p in periods}
    in_range = [c for c in cal_rows if periods and _period(c["date"], period) in periods]
    return {"period": period, "periods": periods, "rows": rows, "totals": totals,
            "calendar": in_range if periods else cal_rows[:30], "manual": manual, "time_warnings": warnings}


def timesheet_csv(period="week", limit=104, only=None):
    """The timesheet in long format; `only` limits it to one week or month (see timesheet())."""
    ts = timesheet(period, limit, only=only)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["period", "ticket", "title", "minutes", "hours"])
    for p in sorted(ts["periods"]):
        for r in ts["rows"]:
            m = r["minutes"].get(p, 0)
            if m:
                w.writerow([p, r["ticket"] or "(no ticket)", _csv_safe(r["title"]), m, "%.2f" % (m / 60.0)])
    for c in sorted(ts["calendar"], key=lambda c: c["date"]):
        w.writerow([c["date"], "(%s)" % c["kind"].replace("_", " "), _csv_safe(c["name"]), "", ""])
    return buf.getvalue()


def _csv_safe(s):
    """Keep spreadsheet apps from treating a cell as a formula."""
    s = s or ""
    return ("'" + s) if s[:1] in ("=", "+", "-", "@") else s


# --------------------------------------------------------------------------- calendar (year heatmap)

CALENDAR_MAX_DAYS = 400
CALENDAR_MAX_TITLES = 200  # a week or month names its tickets; a year-long range leaves the titles out


def _date_arg(s, name):
    try:
        return _dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        raise ValueError("bad %s date (YYYY-MM-DD): %r" % (name, str(s)[:40]))


def calendar(frm=None, to=None, cfg=None):
    """Minutes per day and per ticket with each day's kind and target, for a year heatmap, plus `titles` (ticket ->
    title, for up to 200 tickets in the range). Default range: the 365 days ending today; longer ranges keep their
    last 400 days. ValueError on a malformed or reversed range.
    kind: workday | weekend | leave | half_day | holiday | extra_workday (a calendar `workday:` on a day off)."""
    from .. import timesheet as T
    cfg = cfg or common.load_config()
    end = _date_arg(to, "to") if to else _dt.date.fromisoformat(common.workday(common.now(), cfg))
    start = _date_arg(frm, "from") if frm else end - _dt.timedelta(days=364)
    if start > end:
        raise ValueError("from is after to")
    start = max(start, end - _dt.timedelta(days=CALENDAR_MAX_DAYS - 1))
    ts = T.settings(cfg)
    hours = T.day_minutes(ts) / 60.0
    cal = read_json_cached(common.hp("data", "calendar.json")) or {}
    from ..timeviews import DayTotals
    reader = DayTotals(cfg, cal)
    days = []
    d = start
    while d <= end:
        iso = d.isoformat()
        per, info = reader.day(iso, day_data(iso))
        other = per.pop("", 0)
        kind = T.day_kind(iso, cal, ts)
        note = ""
        for src in ("leave", "holiday", "half_day", "workday"):
            v = (cal.get(src) or {}).get(iso)
            if v is not None:
                note = v if isinstance(v, str) else ""
                break
        if kind == "workday" and iso in (cal.get("workday") or {}) and T.WEEKDAYS[d.weekday()] not in ts["workdays"]:
            kind = "extra_workday"
        target = T.daily_target(kind, ts)
        days.append({"date": iso, "minutes": sum(per.values()) + other, "tickets": {k: v for k, v in per.items() if v},
                     "kind": kind, "note": note, "target": target, **info})
        d += _dt.timedelta(days=1)
    keys = sorted({k for r in days for k in r["tickets"] if k})
    return {"from": start.isoformat(), "to": end.isoformat(), "hours_per_day": int(hours) if hours == int(hours) else hours,
            "workdays": list(ts.get("workdays") or []), "days": days,
            "titles": {k: _title(k) for k in keys} if len(keys) <= CALENDAR_MAX_TITLES else {}}
