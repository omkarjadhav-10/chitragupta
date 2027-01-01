"""Home's assigned tickets for the page: the saved list, read only. The schedule, the check of Jira and the planner
requests are in assignment_sync.py; only an explicit request can advance a check."""
from .. import assignment_sync


def view(cfg, now):
    from .api import read_json_cached
    return assignment_sync.view(cfg, now, read=read_json_cached)


def watch_paths(read):
    """The files the list is made of besides the tickets: the saved list, your requests, the pause switch and the Jira
    cards of its tickets (a card can be read before its ticket exists here)."""
    import os
    from .. import common, store
    yield assignment_sync.path()
    yield assignment_sync.refresh_path()
    yield common.wl("PAUSED")
    folder = assignment_sync.requests_dir()
    for fn in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        yield os.path.join(folder, fn)
    saved = read(assignment_sync.path(), {})
    rows = saved.get("rows") if isinstance(saved, dict) else None
    for row in rows[:assignment_sync.MAX_ROWS] if isinstance(rows, list) else []:
        key = row.get("key") if isinstance(row, dict) else None
        if isinstance(key, str) and store.TICKET_RX.fullmatch(key):
            yield common.hp("data", "jira", key + ".json")
