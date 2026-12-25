"""Per-ticket Jira evidence for worklog attribution: how one `jira-worklog-tickets` read (mcpjobs.jira_worklog_tickets)
is validated, merged with what was verified before, and decoded again.

Pure functions over tool results and data/jira/_worklog/tickets.json: no model, MCP or network call, and the only write
is the one-time backup of an older record (backup). The rules:

  * A ticket's history is verified by its own changelog entry only. A key the answer leaves out, a failed batch or a
    truncated one changes nothing that was verified before, and never extends the time it was verified through.
  * The status and owner shown now never stand in for the ones verified earlier (`status` / `owner` beside
    `verified_status` / `verified_owner`).
  * A search is `complete` only on the provider's own evidence (search_coverage). Anything else keeps the rows it
    returned and the last complete time, and proves nothing about tickets it did not return.
  * A ticket counts from its creation. A missing or unusable creation time is a state of its own, never "always".
  * Evidence belongs to the source, instance and accounts it was read for (`source_key`), and a search also to the
    projects and statuses (`scope_key`). What no longer fits is kept under `retained`, for display only.

The record (v 2). The fields the version-1 reader (worklogattr.Evidence) knows stay where they were, as a view derived
from the evidence that is conservative for it (legacy_issue); everything new is beside them:

  read_at            the time of the last complete search (v 1: of the last good read)
  last_attempt_at, last_complete_at, coverage {state complete|partial|failed, reasons [code], detail, at, rows, total,
  limit, proof}      the latest attempt, and the last complete search in this scope
  scope_key, source_key                              opaque digests, compared only for equality
  selected_keys      the tickets whose changelog was asked for, in the caller's order
  histories          {requested, verified, missing, deferred}: this read's outcome for the next selection
  issues {KEY: {…v 1 fields…, evidence}}, retained {KEY: {reason, seen_at, retained_at, evidence}}

evidence: issue_id, scope_key, source_key, first_observed_at, observed_at, status {name, id}, owner {id, state, mine},
created_at, created_state (verified | missing | invalid | future), last_verified_at, verified_from (changelog |
legacy), verified_status, verified_owner, status_history [{at, from, to, from_id, to_id}], assignee_history [{at,
from_id, to_id}], history_state (verified | verified_empty | omitted | failed | truncated | not_requested: the latest
answer about it), history_reason, history_checked_at. `last_verified_at` alone says how far the history reaches.
"""
import datetime as _dt
import hashlib
import json
import os
import re

from . import common

V = 2
SEARCH_FIELDS = "status,assignee,created"
MAX_KEYS = 40       # tickets whose changelog one read asks for
RETAIN_DAYS = 30    # how long a ticket no read returned any more is kept
SKEW_S = 300        # clock difference accepted between Jira and this machine
KEY_RX = re.compile(r"[A-Z][A-Z0-9_]{0,19}-\d{1,7}")
VERIFIED = ("verified", "verified_empty")
# What is verified about a ticket, and the latest answer about it: carried from read to read until verified again.
CARRIED = ("last_verified_at", "verified_from", "verified_status", "verified_owner", "status_history",
           "assignee_history", "history_state", "history_reason", "history_checked_at")
EVIDENCE = ("issue_id", "scope_key", "source_key", "first_observed_at", "observed_at", "status", "owner", "created_at",
            "created_state") + CARRIED
NOT_CREATED = "not created yet"  # the v 1 view's status before the creation time: never a configured status
UNASSIGNED = "Unassigned"        # mcp-atlassian: {"display_name": "Unassigned"} for a ticket without an assignee
_ERRORS = ("error", "errors", "errorMessages", "error_messages", "warningMessages", "warnings", "truncated")
_ZONED = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}) (\S.*)")
_OFFSET = re.compile(r"(?:Z|[+-]\d{2}:?\d{2})$")
_UTC = ("utc", "gmt", "coordinated universal time")

REASONS = {
    "provider_error": "Jira answered with an error or a warning", "continuation": "more rows follow this page",
    "not_last": "Jira says this is not the last page", "total_mismatch": "the total differs from the rows returned",
    "capped": "the page is full, so more tickets may match", "unproven": "nothing in the answer says it is complete",
    "malformed": "a row could not be read", "duplicate": "a ticket was returned twice",
    "offset": "the page does not start at the first row", "repeated": "the search ran more than once",
    "requested_absent": "none of the tickets asked for by key was returned"}


def _iso(t):
    return t.isoformat(timespec="seconds")


def parse_moment(value):
    """An aware local datetime from a Jira timestamp that says its zone, else None: ISO with an offset or Z, or
    mcp-atlassian's "2026-11-04 14:00:00 CET" (its own machine's zone by name: accepted for UTC and for this
    machine's zone at that time only)."""
    if not isinstance(value, str):
        return None
    s = value.strip()
    if _OFFSET.search(s) and "T" in s or re.search(r"\d ?[+-]\d{2}:?\d{2}$", s):
        return common.parse_ts(re.sub(r" (?=[+-]\d{2}:?\d{2}$)", "", s))
    m = _ZONED.fullmatch(s)
    if not m:
        return None
    try:
        naive = _dt.datetime.fromisoformat("%s %s" % m.group(1, 2))
        zone = m.group(3).strip().lower()
        if zone in _UTC:
            return naive.replace(tzinfo=_dt.timezone.utc).astimezone()
        for fold in (0, 1):  # the repeated hour of a clock change: the name says which one
            t = naive.replace(fold=fold).astimezone()
            if (t.tzname() or "").lower() == zone:
                return t
    except (ValueError, OSError, OverflowError):
        pass
    return None


# --------------------------------------------------------------------------- scope

def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=True).encode("utf-8")).hexdigest()[:24]


def scope(cfg):
    """What evidence read now is bound to: {"ids": your confirmed accounts on the resolved Jira instance, "source_key",
    "scope_key"}. The keys are digests, so the record names no server, instance or project."""
    from . import jiraserver, profile, worklogattr
    pol = profile.Policy(cfg or {})
    src = jiraserver.resolve(cfg or {})
    inst = src.get("instance") or ""
    ids = sorted({str(a["id"]).strip() for a in pol.accounts("jira") if a.get("id") and
                  (not inst or not a.get("instance") or a["instance"] == inst)})
    s = worklogattr.settings(cfg)
    source = [src.get("source"), inst, ids]
    return {"ids": ids, "source_key": _digest([V, source]),
            "scope_key": _digest([V, source, sorted(set(pol.p["projects"])), sorted(s["dev_statuses"]),
                                  sorted(s["completed_statuses"])])}


# --------------------------------------------------------------------------- the keys one batch asks for

def select_keys(priority, eligible=(), limit=MAX_KEYS, allowed=None):
    """The tickets of one changelog batch, in order: `priority` first, then `eligible`, each once, at most `limit`
    (never over MAX_KEYS). A set has no order, so it is sorted; any other iterable keeps the caller's. `allowed`:
    callable(key), your project scope. -> {"selected": [...], "deferred": [the rest, still in order]}"""
    seen = []
    for keys in (priority, eligible):
        for k in sorted(str(x) for x in keys) if isinstance(keys, (set, frozenset)) else keys or ():
            k = str(k or "").strip().upper()
            if KEY_RX.fullmatch(k) and k not in seen and (allowed is None or allowed(k)):
                seen.append(k)
    n = max(0, min(int(limit), MAX_KEYS))
    return {"selected": seen[:n], "deferred": seen[n:]}


# --------------------------------------------------------------------------- the calls

def _same(value, want):
    if isinstance(want, int):
        return str(value).strip() == str(want)
    return str(value or "").strip() == want


def _names(value):
    rows = value if isinstance(value, list) else str(value or "").split(",")
    return [str(x).strip() for x in rows if str(x).strip()]


def call_matches(inp, want, listed=()):
    """The call's captured arguments are exactly `want` (`listed`: comma-separated ones, compared as sets). An extra
    argument could narrow the answer; a start at the first row is the default and changes nothing."""
    if not isinstance(inp, dict):
        return False
    extra = {k: v for k, v in inp.items() if k not in want and v not in (None, "", []) and not (
        k == "start_at" and str(v) == "0")}
    return not extra and all(k in inp and (sorted(_names(inp[k])) == sorted(_names(v)) if k in listed else
                                           _same(inp[k], v)) for k, v in want.items())


# --------------------------------------------------------------------------- the search

def _first(d, *names):
    return next((d[n] for n in names if n in d), None)


def search_coverage(page, limit):
    """What one jira_search page proves about being the whole result -> (reasons, proof). Complete needs the provider's
    word: a total equal to the rows, isLast, or mcp-atlassian's cloud answer (total -1: Jira gives none there, and a
    token when more follows) on a page that isn't full. A contradiction between them is never resolved in favour."""
    n = len(page["issues"])
    total, last, start = page.get("total"), _first(page, "isLast", "is_last"), _first(page, "start_at", "startAt")
    size = _first(page, "max_results", "maxResults")
    if isinstance(size, int) and not isinstance(size, bool) and size > 0:
        limit = min(limit, size)
    why, proof = [], None
    if any(page.get(k) for k in _ERRORS) or page.get("success") is False:
        why.append("provider_error")
    if _first(page, "nextPageToken", "next_page_token"):
        why.append("continuation")
    if last is not None and last is not True:
        why.append("not_last")
    if start not in (None, 0, -1):
        why.append("offset")
    if total is None or total == -1 and not isinstance(total, bool):
        if last is True:
            proof = "is_last"
        elif n >= limit:
            why.append("capped")
        elif total is None:
            why.append("unproven")
        else:
            proof = "no_token"
    elif isinstance(total, bool) or not isinstance(total, int) or total != n:
        why.append("total_mismatch")
    else:
        proof = "total"
    return why, proof


def read_search(page, limit):
    """One jira_search result -> (rows, reasons, proof), or None when it is not a search result. rows: [{"key", "id",
    "issue"}], each a well-formed row with a status; a ticket returned twice is no evidence at all."""
    from . import mcpjobs, release
    if not isinstance(page, dict) or not isinstance(page.get("issues"), list):
        return None
    why, proof = search_coverage(page, limit)
    rows, twice = {}, set()
    for iss in page["issues"]:
        key = str(iss.get("key") or "").strip().upper() if isinstance(iss, dict) else ""
        if not KEY_RX.fullmatch(key) or not mcpjobs._status_name(release._getter(iss)[0]("status")):
            why.append("malformed")
            continue
        iid = str(iss.get("id") or "").strip()
        clash = {k for k, r in rows.items() if k == key or iid and r["id"] == iid}
        if clash or key in twice:
            twice |= clash | {key}
            why.append("duplicate")
            continue
        rows[key] = {"key": key, "id": iid, "issue": iss}
    return [r for k, r in rows.items() if k not in twice], list(dict.fromkeys(why)), None if why else proof


def coverage(state, at, reasons=(), proof=None, rows=0, total=None, limit=None, detail=None):
    text = detail or "; ".join(REASONS.get(r, r) for r in reasons)
    return {"state": state, "at": at, "reasons": list(reasons), "detail": common.truncate(str(text), 300),
            "proof": proof, "rows": rows, "total": total if isinstance(total, int) and total >= 0 else None,
            "limit": limit}


# --------------------------------------------------------------------------- one ticket's fields

def _creation(value, now):
    """(created_at, created_state) of the raw field."""
    from . import mcpjobs
    value = mcpjobs.field_value(value)
    if value in (None, ""):
        return None, "missing"
    t = parse_moment(value)
    if t is None:
        return None, "invalid"
    if t > now + _dt.timedelta(seconds=SKEW_S):
        return None, "future"
    return _iso(t), "verified"


def _status(value):
    from . import mcpjobs
    value = mcpjobs.field_value(value)
    d = value if isinstance(value, dict) else {}
    return {"name": mcpjobs._status_name(value), "id": str(d.get("id") or "")}


def _owner(present, value, sc, pol):
    """{"id", "state": assigned | unassigned | unknown, "mine": True | False | None}. Account ids only."""
    from . import mcpjobs
    p = mcpjobs.field_value(value)
    if not present:
        return {"id": None, "state": "unknown", "mine": None}
    if not p or isinstance(p, dict) and p.get("display_name") == UNASSIGNED and not any(
            p.get(k) for k in ("account_id", "accountId", "name", "key", "email")):
        return {"id": None, "state": "unassigned", "mine": False}
    aid = str(p.get("account_id") or p.get("accountId") or "").strip() if isinstance(p, dict) else ""
    return {"id": aid or None, "state": "assigned", "mine": aid in sc["ids"] if aid else pol.person_mine(p)}


# --------------------------------------------------------------------------- histories

class _Bad(Exception):
    def __init__(self, state, reason):
        super().__init__(reason)
        self.state, self.reason = state, reason


def _item(it, *names):
    return str(_first({k: v for k, v in it.items() if v not in (None, "")}, *names) or "")


def _entry(entry, now):
    """The status and assignee changes of one changelog entry, oldest first, as (moment, row); _Bad when any part of it
    can't be trusted to be whole."""
    logs = entry.get("changelogs")
    if not isinstance(logs, list) or entry.get("error"):
        raise _Bad("failed", "malformed")
    total = entry.get("total")
    if entry.get("truncated") or _first(entry, "isLast", "is_last") is False or \
            _first(entry, "nextPageToken", "next_page_token") or isinstance(total, int) and total > len(logs):
        raise _Bad("truncated", "provider_truncated")
    out = {"status": [], "assignee": []}
    for h in logs:
        items = h.get("items") if isinstance(h, dict) else None
        if not isinstance(h, dict) or items is not None and not isinstance(items, list) or \
                any(not isinstance(i, dict) for i in items or []):
            raise _Bad("failed", "malformed")
        for it in items or []:
            field = str(it.get("field") or "").strip().lower()
            if field not in out:
                continue
            t = parse_moment(h.get("created"))
            if t is None:
                raise _Bad("failed", "undated_change")
            if t > now + _dt.timedelta(seconds=SKEW_S):
                raise _Bad("failed", "future_change")
            row = {"at": _iso(t), "from_id": _item(it, "from_id", "from"), "to_id": _item(it, "to_id", "to")}
            if field == "status":
                row.update({"from": _item(it, "from_string", "fromString"), "to": _item(it, "to_string", "toString")})
                if not (row["to"] or row["to_id"]):
                    raise _Bad("failed", "malformed")
            else:
                row = {k: v or None for k, v in row.items()}
            out[field].append((t, row))
    return {f: [r for _, r in sorted(rows, key=lambda p: p[0])] for f, rows in out.items()}


def read_histories(changes, requested, ids, now):
    """One jira_batch_get_changelogs result -> {KEY: {"state", "reason", "status", "assignee"}} for every requested key.
    An entry names its ticket by issue id (mapped by `ids` from the search of the same job) or key. A key without an
    entry is `omitted`; the server's truncation marker makes the whole batch truncated, as it doesn't say which
    tickets it cut."""
    out = {k: {"state": "omitted", "reason": "omitted"} for k in requested}
    if not isinstance(changes, list):
        return {k: {"state": "failed", "reason": "batch_failed"} for k in requested}
    found, clash = {}, set()
    for e in changes:
        if not isinstance(e, dict):
            continue
        ref = str(e.get("issue_id") or "").strip()
        names = {ids.get(ref) or (ref.upper() if KEY_RX.fullmatch(ref.upper()) else ""),
                 str(e.get("issue_key") or e.get("key") or "").strip().upper()} - {""}
        if len(names) > 1 or names & set(found) and found[min(names)] != e:
            clash |= names
        for k in names:
            found.setdefault(k, e)
    cut = any(isinstance(e, dict) and e.get("truncated") and not e.get("issue_id") and "changelogs" not in e
              for e in changes)
    for k in requested:
        try:
            if k in clash:
                raise _Bad("failed", "contradictory")
            if cut:
                raise _Bad("truncated", "provider_truncated")
            if k in found:
                got = _entry(found[k], now)
                out[k] = dict(got, state="verified" if got["status"] or got["assignee"] else "verified_empty",
                              reason=None)
        except _Bad as b:
            out[k] = {"state": b.state, "reason": b.reason}
    return out


def _t(row):
    return common.parse_ts(row["at"])


def _status_eq(a, b):
    """The same status: by id when both sides have one, else by name."""
    if a[1] and b[1]:
        return a[1] == b[1]
    return a[0].strip().lower() == b[0].strip().lower()


def _side(row, side):
    return row[side], row[side + "_id"]


def _state_at(rows, t, names, base):
    """The value of a history at `t`: the last change before it, else what the first change came from, else `base`."""
    before = [r for r in rows if _t(r) <= t]
    r, side = (before[-1], "to") if before else (rows[0], "from") if rows else (None, None)
    if r is None:
        return base
    return tuple(r[side + n] for n in names)


def _check(hist, ev, prior, since, kinds):
    """_Bad unless the changelog is consistent with itself, the ticket seen by the same job, its creation and every
    change verified before (a change Jira once gave does not disappear: an answer without it is not whole)."""
    st, own = hist["status"], hist["assignee"]
    created = common.parse_ts(ev["created_at"])
    if created and any(_t(r) < created for r in st + own):
        raise _Bad("failed", "before_creation")
    if any(not _status_eq(_side(a, "to"), _side(b, "from")) for a, b in zip(st, st[1:])) or \
            any(a["to_id"] != b["from_id"] for a, b in zip(own, own[1:])):
        raise _Bad("truncated", "gap")
    # The search ran after `since` and before the changelog: the ticket it showed is any of the states since then.
    now = ev["status"]["name"], ev["status"]["id"]
    ends = [_state_at(st, since, ("", "_id"), now)] + [_side(r, "to") for r in st if _t(r) > since]
    if not any(_status_eq(e, now) or kinds(*e) != "other" and kinds(*e) == kinds(*now) for e in ends):
        raise _Bad("truncated", "status_disagrees")  # (a renamed status you configured under both names still fits)
    o = ev["owner"]
    if own and o["state"] != "unknown" and (o["id"] or o["state"] == "unassigned"):
        ends = [_state_at(own, since, ("_id",), None)[0]] + [r["to_id"] for r in own if _t(r) > since]
        if o["id"] not in ends:
            raise _Bad("truncated", "owner_disagrees")
    if prior:
        for f, rows, name in (("status_history", st, "to"), ("assignee_history", own, "to_id")):
            have = {(_t(r), str(r.get(name) or "").lower()) for r in rows}
            if any((_t(r), str(r.get(name) or "").lower()) not in have for r in prior[f]):
                raise _Bad("failed", "lost_changes")


# --------------------------------------------------------------------------- merging one read

def observe(row, hist, prior, since, now, sc, pol, kinds):
    """The evidence of one ticket the search returned: what it shows now, over what was verified before (`prior`, its
    evidence under the same source, or None). hist: read_histories' answer for it, None when it was not asked for.
    `since`: when the job started, the time this read vouches for."""
    from . import release
    get, has = release._getter(row["issue"])
    if prior and prior["issue_id"] and row["id"] and prior["issue_id"] != row["id"]:
        prior = None  # another ticket under this key now
    at = _iso(since)
    ev = {"issue_id": row["id"] or (prior or {}).get("issue_id") or "", "scope_key": sc["scope_key"],
          "source_key": sc["source_key"], "observed_at": at,
          "first_observed_at": (prior or {}).get("first_observed_at") or at,
          "status": _status(get("status")), "owner": _owner(has("assignee"), get("assignee"), sc, pol)}
    ev["created_at"], ev["created_state"] = _creation(get("created"), now)
    if ev["created_state"] != "verified" and prior and prior["created_state"] == "verified":
        ev["created_at"], ev["created_state"] = prior["created_at"], "verified"  # it does not change
    keep = prior or dict(dict.fromkeys(CARRIED), status_history=[], assignee_history=[], history_state="not_requested")
    ev.update({k: keep[k] for k in CARRIED})
    if hist is None:
        return ev
    ev.update(history_state=hist["state"], history_reason=hist["reason"], history_checked_at=at)
    if hist["state"] not in VERIFIED:
        return ev
    try:
        _check(hist, ev, prior, since, kinds)
    except _Bad as b:
        ev.update(history_state=b.state, history_reason=b.reason)
        return ev
    name, sid = _state_at(hist["status"], since, ("", "_id"), (ev["status"]["name"], ev["status"]["id"]))
    owner = dict(ev["owner"])
    if hist["assignee"]:
        oid = _state_at(hist["assignee"], since, ("_id",), None)[0]
        owner = {"id": oid, "state": "assigned" if oid else "unassigned", "mine": oid in sc["ids"]}
    ev.update(last_verified_at=at, verified_from="changelog", verified_status={"name": name, "id": sid},
              verified_owner=owner, status_history=hist["status"], assignee_history=hist["assignee"])
    return ev


def legacy_issue(ev, read_at, match, kinds):
    """The fields the version-1 reader takes a ticket's facts from, derived so that what it doesn't know about makes it
    wait or leave time out, never credit it:
      history            true only when the history reaches as far as that reader will rely on it
      status_history     starts with a row at the creation time (before it: NOT_CREATED), or, when that is unknown, at
                         the first time the ticket is known to have existed (before it: no status)
      assignee_history   ends with a row at the last verified time when the owner seen now is another one"""
    seen, through = ev["observed_at"], ev["last_verified_at"]
    out = {"status": ev["status"]["name"], "status_id": ev["status"]["id"], "assignee_me": ev["owner"]["mine"],
           "match": match, "seen_at": seen, "history": False, "status_history": [], "assignee_history": [],
           "evidence": ev}
    if not through:
        out["history_error"] = ev["history_reason"] or ev["history_state"]
        return out
    upto = min(common.parse_ts(x) for x in (seen, read_at) if x)
    out.update(history=common.parse_ts(through) >= upto, history_at=through)
    rows = [dict(r) for r in ev["status_history"]]
    base = _side(rows[0], "from") if rows else (ev["verified_status"]["name"], ev["verified_status"]["id"])
    start = {"at": ev["created_at"], "from": NOT_CREATED, "from_id": "", "to": base[0], "to_id": base[1]}
    if ev["created_state"] != "verified" and kinds(*base) != "other":  # another status is left out either way
        first = ev["first_observed_at"]
        if rows and _t(rows[0]) <= common.parse_ts(first):
            rows[0].update({"from": None, "from_id": None})
            first = None
        start.update({"at": first, "from": None, "from_id": None})
    if start["at"]:
        rows.insert(0, start)
    owners = [dict(r) for r in ev["assignee_history"]]
    was, now = ev["verified_owner"], ev["owner"]
    if now["state"] != "unknown" and (was["id"], was["state"]) != (now["id"], now["state"]):
        if was["id"] or was["state"] == "unassigned":
            owners.append({"at": through, "from_id": was["id"], "to_id": now["id"]})
        elif was["mine"] != now["mine"]:
            out["assignee_me"] = None
    out.update(status_history=rows, assignee_history=owners)
    if not out["history"]:
        out["history_error"] = ev["history_reason"] or ev["history_state"]
    return out


def _legacy_evidence(row):
    """Evidence from a version-1 row. Only dated changes count: its `history` true on an empty list was also written
    for a ticket the batch left out. When it was created was never read."""
    seen, through = row.get("seen_at"), row.get("history_at")
    hist = {f: [r for r in row.get(f) or [] if isinstance(r, dict) and common.parse_ts(r.get("at"))]
            for f in ("status_history", "assignee_history")}
    ok = bool(hist["status_history"] and common.parse_ts(through))
    name, sid = str(row.get("status") or ""), str(row.get("status_id") or "")
    mine = row.get("assignee_me") if isinstance(row.get("assignee_me"), bool) else None
    st = [{"at": r["at"], "from": str(r.get("from") or ""), "to": str(r.get("to") or ""),
           "from_id": str(r.get("from_id") or ""), "to_id": str(r.get("to_id") or "")} for r in hist["status_history"]]
    own = [{"at": r["at"], "from_id": r.get("from_id") or None, "to_id": r.get("to_id") or None}
           for r in hist["assignee_history"]]
    owner = {"id": None, "state": "unknown" if mine is None else "assigned", "mine": mine}
    was = owner if seen == through else {"id": None, "state": "unknown", "mine": None}
    if own:
        was = {"id": own[-1]["to_id"], "state": "assigned" if own[-1]["to_id"] else "unassigned", "mine": None}
    return {"issue_id": "", "scope_key": None, "source_key": None, "observed_at": seen, "first_observed_at": seen,
            "status": {"name": name, "id": sid}, "owner": owner, "created_at": None, "created_state": "missing",
            "last_verified_at": through if ok else None, "verified_from": "legacy" if ok else None,
            "verified_status": {"name": st[-1]["to"], "id": st[-1]["to_id"]} if ok else None,
            "verified_owner": was if ok else None, "status_history": st if ok else [],
            "assignee_history": own if ok else [], "history_state": "verified" if ok else "omitted",
            "history_reason": None if ok else "legacy_unproven", "history_checked_at": through}


def _is_old(rec):
    """A record from before this module (version 1, or without a version)."""
    v = rec.get("v")
    return not isinstance(v, int) or v < V


def evidence_of(rec, key):
    """The evidence of `key` in a record of any version, or None (absent, or not in a shape this module wrote)."""
    row = (rec.get("issues") or {}).get(key) if isinstance(rec.get("issues"), dict) else None
    if not isinstance(row, dict) or not common.parse_ts(row.get("seen_at")):
        return None
    if _is_old(rec):
        return _legacy_evidence(row)
    ev = row.get("evidence")
    return ev if isinstance(ev, dict) and set(EVIDENCE) <= set(ev) and common.parse_ts(ev["observed_at"]) else None


def _authorized(rec, sc, pol):
    """The record was read for the accounts and source confirmed now (a version-1 record names only the accounts)."""
    if _is_old(rec):
        return bool(sc["ids"]) and rec.get("binding") == pol.jira_binding()
    return rec.get("source_key") == sc["source_key"]


def merge(old, rows, cov, hists, sel, since, now, sc, cfg):
    """The new record (without the bookkeeping mcpjobs adds: binding, jql, statuses, reads, errors) from the validated
    rows and histories of one read over the record before it."""
    from . import profile, worklogattr
    pol, s = profile.Policy(cfg), worklogattr.settings(cfg)

    def kinds(name, sid):
        return worklogattr.status_kind(name, sid, s)
    at, floor = _iso(since), since - _dt.timedelta(days=RETAIN_DAYS)
    old = old if isinstance(old, dict) else {}
    ours, retained, before = _authorized(old, sc, pol), {}, {}
    for k, r in (old.get("retained") or {}).items() if isinstance(old.get("retained"), dict) else ():
        if isinstance(r, dict) and (common.parse_ts(r.get("seen_at")) or floor) > floor:
            retained[k] = r
    for k in old.get("issues") or {} if isinstance(old.get("issues"), dict) else ():
        ev = evidence_of(old, k)
        if ev and common.parse_ts(ev["observed_at"]) >= floor:
            if ours and pol.project_in_scope(k):
                before[k] = ev
            else:
                retained[k] = {"reason": "project_out_of_scope" if ours else "scope_changed", "retained_at": at,
                               "seen_at": ev["observed_at"], "evidence": ev}
    done = old.get("last_complete_at") if old.get("scope_key") == sc["scope_key"] else None
    if cov["state"] == "complete":
        done = at
    issues, seen, verified = {}, set(), []
    for row in rows:
        k = row["key"]
        if not pol.project_in_scope(k):
            continue
        ev = observe(row, hists.get(k), before.get(k), since, now, sc, pol, kinds)
        seen.add(k)
        if k in hists and ev["history_state"] in VERIFIED:
            verified.append(k)
            retained.pop(k, None)  # read again in full: the kept copy says nothing more
        issues[k] = ev
    out = {}
    for k in sorted(set(before) | set(issues)):
        ev = issues.get(k) or before[k]
        match = bool(ev["owner"]["mine"]) and kinds(ev["status"]["name"], ev["status"]["id"]) != "other"
        if k not in seen:  # not in a complete list: not a candidate any more; an incomplete one says nothing
            match = match and cov["state"] != "complete" and bool(old["issues"][k].get("match"))
        out[k] = legacy_issue(ev, done, match, kinds)
    sel_keys = sel["selected"]
    missing = [k for k in sel_keys if k not in verified] + [
        k for k in sel["deferred"] + sorted(out) if k not in sel_keys and k in out and
        (out[k]["match"] or k in sel["deferred"]) and not out[k]["evidence"]["last_verified_at"]]
    return {"v": V, "scope_key": sc["scope_key"], "source_key": sc["source_key"], "read_at": done,
            "last_attempt_at": at, "last_complete_at": done, "coverage": cov, "selected_keys": sel_keys,
            "histories": {"requested": sel_keys, "verified": [k for k in sel_keys if k in verified],
                          "missing": list(dict.fromkeys(missing)), "deferred": sel["deferred"]},
            "issues": out, "retained": retained}


def backup(path, rec):
    """Before the first version-2 record replaces an older one: a copy of the file under .worklog/backups/, once per
    content, so an upgrade that stopped after it resumes without another copy."""
    if not rec or not _is_old(rec) or not os.path.isfile(path):
        return None
    from .safety import paths
    with open(path, "rb") as f:
        data = f.read()
    dest = common.wl("backups", "jira-evidence", "tickets-v1-%s.json" % hashlib.sha256(data).hexdigest()[:12])
    if not os.path.exists(dest):
        paths.write_bytes(dest, data, caller="jira evidence upgrade")
    return dest


# --------------------------------------------------------------------------- reading it back

class Snapshot:
    """A decoded record as it counts under the configuration now.
      eligible, reason   False with a code when it was read for another scope: `issues` is then empty
      issues, retained   {KEY: evidence}; retained is for display only, never for a decision
      last_complete_at, last_attempt_at, coverage, histories, selected_keys   as recorded
      legacy             a version-1 record: dated changes only, no proof of completeness"""

    def __init__(self, rec, cfg):
        from . import profile
        rec = rec if isinstance(rec, dict) else {}
        pol, sc = profile.Policy(cfg or {}), scope(cfg)
        self.legacy = bool(rec) and _is_old(rec)
        self.scope, self.record = sc, rec
        self.reason = "not_read" if not rec else "" if _authorized(rec, sc, pol) and (
            self.legacy or rec.get("scope_key") == sc["scope_key"]) else "scope_changed"
        self.eligible = not self.reason
        rows = rec.get("issues") if isinstance(rec.get("issues"), dict) else {}
        ev = {k: evidence_of(rec, k) for k in rows} if self.eligible else {}
        self.issues = {k: e for k, e in ev.items() if e and pol.project_in_scope(k)}
        self.retained = {k: r.get("evidence") for k, r in (rec.get("retained") or {}).items() if isinstance(r, dict)}
        self.last_attempt_at = common.parse_ts(rec.get("last_attempt_at"))
        self.last_complete_at = common.parse_ts(rec.get("last_complete_at")) if self.eligible else None
        self.coverage = rec.get("coverage") or {"state": "failed" if not rec else "partial", "reasons": ["unproven"]}
        self.histories = rec.get("histories") or {"requested": [], "verified": [], "missing": [], "deferred": []}
        self.selected_keys = rec.get("selected_keys") or []

    def candidates_complete(self, t):
        """(may the listed tickets be taken as all of your candidates for work up to `t`, reason code)."""
        if not self.eligible:
            return False, self.reason
        if self.last_complete_at is None:
            return False, "no_complete_search"
        return (True, "") if t <= self.last_complete_at else (False, "after_last_complete_search")

    def cuts(self, key):
        """The instants where facts_at(key, t) can change, sorted: work across one is decided in parts."""
        e = self.issues.get(key)
        if not e:
            return []
        ts = [e["created_at"], e["last_verified_at"], None if e["created_at"] else e["first_observed_at"]]
        ts += [r["at"] for r in e["status_history"] + e["assignee_history"]]
        return sorted({t for t in map(common.parse_ts, ts) if t})

    def facts_at(self, key, t):
        """What is proven about `key` at the instant `t`: {"state": known | before_creation | unknown, "reason",
        "status", "status_id", "owner_id", "mine"}. Facts only: which status counts, and whether the time does, is
        the attribution policy's decision."""
        out = {"state": "unknown", "reason": None, "status": None, "status_id": None, "owner_id": None, "mine": None}
        e = self.issues.get(key)
        if not e:
            return dict(out, reason=self.reason or "not_in_read")
        created, through = common.parse_ts(e["created_at"]), common.parse_ts(e["last_verified_at"])
        if created and t < created:
            return dict(out, state="before_creation", reason="before_creation")
        if not through:
            return dict(out, reason="history_" + e["history_state"])
        if not created:
            known = min([common.parse_ts(e["first_observed_at"])] +
                        [_t(r) for r in e["status_history"] + e["assignee_history"]])
            if t < known:
                return dict(out, reason="created_" + e["created_state"])
        if t > through:
            return dict(out, reason="after_last_verified")
        vs, vo = e["verified_status"], e["verified_owner"]
        name, sid = _state_at(e["status_history"], t, ("", "_id"), (vs["name"], vs["id"]))
        oid, mine = vo["id"], vo["mine"]
        if e["assignee_history"]:
            oid = _state_at(e["assignee_history"], t, ("_id",), None)[0]
            mine = oid in self.scope["ids"]
        return dict(out, state="known", status=name, status_id=sid, owner_id=oid, mine=mine)


def load(cfg, rec=None):
    """The Snapshot of data/jira/_worklog/tickets.json (or of `rec`) under `cfg`. Reads only."""
    from . import worklogattr
    return Snapshot(rec if rec is not None else common.read_json(worklogattr.tickets_path(), {}), cfg)
