"""Build a service overview from scoped answer facts. Never stitch steps across tickets."""
from collections import defaultdict
import re

from .. import dbrefs
from .api import _cut


def tokens(text):
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text or "")
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")) and w != "does" else w
            for w in re.findall(r"[^\W_]+", text.casefold())]


def _owners(text):
    """Words preceding Service in a class or slug. A method name is not an owner."""
    for token in re.findall(r"[\w-]+", text or ""):
        parts = tokens(token)
        if "service" in parts[1:]:
            yield tuple(parts[:parts.index("service", 1)])


def subject(question, terms, components):
    """Resolve the optional project prefix only from a recorded service slug and its short class."""
    words = tokens(question)
    if "service" not in words:
        return None, terms
    name = tuple(t for t in words[:words.index("service")] if t in terms)
    if not name:
        return None, terms
    # A fully named method or a narrower query must retain the extra search terms.
    if len(name) > 1 and set(name) == terms:
        components = list(components)
        owners = {o for component in components for o in _owners(component)}
        slugs = {o for component in components for slug in re.findall(r"[\w-]+-service\b", component, re.I)
                 for o in _owners(slug)}
        short = name[1:]
        if short in owners and {o for o in slugs if o[1:] == short} == {name}:
            name = short
    return name, set(name) | (terms & set(words[words.index("service") + 1:]))


def matches(name, component):
    return any(o[-len(name):] == name for o in _owners(component))


_UNCERTAIN = re.compile(r"\b(?:hypothes\w*|speculat\w*|unverified|unconfirmed|unintended|"
                        r"disproved|incorrect|possibly|might|test(?:s|ing)? whether|no evidence|"
                        r"not (?:a )?(?:valid|verified|confirmed|related|linked))\b", re.I)
_BEFORE = re.compile(r"\b(?:before (?:the )?fix|pre[- ]fix|bug repro|old (?:path|preview)|"
                     r"previously|obsolete|superseded|appears? twice|duplicate (?:row|upload|file)s?)\b", re.I)


def uncertain(text):
    return bool(_UNCERTAIN.search(text or ""))


def historical(row):
    return (row.get("phase") == "before" or row.get("kind") in ("root_cause", "fix")
            or any(_BEFORE.search(str(row.get(field) or "")) for field in ("scenario", "trigger", "title")))


def select(facts):
    """Keep a few explanations per ticket. A diagnostic log or a test run isn't a responsibility."""
    descriptions, past, keep = [], [], []
    for row in facts:
        if row.get("table") or row.get("trace"):
            keep.append(row)
        elif row["direct"]:
            if row.get("history"):
                past.append(row)
            elif row["kind"] == "How it works" and not uncertain(row["text"]):
                descriptions.append(row)

    def rank(row):
        return (row.get("named", False), row.get("confidence") == "confirmed", bool(row.get("cite")),
                row.get("date", ""))

    for group in (descriptions, past):
        keep.extend(sorted(group, key=rank, reverse=True)[:2])
    return keep


def _activity(row):
    flow = row.get("flow", {})
    # Prefer the scenario over a method such as getUploadedDocuments.
    for text in (flow.get("scenario"), flow.get("component"), row["text"]):
        words = tokens(text)
        for label, verbs in (("Preview", ("preview",)), ("Download", ("download",)),
                             ("Synchronization", ("sync", "synchronize", "replicate")), ("Upload", ("upload",)),
                             ("Lookup", ("fetch", "get", "list", "lookup", "read", "load")),
                             ("Create", ("create", "submit")), ("Update", ("update", "save")),
                             ("Delete", ("delete", "remove"))):
            if any(v in words for v in verbs):
                return label
    return "Other"


def _route(value):
    return _cut(str(value or "").split("?", 1)[0], 155)


def build(hits, name):
    """One path per recorded scenario or endpoint, including a separate reference for every step."""
    paths, tables = {}, {}
    for hit in hits:
        for row in hit["facts"]:
            if not (row["direct"] and row.get("operation") and row.get("table")) or row.get("history"):
                continue
            flow = row.get("flow") or {}
            trace, access = row.get("trace", (None, None))
            status = row["check"]
            if trace:
                scenario = row["text"]
                actor = trace["handler"]
                trigger = _route(trace["method"] + " " + trace["host"] + trace["path"])
                via = [x["at"] for x in access.get("via") or []] + [access["at"]["at"]]
                revision = trace["revision"]
            else:
                actor = flow["component"]
                scenario = flow.get("scenario") or actor
                trigger = _route(flow.get("trigger"))
                via = [_cut(flow["via"], 150)] if flow.get("via") else []
                revision = flow.get("revision") or ""
            key = (hit["key"], scenario, revision, bool(trace), flow.get("repo") or (trace or {}).get("repo"))
            path = paths.setdefault(key, dict(ticket=hit["key"], title=_cut(scenario, 150), activity=_activity(row),
                                              steps=[], revision=revision[:12]))
            step = dict(actor=_cut(actor, 140), trigger=trigger, via=via, table=row["table"],
                        db=row.get("db") or "", operation=row["operation"], check=status, query=row.get("query", False),
                        cite=_cut(row.get("cite"), 220), number=flow.get("step"))
            if step not in path["steps"]:
                path["steps"].append(step)
            table = tables.setdefault((step["db"], dbrefs.key(row["table"])), dict(
                name=step["table"], db=step["db"], operations=[], tickets=[], sql=[], checked=[], changed=[]))
            for field, value in (("operations", step["operation"]), ("tickets", hit["key"]),
                                 ("sql", hit["key"] if step["query"] else ""),
                                 ("checked", hit["key"] if status == "Cited files unchanged" else ""),
                                 ("changed", hit["key"] if status == "Source changed" else "")):
                if value and value not in table[field]:
                    table[field].append(value)
    ordered = sorted(paths.values(), key=lambda p: (
        not any(s["check"] == "Cited files unchanged" for s in p["steps"]),
        not any(s["check"] == "Recorded as confirmed" for s in p["steps"]),
        -len(p["steps"])))
    flows = []
    for path in ordered[:16]:
        path["total"] = len(path["steps"])
        path["steps"] = path["steps"][:16]
        flows.append(path)
    table_rows = sorted(tables.values(), key=lambda t: (not t["checked"], not t["sql"], -len(t["tickets"])))
    for table in table_rows:
        for field in ("tickets", "sql", "checked", "changed"):
            table[field] = table[field][:12]
    return dict(name=" ".join(name).title() + " Service", flows=flows, total=len(ordered),
                tables=table_rows[:32], tableTotal=len(table_rows))


def summary(guide):
    actions = defaultdict(list)
    for flow in guide["flows"]:
        for step in flow["steps"]:
            if step["check"] != "Source changed":
                actions[flow["activity"]].append(step)
    descriptions = []
    verbs = {"select": "reads", "insert": "inserts into", "update": "updates", "delete": "deletes from",
             "merge": "merges into", "upsert": "upserts into"}
    for activity, steps in actions.items():
        grouped = defaultdict(list)
        for step in steps:
            table = " ".join(filter(None, (step["db"], step["table"])))
            names = grouped[step["operation"]]
            if table not in names:
                names.append(table)
        parts = []
        for op, tables in grouped.items():
            if len(tables) > 2:
                target = "%d tables including %s" % (len(tables), tables[0])
            else:
                target = " and ".join(tables)
            parts.append(verbs.get(op, op) + " " + target)
        task = {"Create": "creation", "Update": "updates", "Delete": "deletion",
                "Other": "other recorded operations"}.get(activity, activity.lower())
        phrase = ", ".join(parts[:-1]) + ", and " + parts[-1] if len(parts) > 2 else " and ".join(parts)
        descriptions.append("During " + task + ", the service " + phrase + ".")
    if not descriptions:
        return "No matching route or flow step establishes table access for this service."
    return " ".join(descriptions[:4])


def corroboration(records, hidden_tables):
    """Index qualified pairs only. A query from another ticket supports the pair, never service access."""
    result = defaultdict(list)
    for ticket, tk in records.items():
        hidden = hidden_tables(tk)
        for query in (tk.get("queries") or {}).values():
            if not dbrefs.eligible(query):
                continue
            for link in dbrefs.sql_joins(query):
                pair = tuple(sorted(tuple(link[side].rsplit(".", 1)) for side in ("from", "to")))
                if any("." not in t or t in hidden or t.split(".")[-1] in hidden for t, _ in pair):
                    continue
                if len(result[pair]) < 12 and not any(x["ticket"] == ticket for x in result[pair]):
                    result[pair].append(dict(ticket=ticket, kind="SQL join", cite=query.get("date") or "",
                                             check="Observed in sent SQL"))
    return result


def relations(rows, sql, owners):
    """Collapse reversed references without transferring SQL evidence to another ticket."""
    groups = {}
    for row in rows:
        pair = row["pair"]
        item = groups.setdefault(pair, dict(row, proofs=[], tickets={}))
        for ticket in row["tickets"]:
            item["tickets"][ticket] = None
            proof = dict(ticket=ticket, kind=row["kind"], cite=row["cite"], check=row["check"])
            if proof not in item["proofs"]:
                item["proofs"].append(proof)
    for item in groups.values():
        seen = {p["ticket"] for p in item["proofs"] if p["kind"] == "SQL join"}
        item["proofs"].extend(p for p in sql.get(item["pair"], []) if p["ticket"] not in seen)
        proofs = sorted(item["proofs"], key=lambda p: p["kind"] != "SQL join")
        first = proofs[0]
        item.update(kind=first["kind"], check=first["check"], cite=first["cite"], proofs=proofs[:12])
    return sorted(groups.values(), key=lambda r: (
        -sum(table in owners for table, _ in r["pair"]), r["kind"] != "SQL join", -len(r["tickets"])))
