"""Evidence Graph query service: read-only, access-checked, bounded projections of the index (design section 13).

Every read: the ticket must be visible (else `PermissionError`); the index must be on the current profile generation
(else `state: "rebuilding"` and nothing else); the authorized scope set is computed once (the ticket level, each
workflow that passes `companionviews.visibility`, the locations the profile includes); every row, alias, count,
reason and next action is derived from what survives that filter, never from a stored aggregate. All lookups are on
`(ticket, id)`. No write, build, process, network or model call. Envelopes reuse the Companion's
(`companionviews._envelope` / `_finish`, 64 KiB, HMAC cursors).

The three views ask `graphquery.Reader` for the visible rows they need, inside one read transaction, and format only
the page they return. `CHITRAGUPTA_GRAPH_READS=full` answers the same views from the whole filtered ticket instead
(`_scope` + `_filtered`, which `resume` always uses): slower, same scope, same output.
"""
import os
import re
from contextlib import contextmanager
from functools import cache

from . import common, graphmodel, graphquery, graphstore, profile, workflowstore
from . import companionviews as cv

VIEWS = ("summary", "trace", "changes")
ARGS = {"view", "ticket", "requirement", "workflow", "since", "cursor", "basis", "history", "privacy"}
OPERATION = {"summary": "graph_summary", "trace": "graph_trace", "changes": "graph_changes"}
PAGE_SIZE = cv.PAGE_SIZE
TEXT = 200
CAP = 50   # ids listed beside a total
HIDDEN = "hidden (privacy mode)"
READS_ENV = "CHITRAGUPTA_GRAPH_READS"   # "full": the unpaged read path
_KEY = re.compile(r"^[A-Z][A-Z0-9]*-\d+$")
_REQ = re.compile(r"^(?:gr_[0-9a-f]{24}|ac\d{1,4}|R\d{1,6})$")
_SINCE = re.compile(r"^\d{1,9}$")
DIMENSIONS = ("plan_coverage", "implementation", "verification")
_COLUMN = {"plan_coverage": "plan", "implementation": "implementation", "verification": "verification"}
_BEST = {dim: graphmodel.ORDER[dim][-1] for dim in DIMENSIONS}


# ---------------------------------------------------------------- validation

def _validate(args):
    """Allowlisted keys, 8 KiB, every value checked. → the view."""
    if not isinstance(args, dict) or set(args) - ARGS:
        raise ValueError("invalid graph read arguments")
    if cv._size(args) > cv.INPUT_BYTES:
        raise ValueError("graph read arguments exceed 8 KiB")
    view = args.get("view", "summary")
    if view not in VIEWS:
        raise ValueError("unknown graph view")
    key = args.get("ticket")
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise ValueError("invalid ticket argument")
    for name, rx in (("requirement", _REQ), ("workflow", cv._WID)):
        value = args.get(name)
        if value is not None and (not isinstance(value, str) or not rx.fullmatch(value)):
            raise ValueError("invalid %s argument" % name)
    since = args.get("since")
    if since is not None and (isinstance(since, bool) or not (isinstance(since, int) and 0 <= since < 10 ** 9)
                              and not (isinstance(since, str) and _SINCE.fullmatch(since))):
        raise ValueError("invalid since argument")
    if args.get("cursor") is not None and (not isinstance(args["cursor"], str) or len(args["cursor"]) > 1024):
        raise ValueError("stale or invalid cursor; reload the view")
    if args.get("basis") is not None and args["basis"] not in graphmodel.BASIS:
        raise ValueError("basis must be one of: %s" % ", ".join(graphmodel.BASIS))
    for name in ("history", "privacy"):
        if args.get(name) is not None and not isinstance(args[name], bool):
            raise ValueError("%s must be true or false" % name)
    return view


# ---------------------------------------------------------------- access

def _authorized(scope, cfg, wids, places, locations, visible=None, policy=None):
    """Complete `scope` with what the caller may see now: the workflows (by id) that pass companion.authorize's checks
    (an unreadable one does not), the profile's locations, and `bound`: when anything is left out, a digest of what is
    not, so a cursor issued for another visible set asks for a reload."""
    from .graphbuild import _place
    ok, allowed, records, proven = visible or cv.visibility(cfg), set(), {}, set()
    wids = wids | set((scope["source"].get("coverage") or {}).get("workflows") or [])
    for wid in sorted(wids):
        try:
            rec = records[wid] = workflowstore.load(wid)
        except Exception:
            continue
        if rec and ok(rec.get("binding") or {}):
            allowed.add(wid)
            proven.add(_place(rec["binding"]["location"]))   # in scope is one of the checks it just passed
    policy = policy or profile.Policy(cfg)
    located = cache(lambda place: place in proven or policy.repo_in_scope(place))
    inside = {p for p in locations if located(p)}
    scope.update(workflows=allowed, location_ok=located, places=places, records=records,
                 bound=None if allowed == wids and inside == locations
                 else cv.model.digest([sorted(allowed), sorted(inside)])[:16])
    return scope


def _begin(key, cfg):
    """→ (connection inside one read transaction, the scope so far), or (None, {state}) when there is nothing to show.

    Raises PermissionError when the ticket is outside the personal projection: a hidden ticket reads as unknown."""
    from .dashboard import api
    if not api.scope_of(key, cfg).get("visible"):
        raise PermissionError("ticket is unavailable in the current profile")
    generation = profile.signature(cfg)
    con = graphstore.open_read()
    if con is None:
        return None, {"state": "not_built", "generation": generation}
    # Keep metadata and all four ticket tables on one committed SQLite generation.
    # The cached read connection is thread-local; whoever gets it back ends the transaction.
    con.execute("BEGIN")
    try:
        m = graphstore.meta(con)
        current = m.get("profile_generation") == generation
        source = graphstore.source_row(con, key) if current else None
    except BaseException:
        con.rollback()
        raise
    if source is not None and source.get("profile_generation") == generation:
        return con, {"state": "ok", "generation": generation, "ticket": key, "meta": m, "source": source}
    con.rollback()
    return None, {"state": "not_built" if current and source is None else "rebuilding", "generation": generation}


def _scope(key, cfg):
    """→ all of the ticket's rows and its authorized scope set, or {state} when there is nothing to show yet."""
    con, scope = _begin(key, cfg)
    if con is None:
        return scope
    try:
        nodes, edges, statuses, _ = graphstore.ticket_rows(con, key)
    finally:
        con.rollback()
    places = {}
    for row in nodes:
        if row.get("repo_id") and row.get("location"):
            places.setdefault(row["repo_id"], set()).add(row["location"])
    scope["rows"] = (nodes, edges, statuses)
    return _authorized(scope, cfg, {r.get("workflow") for r in nodes + edges + statuses if r.get("workflow")}, places,
                       {row["location"] for row in nodes if row.get("location")})


def _filtered(rows, scope):
    """The rows the caller may see: nodes first, then edges whose endpoints both survived, status rows of authorized
    scopes, aliases and baseline references of authorized workflows only. → {nodes: {id: node}, edges, statuses}."""
    nodes, edges, statuses = rows
    allowed, kept = scope["workflows"], {}
    for row in nodes:
        if not graphquery.row_visible(row.get("workflow"), row.get("repo_id"), row.get("location"), scope):
            continue
        row = dict(row, attrs=dict(row.get("attrs") or {}))   # the stored row itself is never cut or handed out
        if row["type"] == "requirement" and not graphquery.scope_requirement(row["attrs"], allowed):
            continue
        if row["type"] == "requirement_revision":
            graphquery.scope_revision(row["attrs"], allowed)
        kept[row["id"]] = row
    for row in list(kept.values()):   # a revision whose requirement is hidden goes with it
        if row["type"] == "requirement_revision" and row["attrs"].get("requirement") not in kept:
            del kept[row["id"]]
    out_edges = [dict(e) for e in edges
                 if e["src"] in kept and e["dst"] in kept and (not e.get("workflow") or e["workflow"] in allowed)]
    out_statuses = [dict(s) for s in statuses
                    if s["requirement"] in kept and (not s.get("workflow") or s["workflow"] in allowed)]
    return {"nodes": kept, "edges": out_edges, "statuses": out_statuses}


@contextmanager
def _reading(key, cfg):
    """One view's read: the scope, with `read` answering for the visible rows until the block ends (`_begin`'s states
    and errors apply). The transaction covers the block only: the rows and their page, never the input files."""
    if os.environ.get(READS_ENV) == "full":
        scope = _scope(key, cfg)
        if scope["state"] == "ok":
            scope["read"] = graphquery.Whole(_filtered(scope["rows"], scope), {n["id"] for n in scope["rows"][0]})
        yield scope
        return
    con, scope = _begin(key, cfg)
    if con is None:
        yield scope
        return
    read = graphquery.Reader(con, key)
    try:
        wids, places, found = read.scopes((scope["source"].get("coverage") or {}).get("workflows"))
        read.restrict(_authorized(scope, cfg, wids, places, {place for _, _, place in found if place}), found)
        scope["read"] = read
        yield scope
    finally:
        con.rollback()
        read.close()


def _stale(key, cfg, scope):
    """The inputs moved since the rows were built (every input file is hashed; nothing is rebuilt)."""
    from . import graphbuild
    try:
        return graphbuild.input_signature(key, cfg, scope) != scope["source"].get("sig")
    except Exception:
        return True


def _published(scope):
    """What the index says it holds; `state` and `stale` are settled by `_checked`."""
    if scope["state"] != "ok":
        return {"generation": None, "snapshot": None, "built_at": None, "state": scope["state"], "stale": None}
    source, m = scope["source"], scope["meta"]
    try:
        snapshot = int(source.get("snapshot") or 0)
    except ValueError:
        snapshot = None
    return {"generation": int(m.get("generation") or 0), "snapshot": snapshot, "content": source.get("content"),
            "built_at": source.get("built_at"), "state": "ok", "stale": None}


def _checked(graph, scope, key, cfg):
    """Compare the inputs with the rows, after the rows were read: a build in between can only read as behind."""
    if scope["state"] == "ok":
        stale = _stale(key, cfg, scope)
        graph.update(state="behind" if stale else "ok", stale=stale)
    return graph


def _envelope(view, cfg, privacy, key, graph):
    out = cv._envelope(OPERATION[view], cfg, privacy)
    out.update(ticket=key, graph=graph)
    return out


def _cursor_ref(view, args):
    return [args.get("ticket"), args.get("requirement"), args.get("workflow"), args.get("basis"),
            bool(args.get("history")), bool(args.get("privacy")), str(args.get("since") or "")] + [
                [k, args[k]] for k in sorted(set(args) - ARGS)]


def _publication(graph):
    """Bind a cursor to the published content as well as its sequence."""
    return [graph["snapshot"], graph.get("content")]


def _bound(scope, graph):
    """What this view's cursors are bound to: the publication and, when some scopes are left out, which are not."""
    return _publication(graph) + ([scope["bound"]] if scope["bound"] else [])


def _published_history(key, graph):
    """Only the journal range whose head is the index publication may be used by a read."""
    found, data = graphstore.read_history(key)
    if found != "ok" or not data.get("journal"):
        return None
    seq, content = graph.get("snapshot"), graph.get("content")
    journal = data["journal"]
    matches = [entry for entry in journal if entry.get("seq") == seq and entry.get("content") == content]
    if len(matches) != 1:
        return None
    data = dict(data, journal=[entry for entry in journal if entry["seq"] <= seq])
    return data


# ---------------------------------------------------------------- requirement statuses, combined at read time

def _plain(dim, revision, has_changes):
    if dim == "plan_coverage":
        return graphmodel.plan_coverage(False, False, None, False)
    if dim == "implementation":
        return graphmodel.implementation([], [], has_changes)
    return graphmodel.verification(None, None, revision)


def _once(seen, fn, value, limit):
    """`fn(value, limit)`, run once per distinct text of this read (`seen`): rows repeat reasons, branches and dates.
    Every text is still made safe before it is returned; nothing outlives the read."""
    if seen is None or not isinstance(value, str):
        return fn(value, limit)
    at = (fn, value, limit)
    if at not in seen:
        seen[at] = fn(value, limit)
    return seen[at]


def _brief(status, seen=None):
    return {"state": status.get("state"), "basis": status.get("basis"),
            "reason": _once(seen, cv.safe, status.get("reason"), 300)}


def _requirements(view, seen=None):
    """Each visible requirement with its scope rows and its combined statuses (authorized scopes only)."""
    nodes = view["nodes"]
    has_changes = view["has_changes"] if "has_changes" in view else \
        any(n["type"] in ("commit", "code_change") for n in nodes.values())
    scoped = {}
    for row in view["statuses"]:
        if row.get("workflow"):
            scoped.setdefault(row["requirement"], []).append(row)
    out = []
    for rid, node in nodes.items():
        if node["type"] != "requirement":
            continue
        attrs = node["attrs"]
        revision = nodes.get(attrs.get("revision")) or {}
        rows = sorted(scoped.get(rid) or [], key=lambda r: r["workflow"])
        counted = [r for r in rows if not (r.get("detail") or {}).get("excluded")]
        combined = {}
        for dim in DIMENSIONS:
            if counted:
                states = [r["detail"][dim] for r in counted]
                state = graphmodel.combine(dim, [s["state"] for s in states])
                combined[dim] = _brief(next(s for s in states if s["state"] == state), seen)
            else:
                combined[dim] = _brief(_plain(dim, (revision.get("attrs") or {}).get("digest"), has_changes), seen)
        out.append({"id": rid, "node": node, "revision": revision, "rows": rows, "combined": combined,
                    "excluded": bool(rows) and not counted, "removed": attrs.get("status") == "removed"})
    for req in out:
        req["issues"] = _issues(req, seen=seen)
    return out


def _issues(req, workflow=None, seen=None):
    attrs = req["node"]["attrs"]
    rows = req["rows"] or [{"workflow": None, "detail": req["combined"]}]
    result = []
    for row in rows:
        if workflow and row["workflow"] != workflow:
            continue
        detail = row["detail"]
        for issue in graphmodel.issues({"id": req["id"], "workflow": row["workflow"],
                                        "aliases": [attrs.get("alias") or req["id"]], "statuses": detail,
                                        "excluded": detail.get("excluded"), "removed": req["removed"]}):
            issue["reason"] = _once(seen, cv.safe, issue["reason"], 300)
            result.append(issue)
    return sorted(result, key=lambda i: i["rank"])


def _critical(req):
    return any(i["severity"] == "critical" for i in req["issues"])


def resolve_requirement(key, value, workflow, view):
    """A requirement the caller may see, by `gr_` id, by alias (`ac2`, qualified by `workflow` when several
    workflows use it) or by `R<n>`. → its id; ValueError listing the choices when it is unknown or ambiguous."""
    reqs = {n["id"]: n for n in view["nodes"].values() if n["type"] == "requirement"}
    if value in reqs:
        return value
    if str(value).startswith("gr_"):
        raise ValueError("unknown requirement for %s" % key)
    if str(value).startswith("R"):
        pairs = [(rid, None) for rid, n in reqs.items() if "R%s" % n["attrs"].get("ordinal") == value]
    else:   # an alias belongs to one workflow's baseline: used by several, it must be qualified
        pairs = sorted((rid, w) for rid, n in reqs.items() for w, a in n["attrs"]["aliases"].items()
                       if a == value and (workflow is None or w == workflow))
    if len(pairs) == 1:
        return pairs[0][0]
    if not pairs:
        raise ValueError("unknown requirement %s for %s" % (value, key))
    choices = sorted("%s (%s in workflow %s)" % (rid, value, w) for rid, w in pairs)
    raise ValueError("%s is used by several workflows; pass workflow, or use one of: %s" % (value, "; ".join(choices)))


# ---------------------------------------------------------------- summary

def _compact(req, view, out_edges, privacy):
    """What a one-screen trace needs: plan, commits, PR, run, the first unmet thing."""
    nodes = view["nodes"]
    plan = None
    for row in req["rows"]:
        pid = (row["detail"].get("plan_coverage") or {}).get("plan")
        if pid in nodes:
            plan = nodes[pid]["label"]
            break
    commits = []
    for row in req["rows"]:
        for eid in (row["detail"].get("implementation") or {}).get("edges") or []:
            edge = view["by_id"].get(eid)
            target = nodes.get(edge["dst"]) if edge else None
            if target is None:
                continue
            if target["type"] == "commit":
                commits.append(target)
            for e in out_edges.get(target["id"], []):
                if target["type"] == "code_change" and e["type"] == "PART_OF_COMMIT" and e["dst"] in nodes:
                    commits.append(nodes[e["dst"]])
    commits = sorted({c["id"]: c for c in commits}.values(), key=lambda c: c["id"])
    pr = None
    for c in commits:
        for e in out_edges.get(c["id"], []):
            if e["type"] == "INCLUDED_IN_PR" and e["dst"] in nodes:
                a = nodes[e["dst"]]["attrs"]
                pr = {"number": a.get("number"), "state": a.get("state"), "ci": (a.get("ci") or {}).get("state")}
                break
        if pr:
            break
    run = None
    c, gap = req["combined"], None
    current = req["revision"].get("id")
    runs = [nodes[e["dst"]]["attrs"] for e in out_edges.get(current, [])
            if e["type"] == "SUPPORTED_BY" and nodes.get(e["dst"]) and nodes[e["dst"]]["type"] == "test_run"]
    if runs:
        # The excerpt explains the combined state: a failing combination shows a failing run, never an unexplained
        # first pass. A run that does not explain it is labelled as another recorded result.
        failing = c["verification"]["state"] == "Failed"
        bad = [a for a in runs if str(a.get("status") or "").lower() in ("failed", "failure", "error", "fail")]
        a = bad[0] if failing and bad else runs[0]
        explains = (a in bad) == failing
        run = "%s%s; observed at %s" % ("" if explains else "Other recorded result: ", a.get("status"),
                                        str(a.get("head") or "unknown")[:7] or "unknown")
    # Companion also renders compact rows directly from their combined verdicts.
    issues = req.get("issues")
    if issues is None:
        issues = graphmodel.issues({"statuses": c, "excluded": req.get("excluded"), "removed": req.get("removed")})
    gap = cv.safe(issues[0]["reason"], 300) if issues else None
    return {"plan": plan, "commit": commits[0]["attrs"].get("short") if commits else None, "commits": len(commits),
            "pr": pr, "run": run, "gap": gap}


def _ambiguous(view):
    nodes, found = view["nodes"], {}

    def add(kind, rid):
        found.setdefault(kind, []).append(rid)

    for e in view["edges"]:
        if e["basis"] == "inferred":
            add("inferred link", e["id"])
        if (e.get("attrs") or {}).get("ambiguous"):
            add("plan-unbound legacy mapping", e["id"])
    for n in nodes.values():
        a = n.get("attrs") or {}
        if n["type"] == "requirement" and a.get("ambiguity"):
            add("baselines differ", n["id"])
        if a.get("identity_basis") in ("folder-name", "ambiguous"):
            add("weak repository identity", n["id"])
        if n["type"] == "ticket" and a.get("identity") == "key-only":
            add("key-only ticket identity", n["id"])
        if n["type"] == "test_run" and _run_state(a) == "ambiguous":
            add("run with conflicting references", n["id"])
    return {kind: {"total": len(ids), "ids": sorted(ids)[:CAP]} for kind, ids in sorted(found.items())}


def _run_state(attrs):
    """A test run's applicability state: a local run stores a record ({state, ...}), a CI run the text
    "current head" / "earlier head"; anything else reads as no state."""
    app = attrs.get("applicability")
    if isinstance(app, dict):
        return app.get("state")
    return app if isinstance(app, str) else None


def _stale_evidence(view):
    ids = []
    for n in view["nodes"].values():
        a = n.get("attrs") or {}
        if n["lifecycle"] == "source_missing" or (n["type"] == "test_run" and (
                n["lifecycle"] == "historical" or _run_state(a) == "different commit")):
            ids.append(n["id"])
    for e in view["edges"]:
        if e["type"] == "SUPPORTED_BY" and (e.get("attrs") or {}).get("applicability") == "historical":
            ids.append(e["id"])
    return {"total": len(ids), "ids": sorted(ids)[:CAP]}


def _repository(location, _limit):
    return cv._repo(location)


def _row(req, view, out_edges, privacy, seen=None):
    attrs, rev = req["node"]["attrs"], req["revision"].get("attrs") or {}
    text = _text(rev.get("text"), privacy, TEXT)
    scopes = [{"workflow": r["workflow"], "repository": _once(seen, _repository, r.get("location"), 0),
               "alias": r.get("alias") or None, "excluded": bool(r["detail"].get("excluded")),
               **{dim: _brief(r["detail"][dim], seen) for dim in DIMENSIONS}} for r in req["rows"]]
    return {"id": req["id"], "alias": attrs.get("alias") or None, "aliases": dict(attrs.get("aliases") or {}),
            "ordinal": attrs.get("ordinal"), "status": attrs.get("status"), "source": attrs.get("source"),
            "text": text, "excluded": req["excluded"], "critical": _critical(req),
            "statuses": {"combined": req["combined"], "scopes": scopes},
            "compact": _compact(req, view, out_edges, privacy)}


def _requirement_source(key, coverage, privacy, graph):
    """The current requirement snapshot as the index row records it, completed from the history file (read only)."""
    from . import graphbuild
    req = coverage.get("requirements") or {}
    fresh = req.get("reason") in graphbuild.REASONS   # built with reasons: the row's copy is the current one
    src = {}
    if not (fresh and req.get("state") and req.get("completeness") and req.get("fetched_at")):
        found, data = graphstore.read_history(key)
        head = (data or {}).get("head") or {}
        if found == "ok" and (head.get("seq"), head.get("content")) == (graph.get("snapshot"), graph.get("content")):
            src = (data.get("requirements") or {}).get("source") or {}
    gaps = [cv.safe(g, 300) for g in (req.get("gaps") if fresh else src.get("gaps")) or []][:CAP]
    state = req.get("state") or src.get("state") or "unknown"
    reason = req["reason"] if fresh else graphbuild.source_reason(dict(src, state=state)) if state != "unknown" else None
    error = req.get("error") if fresh else src.get("error")
    return {"state": state, "reason": reason,
            "completeness": req.get("completeness") or src.get("completeness") or "unknown",
            "fetched_at": req.get("fetched_at") or src.get("fetched_at"), "gaps": gaps,
            "error": (HIDDEN if privacy else _text(error, False, 200)) if error else None}


# ---------------------------------------------------------------- requirement source diagnostics (read only)
# Why a ticket has no requirements and what would change that, from records already on disk: the stored source reason
# (graphbuild.REASONS), the cached card file, Chitragupta's health record (job errors, back-off, budget), the Jira server
# resolution (jiraserver: Claude Code's definitions, read only) and the day files (KBJobs.jira_wanted's rule). No
# write, process, network or model call; nothing here fetches a card or rebuilds the graph.

REASON_TEXT = {
    "read": "Jira card read; acceptance criteria found",
    "empty": "Jira card read; it has no recognizable acceptance criteria",
    "truncated": "Jira card read in part: the description or a criteria field was cut, later criteria are missing",
    "partial": "Jira card read with gaps",
    "read_failed": "the last Jira card read failed",
    "not_found": "Jira said the issue does not exist",
    "not_cached": "no Jira card is cached for this ticket yet",
}
# The same reasons when a card was cached after the last build: what the graph read then, not what is on disk now.
BUILD_TEXT = {
    "not_cached": "no Jira card was cached when the graph was last built",
    "read_failed": "the Jira card read had failed when the graph was last built",
}
REFRESH = "py -3 \"<plugin>/hooks/run.py\" agent jira-card %s"
REFRESH_NOTE = "a command you run yourself; it makes one model call through the read-only Jira job and caches the card"
NO_LINK = "ticket-level evidence; not associated with any requirement (no implementation or verification coverage)"
INVENTORY = (("commits", "commit"), ("code_changes", "code_change"), ("test_runs", "test_run"))
INVENTORY_CAP = 3
_FETCH = ("not_cached", "read_failed")


def _card_now(key):
    """The cached card file as it is now (it may be newer than the graph): {cached, fetched_at, found, failed}."""
    rec = common.read_json(common.hp("data", "jira", key + ".json"), {}) or {}
    if not isinstance(rec, dict) or not rec:
        return {"cached": False, "fetched_at": None, "found": None, "failed": False}
    card = rec.get("card") if isinstance(rec.get("card"), dict) else {}
    return {"cached": True, "fetched_at": rec.get("fetched_at") or None,
            "found": card.get("found") if isinstance(card.get("found"), bool) else None,
            "failed": bool(rec.get("error") or card.get("error"))}


def _later(a, b):
    """`a` is a later time than `b` (either may be missing)."""
    ta, tb = common.parse_ts(a) if a else None, common.parse_ts(b) if b else None
    return bool(ta and tb and ta > tb)


def _jira_state(key, cfg, card):
    """The Jira card jobs as they stand for this ticket (cached records only) and dated observations that no longer
    apply. Never a credential: names, scopes, statuses, times and scrubbed error text."""
    import copy
    from . import configstore, jiraserver, kbjobs, mcpjobs
    health = common.read_json(common.wl("health.json"), {}) or {}
    health = health if isinstance(health, dict) else {}
    res = jiraserver.resolve(cfg, full=True)
    d = jiraserver.diagnostic(cfg, health, key=key, res=res)
    today = common.workday(common.now(), cfg)
    try:
        left = mcpjobs.budget_left(copy.deepcopy(health), cfg, today)
    except (TypeError, ValueError):
        left = None
    jobs_at = (d.get("job") or {}).get("at")
    ok_after = [t for t in (card.get("fetched_at") if card.get("cached") and not card.get("failed") else None,
                            d.get("last_ok")) if t]
    observations = []

    def superseded(at):
        return any(_later(t, at) for t in ok_after)

    b = d.get("backoff")
    backoff = None
    if b:
        backoff = {"at": b["at"], "applies": bool(b["applies"]) and not superseded(b["at"]),
                   "why": cv.safe(b.get("why"), 120), "reason": cv.scrub(b.get("reason"), 200)}
        if not backoff["applies"]:
            observations.append({"at": b["at"], "text": "Jira jobs skipped: %s (%s; no longer applies)" % (
                backoff["reason"], "a later read succeeded" if superseded(b["at"]) else backoff["why"])})
    err = d.get("job_error") if isinstance(d.get("job_error"), dict) else None
    job_error = None
    if err and err.get("error"):
        old = superseded(err.get("at")) or _later(jobs_at, err.get("at"))
        job_error = {"at": err.get("at"), "error": cv.scrub(err.get("error"), 200), "current": not old}
        if old:
            observations.append({"at": err.get("at"), "text": "card job failed: %s (a later run replaced it)"
                                 % job_error["error"]})
    st = d.get("server_state")
    server_state = None
    if isinstance(st, dict) and st.get("state"):
        current = bool(st.get("current")) and not superseded(st.get("at"))
        server_state = {"state": cv.safe(st.get("state"), 40), "at": st.get("at"),
                        "error": cv.scrub(st.get("error"), 200), "current": current}
        if not current:
            observations.append({"at": st.get("at"), "text": "server %s was %s (%s; no longer applies)" % (
                cv.safe(res.get("server"), 80), server_state["state"],
                "a later read succeeded" if superseded(st.get("at")) else "recorded for an earlier definition")})
    queue = kbjobs.card_queue(key, cfg, today)
    job = d.get("job") if isinstance(d.get("job"), dict) else None
    return {
        "status": jiraserver.status_word(res), "server": res.get("server"), "scope": res.get("scope"),
        "how": res.get("how"), "detail": cv.safe(res.get("reason"), 400),
        "candidates": sorted({c["server"] for c in res.get("candidates") or [] if c.get("compatible")})[:10],
        "enabled": bool(d.get("enabled")), "cards": bool(configstore.on(cfg, "mcp.jira.cards")),
        "budget_left": left, "reserve": kbjobs.reserve(cfg, today),
        "enrichment_reserve": kbjobs.enrichment_reserve(cfg, today), "queue": queue, "backoff": backoff,
        "job": {"at": job.get("at"), "rc": job.get("rc"), "calls": job.get("calls")} if job else None,
        "job_error": job_error, "server_state": server_state, "last_ok": d.get("last_ok"),
        "observations": sorted(observations, key=lambda o: str(o["at"] or ""), reverse=True)[:5],
    }


def _fetch_action(key, jira):
    """Why the card isn't (being) fetched, and what would fetch it. Never asks to rename a server."""
    cmd = "refresh it yourself: `%s` (%s)" % (REFRESH % key, REFRESH_NOTE)
    if not jira["enabled"]:
        return "jobs_off", "Jira jobs are off (mcp.jira.enabled is false), so no card is fetched: turn on \"Use the " \
                           "Jira MCP\" in /cg:setup or the dashboard's settings"
    if jira["status"] != "resolved":
        if jira["status"] == "ambiguous":
            return "select_server", "choose which existing Jira MCP server the jobs use: `setup use-jira <server>` " \
                                    "(%s); nothing in Claude Code is renamed or changed" % ", ".join(jira["candidates"])
        if jira["status"] == "scope":
            return "select_server", "select the existing project-scoped Jira server for background jobs: %s" \
                % jira["detail"]
        if jira["status"] == "unsupported":
            return "server_unsupported", "Jira card jobs need a Claude Code MCP server that runs the mcp-atlassian " \
                                         "package; only the official Atlassian remote MCP is there: %s" % jira["detail"]
        return "server_missing", "no Claude Code MCP server runs the mcp-atlassian package, so card jobs can't run: " \
                                 "add one in Claude Code (any name works; see the install guide): %s" % jira["detail"]
    if not jira["cards"]:
        return "cards_off", "Jira card jobs are off (mcp.jira.cards is false): turn on \"Ticket cards\", or %s" % cmd
    b = jira.get("backoff")
    if b and b["applies"]:
        return "backoff", "Jira jobs for server %s are %s after a skip (%s): they retry then, or %s" % (
            jira["server"], b["why"], b["reason"], cmd)
    s = jira.get("server_state")
    if s and s["current"]:
        return "server_offline", "the Jira server %s was %s at %s (%s): fix it in Claude Code (/mcp), then %s" % (
            jira["server"], s["state"], s["at"], s["error"], cmd)
    if jira["budget_left"] is not None and jira["budget_left"] <= jira["reserve"]:
        return "budget", "today's MCP job budget is used up (%d left, %d kept for the worklog): the card is " \
                         "fetched on a later work day while %s is still active, or %s" % (
                             jira["budget_left"], jira["reserve"], key, cmd)
    if jira["budget_left"] is not None and jira["budget_left"] <= jira["enrichment_reserve"]:
        return "budget", "the remaining MCP jobs are reserved for the worklog and Active tickets. " + cmd
    q = jira["queue"]
    if q["state"] == "inactive":
        return "outside_queue", "%s has no recorded activity in the last %d work days, so background card jobs don't " \
                                "pick it: %s" % (key, q["days"], cmd)
    if q["state"] == "not_in_jira":
        return "not_in_jira", "Jira recently said %s does not exist, so card jobs skip it for a week: check the key" % key
    if q["state"] == "card_current":
        return "refresh", "a card for %s is cached; %s" % (key, cmd)
    e = jira.get("job_error")
    if e and e["current"]:
        return "retry", "the last card job failed at %s (%s): it is retried by the next background run, or %s" % (
            e["at"], e["error"], cmd)
    return "queued", "the card is queued for the next background run (at most 2 cards a run), or %s" % cmd


def _source_actions(key, src, graph, card, jira, live):
    """The next actions when no requirement is read (first = `next_action`), from the actual condition. Index
    freshness (`behind`) and the source state are independent: both appear when both apply."""
    actions, reason = [], src.get("reason")
    newer = card["cached"] and (not src.get("fetched_at") or _later(card["fetched_at"], src.get("fetched_at")))
    if graph.get("stale") and newer:
        actions.append(("sync", "a Jira card is cached now (read %s) that the graph hasn't read yet: the next "
                                "background run syncs the graph (`cli graph rebuild` when you ask for a rebuild)"
                        % card["fetched_at"]))
    elif reason == "not_found":
        actions.append(("check_key", "Jira said %s does not exist (read %s): check the ticket key" % (
            key, src.get("fetched_at") or "earlier")))
    elif reason == "empty":
        actions.append(("add_criteria", "the Jira card (read %s) has no recognizable acceptance criteria: add an "
                                        "\"Acceptance criteria\" list to the issue or set companion.criteria_fields, "
                                        "then refresh the card: `%s` (%s)" % (src.get("fetched_at"), REFRESH % key,
                                                                             REFRESH_NOTE)))
    elif reason in ("truncated", "partial"):
        actions.append(("review_gaps", "the Jira card was read in part and no criterion could be taken (%s): fix the "
                                       "issue's acceptance criteria, then refresh the card: `%s` (%s)" % (
                                           (src.get("gaps") or ["see the gaps"])[0], REFRESH % key, REFRESH_NOTE)))
    elif reason in _FETCH and jira is not None:
        actions.append(_fetch_action(key, jira))
    if graph.get("stale") and not (actions and actions[0][0] == "sync"):
        actions.append(("sync", "the graph is behind its inputs: the next background run syncs it (`cli graph "
                                "rebuild` when you ask for a rebuild)"))
    if not actions:
        actions.append(("wait", "no requirements read from Jira yet (source: %s)" % (src.get("state") or "unknown")))
    return [{"kind": kind, "text": text} for kind, text in actions]


_CUT = "[truncated]"


def _distinct_commits(rows):
    """One node per commit. The same commit can be recorded twice: by its full SHA (branch scan) and by the short
    prefix a session turn saw. A prefix that belongs to exactly one full SHA in the view is that commit; the node kept
    is the full-SHA one (then the one with a ref, then a current one)."""
    from . import graphbuild
    full = {}
    for n in rows:
        sha = str(n["attrs"].get("sha") or "").lower()
        if n["attrs"].get("sha_basis") == "full" and graphbuild._full_sha(sha):
            full.setdefault(n.get("repo_id") or "", set()).add(sha)
    groups = {}
    for n in rows:
        sha = str(n["attrs"].get("sha") or "").lower()
        repo = n.get("repo_id") or ""
        if repo and len(sha) >= graphbuild.MIN_HEAD and graphbuild._HEX.fullmatch(sha) and \
                n["attrs"].get("sha_basis") != "full":
            match = [f for f in full.get(repo, ()) if f.startswith(sha)]
            sha = match[0] if len(match) == 1 else sha
        groups.setdefault((repo or n["id"], sha or n["id"]), []).append(n)
    return [sorted(g, key=lambda n: (n["attrs"].get("sha_basis") != "full", not n["attrs"].get("ref"),
                                     n["lifecycle"] != "current", n["id"]))[0] for g in groups.values()]


def _test_run_label(node, seen=None):
    """(label, is_test) for a recorded test run: its status and the part of the command that runs the test runner,
    not the `cd` / `git` / redirection around it. Commands are kept cut to a couple of hundred characters, so a runner
    past the cut can't be shown; a complete command with no test runner in it (`mvn test-compile`, recorded before
    the detector learned that goal) is not a test run."""
    from . import testruns
    status = str(node["attrs"].get("status") or "unknown")
    label = str(node.get("label") or "")
    if node["attrs"].get("source") == "ci":   # a check's name, not a command: nothing in it to look for
        return _text(label, False, seen=seen), True
    command = label[len(status) + 2:] if label.startswith(status + ": ") else label
    cut = command.rstrip().endswith(_CUT)
    runner = testruns.runner_part(command.rstrip()[:-len(_CUT)].rstrip(" …") if cut else command)
    if runner:
        whole = not cut or not command.rstrip()[:-len(_CUT)].rstrip(" …").endswith(runner)
        return "%s: %s%s" % (status, _text(runner, False, 160, seen), "" if whole else " …"), True
    if cut:
        return "%s: a test command (its runner is past the part of the command that was recorded)" % status, True
    return "%s: %s" % (status, _text(command, False, 160, seen)), False


def _counts_text(counts):
    c = counts if isinstance(counts, dict) else {}
    parts = ["%d %s" % (c[k], w) for k, w in (("total", "run"), ("passed", "passed"), ("failed", "failed"),
                                              ("errors", "errors"), ("skipped", "skipped"))
             if isinstance(c.get(k), int) and not isinstance(c.get(k), bool)]
    return ", ".join(parts)


def _inventory(view, privacy, hydrate=None):
    """Bounded ticket-level evidence when no requirement is read: counts and the most recent few of each kind, from the
    filtered view only (profile, workflow and location already applied). Never linked to a requirement. A commit
    recorded under its full SHA and its short prefix counts once; a recorded command that turns out not to run a test
    runner is left out of the test runs and counted under `not_tests`. `hydrate` (ids → nodes) completes the few
    listed when the view's rows came without their attributes."""
    seen = {}
    out, any_ = {"note": NO_LINK, "totals": {}, "recent": {}}, False
    for name, kind in INVENTORY:
        rows = [n for n in view["nodes"].values() if n["type"] == kind]
        labels, not_tests = {}, 0
        if kind == "commit":
            rows = _distinct_commits(rows)
        elif kind == "test_run":
            kept = []
            for n in rows:
                labels[n["id"]], is_test = _test_run_label(n, seen)
                if is_test:
                    kept.append(n)
                else:
                    not_tests += 1
            rows = kept
        current = [n for n in rows if n["lifecycle"] == "current"]
        out["totals"][name] = {"total": len(rows), "current": len(current)}
        if kind == "test_run":
            out["totals"][name]["not_tests"] = not_tests
        any_ = any_ or bool(rows)
        recent = sorted(rows, key=lambda n: (n["lifecycle"] == "current", str(n.get("observed_at") or ""), n["id"]),
                        reverse=True)[:INVENTORY_CAP]
        if hydrate:
            full = hydrate([n["id"] for n in recent])
            recent = [full[n["id"]] for n in recent]
        items = []
        for n in recent:
            item = _node(n, privacy)
            if kind == "test_run":
                item["label"] = labels[n["id"]]
                counts = _counts_text(n["attrs"].get("counts"))
                if counts:
                    item["counts"] = counts
            if privacy:   # only kinds, states and times: no subject, path, command or source text
                item["attrs"] = {k: v for k, v in item["attrs"].items() if k in ("short", "status", "state", "source")}
                if kind != "commit":
                    item["label"], item["source_ref"] = HIDDEN, ""
            item["at"] = _text(n.get("observed_at"), False, 40) or None
            items.append(item)
        out["recent"][name] = items
    return out if any_ else None


def _diagnostic(key, cfg, src, graph, live):
    """The `source_diagnostic` block. The Jira part (resolution, jobs, back-off, budget, queue) is read only when no
    requirement is read or the source isn't current; a healthy source costs nothing extra."""
    card = _card_now(key)
    reason = src.get("reason")
    need = not live or src.get("state") != "current"
    jira = _jira_state(key, cfg, card) if need and (reason in _FETCH or graph.get("stale")) else None
    # The source is what the last build read. A card cached since then makes it history, not the current state.
    card_newer = bool(card.get("cached") and (reason == "not_cached" or _later(card.get("fetched_at"),
                                                                                src.get("fetched_at"))))
    text = REASON_TEXT.get(reason, "unknown")
    if card_newer:
        text = BUILD_TEXT.get(reason, text + " (when the graph was last built)")
    out = {"state": src.get("state"), "reason": reason, "reason_text": text, "as_of_build": card_newer,
           "completeness": src.get("completeness"), "fetched_at": src.get("fetched_at"), "gaps": src.get("gaps") or [],
           "error": src.get("error"), "card": card, "jira": jira,
           "observations": (jira or {}).get("observations") or [], "actions": []}
    if jira:
        jira.pop("observations", None)
    if not live:
        out["actions"] = _source_actions(key, src, graph, card, jira, live)
    return out


def _ordinal(req):
    n = req["node"]["attrs"].get("ordinal")
    return n is None, n or 0, req["id"]


def summary(args, cfg=None):
    cfg = cfg if cfg is not None else common.load_config()
    key = args["ticket"]
    privacy = cv._privacy(args, cfg)
    with _reading(key, cfg) as scope:
        graph = _published(scope)
        if scope["state"] == "ok":
            read, seen = scope["read"], {}
            reqs = _requirements(read.core(), seen)
            live = [r for r in reqs if not r["removed"]]
            counted = [r for r in live if not r["excluded"]]
            critical = sorted(r["id"] for r in counted if _critical(r))
            first = set(critical)
            order = sorted(reqs, key=lambda r: (r["id"] not in first, r["removed"]) + _ordinal(r))
            prs = [{"number": n["attrs"].get("number"), "state": n["attrs"].get("state")}
                   for n in read.pull_requests() if not n["attrs"].get("shared")]
            flagged = read.flagged()
            ambiguous, stale_evidence = _ambiguous(flagged), _stale_evidence(flagged)
            evidence = None if live else _inventory(read.inventory(), privacy, read.nodes)
            offset = _offset("summary", args, scope, graph)
            window = order[offset:offset + PAGE_SIZE]
            near, out_edges = read.around(window)
            rows = [_row(r, near, out_edges, privacy, seen) for r in window]
    out = _envelope("summary", cfg, privacy, key, _checked(graph, scope, key, cfg))
    if scope["state"] != "ok":
        return cv._finish(out)
    states = {dim: {} for dim in DIMENSIONS}
    for r in counted:
        for dim in DIMENSIONS:
            states[dim][r["combined"][dim]["state"]] = states[dim].get(r["combined"][dim]["state"], 0) + 1
    coverage = scope["source"].get("coverage") or {}
    req_source = _requirement_source(key, coverage, privacy, graph)
    action_rows = [{"id": r["id"], "aliases": [r["node"]["attrs"].get("alias") or r["id"]], "excluded": r["excluded"],
                    "statuses": r["combined"]} for r in sorted(live, key=_ordinal)]
    issue = min((i for r in sorted(live, key=_ordinal) for i in r["issues"]), key=lambda i: i["rank"], default=None)
    allowed = scope["workflows"]
    diagnostic = _diagnostic(key, cfg, req_source, graph, live)
    out.update({
        "snapshot": dict(req_source, seq=graph["snapshot"], at=graph["built_at"]),
        "requirements": {"total": len(reqs), "current": sum(1 for r in live if r["node"]["attrs"]["status"] == "current"),
                         "unconfirmed": sum(1 for r in live if r["node"]["attrs"]["status"] == "unconfirmed"),
                         "removed": len(reqs) - len(live), "excluded": sum(1 for r in live if r["excluded"])},
        "counts": states,
        "critical": {"total": len(critical), "ids": critical[:CAP]},
        "ambiguous": ambiguous,
        "stale_evidence": stale_evidence,
        "source_coverage": {"requirements": {k: req_source[k] for k in ("state", "reason", "completeness",
                                                                        "fetched_at")},
                            "workflows": len(allowed & set(coverage.get("workflows") or [])),
                            "gaps": [dict(g) for g in coverage.get("gaps") or [] if g.get("workflow") in allowed][:CAP],
                            "unprojected": sum(len(v) for w, v in (coverage.get("unprojected") or {}).items()
                                               if w in allowed)},
        "next_issue": issue,
        "next_action": issue["action"] if issue else
        "refresh the evidence graph before review" if live and graph["stale"] else
        graphmodel.next_action(action_rows, prs, req_source["state"]) if live
        else diagnostic["actions"][0]["text"],
        "source_diagnostic": diagnostic,
        "evidence": evidence,
    })
    return cv._finish(_paged(out, "summary", args, scope, graph, rows, len(order), offset, "rows"))


# ---------------------------------------------------------------- shared text and item helpers

_SCHEME = re.compile(r"(?i)\b(?:javascript|vbscript|data|file):\S*")
PRIVATE = {"commit", "pull_request", "plan_step", "requirement_revision", "requirement"}   # labels that are free text
KEY_ATTRS = {"plan_step": ("step", "kind", "plan"), "code_change": ("path", "state", "verified"),
             "commit": ("short", "mine", "date", "ref", "sha_basis", "identity_basis"),
             "test_case": ("test_type",), "test_run": ("status", "source", "head", "head_basis", "attempt"),
             "observation": ("kind", "outcome", "basis"), "pull_request": ("number", "state", "review", "head", "shared"),
             "release_evidence": ("fact", "environment", "state", "revision")}
ATTR_BYTES = 1024


def _inert(value, limit):
    return _SCHEME.sub("[link]", cv.scrub(value, 2 * limit))[:limit]


def _text(value, privacy, limit=300, seen=None):
    """Untrusted text made inert: redacted, control characters gone, no link of any scheme, no absolute path."""
    return HIDDEN if privacy else _once(seen, _inert, value, limit)


def _label(node, privacy, seen=None):
    if privacy and node["type"] in PRIVATE:
        a = node.get("attrs") or {}
        return {"commit": a.get("short") or "commit", "pull_request": "#%s" % a.get("number"),
                "plan_step": "step %s" % a.get("step")}.get(node["type"], HIDDEN)
    return _text(node.get("label"), False, seen=seen)


def _key_attrs(node, seen=None):
    a = node.get("attrs") or {}
    out = {}
    for name in KEY_ATTRS.get(node["type"], ()):
        value = a.get(name)
        out[name] = _text(value, False, 120, seen) if isinstance(value, str) else value
    if node["type"] == "test_run":
        app = a.get("applicability") or {}
        out["applicability"] = app if isinstance(app, str) else {"state": app.get("state"),
                                                                  "text": _text(app.get("text"), False, seen=seen)}
    if node["type"] == "pull_request":
        out["ci"] = (a.get("ci") or {}).get("state")
    if a.get("pinned"):
        out.update(pinned=True, note=_text(a.get("note"), False, seen=seen))
    return out if cv._size(out) <= ATTR_BYTES else {"truncated": True}


def _node(node, privacy, seen=None):
    return {"id": node["id"], "type": node["type"], "label": _label(node, privacy, seen), "lifecycle": node["lifecycle"],
            "attrs": _key_attrs(node, seen), "source_ref": _text(node.get("source_ref"), False, seen=seen)}


def _edge(edge, seen=None):
    if edge is None:
        return None
    a = edge.get("attrs") or {}
    out = {"id": edge["id"], "type": edge["type"], "basis": edge["basis"], "confidence": edge.get("confidence"),
           "scope": edge.get("scope") or "", "lifecycle": edge["lifecycle"],
           "evidence_ref": _text(edge.get("evidence_ref"), False, seen=seen),
           "declarations": [{"by": _text(d.get("by"), False, 80, seen), "at": d.get("at"),
                             "ref": _text(d.get("ref"), False, seen=seen)} for d in (a.get("declarations") or [])[:10]]}
    for name in ("applicability", "reason", "coverage", "outcome", "criterion", "ambiguous", "plan_binding"):
        if a.get(name) not in (None, ""):
            out[name] = _text(a[name], False, seen=seen) if isinstance(a[name], str) else a[name]
    return out


def _offset(view, args, scope, graph):
    return cv.read_cursor(args.get("cursor"), view, _cursor_ref(view, args), scope["generation"], _bound(scope, graph))


def _paged(out, view, args, scope, graph, window, total, offset, name="items"):
    """Put as much of `window` (the formatted items from `offset` on, at most one page) into `out` as fits, with a
    cursor at the first item left out. A page is measured with the cursor it really carries."""
    def build(page):
        nxt = offset + len(page)
        return dict(out, **{name: page, "total": total, "offset": offset, "next_cursor": cv.make_cursor(
            view, _cursor_ref(view, args), nxt, scope["generation"], _bound(scope, graph)) if nxt < total else None})

    page, _ = cv._page(window, 0, build)
    out.update(build(page))
    return out


# ---------------------------------------------------------------- trace

LAYERS = ("plan steps", "code changes", "commits", "tests and runs", "pull requests", "release evidence")
LAYER_OF = {"plan_step": "plan steps", "code_change": "code changes", "commit": "commits",
            "test_case": "tests and runs", "test_run": "tests and runs", "observation": "tests and runs",
            "pull_request": "pull requests", "release_evidence": "release evidence"}
LINKS = ("ADDRESSED_BY", "IMPLEMENTED_BY", "COVERED_BY_TEST", "SUPPORTED_BY")
WALK = {"requirement_revision": LINKS, "plan_step": ("IMPLEMENTED_BY",), "code_change": ("PART_OF_COMMIT",),
        "test_case": ("EXECUTED_IN",), "pull_request": ("CHECKED_BY",),
        "commit": ("INCLUDED_IN_PR", "HAS_RELEASE_EVIDENCE", "EQUIVALENT_TO", "CHERRY_PICKED_FROM", "SQUASHED_INTO")}
WALKED = {t for types in WALK.values() for t in types}
LOOSE = ("commit", "pull_request", "test_run")
OLD = ("superseded", "historical", "removed")
TICKET_LEVEL = "ticket-level evidence; not linked to this requirement"


def _occurrences(key, rid, snapshot):
    """The requirement's recorded occurrences up to the index's published sequence: a history file ahead of the index
    (an interrupted publication) never shows through."""
    found, data = graphstore.read_history(key)
    entry = (((data or {}).get("requirements") or {}).get("logical") or {}).get(rid) if found == "ok" else None
    from .graphbuild import revision_id
    return [{"seq": h.get("seq"), "at": h.get("at"), "event": h.get("event"), "revision": revision_id(rid, h["revision"])}
            for h in (entry or {}).get("history") or [] if isinstance(h, dict) and h.get("revision")
            and not (isinstance(h.get("seq"), int) and snapshot is not None and h["seq"] > snapshot)][-CAP:]


def _walk(read, starts, kinds, edge_ok, node_ok):
    """Breadth first from `starts` over the layered links: {node id: (its type, the edge that first reached it)}. One
    step's edges and nodes are read together; both ends of each are visible, so nothing hidden is reached."""
    reached, frontier, kinds = {}, list(starts), dict(kinds)
    while frontier:
        out = read.out_edges(frontier, WALKED)
        near = read.slim([e["dst"] for edges in out.values() for e in edges])
        step = []
        for src in frontier:
            for e in out.get(src, []):
                dst = near.get(e["dst"])
                if e["type"] not in WALK.get(kinds[src], ()) or not edge_ok(e) or dst is None \
                        or dst["id"] in reached or dst["type"] not in LAYER_OF or not node_ok(dst):
                    continue
                reached[dst["id"]] = (dst["type"], e)
                kinds[dst["id"]] = dst["type"]
                step.append(dst["id"])
        frontier = step
    return reached


def _review_item(item):
    edge, node = item.get("edge") or {}, item["node"]
    attrs = node.get("attrs") or {}
    return bool(node["lifecycle"] != "current" or edge.get("basis") == "inferred" or edge.get("ambiguous")
                or edge.get("applicability") not in (None, "", "current")
                or any(str(v).lower() in ("failed", "failure", "error", "fail")
                       for v in (edge.get("outcome"), attrs.get("status"), attrs.get("outcome"), attrs.get("ci"))))


def trace(args, cfg=None):
    """One requirement: its occurrences and revisions, then what reaches it, layer by layer, each item with the edge
    that reached it; then the ticket-level evidence not linked to it. Paged over all items."""
    cfg = cfg if cfg is not None else common.load_config()
    key = args["ticket"]
    privacy = cv._privacy(args, cfg)
    history, basis = bool(args.get("history")), args.get("basis")

    def edge_ok(e):
        return (history or e["lifecycle"] not in OLD) and not (basis and e["type"] in LINKS and e["basis"] != basis)

    def node_ok(n):
        return history or n["lifecycle"] not in OLD

    with _reading(key, cfg) as scope:
        graph = _published(scope)
        if scope["state"] == "ok":
            if not args.get("requirement"):
                raise ValueError("trace needs a requirement (gr_ id, alias or R<n>)")
            read = scope["read"]
            reqs = read.requirements()
            rid = resolve_requirement(key, args["requirement"], args.get("workflow"), {"nodes": reqs})
            a = reqs[rid]["attrs"]
            current = a.get("revision")
            revisions = sorted(read.revisions(rid), key=lambda n: (n["id"] != current, n["id"]))
            shown = [r for r in revisions if history or r["id"] == current]
            reached = _walk(read, [r["id"] for r in shown], {r["id"]: r["type"] for r in shown}, edge_ok, node_ok)
            linked = sorted(reached, key=lambda i: (LAYERS.index(LAYER_OF[reached[i][0]]), i))
            offset = _offset("trace", args, scope, graph)
            page = linked[offset:offset + PAGE_SIZE]
            membership = reached
            if basis:
                membership = _walk(read, [r["id"] for r in shown], {r["id"]: r["type"] for r in shown},
                                   lambda e: history or e["lifecycle"] not in OLD, node_ok)
            unlinked, loose = read.loose(LOOSE, OLD, history, set(membership), max(0, offset - len(linked)),
                                         PAGE_SIZE - len(page))
            newer = read.out_edges([r["id"] for r in revisions], ("SUPERSEDES",))
            supersedes = [e["id"] for r in revisions for e in newer.get(r["id"], []) if edge_ok(e)][:CAP]
            nodes = read.nodes(page + loose + [current])
            edges = read.edges([reached[i][1]["id"] for i in page] + supersedes)
    out = _envelope("trace", cfg, privacy, key, _checked(graph, scope, key, cfg))
    if scope["state"] != "ok":
        return cv._finish(out)
    seen = {}
    items = [{"layer": LAYER_OF[reached[i][0]], "node": _node(nodes[i], privacy, seen),
              "edge": _edge(edges[reached[i][1]["id"]], seen)} for i in page]
    items += [{"layer": "ticket evidence", "node": _node(nodes[i], privacy, seen), "edge": None, "note": TICKET_LEVEL}
              for i in loose]
    totals = dict.fromkeys(LAYERS, 0)
    for kind, _ in reached.values():
        totals[LAYER_OF[kind]] += 1
    totals["ticket evidence"] = unlinked
    occurrences = _occurrences(key, rid, graph["snapshot"])
    for item in items:
        item["review"] = _review_item(item)
    out.update(filtered_count=len(membership) - len(linked), requirement={
        "id": rid, "alias": a.get("alias") or None, "aliases": dict(a.get("aliases") or {}), "status": a.get("status"),
        "source": a.get("source"), "text": _text((nodes.get(current) or {}).get("attrs", {}).get("text"), privacy, TEXT,
                                                seen),
        "revisions": [{"id": r["id"], "lifecycle": r["lifecycle"], "digest": r["attrs"].get("digest"),
                       "text": _text(r["attrs"].get("text"), privacy, TEXT, seen),
                       "first_seen": r["attrs"].get("first_seen"), "confirmed_in": r["attrs"].get("confirmed_in") or []}
                      for r in shown[:CAP]],
        "occurrences": occurrences if history else occurrences[-5:],
        "supersedes": [_edge(edges[e], seen) for e in supersedes]},
        totals=totals, filters={"basis": basis, "history": history})
    return cv._finish(_paged(out, "trace", args, scope, graph, items, len(linked) + unlinked, offset))


# ---------------------------------------------------------------- changes

EVENTS = ("added", "modified", "removed", "restored")
CATEGORIES = ("requirements", "implementation", "tests", "delivery", "invalidated", "updated", "gaps", "status",
              "source")


def _since(journal, value):
    """→ (since sequence, None) or (None, reason)."""
    head = journal[-1]
    since = int(value) if value is not None else (head.get("prev") or 0)
    if value is None and head.get("baseline"):
        return None, "reset by recovery"
    seqs = {e["seq"] for e in journal}
    if since == 0:
        first = journal[0]
        return (0, None) if first["seq"] == 1 and first.get("prev") is None and not first.get("baseline") \
            else (None, "dropped by retention")
    if since in seqs:
        return since, None
    return None, ("dropped by retention" if since < journal[0]["seq"] else "unknown sequence")


def _window(journal, since, generation):
    """→ (the entries after `since`, None), or (None, reason) when they are not one continuous window of this
    profile generation."""
    by_seq = {e["seq"]: e for e in journal}
    entries = [e for e in journal if e["seq"] > since]
    if since and by_seq[since].get("profile_generation") != generation:
        return None, "from another profile generation (profile changed)"
    previous = since or None
    for e in entries:
        if e.get("profile_generation") != generation:
            return None, "profile changed"
        if e.get("baseline"):
            return None, "reset by recovery"
        if e.get("prev") != previous:
            return None, "history is not continuous after %s" % since
        previous = e["seq"]
    return entries, None


def _fold(entries):
    reqs, ev, status, source, more, coarse = {}, {}, {}, [], 0, False
    for e in entries:
        d, seq = e.get("delta") or {}, e["seq"]
        more += int(d.get("more") or 0)
        coarse = coarse or bool(d.get("coarse"))
        for event in EVENTS:
            for rid in (d.get("requirements") or {}).get(event) or []:
                reqs[rid] = (event, seq)
        for name in ("added", "removed", "changed"):
            for row in (d.get("evidence") or {}).get(name) or []:
                rid, typ, workflow, location, repo_id = (list(row) + ["", "", "", "", ""])[:5]
                prev = (ev.get(rid) or {}).get("state")
                if name == "removed" and prev == "added":
                    del ev[rid]   # came and went inside the window
                    continue
                state = ("changed" if prev == "removed" else "added") if name == "added" else \
                    "removed" if name == "removed" else ("added" if prev == "added" else "changed")
                ev[rid] = {"state": state, "type": typ, "workflow": workflow, "location": location,
                           "repo_id": repo_id, "seq": seq}
        for t in d.get("status") or []:
            k = (t.get("requirement"), t.get("workflow") or "", t.get("dimension"))
            if k in status:
                status[k][1:] = [t.get("to"), seq]
            else:
                status[k] = [t.get("from"), t.get("to"), seq]
        if d.get("source"):
            source.append(dict(d["source"], seq=seq))
    return reqs, ev, status, source, more, coarse


def _history_evidence_allowed(rid, evidence, scope, nodes):
    """A pruned historical item needs retained scope proof; absence is not permission."""
    if evidence["workflow"] and evidence["workflow"] not in scope["workflows"]:
        return False
    if evidence["location"]:
        return scope["location_ok"](evidence["location"])
    repo = evidence.get("repo_id") or ""
    if repo:
        return any(scope["location_ok"](place) for place in scope["places"].get(repo, ()))
    return rid in nodes or bool(evidence["workflow"])


def _current_state(view):
    reqs = _requirements(view, {})
    live = [r for r in reqs if not r["removed"] and not r["excluded"]]
    counts = {dim: {} for dim in DIMENSIONS}
    for r in live:
        for dim in DIMENSIONS:
            counts[dim][r["combined"][dim]["state"]] = counts[dim].get(r["combined"][dim]["state"], 0) + 1
    return {"requirements": len(reqs), "counts": counts}


def _entries(key, graph, since, generation):
    """→ (from, to, the folded published window after `since`), or (None, None, why there is none)."""
    data = _published_history(key, graph)
    if data is None:
        return None, None, "history unavailable"
    journal = data["journal"]
    since, why = _since(journal, since)
    if why:
        return None, None, why
    entries, why = _window(journal, since, generation)
    if why:
        return None, None, why
    *folded, more, coarse = _fold(entries)
    if more or coarse:
        return None, None, "history delta was truncated; scoped changes are unavailable"
    return since, journal[-1]["seq"], folded


def _changed(folded, scope, known, hidden):
    """The folded window as items in order, for authorized scopes only; labels are added to the page. `known`: the
    visible nodes among the window's ids; `hidden`: those in the index, not for this caller."""
    reqs, ev, status, source = folded
    items = []
    for rid, (event, seq) in reqs.items():
        if rid in known:
            items.append({"category": "requirements", "kind": event, "id": rid, "seq": seq, "label": None})
    for rid, e in ev.items():
        if rid in hidden or not _history_evidence_allowed(rid, e, scope, known):
            continue
        node = known.get(rid)
        if e["state"] == "removed" or (e["state"] == "changed" and node and node["lifecycle"] in OLD + ("source_missing",)):
            category = "invalidated"
        elif e["type"] in ("pull_request", "release_evidence"):
            category = "delivery"
        elif e["state"] == "added" and e["type"] in ("commit", "code_change"):
            category = "implementation"
        elif e["state"] == "added" and e["type"] in ("test_case", "test_run", "observation"):
            category = "tests"
        else:
            category = "updated"
        items.append({"category": category, "kind": e["type"], "state": e["state"], "id": rid, "seq": e["seq"],
                      "label": None})
    for (rid, workflow, dim), (before, after, seq) in status.items():
        # A ticket-level aggregate has no durable historical workflow scope.
        if before == after or rid in hidden or not workflow or workflow not in scope["workflows"]:
            continue
        row = {"kind": dim, "id": rid, "workflow": workflow, "from": before, "to": after, "seq": seq, "label": None}
        items.append(dict(row, category="status"))
        best = _BEST.get(dim)
        if before is not None and after is not None and (after == best) != (before == best):
            items.append(dict(row, category="gaps", state="closed" if after == best else "opened"))
    for s in source:
        items.append({"category": "source", "kind": "requirements source", "from": s.get("from"), "to": s.get("to"),
                      "seq": s["seq"], "id": None, "label": None})
    items.sort(key=lambda i: (-i["seq"], CATEGORIES.index(i["category"]), str(i.get("id") or ""),
                              str(i.get("kind") or "")))
    return items


def changes(args, cfg=None):
    """What changed after journal sequence `since` (default: the entry before the head), folded, for authorized
    scopes only. Any doubt about continuity or the profile generation → `baseline: "unavailable"` with the reason."""
    cfg = cfg if cfg is not None else common.load_config()
    key = args["ticket"]
    privacy = cv._privacy(args, cfg)
    with _reading(key, cfg) as scope:
        graph = _published(scope)
        if scope["state"] == "ok":
            read = scope["read"]
            current = _current_state(read.core())
            since, to, folded = _entries(key, graph, args.get("since"), scope["generation"])
            if to is not None:
                ids = list(dict.fromkeys([*folded[0], *folded[1], *(at[0] for at in folded[2])]))
                items = _changed(folded, scope, read.slim(ids), read.hidden(ids))
                offset = _offset("changes", args, scope, graph)
                page = items[offset:offset + PAGE_SIZE]
                nodes = read.nodes([i["id"] for i in page if i["id"]])
    out = _envelope("changes", cfg, privacy, key, _checked(graph, scope, key, cfg))
    if scope["state"] != "ok":
        return cv._finish(out)
    if to is None:
        out.update(baseline="unavailable", reason=folded, current=current, items=[], total=0, totals={}, offset=0,
                   next_cursor=None)
        return cv._finish(out)
    seen = {}
    for item in page:
        node = nodes.get(item["id"])
        if node:
            named = item["category"] in ("requirements", "status", "gaps")   # about a requirement: by its alias
            item["label"] = (node["attrs"].get("alias") or None) if named else _label(node, privacy, seen)
    totals = {c: sum(1 for i in items if i["category"] == c) for c in CATEGORIES}
    out.update(baseline="ok", reason=None, entries=len({i["seq"] for i in items}), totals=totals,
               more=0, coarse=False, current=current, **{"from": since, "to": to})
    return cv._finish(_paged(out, "changes", args, scope, graph, page, len(items), offset))


# ---------------------------------------------------------------- resume: called by companionviews.detail and companioncli

RESUME_CAP = 10
NEW = {"commits": ("commit",), "tests": ("test_run", "observation"), "prs": ("pull_request", "release_evidence")}
NOT_YET = {"not_built": "the evidence graph is not built yet",
           "rebuilding": "the evidence graph is rebuilding for the current profile"}


def checkpoint(ticket, cfg=None):
    """The ticket's journal position now, for a workflow's `graph_checkpoint`: {seq, at, profile_generation}, or None
    when there is nothing to record (no index, an index or head of another profile generation, no history). Reads
    only. A graph behind its inputs records the older position, so what follows is reported as new, never lost."""
    cfg = cfg if cfg is not None else common.load_config()
    scope = _scope(ticket, cfg)
    if scope["state"] != "ok":
        return None
    graph = _published(scope)
    data = _published_history(ticket, graph)
    if data is None or data["journal"][-1].get("profile_generation") != scope["generation"]:
        return None
    return {"seq": graph["snapshot"], "content": graph["content"], "at": common.now_iso(),
            "profile_generation": scope["generation"]}


def _applies(node):
    """A delta item's applicability now: a run's own state, else the node's lifecycle; gone from the graph → removed."""
    if node is None:
        return "removed"
    app = (node.get("attrs") or {}).get("applicability")
    if isinstance(app, dict):
        return app.get("state") or "unknown"
    return app if isinstance(app, str) and app else node.get("lifecycle")


def _listed(items):
    items = sorted(items, key=lambda i: (-(i.get("seq") or 0), str(i.get("id") or ""), str(i.get("kind") or "")))
    return {"total": len(items), "items": items[:RESUME_CAP]}


def _since_mark(journal, mark, generation):
    """→ (entries after the checkpoint, None) or (None, why the checkpoint counts as absent)."""
    if not isinstance(mark, dict) or not mark:
        return None, "no graph checkpoint recorded yet"
    if mark.get("profile_generation") != generation:
        return None, "the checkpoint is from another profile generation"
    seq = mark.get("seq")
    if not journal or not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
        return None, "history unavailable" if not journal else "the checkpoint is unreadable"
    since, why = _since(journal, seq)
    if why:
        return None, {"unknown sequence": "the checkpoint is not in the graph history"}.get(
            why, "the checkpoint's history was " + why)
    if mark.get("content") and next(e for e in journal if e["seq"] == seq).get("content") != mark["content"]:
        return None, "the checkpoint names another graph publication"
    return _window(journal, since, generation)


def resume(ticket, workflow, since, cfg=None, privacy=False):
    """Resume's bounded graph delta for one workflow since its `graph_checkpoint` (`since`): completed since, newly
    invalidated, outstanding requirements, new commits / tests / pull requests / Jira changes, and the one next
    action; each list at most RESUME_CAP items beside its total. A checkpoint that is missing, of another profile
    generation or no longer continuous with the journal counts as absent: no delta, the reason, and still the
    outstanding requirements and next action. Not built, rebuilding or behind → {state: "unavailable", reason}.
    One way only: companionviews.detail and companioncli call this; it never calls companion.resume or them."""
    cfg = cfg if cfg is not None else common.load_config()
    try:
        scope = _scope(ticket, cfg)
    except PermissionError as exc:
        return {"state": "unavailable", "reason": str(exc)}
    if scope["state"] != "ok":
        return {"state": "unavailable", "reason": NOT_YET[scope["state"]]}
    if _stale(ticket, cfg, scope):
        return {"state": "unavailable", "reason": "the evidence graph is behind; it catches up on the next background run"}
    if workflow not in scope["workflows"]:
        return {"state": "unavailable", "reason": "this task is not in the evidence graph yet"}
    view, generation = _filtered(scope["rows"], scope), scope["generation"]
    nodes = view["nodes"]

    def alias(r):
        a = r["node"]["attrs"]
        return _text((a.get("aliases") or {}).get(workflow) or a.get("alias") or r["id"], False, 40)

    reqs = sorted((r for r in _requirements(view) if not r["removed"]), key=lambda r: (
        r["node"]["attrs"].get("ordinal") is None, r["node"]["attrs"].get("ordinal") or 0, r["id"]))
    own = {r["id"]: next((row for row in r["rows"] if row["workflow"] == workflow), None) for r in reqs}
    mine = [r for r in reqs if own[r["id"]]] or reqs   # this task's requirements; all of them before it has a baseline

    def statuses(r):
        row = own[r["id"]]
        if row and row.get("detail"):
            return {dim: _brief(row["detail"][dim]) for dim in DIMENSIONS}, bool(row["detail"].get("excluded"))
        return r["combined"], r["excluded"]

    action_rows, outstanding = [], []
    for r in mine:
        st, excluded = statuses(r)
        action_rows.append({"id": r["id"], "aliases": [alias(r)], "excluded": excluded, "statuses": st})
        if graphmodel.issues(action_rows[-1]):
            outstanding.append({"id": r["id"], "label": alias(r), "statuses": {dim: st[dim]["state"] for dim in DIMENSIONS}})
    prs = [{"number": n["attrs"].get("number"), "state": n["attrs"].get("state")}
           for n in nodes.values() if n["type"] == "pull_request" and not n["attrs"].get("shared")]
    graph = _published(scope)
    source_state = _requirement_source(ticket, scope["source"].get("coverage") or {}, privacy, graph)["state"]
    data = _published_history(ticket, graph)
    journal = data.get("journal") if data else None
    entries, why = _since_mark(journal, since, generation)
    if entries is not None and any((e.get("delta") or {}).get("more") or (e.get("delta") or {}).get("coarse")
                                   for e in entries):
        entries, why = None, "history delta was truncated; scoped changes are unavailable"
    out = {"state": "ok", "checkpoint": {"state": "absent" if why else "ok", "reason": why,
                                         "seq": (since or {}).get("seq") if not why else None,
                                         "at": (since or {}).get("at") if not why else None},
           "to": journal[-1]["seq"] if journal else None,
           "outstanding": {"total": len(outstanding), "items": outstanding[:RESUME_CAP]},
           "next_action": graphmodel.next_action(action_rows, prs, source_state)}
    completed, invalidated, new = [], [], {name: [] for name in ("commits", "tests", "prs", "jira")}
    if entries is not None:
        reqs_seen, ev, status, source, more, coarse = _fold(entries)
        hidden = {n["id"] for n in scope["rows"][0]} - set(nodes)
        labels = {r["id"]: alias(r) for r in reqs}
        for rid, (event, seq) in reqs_seen.items():
            if rid not in hidden:
                new["jira"].append({"kind": "requirement " + event, "id": rid, "label": labels.get(rid), "seq": seq})
        for s in source:
            new["jira"].append({"kind": "requirements source", "id": None, "label": "%s → %s" % (s.get("from"), s.get("to")),
                                "seq": s["seq"]})
        for rid, e in ev.items():
            if rid in hidden or (e["workflow"] and e["workflow"] != workflow) or \
                    not _history_evidence_allowed(rid, e, scope, nodes):
                continue
            node = nodes.get(rid)
            item = {"kind": e["type"], "state": e["state"], "id": rid, "seq": e["seq"],
                    "label": _label(node, privacy) if node else None, "applicability": _applies(node)}
            if e["type"] == "test_run" and node:
                item["outcome"] = _text((node.get("attrs") or {}).get("status"), False, 40)
            if e["state"] == "removed" or (e["state"] == "changed" and node and node["lifecycle"] in OLD + ("source_missing",)):
                invalidated.append(item)
                continue
            for name, kinds in NEW.items():
                if e["type"] in kinds and (e["state"] == "added" or name == "prs"):
                    new[name].append(item)
        for (rid, w, dim), (before, after, seq) in status.items():
            # Only a task-qualified historical status has durable scope.
            skip = w != workflow if w else True
            if before == after or rid in hidden or skip:
                continue
            row = {"kind": dim, "id": rid, "label": labels.get(rid), "from": before, "to": after, "seq": seq}
            if after == _BEST[dim]:
                completed.append(row)
            elif before == _BEST[dim]:
                invalidated.append(dict(row, kind=dim + " no longer complete"))
        out.update(more=more, coarse=coarse)
    out.update(completed=_listed(completed), invalidated=_listed(invalidated),
               new={name: _listed(items) for name, items in new.items()})
    return out


def shrink_resume(env):
    """A shrink step for an envelope holding a resume delta as `graph`: three items per list."""
    g = env.get("graph") or {}
    for part in [g.get(k) for k in ("completed", "invalidated", "outstanding")] + list((g.get("new") or {}).values()):
        if isinstance(part, dict):
            part["items"] = part["items"][:3]


# ---------------------------------------------------------------- dispatch and text

def read(args):
    """The one entry point: validate, then dispatch."""
    view = _validate(args)
    return {"summary": summary, "trace": trace, "changes": changes}[view](args)


def _line(value):
    return " ".join(str(value if value is not None else "").split())


def _source_lines(d):
    """The requirement source, its gaps and the Jira card jobs' cached diagnostics, as plain lines."""
    then = " (last build)" if d.get("as_of_build") else ""
    lines = ["Source%s: %s (state %s, reason %s, completeness %s%s)" % (
        then, _line(d.get("reason_text")), d.get("state"), d.get("reason"), d.get("completeness"),
        ", read %s" % d["fetched_at"] if d.get("fetched_at") else "")]
    if d.get("as_of_build"):
        lines.append("Card now: cached%s; the graph hasn't read it yet" % (
            ", read %s" % d["card"]["fetched_at"] if (d.get("card") or {}).get("fetched_at") else ""))
    if d.get("error"):
        lines.append("Source error%s: %s" % (then, _line(d["error"])))
    for g in (d.get("gaps") or [])[:5]:
        lines.append("Gap%s: %s" % (then, _line(g)))
    j = d.get("jira")
    if j:
        lines.append("Jira server: %s%s: %s" % (j.get("status"), " %s (%s scope)" % (j["server"], j.get("scope"))
                                                if j.get("server") else "", _line(j.get("detail"))))
        q = j.get("queue") or {}
        lines.append("Jira card jobs: %s, cards %s, budget left today %s, %s%s" % (
            "on" if j.get("enabled") else "off (mcp.jira.enabled)", "on" if j.get("cards") else "off (mcp.jira.cards)",
            j.get("budget_left"), {"queued": "in the recent-activity queue", "inactive": "not active in the last %s "
                                   "work days" % q.get("days"), "card_current": "card current",
                                   "not_in_jira": "skipped (Jira said the key doesn't exist)",
                                   "placeholder": "a placeholder key"}.get(q.get("state"), "queue unknown"),
            ", last active %s" % q["last_active"] if q.get("last_active") else ""))
        b = j.get("backoff")
        if b and b.get("applies"):
            lines.append("Jira back-off: %s (skip at %s: %s)" % (_line(b.get("why")), b.get("at"), _line(b.get("reason"))))
        e = j.get("job_error")
        if e and e.get("current"):
            lines.append("Last card job error (%s): %s" % (e.get("at"), _line(e.get("error"))))
        s = j.get("server_state")
        if s and s.get("current"):
            lines.append("Jira server state (%s): %s %s" % (s.get("at"), s.get("state"), _line(s.get("error"))))
    for o in d.get("observations") or []:
        lines.append("Earlier (%s): %s" % (o.get("at"), _line(o.get("text"))))
    return lines


def _evidence_lines(ev):
    t = ev.get("totals") or {}
    def count(name):
        n = (t.get(name) or {}).get("total", 0)
        return "%d %s" % (n, name.replace("_", " ")[:-1] if n == 1 else name.replace("_", " "))
    lines = ["Evidence on this ticket: %s. %s" % (", ".join(count(name) for name, _ in INVENTORY),
                                                 _line(ev.get("note"))[:1].upper() + _line(ev.get("note"))[1:])]
    skipped = (t.get("test_runs") or {}).get("not_tests") or 0
    if skipped:
        lines.append("Not counted as test runs: %d recorded command%s that run%s no test runner (e.g. a test compile)"
                     % (skipped, "" if skipped == 1 else "s", "s" if skipped == 1 else ""))
    for name, _ in INVENTORY:
        for item in (ev.get("recent") or {}).get(name) or []:
            a = item.get("attrs") or {}
            extra = a.get("status") or a.get("short") or a.get("state") or ""
            lines.append("- %s: %s%s%s%s" % (name.replace("_", " ")[:-1], _line(item.get("label")),
                                            " [%s]" % _line(extra) if extra and extra not in str(item.get("label")) else "",
                                            " [%s]" % _line(item["counts"]) if item.get("counts") else "",
                                            " (%s)" % item["at"] if item.get("at") else ""))
    return lines


def render_text(env):
    """Plain text for the CLI and MCP: every value is already inert; nothing here makes a link or markup."""
    op = env.get("operation", "")
    g = env.get("graph") or {}
    lines = ["%s %s: graph %s%s" % (env.get("ticket"), op.replace("graph_", ""), g.get("state"),
                                    " (inputs moved since the last build)" if g.get("stale") else "")]
    if g.get("state") not in ("ok", "behind"):
        lines.append({"rebuilding": "The index is being rebuilt for the current profile; try again shortly.",
                      "not_built": "Not built yet; the background run builds it."}.get(g.get("state"), ""))
        return "\n".join(l for l in lines if l)
    if op == "graph_summary":
        r = env.get("requirements") or {}
        d = env.get("source_diagnostic") or {}
        lines.append("Next: %s" % _line(env.get("next_action")))
        for a in (d.get("actions") or [])[1:]:
            lines.append("Also: %s" % _line(a.get("text")))
        if d:
            lines += _source_lines(d)
        lines.append("Requirements: %s total, %s current, %s unconfirmed, %s removed, %s excluded" % tuple(
            r.get(k, 0) for k in ("total", "current", "unconfirmed", "removed", "excluded")))
        for row in env.get("rows") or []:
            c = row["statuses"]["combined"]
            lines.append("- %s [%s | %s | %s] %s" % (_line(row.get("alias") or row["id"]), c["plan_coverage"]["state"],
                                                     c["implementation"]["state"], c["verification"]["state"],
                                                     _line(row.get("text"))))
        if env.get("evidence"):
            lines += _evidence_lines(env["evidence"])
    elif op == "graph_trace":
        req = env.get("requirement") or {}
        lines.append("Requirement %s (%s): %s" % (_line(req.get("alias") or req.get("id")), req.get("status"),
                                                 _line(req.get("text"))))
        for item in env.get("items") or []:
            e = item.get("edge") or {}
            lines.append("- %s: %s %s%s" % (item["layer"], item["node"]["type"], _line(item["node"]["label"]),
                                            " (%s, %s)" % (e.get("type"), e.get("basis")) if e else ""))
    elif op == "graph_changes":
        if env.get("baseline") != "ok":
            lines.append("Changes unavailable: %s" % _line(env.get("reason")))
        else:
            lines.append("Changes after %s up to %s (%s entries)" % (env.get("from"), env.get("to"), env.get("entries")))
            for item in env.get("items") or []:
                detail = "%s -> %s" % (item.get("from"), item.get("to")) if "from" in item else item.get("state") or ""
                lines.append("- %s: %s %s %s" % (item["category"], item.get("kind"),
                                                 _line(item.get("label") or item.get("id") or ""), _line(detail)))
    if env.get("next_cursor"):
        lines.append("More: pass cursor %s" % env["next_cursor"])
    return "\n".join(lines)
