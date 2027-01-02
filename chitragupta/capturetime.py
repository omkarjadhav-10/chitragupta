"""Project one day of attributed events onto saved day and ticket slots. The caller owns the checkpoint."""
from . import common, store as storemod, timesheet


def spans(day, evs, cfg, detail=False):
    def key(e):  # a turn without a ticket counts for its repo/branch group (never for time-only rows)
        if e.get("_t") or e.get("_time"):
            return e.get("_t")
        return ("other", storemod.group_key(e.get("repo_root"), e.get("branch")))
    return timesheet.captured(evs, cfg, common.day_bounds(day, cfg),
                              (lambda e: (key(e), e)) if detail else key)


def apply_rollup(day, evs, cfg, store, ensure_slot):
    dd = store.day(day)
    per_t, where, repos, branches = {}, {}, {}, {}
    for ev in evs:
        ts = common.parse_ts(ev.get("ts"))
        t = ev.get("_t")
        if ts and t and ev.get("event") not in ("session-start", "session-end"):
            per_t[t] = min(ts, per_t.get(t, ts))
            if ev.get("repo_root"):
                repos.setdefault(t, ev["repo_root"])
            if ev.get("branch"):
                branches.setdefault(t, ev["branch"])
            where.setdefault(t, set()).add(storemod.group_key(ev.get("repo_root"), ev.get("branch")))

    intervals = spans(day, evs, cfg)
    mins = timesheet.rounded_minutes(timesheet.union_minutes(intervals))
    changed = False
    for t, slot in dd["tickets"].items():  # recomputed from raw: a ticket that lost its turns loses its time
        if t not in per_t and slot.get("minutes"):
            changed = True
            slot["minutes"] = 0
            tl = store.ticket(t)["timeline"].get(day)
            if tl:
                tl["minutes"] = 0
            store.touch_ticket(t)
    for t, first in per_t.items():
        slot = ensure_slot(day, t, repos.get(t), branches.get(t))
        minutes, places = mins.get(t, 0), sorted(where.get(t, []))
        if slot.get("minutes") != minutes or slot.get("where") != places or "first_time" not in slot:
            changed = True
        slot["minutes"], slot["where"] = minutes, places
        slot.setdefault("first_time", first.strftime("%H:%M"))
        tk = store.ticket(t)
        tl = tk["timeline"].setdefault(day, {"minutes": 0, "line": ""})
        tl["minutes"] = slot["minutes"]
        if not tl.get("line"):
            tl["line"] = "worked in " + ", ".join(slot["where"])
        store.touch_ticket(t)
    for k, m in mins.items():
        if isinstance(k, tuple) and m >= 1:
            slot = dd["other"].setdefault(k[1], {"minutes": 0, "items": {}, "queries": {}, "apis": {}, "tables": {},
                                                 "integrations": {}, "files_changed": [], "what_i_did": []})
            changed |= slot.get("minutes") != m
            slot["minutes"] = m
    for g, slot in (dd.get("other") or {}).items():  # a group that lost its time (it moved to a ticket) has none
        if isinstance(slot, dict) and slot.get("minutes") and mins.get(("other", g), 0) < 1:
            changed = True
            slot["minutes"] = 0
    if changed:
        store.touch_day(day)
