"""What is still owed to Jira for one ticket and work day, and what a review of it was based on.

Pure functions: no file, no lock, no Jira call. jirapost hands in the rows it read and the configuration, and gets back
what the draft may offer (`deduct`, `place`), what the reviewed draft stood on (`review_basis`), and whether a later
read still says the same (`compare`).

A worklog row is {"id": "" or digits, "at": aware datetime, "seconds": int, "mine": True | False | None}. `mine` None is
an author that can't be compared with your confirmed Jira accounts: it is never taken off and never ignored.

The rules (docs/worklog-planning.md, "What the review counted"):
  - Only your own rows of that work day reduce a ticket. A row with an id counts once, however often it was listed.
  - The sum is taken in seconds and rounded once, up, so a part of a minute in Jira is never offered again.
  - A remainder goes to the first uncovered piece of the ticket's own time that holds it. When no piece does, nothing
    is invented: the entry waits for a start of yours.
  - A review holds for exactly the scope (scope_parts) and the rows (signature) it was made with. The order of a list,
    an id that was not known yet and a fraction of a minute are not a change.
"""
import datetime as _dt
import hashlib
import json

BASIS_V = 1  # the shape of review_basis()
RULE_V = 1   # raise it when deduct(), place() or compare() decide differently: every open review is asked for again
# What a changed part of the scope is called in a refusal.
SCOPE_WORDS = {"source": "the Jira server", "accounts": "your Jira account", "projects": "your Jira projects",
               "statuses": "the worklog statuses", "workday": "the work day's boundary or time zone",
               "policy": "Jira-aware attribution", "rules": "the worklog rules"}


def digest(obj):
    """12 hex characters over `obj`'s canonical JSON: the hash every entry, draft and range already uses."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                          .encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------------------- the review basis

def rule_version(**parts):
    """The version of the rules a review was made under, e.g. "attribution=3,balance=1". Another decision that belongs
    in the approval (an eligibility check, say) adds its own version as a keyword; raising it asks for a new review."""
    parts.setdefault("balance", RULE_V)
    return ",".join("%s=%s" % (k, parts[k]) for k in sorted(parts))


def scope_parts(cfg, source, policy, rules, offset=""):
    """Each part of the scope as an opaque digest, so a refusal can name the part and never its value.
    source: jiraserver.source_id of the server the jobs use. policy: the attribution mode. offset: the UTC offset at the
    start of the work day."""
    from . import profile, worklogattr
    pol = profile.Policy(cfg or {})
    s = worklogattr.settings(cfg or {})
    return {k: digest([k, v]) for k, v in {
        "source": source,
        "accounts": sorted([a.get("instance") or "", a.get("id") or "", a.get("login") or ""]
                           for a in pol.p.get("jira_accounts") or []),
        "projects": [sorted(pol.p["projects"]), sorted(pol.p["include"])],
        "statuses": [sorted(s["dev_statuses"]), sorted(s["completed_statuses"])],
        "workday": [(cfg or {}).get("day_starts_at") or "04:00", pol.p["settings"]["timezone"], offset],
        "policy": policy, "rules": rules}.items()}


def scope_changes(old, new):
    """The parts that differ between two scope_parts(), in words; [] when they are the same."""
    old, new = old if isinstance(old, dict) else {}, new if isinstance(new, dict) else {}
    return [SCOPE_WORDS.get(k, k) for k in sorted(set(old) | set(new)) if old.get(k) != new.get(k)]


def in_scope(pol, key):
    """Whether a worklog may go to `key` at all: one of your profile's Jira projects, or a ticket you included."""
    return bool(key) and (pol.project_in_scope(key) or str(key).upper() in pol.p["include"])


def signature(rows):
    """What a review remembers of the rows it took off: [[start minute (UTC), whole minutes]], sorted."""
    return sorted([_minute(r["at"]).astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                   int(round(r["seconds"] / 60))] for r in rows)


def review_basis(scope, rows):
    """{"v", "scope", "rows": {ticket: signature}, "token"}: what the approval of a day's draft is bound to. Tickets
    without a row are left out."""
    b = {"v": BASIS_V, "scope": dict(scope), "rows": {k: signature(v) for k, v in sorted(rows.items()) if v}}
    b["token"] = token(b)
    return b


def token(basis):
    """The digest of a basis, always from its content (a stored one is never trusted). None: no usable basis."""
    if not isinstance(basis, dict) or basis.get("v") != BASIS_V or not isinstance(basis.get("scope"), dict) \
            or not isinstance(basis.get("rows"), dict):
        return None
    return digest([basis["v"], basis["scope"], basis["rows"]])


# --------------------------------------------------------------------------- rows

def unique(rows):
    """`rows` with each worklog id once. -> (rows in start order, True when one id came with two contents)."""
    out, seen, conflict = [], {}, False
    for r in rows:
        if r["id"]:
            same = (r["at"], r["seconds"], r["mine"])
            if r["id"] in seen:
                conflict = conflict or seen[r["id"]] != same
                continue
            seen[r["id"]] = same
        out.append(r)
    return sorted(out, key=lambda r: (r["at"], r["seconds"], r["id"])), conflict


def minutes_of(rows):
    """The rows' time in whole minutes, rounded up once."""
    return -(-sum(r["seconds"] for r in rows) // 60)


def compare(reviewed, rows):
    """`rows` (one ticket's and day's, without colleagues' and Chitragupta's own posts) against the signature the
    review took off. -> {"counted": rows the review knew, "new": your rows it didn't, "unknown": rows of an author that
    can't be compared, "gone": how many reviewed rows are missing}. An unknown author's row that looks exactly like a
    reviewed one is that one; a row known to be yours claims it first."""
    left = [list(s) for s in reviewed or []]
    out = {"counted": [], "new": [], "unknown": [], "gone": 0}
    for r in sorted(rows, key=lambda r: r["mine"] is not True):
        sig = signature([r])[0]
        if sig in left:
            left.remove(sig)
            out["counted"].append(r)
        else:
            out["new" if r["mine"] else "unknown"].append(r)
    out["gone"] = len(left)
    return out


# --------------------------------------------------------------------------- minutes

def deduct(rows, left):
    """A ticket's draft rows ({"minutes", "manual", …}) brought to `left` minutes in all: automatic rows give way
    first, then manual ones, in their order. A row at zero goes, and its description with it. Too few minutes in the
    rows (Jira holds less than an earlier read said): the rest is a row that needs a description."""
    rows = [dict(r) for r in rows]
    over = sum(r["minutes"] for r in rows) - left
    for r in sorted(rows, key=lambda r: bool(r.get("manual"))):
        cut = min(r["minutes"], max(0, over))
        r["minutes"] -= cut
        over -= cut
    if over < 0:
        auto = next((r for r in rows if not r.get("manual")), None)
        if auto is None:
            auto = {"minutes": 0, "manual": False, "start": "", "desc": "", "needs_description": True,
                    "masked": False, "start_known": True}
            rows.append(auto)
        auto["minutes"] -= over
    return [r for r in rows if r["minutes"] > 0]


# --------------------------------------------------------------------------- placement

def merged(wins):
    out = []
    for a, b in sorted(w for w in wins if w[1] > w[0]):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def subtract(wins, busy):
    """`wins` without `busy` (both merged)."""
    out = []
    for a, b in wins:
        for c, d in busy:
            if d <= a or c >= b:
                continue
            if c > a:
                out.append((a, c))
            a = max(a, d)
            if a >= b:
                break
        if a < b:
            out.append((a, b))
    return out


def overlaps(start, minutes, rows):
    """Whether an entry of `minutes` at `start` runs into one of the worklogs."""
    end = start + _dt.timedelta(minutes=minutes)
    return any(r["at"] < end and r["at"] + _dt.timedelta(seconds=r["seconds"]) > start for r in rows)


def _minute(t):
    return t.replace(second=0, microsecond=0)


def _start(t, busy):
    """The whole minute an entry beginning at `t` shows: `t`'s own, or the next while a worklog covers part of it."""
    m = _minute(t)
    return m + _dt.timedelta(minutes=1) if m < t and any(a <= m < b for a, b in busy) else m


def place(windows, rows, minutes, start, covered=(), loose=0, join=15):
    """Where `minutes` of a ticket's time still go, given your worklogs on it (`rows`). -> (start, sure).

    windows  the ticket's own time that day; pieces less than `join` minutes apart are one block, as in the timesheet
    covered  time that is in Jira through Chitragupta's posts (a follow-up entry's earlier parts)
    loose    minutes that belong to no window (a `time:` line without a start)
    start    where the entry starts when nothing says otherwise

    The first uncovered block that holds the remainder decides. Worklogs outside the ticket's windows change its
    amount but not where its time lies: the entry then keeps the usual start, its scattered time added up, as long as
    that touches none of them. `sure` False: the time left lies in pieces, so only you can say when it was."""
    busy = merged([(r["at"], r["at"] + _dt.timedelta(seconds=r["seconds"])) for r in rows])
    taken = merged(busy + list(covered))
    wins = merged(windows)
    blocks = []
    for a, b in subtract(wins, taken):
        if (b - a).total_seconds() < 60:
            continue
        if blocks and (a - blocks[-1][1]).total_seconds() < join * 60 and \
                not any(c < a and d > blocks[-1][1] for c, d in taken):
            blocks[-1] = (blocks[-1][0], b)
        else:
            blocks.append((a, b))

    for a, b in blocks:
        at = _start(a, busy)
        # less than a minute over: whole minutes against windows with seconds
        if minutes < (b - at).total_seconds() / 60 + loose + 1 and not (loose and overlaps(at, minutes, rows)):
            return at, True
    if blocks:
        if subtract(wins, busy) == wins and not overlaps(start, minutes, rows):
            return start, True
        return _start(blocks[0][0], busy), False
    at = start  # no window of its own is left: time without a start goes to the first moment that is free
    for a, b in busy:
        if a < at + _dt.timedelta(minutes=minutes) and b > at:
            at = _start(b, busy)
    return at, True
