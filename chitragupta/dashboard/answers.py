"""Cross-ticket answers from the developer's records. No global catalog joins or inferred call chains."""
from collections import defaultdict
import re

from .. import dbflow, dbrefs, endpoint_traces, kbnorm, profile, relevance, store, supersede
from . import api


_QUESTION = set("""
a an and are as at be by can could database databases db did do does for from give have how i in into
involve involved involves is it its me my of on or our please show tell that the their there these this to
use used uses using was we what when where which who why will with work worked works working would you
about explain describe list service services table tables ticket tickets flow flows related
access accesses read reads write writes written get find happens behind
relationship relationships relation relations between connect connected link linked join joined each other relate related
""".split())
_KINDS = {"how_it_works": "How it works", "finding": "Finding", "fix": "Fix",
          "decision": "Decision", "root_cause": "Root cause", "note": "Note"}
_LIMIT = 12


def _words(text):
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    words = re.findall(r"[^\W_]+", text.casefold())
    return {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")) and w != "does" else w
            for w in words}


def _terms(text):
    return _words(text) - _QUESTION


def _line(*parts):
    return " ".join(" ".join(str(s) for s in parts if s).split())


def _rows(tk, field):
    for row in (tk.get(field) or {}).values():
        if (relevance.eligible(row) and row.get("relevance", "core") in ("core", "supporting")
                and not row.get("variant_of")):
            yield row


def _repos(tk):
    return [r.replace("\\", "/").rstrip("/").split("/")[-1] for r in tk.get("repos") or [] if r]


def _topics(records, prof):
    """Rank recurring entry points, breaking ties with the profile's focus and technology names."""
    topics = defaultdict(set)
    for key, tk in records.items():
        names = [("Repository", r) for r in _repos(tk)]
        names += [("System", r.get("system")) for r in _rows(tk, "integrations")]
        names += [("API host", r.get("host_or_service") or r.get("host")) for r in _rows(tk, "apis")]
        names += [("Component", r.get("component")) for r in _flows(tk)]
        names += [("Table", r.get("name")) for r in _rows(tk, "tables")]
        names += [("Handler", r["handler"]) for r in endpoint_traces.visible(tk)]
        for kind, name in names:
            if name and len(name) <= 100 and _terms(name) and name.lower() != "other":
                topics[kind, name].add(key)
    settings = prof["settings"]
    focus = _terms(_line(settings["focus"], *settings["technologies"]))
    ranked = sorted(topics, key=lambda t: (-len(topics[t]), -len(focus & _terms(t[1])), t[0], t[1]))
    return [{"kind": kind, "name": name, "count": len(topics[kind, name])} for kind, name in ranked[:8]]


def _findings(tk):
    for r in _rows(tk, "items"):
        if (supersede.is_current(r) and r.get("kind") in _KINDS and r.get("status") != "hypothesis"
                and r.get("confidence") != "hypothesis" and (r.get("title") or r.get("detail"))):
            yield r


def _recent(records):
    """Give one entry point per ticket, even before it has structured DB evidence."""
    recent = []
    for key, tk in sorted(records.items(), key=lambda pair: (pair[1].get("last") or "", pair[0]), reverse=True):
        items = [r for r in _findings(tk) if r["kind"] in ("how_it_works", "root_cause", "decision")
                 and r.get("phase") != "before"]
        if items:
            r = max(items, key=lambda item: (item.get("date") or "", item.get("time") or ""))
            recent.append(dict(key=key, kind=_KINDS[r["kind"]], text=api._cut(r.get("title") or r["detail"], 160),
                               date=r.get("date") or ""))
        if len(recent) == 4:
            break
    return recent


def _cite(trace, access, check):
    sources = [trace["route_at"], trace["handler_at"]]
    if access:
        sources.extend(access.get("via") or [])
        sources.append(access["at"])
        if access.get("mapping_at"):
            sources.append(access["mapping_at"])
    rev = trace["revision"]
    status = "Saved revision " + rev[:12]
    if rev == "worktree":
        status = check(trace["repo"], sources) if check else "Saved worktree citation"
    return status, trace["repo"] + " · " + " → ".join(s["at"] for s in sources)


def _hidden_tables(tk):
    return {kbnorm.table_key(name) for k, r in (tk.get("tables") or {}).items() if isinstance(r, dict)
            and not dbrefs.eligible(r) for name in (k, r.get("name")) if name}


def _flows(tk):
    hidden = _hidden_tables(tk)
    rows = dbflow.entries(tk, ("core", "supporting"))
    for r in sorted(rows, key=lambda x: (x.get("scenario") or "", x.get("step") or 0)):
        if r.get("confidence") != "hypothesis" and kbnorm.table_key(r["table"]) not in hidden:
            yield r


def _facts(tk):
    """One independently attributable statement at a time, with its own search subject."""
    for trace in endpoint_traces.visible(tk):
        path = _line(trace["method"], trace["host"] + trace["path"])
        name = _line(path, "→", trace["handler"])
        for access in trace["accesses"] or [None]:
            a = access or {}
            yield dict(kind="Endpoint trace", text=name, subject=_line(trace["repo"], name),
                       table=a.get("table"), db=a.get("db"), operation=a.get("operation"), trace=(trace, access))

    for r in _flows(tk):
        step = "step %s" % r["step"] if r.get("step") is not None else ""
        name = " · ".join(x for x in (r.get("scenario"), step, r.get("trigger"), r.get("component")) if x)
        yield dict(kind="DB flow", text=name, subject=_line(r.get("repo"), name), table=r["table"],
                   actor=_line(r.get("repo"), r.get("component")), operation=r.get("operation"),
                   check="Recorded as " + r["confidence"] if r.get("confidence") else "Recorded",
                   cite=_line(*(r.get("evidence") or [])[:2]))

    for r in _findings(tk):
        text = " — ".join(_line(s) for s in (r.get("title"), r.get("detail")) if s)
        state = {"before": "Before the fix", "after": "After the fix"}.get(r.get("phase"))
        if r["kind"] == "fix":
            state = r.get("state") or "Recorded fix"
        yield dict(kind=_KINDS[r["kind"]], text=text, subject=text,
                   check=" · ".join(s for s in (state, r.get("confidence"), r.get("date")) if s),
                   cite=_line(*(r.get("evidence") or [])[:2]))
    for r in _rows(tk, "apis"):
        path = str(r.get("path") or "").split("?")[0]
        text = _line(r.get("method"), r.get("host_or_service") or r.get("host"), path, r.get("purpose"))
        yield dict(kind="API", text=text, subject=text)
    for r in _rows(tk, "integrations"):
        text = _line(r.get("system"), r.get("artifact"), r.get("notes"))
        yield dict(kind="Integration", text=text, subject=text)
    for r in _rows(tk, "tables"):
        if r.get("name"):
            yield dict(kind="Table", text=r.get("purpose") or "", subject=_line(r["name"], r.get("purpose")),
                       table=r["name"], db=r.get("db"))

    # A query can be the only evidence on an older ticket. Never infer a handler or an operation from it.
    hidden = _hidden_tables(tk)
    for r in _rows(tk, "queries"):
        if r.get("sent") is True:
            for table in r.get("tables") or []:
                if isinstance(table, str) and table and kbnorm.table_key(table) not in hidden:
                    yield dict(kind="Sent SQL", text="", subject=_line(r.get("purpose"), table), table=table)


def _relationships(tk, facts, terms, exact):
    """Show the ticket's explicit one-hop links, never turn a join into another service access."""
    hidden = _hidden_tables(tk)
    labels = [r["table"] for r in facts if r.get("table")]
    joins = [(r, "SQL join", q.get("date") or "") for q in _rows(tk, "queries") if dbrefs.eligible(q)
             for r in dbrefs.sql_joins(q)]
    # A cited relationship may be the only mention of the second table. Require an explicit owner.
    recorded = [r for r in (tk.get("table_relations") or {}).values() if dbrefs.eligible(r)]
    for r in recorded + [r for r, _, _ in joins]:
        for side in ("from", "to"):
            owner = dbrefs.clean(r.get(side)).rpartition(".")[0]
            if "." in owner:
                labels.append(owner)
    labels.extend(hidden)  # an excluded schema still makes a short name ambiguous
    names = dbrefs.Tables(labels)
    anchors = {names.table(r["table"]) for r in facts if r.get("table") and r["direct"]} - {""}
    rows = [(r, "Ticket relation", r.get("evidence") or "")
            for r in dbflow.relations(tk, tables=labels)]
    for r, kind, citation in rows + joins:
        ends = [names.end(r[side]) for side in ("from", "to")]
        if any(not column or table not in names.names or table in hidden or table.split(".")[-1] in hidden
               for table, column in ends):
            continue
        text = " → ".join(table + "." + column for table, column in ends)
        if not (exact or anchors.intersection(t for t, _ in ends) or terms <= _words(text)):
            continue
        check = "Observed in sent SQL" if kind == "SQL join" else "Recorded as " + (r.get("kind") or "logical")
        yield dict(kind=kind, text=text, direct=True, check=check, cite=citation, relation=True)


def _evidence(tk, key, terms, question, service):
    title = store.display_title(tk) or tk.get("title_hint") or ""
    header = [key, title, *_repos(tk)]
    matches = any(terms <= _words(s) for s in header)
    facts = list(_facts(tk))
    exact = key.casefold() == question.casefold()
    for row in facts:
        subject = row.pop("subject")
        table = row.get("table") or ""
        row["direct"] = exact or terms <= _words(subject) or terms <= _words(table)
        if service and row.get("operation"):
            # A scenario or trigger may mention several services. A table name alone is insufficient too.
            if row["direct"]:
                matches = True
            row["direct"] = (terms | {"service"}) <= _words(row.get("actor", subject))
    if not matches and not any(r["direct"] for r in facts) and not tk.get("table_relations") and not tk.get("queries"):
        return None
    # A query on a similarly named table in a different schema is no corroboration.
    sent = {r["table"] for r in facts if r["kind"] == "Sent SQL" and "." in r["table"]}
    described = {r["table"] for r in facts if r["kind"] != "Sent SQL" and r.get("table")}
    facts = [r for r in facts if r["kind"] != "Sent SQL" or r["table"] not in described]
    for row in facts:
        if row["kind"] != "Sent SQL" and row.get("table") in sent:
            row["query"] = True
    facts += list(_relationships(tk, facts, terms, exact))
    if not matches and not any(r["direct"] for r in facts):
        return None
    return dict(key=key, title=api._cut(title, 140), last=tk.get("last") or "", facts=facts,
                score=2 * any(r["direct"] and r.get("operation") for r in facts) + int(matches))


def _ranked(items):
    """When results overflow, give other tickets a turn before a single long flow takes all the space."""
    rows = sorted(items, key=lambda r: (not r["direct"], not r["trace"], r["kind"] != "How it works",
                                        -len(r["tickets"])))
    if len(rows) <= _LIMIT:
        return rows
    seen = set()
    first, more = [], []
    for row in rows:
        if seen.issuperset(row["tickets"]):
            more.append(row)
        else:
            first.append(row)
            seen.update(row["tickets"])
    return (first + more)[:_LIMIT]


def _sections(hits, check):
    groups = {k: {} for k in ("How it works", "Database access", "Table relationships", "Other tables on these tickets")}
    for hit in hits:
        for row in hit["facts"]:
            table = row.get("table")
            direct = row["direct"]
            if row.get("relation"):
                group = "Table relationships"
            elif table:
                group = "Database access" if direct and row.get("operation") else "Other tables on these tickets"
            elif direct:
                group = "How it works"
            else:
                continue
            # Keep different hosts, revisions, database qualifiers, operations and citations distinct.
            trace, access = row.get("trace", (None, None))
            text = api._cut(row["text"], 420)
            cite = api._cut(row.get("cite"), 240)
            status = row.get("check") or "Recorded"
            if trace:
                status, cite = _cite(trace, access, None)
            identity = (row.get("db"), table, row.get("operation"), row["kind"], row["text"], status, cite, bool(row.get("query")),
                        trace["revision"] if trace else None,
                        str((trace["route_at"], trace["handler_at"], access)) if trace else None)
            rows = groups[group]
            if identity not in rows:
                rows[identity] = dict(kind=row["kind"], text=text, table=table or "", db=row.get("db") or "",
                                      operation=row.get("operation") or "", check=status, cite=cite,
                                      query=bool(row.get("query")), tickets={}, direct=direct, trace=row.get("trace"))
            item = rows[identity]
            item["tickets"][hit["key"]] = None
    sections = []
    for name, items in groups.items():
        if not items:
            continue
        rows = _ranked(items.values())
        for row in rows:
            trace = row.pop("trace")
            if trace:
                row["check"], citation = _cite(*trace, check)
                row["cite"] = api._cut(citation, 800)
            row["count"] = len(row["tickets"])
            row["tickets"] = list(row["tickets"])[:_LIMIT]
        sections.append(dict(name=name, rows=rows, total=len(items)))
    return sections


def answer(question, cfg, *, check_files=False):
    records = api._ticket_records()
    scope = api.scope_index(cfg, records)
    own = {key: tk for key, tk in records.items() if scope[key]["visible"] and scope[key]["basis"] != "context"}
    prof = profile.load(cfg)
    question = question.strip()[:240]
    result = dict(total=len(own), name=prof["display_name"][:80], question=question,
                  current=sum(scope[k]["current"] for k in own), sections=[], sources=[], matched=0)
    terms = _terms(question)
    if not terms:
        result.update(topics=_topics(own, prof), message="Enter a service, repository, endpoint, table or ticket key.")
        if not question:
            result["recent"] = _recent(own)
        return result
    service = "service" in _words(question)
    hits = [hit for k, tk in own.items() if (hit := _evidence(tk, k, terms, question, service))]
    hits.sort(key=lambda hit: (hit["score"], hit["last"], hit["key"]), reverse=True)
    if not hits:
        result.update(topics=_topics(own, prof), message="No matching ticket evidence. Try a shorter name or a ticket key.")
        return result
    check = endpoint_traces.worktree_checker(cfg) if check_files else None
    sections = _sections(hits, check)
    operations = defaultdict(set)
    changed = False
    for section in sections:
        if section["name"] == "Database access":
            for row in section["rows"]:
                operations[row["operation"].upper()].add(_line(row["db"], row["table"]))
                changed |= row["check"] == "Source changed"
    message = ("Recorded database access · " + " · ".join(op + " " + ", ".join(sorted(names))
                                                         for op, names in operations.items()) if operations else
               "No matching route or flow step establishes table access for this subject.")
    if changed:
        message += " Some cited files changed. Recheck those paths before using the recorded operations."
    sources = [dict(key=h["key"], title=h["title"], last=h["last"], basis=scope[h["key"]]["basis"])
               for h in hits[:_LIMIT]]
    result.update(message=message, sections=sections, matched=len(hits), sources=sources)
    return result
