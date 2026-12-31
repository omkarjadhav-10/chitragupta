"""Team destinations, background refresh, local publication receipts and bounded hook hints."""
import hashlib
import json
import os
import time

from . import bugmatch, common, profile, share
from .safety import log, paths

INTERVAL = 900
HINT_LIMIT = 200


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def destination(t):
    branch = (t.get("branch") or "main") if t.get("kind") == "git" else None
    return _digest([t.get("name"), t.get("kind"), t.get("url"), branch, t.get("path")])


def lock_path(t):
    return common.wl("locks", "share-" + t["name"].lower() + ".lock")


def status_path(t):
    return common.wl("cache", "team-" + destination(t) + ".json")


def receipts_path():
    return common.hp("data", "team-publications.json")


def record(t, cfg, result, now):
    """Only the local publisher can create a receipt. A name in a teammate's README proves nothing."""
    try:
        with paths.file_lock(common.wl("locks", "team-publications.lock"), timeout=2):
            path = receipts_path()
            items = common.read_json(path, {}, strict=True)
            if not isinstance(items, dict) or common.path_mark(path):
                return False
            rel = "/".join([share.SHARE_DIR, result["key"], os.path.basename(result["path"])])
            items[_digest([destination(t), rel])] = {"key": result["key"], "date": profile.day_of(now, cfg),
                                                     "target": destination(t), "dir": rel}
            common.write_json(path, items)
            return True
    except (OSError, ValueError, common.Unreadable, log.Blocked):
        return False  # The share already succeeded. Never retry a push just to repair a receipt.


def contributions(cfg, start, end):
    """One row per ticket. Revisions and multiple targets are not separate contributions."""
    rows = common.read_json(receipts_path())
    if not isinstance(rows, dict) or not rows:
        return []
    from .dashboard import api
    scope = api.scope_index(cfg)
    # Do not touch network folders to render Progress.
    destinations = {destination(t): t.get("name") for t in (share._conf(cfg).get("targets") or [])
                    if isinstance(t, dict)}
    by_key = {}
    for item in rows.values():
        if not isinstance(item, dict):
            continue
        key, day = item.get("key"), item.get("date")
        if (not isinstance(key, str) or not share.KEY_RE.fullmatch(key) or not isinstance(day, str)
                or not start <= day <= end or (scope.get(key) or {}).get("basis") not in ("current", "history")):
            continue
        if not isinstance(item.get("target"), str) or not isinstance(item.get("dir"), str):
            continue
        if key not in by_key or day > by_key[key]["date"]:
            by_key[key] = {"key": key, "date": day, "target": destinations.get(item.get("target")),
                           "dir": item.get("dir")}
    return sorted(by_key.values(), key=lambda r: (r["date"], r["key"]), reverse=True)


def status(t):
    data = common.read_json(status_path(t))
    return data if isinstance(data, dict) else {}


def _pull(t, cfg):
    """A scheduled read may fast-forward a clean clone only. Never merge divergent work or push."""
    deadline = time.monotonic() + 32
    _, runner = share.ensure_clone(t, cfg, timeout=12)

    def run(args):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        return runner(args, timeout=min(12, remaining))

    branch = t["branch"]
    rc, dirty, _ = run(["status", "--porcelain"])
    if rc or dirty.strip():
        return "Local changes need attention. Check the dedicated share clone before syncing."
    rc, remote, _ = run(["ls-remote", "--heads", "origin", branch])
    if rc:
        return "Cannot reach the repository. Check network access and Git credentials."
    if not remote.strip():
        return None if run(["rev-parse", "--verify", "-q", "HEAD"])[0] else "Check the remote branch name."
    if run(["fetch", "-q", "origin", branch])[0]:
        return "Fetch failed. Check the repository URL, branch and Git access."
    if run(["merge", "--ff-only", "-q", "origin/" + branch])[0]:
        return "Cannot fast-forward. Check the local share clone for diverging commits."
    return None


def sync(t, cfg):
    """Explicit refresh and the tick share this lock with publishing. No raw Git errors in state."""
    previous = status(t)
    try:
        with paths.file_lock(lock_path(t)):
            problem = None
            try:
                if t["kind"] == "git":
                    problem = _pull(t, cfg)
                elif not os.path.isdir(t["path"]):
                    problem = "The folder is unavailable. Check your sync client."
            except (share.ShareError, OSError, log.Blocked):
                problem = "Check access, URL and branch. Use a new destination name if you changed repositories."
            now = common.now_iso()
            state = {"last": previous.get("last") if problem else now, "attempt": now, "error": problem}
            common.write_json(status_path(t), state)
    except TimeoutError:
        return {"ok": False, "error": "This destination is busy. Try again shortly."}
    return {"ok": not problem, **state}


def tick(cfg):
    options = share._conf(cfg)
    if options.get("auto_sync") is True:
        due = []
        for t in share.targets(cfg):
            if t["problem"] or t["kind"] != "git":
                continue
            last = common.parse_ts(status(t).get("attempt"))
            age = (common.now() - last).total_seconds() if last else float("inf")
            if age >= INTERVAL or age < 0:
                due.append((age, t))
        if due:
            sync(max(due, key=lambda item: item[0])[1], cfg)
    if options.get("debug_hints") is True:
        index_hints(cfg)


def hints_path():
    return common.wl("cache", "team-hints.json")


def _scope(cfg):
    return _digest(share._conf(cfg).get("targets", []))


def _terms(sig):
    # Hash individual terms so the cache contains neither shared prose nor diagnostic strings.
    return [[_digest(word)[:16] for word in part] for part in (sig.codes, sig.words)]


def index_hints(cfg):
    """Only outside hooks. Limit both source bytes and per-note symptom signatures."""
    from .teamsearch import passages
    rows = []
    for note in share.team_notes(cfg=cfg)[:HINT_LIMIT]:
        lines = passages(note, limit=65536)
        terms = []
        for kind, line in [("Title", note["title"]), *lines]:
            if kind not in ("Title", "Summary", "Root cause", "Findings", "Error", "Errors", "Repro and tests"):
                continue
            sig = bugmatch.signature(line[:512])
            if sig.codes or len(sig.words) >= 2:
                terms.append(_terms(sig))
            if len(terms) >= 6:
                break
        if terms:
            rows.append({"target": note["target"], "dir": note["dir"], "key": note["key"], "terms": terms})
    common.write_json(hints_path(), {"scope": _scope(cfg), "rows": rows})


def matches(query, cfg, current):
    """Hook path. No target enumeration, model calls, network or writes."""
    if share._conf(cfg).get("debug_hints") is not True:
        return []
    index = common.read_json(hints_path())
    if not isinstance(index, dict) or index.get("scope") != _scope(cfg):
        return []
    codes, words = _terms(query)
    hashed = bugmatch.Signature(tuple(codes), tuple(words))
    ranked = []
    for row in index.get("rows", [])[:HINT_LIMIT]:
        if row["key"] == current or not share.KEY_RE.fullmatch(row["key"]):
            continue
        score, reason = max((bugmatch.similarity(hashed, bugmatch.Signature(tuple(c), tuple(w)))
                             for c, w in row["terms"]), default=(0, ""))
        if score and (words or bugmatch.similarity(query, query)[0]):
            ranked.append((score, {**{k: row[k] for k in ("key", "dir", "target")},
                                   "reason": reason, "scope": index["scope"]}))
    result = {}
    for _, ref in sorted(ranked, key=lambda pair: -pair[0]):
        result.setdefault(ref["key"], ref)
    return list(result.values())[:2]


def recall(ref, cfg):
    """Re-open the selected note for Today, never trust cached prose or an old destination."""
    from .teamsearch import passages
    if share._conf(cfg).get("debug_hints") is not True or ref.get("scope") != _scope(cfg):
        return None
    if not isinstance(ref.get("key"), str) or not share.KEY_RE.fullmatch(ref["key"]):
        return None
    note = share.read_note(ref["target"], ref["dir"], cfg)
    if not note:
        return None
    lines = passages(text=note["markdown"][:65536])

    def first(kind):
        return next((bugmatch.display_text(s) for k, s in lines if k == kind), "")

    return {"key": ref["key"], "target": ref["target"], "dir": ref["dir"], "reason": ref["reason"],
            "symptom": first("Errors") or first("Error") or first("Summary") or first("Findings") or "Shared investigation",
            "cause": first("Root cause"), "fix": first("Fix"), "confidence": "team note, verify locally"}
