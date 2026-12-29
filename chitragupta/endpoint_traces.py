"""Session-cited HTTP route bindings and the table operations reached from each handler."""
import hashlib
import json
import os
import re

from . import common, dbaccess, dbmodel, kbnorm, relevance
from .safety import paths

METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT")
OPERATIONS = ("select", "insert", "update", "delete", "upsert", "merge", "proc")
COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", re.I)
LOCATION = re.compile(r"([\w./ @+$()\[\]-]+):(\d{1,7})(?:-(\d{1,7}))?")
REPO = re.compile(r"[\w.-]+(?:/[\w.-]+)*")
HOST = re.compile(r"[\w.-]+(?::\d{1,5})?")
NAME = re.compile(r"[\w$][\w.$:#/\\-]*")
TABLE = re.compile(r"[\w$-]+(?:\.[\w$-]+)*")


def _word(value, pattern, limit=240):
    if isinstance(value, str) and 0 < len(value) <= limit and pattern.fullmatch(value):
        return value
    return ""


def _source(value, root):
    if not isinstance(value, str) or len(value) > 350:
        return None
    match = LOCATION.fullmatch(value.replace("\\", "/"))
    if not match:
        return None
    path, lo, hi = match.groups()
    start, end = int(lo), int(hi or lo)
    if dbmodel._rel_path_reason(path) or any(p in ("", ".", "..") or p.startswith(".") for p in path.split("/")):
        return None
    if not 1 <= start <= end:
        return None
    source = {"at": "%s:%d%s" % (path, start, "-" + str(end) if end != start else "")}
    if root:
        joined = os.path.join(root, path)
        target = os.path.realpath(joined)
        if (not common.path_within(target, root) or not os.path.isfile(target)
                or common.path_ignored(os.path.dirname(joined)) or common.path_ignored(os.path.dirname(target))):
            return None
        checked = dbmodel.cite_code(root, path, start, end)
        if not checked["in_range"]:
            return None
        source["sha256"] = checked["content_hash"]
    return source


def _key(record):
    payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _access(raw, root, handler):
    if not isinstance(raw, dict):
        return None
    table, db = _word(raw.get("table"), TABLE), _word(raw.get("db"), TABLE)
    op = raw.get("operation")
    if not table or (raw.get("db") and not db) or op not in OPERATIONS:
        return None
    at = _source(raw.get("at"), root)
    via = raw.get("via", [])
    if not at or not isinstance(via, list):
        return None
    calls = [_source(site, root) for site in via]
    if not all(calls):
        return None
    # A delegated chain starts inside the handler. With a full handler span, check its bounds too.
    first = LOCATION.fullmatch((calls[0] if calls else at)["at"])
    definition = LOCATION.fullmatch(handler["at"])
    if first[1] != definition[1] or int(first[2]) < int(definition[2]):
        return None
    if definition[3] and int(first[3] or first[2]) > int(definition[3]):
        return None
    receipt = dict(table=table, db=db, operation=op, at=at, via=calls)
    if raw.get("mapping_at"):
        mapping = _source(raw["mapping_at"], root)
        if not mapping:
            return None
        receipt["mapping_at"] = mapping
    return receipt


def _start_collection(tk, ticket):
    """Migrate on first cited binding. The tick holds the writer lock; preserve the original ticket once."""
    from .store import ticket_path
    old = ticket_path(ticket)
    backup = common.wl("backups", "endpoint-traces", ticket + ".json")
    if os.path.isfile(old) and not os.path.exists(backup):
        with open(old, "rb") as src:
            paths.write_bytes(backup, src.read(), caller="endpoint trace migration")
    tk["endpoint_traces"] = {}


def merge(store, ticket, traces, cfg):
    """Merge explicit bindings and independently cited accesses. Identical observations are idempotent."""
    tk = store.ticket(ticket)
    roots = None
    for raw in traces or []:
        if not isinstance(raw, dict):
            continue
        repo = _word(raw.get("repo"), REPO)
        revision = _word(raw.get("revision"), COMMIT).lower()
        root = None
        if raw.get("revision") == "worktree":
            if roots is None:
                roots = dbaccess.approved_scope(cfg)["repo_roots"]
            hits = [p for p in roots.values() if os.path.normcase(os.path.basename(os.path.normpath(p))) == os.path.normcase(repo)]
            if len(hits) != 1 or common.repo_ignored(hits[0]):
                continue
            root, revision = os.path.realpath(hits[0]), "worktree"
        method = str(raw.get("method") or "").upper()
        path = raw.get("path")
        handler = _word(raw.get("handler"), NAME)
        host = _word(raw.get("host"), HOST).lower()
        if (not repo or any(p in (".", "..") for p in repo.split("/")) or not revision or method not in METHODS
                or not handler or (raw.get("host") and not host) or not isinstance(path, str) or len(path) > 300
                or not re.fullmatch(r"/[\w/.:{}<>*+~\[\]-]*", path) or "//" in path or ".." in path.split("/")):
            continue
        route_at, handler_at = (_source(raw.get(k), root) for k in ("route_at", "handler_at"))
        if not route_at or not handler_at:
            continue
        binding = dict(repo=repo, revision=revision, method=method, path=path, host=host, handler=handler,
                       route_at=route_at, handler_at=handler_at)
        key = _key(binding)
        if "endpoint_traces" not in tk:
            _start_collection(tk, ticket)
        rows = tk["endpoint_traces"]
        if key not in rows:
            rows[key] = dict(binding, accesses={})
            store.touch_ticket(ticket)
        accesses = rows[key]["accesses"]
        for access in raw.get("accesses") or []:
            receipt = _access(access, root, handler_at)
            if not receipt:
                continue
            access_key = _key(receipt)
            if access_key not in accesses:
                accesses[access_key] = receipt
                store.touch_ticket(ticket)


def visible(tk):
    """Project the ticket's traces with any hidden endpoint or table evidence removed."""
    def hidden(kind):
        return ((key, row) for key, row in (tk.get(kind) or {}).items()
                if isinstance(row, dict) and (not relevance.eligible(row) or row.get("relevance") == "noise"))
    blocked_apis = set()
    for _, row in hidden("apis"):
        hosts = row.get("hosts") or [row.get("host_or_service") or row.get("host") or ""]
        for path in row.get("paths") or [row.get("path")]:
            blocked_apis.update((kbnorm.api_key(row.get("method"), path), host.lower()) for host in hosts)
    blocked_tables = {(kbnorm.table_key(name), (row.get("db") or "").lower()) for key, row in hidden("tables")
                      for name in (key, row.get("name")) if name}
    out = []
    for row in (tk.get("endpoint_traces") or {}).values():
        endpoint = kbnorm.api_key(row["method"], row["path"])
        if any(k == endpoint and (not h or not row["host"] or h == row["host"]) for k, h in blocked_apis):
            continue
        if not relevance.eligible(row) or row.get("relevance") == "noise":
            continue
        accesses = []
        for access in row["accesses"].values():
            table = kbnorm.table_key(access["table"])
            if any(t == table and (not d or not access["db"] or d == access["db"].lower()) for t, d in blocked_tables):
                continue
            if relevance.eligible(access) and access.get("relevance") != "noise":
                accesses.append(access)
        out.append(dict(row, accesses=accesses))
    return out


def cite_text(source):
    return source["at"] + (" (SHA-256 %s)" % source["sha256"] if source.get("sha256") else "")


def worktree_checker(cfg):
    """Check a bounded set of previously fingerprinted files in a uniquely approved local checkout.

    Matching bytes only establish that the citations still refer to the same files.
    """
    from . import profile
    roots, checked = None, {}

    def check(repo, sources):
        nonlocal roots
        if roots is None:
            approved = dbaccess.approved_scope(cfg)["repo_roots"].values()
            roots = [r for r in approved if os.path.isabs(r) and not r.startswith(("//", "\\\\"))]
        matches = [r for r in roots if os.path.normcase(os.path.basename(os.path.normpath(r))) == os.path.normcase(repo)]
        if len(matches) != 1 or not profile.Policy(cfg).repo_in_scope(matches[0]) or common.repo_ignored(matches[0]):
            return "Checkout unavailable"
        root = os.path.realpath(matches[0])
        for source in sources:
            at = source.get("at")
            if not at or not source.get("sha256"):
                return "Missing fingerprint"
            key = (root, at)
            if key not in checked:
                if len(checked) >= 24:
                    return "File check limit reached"
                checked[key] = _source(at, root)
            current = checked[key]
            if not current:
                return "Citation unavailable"
            if source["sha256"] != current["sha256"]:
                return "Source changed"
        return "Cited files unchanged"
    return check
