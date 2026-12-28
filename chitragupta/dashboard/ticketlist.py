"""Scoped ticket lookups for Quick find and the paged Tickets table.

The worklog stores one JSON file per ticket. Scan metadata on every request, but decode
only changed files. Keep projections for one home/profile, never whole ticket records.
A palette read doesn't build table rows, planner cards or delivery summaries.
"""
from collections import Counter
from dataclasses import dataclass
import datetime as dt
import heapq
import os
import re
import threading

from .. import common, companionplanning, companionviews, profile, store
from . import api, ticketmap


@dataclass(frozen=True, slots=True)
class _Entry:
    stamp: tuple
    scope: dict
    parent: str
    title: str
    last: str
    row: dict | None
    legacy: bool


_lock = threading.Lock()
_generation = None
_entries = {}


def _identity(cfg):
    policy = profile.Policy(cfg)
    return (common.home(), profile.signature(cfg), policy.jira_binding(), sorted(policy.p["include"].items()),
            tuple(cfg.get("ticket_prefixes") or ()))


def _entry(key, tk, stamp, policy, done, prefixes, table):
    scope = policy.ticket_scope(key, tk)
    parent = (tk.get("jira") or {}).get("parent")
    row, legacy = None, False
    if table:
        row = api.ticket_fields(key, tk)
        row.update(counts=api.list_counts(tk), status_stage=ticketmap.stage_of(row["status"], done),
                   alerts=api._alerts(tk), reminders=api._reminders(tk))
        legacy = companionplanning.legacy_work({"key": key, "branches": api._linked_branches(tk)}, tk, prefixes)
    return _Entry(stamp, scope, parent, store.display_title(tk), tk.get("last") or "", row, legacy)


def _snapshot(cfg, generation, table):
    """Copy-on-refresh. Never mutate a snapshot while another request filters or sorts it."""
    global _generation, _entries
    policy = profile.Policy(cfg)
    done = set(profile.progress_settings(cfg)["done_statuses"])
    prefixes = cfg.get("ticket_prefixes") or ()
    current = {}
    with _lock:
        old = _entries if generation == _generation else {}
        try:
            with os.scandir(common.hp("data", "tickets")) as files:
                for file in files:
                    key = file.name[:-5]
                    if not file.name.endswith(".json") or not api.TICKET_RE.fullmatch(key):
                        continue
                    try:
                        st = file.stat()
                    except OSError:
                        continue
                    stamp = (st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_ino)
                    item = old.get(key)
                    if not item or item.stamp != stamp or (table and item.row is None):
                        tk = common.read_json(file.path)
                        if not isinstance(tk, dict) or not tk:
                            continue
                        item = _entry(key, tk, stamp, policy, done, prefixes, table)
                    current[key] = item
        except OSError:
            current.clear()
        _generation, _entries = generation, current
    # Preserve the same context reason as the full list when siblings share a parent.
    children = sorted(k for k, v in current.items() if v.parent)
    scopes = profile.with_parents({k: v.scope for k, v in current.items()}, {k: current[k].parent for k in children})
    return current, {k: s for k, s in scopes.items() if s["visible"]}


def _palette(entries, scope, query):
    words = query.casefold().split()

    def matches(key):
        text = (key + " " + entries[key].title).casefold()
        return all(w in text for w in words)

    pool = filter(matches, scope) if words else scope
    keys = heapq.nlargest(8 if words else 5, pool, key=lambda k: (entries[k].last, k))
    return {"tickets": [{"key": k, "title": entries[k].title} for k in keys]}


def _facets(rows, tasks):
    def options(values):
        return sorted(Counter(values).items(), key=lambda pair: (-pair[1], pair[0].casefold(), pair[0]))

    groups = Counter(c["group"] for c in tasks.values())
    return {"statuses": options(r["status"] or "No status" for r in rows),
            "repos": options(repo for r in rows for repo in set(r["repos"])),
            "phases": dict(Counter(r["status_stage"] for r in rows)),
            "groups": [{"id": k, "label": label, "count": groups[k]} for k, label in companionviews.GROUP_LABELS.items()]}


def _order(row, column, task):
    if column == "title":
        return (row["title"] or row["title_hint"] or row["key"]).casefold()
    if column == "checkpoint":
        if not task:
            return "2" + row["status"]
        return "0" + task["blockers"][0] if task["blockers"] else "1" + task["group_label"]
    if column == "next":
        return task["action"] if task else ""
    if column in ("findings", "requests"):
        return row["counts"][column]
    return row[column]


def _newest(row):
    project, number = row["key"].split("-")
    return row["first"], project, int(number), row["key"]


def _present(row, scope, task):
    item = dict(row, scope={k: scope[k] for k in ("current", "basis", "reason")},
                ownership={k: scope[k] for k in ("current", "state", "reason")})
    if task:
        # Only the returned page needs the reason's Jira priority and due date.
        rec = api.read_json_cached(common.hp("data", "jira", row["key"] + ".json"))
        rec = rec if isinstance(rec, dict) else {}
        card = rec.get("card")
        jira = {"record": rec, "card": card if isinstance(card, dict) else {}}
        _, _, why = companionplanning.task_reason(row, task["stage"], task["blockers"], jira)
        item["task"] = dict(task, why=companionviews.scrub(why))
    return item


def _number(value, name, maximum):
    if not re.fullmatch(r"[0-9]{1,9}", value) or not 1 <= int(value) <= maximum:
        raise ValueError("invalid " + name)
    return int(value)


def _table(cfg, generation, p):
    page = _number(p.get("page", "1"), "page", 999999999)
    size = _number(p.get("page_size", "50"), "page size", 100)
    column, _, direction = p.get("sort", "").partition(":")
    if p.get("sort") and (column not in ("title", "checkpoint", "next", "status", "last", "minutes",
                                         "findings", "requests", "key") or direction not in ("asc", "desc")):
        raise ValueError("invalid sort")
    for name, choices in (("mine", ("1", "history", "context")), ("phase", ticketmap.STAGES),
                          ("since", ("7", "30", "90")), ("alerts", ("1",)), ("stage", companionviews.GROUP_LABELS)):
        if p.get(name) and p[name] not in choices:
            raise ValueError("invalid " + name)
    since = (common.now().date() - dt.timedelta(days=int(p["since"]))).isoformat() if p.get("since") else ""
    query = p.get("q", "")[:200].strip().casefold()
    entries, scope = _snapshot(cfg, generation, True)
    tasks = companionviews.ticket_tasks(cfg, scope, {k for k in scope if entries[k].legacy})
    rows = [entries[k].row for k in scope]

    def matches(row):
        key = row["key"]
        s = scope[key]
        if query and query not in " ".join((key, row["title"], row["title_hint"], row["tldr"])).casefold():
            return False
        mine = p.get("mine")
        if mine and not (s["current"] if mine == "1" else s["basis"] == mine):
            return False
        if p.get("phase") and p["phase"] != row["status_stage"]:
            return False
        if p.get("status") and p["status"] != (row["status"] or "No status"):
            return False
        if p.get("repo") and p["repo"] not in row["repos"]:
            return False
        if p.get("alerts") and (not row["alerts"] or s["state"] in ("other", "reassigned")):
            return False
        if p.get("stage") and tasks.get(key, {}).get("group") != p["stage"]:
            return False
        return row["last"] >= since

    selected = sorted(filter(matches, rows), key=_newest, reverse=True)
    if column:  # stable tie-breaker: newest first, including numeric issue order
        selected.sort(key=lambda r: _order(r, column, tasks.get(r["key"])), reverse=direction == "desc")
    total = len(selected)
    pages = max(1, (total + size - 1) // size)
    page = min(page, pages)
    start = (page - 1) * size
    items = [_present(r, scope[r["key"]], tasks.get(r["key"])) for r in selected[start:start + size]]
    return {"tickets": items, "count": len(items), "total": total, "visible": len(rows),
            "page": page, "page_size": size, "pages": pages, "facets": _facets(rows, tasks),
            "releases": api.releases_enabled(cfg)}


def read(cfg, params):
    generation = _identity(cfg)
    if params.get("view") == "palette":
        entries, scope = _snapshot(cfg, generation, False)
        result = _palette(entries, scope, params.get("q", "")[:200])
    elif params.get("view", "list") == "list":
        result = _table(cfg, generation, params)
    else:
        raise ValueError("unknown ticket view")
    if generation != _identity(common.load_config()):
        raise PermissionError("profile changed during read; reload")
    return result
