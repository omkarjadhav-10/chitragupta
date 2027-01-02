"""Dashboard-only Evidence Graph projections. Share the graph readers, visibility and publication bounds."""
import datetime as dt
import json

from . import common, graphviews as gv, graphstore, graphquery, profile

cv = gv.cv
VIEWS = {"gaps": {"requirement", "workflow"}, "explain": {"requirement", "workflow", "node"},
         "overview": {"queue"}, "review": set(), "catalog": set(), "investigate": {"kind", "query", "scope"}, "suggestions": {"workflow", "proposal"},
         "impact": {"node", "history"},
         "history": {"window", "start", "end", "workflow", "requirement"},
         "find": {"query", "filter"}, "subgraph": {"requirement", "basis", "history", "workflow", "node"}}
EXTRA = {"query", "filter", "node", "queue", "window", "start", "end", "kind", "proposal", "scope"}


def read(args):
    view = args["view"]
    if set(args) - {"ticket", "view", "privacy", "cursor"} - VIEWS[view]:
        raise ValueError("invalid arguments for " + view)
    if not isinstance(args.get("query", ""), str) or len(args.get("query", "")) > 120:
        raise ValueError("invalid search")
    if args.get("filter", "all") not in ("all", "critical", "excluded", "open"):
        raise ValueError("invalid requirement filter")
    if "node" in args and not gv.graphmodel.ID.fullmatch(str(args["node"])):
        raise ValueError("invalid node")
    if view == "impact" and not args.get("node"):
        raise ValueError("choose a source")
    if view in ("explain", "subgraph") and not args.get("requirement"):
        raise ValueError("choose a requirement")
    cfg = common.load_config()
    if cv._size(args) > cv.INPUT_BYTES:
        raise ValueError("query too large")
    if view == "overview":
        if args.get("ticket") or args.get("queue", "all") not in ("all", "failure", "changed", "implementation", "unknown", "verified", "recent", "stale"):
            raise ValueError("invalid attention queue")
        gv._validate(dict({k: v for k, v in args.items() if k not in EXTRA}, view="summary", ticket="QUEUE-1"))
        return overview(args, cfg)
    gv._validate(dict({k: v for k, v in args.items() if k not in EXTRA}, view="summary"))
    key, privacy = args["ticket"], cv._privacy(args, cfg)
    with gv._reading(key, cfg) as scope:
        graph = gv._published(scope)
        if scope["state"] == "ok":
            reader = scope["read"]
            if args.get("workflow") and args["workflow"] not in scope["workflows"]:
                raise PermissionError("Task outside the current scope")
            if view == "catalog":
                scope["catalog"] = _catalog(key, cfg, privacy)
                scope["bound"] = cv.model.digest([scope.get("bound"), scope["catalog"]])
            offset = gv._offset(view, args, scope, graph)
            scope["cfg"] = cfg
            handlers = {"catalog": catalog, "impact": impact, "investigate": investigate, "suggestions": suggestions,
                        "history": history, "review": review, "explain": explain, "gaps": gaps,
                        "find": find, "subgraph": subgraph}
            extra, items, total = handlers[view](reader, args, scope, graph, offset, privacy)
    if view == "impact" and scope["state"] == "ok":
        extra["related"], extra["limited"] = _related(extra.pop("_identity"), key, cfg)
    out = cv._envelope("graph_" + view, cfg, privacy)
    if scope.get("generation") != out["profile_generation"]:
        raise PermissionError("Profile changed during read")
    out.update(ticket=key, graph=gv._checked(graph, scope, key, cfg))
    if scope["state"] == "ok":
        out.update(extra)
        gv._paged(out, view, args, scope, graph, items, total, offset)
    return cv._finish(out)


def _page(items, offset, **extra):
    return extra, items[offset:offset + gv.PAGE_SIZE], len(items)


def _selected(reader, args):
    return gv.resolve_requirement(args["ticket"], args["requirement"], args.get("workflow"),
                                  {"nodes": reader.requirements()})


def gaps(reader, args, scope, graph, offset, privacy):
    rid = _selected(reader, args) if args.get("requirement") else None
    reqs = sorted(gv._requirements(reader.core()), key=gv._ordinal)
    items = [i for r in reqs if not rid or r["id"] == rid
             for i in (gv._issues(r, args["workflow"]) if args.get("workflow") else r["issues"])]
    return _page(sorted(items, key=lambda i: i["rank"]), offset)


def find(reader, args, scope, graph, offset, privacy):
    term, mode = args.get("query", "").casefold().strip(), args.get("filter", "all")
    reqs = sorted(gv._requirements(reader.core()), key=gv._ordinal)
    reqs = [r for r in reqs if mode == "all" or (mode == "critical" and gv._critical(r))
            or (mode == "excluded" and r["excluded"]) or (mode == "open" and r["issues"])]
    if term:
        revisions = reader.nodes([r["node"]["attrs"]["revision"] for r in reqs]) if not privacy else {}

        def matches(r):
            a = r["node"]["attrs"]
            text = revisions.get(a["revision"], {}).get("attrs", {}).get("text")
            return term in ("R%s %s %s" % (a.get("ordinal"), a.get("alias") or "", gv._text(text, privacy, gv.TEXT))).casefold()
        reqs = [r for r in reqs if matches(r)]
    window = reqs[offset:offset + gv.PAGE_SIZE]
    near, out = reader.around(window)
    return {}, [gv._row(r, near, out, privacy) for r in window], len(reqs)


def explain(reader, args, scope, graph, offset, privacy):
    rid = _selected(reader, args)
    req = next(r for r in gv._requirements(reader.core()) if r["id"] == rid)
    near, out = reader.around([req])
    row = gv._row(req, near, out, privacy)
    current = req["revision"].get("id")
    refs = reader.out_edges([current], gv.LINKS).get(current, [])
    refs = [e for e in refs if (not args.get("workflow") or e["workflow"] == args["workflow"])
            and (not args.get("node") or e["dst"] == args["node"])]
    page = refs[offset:offset + gv.PAGE_SIZE]
    edges = reader.edges([e["id"] for e in page])
    nodes = reader.nodes([e["dst"] for e in page])
    items = []
    for ref in page:
        edge, node = edges[ref["id"]], nodes[ref["dst"]]
        items.append({"workflow": ref["workflow"], "edge": gv._edge(edge), "node": gv._node(node, privacy),
                      "at": gv._text(node.get("observed_at"), False, 40)})
    return {"row": row, "revision": current}, items, len(refs)


def _stub(node, privacy):
    return {"id": node["id"], "type": node["type"], "lifecycle": node["lifecycle"],
            "repository": gv._repository(node["location"], 0) if node.get("location") and not privacy else "",
            "label": gv._label(node, privacy), "at": gv._text(node.get("observed_at"), False, 40)}


def _links(reader, refs, privacy):
    nodes = reader.nodes([i for e in refs for i in (e["src"], e["dst"])])
    edges = reader.edges([e["id"] for e in refs])
    items = []
    for ref in refs:
        e = edges[ref["id"]]
        edge = gv._edge(e)
        edge.update(src=e["src"], dst=e["dst"], workflow=e["workflow"])
        destination = nodes[e["dst"]]
        review = gv._review_item({"node": gv._node(destination, privacy), "edge": edge})
        items.append({"source": _stub(nodes[e["src"]], privacy), "target": _stub(destination, privacy),
                      "edge": edge, "review": review})
    return items


def _walk(reader, roots, args, reverse=False):
    """Bound a breadth-first neighborhood. Keep edges even if a destination is already scheduled."""
    from collections import deque
    queue = deque((i, 0) for i in roots)
    seen, links, pending = set(roots), {}, []
    history, basis = args.get("history"), args.get("basis")
    direction = "src" if reverse else "dst"
    while queue:
        node, depth = queue.popleft()
        kind = reader.slim([node])[node]["type"]
        if not reverse and kind not in gv.WALK:
            continue
        for e in reader.adjacent(node, reverse):
            other = e[direction]
            dest = reader.slim([other])[other]
            if not history and (dest["lifecycle"] in gv.OLD or e["lifecycle"] in gv.OLD):
                continue
            if e["type"] not in gv.WALK.get(dest["type"] if reverse else kind, ()):
                continue
            if not reverse and dest["type"] not in gv.LAYER_OF:
                continue
            if basis and e["type"] in gv.LINKS and e["basis"] != basis:
                continue
            if args.get("workflow") and e["workflow"] and args["workflow"] != e["workflow"]:
                continue
            if depth >= 6 or len(links) >= 500 or (other not in seen and len(seen) >= 250):
                pending.append(node)
                break
            links[e["id"]] = e
            if other not in seen:
                seen.add(other)
                queue.append((other, depth + 1))
    return list(links.values()), pending


def subgraph(reader, args, scope, graph, offset, privacy):
    rid = _selected(reader, args)
    current = reader.requirements()[rid]["attrs"]["revision"]
    root = reader.nodes([current]).get(current)
    if not root:
        raise ValueError("No visible revision")
    roots = [current]
    if args.get("history"):
        roots += sorted(r["id"] for r in reader.revisions(rid) if r["id"] != current)
    edges, pending = _walk(reader, roots[:gv.CAP], args)
    if args.get("node"):
        node = args["node"]
        if node not in pending:
            raise ValueError("No pending expansion for this node")
        kind = reader.slim([node])[node]["type"]
        edges = [e for e in reader.adjacent(node) if e["type"] in gv.WALK.get(kind, ())
                 and (args.get("history") or (e["lifecycle"] not in gv.OLD
                      and reader.slim([e["dst"]])[e["dst"]]["lifecycle"] not in gv.OLD))
                 and (not args.get("workflow") or not e["workflow"] or args["workflow"] == e["workflow"])
                 and (not args.get("basis") or e["type"] not in gv.LINKS or args["basis"] == e["basis"])]
        pending = []
    return {"root": _stub(root, privacy), "pending": pending, "omitted_revisions": max(0, len(roots) - gv.CAP)}, \
        _links(reader, edges[offset:offset + gv.PAGE_SIZE], privacy), len(edges)


def _batch(con, keys, cfg, generation, visible, policy):
    """Three indexed reads per ticket batch. No histories, input signatures or per-ticket summaries."""
    placeholders = ",".join("?" for _ in keys)
    rows = {}
    for key, built, coverage in con.execute(
            "SELECT ticket,built_at,coverage FROM sources WHERE profile_generation=? AND ticket IN (" + placeholders + ")",
            [generation, *keys]):
        rows[key] = {"built": built, "source": {"coverage": json.loads(coverage or "{}")}, "nodes": {}, "statuses": []}
    for key, rid, wid, detail in con.execute(
            "SELECT ticket,requirement,workflow,detail FROM requirements WHERE workflow<>'' AND ticket IN (" + placeholders + ")", keys):
        if key in rows:
            rows[key]["statuses"].append({"requirement": rid, "workflow": wid, "detail": json.loads(detail)})
    for data in rows.values():
        gv._authorized(data, cfg, {s["workflow"] for s in data["statuses"]}, {}, set(), visible, policy)
        data.pop("records")
        data["statuses"] = [s for s in data["statuses"] if s["workflow"] in data["workflows"]]
    for key, rid, attrs, wid, repo, place in con.execute(
            "SELECT ticket,id,attrs,workflow,repo_id,location FROM nodes WHERE type='requirement' AND ticket IN (" +
            placeholders + ")", keys):
        if key not in rows or not graphquery.row_visible(wid, repo, place, rows[key]):
            continue
        a = json.loads(attrs)
        if graphquery.scope_requirement(a, rows[key]["workflows"]):
            rows[key]["nodes"][rid] = {"type": "requirement", "attrs": a}
    return rows


def overview(args, cfg):
    from .dashboard import api
    privacy = cv._privacy(args, cfg)
    out = cv._envelope("graph_overview", cfg, privacy)
    generation = out["profile_generation"]
    tickets = api.focus_tickets(cfg)
    con = graphstore.open_read()
    rows = {}
    if con is not None:
        con.execute("BEGIN")
        try:
            if graphstore.meta(con).get("profile_generation") == generation:
                # Build the personal projection once per request, never once for each ticket.
                visible = cv.visibility(cfg)
                policy = profile.Policy(cfg)
                for n in range(0, len(tickets), 100):
                    rows.update(_batch(con, [t["key"] for t in tickets[n:n+100]], cfg, generation, visible, policy))
        finally:
            con.rollback()
    # Status reasons recur throughout the queue. Share redaction work only within this read.
    items, seen = [], {}
    for ticket in tickets:
        key = ticket["key"]
        data = rows.get(key)
        reqs = sorted(gv._requirements(data, seen), key=gv._ordinal) if data else []
        live = [r for r in reqs if not r["removed"] and not r["excluded"]]
        issues = sorted((i for r in live for i in r["issues"]), key=lambda i: i["rank"])
        src = ((data or {}).get("source", {}).get("coverage", {}).get("requirements") or {}).get("state")
        kind = "verified" if live and src == "current" else "unknown"
        action = "Verified in recorded scope" if kind == "verified" else "Check source and requirements"
        coverage = data["source"]["coverage"] if data else {}
        queue = args.get("queue", "all")
        # A higher priority problem must not mask another problem in a filtered queue.
        if queue in ("failure", "changed", "implementation"):
            issues = [i for i in issues if i["kind"] == queue]
        if issues:
            kind, action = issues[0]["kind"], issues[0]["action"]
        if queue == "recent":
            passed = {(r["id"], s["workflow"]) for r in live for s in r["rows"]
                      if not s["detail"].get("excluded")
                      and r["combined"]["verification"]["state"] == gv._BEST["verification"]
                      and s["detail"]["verification"]["state"] == gv._BEST["verification"]}
            match = next(((rid, at) for rid, wid, at in coverage.get("verified_at") or []
                          if (rid, wid) in passed and common.parse_ts(at)
                          and dt.timedelta() <= common.now() - common.parse_ts(at) <= dt.timedelta(days=7)), None)
            if not match:
                continue
            items.append({"ticket": key, "kind": queue, "rank": 0, "action": "Verified in recorded scope",
                          "requirement": match[0], "built_at": match[1], "count": 0})
            continue
        if queue == "stale":
            warnings = [g for g in coverage.get("gaps") or [] if g.get("workflow") in data["workflows"]]
            older = next((i for i in issues if i["kind"] == "historical"), None)
            if not warnings and not older:
                continue
            kind, action = queue, "Newer head recorded" if warnings else older["action"]
            issues = [older] if older else []
        if queue not in ("all", kind):
            continue
        items.append({"ticket": key, "kind": kind, "action": action, "built_at": data and data["built"],
                      "count": len({i["requirement"] for i in issues}), "rank": issues[0]["rank"] if issues else
                      20 if kind == "unknown" else 30, "requirement": issues[0]["requirement"] if issues else None})
    items.sort(key=lambda i: i["rank"])
    graph = {"snapshot": 0, "content": cv.model.digest(items)}
    scope = {"generation": generation, "bound": None}
    offset = gv._offset("overview", args, scope, graph)
    out.update(unavailable=sum(1 for t in tickets if t["key"] not in rows), freshness="unchecked")
    return cv._finish(gv._paged(out, "overview", args, scope, graph, items[offset:offset+gv.PAGE_SIZE],
                                len(items), offset))


def review(reader, args, scope, graph, offset, privacy):
    reqs = sorted(gv._requirements(reader.core()), key=gv._ordinal)
    live = [r for r in reqs if not r["removed"] and not r["excluded"]]
    counts = {dim: sum(r["combined"][dim]["state"] == gv._BEST[dim] for r in live) for dim in gv.DIMENSIONS}
    source = gv._requirement_source(args["ticket"], scope["source"]["coverage"], privacy, graph)
    items = []
    for r in live:
        for issue in r["issues"]:
            row = next((s for s in r["rows"] if s["workflow"] == issue["workflow"]), None)
            repo = gv._repository(row.get("location"), 0) if row and not privacy else ""
            items.append({"text": " · ".join(filter(None, (issue["action"], repo, issue["reason"]))),
                          "requirement": r["id"], "workflow": issue["workflow"]})
    warnings = (scope["source"]["coverage"].get("gaps") or [])
    for warning in warnings:
        if warning.get("workflow") in scope["workflows"]:
            items.append({"text": "Newer head observed. Check the recorded verification context."})
    for pr in sorted(reader.pull_requests(), key=lambda n: n["id"]):
        a = pr["attrs"]
        if not a.get("shared"):
            items.append({"text": "PR #%s · %s · CI %s" % (a.get("number"), gv._text(a.get("state"), False, 40),
                          gv._text((a.get("ci") or {}).get("state") or "unknown", False, 40))})
    releases = reader.browse(("release_evidence",))
    # Page delivery facts alongside concerns, hydrating only those on the requested page.
    start, end = max(0, offset - len(items)), max(0, offset + gv.PAGE_SIZE - len(items))
    ids = [nid for nid, _ in releases[start:end]]
    facts = reader.nodes(ids)
    page = items[offset:offset + gv.PAGE_SIZE]
    for nid in ids:
        fact = facts[nid]
        attrs = fact["attrs"]
        detail = [gv._text(str(attrs[k]), privacy, 80) for k in ("fact", "environment", "state") if attrs.get(k)]
        if fact["lifecycle"] in gv.OLD:
            detail.append("earlier revision")
        if attrs.get("freshness") == "stale":
            detail.append("stale")
        page.append({"text": "Release · " + " · ".join(detail)})
    extra = dict(eligible=len(live), skipped=len(reqs)-len(live), counts=counts,
                 source=source["reason"] or source["state"], source_gaps=source["gaps"] if not privacy else [])
    return extra, page, len(items) + len(releases)


def _interval(args, journal, scope, rid):
    mode = args.get("window", "latest")
    generation = scope["generation"]
    wid = args.get("workflow")
    if mode == "checkpoint":
        return gv._since_mark(journal, scope["records"].get(wid, {}).get("graph_checkpoint"), generation)
    if mode in ("verified", "wording"):
        if not rid or (mode == "verified" and not wid):
            return None, "Choose a requirement and its task first"
        for e in reversed(journal):
            delta = e.get("delta") or {}
            if e["profile_generation"] != generation or e.get("baseline") or delta.get("more") or delta.get("coarse"):
                break
            if mode == "verified" and any(s.get("workflow") == wid and s.get("requirement") == rid
                    and s.get("dimension") == "verification" and s.get("to") == gv._BEST["verification"]
                    for s in delta.get("status") or []):
                return gv._window(journal, e["seq"], generation)
            if mode == "wording" and rid in (delta.get("requirements") or {}).get("modified", []):
                before = e.get("prev") or 0
                if before and before < journal[0]["seq"]:
                    return None, "Wording baseline dropped by retention"
                return gv._window(journal, before, generation)
        return None, "No matching transition in continuous retained history"
    if mode in ("yesterday", "range"):
        cfg = scope["cfg"]
        today = dt.date.fromisoformat(profile.today(cfg))
        start = str(today-dt.timedelta(days=1)) if mode == "yesterday" else args.get("start", "")
        end = str(today) if mode == "yesterday" else args.get("end", "")
        lo, hi = profile.day_bounds(start, cfg)[0], profile.day_bounds(end, cfg)[1]
        if lo >= hi:
            raise ValueError("Invalid date range")
        times = [common.parse_ts(e["at"]) for e in journal]
        if any(t is None for t in times):
            return None, "Missing publication time"
        start_at = next((idx for idx, t in enumerate(times) if t >= lo), len(times))
        if start_at == 0 and journal[0]["seq"] != 1:
            return None, "Requested dates predate retained history"
        before = journal[start_at-1]["seq"] if start_at else 0
        entries, reason = gv._window(journal, before, generation)
        return ([e for e in entries if lo <= common.parse_ts(e["at"]) < hi], None) if not reason else (None, reason)
    if mode != "latest":
        raise ValueError("Invalid history window")
    since, why = gv._since(journal, None)
    return (None, why) if why else gv._window(journal, since, generation)


def history(reader, args, scope, graph, offset, privacy):
    key = args["ticket"]
    rid = _selected(reader, args) if args.get("requirement") else None
    data = gv._published_history(key, graph)
    if not data:
        return _page([], offset, reason="No continuous history is available")
    entries, reason = _interval(args, data["journal"], scope, rid)
    if reason:
        return _page([], offset, reason=reason)
    items = []
    for entry in reversed(entries):
        reqs, evidence, status, source, more, coarse = gv._fold([entry])
        if more or coarse:
            return _page([], offset, reason="Incomplete journal entry. Changes unavailable.")
        ids = [*reqs, *evidence, *(k[0] for k in status)]
        known = reader.slim(ids)
        for i in gv._changed((reqs, evidence, status, source), scope, known, reader.hidden(ids)):
            if args.get("workflow") and i.get("workflow") and i["workflow"] != args["workflow"]:
                continue
            if i["category"] == "status" and i["id"] not in known:
                continue
            if i["category"] == "gaps" and i["id"] not in known:
                continue
            items.append(dict(i, at=entry["at"]))
    page = items[offset:offset+gv.PAGE_SIZE]
    nodes = reader.nodes([i["id"] for i in page if i["id"]])
    for i in page:
        n = nodes.get(i["id"])
        if n:
            i["label"] = n["attrs"].get("alias") if n["type"] == "requirement" else gv._label(n, privacy)
        if i["category"] == "requirements" and i["kind"] == "modified":
            occurrences = gv._occurrences(key, i["id"], i["seq"])[-2:]
            versions = reader.nodes([o["revision"] for o in occurrences])
            if len(occurrences) == len(versions) == 2:
                i["wording"] = [gv._text(versions[o["revision"]]["attrs"].get("text"), privacy) for o in occurrences]
    return {"reason": None}, page, len(items)


_KINDS = ("code_change", "commit", "test_run", "pull_request", "release_evidence", "observation")
_PR_ATTRS = ("target", "source", "carries", "of")
_SAFE_ATTRS = ("short", "status", "state", "number", "shared")   # all that privacy mode keeps of an item


def _recorded(reader):
    """Every recorded item of the ticket, counted as `gv._inventory` counts them: one node per commit, and a recorded
    command that runs no test runner is not a test run. → ({kind: nodes}, {test run id: label}, commands left out)."""
    held = reader.inventory()["nodes"].values()
    rows = {kind: [n for n in held if n["type"] == kind] for kind in ("code_change", "commit", "test_run")}
    rows["commit"] = gv._distinct_commits(rows["commit"])
    labels, runs = {}, []
    for node in rows["test_run"]:
        labels[node["id"]], is_test = gv._test_run_label(node)
        if is_test:
            runs.append(node)
    left_out, rows["test_run"] = len(rows["test_run"]) - len(runs), runs
    rows["pull_request"] = reader.pull_requests()
    ids = [i for i, _ in reader.browse(("release_evidence", "observation"))]
    for node in reader.nodes(ids).values():
        rows.setdefault(node["type"], []).append(node)
    return {kind: rows.get(kind) or [] for kind in _KINDS}, labels, left_out


def _newest(node):
    """Newest first by the moment itself: recorded times mix offsets. Undated last, then by id."""
    try:
        at = common.parse_ts(node.get("observed_at"))
    except (OSError, OverflowError):   # a date Windows can't show in local time, such as one before 1970
        at = None
    return at is None, -at.timestamp() if at else 0, node["id"]


def _evidence_item(node, labels, privacy):
    """A `_stub` with what tells one record from another. Privacy mode keeps ids, kinds, states, numbers, short shas
    and times, as the summary's inventory does."""
    item, kind, a = _stub(node, privacy), node["type"], node["attrs"]
    attrs = gv._key_attrs(node)
    if kind == "pull_request":
        attrs.update({k: gv._text(a.get(k), False, 120) if isinstance(a.get(k), str) else a.get(k) for k in _PR_ATTRS})
    if kind == "test_run":
        item["label"] = labels[node["id"]]
        item["counts"] = gv._counts_text(a.get("counts"))
    if privacy:
        attrs = {k: v for k, v in attrs.items() if k in _SAFE_ATTRS}
        if kind in ("code_change", "test_run", "observation"):
            item["label"] = gv.HIDDEN
    elif not item["repository"] and node.get("repo_id") and not node["repo_id"].startswith("path:"):
        item["repository"] = gv._repository(node["repo_id"].split(":", 1)[-1], 0)
    item["attrs"] = {k: v for k, v in attrs.items() if v not in (None, "")}
    return item


def _matches(item, query):
    """Searches only what the item shows, so privacy mode can't confirm hidden text."""
    a = item["attrs"]
    number = a.get("number")
    text = [item["label"], item["repository"], a.get("short"), a.get("path"), a.get("source"), a.get("target"),
            "#%s" % number if number is not None else ""]
    return any(query in str(t or "").casefold() for t in text)


def investigate(reader, args, scope, graph, offset, privacy):
    kind, which = args.get("kind", "all"), args.get("scope", "all")
    if kind not in (*_KINDS, "all"):
        raise ValueError("Unknown evidence kind")
    if which not in ("all", "own", "shared"):
        raise ValueError("Unknown evidence scope")
    rows, labels, not_tests = _recorded(reader)
    shared = [n for n in rows["pull_request"] if n["attrs"].get("shared")]
    totals = {k: len(v) for k, v in rows.items()}
    totals["pull_request"] -= len(shared)
    if which == "shared":
        rows = {"pull_request": shared}
    elif which == "own":
        rows["pull_request"] = [n for n in rows["pull_request"] if not n["attrs"].get("shared")]
    found = sorted((n for k, v in rows.items() if kind in ("all", k) for n in v), key=_newest)
    query = args.get("query", "").strip().casefold()
    if query:
        full = reader.nodes([n["id"] for n in found])
        items = [i for i in (_evidence_item(full[n["id"]], labels, privacy) for n in found) if _matches(i, query)]
        page, total = items[offset:offset + gv.PAGE_SIZE], len(items)
    else:
        window = found[offset:offset + gv.PAGE_SIZE]
        full = reader.nodes([n["id"] for n in window])
        page, total = [_evidence_item(full[n["id"]], labels, privacy) for n in window], len(found)
    return {"totals": dict(totals, shared=len(shared)), "not_tests": not_tests}, page, total


def _identity(node):
    from .graphbuild import _full_sha
    repo, a = node.get("repo_id"), node["attrs"]
    if not repo or repo.startswith(("name:", "path:")) or a.get("identity_basis") in ("ambiguous", "folder-name"):
        return None
    if node["type"] == "commit" and a.get("sha_basis") == "full" and _full_sha(a.get("sha")):
        return repo, "commit", a["sha"]
    if node["type"] == "code_change" and a.get("path"):
        path = a["path"].replace("\\", "/")
        if all(p not in ("", ".", "..") for p in path.split("/")) and ":" not in path and len(path) < 300:
            return repo, "code_change", path
    return None


def _related(identity, key, cfg):
    """A single hop by canonical repository plus exact path or full SHA. Reauthorize every result."""
    if not identity:
        return [], False
    from .dashboard import api
    repo, kind, value = identity
    con = graphstore.open_read()
    if con is None:
        return [], True
    visible = api.scope_index(cfg)
    candidates = []
    for ticket, node, attrs in con.execute(
            "SELECT ticket,id,attrs FROM nodes WHERE type=? AND repo_id=? AND ticket<>? ORDER BY ticket,id",
            (kind, repo, key)):
        if not visible.get(ticket, {}).get("visible"):
            continue
        if _identity({"type": kind, "attrs": json.loads(attrs), "repo_id": repo}) == identity:
            candidates.append((ticket, node))
        if len(candidates) >= 51:
            break
    results = {}
    for ticket, nid in candidates[:50]:
        if ticket in results:
            continue
        with gv._reading(ticket, cfg) as scope:
            if scope["state"] == "ok":
                node = scope["read"].nodes([nid]).get(nid)
                if node and _identity(node) == identity:
                    results[ticket] = {"ticket": ticket, "node": nid, "basis": "Same repository and " +
                                       ("full commit" if kind == "commit" else "exact path")}
    return list(results.values()), len(candidates) > 50


def impact(reader, args, scope, graph, offset, privacy):
    nid = args["node"]
    node = reader.nodes([nid]).get(nid)
    if not node or node["type"] not in gv.LAYER_OF:
        raise ValueError("Source unavailable in this ticket")
    edges, pending = _walk(reader, [nid], args, reverse=True)
    revisions = reader.nodes(sorted({e["src"] for e in edges if e["src"].startswith("gv_")}))
    reqs = reader.requirements()
    found = []
    for rev in revisions.values():
        rid = rev["attrs"].get("requirement")
        if rid not in reqs:
            continue
        a = reqs[rid]["attrs"]
        found.append({"id": rid, "label": a["alias"], "historical": rev["id"] != a["revision"]})
    checks = reader.out_edges(revisions, ("COVERED_BY_TEST", "SUPPORTED_BY"))
    tests = sorted({e["dst"] for links in checks.values() for e in links
                    if args.get("history") or e["lifecycle"] not in gv.OLD})
    return {"root": _stub(node, privacy), "requirements": found[:gv.CAP],
            "checks": [_stub(n, privacy) for n in reader.nodes(tests[:20]).values()],
            "pending": bool(pending or len(found) > gv.CAP or len(tests) > 20),
            "_identity": None if privacy else _identity(node)}, _links(
                reader, edges[offset:offset+gv.PAGE_SIZE], privacy), len(edges)


def suggestions(reader, args, scope, graph, offset, privacy):
    from . import companionevidence as evidence, graphsuggestions
    if privacy:
        return _page([], offset, reason="Source details are hidden in privacy mode")
    items = []
    for wid in sorted(scope["workflows"]):
        if args.get("workflow") and wid != args["workflow"]:
            continue
        rec = scope["records"][wid]
        if rec["binding"]["ticket"] != args["ticket"]:
            continue
        _, rows = evidence.current_sources(rec)
        items.extend(item for item, _ in graphsuggestions.candidates(rec, rows)
                     if not args.get("proposal") or args["proposal"] == item["proposal"])
    return _page(items, offset)


def _catalog(key, cfg, privacy):
    """Use object identity from the authorized database projection. Never equate names across connections."""
    if privacy:
        return []
    from . import dbaccess, dbflows, dbmodel
    ctx = dbaccess.AccessContext(cfg)
    visible = dbflows.Visible(ctx, cfg=cfg)
    if not visible.ticket_ok(key):
        raise PermissionError("Ticket is no longer visible")
    items = []
    related = {}
    for eid, edge in sorted(visible.edges.items()):
        if key not in (edge.get("context") or {}).get("tickets", []):
            continue
        if key not in visible.tickets(edge):
            continue
        endpoints = [edge["source"], edge["target"]]
        if any(visible.nodes[n]["kind"] in dbmodel.MEMBER_KINDS for n in endpoints):
            continue
        for obj in endpoints:
            if visible.nodes[obj]["kind"] not in dbmodel.DB_KINDS:
                continue
            conn, env = visible.conn_of(obj), visible.env_of(obj)
            if not env or not dbaccess.resolve_connection(ctx, conn, env)[0]:
                continue
            if obj not in related:
                related[obj] = sorted({t for i in visible.adj.get(obj, [])
                                       for t in visible.tickets(visible.edges[i]) if t != key})
            other = edge["target"] if edge["source"] == obj else edge["source"]
            items.append({"object": gv._text(visible.label(obj), False, 180), "environment": gv._text(env, False, 40),
                          "neighbor": gv._text(visible.label(other), False, 180),
                          "kind": gv._text(edge.get("kind"), False, 60),
                          "basis": dbflows._basis(visible, edge), "tickets": related[obj][:10],
                          "more": len(related[obj]) > 10})
    now = dbaccess.AccessContext(cfg)
    if (ctx.profile_generation, ctx.policy_generation, ctx.quarantine) != (
            now.profile_generation, now.policy_generation, now.quarantine):
        raise PermissionError("Database visibility changed during read")
    return items


def catalog(reader, args, scope, graph, offset, privacy):
    return _page(scope["catalog"], offset)
