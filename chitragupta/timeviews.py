"""Read daily records once per requested period. Raw sessions are needed only for timed corrections."""
import datetime as dt
import os
import re
from functools import lru_cache

from . import common, timeengine as engine, timesheet as T


def saved_minutes(dd):
    result = {k: int((v or {}).get("minutes") or 0) for k, v in (dd.get("tickets") or {}).items()}
    other = sum(int((v or {}).get("minutes") or 0) for v in (dd.get("other") or {}).values())
    if other:
        result[""] = other
    return result


def adjustments(day, rows, cfg):
    windows, additions = [], []
    for m in rows:
        if not isinstance(m, dict) or not m.get("ticket"):
            continue
        key, minutes = m["ticket"], max(0, int(m.get("minutes") or 0))
        if T.hhmm_ok(m.get("start")):
            a = common.workday_instant(day, m["start"], cfg)
            windows.append((a, a + dt.timedelta(minutes=minutes), key))
        else:
            additions.append((key, minutes))
    return windows, additions


class DayTotals:
    """A request owns one lazy reader and one calendar snapshot. No process-wide event cache."""
    def __init__(self, cfg, cal):
        self.cfg = cfg
        self.manual = cal.get("time") or {}
        self.rule = lru_cache(maxsize=128)(lambda path: common.capture_mode(path, cfg))

    def day(self, day, dd):
        saved = saved_minutes(dd or {})
        windows, additions = adjustments(day, self.manual.get(day) or (), self.cfg)
        spans = []
        if windows and sum(saved.values()) and os.path.isdir(common.wl("raw", day)):
            from .agent import read_day
            from .capturetime import spans as captured_spans
            spans = captured_spans(day, read_day(day, self.cfg, self.rule), self.cfg)
        return engine.combined(saved, spans, windows, additions)

    def periods(self, dates, period_of, read):
        per, warnings = {}, {}
        for day in dates:
            totals, info = self.day(day, read(day))
            if info["overlap_unknown"] or info["conflict_minutes"]:
                warnings[day] = info
            bucket = per.setdefault(period_of(day), {})
            for key, minutes in totals.items():
                bucket[key] = bucket.get(key, 0) + minutes
        return per, warnings

    def dates(self, start="", end="9999-12-31"):
        """List names only, skipping unrelated year folders and malformed manual dates."""
        root = common.hp("data", "days")
        by_year = {}
        for d in self.manual:
            if start <= d <= end:
                by_year.setdefault(d[:4], set()).add(d)
        if os.path.isdir(root):
            for year in os.listdir(root):
                if len(year) == 4 and year.isdigit() and start[:4] <= year <= end[:4]:
                    by_year.setdefault(year, set())
        for year, dates in sorted(by_year.items(), reverse=True):
            if not year.isdigit() or len(year) != 4:
                continue
            folder = os.path.join(root, year)
            if os.path.isdir(folder):
                dates.update(f[:-5] for f in os.listdir(folder) if f.endswith(".json") and f.startswith(year)
                             and start <= f[:-5] <= end)
            for d in sorted(dates, reverse=True):
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                    try:
                        dt.date.fromisoformat(d)
                    except ValueError:
                        continue
                    yield d
