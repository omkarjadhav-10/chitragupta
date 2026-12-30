"""Evidence Graph index: a derived, rebuildable SQLite file at <home>/.worklog/cache/evidence-graph.sqlite.

The store keeps rows; it does not know how a graph is built. Storage is per ticket (`PRIMARY KEY (ticket, id)`), so
a node two tickets share is stored once under each and every join is on `(ticket, id)`. Readers never write.
"""
import copy
import json
import os
import re
import sqlite3
import threading
import time
import traceback

from . import common, graphmodel
from .safety import paths

SCHEMA = 2    # the tables below
BUILDER = 2   # evidence identity changed; a bump rebuilds every ticket
DB_NAME = "evidence-graph.sqlite"
CALLER = "graphstore"

NODE_COLS = ("id", "type", "label", "lifecycle", "version", "repo_id", "location", "workflow", "observed_at",
             "source_ref", "attrs")
EDGE_COLS = ("id", "type", "src", "dst", "basis", "lifecycle", "scope", "confidence", "evidence_ref", "observed_at",
             "version", "workflow", "attrs", "generation")
STATUS_COLS = ("requirement", "workflow", "location", "revision", "alias", "ordinal", "status", "plan",
               "implementation", "verification", "detail")
SOURCE_COLS = ("sig", "content", "generation", "built_at", "profile_generation", "snapshot", "coverage")
_TABLES = (
    "CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)",
    "CREATE TABLE sources(ticket TEXT PRIMARY KEY, sig TEXT, content TEXT, generation INTEGER, built_at TEXT, "
    "profile_generation TEXT, snapshot TEXT, coverage TEXT)",
    "CREATE TABLE nodes(ticket TEXT, id TEXT, type TEXT, label TEXT, lifecycle TEXT, version TEXT, repo_id TEXT, "
    "location TEXT, workflow TEXT, observed_at TEXT, source_ref TEXT, attrs TEXT, generation INTEGER, "
    "PRIMARY KEY (ticket, id))",
    "CREATE TABLE edges(ticket TEXT, id TEXT, type TEXT, src TEXT, dst TEXT, basis TEXT, lifecycle TEXT, scope TEXT, "
    "confidence REAL, evidence_ref TEXT, observed_at TEXT, version TEXT, workflow TEXT, attrs TEXT, "
    "generation INTEGER, PRIMARY KEY (ticket, id))",
    "CREATE TABLE requirements(ticket TEXT, requirement TEXT, workflow TEXT, location TEXT, revision TEXT, "
    "alias TEXT, ordinal INTEGER, status TEXT, plan TEXT, implementation TEXT, verification TEXT, detail TEXT, "
    "PRIMARY KEY (ticket, requirement, workflow))",
    "CREATE INDEX nodes_type ON nodes(ticket, type)",
    "CREATE INDEX edges_type ON edges(ticket, type)",
    "CREATE INDEX edges_src ON edges(ticket, src)",
    "CREATE INDEX edges_dst ON edges(ticket, dst)",
)
# The few rows that can count as ambiguous or stale evidence, for `graphquery.Reader.flagged`: superset filters over the
# attributes as `_dump` stores them (compact, sorted keys). The reader decides on the decoded value.
FLAGGED_NODES = (
    "(type = 'ticket' OR lifecycle = 'source_missing' OR (type = 'test_run' AND (lifecycle = 'historical' "
    "OR instr(attrs, '\"different commit\"') OR instr(attrs, '\"ambiguous\"'))) "
    "OR instr(attrs, '\"identity_basis\":\"folder-name\"') OR instr(attrs, '\"identity_basis\":\"ambiguous\"'))")
FLAGGED_EDGES = ("(basis = 'inferred' OR instr(attrs, '\"ambiguous\":') "
                 "OR (type = 'SUPPORTED_BY' AND instr(attrs, '\"historical\"')))")
# Read indexes, added to an index file that lacks them without a rebuild (`_add_indexes`). Reads answer the same without
# them, slower, so an older file stays readable until the next sync.
_INDEXES = {"nodes_flagged": "CREATE INDEX nodes_flagged ON nodes(ticket) WHERE " + FLAGGED_NODES,
            "edges_flagged": "CREATE INDEX edges_flagged ON edges(ticket) WHERE " + FLAGGED_EDGES}
# Per thread: db path -> that thread's cached read-only connection. Never shared between threads: the dashboard serves
# requests on several threads at once, and one thread closing a connection another is still reading from deadlocks the
# whole process (the closer waits for SQLite's connection mutex while holding the GIL; the reader holds the mutex and
# waits for the GIL). A thread's connections go with its thread-local storage when the thread ends.
_LOCAL = threading.local()


def _read_cache():
    cache = getattr(_LOCAL, "cons", None)
    if cache is None:
        cache = _LOCAL.cons = {}
    return cache


def db_path():
    return common.wl("cache", DB_NAME)


def reset():
    """Close this thread's cached read connections (tests' cleanup; the writer before it replaces or deletes the
    file)."""
    cache = _read_cache()
    for con in list(cache.values()):
        try:
            con.close()
        except sqlite3.Error:
            pass
    cache.clear()


def _dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _create(con):
    """Drop whatever is there and create this SCHEMA's tables."""
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                               "AND name NOT LIKE 'sqlite%'").fetchall():
        con.execute('DROP TABLE IF EXISTS "%s"' % name.replace('"', '""'))
    for sql in _TABLES + tuple(_INDEXES.values()):
        con.execute(sql)
    con.executemany("INSERT INTO meta(k, v) VALUES (?, ?)", [("schema", str(SCHEMA)), ("builder", str(BUILDER)),
                                                            ("generation", "0"), ("built_at", common.now_iso())])


def _add_indexes(con):
    """Bring an index file from before `_INDEXES` (or with another definition) up to date, in one transaction."""
    have = dict(con.execute("SELECT name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL").fetchall())
    stale = [name for name in _INDEXES if have.get(name) != _INDEXES[name]]
    if not stale:
        return
    with con:
        con.execute("BEGIN IMMEDIATE")
        for name in stale:
            con.execute("DROP INDEX IF EXISTS " + name)
            con.execute(_INDEXES[name])


def meta(con):
    try:
        return dict(con.execute("SELECT k, v FROM meta").fetchall())
    except sqlite3.Error:
        return {}


def set_meta(con, **values):
    con.executemany("INSERT OR REPLACE INTO meta(k, v) VALUES (?, ?)", [(k, str(v)) for k, v in values.items()])


def _schema_ok(con):
    m = meta(con)
    return m.get("schema") == str(SCHEMA) and m.get("builder") == str(BUILDER)


def open_write(timeout=2.0):
    """The index file, ready for writing: created, recreated on a schema or builder change, replaced when damaged."""
    p = db_path()
    for attempt in (1, 2):
        con = paths.sqlite_connect(p, caller=CALLER, timeout=timeout)
        try:
            con.execute("PRAGMA synchronous = NORMAL")
            if not _schema_ok(con):
                reset()
                with con:
                    _create(con)
            _add_indexes(con)
            return con
        except sqlite3.OperationalError:   # locked or busy: another process holds it; never forced
            con.close()
            raise
        except sqlite3.DatabaseError:
            con.close()
            if attempt == 2:
                raise
            reset()
            for x in (p, p + "-journal"):   # a damaged cache: start over
                if os.path.exists(x):
                    paths.delete(x, caller=CALLER)


def open_read():
    """The index read-only (cached per home and per thread), or None when it is missing, damaged or on another
    schema."""
    p = db_path()
    cache = _read_cache()
    con = cache.pop(p, None)
    if not os.path.isfile(p):
        if con is not None:
            con.close()
        return None
    while True:
        fresh = con is None
        if fresh:
            try:
                con = paths.sqlite_connect(p, readonly=True, caller=CALLER)
            except sqlite3.Error:
                return None
        try:
            if _schema_ok(con):
                cache[p] = con
                return con
        except sqlite3.Error:
            pass
        con.close()
        con = None
        if fresh:   # a cached connection gets one reopen: the writer may have replaced the file
            return None


def _generation(con):
    return int(meta(con).get("generation") or 0)


def _stored(con, table, key):
    return dict(con.execute("SELECT id, version FROM %s WHERE ticket = ?" % table, (key,)).fetchall())


def _sync(con, table, cols, key, rows, generation):
    """Delete this ticket's rows that are gone, write those that are new or whose version changed."""
    have, changed = _stored(con, table, key), 0
    want = {}
    for row in rows:
        if row.get("ticket") != key:
            raise ValueError("row %s belongs to ticket %r, not %r" % (row.get("id"), row.get("ticket"), key))
        want[row["id"]] = row
    for gone in sorted(set(have) - set(want)):
        con.execute("DELETE FROM %s WHERE ticket = ? AND id = ?" % table, (key, gone))
        changed += 1
    names = [c for c in cols if c != "generation"]
    sql = "INSERT OR REPLACE INTO %s(ticket, %s, generation) VALUES (%s)" % (
        table, ", ".join(names), ", ".join("?" * (len(names) + 2)))
    for rid in sorted(want):
        row = want[rid]
        if have.get(rid) == row["version"]:
            continue
        values = [_dump(row.get(c) or {}) if c == "attrs" else row.get(c) for c in names]
        con.execute(sql, [key] + values + [generation])
        changed += 1
    return changed


def _status_values(row):
    detail = row.get("detail")
    return tuple([row["requirement"], row.get("workflow") or "", row.get("location") or "", row.get("revision") or "",
                  row.get("alias") or "", row.get("ordinal"), row.get("status") or "", row.get("plan") or "",
                  row.get("implementation") or "", row.get("verification") or "", _dump(detail if detail else {})])


def _statuses(con, key):
    return con.execute("SELECT %s FROM requirements WHERE ticket = ? ORDER BY requirement, workflow"
                       % ", ".join(STATUS_COLS), (key,)).fetchall()


def write_ticket(con, key, graph, meta=None):
    """Make the index hold exactly `graph` = {nodes, edges, statuses} for this ticket, inside the caller's
    transaction. Unchanged rows are not rewritten; the generation moves only when a row did."""
    meta = meta or {}
    nodes, edges, statuses = graph.get("nodes") or [], graph.get("edges") or [], graph.get("statuses") or []
    generation = _generation(con) + 1
    changed = _sync(con, "nodes", NODE_COLS, key, nodes, generation)
    changed += _sync(con, "edges", EDGE_COLS, key, edges, generation)
    want = sorted(_status_values(row) for row in statuses)
    if len({row[:2] for row in want}) != len(want):
        raise ValueError("two status rows for one requirement and workflow")
    if want != [tuple(row) for row in _statuses(con, key)]:
        con.execute("DELETE FROM requirements WHERE ticket = ?", (key,))
        con.executemany("INSERT INTO requirements(ticket, %s) VALUES (%s)"
                        % (", ".join(STATUS_COLS), ", ".join("?" * (len(STATUS_COLS) + 1))),
                        [(key,) + row for row in want])
        changed += 1
    old = con.execute("SELECT %s FROM sources WHERE ticket = ?" % ", ".join(SOURCE_COLS), (key,)).fetchone()
    if changed:
        set_meta(con, generation=generation, built_at=meta.get("built_at") or common.now_iso())
    source = (meta.get("sig") or "", graphmodel.content(nodes, edges, statuses),
              generation if changed or old is None else old[2],
              old[3] if old and not changed else meta.get("built_at") or common.now_iso(),
              meta.get("profile_generation") or "", str(meta.get("snapshot") or ""), _dump(meta.get("coverage") or {}))
    if old is None or tuple(old) != source:
        con.execute("INSERT OR REPLACE INTO sources(ticket, %s) VALUES (%s)"
                    % (", ".join(SOURCE_COLS), ", ".join("?" * (len(SOURCE_COLS) + 1))), (key,) + source)
    return {"changed": bool(changed), "rows": changed, "generation": source[2], "content": source[1]}


def delete_ticket(con, key):
    """Remove one ticket's subgraph (inside the caller's transaction); other tickets' copies of a node stay."""
    removed = sum(con.execute("DELETE FROM %s WHERE ticket = ?" % table, (key,)).rowcount
                  for table in ("nodes", "edges", "requirements", "sources"))
    if removed:
        set_meta(con, generation=_generation(con) + 1)
    return removed


def source_row(con, key):
    """One ticket's source row (what its index rows were built from), or None."""
    found = con.execute("SELECT %s FROM sources WHERE ticket = ?" % ", ".join(SOURCE_COLS), (key,)).fetchone()
    if not found:
        return None
    source = dict(zip(SOURCE_COLS, found), ticket=key)
    source["coverage"] = json.loads(source["coverage"] or "{}")
    return source


def ticket_rows(con, key):
    """→ (nodes, edges, statuses, source row or None) for one ticket, each sorted by id."""
    nodes = []
    for values in con.execute("SELECT %s FROM nodes WHERE ticket = ? ORDER BY id" % ", ".join(NODE_COLS), (key,)):
        row = dict(zip(NODE_COLS, values), ticket=key)
        row["attrs"] = json.loads(row["attrs"] or "{}")
        nodes.append(row)
    edges = []
    for values in con.execute("SELECT %s FROM edges WHERE ticket = ? ORDER BY id" % ", ".join(EDGE_COLS), (key,)):
        row = dict(zip(EDGE_COLS, values), ticket=key)
        row["attrs"] = json.loads(row["attrs"] or "{}")
        edges.append(row)
    statuses = []
    for values in _statuses(con, key):
        row = dict(zip(STATUS_COLS, values))
        row["detail"] = json.loads(row["detail"] or "{}")
        statuses.append(row)
    return nodes, edges, statuses, source_row(con, key)


# --- canonical history: <home>/data/graph/<KEY>.json (design section 8.2) ---
# The file is the authority for history; the index is the queryable copy of the current state. `publish` and
# `recover` are the only writers of both.

HISTORY_SCHEMA = 2
MAX_JOURNAL = 200
MAX_SNAPSHOTS = 50
MAX_DELTA = 100
MAX_ITEMS = 20000
MAX_BYTES = 4 * 1024 * 1024
EVIDENCE_TYPES = ("commit", "test_case", "test_run", "observation", "pull_request", "release_evidence")
DIMENSIONS = ("plan_coverage", "implementation", "verification")   # status row columns plan / implementation / …
_KEY = re.compile(r"^[A-Z][A-Z0-9]*-\d+$")


def history_path(key):
    if not isinstance(key, str) or not _KEY.match(key):
        raise ValueError("not a ticket key: %r" % (key,))
    return common.hp("data", "graph", key + ".json")


def new_history(key, next_seq=1):
    history_path(key)
    return {"schema_version": HISTORY_SCHEMA, "ticket": key, "next_seq": next_seq, "requirements": {},
            "head": None, "journal": []}


def _valid(data, key):
    if not isinstance(data, dict) or data.get("schema_version") not in (1, HISTORY_SCHEMA) or data.get("ticket") != key:
        return False
    seq, head, journal = data.get("next_seq"), data.get("head"), data.get("journal")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
        return False
    req = data.get("requirements")
    if not isinstance(req, dict) or not isinstance(journal, list):
        return False
    if any(name in req and not isinstance(req[name], kind) for name, kind in
           (("logical", dict), ("revisions", dict), ("snapshots", list), ("source", dict))):
        return False
    if any(not isinstance(entry, dict) or not isinstance(entry.get("history"), list) or not entry["history"] or
           any(not isinstance(h, dict) or not isinstance(h.get("revision"), str) for h in entry["history"])
           for entry in (req.get("logical") or {}).values()):
        return False
    if any(not isinstance(entry, dict) for entry in (req.get("revisions") or {}).values()):
        return False
    if head is not None:
        if not isinstance(head, dict) or not isinstance(head.get("seq"), int) or not head["seq"] < seq:
            return False
        state = head.get("state")
        if not isinstance(head.get("content"), str) or not isinstance(state, dict):
            return False
        if not isinstance(state.get("requirements"), dict) or not isinstance(state.get("items"), dict):
            return False
    for entry in journal:
        if not isinstance(entry, dict) or not isinstance(entry.get("seq"), int) or entry["seq"] >= seq:
            return False
        delta = entry.get("delta")
        if not isinstance(delta, dict):
            return False
        if any(name in delta and not isinstance(delta[name], kind) for name, kind in
               (("requirements", dict), ("evidence", dict), ("status", list))):
            return False
        for rows in (delta.get("evidence") or {}).values():
            if not isinstance(rows, list) or any(not isinstance(row, list) or len(row) not in (4, 5) or
                                                 not all(isinstance(value, str) for value in row) for row in rows):
                return False
    return True


def load_history(key):
    """Read a bounded canonical file; future schemas are never treated as corruption."""
    found, raw = _history_bytes(key)
    return _parsed_history(raw, key) if found == "ok" else (found, None)


# Readers' parsed history: path -> (the file's bytes, state, content). The file is read and compared every time, so a
# replacement of equal size and time is noticed; only decoding the same bytes again is saved. It holds what the file
# holds, never what a caller may see: `graphviews` scopes it on every read.
_HISTORY = {}
HISTORY_FILES, HISTORY_BYTES = 2, 1024 * 1024

# An open reader can prevent an atomic replacement on Windows. Coordinate file I/O
# in this process, with a fixed number of locks regardless of the ticket count.
# Never hold a history lock while waiting for a SQLite reader or writer.
_HISTORY_LOCKS = tuple(threading.Lock() for _ in range(32))


def _history_lock(path):
    return _HISTORY_LOCKS[hash(os.path.normcase(path)) % len(_HISTORY_LOCKS)]


def read_history(key):
    """`load_history` for a reader that must not change the result: the same bytes are decoded once."""
    found, raw = _history_bytes(key)
    if found != "ok":
        return found, None
    if len(raw) > HISTORY_BYTES:
        return _parsed_history(raw, key)
    path = history_path(key)
    hit = _HISTORY.get(path)
    if hit is None or hit[0] != raw:
        hit = (raw,) + _parsed_history(raw, key)
        _HISTORY.pop(path, None)
        for old in list(_HISTORY)[:max(0, len(_HISTORY) - HISTORY_FILES + 1)]:
            _HISTORY.pop(old, None)
        _HISTORY[path] = hit
    return hit[1:]


def _history_bytes(key):
    """→ ("ok", bytes) or (missing | oversized | corrupt, None); at most MAX_BYTES are kept."""
    p = history_path(key)
    if not os.path.lexists(p):
        return "missing", None
    try:
        with _history_lock(p), open(p, "rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
    except OSError:
        return "corrupt", None
    return ("oversized", None) if len(raw) > MAX_BYTES else ("ok", raw)


def _parsed_history(raw, key):
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):   # malformed
        data = None
    if isinstance(data, dict) and isinstance(data.get("schema_version"), int) and \
            data["schema_version"] > HISTORY_SCHEMA:
        return "unsupported", None
    return ("ok", data) if _valid(data, key) else ("corrupt", None)


def migrate_history(dry_run, notes, backup):
    """Back up and add v2 retention/provenance envelope without inventing old scope facts."""
    root = common.hp("data", "graph")
    try:
        names = sorted(n for n in os.listdir(root) if n.endswith(".json") and _KEY.fullmatch(n[:-5]))
    except OSError:
        return
    updates = []
    for name in names:
        key = name[:-5]
        state, history = load_history(key)
        if state == "unsupported":
            raise ValueError("unsupported future graph history schema for %s" % key)
        if state != "ok":
            notes.append("%s: unreadable history left untouched" % key)
            continue
        if history["schema_version"] == HISTORY_SCHEMA:
            continue
        history = copy.deepcopy(history)
        history["schema_version"] = HISTORY_SCHEMA
        journal = history.get("journal") or []
        history.setdefault("retention", {})["earliest_journal_seq"] = journal[0]["seq"] if journal else None
        if _size(history) > MAX_BYTES:
            raise ValueError("graph history migration exceeds the 4 MiB bound for %s" % key)
        updates.append((history_path(key), history))
    if not updates:
        return
    notes.append("graph history: %d legacy file(s) to migrate" % len(updates))
    if dry_run:
        return
    backup([path for path, _ in updates])
    for path, history in updates:
        with _history_lock(path):
            common.write_json(path, history)


def state_of(graph):
    """The compact state a later delta is computed against: status rows, and evidence nodes without code changes."""
    requirements = {"%s|%s" % (row["requirement"], row.get("workflow") or ""):
                    [row.get("revision") or "", row.get("plan") or "", row.get("implementation") or "",
                     row.get("verification") or ""] for row in graph.get("statuses") or []}
    nodes = [n for n in graph.get("nodes") or [] if n["type"] in EVIDENCE_TYPES]
    if len(nodes) > MAX_ITEMS:
        counts = {}
        for n in nodes:
            counts[n["type"]] = counts.get(n["type"], 0) + 1
        return {"requirements": requirements, "items": {}, "coarse": True, "counts": counts}
    return {"requirements": requirements,
            "items": {n["id"]: [n["type"], n["version"], n.get("workflow") or "", n.get("location") or "",
                               n.get("repo_id") or ""]
                      for n in nodes}}


def _capped(out, name, rows):
    rows = sorted(rows, key=_dump)
    out[name] = rows[:MAX_DELTA]
    return max(0, len(rows) - MAX_DELTA)


def delta(old_state, new_state, requirements_change=None, source_change=None):
    """The journal entry's `delta`. `old_state` None: the first entry, where everything present is new."""
    first = old_state is None
    old = old_state or {"requirements": {}, "items": {}}
    more, out = 0, {"requirements": {}, "evidence": {}, "status": [], "source": source_change or None}
    for name in ("added", "modified", "removed", "restored"):
        more += _capped(out["requirements"], name, (requirements_change or {}).get(name) or [])
    before, after = old.get("items") or {}, new_state.get("items") or {}
    coarse = bool(old.get("coarse") or new_state.get("coarse"))
    if coarse:   # too many items to list: counts only
        before, after = {}, {}
        out["coarse"] = True
        out["counts"] = {"from": old.get("counts"), "to": new_state.get("counts")}

    def item(rid, value):
        return [rid, value[0], value[2], value[3], value[4] if len(value) > 4 else ""]

    more += _capped(out["evidence"], "added", [item(i, after[i]) for i in set(after) - set(before)])
    more += _capped(out["evidence"], "removed", [item(i, before[i]) for i in set(before) - set(after)])
    more += _capped(out["evidence"], "changed",
                    [item(i, after[i]) for i in set(after) & set(before) if after[i] != before[i]])
    transitions = []
    if not first:
        was, now = old.get("requirements") or {}, new_state.get("requirements") or {}
        for key in set(was) | set(now):
            requirement, _, workflow = key.partition("|")
            for index, dimension in enumerate(DIMENSIONS, 1):
                a = was[key][index] if key in was else None
                b = now[key][index] if key in now else None
                if a != b:
                    transitions.append({"requirement": requirement, "workflow": workflow, "dimension": dimension,
                                        "from": a, "to": b})
    more += _capped(out, "status", transitions)
    out["more"] = more
    return out


def _size(history):
    return len((json.dumps(history, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))


def _bounded(history):
    """Apply the bounds in place; → how many old entries the file-size check dropped."""
    history["journal"] = history["journal"][-MAX_JOURNAL:]
    snapshots = history["requirements"].get("snapshots")
    if isinstance(snapshots, list):
        history["requirements"]["snapshots"] = snapshots = snapshots[-MAX_SNAPSHOTS:]
    else:
        snapshots = []
    dropped = 0
    while _size(history) > MAX_BYTES and (len(history["journal"]) > 1 or snapshots):
        for rows, keep in ((history["journal"], 1), (snapshots, 0)):
            cut = min(len(rows) - keep, max(1, len(rows) // 4))
            if cut > 0:
                del rows[:cut]
                dropped += cut
    # Occurrences are canonical history too. Retain each logical identity, its
    # latest occurrence and removal tombstone; describe the missing range.
    logical = (history.get("requirements") or {}).get("logical") or {}
    omitted = 0
    while _size(history) > MAX_BYTES:
        candidates = [(entry["history"][0].get("seq", 0), rid) for rid, entry in logical.items()
                      if isinstance(entry, dict) and len(entry.get("history") or []) > 1]
        if not candidates:
            break
        _, rid = min(candidates)
        entry = logical[rid]
        entry["history"].pop(0)
        omitted += 1
    if omitted:
        retention = history.setdefault("retention", {})
        retention["occurrences_omitted"] = retention.get("occurrences_omitted", 0) + omitted
    if history["journal"]:
        history.setdefault("retention", {})["earliest_journal_seq"] = history["journal"][0]["seq"]
    if _size(history) > MAX_BYTES:
        raise ValueError("evidence graph history exceeds its 4 MiB bound; current requirements cannot be retained")
    return dropped


def _indexed_coverage(coverage, history, generation):
    """Rebuildable hint for the attention queue, derived only from retained, continuous transitions."""
    rows, seen = [], set()
    previous = (history.get("head") or {}).get("seq")
    for entry in reversed(history.get("journal") or []):
        change = entry.get("delta") or {}
        if (entry.get("seq") != previous or entry.get("profile_generation") != generation
                or entry.get("baseline") or change.get("more") or change.get("coarse")):
            break
        for s in change.get("status") or []:
            key = (s.get("requirement"), s.get("workflow"))
            if not key[1] or s.get("dimension") != "verification" or key in seen:
                continue
            seen.add(key)
            if s.get("to") == graphmodel.ORDER["verification"][-1] and len(rows) < 50:
                rows.append([*key, entry.get("at")])
        previous = entry.get("prev")
    return dict(coverage or {}, verified_at=rows) if rows else coverage


def _index(con, key, graph, seq, sig, profile_generation, at, coverage=None, note=None):
    """Publish 2: one transaction that makes the index hold these rows for journal sequence `seq`."""
    with con:
        res = write_ticket(con, key, graph, {"sig": sig, "profile_generation": profile_generation, "snapshot": seq,
                                             "coverage": coverage, "built_at": at})
        if note:
            set_meta(con, last_error=note)
    return res


def publish(con, key, graph, history, sig, profile_generation, at, requirements_change=None, source_change=None,
            coverage=None, baseline=None):
    """The two-step publication. (1) one atomic write of the history file: next sequence, head, journal entry and
    whatever `history['requirements']` holds; (2) one transaction replacing the ticket's index rows. `history` is
    the loaded (or new) file content and is not modified; the published one is returned."""
    path = history_path(key)
    new = copy.deepcopy(history)
    if new.get("schema_version") == 1:
        from . import migrate
        migrate._backup_tree([path], "graph2-history-provenance")
        new["schema_version"] = HISTORY_SCHEMA
    elif new.get("schema_version") != HISTORY_SCHEMA:
        raise ValueError("unsupported graph history schema")
    head = new.get("head")
    state = state_of(graph)
    content = graphmodel.content(graph.get("nodes") or [], graph.get("edges") or [], graph.get("statuses") or [])
    seq = new["next_seq"]
    entry = {"seq": seq, "prev": None if baseline or not head else head["seq"], "at": at, "content": content,
             "profile_generation": profile_generation,
             "delta": delta(state if baseline else head["state"] if head else None, state, requirements_change,
                            source_change)}
    if baseline:   # history before this entry is not continuous with it
        entry["baseline"] = baseline
    new["journal"].append(entry)
    new["head"] = {"seq": seq, "content": content, "profile_generation": profile_generation, "state": state}
    new["next_seq"] = seq + 1
    dropped = _bounded(new)
    with _history_lock(path):
        common.write_json(path, new)                                                          # publish 1
    note = "history of %s exceeded its size bound; %d oldest entries dropped" % (key, dropped) if dropped else None
    coverage = _indexed_coverage(coverage, new, profile_generation)
    res = _index(con, key, graph, seq, sig, profile_generation, at, coverage, note)           # publish 2
    return {"seq": seq, "content": content, "history": new, "changed": res["changed"], "dropped": dropped}


def _source(con, key):
    row = con.execute("SELECT snapshot, content FROM sources WHERE ticket = ?", (key,)).fetchone()
    if row is None:
        return None
    try:
        return int(row[0]), row[1]
    except (TypeError, ValueError):
        return -1, row[1]


def _moved_aside(path):
    folder, name = os.path.split(path)
    try:
        return any(n.startswith(name + ".corrupt-") for n in os.listdir(folder))
    except OSError:
        return False


def recover(con, key, rebuild):
    """Bring the history file and the index back in step before anything else looks at this ticket. Idempotent.

    `rebuild(history)` builds from the current inputs against that history and returns {graph, sig,
    profile_generation, at} plus, optionally, coverage, requirements (the new `history['requirements']`),
    requirements_change and source_change. It is called only when something has to be repaired.
    → {action: 'none' | 'index' | 'publish' | 'reset', reason, seq}"""
    path = history_path(key)
    found, history = load_history(key)
    if found in ("unsupported", "oversized"):
        raise ValueError("%s graph history for %s must be reviewed before rebuilding" % (found, key))
    source = _source(con, key)
    head = history["head"] if history else None
    if found == "ok" and (source == (head["seq"], head["content"]) if head else source is None):
        return {"action": "none", "reason": "consistent", "seq": head["seq"] if head else None}
    if found == "missing" and source is None and not _moved_aside(path):
        return {"action": "none", "reason": "not built", "seq": None}

    def build(against):
        built = rebuild(against)
        if "requirements" in built:
            against = dict(against, requirements=built["requirements"])
        return built, against

    def full(against, built, baseline=None):
        return publish(con, key, built["graph"], against, built["sig"], built["profile_generation"], built["at"],
                       built.get("requirements_change"), built.get("source_change"), built.get("coverage"), baseline)

    if found == "ok" and head and (source is None or source[0] < head["seq"]):
        # the file is ahead: a crash after publish 1, or the index was deleted
        built, against = build(history)
        g = built["graph"]
        if graphmodel.content(g.get("nodes") or [], g.get("edges") or [], g.get("statuses") or []) == head["content"]:
            _index(con, key, g, head["seq"], built["sig"], built["profile_generation"], built["at"],
                   _indexed_coverage(built.get("coverage"), history, built["profile_generation"]))
            return {"action": "index", "reason": "file ahead of the index", "seq": head["seq"]}
        return {"action": "publish", "reason": "file ahead of the index; inputs moved on",
                "seq": full(against, built)["seq"]}

    # The file cannot vouch for what the index holds: start again from the current state, said plainly.
    after = max(source[0] if source else 0, 0) + 1   # a sequence is never reused
    reason, note = "index ahead of the file", None
    if found == "missing":
        reason, history = "history file missing", new_history(key, after)
    elif found == "corrupt":
        stamp = re.sub(r"[^0-9A-Za-z]", "", common.now_iso())
        aside, n = "%s.corrupt-%s" % (path, stamp), 1
        while os.path.lexists(aside):
            n += 1
            aside = "%s.corrupt-%s-%d" % (path, stamp, n)
        with _history_lock(path):
            paths.replace(path, aside, caller=CALLER)
        reason = "history file unreadable"
        note = "history of %s was unreadable; kept as %s and restarted" % (key, os.path.basename(aside))
        with con:
            set_meta(con, last_error=note)
        history = new_history(key, after)
    else:
        history = dict(history, next_seq=max(history["next_seq"], after))
    built, against = build(history)
    out = {"action": "reset", "reason": reason, "seq": full(against, built, baseline="reset")["seq"]}
    if note:
        out["error"] = note
    return out


def _behind(cfg, stored, profile_ok):
    """Visible tickets whose rows are missing or older than their inputs (reads only, as the sync's own check)."""
    from . import graphbuild
    shared, count = graphbuild.Shared(cfg), 0
    for key in _ticket_keys():
        if not shared.visible(key):
            continue
        if not profile_ok or key not in stored or stored[key] != graphbuild.input_signature(key, cfg, shared=shared):
            count += 1
    return count


def stats(cfg=None):
    """What the index holds, from the read connection. Never builds and never writes. With `cfg`, also how many
    visible tickets the index is behind on (`behind`; it stats every input, so only on request)."""
    con = open_read()
    if con is None:
        out = {"state": "not_built", "schema": SCHEMA, "builder": BUILDER}
        if cfg is not None:
            from .dashboard import api
            out["behind"] = sum(1 for key in _ticket_keys() if (api.scope_index(cfg).get(key) or {}).get("visible"))
        return out
    try:
        m = meta(con)
        count = {table: con.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
                 for table in ("sources", "nodes", "edges", "requirements")}
        stored = dict(con.execute("SELECT ticket, sig FROM sources").fetchall()) if cfg is not None else {}
    except sqlite3.Error as exc:
        return {"state": "unavailable", "reason": type(exc).__name__, "schema": SCHEMA, "builder": BUILDER}
    out = {"state": "ok", "schema": SCHEMA, "builder": BUILDER, "generation": int(m.get("generation") or 0),
           "built_at": m.get("built_at") or "", "full_at": m.get("full_at") or "",
           "last_error": m.get("last_error") or "", "tickets": count["sources"], "nodes": count["nodes"],
           "edges": count["edges"], "requirements": count["requirements"],
           "rows": count["nodes"] + count["edges"] + count["requirements"], "bytes": os.path.getsize(db_path())}
    if cfg is not None:
        from . import profile
        out["behind"] = _behind(cfg, stored, m.get("profile_generation") == profile.signature(cfg))
    return out


# --- incremental sync and the tick step (design section 12) ---
# No process, network or model call: the builder reads cached records only. An unchanged ticket stops at its input
# signature and writes nothing at all.

LIMIT = 25        # tickets rebuilt per run
BUDGET_S = 2.0    # checked between tickets, so one ticket can overrun it
GRAPH_LOCK = "evidence-graph.lock"   # one writer of the history files and the index at a time
SKIPPED = "a background run is in progress"
_TABLES_DATA = ("sources", "nodes", "edges", "requirements")


def _ticket_keys():
    try:
        names = os.listdir(common.hp("data", "tickets"))
    except OSError:
        return []
    return sorted(n[:-5] for n in names if n.endswith(".json") and _KEY.match(n[:-5]))


def purge(con, profile_generation):
    """The profile changed: every row goes before anything is rebuilt; the history files stay."""
    with con:
        for table in _TABLES_DATA:
            con.execute("DELETE FROM %s" % table)
        set_meta(con, profile_generation=profile_generation, generation=_generation(con) + 1)
    reset()


def _built(built, sig, profile_generation, at):
    """`graphbuild.ticket_graph`'s result as `recover`'s rebuild contract and `publish`'s arguments take it."""
    change = built.get("change") or {}
    return {"graph": {name: built[name] for name in ("nodes", "edges", "statuses")}, "sig": sig,
            "profile_generation": profile_generation, "at": at, "coverage": built.get("coverage"),
            "requirements": built["requirements"],
            "requirements_change": {name: list(change.get(name) or []) for name in ("added", "modified", "removed",
                                                                                   "restored")},
            "source_change": change.get("source")}


def _order(everyone, first, cursor):
    """Dirty tickets first, then the rest starting after the cursor and wrapping round."""
    rest = [k for k in everyone if k not in first]
    if cursor:
        rest = [k for k in rest if k > cursor] + [k for k in rest if k <= cursor]
    return list(first) + rest


def _note(con, text):
    if meta(con).get("last_error") != text:
        with con:
            set_meta(con, last_error=text)


def _settled(key, cfg, old_sig, shared):
    """Nothing to do for a ticket nobody touched: hidden and not indexed, or its inputs are what its rows were built
    from. A False only means `_one` has to look."""
    from . import graphbuild
    if not shared.visible(key):
        return old_sig is None
    return old_sig is not None and graphbuild.input_signature(key, cfg, shared=shared) == old_sig


def _one(con, cfg, key, profile_generation, dirty, old_sig):
    """One ticket: → None (nothing to do), 'deleted', 'recovered', 'unchanged' (signature updated only) or 'built'."""
    from . import graphbuild
    from .dashboard import api
    if not api.scope_of(key, cfg).get("visible"):
        if old_sig is None:
            return None
        with con:
            delete_ticket(con, key)
        return "deleted"
    sig = graphbuild.input_signature(key, cfg)
    if sig == old_sig and not dirty:
        return None

    def rebuild(history):
        inputs = graphbuild.load_inputs(key, cfg, history)
        built = graphbuild.ticket_graph(inputs)
        if graphbuild.input_signature(key, cfg) != sig:
            raise RuntimeError("graph inputs moved during recovery build")
        return _built(built, sig, profile_generation, inputs["at"])

    if recover(con, key, rebuild)["action"] != "none":
        return "recovered"   # current as of that rebuild, with this signature
    row = con.execute("SELECT sig FROM sources WHERE ticket = ?", (key,)).fetchone()
    if row and row[0] == sig and not dirty:
        return None
    found, history = load_history(key)
    if found in ("unsupported", "oversized"):
        raise ValueError("%s graph history for %s must be reviewed before rebuilding" % (found, key))
    if found != "ok":   # recover found nothing to repair: this is the first build
        history = new_history(key)
    inputs = graphbuild.load_inputs(key, cfg, history)
    built = graphbuild.ticket_graph(inputs)
    if graphbuild.input_signature(key, cfg) != sig:
        raise RuntimeError("graph inputs moved during build")
    head = history.get("head")
    if row and head and built["content"] == head["content"] and not (built.get("change") or {}).get("changed"):
        with con:
            con.execute("UPDATE sources SET sig = ?, coverage = ? WHERE ticket = ?",
                        (sig, _dump(_indexed_coverage(built.get("coverage"), history, profile_generation) or {}), key))
        return "unchanged"
    args = _built(built, sig, profile_generation, inputs["at"])
    publish(con, key, args["graph"], dict(history, requirements=built["requirements"]), sig, profile_generation,
            inputs["at"], args["requirements_change"], args["source_change"], args["coverage"])
    if built.get("dropped"):
        _note(con, "%d edges of %s left out: an endpoint is missing" % (built["dropped"], key))
    return "built"


def sync(cfg, keys=None, limit=LIMIT, budget_s=BUDGET_S):
    """Bring the index up to date, a bounded amount per call. `keys` are this run's dirty tickets: they come first
    and are always checked by `recover`; the others only when their input signature changed. A busy index (another
    writer) skips the run. → a report of what happened to which ticket."""
    from .agent import Lock
    began = time.monotonic()
    report = {"busy": False, "purged": False, "built": [], "recovered": [], "unchanged": [], "deleted": [],
              "errors": [], "more": False}
    lock = Lock(GRAPH_LOCK)
    if not lock.acquire():   # another sync or a rebuild is writing: skip this run, the next one catches up
        report["busy"] = True
        return report
    try:
        try:
            con = open_write(timeout=2.0)
        except sqlite3.OperationalError:
            report["busy"] = True
            return report
        return _sync_run(con, cfg, keys, limit, budget_s, began, report)
    finally:
        lock.release()


def _sync_run(con, cfg, keys, limit, budget_s, began, report):
    from . import graphbuild, profile
    try:
        generation = profile.signature(cfg)
        if meta(con).get("profile_generation") != generation:
            purge(con, generation)
            report["purged"] = True
        stored = dict(con.execute("SELECT ticket, sig FROM sources").fetchall())
        first = sorted({str(k).upper() for k in keys or () if _KEY.match(str(k).upper())})
        everyone = sorted(set(_ticket_keys()) | set(stored) | set(first))
        cursor = meta(con).get("cursor") or ""
        done, last, shared = 0, "", None
        for key in _order(everyone, first, cursor):
            # A slow index open or purge must not starve the first ticket on every tick.
            if done >= limit or budget_s <= 0 or (last and time.monotonic() - began >= budget_s):
                report["more"] = True
                break
            last = key
            try:
                if key not in first:
                    shared = shared or graphbuild.Shared(cfg)
                    if _settled(key, cfg, stored.get(key), shared):
                        continue
                outcome = _one(con, cfg, key, generation, key in first, stored.get(key))
            except Exception:   # one ticket never stops the others; the next run tries it again
                common.log(CALLER, "evidence graph %s failed: %s" % (key, traceback.format_exc()))
                report["errors"].append(key)
                done += 1
                continue
            if outcome:
                report[outcome].append(key)
                done += outcome in ("built", "recovered")
        wanted = last if report["more"] else ""
        if (meta(con).get("cursor") or "") != wanted:
            with con:
                set_meta(con, cursor=wanted)
        return report
    finally:
        con.close()


def rebuild(cfg, wait_s=None):
    """Build a complete derived index aside, then publish all rows in one transaction.

    Canonical journals may advance while staging; reads cap them to the old
    publication until activation. A failed build never exposes a partial index.
    Takes the agent lock like every CLI command that changes state; not obtained → skipped, nothing written.
    → {skipped, built, recovered, unchanged, deleted, errors}"""
    from . import profile
    from .agent import Lock
    report = {"skipped": None, "built": [], "recovered": [], "unchanged": [], "deleted": [], "errors": []}
    lock = Lock()
    if not lock.acquire_wait(wait_s):
        report["skipped"] = SKIPPED
        return report
    try:
        graph_lock = Lock(GRAPH_LOCK)
        if not graph_lock.acquire():
            report["skipped"] = SKIPPED
            return report
        try:
            stage_path = db_path() + ".stage"
            for path in (stage_path, stage_path + "-journal"):
                if os.path.exists(path):
                    paths.delete(path, caller=CALLER)
            con = paths.sqlite_connect(stage_path, caller=CALLER, timeout=10.0)
            try:
                with con:
                    _create(con)
                generation = profile.signature(cfg)
                with con:
                    set_meta(con, profile_generation=generation)
                for key in _ticket_keys():
                    lock.refresh()
                    graph_lock.refresh()
                    try:
                        outcome = _one(con, cfg, key, generation, True, None)
                    except Exception:
                        common.log(CALLER, "evidence graph rebuild of %s failed: %s" % (key, traceback.format_exc()))
                        report["errors"].append(key)
                        continue
                    if outcome:
                        report[outcome].append(key)
                if report["errors"]:
                    return report
                current = paths.sqlite_connect(db_path(), caller=CALLER, timeout=10.0)
                try:
                    if _schema_ok(current):
                        _add_indexes(current)
                    with current:
                        before = _generation(current) if _schema_ok(current) else 0
                        if not _schema_ok(current):
                            _create(current)
                        for table in _TABLES_DATA:
                            current.execute("DELETE FROM " + table)
                            names = [row[1] for row in con.execute("PRAGMA table_info(" + table + ")")]
                            sql = "INSERT INTO %s (%s) VALUES (%s)" % (
                                table, ", ".join(names), ", ".join("?" * len(names)))
                            cursor = con.execute("SELECT %s FROM %s" % (", ".join(names), table))
                            while True:
                                batch = cursor.fetchmany(500)
                                if not batch:
                                    break
                                current.executemany(sql, batch)
                        set_meta(current, generation=before + 1, profile_generation=generation,
                                 full_at=common.now_iso(), builder=BUILDER, schema=SCHEMA)
                    return report
                finally:
                    current.close()
            finally:
                con.close()
                for path in (stage_path, stage_path + "-journal"):
                    if os.path.exists(path):
                        paths.delete(path, caller=CALLER)
        finally:
            graph_lock.release()
    finally:
        lock.release()


def tick(cfg, touched=()):
    """The background step: nothing while paused."""
    if os.path.exists(common.wl("PAUSED")):
        return {"paused": True}
    return sync(cfg, keys=touched)
