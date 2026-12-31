"""Read-only views of the data home for the dashboard.

Every function here only reads: data/days, data/tickets (incl. the branch-tracking "git" block), data/timesheets,
data/calendar.json, data/qa-trace, data/catalog.json, data/db-schema, tickets/<T>/*.md, .worklog/health.json,
.worklog/cache/mcp-status.json, .worklog/raw and .worklog/logs. Nothing is written, no model and no MCP server is
called. Results are plain JSON-ready dicts.
"""
import csv
import datetime as _dt
import hashlib
import io
import json
import os
import re
import threading

from .. import common
from .. import configstore
from .. import store
from .. import supersede
from .. import debugging, workinbox

TICKET_RE = re.compile(r"^[A-Z][A-Z0-9]{1,9}-\d{1,6}$")
FINDING_KINDS = ["root_cause", "finding", "how_it_works", "fix", "decision", "risk", "config", "repro_test", "reference",
                 "blocker", "question", "todo"]

# what the ticket page shows of an item; the stage-2 fields (status, superseded_by, review, archived, ref, ...) are
# optional and None when an older record lacks them
ITEM_FIELDS = ("id", "kind", "title", "detail", "date", "time", "confidence", "evidence", "status", "superseded_by",
               "subject", "closed_by", "review", "archived", "ref", "sent", "phase", "state")

_cache = {}
_cache_lock = threading.Lock()


# --------------------------------------------------------------------------- cached reads

def _stat_key(path):
    try:
        st = os.stat(path)
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def read_json_cached(path, default=None):
    """JSON file contents, re-parsed only when mtime/size change. Callers must not mutate the result."""
    key = _stat_key(path)
    if key is None:
        return {} if default is None else default
    with _cache_lock:
        hit = _cache.get(path)
        if hit and hit[0] == key:
            return hit[1]
    data = common.read_json(path, {} if default is None else default)
    with _cache_lock:
        if len(_cache) > 4000:
            _cache.clear()
        _cache[path] = (key, data)
    return data


def _listdir(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def listed(folder):
    """{name: its _stat_key} of a folder's JSON files, from one directory listing instead of one question per file."""
    out = {}
    try:
        with os.scandir(folder) as entries:
            for e in entries:
                if e.name.endswith(".json"):
                    try:
                        st = e.stat()
                    except OSError:
                        continue
                    out[e.name] = (st.st_mtime_ns, st.st_size)
    except OSError:
        pass
    return out


def _tail_lines(path, n=20, max_bytes=65536):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read()
    except OSError:
        return []
    lines = data.decode("utf-8", errors="replace").splitlines()
    if size > max_bytes and lines:
        lines = lines[1:]  # first line is probably cut
    return [l for l in lines if l.strip()][-n:]


def _today(cfg, now=None):
    return common.workday(now or common.now(), cfg)


def _rel(path):
    return os.path.relpath(path, common.home()).replace("\\", "/")


# --------------------------------------------------------------------------- tickets

def ticket_paths(key):
    base = common.hp("tickets", key)
    names = {"readme": "README.md", "queries": "queries.md", "requests": "requests.md", "replay": "replay.sh",
             "dbflow": "db-flow.md", "artifacts": os.path.join("artifacts", "INDEX.md")}
    out = {k: os.path.join(base, v) for k, v in names.items()}
    out["bruno"] = common.hp("bruno", key)
    out["folder"] = base
    return {k: v for k, v in out.items() if os.path.exists(v)}


def _ticket_minutes(tk):
    """Sum tracked sessions once, even when Jira also has worklogs for those days."""
    total = 0
    for row in (tk.get("timeline") or {}).values():
        if isinstance(row, dict):
            try:
                total += max(0, int(row.get("minutes") or 0))
            except (ValueError, TypeError, OverflowError):
                continue
    return total


def list_counts(tk):
    items = (tk.get("items") or {}).values()
    return {
        "findings": sum(1 for i in items if i.get("kind") not in ("todo", "question") and supersede.is_current(i)),
        "requests": len(((tk.get("replay") or {}).get("final")) or []),
    }


def _counts(tk):
    return {
        **list_counts(tk),
        "queries": sum(1 for q in (tk.get("queries") or {}).values() if isinstance(q, dict) and q.get("sent") is not False),
        "artifacts": len(tk.get("artifacts") or {}),
        "dbflow": len(tk.get("data_flow") or {}),
        "traces": _trace_count(tk),  # source-cited endpoint → handler → table bindings (also part of the DB flow)
    }


def _trace_count(tk):
    if not tk.get("endpoint_traces"):
        return 0
    from .. import endpoint_traces
    try:
        return len(endpoint_traces.visible(tk))
    except Exception:  # noqa: BLE001 - a damaged trace record never breaks a ticket list
        return 0


def ticket_fields(key, tk):
    return {
        "key": key, "title": store.display_title(tk), "title_hint": tk.get("title_hint") or "",
        "status": store.status_of(tk) or tk.get("status") or "", "jira_status": store.jira_status(tk),
        "status_inferred": tk.get("status_inferred") or "",
        "first": tk.get("first") or "", "last": tk.get("last") or "", "minutes": _ticket_minutes(tk),
        "tldr": tk.get("tldr") or "", "repos": [os.path.basename(str(r).rstrip("/\\")) for r in tk.get("repos") or []],
    }


def ticket_summary(key, tk):
    return {
        **ticket_fields(key, tk),
        "counts": _counts(tk), "branches": _linked_branches(tk)[:5], "alerts": _alerts(tk),
        "reminders": _reminders(tk), "release": _release_line(tk),
    }


def _reminders(tk):
    """Release tracking's open reminders (recomputed from evidence by every tick; showing one never clears it)."""
    rel = tk.get("release") if isinstance(tk.get("release"), dict) else {}
    return [{"id": r.get("id") or "", "kind": r.get("kind") or "", "text": r.get("text") or "", "repo": r.get("repo") or "",
             "severity": r.get("severity") or "info"} for r in rel.get("reminders") or [] if isinstance(r, dict)]


def _release_line(tk):
    rel = tk.get("release") if isinstance(tk.get("release"), dict) else {}
    if not rel.get("v"):
        return None
    from .. import release
    return {"label": release.release_label(rel), "ready": bool((rel.get("readiness") or {}).get("ready"))}


def _alerts(tk, *, now=None, key=None):
    """The branch-tracking alerts of a ticket, as {kind, text, repo} (empty when branch tracking found nothing)."""
    out = []
    for a in ((tk.get("git") or {}).get("alerts")) or []:
        if isinstance(a, dict):
            text = a.get("text") or ""
            alert = {"kind": a.get("kind") or "", "repo": a.get("repo") or ""}
            if now and key and a.get("kind") == "gap":
                from ..progress import STALE_S
                fetched = common.parse_ts(a.get("verified_at"))
                age = (now - fetched).total_seconds() if fetched else STALE_S
                if 0 <= age < STALE_S:
                    alert["expires_in"] = STALE_S - age
                else:
                    text = "Delivery needs verification. Run /cg:check %s." % key
            out.append(dict(alert, text=text))
    return out


_SCOPE = {}


_records = {}  # ticket record path -> (its stat in the folder's listing, record)


def _ticket_records():
    """{key: record} of every ticket record. One listing of the folder says which files changed, and only those are read
    (through the mtime cache): every scope question asks here, a task's page about ten times."""
    d = common.hp("data", "tickets")
    out, used = {}, set()
    for fn, stat in sorted(listed(d).items()):
        if not TICKET_RE.match(fn[:-5]):
            continue
        path = os.path.join(d, fn)
        hit = _records.get(path)
        if not hit or hit[0] != stat:
            hit = _records[path] = (stat, read_json_cached(path))
        used.add(path)
        if isinstance(hit[1], dict):
            out[fn[:-5]] = hit[1]
    for path in [p for p in list(_records) if p not in used]:
        _records.pop(path, None)
    return out


def scope_index(cfg=None, records=None):
    """{key: profile.ticket_scope} for every ticket record under the profile as it is now: the one personal projection
    every reader applies (ticket list and page, lazy sections, MCP, CLI, search, alerts, exports, sharing). Recomputed
    when a ticket record or the profile signature changes, so a profile edit takes effect on the next read."""
    from .. import profile
    cfg = cfg if cfg is not None else common.load_config()
    recs = _ticket_records() if records is None else records
    pol = profile.Policy(cfg)
    sig = (profile.signature(cfg), pol.jira_binding(), json.dumps(sorted(pol.p["include"].items())),
           tuple(sorted((k, id(v)) for k, v in recs.items())))
    hit = _SCOPE.get("idx")
    if hit and hit[0] == sig:
        return hit[1]
    idx = profile.projection(pol, recs)
    _SCOPE["idx"] = (sig, idx)
    return idx


def scope_of(key, cfg=None):
    """One ticket's place in the personal projection; a key with no record is outside (nothing of yours)."""
    s = scope_index(cfg).get(str(key or "").upper())
    return s or {"visible": False, "basis": "outside", "current": False, "state": "unknown", "own": [],
                 "reason": "no record of your own work on it"}


def outside_view(key, s):
    """What a reader may say about a ticket outside your scope: that it is outside, and why. No title or content."""
    return {"key": key, "outside": True, "scope": {k: s.get(k) for k in ("basis", "reason", "state")}}


def focus_tickets(cfg, now=None):
    """Same personal scope and order as Tickets, without counting findings or walking linked branches."""
    from .. import profile
    records = _ticket_records()
    scope = scope_index(cfg, records)
    policy = profile.Policy(cfg)
    now = now or common.now()
    rows = []
    for key, tk in records.items():
        if not (scope.get(key) or {}).get("visible"):
            continue
        rows.append({"key": key, "last": tk.get("last") or "", "title": store.display_title(tk),
                     "title_hint": tk.get("title_hint") or "", "status": store.status_of(tk) or tk.get("status") or "",
                     "ownership": policy.ticket_ownership(key, tk), "alerts": _alerts(tk, now=now, key=key),
                     "reminders": _reminders(tk)})
    return sorted(rows, key=lambda t: (t["last"], t["key"]), reverse=True)


def tickets(q=None, cfg=None):
    """Your tickets, newest activity first; `q` filters by key / title / TL;DR (case-insensitive). Only records the
    personal projection makes visible are listed: current ones, ones with your own earlier or collaborative work, and
    parents kept as context; a record of somebody else's work never is, whatever the caller asks. Each carries
    `ownership` (assigned / included / reassigned / other / unassigned / outside / unknown) and `scope`."""
    from .. import profile
    from .ticketmap import stage_of
    cfg = cfg if cfg is not None else common.load_config()
    done = set(profile.progress_settings(cfg)["done_statuses"])
    pol = profile.Policy(cfg)
    records = _ticket_records()
    idx = scope_index(cfg, records)
    out, hidden = [], 0
    for key, tk in records.items():
        s = idx.get(key) or {}
        if not s.get("visible"):
            hidden += 1
            continue
        summary = ticket_summary(key, tk)
        out.append(dict(summary, status_stage=stage_of(summary["status"], done), ownership=pol.ticket_ownership(key, tk),
                        scope={k: s.get(k) for k in ("basis", "reason", "current")}))
    if q:
        ql = q.strip().lower()
        out = [t for t in out if ql in ("%s %s %s %s" % (t["key"], t["title"], t["title_hint"], t["tldr"])).lower()]
    out.sort(key=lambda t: (t["last"], t["key"]), reverse=True)
    return {"tickets": out, "count": len(out), "q": q or "", "outside": hidden, "releases": releases_enabled(cfg)}


def releases_enabled(cfg):
    try:
        from .. import release
        return bool(release.enabled(cfg))
    except Exception:  # noqa: BLE001 - a broken release setting never blanks the ticket list
        return False


def _items(tk):
    items = sorted((tk.get("items") or {}).values(),
                   key=lambda i: (i.get("date") or "", i.get("time") or ""), reverse=True)
    out = []
    for i in items:
        out.append({k: i.get(k) for k in ITEM_FIELDS})
    order = {k: n for n, k in enumerate(FINDING_KINDS)}
    out.sort(key=lambda i: order.get(i.get("kind"), 99))
    return out


def _queries(tk):
    qs = sorted((tk.get("queries") or {}).items(), key=lambda kv: (kv[1].get("date") or "", kv[1].get("time") or ""),
                reverse=True)
    return [{"id": k, "dialect": v.get("dialect"), "kind": v.get("kind"), "purpose": v.get("purpose"), "text": v.get("text") or "",
             "tables": v.get("tables") or [], "revealed": v.get("revealed"), "date": v.get("date"), "time": v.get("time"),
             "sent": v.get("sent"), "ref": v.get("ref") or "", "evidence": v.get("evidence") or [],
             **{f: v.get(f) for f in ("review", "review_kept", "archived", "relevance", "hidden_reason", "variant_of", "role")}}
            for k, v in qs]


_CURL_HEAD = re.compile(r"^###\s+(\d+)\.\s+(.*)$")


def parse_requests_md(text):
    """requests.md -> {"setup": <shell lines>, "steps": {n: {"name", "curl", "expected"}}}."""
    out = {"setup": "", "steps": {}}
    if not text:
        return out
    lines = text.splitlines()
    cur = None
    in_code = False
    buf = []
    in_curl_section = False
    for ln in lines:
        if ln.startswith("## "):
            in_curl_section = ln.strip().lower().startswith("## curl")
            cur = None
            continue
        if not in_curl_section:
            continue
        m = _CURL_HEAD.match(ln)
        if m and not in_code:
            cur = int(m.group(1))
            out["steps"][cur] = {"name": m.group(2).strip(), "curl": "", "expected": ""}
            continue
        if ln.strip().startswith("```"):
            if in_code:
                code = "\n".join(buf)
                if cur is None:
                    out["setup"] = code
                else:
                    out["steps"][cur]["curl"] = code
                buf = []
                in_code = False
            else:
                in_code = True
            continue
        if in_code:
            buf.append(ln)
        elif cur is not None and ln.startswith("Expected:"):
            out["steps"][cur]["expected"] = ln[len("Expected:"):].strip()
    return out


def _shell_quote(s):
    return "'" + str(s).replace("'", "'\\''") + "'"


def curl_for(call):
    """A plain curl command from a captured call / step (method, url, headers, body)."""
    parts = ["curl -sS -i -X %s %s" % ((call.get("method") or "GET").upper(), _shell_quote(call.get("url") or ""))]
    for h in call.get("headers") or []:
        if isinstance(h, (list, tuple)) and len(h) == 2:
            parts.append("-H %s" % _shell_quote("%s: %s" % (h[0], h[1])))
        elif isinstance(h, str):
            parts.append("-H %s" % _shell_quote(h))
    body = call.get("body")
    if body not in (None, ""):
        if not isinstance(body, str):
            body = json.dumps(body, ensure_ascii=False)
        parts.append("--data-binary %s" % _shell_quote(body))
    return " \\\n  ".join(parts)


def _requests(key, tk, paths):
    rp = tk.get("replay") or {}
    final = rp.get("final") or []
    md = parse_requests_md(common.read_text(paths["requests"])) if "requests" in paths else {"setup": "", "steps": {}}
    steps = []
    for s in final:
        n = s.get("n")
        from_md = md["steps"].get(n) or {}
        steps.append({
            "n": n, "name": s.get("name") or from_md.get("name") or "", "method": s.get("method"), "url": s.get("url"),
            "expected": s.get("expected") or from_md.get("expected") or "", "owner": s.get("owner"),
            "executed": s.get("executed", True), "scenario": s.get("scenario"),
            "critical_fields": s.get("critical_fields") or [],
            "curl": from_md.get("curl") or curl_for(s),
        })
    if not steps and md["steps"]:
        for n, s in sorted(md["steps"].items()):
            steps.append({"n": n, "name": s["name"], "expected": s["expected"], "curl": s["curl"]})
    return {"steps": steps, "setup": md["setup"], "scenarios": rp.get("scenarios") or [],
            "dropped": len(rp.get("dropped") or []), "captured": len(tk.get("api_calls") or {}),
            "bruno_folder": paths.get("bruno")}


def _dbflow(key, paths):
    text = common.read_text(paths["dbflow"]) if "dbflow" in paths else ""
    qa = read_json_cached(common.hp("data", "qa-trace", key + ".json"))
    if qa and "## Worked example (QA)" not in text:
        try:  # the same section the tick writes into db-flow.md, built from data/qa-trace (read-only)
            from .. import kbjobs
            extra = kbjobs.dbflow_qa_section(key)
            if extra:
                text = (text.rstrip("\n") + "\n\n" + extra) if text else extra
        except Exception:  # noqa: BLE001 — the dashboard shows what it can
            pass
    tr = (qa or {}).get("trace") or {}
    return {"markdown": text, "qa_trace": {"env": qa.get("env"), "fetched_at": qa.get("fetched_at"),
                                           "summary": tr.get("summary"), "steps": tr.get("steps") or [],
                                           "changes": tr.get("changes") or []} if qa else None}


def _artifacts(key, tk):
    arts = sorted((tk.get("artifacts") or {}).items(), key=lambda kv: kv[1].get("last") or kv[1].get("date") or "", reverse=True)
    out = []
    for aid, a in arts:
        stored = a.get("stored_name") or a.get("stored")
        path = None
        if isinstance(stored, str) and stored:
            p = common.hp("tickets", key, "artifacts", os.path.basename(stored))
            path = p if os.path.exists(p) else None
        out.append({"id": aid, "name": a.get("name"), "kind": a.get("kind"), "purpose": a.get("purpose"),
                    "date": a.get("date"), "last": a.get("last"), "size": a.get("size"), "source": a.get("source"),
                    "storage": a.get("storage"), "versions": len(a.get("versions") or []) if isinstance(a.get("versions"), list)
                    else a.get("versions"), "path": path})
    return out


MAX_GIT_ROWS = 300


def _git(tk):
    """tk["git"] for the page (never mutating the cached record): every repo gets its Mermaid gitGraph ("graph", None
    when too large or not drawable) and a legend of renamed branches; long matrices are cut to MAX_GIT_ROWS rows."""
    g = tk.get("git")
    if not isinstance(g, dict) or not g:
        return {}
    from .. import delivery, gitview
    repos = {}
    for name, e in sorted(delivery.tracked(g).items()):
        if not isinstance(e, dict):
            continue
        x = dict(e)
        rows = x.get("rows") or []
        if len(rows) > MAX_GIT_ROWS:
            x["rows"] = rows[-MAX_GIT_ROWS:]
            x["rows_cut"] = len(rows) - MAX_GIT_ROWS
        try:
            gr = gitview.graph(e)
        except Exception as ex:  # noqa: BLE001 — the tables still show
            gr = {"source": None, "legend": {}, "why": "graph failed: %s" % ex.__class__.__name__}
        x["graph"], x["graph_legend"], x["graph_why"] = gr["source"], gr["legend"], gr["why"]
        repos[name] = x
    return {"repos": repos, "alerts": list(g.get("alerts") or []), "summary": g.get("summary") or "",
            "checked_at": g.get("checked_at")}


def _linked_branches(tk):
    """The branches branch tracking linked to the ticket; before it has run, the names seen in sessions."""
    from .. import delivery
    names = [b["branch"] for x in delivery.tracked(tk.get("git")).values() for b in x.get("branches") or [] if b.get("branch")]
    return names or [b for b in tk.get("branches") or [] if b and not b.startswith("refs/")]


TICKET_LAZY_SECTIONS = ("findings", "requests", "dbflow", "artifacts", "branches", "notes")


def ticket(key, *, include_sections=()):
    """Ticket overview, with selected detail sections included for offline readers."""
    if not TICKET_RE.match(key or ""):
        return None
    tk = read_json_cached(common.hp("data", "tickets", key + ".json"))
    paths = ticket_paths(key)
    if not tk and not paths:
        return None
    if tk:
        s = scope_of(key)
        if not s.get("visible"):  # somebody else's work: asking for it by key doesn't make it yours
            return outside_view(key, s)
    tk = tk or {}
    out = ticket_summary(key, tk)
    from .. import profile
    from .ticketmap import stage_of
    out["status_stage"] = stage_of(out["status"], set(profile.progress_settings(common.load_config())["done_statuses"]))
    if tk:
        out["scope"] = {k: scope_of(key).get(k) for k in ("basis", "reason", "current")}
    from .. import relevance
    focus = relevance.focused(tk)
    from ..render import change_label
    findings = _items(tk)
    if focus:
        findings = [i for i in findings if not i.get("archived") and i.get("status") not in ("done", "superseded")]
        if "findings" not in include_sections:
            findings = [dict(i, detail="", evidence=[]) for i in findings]
    out.update({
        "problem": tk.get("problem") or "", "title_source": tk.get("title_source") or "",
        "branches": _linked_branches(tk), "jira": tk.get("jira") or {},
        "findings": findings,
        "queries": _queries(dict(tk, queries={q["id"]: q for q in relevance.listed_queries(tk)})) if focus else _queries(tk),
        "requests": {"steps": [], "setup": "", "scenarios": [], "dropped": 0, "captured": 0} if focus and "requests" not in include_sections else _requests(key, tk, paths),
        "dbflow": {"markdown": "", "qa_trace": None} if focus and "dbflow" not in include_sections else _dbflow(key, paths),
        "artifacts": [] if focus and "artifacts" not in include_sections else _artifacts(key, tk),
        "timeline": [{"day": d, "minutes": int((v or {}).get("minutes") or 0), "line": (v or {}).get("line") or ""}
                     for d, v in sorted((tk.get("timeline") or {}).items(), reverse=True)],
        "files": [dict(f, change=change_label(tk, f)) for f in sorted(
            (f for f in (tk.get("files") or {}).values() if isinstance(f, dict)),
            key=lambda f: f.get("last") or "", reverse=True)[:60]],
        "paths": paths, "git": {"repos": {}, "alerts": _alerts(tk)} if focus and "branches" not in include_sections else _git(tk),
        "readme": "" if focus and "notes" not in include_sections else _read_capped(paths.get("readme")),
    })
    from .. import brief, delivery
    out["brief"] = brief.view(tk, key)
    from .. import offticket
    out["record_reviews"] = [{k: r.get(k) for k in ("id", "kind", "title", "review", "date")} for r in offticket.record_reviews(tk)]
    out["focused"], out["lazy"] = focus, focus
    out["core"] = {kind: [dict(r, id=next(k for k, v in (tk.get(kind) or {}).items() if v is r))
                             for r in relevance.core(tk, kind, cap)] for kind, cap in (("tables", 6), ("apis", 5))}
    if focus:
        queries = {q["id"]: q for q in out["queries"]}
        out["queries"] = [queries[q["id"]] for q in relevance.listed_queries(tk)]
    out["core_ranked"] = {kind: relevance.ranked(tk, kind) for kind in ("queries", "tables", "apis")}
    out["record_counts"] = {kind: len(tk.get(kind) or {}) for kind in ("items", "queries", "tables", "apis", "files")}
    out["record_counts"]["branches"] = sum(len(x.get("branches") or []) for x in delivery.tracked(tk.get("git")).values())
    if out["brief"].get("epic"):  # an Epic's knowledge is its children's: the tabs say so instead of showing it
        from ..render import EPIC_NOTE
        out.update(epic=True, epic_note=EPIC_NOTE, tldr="", problem="", queries=[], files=[], core={"tables": [], "apis": []},
                   requests={"steps": [], "setup": "", "scenarios": [], "dropped": 0, "captured": 0,
                             "bruno_folder": None},
                   dbflow={"markdown": "", "qa_trace": None})
    out["delivery"] = delivery.stage(tk.get("git") or {})
    from .. import release
    out["release_plan"] = release.view(tk, key)
    out["release_brief"] = release.brief_lines(tk, key) if out["release_plan"] else []
    out["tldr_check"] = [{"text": s, "outdated": n} for s, n in delivery.check_tldr(tk.get("tldr"), out["delivery"])]
    return out


DETAIL_SECTIONS = ("findings", "queries", "tables", "apis", "files", "notes", "requests", "dbflow", "artifacts", "branches")


def releases(month=None, cfg=None):
    """The monthly release overview (release.month_overview): read-only, computed from the stored records."""
    from .. import gitcmd, release
    from . import assignments
    cfg = cfg if cfg is not None else common.load_config()
    now = common.now()
    ov = release.month_overview(month or None, cfg, now, workspace=True)
    if ov["enabled"] and release.settings(cfg)["scope"]["assigned"]:
        # Catch assigned issues with no fix version and no local work yet. Import still goes through
        # the planner's second assignee check. Never create a ticket just by opening this page.
        active = assignments.view(cfg, now)
        listed = set(ov["locations"]) | {r["key"] for r in ov["unresolved"] + ov["choices"]}
        ov["unplanned"] = [r for r in active["current"] if not r["linked"] and r["key"] not in listed
                           and not release._excluded({}, cfg, r["status"]) and not gitcmd.ignored(cfg, r["key"])]
        ov["generation"] = active["generation"]
    return ov


def ticket_detail(key, section):
    """Heavy evidence is fetched only after the relevant tab or recorded list opens."""
    if not TICKET_RE.fullmatch(key or "") or section not in DETAIL_SECTIONS:
        return None
    tk = read_json_cached(common.hp("data", "tickets", key + ".json"))
    if not isinstance(tk, dict) or not scope_of(key).get("visible"):
        return None
    paths = ticket_paths(key)
    out = {"key": key, "section": section}
    if section == "findings":
        out["findings"] = _items(tk)
    elif section == "queries":
        out["queries"] = _queries(tk)
    elif section in ("tables", "apis", "files"):
        out["records"] = [dict(r, id=k) for k, r in (tk.get(section) or {}).items()]
    elif section == "notes":
        out["readme"] = _read_capped(paths.get("readme"))
    elif section == "requests":
        out["requests"] = _requests(key, tk, paths)
    elif section == "dbflow":
        out["dbflow"] = _dbflow(key, paths)
    elif section == "artifacts":
        out["artifacts"] = _artifacts(key, tk)
    elif section == "branches":
        out["git"] = _git(tk)
    return out


README_MAX = 200_000


def _read_capped(path, limit=README_MAX):
    """A text file's first `limit` bytes ("" when missing); a cut multi-byte character is dropped."""
    if not path:
        return ""
    try:
        with open(path, "rb") as f:
            data = f.read(limit)
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    if len(data) >= limit:
        text = text.rstrip("\ufffd")
    return text[1:] if text.startswith("\ufeff") else text


# --------------------------------------------------------------------------- today

def day_data(day):
    return read_json_cached(common.hp("data", "days", day[:4], day + ".json"))


def _title(key):
    tk = read_json_cached(common.hp("data", "tickets", key + ".json"))
    return store.display_title(tk or {})


def saved_worklog(day):
    sh = read_json_cached(common.hp("data", "timesheets", day + ".json"))
    if not sh:
        return None
    vs = sh.get("versions") or []
    v = vs[-1] if vs else {}
    from .. import jiraworklog
    first, today = jiraworklog.late_window()
    return {"status": sh.get("status"), "sent_at": sh.get("sent_at"), "attempts": sh.get("attempts"),
            "estimated": jiraworklog.padded_sheet(sh),
            "resend_ok": first <= day <= today, "resend_from": first,
            "last_error": sh.get("last_error"), "version": v.get("v"), "text": v.get("text") or "",
            "target": sh.get("target"), "entries": [_entry(e) for e in sh.get("entries") or []],
            "history": [{"v": x.get("v"), "at": x.get("at"), "kind": x.get("kind"), "why": x.get("why") or "",
                         "sent": bool((x.get("slack") or {}).get("ok")), "error": (x.get("slack") or {}).get("error") or "",
                         "state": "sent" if (x.get("slack") or {}).get("ok") else (x.get("slack") or {}).get("state") or ""}
                        for x in vs]}


def _entry(e):
    from .. import timesheet as T
    m = int(e.get("minutes") or 0)
    return {"ticket": e.get("ticket"), "start": e.get("start_hhmm") or "", "minutes": m, "duration": T.jira_dur(m),
            "description": e.get("desc") or "", "manual": bool(e.get("manual"))}


def worklog_preview(day, cfg):
    """Tonight's Jira worklog as the tick would compose it now, without the model condense call, without Jira,
    and without saving anything. Reuses jiraworklog/timesheet read-only."""
    return _preview(day, cfg)[0]


def _preview(day, cfg):
    """(preview, activity blocks): the message the sender would send now, from the sender's own builder
    (jiraworklog.preview: the cached Jira facts and condensed lines, no Jira or model call, nothing written), and the
    blocks it was built from, so the day view draws its lanes without building a second Agent."""
    try:
        from .. import jiraworklog
        out = jiraworklog.preview(day, with_blocks=True)
        return out, out.pop("blocks", None) or []
    except Exception as e:  # noqa: BLE001
        out = {"kind": "error", "reason": "preview unavailable: %s" % (str(e) or e.__class__.__name__)[:200], "entries": []}
        try:
            out["local_worklog"] = jiraworklog.local_days([day])[day]
        except Exception:
            out["local_worklog"] = {"error": "Local worklog unavailable. Check the activity files.", "entries": []}
        return out, []


def _lanes(blocks):
    """Activity blocks -> one lane per ticket ("" = work without a ticket), most minutes first."""
    per = {}
    for b in blocks or []:
        key = b.get("ticket") or ""
        lane = per.setdefault(key, {"ticket": key, "title": _title(key) if key else "", "minutes": 0.0, "spans": []})
        lane["minutes"] += float(b.get("minutes") or 0)
        for s, e in b.get("spans") or []:
            if s and e:
                lane["spans"].append((s, e))
    out = []
    for lane in per.values():
        lane["spans"] = [[common.hhmm(s), common.hhmm(e)] for s, e in sorted(lane["spans"])]
        lane["minutes"] = int(round(lane["minutes"]))
        out.append(lane)
    out.sort(key=lambda l: (-l["minutes"], l["ticket"] == "", l["ticket"]))
    return out


def _last_activity(blocks):
    ends = [e for b in blocks or [] for _, e in b.get("spans") or [] if e]
    return common.hhmm(max(ends)) if ends else None


def _commit_list(dd):
    out = []
    for c in dd.get("commits") or []:
        if not isinstance(c, dict):
            continue
        repo = c.get("repo_name") or os.path.basename(str(c.get("repo") or "").rstrip("/\\"))
        out.append({"time": common.hhmm(c.get("date")) if c.get("date") else "", "ticket": c.get("ticket") or "",
                    "repo": repo, "short": c.get("short") or (c.get("sha") or "")[:7], "subject": c.get("subject") or ""})
    out.sort(key=lambda c: c["time"])
    return out


def _sessions(dd):
    s = dd.get("sessions")
    return len(s) if isinstance(s, (dict, list)) else 0


def today(cfg=None, now=None, preview=True):
    """Today's view (see day())."""
    cfg = cfg or common.load_config()
    return _day_view(_today(cfg, now), cfg, preview)


# Today's first screen needs the tracked total and the worklog's state, never the day's activity: the summary keeps
# the same numbers (same builder, same scope) and leaves out the lanes, commits, branch events, alerts and ticket rows.
SUMMARY_KEYS = ("day", "updated_at", "closed", "total_minutes", "unassigned_minutes", "worklog_saved", "worklog_preview", "target_minutes",
                "day_kind", "jira_on", "sessions", "commits")


def day_summary(view):
    """The bounded part of a day view (today() / day()) the Today page reads."""
    return {k: view.get(k) for k in SUMMARY_KEYS if k in view}


def day(date, cfg=None, preview=True):
    """One work day (YYYY-MM-DD; ValueError when malformed): time per ticket, other work, commits, sessions,
    activity lanes and the Jira worklog (the saved one, else a preview: today's up to now, a past day's whole)."""
    _dt.date.fromisoformat(date)
    return _day_view(date, cfg or common.load_config(), preview)


def _day_view(day, cfg, preview=True):
    """The builder today() and day() share. `preview=False` skips the preview and the lanes (both come from the
    same activity blocks, which need an Agent)."""
    from .. import timesheet as T
    dd = day_data(day) or {}
    rows = []
    for key, slot in (dd.get("tickets") or {}).items():
        rows.append({"key": key, "title": _title(key), "minutes": int(slot.get("minutes") or 0),
                     "first_time": slot.get("first_time") or "", "where": slot.get("where") or [],
                     "did": [w.get("text") for w in (slot.get("what_i_did") or [])[-3:] if isinstance(w, dict)]})
    rows.sort(key=lambda r: (-r["minutes"], r["key"]))
    other = sorted(({"group": g, "minutes": int((v or {}).get("minutes") or 0)} for g, v in (dd.get("other") or {}).items()),
                   key=lambda r: -r["minutes"])
    saved = saved_worklog(day)
    out = {"day": day, "updated_at": dd.get("updated_at"), "closed": bool(dd.get("closed")),
           "summary": dd.get("summary") or "", "tickets": rows, "other": other,
           "total_minutes": sum(r["minutes"] for r in rows) + sum(r["minutes"] for r in other),
           "commits": len(dd.get("commits") or []), "worklog_saved": saved,
           "commit_list": _commit_list(dd), "sessions": _sessions(dd),
           "preview_buttons": configstore.on(cfg, "dashboard.preview_buttons"),
           "jira_on": bool(((cfg.get("mcp") or {}).get("jira") or {}).get("enabled"))}
    blocks, pv = [], {}
    if preview:
        pv, blocks = _preview(day, cfg)
        out["worklog_preview"] = pv
    out["lanes"] = _lanes(blocks)
    out["last_activity"] = _last_activity(blocks)
    # The inbox is a subset of captured activity, never another item to add to the total.
    # An allocated interval may have had no observed ticket. The resolver already accounted for it.
    inbox = [r for r in other if r["minutes"] > 0]
    raw = sum(r["minutes"] for r in inbox)
    att = pv.get("attribution") or {}
    local = pv.get("local_worklog") or {}
    if local.get("entries") and (att.get("on") or any(r["ticket"] or r["candidates"] for r in local["entries"])):
        # A pending provider read cannot make already attributed local time unassigned.
        inbox = [{"group": "Choose between " + ", ".join(r["candidates"]) if r["candidates"]
                  else "Activity without a ticket", "minutes": r["minutes"],
                  "hint": r.get("hint")}
                 for r in local["entries"] if not r["ticket"]]
    elif att.get("on") and att.get("intervals"):
        inbox = [{"group": h["reason"], "minutes": h["minutes"], "hint": h.get("hint")}
                 for h in att.get("held") or [] if not h.get("ticket") and h.get("minutes")]
    elif "unassigned" in pv and pv["unassigned"] != raw:
        # Manual windows can cover part of a group. Never guess which group owns the remainder.
        minutes = pv["unassigned"]
        inbox = [{"group": "Activity without a ticket", "minutes": minutes}] if minutes else []
    out["unassigned"] = inbox
    out["unassigned_minutes"] = sum(r["minutes"] for r in inbox)
    if not out["total_minutes"] and not rows and not raw:
        # Raw events can arrive before the first day rollup. Do not double count when it arrives.
        out["total_minutes"] = local.get("minutes") or sum(l["minutes"] for l in out["lanes"]) + sum(
            h.get("minutes", 0) for h in att.get("held") or [])
    kind = pv.get("day_kind")
    if not kind:
        try:
            kind = T.day_kind(day, read_json_cached(common.hp("data", "calendar.json")), T.settings(cfg))
        except (TypeError, ValueError, AttributeError):
            kind = None
    out["day_kind"] = kind
    out["target_minutes"] = T.daily_target(kind, T.settings(cfg))
    out["branch_events"], out["alerts"] = _day_git(day, dd, [r["key"] for r in rows])
    return out


def _day_git(day, dd, keys):
    """What happened in git that day (branch events from the day file, PRs opened or merged that day on the day's
    tickets) and the current delivery alerts of the day's tickets."""
    events = []
    for a in dd.get("branch_activity") or []:
        if isinstance(a, dict):
            events.append({"time": str(a.get("ts") or "")[11:16], "repo": a.get("repo_name") or "", "kind": "branch",
                           "ticket": a.get("ticket") or "", "text": a.get("text") or ""})
    from .. import delivery
    alerts = []
    for k in keys:
        tk = read_json_cached(common.hp("data", "tickets", k + ".json")) or {}
        g = tk.get("git") if isinstance(tk.get("git"), dict) else {}
        for name, e in delivery.tracked(g).items():
            for p in (e or {}).get("prs") or []:
                for field, verb in (("created_at", "opened"), ("merged_at", "merged")):
                    ts = str(p.get(field) or "")
                    if ts[:10] == day:
                        events.append({"time": ts[11:16], "repo": name, "kind": "pr", "ticket": k,
                                       "text": "PR #%s %s: %s → %s" % (p.get("number"), verb, p.get("source") or "?", p.get("target") or "?")})
        for a in g.get("alerts") or []:
            alerts.append({"ticket": k, "kind": a.get("kind"), "text": a.get("text") or "", "repo": a.get("repo") or ""})
    events.sort(key=lambda x: (x["time"], x["kind"]))
    return events, alerts


# --------------------------------------------------------------------------- timesheet

def _iso_week(day):
    y, w, _ = _dt.date.fromisoformat(day).isocalendar()
    return "%04d-W%02d" % (y, w)


def _period(day, period):
    return _iso_week(day) if period == "week" else day[:7]


def all_days(limit_days=400, today_day=None):
    """[(day, day-json)] for the newest `limit_days` day files."""
    root = common.hp("data", "days")
    files = []
    for y in _listdir(root):
        yd = os.path.join(root, y)
        if not (y.isdigit() and os.path.isdir(yd)):
            continue
        for fn in _listdir(yd):
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", fn):
                files.append((fn[:-5], os.path.join(yd, fn)))
    files.sort()
    files = files[-limit_days:]
    return [(d, read_json_cached(p)) for d, p in files]


def calendar_days(cal=None):
    cal = cal if cal is not None else read_json_cached(common.hp("data", "calendar.json"))
    out = []
    for kind in ("leave", "half_day", "holiday", "workday"):
        for day, name in sorted(((cal or {}).get(kind) or {}).items()):
            out.append({"date": day, "kind": kind, "name": name if isinstance(name, str) else ""})
    manual = []
    for day, lst in sorted(((cal or {}).get("time") or {}).items()):
        for m in lst or []:
            manual.append({"date": day, "ticket": m.get("ticket"), "start": m.get("start"), "minutes": m.get("minutes"),
                           "text": m.get("text")})
    out.sort(key=lambda r: r["date"], reverse=True)
    manual.sort(key=lambda r: r["date"], reverse=True)
    return out, manual


PERIOD_KEY = {"week": re.compile(r"^\d{4}-W(0[1-9]|[1-4]\d|5[0-3])$"), "month": re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")}


def timesheet(period="week", limit=12, cfg=None, only=None):
    """Minutes per ticket per ISO week (YYYY-Www) or month (YYYY-MM), newest `limit` periods; calendar entries.
    `only` (a YYYY-Www or YYYY-MM key of that period kind) keeps just that one period, recorded or not; ValueError
    when it doesn't match the period kind."""
    period = "month" if period == "month" else "week"
    if only is not None and not PERIOD_KEY[period].match(str(only)):
        raise ValueError("bad %s (%s)" % (period, "YYYY-Www" if period == "week" else "YYYY-MM"))
    per = {}  # period -> ticket -> minutes
    titles = {}
    for day, dd in all_days():
        p = _period(day, period)
        bucket = per.setdefault(p, {})
        for key, slot in ((dd or {}).get("tickets") or {}).items():
            bucket[key] = bucket.get(key, 0) + int((slot or {}).get("minutes") or 0)
        other = sum(int((v or {}).get("minutes") or 0) for v in ((dd or {}).get("other") or {}).values())
        if other:
            bucket[""] = bucket.get("", 0) + other
    cal_rows, manual = calendar_days()
    for m in manual:  # time logged by hand (inbox `time:` lines) counts too
        try:
            p = _period(m["date"], period)
        except (TypeError, ValueError):
            continue
        if m.get("ticket"):
            b = per.setdefault(p, {})
            b[m["ticket"]] = b.get(m["ticket"], 0) + int(m.get("minutes") or 0)
    periods = [only] if only else sorted(per, reverse=True)[:max(1, int(limit))]
    keys = sorted({k for p in periods for k in per.get(p, {})}, key=lambda k: (k == "", k))
    for k in keys:
        if k:
            titles[k] = _title(k)
    rows = []
    for k in keys:
        cells = {p: per.get(p, {}).get(k, 0) for p in periods}
        rows.append({"ticket": k, "title": titles.get(k, "") if k else "Other work (no ticket)", "minutes": cells,
                     "total": sum(cells.values())})
    rows.sort(key=lambda r: (r["ticket"] == "", -r["total"], r["ticket"]))
    totals = {p: sum(per.get(p, {}).values()) for p in periods}
    in_range = [c for c in cal_rows if periods and _period(c["date"], period) in periods]
    return {"period": period, "periods": periods, "rows": rows, "totals": totals,
            "calendar": in_range if periods else cal_rows[:30], "manual": manual[:50]}


def timesheet_csv(period="week", limit=104, only=None):
    """The timesheet in long format; `only` limits it to one week or month (see timesheet())."""
    ts = timesheet(period, limit, only=only)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["period", "ticket", "title", "minutes", "hours"])
    for p in sorted(ts["periods"]):
        for r in ts["rows"]:
            m = r["minutes"].get(p, 0)
            if m:
                w.writerow([p, r["ticket"] or "(no ticket)", _csv_safe(r["title"]), m, "%.2f" % (m / 60.0)])
    for c in sorted(ts["calendar"], key=lambda c: c["date"]):
        w.writerow([c["date"], "(%s)" % c["kind"].replace("_", " "), _csv_safe(c["name"]), "", ""])
    return buf.getvalue()


def _csv_safe(s):
    """Keep spreadsheet apps from treating a cell as a formula."""
    s = s or ""
    return ("'" + s) if s[:1] in ("=", "+", "-", "@") else s


# --------------------------------------------------------------------------- calendar (year heatmap)

CALENDAR_MAX_DAYS = 400
CALENDAR_MAX_TITLES = 200  # a week or month names its tickets; a year-long range leaves the titles out


def _date_arg(s, name):
    try:
        return _dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        raise ValueError("bad %s date (YYYY-MM-DD): %r" % (name, str(s)[:40]))


def calendar(frm=None, to=None, cfg=None):
    """Minutes per day and per ticket with each day's kind and target, for a year heatmap, plus `titles` (ticket ->
    title, for up to 200 tickets in the range). Default range: the 365 days ending today; longer ranges keep their
    last 400 days. ValueError on a malformed or reversed range.
    kind: workday | weekend | leave | half_day | holiday | extra_workday (a calendar `workday:` on a day off)."""
    from .. import timesheet as T
    cfg = cfg or common.load_config()
    end = _date_arg(to, "to") if to else _dt.date.fromisoformat(_today(cfg))
    start = _date_arg(frm, "from") if frm else end - _dt.timedelta(days=364)
    if start > end:
        raise ValueError("from is after to")
    start = max(start, end - _dt.timedelta(days=CALENDAR_MAX_DAYS - 1))
    ts = T.settings(cfg)
    hours = T.day_minutes(ts) / 60.0
    cal = read_json_cached(common.hp("data", "calendar.json")) or {}
    days = []
    d = start
    while d <= end:
        iso = d.isoformat()
        dd = day_data(iso) or {}
        per = {}
        for key, slot in (dd.get("tickets") or {}).items():
            per[key] = per.get(key, 0) + int((slot or {}).get("minutes") or 0)
        other = sum(int((v or {}).get("minutes") or 0) for v in (dd.get("other") or {}).values())
        for m in ((cal.get("time") or {}).get(iso)) or []:  # time logged by hand counts too
            if isinstance(m, dict) and m.get("ticket"):
                per[m["ticket"]] = per.get(m["ticket"], 0) + int(m.get("minutes") or 0)
        kind = T.day_kind(iso, cal, ts)
        note = ""
        for src in ("leave", "holiday", "half_day", "workday"):
            v = (cal.get(src) or {}).get(iso)
            if v is not None:
                note = v if isinstance(v, str) else ""
                break
        if kind == "workday" and iso in (cal.get("workday") or {}) and T.WEEKDAYS[d.weekday()] not in ts["workdays"]:
            kind = "extra_workday"
        target = T.daily_target(kind, ts)
        days.append({"date": iso, "minutes": sum(per.values()) + other, "tickets": {k: v for k, v in per.items() if v},
                     "kind": kind, "note": note, "target": target})
        d += _dt.timedelta(days=1)
    keys = sorted({k for r in days for k in r["tickets"] if k})
    return {"from": start.isoformat(), "to": end.isoformat(), "hours_per_day": int(hours) if hours == int(hours) else hours,
            "workdays": list(ts.get("workdays") or []), "days": days,
            "titles": {k: _title(k) for k in keys} if len(keys) <= CALENDAR_MAX_TITLES else {}}


# --------------------------------------------------------------------------- knowledge (catalog + DB link map)

EVIDENCE_MAX = 300
TEXT_MAX = 600
FIELDS_MAX = 40


def _cut(s, n=TEXT_MAX):
    s = s if isinstance(s, str) else ("" if s is None else str(s))
    return s if len(s) <= n else s[:n - 1] + "…"


def _strs(xs, n=FIELDS_MAX):
    return [_cut(x, 120) for x in (xs if isinstance(xs, list) else [])[:n] if x not in (None, "")]


def _sampled_links(res, lm, names):
    """Only one unambiguous sample of the same column pair can back a catalog relation."""
    from .. import dbmodel, dbrefs
    out = {}
    count = 0
    for ln in res.get("links") or []:
        pair = names.pair(ln)
        if not pair:
            continue
        s, m = dbrefs.sample_counts(ln)
        sample = None
        if s and m / s >= dbmodel.SAMPLE_STRONG:
            count += 1
            sample = {"sampled": s, "matched": m, "ratio": round(m / s, 2), "basis": "observed_sample",
                      "basis_label": dbmodel.BASIS_LABEL["observed_sample"],
                      "label": dbmodel.sample_label(s, m, lm.get("env") or "qa", lm.get("fetched_at"))}
        out[pair] = None if pair in out else sample
    return out, count


def knowledge(sources=None):
    """The knowledge base the tick builds from sessions: tables (with columns from the QA schema cards), relations
    (sample_matched: the QA link map's sample matched; observed in a sample, not a verified constraint), the code that
    writes each table, APIs and integrations."""
    from .. import dbrefs
    from . import dbmap
    cat, lm, res, cards, names = sources or dbmap.sources()
    tables = []
    for key, t in sorted((cat.get("tables") or {}).items()):
        if not isinstance(t, dict):
            continue
        name = t.get("name") or key
        card = cards.get(names.table(name))
        cols = [c.get("name") for c in card[1].get("describe") or [] if isinstance(c, dict)] if card else []
        tables.append({"name": name, "db": t.get("db") or "", "purpose": _cut(t.get("purpose")),
                       "key_columns": _strs(t.get("key_columns")), "columns": _strs(cols, 400),
                       "relations": _strs(t.get("relations"), 60), "tickets": _strs(t.get("tickets")),
                       "last_seen": t.get("last_seen") or ""})
    links, matched = _sampled_links(res, lm, names)
    relations = []
    for r in (cat.get("db_relations") or {}).values():
        if not dbrefs.eligible(r):
            continue
        a, b = str(r.get("from") or ""), str(r.get("to") or "")
        sample = links.get(names.pair(r))
        relations.append({"from": a, "to": b, "kind": r.get("kind") or "", "evidence": _cut(r.get("evidence"), EVIDENCE_MAX),
                          "tickets": _strs(r.get("tickets")), "sample_matched": bool(sample), "sample": sample})
    relations.sort(key=lambda r: (r["from"], r["to"]))
    writers = []
    for w in (cat.get("db_writers") or {}).values():
        if not isinstance(w, dict):
            continue
        reads = [{"component": (v or {}).get("component") or k, "tickets": _strs((v or {}).get("tickets"))}
                 for k, v in sorted((w.get("reads") or {}).items()) if isinstance(v, dict) or v is None]
        writes = [{"component": (v or {}).get("component") or k.split("|")[0], "column": (v or {}).get("column") or "",
                   "change": _cut((v or {}).get("change"), EVIDENCE_MAX), "tickets": _strs((v or {}).get("tickets"))}
                  for k, v in sorted((w.get("writes") or {}).items()) if isinstance(v, dict) or v is None]
        writers.append({"table": w.get("table") or "", "reads": reads[:60], "writes": writes[:60]})
    writers.sort(key=lambda w: w["table"])
    apis = []
    for a in (cat.get("apis") or {}).values():
        if not isinstance(a, dict):
            continue
        apis.append({"method": (a.get("method") or "").upper(), "path": _cut(a.get("path"), 300),
                     "host": a.get("host_or_service") or a.get("host") or "", "direction": a.get("direction") or "",
                     "auth_type": _cut(a.get("auth_type"), 200), "purpose": _cut(a.get("purpose")),
                     "request_fields": _strs(a.get("request_fields")), "response_fields": _strs(a.get("response_fields")),
                     "tickets": _strs(a.get("tickets")), "last_seen": a.get("last_seen") or ""})
    apis.sort(key=lambda a: (a["host"], a["path"], a["method"]))
    integrations = []
    for k, i in sorted((cat.get("integrations") or {}).items()):
        if isinstance(i, dict):
            integrations.append({"system": i.get("system") or k, "artifact": _cut(i.get("artifact"), 300),
                                 "notes": _cut(i.get("notes")), "tickets": _strs(i.get("tickets")),
                                 "last_seen": i.get("last_seen") or ""})
    linkmap = None
    if isinstance(lm.get("result"), dict):
        hier = [h for h in res.get("hierarchy") or [] if isinstance(h, dict)]
        linkmap = {"env": lm.get("env") or "", "fetched_at": lm.get("fetched_at") or "",
                   "schemas": len({(h.get("database"), h.get("schema")) for h in hier}),
                   "tables": sum(len(h.get("tables") or []) for h in hier),
                   "links": len(res.get("links") or []), "sample_matched": matched}
    result = {"tables": tables, "relations": relations, "writers": writers, "apis": apis, "integrations": integrations,
              "linkmap": linkmap}
    from .. import endpoint_traces
    records = _ticket_records()
    owners = {key: tk for key, tk in records.items() if tk.get("endpoint_traces")}
    if owners:
        scope = scope_index(records=records)
        traces = [dict(row, ticket=key) for key, tk in sorted(owners.items()) if scope.get(key, {}).get("visible")
                  for row in endpoint_traces.visible(tk)]
        if traces:
            result["endpoint_traces"] = traces
    return result


# --------------------------------------------------------------------------- health / status

def latest_raw_event():
    """(ts, path) of the newest captured hook event."""
    root = common.wl("raw")
    for day in reversed(_listdir(root)):
        dp = os.path.join(root, day)
        if not os.path.isdir(dp):
            continue
        cands = []
        for sub in (dp, os.path.join(dp, "time")):
            for fn in _listdir(sub):
                if fn.endswith(".jsonl"):
                    p = os.path.join(sub, fn)
                    k = _stat_key(p)
                    if k:
                        cands.append((k[0], p))
        if not cands:
            continue
        _, p = max(cands)
        for line in reversed(_tail_lines(p, 5, 16384)):
            try:
                ts = json.loads(line).get("ts")
            except ValueError:
                continue
            if ts:
                return ts, p
        return _dt.datetime.fromtimestamp(max(cands)[0] / 1e9).astimezone().isoformat(timespec="seconds"), p
    return None, None


def _ago_minutes(ts, now):
    d = common.parse_ts(ts) if isinstance(ts, str) else None
    return None if d is None else max(0, int((now - d).total_seconds() // 60))


def _offline(m):
    """health mcp.offline as {server: ISO time}. Older versions also filed job names ("jira-card-…": "missing env …")
    there; those are job errors, not servers, and are left out."""
    off = m.get("offline") if isinstance(m.get("offline"), dict) else {}
    return {k: v for k, v in off.items() if isinstance(v, str) and common.parse_ts(v)}


def _mcp(h, cfg, today_day):
    m = h.get("mcp") or {}
    servers = {}
    for job, j in (m.get("jobs") or {}).items():
        for name, st in ((j or {}).get("servers") or {}).items():
            at = (j or {}).get("at") or ""
            if name not in servers or at > servers[name]["at"]:
                servers[name] = {"server": name, "status": st, "at": at, "job": job}
    state = m.get("server_state") if isinstance(m.get("server_state"), dict) else {}
    for name, srv in servers.items():  # what the last job saw: unreachable | signed-out | missing, with the error
        e = state.get(name)
        if isinstance(e, dict) and e.get("state"):
            srv.update(state=e["state"], error=_cut(e.get("error") or "", 300), error_at=e.get("at"))
    tokens_in = tokens_out = calls = 0
    cost = 0.0
    for job, j in (m.get("jobs") or {}).items():
        at = (j or {}).get("at")
        if at and common.workday(at, cfg) == today_day:
            tokens_in += int(j.get("in") or 0)
            tokens_out += int(j.get("out") or 0)
            calls += int(j.get("calls") or 0) if isinstance(j.get("calls"), (int, float)) else len(j.get("calls") or [])
            cost += float(j.get("cost") or 0)
    slack_tokens = ((h.get("jira_worklog") or {}).get("tokens") or {}).get(today_day)
    if isinstance(slack_tokens, dict):
        tokens_in += int(slack_tokens.get("in") or slack_tokens.get("input") or 0)
        tokens_out += int(slack_tokens.get("out") or slack_tokens.get("output") or 0)
    mc = cfg.get("mcp") or {}
    configured = []
    for name in ("jira", "database"):
        c = mc.get(name) or {}
        row = {"role": name, "enabled": bool(c.get("enabled")), "server": c.get("server") or ""}
        if name == "jira":  # the existing Claude Code server the jobs resolve to (read only; never a credential)
            try:
                from .. import jiraserver
                res = jiraserver.resolve(cfg)
                row.update(server=res.get("server") or row["server"], resolution={
                    k: res.get(k) for k in ("status", "how", "scope", "project", "reason", "configured")})
            except Exception:  # noqa: BLE001 - a read view never fails on Claude Code's file
                pass
        configured.append(row)
    return {"servers": sorted(servers.values(), key=lambda s: s["server"]), "configured": configured,
            "calls_today": int(((m.get("calls") or {}).get(today_day)) or 0), "job_tool_calls_today": calls,
            "tokens_in_today": tokens_in, "tokens_out_today": tokens_out, "cost_today": round(cost, 4),
            "budget": mc.get("daily_call_budget"), "skip": m.get("skip") or {}, "offline": _offline(m),
            "server_state": state, "job_errors": m.get("job_errors") if isinstance(m.get("job_errors"), dict) else {},
            "last_skip_reason": _last_skip(m), "live": mcp_live()}


def _last_skip(m):
    """The newest recorded skip as 'role: reason' (kbjobs keeps the reasons as {role: reason}; older installs kept a
    string), '' when none."""
    r = m.get("last_skip_reason")
    if isinstance(r, str):
        return r
    if not isinstance(r, dict) or not r:
        return ""
    when = m.get("skip") if isinstance(m.get("skip"), dict) else {}
    role = max(r, key=lambda k: str(when.get(k) or ""))
    return "%s: %s" % (role, r[role])


def _models(h, cfg, today_day):
    """Today's model spend against budget.model_daily_usd, by purpose (extract, consolidate, mcp, …)."""
    from .. import modelbudget
    return modelbudget.summary(h, cfg, day=today_day)


def mcp_live():
    """The last `claude mcp list` check as setup / doctor / maintenance cached it (never run from here):
    {"checked_at", "probed", "servers": [{"role", "server", "status", "detail"}]}, or None before the first check."""
    from .. import plugin
    st = read_json_cached(plugin.mcp_status_cache())
    if not isinstance(st, dict) or not st:
        return None
    servers = []
    for role in ("slack", "jira", "database"):
        r = st.get(role)
        if isinstance(r, dict):
            status = r.get("status") or "unknown"
            servers.append({"role": role, "server": r.get("server") or "", "detail": _cut(r.get("detail"), 400),
                            "status": "unreachable" if status == "offline" else status,  # older caches say offline
                            "error": _cut(r.get("error") or "", 300), "error_at": r.get("error_at")})
    run = read_json_cached(common.wl("cache", "mcp-check.json")) or {}
    return {"checked_at": st.get("checked") or st.get("checked_at"), "probed": bool(st.get("probed")), "servers": servers,
            "seconds": run.get("seconds"), "check_error": run.get("error") or "", "check_at": run.get("at")}


def _slack(h, cfg):
    jw = h.get("jira_worklog") or {}
    sl = (cfg.get("jira_worklog") or {}).get("slack") or {}
    sheets = []
    d = common.hp("data", "timesheets")
    for fn in reversed(_listdir(d)):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", fn):
            sh = read_json_cached(os.path.join(d, fn))
            last = (sh.get("versions") or [{}])[-1].get("slack") or {}
            sheets.append({"day": fn[:-5], "status": sh.get("status"), "sent_at": sh.get("sent_at"),
                           "attempts": sh.get("attempts"), "last_error": sh.get("last_error") or last.get("error")})
            if len(sheets) >= 5:
                break
    enabled = sl.get("enabled")
    slack_h = h.get("slack") if isinstance(h.get("slack"), dict) else {}
    return {"enabled": enabled, "configured": bool(sl.get("self_user_id")), "send_at": (cfg.get("jira_worklog") or {}).get("send_at"),
            # jiraworklog writes health.jira_worklog.slack ("off" / "not_connected" / …) + slack_note
            "status": (jw.get("slack") if isinstance(jw.get("slack"), str) else "") or jw.get("slack_status")
                      or slack_h.get("status") or "",
            "note": jw.get("slack_note") or "",
            "send_warning": jw.get("send_warning"), "last_mismatch": jw.get("last_mismatch"), "recent": sheets}


_ERR = re.compile(r"error|failed|traceback|exception|rc=(?!0\b)\d+", re.I)


def recent_errors(h, n=12):
    out = []
    if h.get("last_error"):
        out.append({"source": "health", "text": str(h["last_error"])[:400]})
    if h.get("last_push_error"):
        out.append({"source": "push", "text": str(h["last_push_error"])[:400]})
    for name in ("agent", "hook-errors", "mcp", "dashboard"):
        p = common.wl("logs", name + ".log")
        for line in _tail_lines(p, 200):
            if name == "hook-errors" or _ERR.search(line):
                out.append({"source": name, "text": line[:400]})
    for line in _tail_lines(common.wl("logs", "mcp-guard.log"), 50):
        if " DENY " in line:
            out.append({"source": "mcp-guard", "text": line[:400]})
    return out[-n:]


def _safety(cfg):
    """Safety layer: enforced or not, and what it blocked (security.log). Never raises."""
    try:
        from ..safety import status as safety_status
        s = safety_status.status(cfg)
        return {"enforced": s["enforced"], "problems": s["problems"], "checks": s["checks"],
                "blocks_24h": s["blocks_24h"], "blocks_7d": s["blocks_7d"], "by_layer": s["by_layer"],
                "by_layer_24h": s["by_layer_24h"], "by_layer_7d": s["by_layer_7d"],
                "skipped_7d": s.get("skipped_7d", 0), "skipped_24h": s.get("skipped_24h", 0),
                "recent": [{"at": e.get("at"), "layer": e.get("layer"), "what": _cut(e.get("what") or "", 300),
                            "reason": _cut(e.get("reason") or "", 300)} for e in s["last"]],
                "database_read_only": s["database_read_only"], "fetch": s["fetch"], "log": s["log"]}
    except Exception as e:  # noqa: BLE001
        return {"enforced": False, "problems": ["safety status failed: %r" % e], "recent": []}


def status(cfg=None, now=None, server=None):
    cfg = cfg or common.load_config()
    now = now or common.now()
    h = read_json_cached(common.wl("health.json"))
    today_day = _today(cfg, now)
    raw_ts, _ = latest_raw_event()
    hook_ts = max([t for t in (raw_ts, h.get("last_hook_event")) if t] or [None], key=lambda t: t or "")
    ago = {k: _ago_minutes(h.get(k), now) for k in ("last_tick", "last_tick_ok", "last_push", "last_commit")}
    return {
        "now": now.isoformat(timespec="seconds"), "day": today_day, "home": common.home(),
        "paused": os.path.exists(common.wl("PAUSED")),
        "hooks": {"last_event": hook_ts, "last_raw_event": raw_ts, "minutes_ago": _ago_minutes(hook_ts, now)},
        "tick": dict({"last_tick": h.get("last_tick"), "last_tick_ok": h.get("last_tick_ok"),
                      "minutes_ago": ago["last_tick"], "ok_minutes_ago": ago["last_tick_ok"]}, **_ticks(now)),
        "push": {"last_push": h.get("last_push"), "last_commit": h.get("last_commit"), "minutes_ago": ago["last_push"],
                 "error": h.get("last_push_error"), "remote_set": bool(cfg.get("github_remote"))},
        "slack": _slack(h, cfg),
        "mcp": _mcp(h, cfg, today_day),
        "models": _models(h, cfg, today_day),
        "today": h.get("today") if (h.get("today") or {}).get("day") == today_day else {"day": today_day},
        "warnings": list(h.get("warnings") or []) + [w for w in [_stale(h, now), _slow_tick(now)] if w],
        "errors_total": h.get("errors_total") or 0,
        "errors": recent_errors(h),
        "dashboard": server or {},
        "search": _search_stats(),
        "pr_sources": h.get("pr_sources") or [],
        "personal": _personal(cfg, now),
        "safety": _safety(cfg),
        "readiness": _readiness(cfg, now, h, server),
    }


def _readiness(cfg, now, h, server=None):
    """What you can do now (readiness.py), from saved state only, or None. Here and not in setup(), which starts programs."""
    try:
        from .. import readiness
        return _scrub(readiness.read(cfg, now, h, build=(server or {}).get("build_id"), reader=read_json_cached),
                      _ident_needles(cfg))
    except Exception:  # noqa: BLE001 - the rest of the page still shows
        return None


def _personal(cfg, now):
    """Your own sources' connections (profile.connections): the same answer Profile and My progress give, so Health
    never calls a source fine that the other pages say failed (or the other way round)."""
    try:
        from .. import profile
        c = profile.connections(cfg, now=now)
    except Exception:  # noqa: BLE001 - a broken ledger never takes the Health page down
        return {}
    return {"git": c["git"], "jira": c["jira"],
            "hosts": [dict(v, provider=k[0], instance=k[1]) for k, v in sorted(c["hosts"].items())]}


def _ticks(now):
    """The run records (.worklog/logs/ticks.jsonl): the last 10 and how the last hour's runs ended."""
    from .. import ticklog
    rec = ticklog.recent()
    hour = {}
    for r in rec:
        t = common.parse_ts(r.get("at"))
        if t and (now - t).total_seconds() < 3600:
            hour[r.get("outcome")] = hour.get(r.get("outcome"), 0) + 1
    return {"recent": rec[-10:], "last_hour": hour}


def _stale(h, now):
    try:
        from .. import ticklog
        return ticklog.stale_warning(h, now)
    except Exception:  # noqa: BLE001 - the rest of the page still shows
        return ""


def _slow_tick(now):
    try:
        from .. import ticklog
        return ticklog.slow_warning(now)
    except Exception:
        return ""


def _search_stats():
    try:
        from . import search
        return search.stats()
    except Exception:  # noqa: BLE001 — the health page shows the rest
        return None


# --------------------------------------------------------------------------- setup checklist

SETUP_TTL = 60.0
_setup_cache = {"at": 0.0, "home": None, "value": None}
_setup_lock = threading.Lock()
# doctor row -> (id, label, status when failing, fix kind, fix text). The fix is what the user runs.
_SETUP_ROWS = {
    "python": ("python", "Python 3.10+", "bad", "none", "Install Python 3.10 or newer with the py launcher, then reopen Claude Code"),
    "git": ("git", "Git", "bad", "none", "Install Git, then reopen Claude Code"),
    "claude": ("claude", "Claude Code CLI", "bad", "cli", "claude install"),
    "home": ("home", "Data home", "bad", "slash", "/cg:setup"),
    "config": ("config", "Configuration", "bad", "slash", "/cg:setup"),
    "hooks": ("hooks", "Session capture (hooks)", "bad", "claude",
              "Run /plugin, make sure the cg plugin is enabled, then start a new Claude Code session"),
    "last tick": ("tick", "Background tick", "warn", "slash", "/cg:setup"),
    "last push": ("push", "GitHub backup push", "warn", "slash", "/cg:doctor"),
    "runtime": ("runtime", "Stable runtime", "bad", "slash", "/cg:setup"),
    "task": ("task", "Scheduled task", "bad", "slash", "/cg:setup"),
    "recall skill": ("skill", "Recall skill", "bad", "slash", "/cg:setup"),
    "CLAUDE.md block": ("claude-md", "CLAUDE.md block", "bad", "slash", "/cg:setup"),
    "Slack": ("slack", "Slack (evening worklog DM)", "warn", "slash", "/cg:setup"),
    "Jira": ("jira", "Jira MCP", "warn", "slash", "/cg:setup"),
    "database MCP": ("database", "Database MCP", "warn", "slash", "/cg:setup"),
    "model spend": ("model-spend", "Model spend today", "warn", "none",
                    "Supersession and briefs resume tomorrow; raise budget.model_daily_usd in Settings to allow more"),
    "recent errors": ("errors", "Recent errors", "warn", "slash", "/cg:doctor"),
}
_MCP_ROLE = {"Slack": "slack", "Jira": "jira", "database MCP": "database"}


def _setup_item(row, mcp):
    name = row.get("name") or ""
    rid, label, failing, kind, text = _SETUP_ROWS.get(
        name, (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"), name, "warn", "slash", "/cg:doctor"))
    detail = row.get("detail") or ""
    status = "ok" if row.get("ok") else failing
    role = _MCP_ROLE.get(name)
    if role:
        st = (mcp or {}).get(role) or {}
        live = st.get("status")
        if not mcp:
            status = "warn"  # never checked: doctor without --fast (or /cg:setup) runs the live check
            kind, text = "slash", "/cg:doctor"
        elif live in ("missing", "unsupported") or (role == "slack" and st.get("state") == "off"):
            status = "off"
        elif live == "signed out" and role != "slack":
            kind, text = "claude", "Run /mcp in Claude Code and sign in to the %s server" % (st.get("server") or label)
        elif live in ("unreachable", "offline") and role != "slack":
            kind, text = "claude", "Start the %s server or check its URL, then run claude mcp list" % (
                st.get("server") or label)
    elif name == "last push" and row.get("ok") and "no GitHub remote" in detail:
        status = "off"
    if status == "ok":
        kind, text = "none", ""
    return {"id": rid, "label": label, "status": status, "detail": _cut(detail, 400), "fix": {"kind": kind, "text": text}}


def setup(max_age=SETUP_TTL):
    """A read-only setup checklist from doctor's fast mode (the cached MCP status; never `claude mcp list`).
    doctor still runs `git --version`, `claude --version` and the scheduled-task query, so the result is cached."""
    home = common.home()
    import time
    with _setup_lock:
        c = _setup_cache
        if c["value"] is not None and c["home"] == home and time.monotonic() - c["at"] < max_age:
            return c["value"]
    from .. import doctor
    from .. import setup as setupmod
    rows = doctor.run(probe=False)
    mcp = setupmod.cached_mcp_status()
    value = {"checked_at": common.now_iso(), "items": [_setup_item(r, mcp) for r in rows]}
    with _setup_lock:
        _setup_cache.update(at=time.monotonic(), home=home, value=value)
    return value


# --------------------------------------------------------------------------- change cursor

_cursor_cache = {"at": 0.0, "value": None}


def _watch_paths(cfg):
    day = _today(cfg)
    yield common.wl("health.json")
    yield common.hp("data", "calendar.json")
    yield workinbox.path()
    yield debugging.latest_path()
    from .. import teamnotes
    yield teamnotes.receipts_path()
    from .. import contextbudget
    yield contextbudget.path(day)
    yield common.hp("data", "catalog.json")
    yield common.hp("data", "db-schema", "_linkmap.json")
    yield common.hp("daily", day[:4], day[5:7], day + ".md")
    from .. import plugin
    yield plugin.mcp_status_cache()
    yield common.wl("cache", "setup-state.json")  # a setup that ended shows on the Setup page
    # the profile and progress pages: settings (identity, scope), suggestions, the evening Jira facts
    yield common.wl("config.json")
    yield common.wl("cache", "profile-candidates.json")
    from . import assignments
    yield from assignments.watch_paths(read_json_cached)
    yield common.wl("cache", "evidence-graph.sqlite")   # the Evidence Graph page refreshes when the index changes
    yield common.hp("data", "jira", "_evening", day + ".json")
    for d in (common.hp("data", "tickets"), common.hp("data", "timesheets"), common.hp("data", "qa-trace"),
              common.hp("data", "days", day[:4]), common.wl("raw", day), common.wl("raw", day, "time"),
              common.hp("data", "activity"), common.hp("data", "reflections"), common.hp("data", "pbc")):
        yield d
        for fn in _listdir(d):
            yield os.path.join(d, fn)
    troot = common.hp("tickets")
    for t in _listdir(troot):
        for fn in ("README.md", "requests.md", "db-flow.md", "queries.md"):
            yield os.path.join(troot, t, fn)


def changes(cfg=None, max_age=2.0):
    """An opaque cursor that moves whenever a file the dashboard reads changes."""
    import time
    now = time.monotonic()
    home = common.home()
    if _cursor_cache["value"] and _cursor_cache.get("home") == home and now - _cursor_cache["at"] < max_age:
        return {"cursor": _cursor_cache["value"]}
    cfg = cfg or common.load_config()
    h = hashlib.sha1()
    for p in _watch_paths(cfg):
        k = _stat_key(p)
        if k:
            h.update(("%s|%d|%d\n" % (p, k[0], k[1])).encode("utf-8", "replace"))
    value = h.hexdigest()[:16]
    _cursor_cache.update(at=now, value=value, home=home)
    return {"cursor": value}


# --------------------------------------------------------------------------- team sharing (read-only views)

def share_info(cfg=None):
    """What the Share dialog needs: the sections, levels, targets (each with its problem) and the default level."""
    from .. import share
    cfg = cfg or common.load_config()
    return {"sections": share.sections(), "levels": list(share.LEVELS), "default_level": share.default_level(cfg),
            "targets": [{k: t.get(k) for k in ("name", "kind", "path", "url", "branch", "default_level", "problem")}
                        for t in share.targets(cfg)],
            "never": list(share.NEVER)}


def share_preview(key, sections=None, level=None):
    """share.preview(): the bundle as it would be shared; writes nothing. {"error"} for a bad request."""
    from .. import share
    try:
        return share.preview(key, sections or None, level or None)
    except share.ShareError as e:
        return {"error": str(e)}


def team_notes():
    from .. import share, teamnotes
    cfg = common.load_config()
    opts = share._conf(cfg)
    notes = share.team_notes(cfg=cfg)
    destinations = []
    for t in share.targets(cfg):
        state = teamnotes.status(t) if not t["problem"] else {}
        destinations.append({"name": t.get("name"), "kind": t.get("kind"), "problem": t["problem"],
                             "last": state.get("last"), "error": state.get("error"),
                             "ready": not t["problem"] and share.readable(t)})
    return {"notes": [{k: n.get(k) for k in ("target", "key", "title", "level", "sections", "at", "by", "mine", "dir")}
                      for n in notes], "targets": [t["name"] for t in destinations if not t["problem"]],
            "destinations": destinations, "author": opts.get("author", ""),
            "auto_sync": opts.get("auto_sync") is True, "debug_hints": opts.get("debug_hints") is True}


def team_note(target, rel):
    from .. import share
    got = share.read_note(target, rel)
    if not got:
        return None
    return {"markdown": got["markdown"], "html_file": got["html"]}


# --------------------------------------------------------------------------- developer profile and progress

PROFILE_VALUES = ("profile.display_name", "profile.focus", "profile.role", "profile.technologies", "profile.timezone",
                  "profile.working_style", "profile.session_context", "progress.contribution_minutes",
                  "profile.tracking_start", "profile.backfill_days", "profile.include_tickets", "profile.bot_patterns",
                  "profile.celebrations", "profile.animations", "profile.reflection", "profile.repos",
                  "profile.jira_projects", "progress.exclude_globs", "progress.done_statuses", "jira_worklog.workdays")
PREVIEW_MAX = 8192


def _ident_needles(cfg):
    from .. import profile
    return profile.identity_strings(profile.load(cfg))


def _scrub(obj, needles):
    """`obj` with every needle masked (defence in depth: progress answers are built without them)."""
    if not needles:
        return obj
    from .. import profile
    if isinstance(obj, str):
        for n in needles:
            if n.lower() in obj.lower():
                obj = re.sub(re.escape(n), profile.mask(n), obj, flags=re.I)
        return obj
    if isinstance(obj, dict):
        return {k: _scrub(v, needles) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub(v, needles) for v in obj]
    return obj


def _account_row(a, show):
    login = a.get("login") or ""
    return {"provider": a.get("provider"), "instance": a.get("instance") or "", "id": show(a.get("id") or ""),
            "login": show(login) if "@" in login else login,
            "source": a.get("source") or "", "confirmed_at": a.get("confirmed_at") or "",
            "legacy": bool(a.get("legacy"))}


def profile_view(reveal=False, cfg=None):
    """The Profile page: who you are, what is confirmed, the suggestions with their provenance, the scope, the status
    per provider and how current the collected history is. Emails and account ids are masked unless `reveal`."""
    from .. import activity, profile, timesheet
    cfg = cfg if cfg is not None else common.load_config()
    p = profile.load(cfg)
    show = (lambda x: x) if reveal else profile.mask
    st = profile.status(cfg)
    cands = profile.read_candidates(cfg)
    if not reveal:
        cands = profile.masked_candidates(cands)
    values = {}
    for k in PROFILE_VALUES:
        if k == "jira_worklog.workdays":
            values[k] = timesheet.settings(cfg)["workdays"]
        elif k.startswith("progress."):
            values[k] = profile.progress_settings(cfg)[k.split(".", 1)[1]]
        else:
            values[k] = p["settings"][k.split(".", 1)[1]]
    sel = {common.norm_path(r) for r in p["settings"]["repos"] if isinstance(r, str)}
    watched = [{"path": r, "name": os.path.basename(str(r).rstrip("/\\")), "selected": common.norm_path(r) in sel}
               for r in cfg.get("watched_repos") or [] if isinstance(r, str) and r.strip()]
    collected, last = [], {"commits": "", "prs": ""}
    for r in p["repos"]:
        led = activity.load(r)
        name = os.path.basename(str(r).rstrip("/\\"))
        if led is None:
            collected.append({"repo": name, "state": "not collected yet"})
            continue
        if led.get("profile_sig") != st["signature"]:
            collected.append({"repo": name, "state": "updating for your changed profile"})
            continue
        c, pr = led.get("commits") or {}, led.get("prs") or {}
        collected.append({"repo": name, "state": "current", "commits": c.get("status"), "commits_at": c.get("scanned_at") or "",
                          "commits_why": c.get("why") or c.get("error") or "", "prs": pr.get("status"),
                          "prs_at": pr.get("fetched_at") or "", "prs_why": pr.get("why") or pr.get("error") or "",
                          "since": led.get("window_start") or ""})
        last["commits"] = max(last["commits"], c.get("scanned_at") or "")
        last["prs"] = max(last["prs"], pr.get("fetched_at") or "")
    state = read_json_cached(common.wl("state.json"))
    rec = state.get("profile_reconciled") if isinstance(state.get("profile_reconciled"), dict) else None
    # Masked and revealed rows must correspond even if the settings file was reordered between reads.
    accounts = [_account_row(a, show) for a in sorted(p["accounts"], key=profile.account_key)]
    if p["jira"] and p["jira"].get("legacy"):
        accounts.append(_account_row(p["jira"], show))
    extra = {}
    if reveal:  # what the page edits from: the setting exactly as stored (an edit never drops a field it didn't show)
        extra["accounts_raw"] = [a for a in p["settings"]["accounts"] if isinstance(a, dict)]
    return dict(extra, revealed=bool(reveal), display_name=p["display_name"], email=show(p["email"]),
                context=profile.context_text(cfg),
                aliases=[show(e) for e in p["aliases"]], accounts=accounts, status=st, candidates=cands, values=values,
                watched_repos=watched, ticket_prefixes=list(cfg.get("ticket_prefixes") or []), collected=collected,
                last=dict(last, commit_scan=state.get("last_commit_scan") or "", candidates=cands.get("at") or ""),
                reconciled={k: rec.get(k) for k in ("at", "archived", "restored", "unverified")} if rec else None)


def _akey(a):
    return (a["provider"], a["instance"], a.get("id") or "", (a.get("login") or "").lower())


def profile_preview(raw, cfg=None):
    """What a proposed profile change would do, before it is saved: -> (answer, http status). Reads only.
    `raw` is the JSON of the settings changes the page would PATCH."""
    from .. import activity, configstore, profile
    from .. import settings as S
    cfg = cfg if cfg is not None else common.load_config()
    if not raw or len(raw) > PREVIEW_MAX:
        return {"error": "Give the changes as JSON (at most %d characters)." % PREVIEW_MAX}, 400
    try:
        changes = json.loads(raw)
    except ValueError:
        return {"error": "The changes aren't valid JSON."}, 400
    if not isinstance(changes, dict) or not changes:
        return {"error": "Give at least one change."}, 400
    clean, errors = S.validate(changes)
    if errors:
        return {"ok": False, "fields": errors}, 200
    new = json.loads(json.dumps(cfg))
    for k, v in clean.items():
        configstore.set_key(new, k, v)
    # Personal details don't change ownership. Reviewing them shouldn't scan every ledger and ticket.
    context = _scrub(profile.context_text(new), _ident_needles(cfg))
    enabled = profile.settings(new)["session_context"]
    if clean.keys() <= {"profile.display_name", "profile.role", "profile.focus", "profile.technologies",
                       "profile.working_style", "profile.session_context", "profile.email"}:
        notes = []
        if "profile.email" in clean:
            address = profile.mask(profile.norm_email(clean["profile.email"]))
            notes.append(("Jira account lookups will use %s." % address if address else
                          "The primary email for Jira account lookups will be cleared.") +
                         " Your confirmed commit emails stay the same.")
        return {"ok": True, "keys": sorted(clean), "signature_changes": False,
                "context": context, "session_context": enabled,
                **{k: {"added": [], "removed": []} for k in ("aliases", "accounts", "repos")},
                "tickets": {"entering": [], "leaving": []}, "leaving": {"commits": 0, "prs": 0}, "notes": notes}, 200
    old_p, new_p = profile.load(cfg), profile.load(new)
    old_pol, new_pol = profile.Policy(cfg, old_p), profile.Policy(new, new_p)
    m = profile.mask
    notes = []
    a_add = [e for e in new_p["aliases"] if e not in old_p["aliases"]]
    a_del = [e for e in old_p["aliases"] if e not in new_p["aliases"]]
    olda = {_akey(a): a for a in old_p["accounts"] + ([old_p["jira"]] if old_p["jira"] else [])}
    newa = {_akey(a): a for a in new_p["accounts"] + ([new_p["jira"]] if new_p["jira"] else [])}
    acc_add = [_account_row(a, m) for k, a in newa.items() if k not in olda]
    acc_del = [_account_row(a, m) for k, a in olda.items() if k not in newa]

    def name(r):
        return os.path.basename(str(r).rstrip("/\\"))
    old_repos = {common.norm_path(r): r for r in old_p["repos"]}
    new_repos = {common.norm_path(r): r for r in new_p["repos"]}
    repos_in = sorted(name(r) for k, r in new_repos.items() if k not in old_repos)
    repos_out = sorted(name(r) for k, r in old_repos.items() if k not in new_repos)
    # what is counted now and would leave: a repository out of scope, every commit when no email is left, the PRs of
    # an account that is removed or changed; commits of a removed email are found by their recorded author
    commits_out = prs_out = 0
    for k, r in old_repos.items():
        led = activity.load(r) or {}
        items = (led.get("commits") or {}).get("items") or {}
        if k not in new_repos or not new_p["aliases"]:
            commits_out += sum(1 for it in items.values() if it.get("state") == "counted")
        info = led.get("repo") or {}
        prov, inst = info.get("provider"), info.get("instance")
        oa = {profile.account_key(a) for a in old_pol.accounts(prov, inst)} if prov else set()
        na = {profile.account_key(a) for a in new_pol.accounts(prov, inst)} if prov else set()
        pitems = ((led.get("prs") or {}).get("items") or {}).values()
        if k not in new_repos or (oa and not na):
            prs_out += len(list(pitems))
        elif oa - na:  # only the PRs attributed to a removed account leave; another account's stay
            gone = oa - na
            prs_out += sum(1 for p in pitems if (tuple(p.get("by") or ()) in gone) or (not p.get("by") and len(oa) == 1))
    d = common.hp("data", "tickets")
    if a_del and new_p["aliases"]:
        gone, shas = set(a_del), set()
        for fn in _listdir(d):
            tk = read_json_cached(os.path.join(d, fn)) if fn.endswith(".json") else None
            for sha, c in ((tk or {}).get("commits") or {}).items() if isinstance(tk, dict) else ():
                if str(c.get("ae") or "").lower() in gone:
                    shas.add(sha)
        commits_out += len(shas)
    if a_del:
        notes.append("Commits authored by %s leave your counts, worklog and tickets: archived, not deleted, and adding "
                     "the email back restores them." % ", ".join(m(e) for e in a_del))
    if a_add:
        notes.append("Commits by %s from your history window (%s) are collected on the next background run, within "
                     "about 5 minutes." % (", ".join(m(e) for e in a_add), profile.coverage(new)["label"]))
    if acc_add:
        notes.append("PRs and tickets of an added account appear after the next refresh: PRs are read hourly, Jira "
                     "assignees with the next ticket card reads.")
    t_in, t_out = [], []
    for fn in _listdir(d):
        if not fn.endswith(".json"):
            continue
        key = fn[:-5]
        tk = read_json_cached(os.path.join(d, fn))
        if not isinstance(tk, dict):
            continue
        a, b = old_pol.ticket_current(key, tk), new_pol.ticket_current(key, tk)
        if a and not b:
            t_out.append(key)
        elif b and not a:
            t_in.append(key)
    old_s, new_s = profile.settings(cfg), profile.settings(new)
    if old_s["timezone"] != new_s["timezone"] or cfg.get("day_starts_at") != new.get("day_starts_at"):
        notes.append("Days are counted again in the new time zone, so a late commit can move to another day.")
    if (old_s["tracking_start"], old_s["backfill_days"]) != (new_s["tracking_start"], new_s["backfill_days"]):
        notes.append("History is collected %s from now on; records say so." % profile.coverage(new)["label"])
    sig_change = profile.signature(cfg) != profile.signature(new)
    if sig_change:
        notes.append("Your progress numbers are rebuilt from the evidence for the new profile; until then they show as "
                     "updating, never as the old numbers.")
    return {"ok": True, "keys": sorted(clean), "signature_changes": sig_change,
            "context": context, "session_context": enabled,
            "aliases": {"added": [m(e) for e in a_add], "removed": [m(e) for e in a_del]},
            "accounts": {"added": acc_add, "removed": acc_del},
            "repos": {"added": repos_in, "removed": repos_out},
            "tickets": {"entering": sorted(t_in), "leaving": sorted(t_out)},
            "leaving": {"commits": commits_out, "prs": prs_out}, "notes": notes}, 200


def _progress_day(s, name):
    if not s:
        return None
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        raise ValueError("%s must be YYYY-MM-DD" % name)
    _dt.date.fromisoformat(s)
    return s


def _home_overview(ctx, day, actions):
    """One day's saved minutes, two follow-ups and a time to reconsider the view.
    Never compose a draft or scan activity history on the Today path.
    """
    from .. import timesheet
    cfg, now = ctx.cfg, ctx.now.astimezone()
    start, end = common.day_bounds(day, cfg)
    try:
        review = common.workday_instant(day, timesheet.settings(cfg)["send_at"], cfg) - _dt.timedelta(hours=1)
    except (TypeError, ValueError, OverflowError):
        review = common.workday_instant(day, "19:00", cfg)
    saved = day_data(day) or {}

    def minutes(data, field):
        rows = data.get(field) if isinstance(data, dict) else None
        if not isinstance(rows, dict):
            return {}
        return {k: v["minutes"] for k, v in rows.items()
                if isinstance(v, dict) and isinstance(v.get("minutes"), int) and v["minutes"] > 0}

    tracked = minutes(saved, "tickets")
    total = sum(tracked.values()) + sum(minutes(saved, "other").values())
    phase = "focus" if total else "home"
    if total and (saved.get("closed") or review <= now < end):
        phase = "evening"
    upcoming = [t for t in (review, end) if t > now]
    result = {"phase": phase, "minutes": total,
              "refresh_in": max(1, (min(upcoming) - now).total_seconds()) if upcoming else None}
    if phase == "evening":
        visible = {t["key"]: t["title"] for t in ctx.tickets() if t["key"] in tracked}
        result["worked"] = [{"key": k, "title": visible[k], "minutes": tracked[k]}
                            for k in sorted(visible, key=tracked.get, reverse=True)[:3]]
    else:
        # Titles and destinations only. The full queue, commands and reasons stay on demand.
        follow = actions[1:3]
        keys = {a.get("ticket") for a in follow}
        titles = {t["key"]: t["title"] for t in ctx.tickets() if t["key"] in keys}
        result["next"] = [dict({key: a[key] for key in ("ticket", "kind", "url", "stale") if key in a},
                               title=titles.get(a.get("ticket"), "")) for a in follow]
        if phase == "home":
            previous = day_data((start.date() - _dt.timedelta(days=1)).isoformat())
            result["yesterday"] = sum(sum(minutes(previous, field).values()) for field in ("tickets", "other"))
    return result


def home(view="", cfg=None, now=None):
    """One suggestion on first paint. Only explicit requests return the queue or active tickets."""
    from .. import progress as P
    cfg = cfg if cfg is not None else common.load_config()
    now = now or common.now()
    if view == "tickets":
        from . import assignments
        return _scrub(assignments.view(cfg, now), _ident_needles(cfg))

    ctx = P.Ctx(cfg, now, with_history=False)
    na = P.next_actions(ctx)
    status = P.status_line(ctx, ctx.today)
    status.pop("items", None)
    actions = na["actions"]
    alerts, away = [], []
    if view == "actions":
        # Tell the user which alerts were excluded without sending someone else's alert text.
        for t in ctx.tickets():
            if not t["alerts"]:
                continue
            state = t["ownership"].get("state")
            if state in ("other", "reassigned"):
                away.append(t["key"])
            else:
                alerts.append({"key": t["key"], "alerts": t["alerts"]})
    else:
        actions = actions[:1]
        if not actions and not na["day_off"] and status["state"] != "setup":
            # As on the Tickets page, unassigned delivery alerts are eligible, reassigned ones are not.
            for t in ctx.tickets():
                if t["alerts"] and t["ownership"].get("state") not in ("other", "reassigned"):
                    actions = [{"kind": "delivery", "ticket": t["key"], "text": t["alerts"][0]["text"],
                                "why": "A delivery alert on this ticket", "url": ""}]
                    break
    key = actions[0].get("ticket") if actions else None
    title = next((t["title"] for t in ctx.tickets() if t["key"] == key), "") if key else ""
    out = {"day": _today(cfg, now), "status": status, "title": title,
           "next_actions": {**na, "actions": actions}, "tickets": alerts, "away": away}
    if not view:
        if not na["day_off"] and releases_enabled(cfg):
            from .. import personalrelease
            gaps = personalrelease.alerts(cfg, now)
            if gaps:
                out["commit_due"] = gaps
            urgent = [t["key"] for t in ctx.tickets() if t["ownership"].get("current")
                      and any(m["kind"] in ("task", "deadline") and m["severity"] == "alert"
                              for m in t["reminders"])]
            if urgent:
                out["release_due"] = {"count": len(urgent), "tickets": urgent[:5]}
        try:
            hint = debugging.latest(cfg, now)
            if hint:
                out["debugging"] = hint
        except (OSError, TypeError, ValueError, AttributeError, KeyError, RecursionError):
            pass  # optional derived data must never prevent Today from opening
        if not na["day_off"] and status["state"] != "setup":
            out["overview"] = _home_overview(ctx, out["day"], na["actions"])
        # Preserve the count for older clients. Current clients open the inbox via More.
        inbox = read_json_cached(workinbox.path())
        if isinstance(inbox, dict) and isinstance(inbox.get("items"), list):
            out["inbox_open"] = sum(isinstance(t, dict) and not t.get("done_at") for t in inbox["items"])
    expiries = [a["expires_in"] for t in ctx.tickets() for a in t["alerts"] if "expires_in" in a]
    if expiries:
        out["delivery_expires_in"] = min(expiries)
    return _scrub(out, _ident_needles(cfg))


def progress(kind, arg=None, cfg=None, now=None, *, start=None, period="quarter"):
    """The /api/progress* answers (progress.py), with your identity never in them. kind: day | week | calendar |
    records | wins | pbc. Raises ValueError for a bad date, month or range."""
    from .. import progress as P
    cfg = cfg if cfg is not None else common.load_config()
    if kind == "day":
        from .. import teamnotes
        out = P.today(cfg, now, _progress_day(arg, "date"))
        out["team_shares"] = teamnotes.contributions(cfg, out["date"], out["date"])
    elif kind == "week":
        out = P.week(cfg, _progress_day(arg, "date"), now)
    elif kind == "calendar":
        if arg and not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", arg):
            raise ValueError("month must be YYYY-MM")
        out = P.month(cfg, arg or None, now)
    elif kind == "records":
        out = P.records_answer(cfg, now)
    elif kind == "wins":
        out = P.weekly_wins(cfg, _progress_day(arg, "date"), now)
    elif kind == "pbc":
        from .. import pbc
        out = pbc.report(cfg, start, arg, now, period)
    else:
        raise ValueError("unknown progress view")
    return _scrub(out, _ident_needles(cfg))
