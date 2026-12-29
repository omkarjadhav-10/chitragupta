"""Evidence Graph read path: one ticket's visible rows, scoped before anything is counted, ordered or decoded.

A `Reader` answers from one open SQLite read transaction. It first reads only the distinct (workflow, repository,
location) scopes and asks the caller which are visible; every later statement carries that answer, so a count, a page
or an edge never includes a row the caller may not see. Slim columns decide what is on a page; `attrs` is decoded only
for the rows a view uses. Nothing here authorizes, writes, builds, formats or caches across reads: `graphviews` passes
the authorization in and drops the reader when the answer is made. `Whole` answers the same questions from the fully
materialized, filtered ticket; it is the reference the paged path is checked against, and the switch back.
"""
import json

from . import graphstore

BATCH = 400   # ids per statement: under SQLite's older 999-variable limit
LOCAL = "local baseline"
SLIM = ("id", "type", "lifecycle", "workflow", "repo_id", "location")
_NODE = ", ".join(graphstore.NODE_COLS)
_EDGE = ", ".join(graphstore.EDGE_COLS)
_WEAK = ("folder-name", "ambiguous")
REQUIREMENT, REVISION = "requirement", "requirement_revision"
_FLAGGED_NODES = "SELECT %s, attrs FROM nodes WHERE ticket = ? AND %s" % (", ".join(SLIM), graphstore.FLAGGED_NODES)
_FLAGGED_EDGES = "SELECT %s FROM edges WHERE ticket = ? AND %s" % (_EDGE, graphstore.FLAGGED_EDGES)


# ---------------------------------------------------------------- the visibility rules, shared by both readers

def row_visible(workflow, repo_id, location, scope):
    """One row's own scope: its workflow is authorized, and its location (or, for a row that names only a repository,
    any known location of it) is in the profile."""
    if workflow and workflow not in scope["workflows"]:
        return False
    if location:
        return scope["location_ok"](location)
    known = scope["places"].get(repo_id or "")
    return not known or any(scope["location_ok"](p) for p in known)


def scope_requirement(attrs, allowed):
    """Cut a requirement's attributes (this read's own copy) to the authorized workflows; False: it is hidden."""
    aliases = {w: a for w, a in (attrs.get("aliases") or {}).items() if w in allowed}
    if attrs.get("source") == LOCAL and not aliases:
        return False   # wording only a hidden workflow's baseline introduced
    attrs["aliases"] = aliases
    attrs["alias"] = aliases[sorted(aliases)[0]] if aliases else (
        "R%d" % attrs["ordinal"] if attrs.get("ordinal") else "")
    if attrs.get("status") != "removed":
        attrs["status"] = "current" if aliases else "unconfirmed"
    if attrs.get("ambiguity") and len(set(aliases)) < 2:
        attrs["ambiguity"] = None
    return True


def scope_revision(attrs, allowed):
    attrs["confirmed_in"] = [c for c in attrs.get("confirmed_in") or [] if c.get("workflow") in allowed]


# ---------------------------------------------------------------- the paged reader

class Reader:
    """One ticket's visible rows on demand, inside the caller's read transaction. `restrict` must run before anything
    else is asked. `counts` keeps selected rows and decoded attribute values apart, for the tests and the benchmark."""

    def __init__(self, con, key):
        self.con, self.key, self.scope = con, key, None
        self.counts = {"selected": 0, "decoded": 0}
        self._visible = ""          # the SQL condition; empty while no scope of the ticket is hidden
        self._ok = {}               # (workflow, repo_id, location) -> visible
        self._slim = {}             # id -> slim row, False (hidden) or None (not in the index)
        self._full = {}             # id -> visible node with its attributes
        self._reqs = None

    # ---- statements
    def _select(self, sql, args=()):
        rows = self.con.execute(sql, (self.key,) + tuple(args)).fetchall()
        self.counts["selected"] += len(rows)
        return rows

    def _in(self, sql, ids, tail=""):
        """`sql` ends before the id list; run in batches, in the order of `ids`."""
        ids, out = list(ids), []
        for at in range(0, len(ids), BATCH):
            part = ids[at:at + BATCH]
            out += self._select("%s (%s)%s" % (sql, ", ".join("?" * len(part)), tail), part)
        return out

    def _decode(self, raw):
        self.counts["decoded"] += 1
        return json.loads(raw or "{}")

    # ---- scope
    def scopes(self, built):
        """→ (workflow ids named by any row, {repo_id: its recorded locations}, the distinct node scopes). `built`: the
        workflows the build recorded, when it did. They cover the edges and status rows, which are not scanned for
        more: a row naming any other workflow stays hidden."""
        found = [tuple(v or "" for v in row) for row in self._select(
            "SELECT DISTINCT workflow, repo_id, location FROM nodes WHERE ticket = ?")]
        wids = {w for w, _, _ in found}
        for table in ("edges", "requirements") if built is None else ():
            wids |= {w for (w,) in self._select("SELECT DISTINCT workflow FROM %s WHERE ticket = ?" % table)}
        places = {}
        for _, repo, place in found:
            if repo and place:
                places.setdefault(repo, set()).add(place)
        return {w for w in wids if w}, places, found

    def restrict(self, scope, found):
        """Take the caller's authorization: from here on every statement sees only the visible scopes."""
        self.scope = scope
        self._ok = {row: row_visible(*row, scope) for row in found}
        if not all(self._ok.values()):
            self.con.create_function("cg_visible", 3, lambda w, r, p: bool(self._ok.get((w or "", r or "", p or ""))))
            self._visible = " AND cg_visible(workflow, repo_id, location)"

    def close(self):
        """The connection outlives the read; the scope must not: a leftover filter hides everything."""
        if self._visible:
            self.con.create_function("cg_visible", 3, lambda w, r, p: 0)

    # ---- nodes
    def _kept(self, row):
        """The type rules on top of a visible scope, on a decoded row of this read."""
        if row["type"] == REQUIREMENT:
            return scope_requirement(row["attrs"], self.scope["workflows"])
        if row["type"] == REVISION:
            scope_revision(row["attrs"], self.scope["workflows"])
            return row["attrs"].get("requirement") in self.requirements()
        return True

    def _take(self, values):
        """A full node row → kept in this read when visible; → the node or None."""
        row = dict(zip(graphstore.NODE_COLS, values), ticket=self.key)
        rid = row["id"]
        if rid in self._full:
            return self._full[rid]
        if self._slim.get(rid) is False:
            return None
        visible = self._ok.get((row["workflow"] or "", row["repo_id"] or "", row["location"] or ""), False)
        if visible:
            row["attrs"] = self._decode(row["attrs"])
            visible = self._kept(row)
        self._slim[rid] = {name: row[name] for name in SLIM} if visible else False
        if not visible:
            return None
        self._full[rid] = row
        return row

    def _of_type(self, kind, more="", args=()):
        """The visible nodes of one type, with their attributes, by id."""
        # Sorted here: ORDER BY id would make SQLite walk every node of the ticket by its primary key instead.
        rows = self._select("SELECT %s FROM nodes WHERE ticket = ? AND type = ?%s%s" % (_NODE, more, self._visible),
                            (kind,) + tuple(args))
        return [node for node in map(self._take, sorted(rows, key=lambda row: row[0])) if node]

    def requirements(self):
        """{id: node} of every visible requirement."""
        if self._reqs is None:
            self._reqs = {}   # `_take` of a requirement never looks here
            self._reqs = {node["id"]: node for node in self._of_type(REQUIREMENT)}
        return self._reqs

    def slim(self, ids):
        """{id: slim row} of the visible ones among `ids`."""
        ids = list(dict.fromkeys(ids))
        revisions = []
        for values in self._in("SELECT %s FROM nodes WHERE ticket = ? AND id IN" % ", ".join(SLIM),
                               [i for i in ids if i not in self._slim]):
            row = dict(zip(SLIM, values))
            visible = self._ok.get((row["workflow"] or "", row["repo_id"] or "", row["location"] or ""), False)
            if visible and row["type"] == REQUIREMENT:
                visible = row["id"] in self.requirements()
            elif visible and row["type"] == REVISION:
                revisions.append(row["id"])   # its requirement is an attribute
                continue
            self._slim[row["id"]] = row if visible else False
        if revisions:
            self.nodes(revisions)
        for i in ids:
            self._slim.setdefault(i, None)
        return {i: self._slim[i] for i in ids if self._slim[i]}

    def hidden(self, ids):
        """Those of `ids` the index holds and the caller may not see."""
        self.slim(ids)
        return {i for i in ids if self._slim[i] is False}

    def nodes(self, ids):
        """{id: node with attributes} of the visible ones among `ids`."""
        ids = list(dict.fromkeys(ids))
        want = [i for i in ids if i not in self._full and self._slim.get(i, i) not in (False, None)]
        for values in self._in("SELECT %s FROM nodes WHERE ticket = ? AND id IN" % _NODE, want):
            self._take(values)
        return {i: self._full[i] for i in ids if i in self._full}

    # ---- edges
    def _edges(self, rows, cols):
        """Edges of authorized workflows whose two ends are both visible, in the order given."""
        allowed = self.scope["workflows"]
        rows = [row for row in (dict(zip(cols, values), ticket=self.key) for values in rows)
                if not row["workflow"] or row["workflow"] in allowed]
        seen = self.slim([row[end] for row in rows for end in ("src", "dst")])
        return [row for row in rows if row["src"] in seen and row["dst"] in seen]

    def edges(self, ids):
        """{id: edge with attributes} of the visible ones among `ids`."""
        found = self._edges(self._in("SELECT %s FROM edges WHERE ticket = ? AND id IN" % _EDGE, dict.fromkeys(ids)),
                            graphstore.EDGE_COLS)
        for row in found:
            row["attrs"] = self._decode(row["attrs"])
        return {row["id"]: row for row in found}

    _OUT = ("id", "type", "src", "dst", "workflow", "basis", "lifecycle")

    def out_edges(self, ids, types):
        """{src: its visible edges of these types by id}, without attributes. `+type` keeps the src index in use."""
        rows = self._in("SELECT %s FROM edges WHERE ticket = ? AND +type IN (%s) AND src IN" % (
            ", ".join(self._OUT), ", ".join("'%s'" % t for t in sorted(types))), dict.fromkeys(ids))
        out = {}
        for edge in sorted(self._edges(rows, self._OUT), key=lambda e: e["id"]):
            out.setdefault(edge["src"], []).append(edge)
        return out

    def browse(self, kinds):
        """Only identifiers and kind for an authorized ticket inventory, in display order."""
        return [(i, k) for k in kinds for (i,) in self._select(
            "SELECT id FROM nodes WHERE ticket = ? AND type = ?" + self._visible + " ORDER BY id", (k,))]

    def adjacent(self, node, reverse=False):
        """Stream in stable batches, authorizing both endpoints even across a page boundary."""
        column = "dst" if reverse else "src"
        after = ""
        while True:
            rows = self._select("SELECT %s FROM edges WHERE ticket = ? AND %s = ? AND id > ? ORDER BY id LIMIT 64"
                                % (", ".join(self._OUT), column), (node, after))
            yield from self._edges(rows, self._OUT)
            if len(rows) < 64:
                return
            after = rows[-1][0]

    # ---- what the views ask
    def core(self):
        """What the combined statuses need: the requirements, their workflow rows, whether any change is recorded."""
        reqs = self.requirements()
        statuses = []
        for values in self._select("SELECT %s FROM requirements WHERE ticket = ? AND workflow <> '' "
                                   "ORDER BY requirement, workflow" % ", ".join(graphstore.STATUS_COLS)):
            row = dict(zip(graphstore.STATUS_COLS, values))
            if row["workflow"] in self.scope["workflows"] and row["requirement"] in reqs:
                row["detail"] = self._decode(row["detail"])
                statuses.append(row)
        changed = self._select("SELECT 1 FROM nodes WHERE ticket = ? AND type IN ('commit', 'code_change')%s LIMIT 1"
                               % self._visible)
        return {"nodes": reqs, "edges": [], "statuses": statuses, "has_changes": bool(changed)}

    def flagged(self):
        """The rows that can count as ambiguous or stale evidence: enough of each for those two checks."""
        nodes = dict(self.requirements())
        for values in self._select(_FLAGGED_NODES + self._visible):
            row, raw = dict(zip(SLIM, values)), values[len(SLIM)] or ""
            if row["type"] in (REQUIREMENT, REVISION):
                node = self.nodes([row["id"]]).get(row["id"])
                if node:
                    nodes[row["id"]] = node
                continue
            weak = [w for w in _WEAK if '"identity_basis":"%s"' % w in raw]
            if row["type"] == "ticket" or '"ambiguous"' in raw or '"different commit"' in raw or \
                    (weak and raw.count("{") != 1):   # nested values: only the decoded row can tell
                row["attrs"] = self._decode(raw)
            else:
                row["attrs"] = {"identity_basis": weak[0]} if weak else {}
            nodes[row["id"]] = row
        edges = self._edges(self._select(_FLAGGED_EDGES), graphstore.EDGE_COLS)
        for row in edges:
            row["attrs"] = self._decode(row["attrs"])
        return {"nodes": nodes, "edges": edges}

    def pull_requests(self):
        return self._of_type("pull_request")

    def inventory(self):
        """The ticket-level evidence listed when no requirement is read. Code changes come without attributes: only
        the few shown are hydrated."""
        nodes = {node["id"]: node for kind in ("commit", "test_run") for node in self._of_type(kind)}
        for rid, life, at in self._select("SELECT id, lifecycle, observed_at FROM nodes WHERE ticket = ? "
                                          "AND type = 'code_change'%s" % self._visible):
            nodes[rid] = {"id": rid, "type": "code_change", "lifecycle": life, "observed_at": at}
        return {"nodes": nodes}

    def around(self, reqs):
        """The part of the graph the compact trace of these requirements reads, as (view, out edges); fills in each
        requirement's current revision."""
        revisions = self.nodes([r["node"]["attrs"].get("revision") for r in reqs])
        for r in reqs:
            r["revision"] = revisions.get(r["node"]["attrs"].get("revision")) or {}
        details = [row["detail"] for r in reqs for row in r["rows"]]
        plans = self.nodes([p for p in ((d.get("plan_coverage") or {}).get("plan") for d in details) if p])
        by_id = self.edges([e for d in details for e in (d.get("implementation") or {}).get("edges") or []])
        targets = self.slim([e["dst"] for e in by_id.values()])
        out = self.out_edges([i for i, n in targets.items() if n["type"] == "code_change"], ("PART_OF_COMMIT",))
        commits = self.slim([i for i, n in targets.items() if n["type"] == "commit"]
                            + [e["dst"] for edges in out.values() for e in edges])
        for src, edges in self.out_edges(commits, ("INCLUDED_IN_PR",)).items():
            out[src] = sorted(out.get(src, []) + edges, key=lambda e: e["id"])
        out.update(self.out_edges(revisions, ("SUPPORTED_BY",)))
        nodes = {i: _Lazy(self, n) for i, n in self.slim(
            list(targets) + list(commits) + [e["dst"] for edges in out.values() for e in edges]).items()}
        nodes.update(self.nodes([e["dst"] for r in revisions for e in out.get(r, [])]))   # their runs: all are looked at
        nodes.update(plans)
        return {"nodes": nodes, "by_id": by_id}, out

    def revisions(self, rid):
        return [n for n in self._of_type(REVISION, " AND instr(attrs, ?)", ('"requirement":"%s"' % rid,))
                if n["attrs"].get("requirement") == rid]

    def loose(self, types, without, old, reached, offset, count):
        """(total, the ids in [offset, offset + count)) of the visible nodes of `types` by (type, id), leaving out
        `reached` and, unless `old`, the lifecycles in `without`."""
        where = "WHERE ticket = ? AND type IN (%s)%s%s" % (
            ", ".join("'%s'" % t for t in types),
            "" if old else " AND COALESCE(lifecycle, '') NOT IN (%s)" % ", ".join("'%s'" % x for x in without),
            self._visible)
        skip = {(n["type"], i) for i, n in self.slim(reached).items() if n["type"] in types}
        total = self._select("SELECT COUNT(*) FROM nodes " + where)[0][0] - len(skip)
        if count <= 0 or offset >= total:
            return total, []
        rows = self._select("SELECT type, id FROM nodes %s ORDER BY type, id LIMIT ? OFFSET ?" % where,
                            (count + 2 * len(skip), offset))
        # Rows skipped before this window moved it back by as many places; step over that many kept rows first.
        ahead = sum(1 for item in skip if item < rows[0]) if rows else 0
        kept = [i for t, i in rows if (t, i) not in skip]
        return total, kept[ahead:ahead + count]


class _Lazy(dict):
    """A visible slim row that fetches its remaining columns the first time one is read."""

    def __init__(self, reader, row):
        super().__init__(row)
        self._reader = reader

    def __missing__(self, name):
        self.update(self._reader.nodes([self["id"]])[self["id"]])
        return dict.__getitem__(self, name)


# ---------------------------------------------------------------- the same answers from the whole filtered ticket

class Whole:
    """`Reader`'s answers from `graphviews._filtered`'s view: every row materialized, then picked from."""

    def adjacent(self, node, reverse=False):
        if reverse:
            yield from sorted((e for e in self.view["edges"] if e["dst"] == node), key=lambda e: e["id"])
        else:
            yield from self._out.get(node, ())

    def browse(self, kinds):
        return [(i, k) for k in kinds for i, n in sorted(self.view["nodes"].items()) if n["type"] == k]

    def __init__(self, view, stored):
        self.view, self._stored = view, stored
        self._out = {}
        for e in sorted(view["edges"], key=lambda e: e["id"]):
            self._out.setdefault(e["src"], []).append(e)

    def close(self):
        pass

    def requirements(self):
        return {i: n for i, n in self.view["nodes"].items() if n["type"] == REQUIREMENT}

    def core(self):
        return self.view

    flagged = inventory = core

    def slim(self, ids):
        return {i: self.view["nodes"][i] for i in ids if i in self.view["nodes"]}

    nodes = slim

    def hidden(self, ids):
        return {i for i in ids if i in self._stored and i not in self.view["nodes"]}

    def edges(self, ids):
        ids = set(ids)
        return {e["id"]: e for e in self.view["edges"] if e["id"] in ids}

    def out_edges(self, ids, types):
        return {i: [e for e in self._out[i] if e["type"] in types] for i in ids if i in self._out}

    def pull_requests(self):
        return [n for n in self.view["nodes"].values() if n["type"] == "pull_request"]

    def around(self, reqs):
        return dict(self.view, by_id={e["id"]: e for e in self.view["edges"]}), self._out

    def revisions(self, rid):
        return [n for n in self.view["nodes"].values() if n["type"] == REVISION and n["attrs"].get("requirement") == rid]

    def loose(self, types, without, old, reached, offset, count):
        found = sorted((n["type"], i) for i, n in self.view["nodes"].items()
                       if n["type"] in types and i not in reached and (old or n["lifecycle"] not in without))
        return len(found), [i for _, i in found[offset:offset + max(0, count)]]
