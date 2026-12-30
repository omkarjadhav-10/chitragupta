"""Bounded, read-only Companion projections (ARCH-03) shared by the dashboard, CLI, MCP bridge and native mod.

One envelope, one allowlisted set of operations. Reads only cached canonical records: no collection, refresh,
model, provider, process, database query, job enqueue, implicit workflow creation or cursor acknowledgement. Every
read is scoped by the current profile and rechecked after reading, so an old-generation result never republishes
revoked content. Envelopes stay within 64 KiB and 50 items; longer content pages through HMAC-signed cursors bound
to the profile generation, the content generation and the view.
"""
import copy
import datetime as dt
import hashlib
import hmac
import json
import os
import re

from . import (brief, common, companion, geminireview, handoffpacket, jev, nextaction, prlink, profile, verificationstatus,
               workflowmodel as model, workflowstore)
from .redact import redact

SCHEMA = 1
MAX_BYTES = 65536
PAGE_SIZE = 50
DB_BYTES = 8192
INPUT_BYTES = 8192
TEXT_PAGE = 8000
OPERATIONS = ("snapshot", "planner", "detail", "review", "plan", "part", "changes", "verification", "jobs", "handoff",
              "database", "drafts", "attention", "graph_summary", "graph_trace", "graph_changes")
ARGS = {"operation", "workflow", "ticket", "plan", "base", "offset", "cursor", "flow", "investigation", "privacy",
        "pinned", "group", "requirement", "since", "status"}
ATTENTION_PAGE = 10
ATTENTION_STATUS = ("active", "quiet")
_GRAPH_REQ = re.compile(r"^(?:gr_[0-9a-f]{24}|ac\d{1,4}|R\d{1,6})$")
GROUP_LABELS = {"new": "New", "planned": "Planned", "review_incomplete": "Review incomplete",
                "in_development": "In development", "paused": "Paused", "awaiting_verification": "Testing",
                "pr_review": "PR review", "completed": "Closed"}
# Planner filters that combine existing groups (the native Tasks filter "Plan review"): a listing, never a new stage.
GROUP_SETS = {"plan_review": ("planned", "review_incomplete")}
STAGE_LABEL = nextaction.STAGE
SITUATIONS = {"new": "New task", "A": "Plan saved; review interrupted", "handoff": "Approved; handoff prepared",
              "B": "Interrupted development", "C": "Implementation done; testing remains", "D": "Existing PR or review",
              "completed": "Closed"}
# How to get from a handoff that can't be copied to one that can: action -> (label, task view, section).
RENEWAL = {"record_outcome": ("Record handoff outcome", "handoff", "outcome"),
           "review_plan": ("Review and approve again", "review", "approval"),
           "review_continuation": ("Review the continuation again", "resume", "continuation")}
RECOVERY_LABEL = {state: nextaction.ACTIONS[action].label for state, action in nextaction.RECOVERY.items()}
RELEASE_QUESTION = nextaction.ACTIONS["resolve_release"].label
SOURCE_FIELDS = ("description", "acceptance_criteria", "summary", "status", "updated")  # as companion.source_revision
REMINDER_LABEL = {"mapping": RELEASE_QUESTION, "release-ambiguous": RELEASE_QUESTION,
                  "uat-unknown": "Record whether UAT is required", "uat-missing": "View UAT evidence",
                  "uat-verify": "View UAT evidence", "uat-deployed": "View UAT evidence",
                  "uat-accepted": "View UAT evidence"}
CONNECTION = {"ok": "Connected", "stale": "Stale", "partial": "Partial", "failing": "Failing", "never": "Not read yet",
              "off": "Not configured"}
RECOVERY_HINT = {"ok": "", "stale": "Open Health to see why the background run is behind",
                 "partial": "Open Health for the missing part; earlier results are kept",
                 "failing": "Run /cg:check or open Health; earlier results are kept",
                 "never": "Waits for the next background run", "off": "Turn it on in Setup"}
HIDDEN = "Title hidden (privacy mode)"
VEILED = "Hidden (privacy mode)"
# Privacy mode, by answer: the texts a person, Jira or a tool wrote, each replaced whole. What stays are IDs, states, codes, counts,
# times and this program's own words. The next step is worked out from facts without wording (task_facts), and of a closing decision
# only what _quiet names is kept. tests/test_a18_next_action.Masked walks through every string of every answer.
WRITTEN = {
    "snapshot": ("workflow_context.summary", "context.candidates[].branch", "items[].blockers[]", "items[].branches[]", "attention_summary.items[].text"),
    "planner": ("items[].blockers[]", "items[].branches[]"),
    "attention": ("items[].text",),
    "changes": ("items[].label",),
    "jobs": tuple("%s[].%s" % (rows, text) for rows in ("jobs", "active") for text in ("reason", "omitted[]", "history[].reason")),
    "verification": ("rows[].text", "runs[].label"),
    "detail": ("baseline.criteria[].text", "baseline.gaps[]", "decisions[].text", "prs[].label", "ci[].text", "changes.items[].label",
               "verification.rows[].text", "delivery.reminders[].text", "jobs.active[].reason", "jobs.active[].omitted[]",
               "jobs.active[].history[].reason"),
    "review": ("criteria[].text", "execute.risks[]", "execute.target.location", "assessment.note", "evaluation.note", "drafts[].reason",
               "candidates[].diff.text", "candidates[].changes.summary", "choices[].modes.claude.advice") + tuple(
        "candidates[].changes.%s[]" % k for k in ("checks_added", "checks_removed", "tests_added", "tests_removed", "risks_added",
                                                  "gaps_closed", "gaps_new", "gaps_unchanged")),
}
# Recovery rows whose sentences are this program's own (companionevidence.recovery); the others may quote a branch or a note.
_OWN_RECOVERY = {"repository_missing", "location_moved", "different_repository", "detached_head", "dirty_worktree",
                 "requirements_unavailable", "requirements_changed"}
# Why a handoff can't be used, in words without content (handoffpacket). `sensitive_content` quotes a masked line of the plan.
_OWN_REFUSAL = {"expired", "profile_changed", "plan_changed", "baseline_changed", "context_changed", "repository_unavailable", "no_approval",
                "review_required", "too_large", "legacy_approval", "packet_changed", "missing_content", "plan_blocked"}
_WID = re.compile(r"^w_[a-f0-9]{64}$")
_PID = re.compile(r"^p_[a-f0-9]{64}$")
_KEY = re.compile(r"^[A-Z][A-Z0-9]*-\d+$")
_DBID = {"flow": re.compile(r"^f_[0-9a-f]{8,40}$"), "investigation": re.compile(r"^i_[0-9a-f]{8,40}$")}
_URL = re.compile(r"(?i)\b(?:https?|ftp|file)://\S+")
_ABS = re.compile(r"(?<![\w.])(?:[A-Za-z]:[\\/]|\\\\[\w.$]|/(?:home|Users|usr|etc|var|opt|tmp|mnt|root|srv)/)\S*")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# File content kept between reads, never a decision: who may see a row is decided again for every answer. Each entry
# is reused only for the same file (path, time, size) or the same content objects, and leaves the cache with the first
# answer that no longer needs it (deleted, hidden or of another home), so the caches never outgrow the data home.
_RECORDS = {}  # ticket record path -> (stat, record)
_SLIM = {}     # head path -> (stat, slim record): checkpoints are immutable, so a changed head is the only change
_JIRA = {}     # path -> (stat, {"card", "record"})
_ROWS = {}     # ticket -> (record, api.ticket_summary)
_CARDS = {}    # ticket -> (content it was built from, card)


def safe(value, limit=300):
    return re.sub(r"[\x00-\x1f\x7f]", " ", redact(str(value or "")))[:limit]


def scrub(value, limit=300):
    """Overview text: no URLs, absolute paths or emails."""
    return _EMAIL.sub("[email]", _ABS.sub("[path]", _URL.sub("[link]", safe(value, 4 * limit))))[:limit]


def _size(value):
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def delivery_link(key):
    """The ticket's delivery details: the release plan and per-repository base, PR target, QA and UAT live on the
    ticket page's Branches & PRs tab (`tab=branches`; the ticket page has no `delivery` tab)."""
    return "#/tickets/%s?tab=branches" % key


def _repo(location):
    return safe(str(location or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1], 80) or "repository"


# ---------------------------------------------------------------- generations, cursors, envelope

def generations(cfg):
    """(profile_id, profile_generation, scope_generation, timezone, identity confirmed)."""
    p = profile.load(cfg)
    who = sorted(list(profile.account_key(a)) for a in p["accounts"]) + [["alias", a] for a in p["aliases"]]
    scope = {"repos": sorted(common.norm_path(r) for r in p["repos"]), "projects": sorted(p["projects"]),
             "include": sorted(p["include"]), "jira": sorted(a.get("instance", "") for a in p["jira_accounts"])}
    return ("pf_" + model.digest(who)[:16], profile.signature(cfg), "sg_" + model.digest(scope)[:16],
            p["settings"].get("timezone") or "local", bool(p["aliases"] or p["accounts"]))


def _confirmed(cfg):
    """generations(cfg)[4] on its own."""
    p = profile.load(cfg)
    return bool(p["aliases"] or p["accounts"])


def _key():
    """The per-home cursor key (dbviews' secret) when one exists, else a stable per-home binding key. Pages are
    re-scoped on every read, so the MAC binds a cursor to its view and generations; it never grants access."""
    try:
        from . import dbviews
        if os.path.isfile(dbviews.secret_path()):
            return dbviews._secret()
    except (ImportError, OSError, ValueError):
        pass
    return hashlib.sha256(("chitragupta-companion-cursor|" + common.norm_path(common.home())).encode()).digest()


def make_cursor(view, ref, offset, generation, content):
    body = json.dumps([view, ref, offset, generation, content], separators=(",", ":")).encode()
    token = common_b64(body)
    return token + "." + hmac.new(_key(), token.encode(), hashlib.sha256).hexdigest()[:32]


def common_b64(raw):
    import base64
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def read_cursor(token, view, ref, generation, content):
    """Offset of a valid cursor; a malformed, foreign, stale or other-view cursor asks for a reload."""
    import base64
    if token in (None, ""):
        return 0
    bad = ValueError("stale or invalid cursor; reload the view")
    if not isinstance(token, str) or len(token) > 1024 or not re.fullmatch(r"[A-Za-z0-9_-]+\.[0-9a-f]{32}", token):
        raise bad
    body, mac = token.rsplit(".", 1)
    if not hmac.compare_digest(mac, hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()[:32]):
        raise bad
    try:
        v, r, offset, gen, cont = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, TypeError):
        raise bad from None
    if [v, r, gen, cont] != [view, ref, generation, content] or isinstance(offset, bool) \
            or not isinstance(offset, int) or not 0 <= offset <= 1000000:
        raise bad
    return offset


def _utc(moment):
    return moment.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def day_view(cfg, moment=None):
    """(work day, its [start, end) in UTC with its length in hours, the moment in the profile zone): the same
    profile.day_of / day_bounds the progress and today views use, so a UTC midnight or a DST change agrees."""
    moment = moment or common.now()
    zone = profile.tzinfo(cfg)
    day = profile.day_of(moment, cfg, zone)
    start, end = profile.day_bounds(day, cfg, zone)
    hours = (end.astimezone(dt.timezone.utc) - start.astimezone(dt.timezone.utc)).total_seconds() / 3600
    return day, {"start": _utc(start), "end": _utc(end), "hours": hours}, \
        profile.in_zone(moment, zone).isoformat(timespec="seconds")


def _envelope(operation, cfg, privacy=False):
    pid, gen, scope, tz, _ = generations(cfg)
    moment = common.now()
    day, bounds, local = day_view(cfg, moment)
    return {"schema_version": SCHEMA, "operation": operation, "profile_id": pid, "profile_generation": gen,
            "scope_generation": scope, "snapshot_id": "s_" + "0" * 24,  # counted by every size check; set by _finish
            "generated_at": _utc(moment), "generated_local": local, "day": day, "day_bounds": bounds, "timezone": safe(tz, 60), "privacy": bool(privacy)}


def _veil(at, names):
    """Replace every text at the end of a path ("rows[].text"); what isn't there, or has no text, is left alone."""
    key, many = (names[0][:-2], True) if names[0].endswith("[]") else (names[0], False)
    found = at.get(key) if isinstance(at, dict) else None
    if not found:
        return
    if len(names) == 1:
        at[key] = [VEILED] * len(found) if many else VEILED
    else:
        for row in found if many else [found]:
            _veil(row, names[1:])


def _told(rows, privacy):
    """Recovery rows as an answer may say them: in privacy mode the state of a row that can quote somebody, without its text."""
    if not privacy:
        return [dict(r) for r in rows]
    return [dict(r) if r["state"] in _OWN_RECOVERY else
            dict(r, reason="Recorded as %s." % r["state"].replace("_", " "), action="Open the task to see it.") for r in rows]


def _why_not(code, text, privacy):
    """Why a handoff can't be used, for this answer."""
    if not text or not privacy or code in _OWN_REFUSAL or str(code or "").startswith("handoff_"):
        return safe(text, 600) if text else text
    return "the approved text can't be handed over as it is (%s)" % str(code or "unknown").replace("_", " ")


def _finish(out, shrink=()):
    """Bound the envelope, then recheck the profile generation: a concurrent profile edit publishes nothing."""
    if out.get("privacy"):
        for path in WRITTEN.get(out.get("operation"), ()):
            _veil(out, path.split("."))
    for step in shrink:
        if _size(out) <= MAX_BYTES:
            break
        step(out)
    if _size(out) > MAX_BYTES:
        raise ValueError("%s exceeds the bounded projection size" % out.get("operation", "projection"))
    if profile.signature(common.load_config()) != out["profile_generation"]:
        raise PermissionError("profile changed during read; reload")
    body = {k: v for k, v in out.items() if k not in ("generated_at", "generated_local", "snapshot_id")}
    out["snapshot_id"] = "s_" + model.digest(body)[:24]
    return out


def _page(rows, offset, build, limit=PAGE_SIZE):
    """(page rows, count) of at most `limit` rows that keep the envelope `build(rows)` within MAX_BYTES."""
    n = min(limit, max(0, len(rows) - offset))
    while n > 1 and _size(build(rows[offset:offset + n])) > MAX_BYTES:
        n = max(1, n // 2)
    return rows[offset:offset + n], n


# ---------------------------------------------------------------- cached, authorized workflow index

def visibility(cfg, any_generation=False, read=None, scope=None):
    """companion.authorize's four checks (profile generation, ticket in the personal projection, repository in scope,
    authorized Jira instance) against one scope index built once per read, instead of once per workflow.
    tests/test_companion_views.BatchAuthorization keeps it equal to companion.authorize. `any_generation` drops the
    generation check only, to count what an explicit reconciliation would re-bind. `read`: this answer's _Read, whose
    scope index, policy and generation are used. A location is resolved once per read, not once per workflow in it."""
    from .dashboard import api
    sig, pol = (read.generation, read.policy) if read else (profile.signature(cfg), profile.Policy(cfg))
    if scope is None:
        scope = read.scope if read else api.scope_index(cfg)
    instances = {a.get("instance", "") for a in pol.p["jira_accounts"]}
    places = {}

    def in_scope(location):
        if location not in places:
            places[location] = pol.repo_in_scope(location)
        return places[location]

    def ok(binding):
        return bool((any_generation or binding.get("profile_generation") == sig)
                    and (scope.get(binding.get("ticket")) or {}).get("visible")
                    and in_scope(binding.get("location")) and binding.get("jira_instance") in instances)
    return ok


def _stats(folder):
    """{name: (mtime_ns, size)} of a folder's JSON files from one directory listing."""
    from .dashboard import api
    return api.listed(folder)


def _keep(cache, used):
    for key in [k for k in list(cache) if k not in used]:
        cache.pop(key, None)


def _records():
    """api._ticket_records for one answer, kept apart so that _forget clears it."""
    from .dashboard import api
    folder = common.hp("data", "tickets")
    out, used = {}, set()
    for name, stat in sorted(_stats(folder).items()):
        if not api.TICKET_RE.match(name[:-5]):
            continue
        path = os.path.join(folder, name)
        hit = _RECORDS.get(path)
        if not hit or hit[0] != stat:
            hit = _RECORDS[path] = (stat, api.read_json_cached(path))
        used.add(path)
        if isinstance(hit[1], dict):
            out[name[:-5]] = hit[1]
    _keep(_RECORDS, used)
    return out


def _tasks(visible):
    """[(authorized now, slim record)] of every published workflow. A workflow this profile may not see keeps only
    what a later access check needs."""
    from .dashboard import api
    out, used, read = [], set(), workflowstore.summaries()
    base = common.hp("data", "workflows")
    for wid in workflowstore.ids():
        path = os.path.join(base, wid, "head.json")
        stat = api._stat_key(path)
        if stat is None:
            continue
        hit = _SLIM.get(path)
        slim = hit[1] if hit and hit[0] == stat else None
        try:
            slim = slim or read(wid)
            shown = bool(slim) and visible(slim["binding"])
            if shown and "stage" not in slim:
                slim = read(wid)
                shown = bool(slim) and visible(slim["binding"])
        except ValueError:
            continue
        if not slim:
            continue
        if not shown:
            slim = {k: slim.get(k) for k in ("id", "binding", "archived")}
        if not hit or hit != (stat, slim):
            _SLIM[path] = (stat, slim)
        used.add(path)
        out.append((shown, slim))
    _keep(_SLIM, used)
    return out


def _forget():
    """No confirmed identity: nothing of an earlier one stays in memory."""
    for cache in (_RECORDS, _SLIM, _JIRA, _ROWS, _CARDS):
        cache.clear()


class _TaskRead:
    """Workflow visibility, working trees and session files shared by one listing."""

    def __init__(self, cfg, scope):
        self.cfg, self.generation, self.policy = cfg, profile.signature(cfg), profile.Policy(cfg)
        self.scope = scope
        self.tasks = _tasks(visibility(cfg, read=self))
        self._held, self._there, self._sessions = None, {}, None

    def sessions(self):
        if self._sessions is None:
            from . import companionexecution
            self._sessions = companionexecution.SessionFiles()
        return self._sessions

    def exists(self, folder):
        """Whether a repository folder is there, asked once per folder and answer."""
        if folder not in self._there:
            self._there[folder] = os.path.isdir(folder)
        return self._there[folder]

    def index(self, hidden=None):
        out = {}
        for shown, slim in self.tasks:
            key = slim["binding"]["ticket"]
            if shown:
                out.setdefault(key, []).append(slim)
            elif hidden is not None:
                hidden[key] = hidden.get(key, 0) + 1
        return out

    def owners(self):
        """{working tree: tasks holding it} of the tasks you may see: companion.location_owners' rule from the saved
        summaries. An owner you may not see stays unnamed here; approving or continuing finds it and says so."""
        if self._held is not None:
            return self._held
        out = self._held = {}
        for shown, s in self.tasks:
            if not shown or s.get("archived") or s["stage"] in ("paused", "completed"):
                continue
            own = companion.owner_state(s)
            if own or (s.get("overlays") or {}).get("execution_status_unknown"):
                out.setdefault(common.norm_path(s["binding"]["location"]), []).append(
                    {"workflow": s["id"], "ticket": s["binding"]["ticket"],
                     "state": own["label"] if own else "Execution status unknown"})
        return out

    def reconcilable(self):
        fits = visibility(self.cfg, any_generation=True, read=self)
        return sum(1 for shown, s in self.tasks if not shown and not s.get("archived")
                   and s["binding"].get("profile_generation") != self.generation and fits(s["binding"]))


class _Read(_TaskRead):
    """A Companion read also needs the full ticket records and their planner rows."""

    def __init__(self, cfg):
        from .dashboard import api
        self.records, self.jira = _records(), {}
        super().__init__(cfg, api.scope_index(cfg, self.records))

    def record(self, key):
        return self.records.get(key) or {}

    def source(self, key):
        # Only trust a cached card checked during this read. Updates and drafts may run without the planner.
        if key not in self.jira:
            self.jira[key] = {"card": brief.jira_card(key) or {}}
        return self.jira[key]

    def rows(self):
        """api.tickets' rows, newest activity first, with the parts of `ownership` and `scope` these views read."""
        from .dashboard.ticketmap import stage_of
        done = set(profile.progress_settings(self.cfg)["done_statuses"])
        # The classification uses current profile settings, so keep it out of the record cache.
        out = [dict(r, status_stage=stage_of(r["status"], done)) for r in map(self.row, self.records) if r]
        _keep(_ROWS, {t["key"] for t in out})
        out.sort(key=lambda t: (t["last"], t["key"]), reverse=True)
        return out

    def row(self, key):
        """One ticket's row, or None when it isn't in your personal projection."""
        from .dashboard import api
        tk, s = self.records.get(key), self.scope.get(key) or {}
        if tk is None or not s.get("visible"):
            return None
        hit = _ROWS.get(key)
        if not hit or hit[0] is not tk:
            hit = _ROWS[key] = (tk, api.ticket_summary(key, tk))
        return dict(hit[1], ownership={"state": s["state"]}, scope={"basis": s["basis"]})


def reconcilable(cfg):
    """How many tasks were saved under an earlier profile generation that the current profile still authorizes in
    full (ticket, repository, Jira instance): an explicit reconciliation re-binds them. Counted, never shown."""
    return _Read(cfg).reconcilable()


def index(cfg, hidden=None):
    """{ticket: [slim workflow]} visible under the current profile; `hidden` collects per-ticket counts of the
    workflows this profile may not see (counted, never shown)."""
    return _Read(cfg).index(hidden)


def rollup(cfg, key):
    """companion.rollup over the cached index: per-repository workflows of one ticket; hidden ones only counted."""
    return _rollup(_Read(cfg), key)


def _rollup(data, key):
    hidden = {}
    out = model.rollup(data.index(hidden).get(key) or [])
    out["hidden"] = hidden.get(key, 0)
    if out["hidden"]:
        out["label"] += "; %d repository workflow not visible in this profile" % out["hidden"]
    return out


class TicketTasks(_TaskRead):
    """Planner groups for the whole Tickets table, with a fresh next step only for rows that need it."""

    def __init__(self, cfg, scope, entries):
        self.by_key = {}
        if not _confirmed(cfg):
            return
        super().__init__(cfg, scope)
        self.entries, self.privacy = entries, _privacy({}, cfg)
        self.jira_folder = common.hp("data", "jira")
        self.has_jira = os.path.isdir(self.jira_folder)
        index = self.index()
        # The two kinds of ticket without a workflow share their state and step within this request.
        plain = {legacy: self._state([], legacy) for legacy in (False, True)}
        for key, entry in scope.items():
            if key not in index:
                if entry["state"] not in ("reassigned", "other", "outside"):
                    self.by_key[key] = plain[entries[key].legacy]
                continue
            recs = [r for r in index[key] if not r.get("archived")]
            self.by_key[key] = self._state(recs, entries[key].legacy)

    def _state(self, recs, legacy):
        from . import companionplanning as planning
        stage, group, blockers = planning.task_group(recs, legacy)
        return {"stage": stage, "group": group, "group_label": GROUP_LABELS.get(group, group),
                "attempt_count": min(10, len(recs)), "blockers": [VEILED] * min(5, len(blockers)) if self.privacy else blockers[:5],
                "records": recs}

    def row(self, key):
        return {"scope": self.scope[key], "ownership": self.scope[key], "reminders": self.entries[key].row["reminders"]}

    def record(self, key):
        # The table cache never holds a full ticket, even for a global next-action sort.
        from . import store
        tk = common.read_json(store.ticket_path(key))
        return tk if isinstance(tk, dict) else {}

    def jira_record(self, key):
        from .dashboard import api
        rec = api.read_json_cached(os.path.join(self.jira_folder, key + ".json")) if self.has_jira else {}
        return rec if isinstance(rec, dict) else {}

    def source(self, key):
        return {"card": brief.card_from_record(self.jira_record(key))}

    def resolve(self, key):
        """Sort and display use the very same decision, even if a handoff expires during the request."""
        state = self.by_key.get(key)
        if not state:
            return None
        if "step" not in state:
            recs = state["records"]
            facts = _listed(recs[0], self, self.privacy) if len(recs) == 1 else None
            state["step"] = nextaction.card(facts, len(recs))
            state["stage_label"] = _listed_stage(state["stage"], facts)
        return state["step"]

    def present(self, key):
        step = self.resolve(key)
        state = self.by_key[key]
        wid = state["records"][0]["id"] if len(state["records"]) == 1 else None
        task = {k: state[k] for k in ("stage", "stage_label", "group", "group_label", "attempt_count", "blockers")}
        if "why" not in state:
            state["why"] = scrub(step["text"])
        task.update(action=step["label"], why=state["why"], link=_step_link(key, wid, step) or "#/tickets/%s?tab=plan" % key)
        if self.has_jira and not self.privacy:
            from . import companionplanning as planning
            rec = self.jira_record(key)
            if rec:
                card = rec.get("card")
                priority, due = planning.priority_due({"card": card if isinstance(card, dict) else {}, "record": rec})
                if priority != "Unavailable":
                    task["priority"] = scrub(priority, 40)
                if due != "Unavailable":
                    task["due"] = scrub(due, 20)
        if step["opens"] != step["label"]:
            task["opens"] = step["opens"]
        return task


def _jira(keys):
    """{ticket: brief.jira_card plus the raw cached record}, each re-read only when its file changes."""
    folder = common.hp("data", "jira")
    stats, out, used = _stats(folder), {}, set()
    for key in keys:
        path = os.path.join(folder, key + ".json")
        stat = stats.get(key + ".json")
        hit = _JIRA.get(path)
        if not hit or hit[0] != stat:
            rec = common.read_json(path, {}) or {} if stat else {}
            card = brief.card_from_record(rec)
            hit = _JIRA[path] = (stat, {"card": card, "record": rec})
        used.add(path)
        out[key] = hit[1]
    _keep(_JIRA, used)
    return out


def _revision(source):
    """companion.source_revision of a card this answer read already, worked out once per file content."""
    if "revision" not in source:
        source["revision"] = model.digest({k: source["card"].get(k) for k in SOURCE_FIELDS})
    return source["revision"]


def _cards(read, idx, pinned=()):
    """(planner listing, ticket rows). A card is rebuilt only when its record, Jira card, workflows or the rules
    changed; grouping and order are decided from the cards for this answer."""
    from . import companionplanning as planning
    rows = read.rows()
    # a ticket that is no longer yours (reassigned, someone else's) is history, not work to plan: it stays listed only
    # while you have a task on it
    plannable = [r for r in rows if idx.get(r["key"]) or (r.get("ownership") or {}).get("state")
                 not in ("reassigned", "other", "outside")]
    visible = {r["key"] for r in plannable}
    fields, prefixes = planning.criteria_fields(read.cfg), read.cfg.get("ticket_prefixes") or ()
    rules = (fields, prlink.basis(prefixes))
    read.jira, out = _jira(visible), []
    for row in plannable:
        key = row["key"]
        tk, source, recs = read.records[key], read.jira[key], idx.get(key) or []
        hit = None if key in pinned else _CARDS.get(key)
        if hit:
            was_tk, was_source, was_recs, was_rules, links = hit[0]
            if was_tk is not tk or was_source is not source or was_rules != rules or len(was_recs) != len(recs) \
                    or any(a is not b for a, b in zip(was_recs, recs)) \
                    or any((k in visible) != shown for k, shown in links):
                hit = None
        if not hit:
            links = [(k, k in visible) for k, _ in planning.blocking(source["record"]) or ()]
            hit = ((tk, source, recs, rules, links),
                   planning.card(row, source, recs, tk, pinned, visible, fields, prefixes))
            if key not in pinned:  # a pin belongs to one session's request
                _CARDS[key] = hit
        out.append(dict(hit[1]))
    _keep(_CARDS, visible)
    return planning.arrange(out, list(pinned)), rows


def _shown_cards(cards, data, idx, privacy):
    """The cards of one page with the step each task's own page names (nextaction.card)."""
    out = []
    for c in cards:
        recs = [r for r in idx.get(c["ticket"]) or [] if not r.get("archived")]
        facts = _listed(recs[0], data, privacy) if len(recs) == 1 else None
        out.append(_card_view(c, privacy, nextaction.card(facts, len(recs)), facts))
    return out


def _step_link(key, wid, step):
    """Where a task's own next step is done, from anywhere: its place on the ticket's Plan & verify tab, or an address of its own."""
    if step["view"] and step["workflow"] == wid:
        return "#/tickets/%s?tab=plan&w=%s&view=%s%s" % (key, wid, step["view"], "&section=" + step["section"] if step["section"] else "")
    return step["href"]


def _reason_listed(card, privacy, limit=300):
    """Why a card stands where it does. A blocker is the only part of it somebody may have written."""
    why = card["why"]
    return scrub(why.replace(card["blockers"][0], VEILED) if privacy and card["blockers"] else why, limit)


def _listed_stage(stage, facts):
    facts = facts or {}
    return nextaction.stage_label(stage, facts.get("handoff"), (facts.get("closed") or {}).get("as"))


def _card_view(card, privacy, step=None, facts=None):
    """`step`: the card's next step (nextaction.card), which the list's own button names too; `facts`: what it was decided from."""
    out = {k: copy.deepcopy(card[k])  # the reader owns its answer; the card may be shared with other readers
           for k in ("ticket", "group", "stage", "workflow", "action", "pinned", "priority", "jira_status", "due",
                     "criteria", "history", "branches", "prs", "dependencies", "blockers", "freshness", "gaps",
                     "reconstruction")}
    out.update(id="card:" + card["ticket"], source={"type": "ticket record + cached Jira card",
                                                     "ref": "tickets:" + card["ticket"]},
               title=HIDDEN if privacy else card["title"], why=_reason_listed(card, privacy),
               group_label=GROUP_LABELS.get(card["group"], card["group"]),
               attempts=[dict(a) for a in card["attempts"]][:10],
               coverage={"jira": "partial" if card["freshness"]["state"] == "cached" else "unavailable",
                         "ticket": "cached"},
               freshness=dict(card["freshness"], state="cached" if card["freshness"]["fetched_at"] else "unknown"))
    out.update(stage_label=_listed_stage(card["stage"], facts))
    if step:
        out.update(action=step["label"], next=_step_listed(step, card["workflow"]))
    return out


def _step_listed(step, workflow):
    """A card's step without what it repeats, because one answer holds as many cards as fit in its limit: `opens` only where it
    differs from the label, `gesture` only for a press that does more than open, the address only for a place outside the task."""
    out = {k: step[k] for k in ("id", "label", "text", "view", "section")}
    if step["opens"] != step["label"]:
        out["opens"] = step["opens"]
    if step["gesture"] != "open":
        out["gesture"] = step["gesture"]
    if step["workflow"] != workflow or not step["view"]:
        out.update(workflow=step["workflow"], href=step["href"])
    return out


# ---------------------------------------------------------------- snapshot (persistent companion)

def _sources(cfg):
    out = []
    try:
        conn = profile.connections(cfg)
    except Exception:  # noqa: BLE001 - one broken ledger never blanks the other sources
        conn = {"git": {"state": "never", "at": ""}, "jira": {"state": "never", "at": ""}, "hosts": {}}
    rows = [("git", "Git commits", conn.get("git") or {}), ("jira", "Jira", conn.get("jira") or {})]
    rows += [("host:%s:%d" % (safe(k[0], 20), i), "%s pull requests" % safe(k[0], 20), v)
             for i, (k, v) in enumerate(sorted((conn.get("hosts") or {}).items()))]
    for sid, label, c in rows:
        state = c.get("state") or "never"
        at = c.get("at") or None
        out.append({"id": sid, "label": label, "state": CONNECTION.get(state, "Unknown"),
                    "observed_at": at, "success_at": at if state in ("ok", "stale", "partial") else None,
                    "completeness": "complete" if state == "ok" else "partial" if state == "partial" else
                    "not_configured" if state == "off" else "unavailable" if state in ("failing", "never") else "partial",
                    "freshness": "current" if state in ("ok", "partial") else "stale" if state == "stale" else "unknown",
                    "access": "denied" if state == "failing" else "configured" if state != "off" else "not_configured",
                    "recovery": RECOVERY_HINT.get(state, "Open Health")})
    out.append({"id": "jira_cards", "label": "Cached Jira cards", "state": "Partial", "observed_at": None,
                "success_at": None, "completeness": "partial", "freshness": "unknown", "access": "configured",
                "recovery": "Descriptions are capped at 3,000 characters and ten comments; requirements may be incomplete"})
    out.append({"id": "jev", "label": "Jev evaluation", "state": "Unavailable", "observed_at": None, "success_at": None,
                "completeness": "unavailable", "freshness": "unknown", "access": "blocked",
                "recovery": jev.UNAVAILABLE + "; manual review stays available"})
    gwhy = geminireview.unavailable(cfg)  # setup only: reading never sends a request
    out.append({"id": "gemini", "label": "Gemini review", "state": "Not configured" if gwhy else "Configured",
                "observed_at": None, "success_at": None, "completeness": "not_configured" if gwhy else "partial",
                "freshness": "unknown", "access": "not_configured" if gwhy else "configured",
                "recovery": gwhy or "Advisory reviews run only when you request one on the Companion page"})
    return out


def capabilities(cfg):
    from . import companionjobs, modelbudget
    ceiling, why = modelbudget.call_ceiling(cfg, "companion_plan")
    jev_why = jev.preflight(cfg, companionjobs.acknowledgement()) or jev.UNAVAILABLE
    return {"generate_plan": {"available": ceiling is not None, "reason": why},
            "improve_plan": {"available": ceiling is not None,
                             "reason": why + "; a manual new version stays available" if why else ""},
            "manual_plan": {"available": True, "reason": ""},
            "jev": {"available": False, "reason": jev_why},
            "gemini": {"available": not geminireview.unavailable(cfg), "reason": geminireview.unavailable(cfg)},
            "direct_execution": {"available": False, "reason": "Direct session dispatch is unavailable; use the "
                                                               "reviewed copy (Prepared; not submitted)"},
            "copy_handoff": {"available": True, "reason": ""},
            "database_context": {"available": True, "reason": "Cached flows and investigations only; never queries"},
            "mutations": {"available": False, "reason": "Read-only projection; act in the dashboard Companion page"}}


def _slug(value, limit=60):
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value or "")).strip("-")[:limit] or "none"


def _attempt(rec, state):
    """Where a task's attention item is settled: the same action, view and section its own next step has."""
    a = nextaction.ACTIONS[nextaction.RECOVERY[state]]
    return {"workflow": rec["id"], "repository": _repo(rec["binding"]["location"]), "view": nextaction.VIEW[a.dest],
            "section": a.section}


def _yours(row):
    return row["ownership"]["state"] not in ("reassigned", "other", "outside") \
        and (row.get("scope") or {}).get("basis") != "context"


def task_link(key, task):
    """The ticket page's Plan & verify tab at this exact attempt, task view and section (`#/tickets/KEY?tab=plan&…`)."""
    return "#/tickets/%s?tab=plan&w=%s&view=%s&section=%s" % (key, task["workflow"], task["view"], task["section"])


def _attention_items(cfg, rows, idx):
    """(items, left out): one item per stable source ID, with the generation of its material evidence (FLOW-07), from
    the same ticket alerts/reminders get_alerts reads plus workflow overlays. A delivery reminder about UAT carries
    the UAT revision it refers to, so a new commit reopening UAT is a new generation. Repeated reads never multiply."""
    from .dashboard import api
    listed = [t for t in rows if t["alerts"] or t.get("reminders")]
    yours = [t for t in listed if _yours(t)]
    found = {}

    def add(iid, material, kind, ticket, label, text, source, task=None):
        if iid not in found:
            found[iid] = {"id": iid, "generation": model.digest(material)[:16], "kind": kind, "ticket": ticket,
                          "label": label, "text": scrub(text, 240), "source": source}
            if task:  # a task item names its exact attempt, so a reader can open it there (never a guess by ticket)
                found[iid]["task"] = task
    for t in yours:
        alerts = {}
        for a in t["alerts"]:
            alerts.setdefault((a.get("kind") or "alert", a.get("repo") or ""), []).append(a)
        for (kind, repo), group in sorted(alerts.items()):
            add("alert:%s:%s:%s" % (t["key"], _slug(kind, 40), _slug(repo)), sorted(str(a.get("text")) for a in group),
                "branch", t["key"], "Review branch alert",
                str(group[0].get("text") or "") + (" (and %d more)" % (len(group) - 1) if len(group) > 1 else ""),
                "branch tracking")
        grouped = {}
        for r in t.get("reminders") or []:
            label = REMINDER_LABEL.get(r["kind"], "Review delivery reminder")
            grouped.setdefault(label, []).append(r)
        rel = api.read_json_cached(common.hp("data", "tickets", t["key"] + ".json")).get("release") if grouped else None
        uat = rel.get("uat") if isinstance(rel, dict) and isinstance(rel.get("uat"), dict) else {}
        for label, rs in sorted(grouped.items()):
            repos = sorted({r["repo"] for r in rs if r.get("repo")})
            about_uat = any(str(r.get("kind") or "").startswith("uat") for r in rs)
            add("release:%s:%s" % (t["key"], _slug(label)),
                [sorted([r["id"], r["kind"], r.get("severity"), r["text"]] for r in rs),
                 (uat.get("revision") or {}).get("rev") if about_uat else None],
                "release", t["key"], label, rs[0]["text"] + (" (%d repositories)" % len(repos) if len(repos) > 1 else ""),
                "release tracking")
    for key, recs in idx.items():
        for r in recs:
            if r.get("archived"):
                continue
            for name in ("blocked", "stale", "execution_status_unknown"):
                o = (r.get("overlays") or {}).get(name)
                if isinstance(o, dict):
                    add("workflow:%s:%s" % (r["id"][:14], name), [o.get("reason"), o.get("at")], "workflow", key,
                        RECOVERY_LABEL[name], o.get("reason"), "task workflow", _attempt(r, name))
            unknown = sorted(k for k, j in (r.get("jobs") or {}).items()
                             if isinstance(j, dict) and j.get("status") == "outcome_unknown")
            if unknown:
                add("job:%s" % r["id"][:14], unknown, "job", key, RECOVERY_LABEL["job"], "Plan job outcome unknown",
                    "local job", _attempt(r, "job"))
    return list(found.values()), len(listed) - len(yours)


def attention_items(cfg):
    """The attention items recorded for your profile now (an acknowledge/snooze action checks its item against
    these, so an item outside your scope or one that changed since it was shown cannot be acted on)."""
    data = _Read(cfg)
    return _attention_items(cfg, data.rows(), data.index())[0]


def _attention(cfg, rows, idx, pid):
    """Bounded attention summary honouring your acknowledgements and snoozes (presentation only): active items
    first (required ones first), then hidden required items, labelled; hidden optional items are only counted."""
    from . import companionattention as att
    raw, left = _attention_items(cfg, rows, idx)
    shown = att.present(raw, pid)
    active = sorted((i for i in shown if i["presentation"]["state"] == "active"), key=lambda i: not i["required"])
    hidden = [i for i in shown if i["presentation"]["state"] != "active"]
    listed = active + [dict(i, text=scrub("%s. %s" % (i["presentation"]["label"], i["text"]), 240))
                       for i in hidden if i["required"]]
    kinds = {}
    for i in shown:
        kinds[i["kind"]] = kinds.get(i["kind"], 0) + 1
    count = lambda state: sum(1 for i in hidden if i["presentation"]["state"] == state)  # noqa: E731
    return {"total": len(active), "recorded": len(shown), "active": len(active),
            "hidden": {"acknowledged": count("acknowledged"), "snoozed": count("snoozed"), "total": len(hidden),
                       "listed": sum(1 for i in hidden if i["required"])},
            "items": listed[:10], "more": len(listed) > 10, "initial": att.INITIAL, "by_kind": kinds, "left_out": left,
            "semantics": "Recorded alerts and reminders. Acknowledging or snoozing changes only what is shown here, "
                         "never delivery or test state; unread or unavailable sources may hide more",
            "coverage": "partial", "snooze": [{"id": k, "label": v} for k, v in att.SNOOZE_LABEL.items()]}


def attention(args):
    """The complete authorized attention set, ten rows a page (Updates). `status` active | quiet (acknowledged or
    snoozed; required items included), optional `ticket` filter, signed cursor bound to the profile, scope, filter
    and content generations. Read-only: acknowledging and snoozing stay protected browser actions."""
    from . import companionattention as att
    cfg = common.load_config()
    out = _envelope("attention", cfg, _privacy(args, cfg))
    if not generations(cfg)[4]:
        raise PermissionError("confirm your identity in setup first")
    status = args.get("status") or "active"
    key = args.get("ticket") or None
    data = _Read(cfg)
    idx = data.index()
    raw, left = _attention_items(cfg, data.rows(), idx)
    shown = att.present(raw, out["profile_id"])
    order = lambda i: (not i["required"], i["ticket"] or "", i["id"])  # noqa: E731
    active = sorted((i for i in shown if i["presentation"]["state"] == "active"), key=order)
    quiet = sorted((i for i in shown if i["presentation"]["state"] != "active"), key=order)
    pool = [i for i in (active if status == "active" else quiet) if key is None or i["ticket"] == key]
    content = model.digest([out["scope_generation"], [(i["id"], i["generation"], i["presentation"]["state"],
                                                       i["presentation"]["until"]) for i in pool]])[:32]
    view = "attention:%s:%s" % (status, key or "")
    offset = read_cursor(args.get("cursor"), view, "", out["profile_generation"], content)
    page = pool[offset:offset + ATTENTION_PAGE]
    tasks, steps = {r["id"]: r for recs in idx.values() for r in recs}, {}
    for wid in {(i.get("task") or {}).get("workflow") for i in page} & set(tasks):  # several facts, one task: one next step
        r = tasks[wid]
        step = nextaction.card(_listed(r, data, out["privacy"]))
        steps[wid] = dict(step, link=_step_link(r["binding"]["ticket"], wid, step))
    own = lambda i: steps.get((i.get("task") or {}).get("workflow"))  # noqa: E731
    out.update(status=status, ticket=key, active_total=len(active), quiet_total=len(quiet), total=len(pool),
               offset=offset, more=offset + len(page) < len(pool),
               items=[dict(i, text=scrub(i["text"], 240), label=safe(i["label"], 80), next=own(i),
                           links={"manage": "#/companion?view=updates&alert=" + i["id"], "next": (own(i) or {}).get("link"),
                                  "ticket": "#/tickets/" + i["ticket"] if i.get("ticket") else None,
                                  "task": task_link(i["ticket"], i["task"]) if i.get("task") and i.get("ticket")
                                  else None})
                      for i in page],
               required_quiet=sum(1 for i in quiet if i["required"]), left_out=left, coverage="partial",
               semantics="Recorded alerts and reminders across your tasks. Acknowledging or snoozing changes only "
                         "what is shown, never delivery or test state; some sources may be missing",
               snooze=[{"id": k, "label": v} for k, v in att.SNOOZE_LABEL.items()])
    out["cursor"] = make_cursor(view, "", offset + len(page), out["profile_generation"], content) \
        if out["more"] else None
    return _finish(out)


def _select(args, scope, idx):
    """Session-local context: explicit > evidenced (an active execution owner) > ambiguous > absent. A ticket-like
    name in a branch is never evidence."""
    wid, key = args.get("workflow"), args.get("ticket")
    flat = {r["id"]: r for recs in idx.values() for r in recs}
    if wid:
        if wid in flat:
            return {"state": "explicit", "ticket": flat[wid]["binding"]["ticket"], "workflow": wid, "candidates": []}
        return {"state": "absent", "reason": "The selected task is unavailable in this profile", "candidates": []}
    if key:
        if not (scope.get(key) or {}).get("visible"):
            return {"state": "absent", "reason": "The selected ticket is unavailable in this profile", "candidates": []}
        recs = [r for r in idx.get(key) or [] if not r.get("archived")]
        if len(recs) > 1:
            return {"state": "ambiguous", "ticket": key, "workflow": None, "reason": "Several attempts; choose one",
                    "candidates": [{"workflow": r["id"], "ticket": key, "stage": r["stage"],
                                    "stage_label": STAGE_LABEL.get(r["stage"], r["stage"].replace("_", " ")),
                                    "repository": _repo(r["binding"]["location"]), "saved_at": r.get("updated_at"),
                                    "evidence": "workflow attempt updated %s" % (r.get("updated_at") or "unknown")}
                                   for r in recs][:10]}
        return {"state": "explicit", "ticket": key, "workflow": recs[0]["id"] if recs else None, "candidates": []}
    owned = []
    for recs in idx.values():
        for r in recs:
            own = companion.owner_state(r)
            if own and own["state"] == "active" and not r.get("archived"):
                owned.append((r, own))
    if len(owned) == 1:
        r, own = owned[0]
        return {"state": "evidenced", "ticket": r["binding"]["ticket"], "workflow": r["id"], "candidates": [],
                "evidence": "Observed execution activity associated by you (%s)" % safe(own.get("observed_at"), 40)}
    if owned:
        return {"state": "ambiguous", "ticket": None, "workflow": None,
                "reason": "Several tasks have observed execution activity; choose one",
                "candidates": [{"workflow": r["id"], "ticket": r["binding"]["ticket"], "stage": r["stage"],
                                "repository": _repo(r["binding"]["location"]), "saved_at": r.get("updated_at"),
                                "seen_at": safe(o.get("observed_at"), 40) or None,
                                "evidence": "observed execution activity %s" % safe(o.get("observed_at"), 40)}
                               for r, o in owned][:10]}
    return {"state": "absent", "reason": "No task selected", "candidates": []}


def _attempts(sel, data, privacy):
    """The attempts offered to choose from, each with what tells it from the others: its branch, how far it is and its next step. At most ten
    saved tasks, and only when somebody has to choose between them; a list of many tasks never reads them."""
    flat, out = {r["id"]: r for recs in data.index().values() for r in recs}, []
    for c in sel["candidates"]:
        r = flat[c["workflow"]]
        seen = (r.get("next") or {}).get("observations")
        if seen is None:
            try:
                seen = ((workflowstore.load(r["id"]) or {}).get("observations") or [])[-1:]
            except ValueError:  # damaged: the choice still names its repository
                seen = []
        facts = _listed(r, data, privacy)
        out.append(dict(c, branch=safe((seen or [{}])[-1].get("branch"), 120) or None, next=_step_listed(nextaction.card(facts), c["workflow"]),
                        stage_label=nextaction.stage_label(r["stage"], facts.get("handoff"), model.closed_as(r))))
    return out


# ---------------------------------------------------------------- the next step: nextaction decides, these collect

def _standing(rec, held, data=None, tk=None):
    """companionexecution.attempt_status, when the reader already knows whether another task holds the working tree: the
    same answer without looking through every saved task. tests/test_a18_next_action keeps the two equal."""
    from . import companionexecution as run, sessionproof
    want = run._want(rec, owned=held, generation=data.generation if data else None)
    code = sessionproof.attempt_problem(want)
    if code:
        return sessionproof.answer(code)
    seen = run._Captured(rec, ticket=tk, files=data.sessions() if data else None)
    sessions = run._shown(rec, want, seen)
    first = {k: sessions[0][k] for k in sessionproof.answer("matched")} if sessions else None
    if first and first["result"] == sessionproof.MATCHED:
        return first
    if want["dispatch"] != "prepared":
        return sessionproof.answer("dispatch_unknown")
    if first:
        return first
    if seen.index is None:
        return sessionproof.answer("index_missing", complete=False)
    if seen.waiting(want["approved_at"]):
        return sessionproof.answer("events_waiting", complete=False)
    lost = seen.index.since > sessionproof.instant(want["approved_at"])
    return sessionproof.answer("coverage_lost" if lost else "no_session", complete=not lost)


def _attempt_ways(rec, facts):
    """The sessionproof answer about the last handoff with every action it allows, in its own words, and where each is done."""
    from . import sessionproof
    a = facts["attempt"]
    if not a:
        return None
    again, owner = RENEWAL[_renewal(rec, companion.latest_intent(rec))], next(iter(facts["owners"]), None)
    where = {"associate": ("handoff", "sessions"), "record_outcome": ("handoff", "outcome"), "approve_again": again[1:]}
    ways = []
    for name in a["allowed"]:
        view, section = where.get(name, (None, None))
        href = "#/companion?w=%s&view=resume&section=actions" % owner["workflow"] if name == "resolve_owner" and owner else None
        ways.append({"action": name, "label": sessionproof.ACTIONS[name], "view": view, "section": section, "href": href})
    return dict({k: a[k] for k in ("result", "code", "text", "complete")}, ways=ways)


def _last_commit(tk, location):
    """The newest commit recorded for this ticket in this repository: a suggestion for the commit you check, never taken over."""
    from .companionevidence import repo_key
    here = repo_key(location)
    rows = [c for c in (tk.get("commits") or {}).values() if isinstance(c, dict) and re.fullmatch(r"[0-9a-f]{7,64}", str(c.get("sha") or ""))
            and (not c.get("repo_name") or c["repo_name"] == here)]
    last = max(rows, key=lambda c: str(c.get("date") or ""), default=None)
    return {"sha": last["sha"], "subject": safe(last.get("subject"), 80)} if last else None


def _missing(ctx):
    """What the recorded state of the code lacks for any result to count, in words."""
    return [word for k, word in verificationstatus.PARTS.items() if k not in ("repo_id", "location") and model._unknown(ctx.get(k))]


def _plan_job(rec, privacy=False):
    """The last plan job while it matters to the next step: it runs, nobody knows how it ended and nothing was decided
    since, or it ended without a plan. Only that job's file is read, and nothing is reconciled."""
    from . import companionjobs as jobs
    refs = sorted((str(j.get("at") or ""), jid) for jid, j in (rec.get("jobs") or {}).items()
                  if isinstance(j, dict) and j.get("kind") in ("generate", "improve"))
    if not refs or rec["stage"] not in nextaction.PLANNING:
        return None
    ref = rec["jobs"][refs[-1][1]]
    if ref.get("status") in ("succeeded", "superseded"):
        return None
    try:
        job = jobs.load(rec["id"], refs[-1][1])
    except ValueError:  # its file is gone; what the task says about it stays
        job = {}
    state = "cancelled" if ref.get("status") == "cancelled" else job.get("state") or ref.get("status")
    if state in ("succeeded", "superseded") or state in ("failed", "partial", "cancelled") and rec["plans"]:
        return None
    if state == "outcome_unknown":
        moved = max([str(h.get("at") or "") for h in rec["history"]] or [""])
        settled = rec["plans"] if ref["kind"] == "generate" else \
            rec["selected_plan"] != job.get("plan", rec["selected_plan"]) or moved > str(job.get("updated_at") or "")
        if settled:
            return None
    limit = job.get("reservation_expires" if state == "queued" else "deadline_epoch")
    return {"id": refs[-1][1], "kind": ref["kind"], "state": state, "since": job.get("created_at") or ref.get("at"),
            "updated": job.get("updated_at"), "reserved": job.get("reservation_usd"),
            "reason": "" if privacy else safe(job.get("reason"), 200),
            "silent": state in jobs.ACTIVE and limit is not None and jobs.clock() > float(limit)}


def _steps_left(rec, res, privacy):
    cont = res.get("continuation")
    if not cont:
        return None
    left = list(cont.get("remaining") or [])
    plan = rec["plans"].get(res.get("plan")) or {}
    said = next((x.get("text") for x in plan.get("steps") or [] if left and x["id"] == left[0]), "")
    return {"remaining": left, "revalidate": list(cont.get("revalidate") or []), "done": len(cont.get("carry_forward") or []),
            "text": "" if privacy else scrub(said, 140)}


def _release(row, privacy=False):
    """The open question which branch a ticket's work has to reach, or None. Acknowledging it does not settle it."""
    if not row or not _yours(row):
        return None
    asked = [r for r in row.get("reminders") or [] if REMINDER_LABEL.get(r["kind"]) == RELEASE_QUESTION]
    plain = "The release plan of this ticket has an open question."
    return (plain if privacy else scrub(asked[0]["text"], 240) or plain) if asked else None


def _handoff(rec, res, privacy=False):
    """The state of the last approval, with until when it holds and whether it continues started work."""
    intent, h = companion.latest_intent(rec), res.get("handoff") or {}
    if rec["stage"] not in nextaction.HANDED or not intent:
        return None
    return dict({k: h.get(k) for k in ("attempt", "dispatch", "copied", "code")}, problem=_why_not(h.get("code"), h.get("problem"), privacy),
                until=intent.get("expires_at"), continuation=intent.get("resume_stage"))


def _closure(found, rec, privacy=False, **limits):
    """What closing this task may claim (verificationstatus.decide), cut for a bounded answer, each blocker with the step that
    settles it; or why that can't be said: then nothing is allowed."""
    if not verificationstatus.readable(found):
        return {"state": "unavailable", "allowed": dict.fromkeys(verificationstatus.CLOSURES, False), "reason": nextaction.NO_CLOSURE,
                "blockers": [], "checks": [], "criteria": [], "limits": [], "needs": {}, "closed": None, "label": ""}
    out = verificationstatus.trim(_quiet(found) if privacy else found, **limits)
    return dict(out, state="known", blockers=[dict(b, step=nextaction.settling(b["code"], rec["binding"]["ticket"], rec["id"]))
                                              for b in out["blockers"]])


def _quiet(found):
    """A closing decision without any wording (privacy mode): codes, IDs, states, counts, times and the labels made of them. It is
    built from what is named here, so a field added to the decision later stays out until somebody adds it."""
    keep = lambda row, *names: {k: row[k] for k in names if k in row}  # noqa: E731

    def say(r):
        """The rule's own sentence and advice for a code, with what it names left out. An unknown code stands for itself."""
        rule = verificationstatus.BLOCKERS.get(r.get("code")) or verificationstatus.LIMITS.get(r.get("code"))
        text, repair = rule[-2:] if rule else (str(r.get("code") or "unknown").replace("_", " ") + ".", "")
        return dict(keep(r, "code", "ref", "refs", "stops", "contradicts"), detail="", repair=repair,
                    text=text.format(ref=r.get("ref") or "It", detail="(hidden)"))
    counts = lambda c: keep(c, "applicable", "verified", "excluded", "failing", "stale", "partial", "unverified", "checks", "open_checks")  # noqa: E731
    prs = lambda p: keep(p, "state", "merged", "open", "other", "reason_needed")  # noqa: E731
    scope, done, again = found["scope"], found.get("closed"), found.get("reopened")
    out = keep(found, "v", "baseline", "revision", "digest", "label")
    out.update(allowed=keep(found["allowed"], *verificationstatus.CLOSURES), needs=keep(found["needs"], *verificationstatus.CLOSURES),
               counts=counts(found["counts"]), pr=prs(found["pr"]), blockers=[say(r) for r in found["blockers"]],
               limits=[say(r) for r in found["limits"]],
               scope=dict(keep(scope, "state", "confirmed", "label"), gaps=[VEILED] * len(scope["gaps"]),
                          left_out=[dict(keep(r, "code", "what", "ids"), reason="") for r in scope["left_out"]]),
               criteria=[dict(keep(r, "id", "state", "evidence"), reason="", proof=None, was=None) for r in found["criteria"]],
               checks=[dict(keep(r, "id", "optional", "state", "at", "evidence"), text="Check %s (text hidden)" % r["id"][:10], reason="", by=None,
                            proof=None, was=None) for r in found["checks"]],
               reopened=dict(keep(again, "at", "to", "closed_as", "reviewed"), reason=VEILED) if again else None, closed=None)
    if done:
        out["closed"] = dict(keep(done, "as", "at", "label", "scope"), counts=counts(done.get("counts") or {}), decision=VEILED, rationale="",
                             pr=keep(done.get("pr") or {}, "merged"), limits=[say(r) for r in done["limits"]],
                             contradicted=[say(r) for r in done["contradicted"]], reopen=None)
    return out


def task_facts(rec, res, data, privacy=False):
    """What nextaction.decide has to know of one task, from what this answer read: its record, companion.resume's candidate
    of the same revision, who holds its working tree and its ticket's row. Nothing is written, started or acknowledged."""
    intent = companion.latest_intent(rec)
    owners = [o for o in data.owners().get(common.norm_path(rec["binding"]["location"]), []) if o["workflow"] != rec["id"]]
    open_ = rec["stage"] in nextaction.HANDED and intent and companion.intent_state(intent) in model.OPEN_DISPATCH
    gone = rec.get("archived")
    closure = res.get("closure") if verificationstatus.readable(res.get("closure")) else None
    return {"ticket": rec["binding"]["ticket"], "workflow": rec["id"], "stage": rec["stage"], "resume_stage": rec.get("resume_stage"),
            "archived": (not privacy and safe(gone.get("reason"), 160) or True) if gone else None,
            "revision": rec["revision"], "saved_at": rec.get("updated_at"), "behind": res["delta"]["unprocessed_total"],
            "recovery": [{"state": r["state"], "reason": safe(r["reason"], 300), "action": safe(r["action"], 300),
                          "blocking": r["blocking"]} for r in _told(res["recovery"], privacy)],
            "owners": owners, "handoff": _handoff(rec, res, privacy),
            "attempt": _standing(rec, bool(owners), data, data.record(rec["binding"]["ticket"])) if open_ else None,
            "job": _plan_job(rec, privacy), "release": _release(data.row(rec["binding"]["ticket"]), privacy),
            "unread": 0 if res["delta"]["first_use"] else res["unread_total"], "plan": nextaction.plan_state(rec, bare=privacy),
            "child": nextaction.child_state(rec), "steps": _steps_left(rec, res, privacy),
            "closure": _quiet(closure) if privacy and closure else closure}


def _listed(slim, data, privacy=False):
    """task_facts for one row of a list, from its summary and what this answer read anyway: the same rules over the few
    fields the summary keeps (`next`, nextaction.saved). A summary without them gives `coarse` facts. No checkpoint is opened.
    Read a job file, the captured sessions or an approval context only where the step depends on them."""
    more, key, stage = slim.get("next"), slim["binding"]["ticket"], slim["stage"]
    held = [o for o in data.owners().get(common.norm_path(slim["binding"]["location"]), []) if o["workflow"] != slim["id"]]
    out = {"ticket": key, "workflow": slim["id"], "stage": stage, "resume_stage": slim.get("resume_stage"), "archived": None,
           "revision": slim["revision"], "saved_at": slim.get("updated_at"), "behind": 0, "owners": held,
           "release": _release(data.row(key), privacy), "recovery": [], "handoff": None, "attempt": None, "job": None, "unread": 0,
           "plan": {"saved": bool(slim.get("selected_plan")), "current": True}, "steps": {"remaining": [""]},
           "closure": None, "closed": slim.get("closed"), "listed": True}
    if not isinstance(more, dict) or more.get("v") != nextaction.V:
        busy = [k for k, j in (slim.get("jobs") or {}).items() if isinstance(j, dict) and j.get("status") in nextaction.JOB_OPEN]
        unsure = (slim.get("overlays") or {}).get("execution_status_unknown") and stage in nextaction.HANDED
        return dict(out, coarse=True, recovery=_told([
            {"state": k, "reason": o.get("reason"), "action": o.get("recovery"), "blocking": True}
            for k, o in (slim.get("overlays") or {}).items() if isinstance(o, dict) and k in ("blocked", "stale")], privacy),
                    job={"id": busy[-1], "state": "running", "kind": None} if busy else None,
                    handoff={"dispatch": "unknown"} if unsure else None)
    from . import companionevidence as evidence
    base = dict(slim["baselines"][slim["baseline"]], source_revision=more["source_revision"])
    rec = dict(slim, baselines={slim["baseline"]: base}, **{k: more[k] for k in ("approvals", "observations", "jobs", "history")})
    source = data.source(key)
    # Only an observed branch or an open handoff needs anything beyond the table projection.
    tk = data.record(key) if stage in nextaction.HANDED or companion.observation(rec).get("branch") else {}
    ctx = {"repository_available": data.exists(slim["binding"]["location"]), "requirements_source": _revision(source)}
    intent = companion.latest_intent(rec)
    if intent and stage in nextaction.HANDED:
        state = companion.intent_state(intent)
        why, code = None, None
        if state == "prepared" and companion.intent_expired(intent):
            why, code = nextaction.EXPIRED, "expired"
        elif state == "prepared" and intent.get("profile_generation", data.generation) != data.generation:
            why, code = "profile changed after approval; review again", "profile_changed"
        elif state == "prepared":
            current = companion.recorded_context(rec, tk, data.generation, ctx["requirements_source"], ctx["repository_available"])
            if model.digest(current) != intent.get("context_digest"):
                why, code = nextaction.MOVED, "context_changed"
        out["handoff"] = {"dispatch": state, "copied": bool(intent.get("copied_at")), "until": intent.get("expires_at"),
                          "problem": why, "code": code, "continuation": intent.get("resume_stage")}
        if state in model.OPEN_DISPATCH:
            out["attempt"] = _standing(rec, bool(held), data, tk)
    return dict(out, recovery=_told(evidence.recovery(rec, ctx, tk, {}, bool(source.get("card"))), privacy),
                job=_plan_job(rec, privacy), unread=more["unread"], plan=more["plan"], steps=more["steps"], child=more["child"])


def standing(rec, cfg, closure):
    """(stage, next step) of one task in words, for a text that is written outside these reads (companiondrafts): a list's facts
    and the closing decision the writer has already."""
    data, gone = _Read(cfg), rec.get("archived")
    facts = dict(_listed(workflowstore.slim(rec), data), closure=closure,
                 archived=(safe(gone.get("reason"), 160) or True) if gone else None)
    step = nextaction.card(facts)
    return (nextaction.stage_label(rec["stage"], facts["handoff"], model.closed_as(rec)),
            step["label"] + (": " + step["text"] if step["text"] else "."))


def _words(rec, res, handoff):
    """(stage label, situation label) of a task: its handoff is never called ready once it can't be used, and a closed task says
    how it was closed."""
    name = nextaction.stage_label(rec["stage"], handoff, model.closed_as(rec))
    return name, name if res["situation"] in ("handoff", "completed") and rec["stage"] != "paused" else \
        SITUATIONS.get(res["situation"], res["situation"])


def _workflow_context(rec, res, facts, privacy):
    from . import companionevidence as evidence
    cov = res["measures"]["plan_coverage"] or {}
    blocking = [r for r in res["recovery"] if r["blocking"]]
    stage_label, situation = _words(rec, res, facts["handoff"])
    return {
        "workflow": rec["id"], "revision": res["revision"], "stage": res["durable_stage"], "resume_stage": res["stage"],
        "situation": res["situation"], "situation_label": situation,
        "selected_plan": rec["selected_plan"], "approved_plan": rec["approved_plan"],
        "checkpoint": {"id": "r%d" % rec["revision"], "revision": rec["revision"], "at": rec.get("updated_at"),
                       "ingested_at": rec.get("ingested_at")},
        "coverage": {"state": cov.get("state"), "percent": cov.get("percent"), "label": cov.get("label") or
                     "Evaluation unavailable", "baseline": cov.get("baseline") or rec["baseline"],
                     "reason": safe(cov.get("reason"), 200) or None},
        "freshness": {"state": "unknown" if res["delta"]["unprocessed_total"] else "current",
                      "at": rec.get("ingested_at"), "unprocessed": res["delta"]["unprocessed_total"]},
        "progress": res["measures"]["implementation_progress"],
        "verification": {k: res["measures"]["functional_verification"][k] for k in ("percent", "numerator", "denominator")},
        "owner": (res.get("ownership") or {}).get("label") or "No execution owner",
        "actions": res["available_actions"], "unread": res["unread_total"],
        "recovery": [{"state": r["state"], "label": RECOVERY_LABEL.get(r["state"], "Review"), "blocking": r["blocking"]}
                     for r in res["recovery"]][:5],
        "blocking": bool(blocking), "unread_limit": evidence.UNREAD_LIMIT,
        "stage_label": stage_label, "archived": bool(rec.get("archived")),
        "repository": _repo(rec["binding"]["location"]), "summary": scrub(rec.get("summary"), 300) or None,
        "saved_at": rec.get("updated_at"), "has_plan": bool(res.get("plan")),
        "handoff": {k: (facts["handoff"] or res.get("handoff") or {}).get(k) for k in ("dispatch", "copied", "problem", "code", "until")},
        "continuation": bool(res.get("continuation")),
        "closure": _short_closure(res.get("closure"), rec, privacy) if rec["stage"] in ("awaiting_verification", "pr_review", "completed") else None}


def _short_closure(found, rec, privacy):
    """What the pane says about closing: what is proven, which closures are allowed and what stays unconfirmed."""
    c = _closure(found, rec, privacy)
    done = c["closed"] or {}
    return {"state": c["state"], "label": safe(done.get("label") or c["label"] or c.get("reason"), 200), "allowed": c["allowed"],
            "closed": done.get("as"), "limits": [{"code": x["code"], "text": scrub(x["text"], 200)}
                                                 for x in (done.get("limits") if done else c["limits"])[:5]],
            "contradicted": [{"code": x["code"], "text": scrub(x["text"], 200), "contradicts": bool(x.get("contradicts"))}
                             for x in (done.get("contradicted") or [])[:3]]}


def suggestion(sel, cards, idx, privacy=False):
    """Without a selection: one labelled suggestion from authorized durable work (an evidenced execution owner, else
    the top unfinished saved workflow or recorded activity). Never a selection: Use selects it, for viewing only."""
    if sel.get("state") == "evidenced":
        r = next((r for recs in idx.values() for r in recs if r["id"] == sel["workflow"]), None)
        return {"ticket": sel["ticket"], "workflow": sel["workflow"], "basis": safe(sel.get("evidence"), 200),
                "source": "execution_owner", "legacy": False, "attempts": 1,
                "stage": r["stage"] if r else None, "stage_label": STAGE_LABEL.get(r["stage"]) if r else None,
                "repository": _repo(r["binding"]["location"]) if r else None,
                "saved_at": r.get("updated_at") if r else None}
    if sel.get("state") != "absent":
        return None
    for c in cards:
        if c["group"] == "completed" or not (c.get("workflow") or c.get("attempts") or c["stage"] == "legacy"):
            continue
        r = next((r for r in idx.get(c["ticket"]) or [] if r["id"] == c.get("workflow")), None)
        return {"ticket": c["ticket"], "workflow": c.get("workflow"), "basis": _reason_listed(c, privacy, 200),
                "source": "planner", "legacy": c["stage"] == "legacy", "attempts": len(c.get("attempts") or []),
                "stage": c["stage"], "stage_label": STAGE_LABEL.get(c["stage"], c["stage"].replace("_", " ")),
                "repository": _repo(r["binding"]["location"]) if r else None,
                "saved_at": r.get("updated_at") if r else None, "why": _reason_listed(c, privacy)}
    return None


def snapshot(args=None):
    """The persistent companion summary (Focus / Evidence / Attention) plus the first planner items."""
    args = args or {}
    cfg = common.load_config()
    privacy = _privacy(args, cfg)
    out = _envelope("snapshot", cfg, privacy)
    out.update(context={"state": "absent", "reason": "No task selected", "candidates": []},
               database_context=database_context(cfg, args), workflow_context=None, sources=_sources(cfg),
               capabilities=capabilities(cfg), focus=None, next_action=None, items=[], more=False, cursor=None,
               attention_summary={"total": 0, "recorded": 0, "active": 0, "items": [], "more": False, "by_kind": {},
                                  "hidden": {"acknowledged": 0, "snoozed": 0, "total": 0, "listed": 0},
                                  "initial": 3, "left_out": 0, "semantics": "Nothing read",
                                  "coverage": "unavailable", "snooze": []},
               empty=None, state="ready", reconcile=None, suggestion=None)
    if not _confirmed(cfg):
        _forget()
        out.update(state="identity_unconfirmed", empty="Confirm your identity and scope in Setup. Nothing of yours "
                                                       "is shown until then.",
                   next_action=nextaction.decide({"identity": False}))
        return _finish(out)
    data = _Read(cfg)
    idx = data.index()
    stale = data.reconcilable()
    out["reconcile"] = {"count": stale, "label": "%d task%s saved before your profile changed still fit%s it: "
                                                 "reconcile to show %s again" % (
                            stale, "" if stale == 1 else "s", "s" if stale == 1 else "", "it" if stale == 1 else "them"),
                        "note": "Tasks outside your profile stay hidden and unchanged"} if stale else None
    planner_data, rows = _cards(data, idx, _pinned(args))
    cards = planner_data["items"]
    gen = _content(out["profile_generation"], "all", cards)
    out["items"], n = _page(_shown_cards(cards[:20], data, idx, privacy), 0, lambda rs: dict(out, items=rs), 20)
    out["more"] = n < len(cards)
    out["cursor"] = make_cursor("planner:all", "", n, out["profile_generation"], gen) if out["more"] else None
    out["attention_summary"] = _attention(cfg, rows, idx, out["profile_id"])
    sel = _select(args, data.scope, idx)
    if sel["candidates"]:
        sel["candidates"] = _attempts(sel, data, privacy)
    out["context"] = sel
    res = facts = None
    if sel.get("workflow"):
        rec = companion.get(sel["workflow"])
        res, _, _ = companion.resume_record(rec, idx)
        facts = task_facts(rec, res, data, privacy)
        out["workflow_context"] = _workflow_context(rec, res, facts, privacy)
    if sel.get("ticket"):
        row = next((r for r in rows if r["key"] == sel["ticket"]), None) or {}
        said = []
        if row.get("release"):
            said.append("Release: " + scrub(row["release"].get("label"), 120))
        if res is not None:
            said.append("Stage: " + GROUP_LABELS.get(res["durable_stage"], res["durable_stage"].replace("_", " ")))
            if res["unread_total"]:
                said.append("%d change(s) since your last review" % res["unread_total"])
        out["focus"] = {"ticket": sel["ticket"], "title": HIDDEN if privacy else safe(row.get("title") or
                                                                                       row.get("title_hint"), 200),
                        "repository": _repo(next((r["binding"]["location"] for r in idx.get(sel["ticket"], [])
                                                  if r["id"] == sel.get("workflow")), "")) if sel.get("workflow") else None,
                        "facts": said[:3], "jira_status": safe(row.get("jira_status"), 60) or "Unavailable",
                        "links": {"ticket": "#/tickets/" + sel["ticket"], "delivery": delivery_link(sel["ticket"]),
                                  "companion": "#/companion?w=%s" % (sel.get("workflow") or "")}}
    out["suggestion"] = suggestion(sel, cards, idx, privacy)
    if not rows:
        out.update(state="empty", empty="No recorded work yet. Work in a repository in your scope with Claude Code; "
                                        "captured tickets, plans and evidence appear here.")
    out["next_action"] = nextaction.decide({
        "task": facts, "empty": not rows, "ready": _ready(cfg) if not rows else None, "suggestion": out["suggestion"],
        "reconcile": stale, "selection": _choice(args, sel, idx)})
    return _finish(out, (lambda o: o.update(items=o["items"][:10]),
                         lambda o: o["attention_summary"].update(items=o["attention_summary"]["items"][:3])))


def _ready(cfg):
    """What setup says to do first (readiness.py), for a home without any recorded work."""
    from . import readiness
    try:
        return readiness.read(cfg)["next"]
    except Exception:  # noqa: BLE001 - the Setup page says what is wrong
        return None


def _choice(args, sel, idx):
    """The selection as nextaction.decide takes it: how many attempts wait for a choice, and whether what was asked for
    is no longer there for you."""
    n = len([r for r in idx.get(sel.get("ticket")) or [] if not r.get("archived")]) or len(sel["candidates"])
    return dict(sel, count=n, evidence=[c["workflow"] for c in sel["candidates"]][:5],
                gone=sel["state"] == "absent" and bool(args.get("workflow") or args.get("ticket")))


def _content(generation, group, pool):
    """Content generation of a planner listing: an insert or stage change invalidates its cursors."""
    return model.digest([generation, group, [(c["ticket"], c["stage"], c["workflow"]) for c in pool]])[:32]


def _privacy(args, cfg):
    from . import configstore
    if args.get("privacy") is not None:
        return args["privacy"] is True
    return configstore.get(cfg, "companion.privacy", False) is True


def _pinned(args):
    pins = args.get("pinned") or []
    return [p for p in pins if isinstance(p, str) and _KEY.fullmatch(p)][:10]


# ---------------------------------------------------------------- planner (FLOW-12)

def planner(args=None):
    args = args or {}
    cfg = common.load_config()
    privacy = _privacy(args, cfg)
    out = _envelope("planner", cfg, privacy)
    if not _confirmed(cfg):
        _forget()
        out.update(state="identity_unconfirmed", items=[], groups=[], completed={"collapsed": True, "count": 0},
                   group="all", scope="Nothing is listed until your identity is confirmed", total=0, more=False,
                   cursor=None, empty="Confirm your identity and scope in Setup first.")
        return _finish(out)
    group = args.get("group") or "all"
    if group != "all" and group not in GROUP_LABELS and group not in GROUP_SETS:
        raise ValueError("unknown planner group")
    source = _Read(cfg)
    idx = source.index()
    data, rows = _cards(source, idx, _pinned(args))
    members = GROUP_SETS.get(group, (group,))
    pool = data["items"] + data["completed"]["items"] if group in ("all", "completed") else data["items"]
    pool = [c for c in pool if group == "all" and c["group"] != "completed" or c["group"] in members]
    gen = _content(out["profile_generation"], group, pool)
    offset = read_cursor(args.get("cursor"), "planner:" + group, "", out["profile_generation"], gen)
    out.update(state="ready" if rows else "empty", group=group, scope=data["scope"],
               groups=[{"id": g, "label": GROUP_LABELS[g], "count": data["groups"].get(g, 0)} for g in GROUP_LABELS],
               completed={"collapsed": group != "completed", "count": data["completed"]["count"]},
               total=len(pool), empty=None if rows else "No recorded work yet. Captured tickets appear here.")
    out["items"], n = _page(_shown_cards(pool[offset:offset + PAGE_SIZE], source, idx, privacy), 0,
                            lambda rs: dict(out, items=rs))
    out["offset"] = offset
    out["more"] = offset + n < len(pool)
    out["cursor"] = make_cursor("planner:" + group, "", offset + n, out["profile_generation"], gen) \
        if out["more"] else None
    return _finish(out)


# ---------------------------------------------------------------- one workflow

def _wid(value):
    if not isinstance(value, str) or not _WID.fullmatch(value):
        raise ValueError("invalid workflow ID")
    return value


def _start(operation, args):
    cfg = common.load_config()
    if not generations(cfg)[4]:
        raise PermissionError("confirm your identity in setup first")
    wid = _wid(args.get("workflow"))
    rec = companion.get(wid)
    return cfg, rec, _envelope(operation, cfg, _privacy(args, cfg))


def _action_rows(res, rec):
    names = res["available_actions"]
    stage = rec["stage"]
    rows = [{"name": n, "available": True, "reason": ""} for n in names]
    extra = []
    if stage in model.ACTIVE:
        extra.append({"name": "Pause", "available": True, "reason": "Task pause only; capture keeps running"})
    if stage in model.ACTIVE | {"paused", "completed"}:
        extra.append({"name": "Verify Requirements", "available": True, "reason": ""})
    if stage in {"awaiting_verification", "pr_review"}:
        extra.append({"name": "Complete", "available": True,
                      "reason": "Gated: every applicable criterion Verified, PR merged or not required, no open "
                                "PR or UAT gap"})
    if stage == "completed":
        extra.append({"name": "Reopen", "available": True, "reason": "Explain why; completion history is kept"})
    if res["unread_total"]:
        extra.append({"name": "Mark changes reviewed", "available": True, "reason": ""})
    if stage != "completed":
        extra.append({"name": "Cancel", "available": True, "reason": "Cancels a pending job or handoff; nothing is "
                                                                     "rolled back"})
    seen = {r["name"] for r in rows}
    return rows + [e for e in extra if e["name"] not in seen]


def _ledger_rows(rows, evidence_limit):
    out = []
    for r in rows:
        cited = r.get("evidence") or []
        out.append({"criterion": r["criterion"], "text": safe(r.get("text"), 300), "status": r["status"],
                    "excluded": r["excluded"], "failing": r.get("failing", False), "basis": r.get("basis") or [],
                    "plan_steps": (r.get("plan_steps") or [])[:20], "applicable_revision": r.get("applicable_revision"),
                    "observed_at": r.get("observed_at"), "invalidation": safe(r.get("invalidation"), 300),
                    "applicability": _applicability_text(r),
                    "evidence": [{k: (safe(v, 200) if isinstance(v, str) else v) for k, v in c.items()}
                                 for c in cited[:evidence_limit]], "evidence_total": len(cited)})
    return out


def _applicability_text(row):
    if row["excluded"]:
        return "Excluded with developer rationale; not in the denominator"
    if row["status"] == "Verified":
        return "Verified by current applicable %s evidence" % "/".join(row.get("basis") or ["captured"])
    if row.get("failing"):
        return "Missing: a current mapped check failed"
    cited = row.get("evidence") or []
    reasons = lambda state: sorted({c.get("reason") for c in cited if c.get("applicability") == state  # noqa: E731
                                    and c.get("reason")})
    parts = []
    if reasons("historical"):  # observed under a context that has since changed
        parts.append("earlier evidence no longer applies (%s)" % "; ".join(reasons("historical")))
    if reasons("unknown"):  # its context was never captured: not known to be old, not known to apply
        parts.append("applicability unknown (%s)" % "; ".join(reasons("unknown")))
    if parts:
        return safe("%s: %s" % (row["status"], "; ".join(parts)), 300)
    if row.get("invalidation"):
        return "%s: earlier evidence no longer applies (%s)" % (row["status"], safe(row["invalidation"], 160))
    return "%s: no current applicable evidence" % row["status"]


def resume_graph(cfg, key, wid, since, privacy=False):
    """The Evidence Graph's delta since the task's checkpoint, read after the resume candidate exists (one way: the
    graph never calls back). Any failure → {state: "unavailable", reason}; the rest of the view is unchanged."""
    try:
        from . import graphviews
        return graphviews.resume(key, wid, since, cfg, privacy)
    except Exception as exc:
        return {"state": "unavailable", "reason": "the evidence graph could not be read (%s)" % type(exc).__name__}


def detail(wid, args=None):
    """RESUME-02 view of one workflow, with only its stage-appropriate actions, its decisions (FLOW-05) and its
    impact suggestions from recorded links (FLOW-06)."""
    from . import companiondrafts, companionexecution, companionimpact, companionjobs
    args = dict(args or {}, workflow=wid)
    cfg, rec, out = _start("detail", args)
    data = _Read(cfg)
    res, tk, ledger = companion.resume_record(rec, data.index())
    facts = task_facts(rec, res, data, out["privacy"])
    stage_words, situation = _words(rec, res, facts["handoff"])
    key = rec["binding"]["ticket"]
    card = brief.jira_card(key) or {}
    baseline = rec["baselines"][rec["baseline"]]
    ctx = res["context"]
    plan_ids = companion.plan_order(rec)  # oldest first: version numbers follow creation, not plan IDs
    candidates = rec.get("candidates") or {}
    jobs = [companionjobs.public(j) for j in companionjobs.jobs(wid)]
    active = [j for j in jobs if j["state"] in companionjobs.ACTIVE
              and (rec["jobs"].get(j["id"]) or {}).get("status") != "cancelled"]
    rel = tk.get("release") if isinstance(tk.get("release"), dict) else {}
    cont = res["continuation"]
    out.update(
        workflow=wid, revision=rec["revision"], ticket=key, title=HIDDEN if out["privacy"] else safe(tk.get("title") or
                                                                                                    tk.get("title_hint")),
        repository=_repo(rec["binding"]["location"]), stage=rec["stage"], resume_stage=res["stage"],
        situation=res["situation"], situation_label=situation, stage_label=stage_words,
        archived=bool(rec.get("archived")), resume_id=res["id"], context_digest=res["context_digest"],
        last_session=rec.get("session"), last_checkpoint=rec.get("updated_at"), selected_plan=rec["selected_plan"],
        approved_plan=rec["approved_plan"] or None, child_plan=rec.get("child_plan"),
        approved_label="No approved plan" if not rec["approved_plan"] else "Approved version " + rec["approved_plan"][:14],
        next_action=nextaction.decide({"task": facts}), attempt=_attempt_ways(rec, facts), held_by=facts["owners"][:3],
        closure=_closure(res.get("closure"), rec, out["privacy"]) if res["situation"] in ("B", "C", "D", "completed") else None,
        actions=_action_rows(res, rec), progress={k: (v or [])[:50] for k, v in (res["progress"] or {}).items()},
        measures={"plan_coverage": res["measures"]["plan_coverage"],
                  "implementation_progress": res["measures"]["implementation_progress"],
                  "functional_verification": dict(res["measures"]["functional_verification"],
                                                  gaps=res["measures"]["functional_verification"]["gaps"][:50],
                                                  label="verified criterion weight / applicable criterion weight")},
        continuation={k: (v[:30] if isinstance(v, list) else v) for k, v in cont.items()} if cont else None,
        changes={"total": res["delta"]["total"], "items": res["delta"]["items"][:10], "more": res["delta"]["total"] > 10,
                 "first_use": res["delta"]["first_use"], "watermark": res["delta"]["watermark"],
                 "unprocessed_total": res["delta"]["unprocessed_total"],
                 "label": "No previous checkpoint" if res["delta"]["first_use"] and not res["delta"]["total"] else None},
        context={"head": ctx.get("head"), "worktree": ctx.get("worktree"),
                 # Hidden values are left out, never replaced: the context form starts from them and sends what it shows.
                 **{k: None if out["privacy"] else safe(ctx.get(k), 200) or None for k in ("branch", "config", "environment")},
                 "hidden": [k for k in ("branch", "config", "environment") if out["privacy"] and ctx.get(k)],
                 "missing": _missing(ctx), "last_commit": None if out["privacy"] else _last_commit(tk, rec["binding"]["location"]),
                 "observation": ctx.get("observation"), "observed_at": ctx.get("observed_at"),
                 "repository_available": ctx.get("repository_available"), "coverage": ctx.get("coverage"),
                 "reason": safe(ctx.get("reason"), 200), "changed": res["changes"][:10]},
        recovery=[dict(r, label=RECOVERY_LABEL.get(r["state"], "Review")) for r in _told(res["recovery"], out["privacy"])][:10],
        handoff=dict(res["handoff"], problem=_why_not(res["handoff"].get("code"), res["handoff"].get("problem"), out["privacy"])), ownership=res.get("ownership"), switch=res["switch"],
        prs=[{k: (safe(v, 200) if isinstance(v, str) else v) for k, v in p.items()} for p in res["prs"]][:10],
        ci=[{k: (safe(v, 200) if isinstance(v, str) else v) for k, v in c.items()} for c in res.get("ci") or []][:10],
        plan_versions=[{"id": p, "source": rec["plans"][p]["source"], "parent": rec["plans"][p]["parent"],
                        "selected": p == rec["selected_plan"], "approved": p == rec["approved_plan"],
                        "candidate": (candidates.get(p) or {}).get("state"),
                        "baseline_current": rec["plans"][p]["baseline"] == rec["baseline"], "number": i + 1}
                       for i, p in enumerate(plan_ids)][-20:],
        plan_versions_total=len(plan_ids),
        verification={"rows": _ledger_rows(ledger["rows"][:20], 5), "more": len(ledger["rows"]) > 20,
                      "percent": ledger["percent"], "numerator": ledger["numerator"],
                      "denominator": ledger["denominator"], "gaps": ledger["gaps"][:50]},
        baseline={"id": baseline["id"], "completeness": baseline["completeness"],
                  "criteria": [{"id": c["id"], "text": safe(c["text"], 300), "weight": c["weight"],
                                "excluded": c["excluded"]} for c in baseline["criteria"][:50]],
                  "criteria_total": len(baseline["criteria"]),
                  "label": "Plan coverage" if baseline["completeness"] == "complete" else "Coverage of available criteria",
                  "gaps": [safe(g, 200) for g in ((baseline.get("coverage") or {}).get("gaps") or [])[:10]]},
        jira={"status": safe(card.get("status"), 100) or "Unavailable", "priority": safe(card.get("priority"), 100)
              or "Unavailable", "coverage": baseline["completeness"]},
        decisions=[{"text": safe(d.get("text"), 300), "source": d.get("source"), "at": d.get("at"),
                    "kind": d.get("kind")} for d in rec["decisions"][-5:]],
        knowledge=_bare_lists(companiondrafts.decisions(rec, tk, companion.observation(rec).get("environment")), out["privacy"]),
        impact=_bare_lists(companionimpact.suggestions(rec, tk, cfg), out["privacy"], keep=("limits",)),
        # Left out, not replaced: Pause and Save checkpoint start from it and would save what they are given.
        summary=None if out["privacy"] else safe(rec.get("summary"), 1000), summary_hidden=bool(out["privacy"] and rec.get("summary")),
        sessions=companionexecution.observed_sessions(rec) if rec["stage"] in {"approved", "execution_ready"} else [],
        jobs={"active": [_job(j) for j in active][:3], "total": len(jobs)},
        delivery={"release": safe((rel.get("v") and brief_release(rel)) or "", 200) or None,
                  "reminders": [{"kind": r.get("kind"), "label": REMINDER_LABEL.get(r.get("kind"), "Delivery reminder"),
                                 "text": safe(r.get("text"), 250)} for r in (rel.get("reminders") or [])[:3]
                                if isinstance(r, dict)],
                  "guidance": "Open the ticket's delivery details for repository-specific base, PR target, QA and UAT"},
        rollup=_rollup(data, key),
        overlays={k: dict(v, reason=VEILED, recovery=VEILED) if out["privacy"] else v for k, v in rec["overlays"].items() if v},
        database_context=database_context(cfg, args),
        links={"ticket": "#/tickets/" + key, "delivery": delivery_link(key), "database": "#/db"})
    if out["rollup"]:
        out["rollup"] = {"label": out["rollup"]["label"], "total": out["rollup"]["total"],
                         "completed": out["rollup"]["completed"], "hidden": out["rollup"]["hidden"],
                         "unfinished": [{"workflow": r["workflow"], "stage": r["stage"], "repository": _repo(r["location"])}
                                        for r in out["rollup"]["unfinished"]][:10]}
    out["graph"] = resume_graph(cfg, key, wid, rec.get("graph_checkpoint"), out["privacy"])
    companion.authorize(rec)
    from . import graphviews   # the graph delta shrinks first, so the rest of the view stays as it was
    return _finish(out, (graphviews.shrink_resume,
                         lambda o: o["verification"].update(rows=o["verification"]["rows"][:5], more=True),
                         lambda o: o["changes"].update(items=o["changes"]["items"][:3]),
                         lambda o: o.update(plan_versions=o["plan_versions"][-5:]),
                         lambda o: o["impact"].update(items=o["impact"]["items"][:3], more=o["impact"]["total"] > 3),
                         lambda o: o["knowledge"].update(current=o["knowledge"]["current"][:2],
                                                         history=o["knowledge"]["history"][:2],
                                                         rejected=o["knowledge"]["rejected"][:2])))


def _bare_lists(view, privacy, keep=()):
    """A view of recorded knowledge; in privacy mode its counts and its own words, without the items it lists."""
    return {k: [] if isinstance(v, list) and k not in keep else v for k, v in view.items()} if privacy else view


def brief_release(rel):
    from . import release
    return release.release_label(rel)


def _job(j):
    keep = ("id", "kind", "state", "phase", "attempt", "created_at", "updated_at", "dispatched_at", "reason", "result",
            "evaluation_state", "retry_of", "plan", "baseline", "reservation_usd", "purpose")
    out = {k: j.get(k) for k in keep}
    out["omitted"] = [safe(x, 160) for x in (j.get("omitted") or [])[:5]]
    out["evidence_files"] = len(j.get("evidence_files") or [])
    out["history"] = [{"state": h.get("state"), "at": h.get("at"), "reason": safe(h.get("reason"), 200)}
                      for h in (j.get("history") or [])[-5:]]
    out["label"] = {"queued": "Queued", "running": "Running", "cancel_requested": "Cancel requested",
                    "succeeded": "Succeeded", "partial": "Partial", "failed": "Failed", "cancelled": "Cancelled",
                    "outcome_unknown": "Outcome unknown", "superseded": "Superseded"}.get(j.get("state"), "Unknown")
    return out


# ---------------------------------------------------------------- Jev Review (FLOW-13 / PLAN-03)

def _evaluation_view(e):
    cov = e.get("coverage") or {}
    answers = e.get("answers") or {}
    return {"id": e.get("id"), "plan": e.get("plan"), "origin": e.get("origin") or jev.ORIGINS["jev"],
            "provider": e.get("provider"), "model": e.get("model"), "rubric": e.get("rubric"),
            "state": e.get("state"), "label": "Evaluation unavailable" if e.get("state") == "unavailable"
            else cov.get("label") or "Coverage", "percent": cov.get("percent"), "numerator": cov.get("numerator"),
            "denominator": cov.get("denominator"), "counts": cov.get("counts"),
            "reason": safe(cov.get("reason") or e.get("reason"), 300) or None, "stale": bool(e.get("stale")),
            "at": e.get("at"), "partial": bool(e.get("partial")), "unevaluated": len(e.get("unevaluated") or []),
            "answers": [{"criterion": cid, "status": (a or {}).get("status"), "confidence": (a or {}).get("confidence"),
                         "origin": (a or {}).get("origin") or e.get("origin")}
                        for cid, a in sorted(answers.items())][:50],
            "confidence_note": "Confidence describes the answer distribution; it never changes coverage or approves",
            "note": safe(e.get("note"), 500) or None}


def review(args):
    from . import companionevidence as evidence, companionjobs, companionplanning as planning, modelbudget
    cfg, rec, out = _start("review", args)
    wid = rec["id"]
    current = companion.context(rec)
    tk, rows = evidence.current_sources(rec)
    recovery = _told(evidence.recovery(rec, current, tk, rows, bool(brief.jira_card(rec["binding"]["ticket"]))), out["privacy"])
    sel = rec["selected_plan"]
    plan = rec["plans"].get(sel) if sel else None
    base = rec["baselines"][rec["baseline"]]
    evals = [e for _, e in sorted((rec.get("evaluations") or {}).items()) if isinstance(e, dict) and e.get("plan") == sel]
    jev_rows = [e for e in evals if e.get("origin") != "developer assessment"]
    dev_rows = [e for e in evals if e.get("origin") == "developer assessment"]
    usable = companionjobs.latest_evaluation(rec, sel) if sel else None
    reason = jev.preflight(cfg, companionjobs.acknowledgement()) or jev.UNAVAILABLE
    evaluation = _evaluation_view(jev_rows[-1]) if jev_rows else {
        "state": "unavailable", "label": "Evaluation unavailable", "reason": reason, "origin": jev.ORIGINS["jev"],
        "percent": None, "requested": False}
    gaps = planning.gap_review(base, plan, usable)["open"] if plan else []
    quality = _quality(rec, plan, out["profile_generation"], out["privacy"]) if plan else None
    compare = None
    if plan and plan.get("parent"):
        old = companionjobs.latest_evaluation(rec, plan["parent"])
        if old and usable:
            compare = planning.compare(old, usable, rec["baselines"].get(old.get("baseline")),
                                       rec["baselines"].get(usable.get("baseline")))
        else:
            compare = {"comparable": False, "reasons": ["no usable evaluation of both versions"], "direction":
                       "not comparable", "advisory": "Advisory only; 100% is never required to execute"}
    ceiling, why = modelbudget.call_ceiling(cfg, "companion_improve")
    editable, advice = rec["stage"] in companionjobs.EDITABLE, companionjobs.improve_advice(rec)
    improve = {"action": "Improve Plan", "available": bool(plan) and editable,
               "reason": "" if plan and editable else "Save a plan first" if not plan else
               "Execution has started; revise through Pause and a child plan",
               "modes": {"claude": {"available": bool(plan) and editable and ceiling is not None, "reason": why,
                                    "suggested": advice["suggest"], "advice": safe(advice["reason"], 600)},
                         "manual": {"available": bool(plan) and editable, "reason": ""}}}
    blocking = [r for r in recovery if r["blocking"]]
    exec_reason = ""
    renewing = _renewal_problem(rec, current) if rec["stage"] in {"approved", "execution_ready"} else ""
    if not plan:
        exec_reason = "Save and select a plan first"
    elif renewing:
        exec_reason = renewing
    elif rec["stage"] in model.ACTIVE | {"paused", "completed"}:
        exec_reason = "Execution already started; use Resume Execution"
    elif rec["stage"] in {"new", "planning"}:
        exec_reason = "Planning is still running"
    elif plan["baseline"] != rec["baseline"]:
        exec_reason = "The selected plan belongs to an older requirement baseline"
    elif current["requirements_source"] != base["source_revision"]:
        exec_reason = "Jira requirements changed; review a new baseline first"
    elif not current["repository_available"]:
        exec_reason = "Repository unavailable; resolve its location first"
    elif blocking:
        exec_reason = "Resolve first: " + safe(blocking[0]["reason"], 200)
    covers = _covered(rec, sel, out["privacy"]) if plan and rec["stage"] not in model.ACTIVE | {"paused", "completed"} else None
    if covers and not exec_reason and covers["state"] != "complete":
        exec_reason = covers["reason"]
    execute = {"action": "Execute Plan", "available": not exec_reason, "reason": exec_reason}
    want_improve = bool(gaps) and improve["available"]
    if not want_improve and not execute["available"] and improve["available"]:
        want_improve = True
    if not improve["available"] and not execute["available"]:
        want_improve = bool(gaps)
    improve["recommended"], execute["recommended"] = want_improve, not want_improve
    improve["why"] = ("%d criteria Missing, Partial or Unverified" % len(gaps)) if gaps else ""
    execute["why"] = "Advisory coverage is never required to execute; acknowledge remaining risks"
    risks = []
    if plan:
        risks = (plan.get("details") or {}).get("risks") or [ln.strip("- ").strip() for ln in
                                                              plan["sections"]["risks"].splitlines() if ln.strip()]
    candidates = [{"plan": pid, "parent": c.get("parent"), "state": c.get("state"), "at": c.get("at"),
                   "attempt": c.get("attempt"), "changes": _comparison(c.get("changes")), "diff": {"text": safe((c.get("diff") or {}).get("text"), 4000),
                                                          "truncated": bool((c.get("diff") or {}).get("truncated"))}
                   if c.get("diff") else None, "selectable": c.get("state") == "candidate"
                   and rec["plans"].get(pid, {}).get("baseline") == rec["baseline"] and editable}
                  for pid, c in sorted((rec.get("candidates") or {}).items(), key=lambda kv: kv[1].get("at") or "")][-5:]
    out.update(workflow=wid, revision=rec["revision"], ticket=rec["binding"]["ticket"], stage=rec["stage"],
               selected_plan=sel, approved_plan=rec["approved_plan"] or None,
               versions=[{"id": p, "source": rec["plans"][p]["source"], "parent": rec["plans"][p]["parent"],
                          "selected": p == sel, "number": i + 1} for i, p in enumerate(companion.plan_order(rec))][-10:],
               gemini=_gemini(geminireview.view(rec, geminireview.PLAN, cfg), out["privacy"]),
               evaluation=evaluation, assessment=_evaluation_view(dev_rows[-1]) if dev_rows else None,
               assessment_label="Developer assessment (yours; never a Jev score)",
               comparison=compare, gaps=gaps[:50], quality=quality, choices=[improve, execute],
               candidates=candidates,
               drafts=[{"id": d, "reason": safe(v.get("reason"), 300), "label": v.get("label"), "at": v.get("at")}
                       for d, v in sorted((rec.get("drafts") or {}).items())][-3:],
               criteria=[{"id": c["id"], "text": safe(c["text"], 300), "excluded": c["excluded"]}
                         for c in base["criteria"][:50]],
               execute={"plan": sel, "digest": model.digest(plan) if plan else None, "baseline": base["id"],
                        "baseline_completeness": base["completeness"],
                        "target": {"repository": _repo(rec["binding"]["location"]),
                                   "location": rec["binding"]["location"],
                                   "session": "A separate ordinary Claude Code turn you start (copy fallback)"},
                        "context_digest": model.digest(current),
                        "findings": {"evaluation": evaluation["label"], "reason": evaluation.get("reason"),
                                     "open_criteria": gaps[:20]},
                        "risks": [safe(r, 300) for r in risks[:10]],
                        "acknowledgement": "I reviewed this exact version and accept the unresolved risks, the "
                                           "unavailable Jev evaluation and the unknown working-tree state.",
                        "text": covers, "outcome": "Prepared; not submitted"},
               capabilities=capabilities(cfg))
    return _finish(out, (lambda o: [c.update(changes=None) for c in o["candidates"]],
                         lambda o: [c.update(diff=None) for c in o["candidates"]],
                         lambda o: (o["quality"] or {}).update(gaps=((o["quality"] or {}).get("gaps") or [])[:5]),
                         lambda o: o["evaluation"].update(answers=o["evaluation"].get("answers", [])[:10])))


def _quality(rec, plan, generation, privacy=False):
    """planquality.report of the selected version, for display: what blocks its approval first, then what it leaves open,
    then the parts it falls into when it is larger than one session. Each part names the read that opens it as a draft."""
    q = nextaction.quality_of(plan, rec["baselines"][rec["baseline"]], rec["plans"])
    say = lambda rows, n: [{"code": r.get("code"), "step": r.get("step"), "criterion": r.get("criterion"),  # noqa: E731
                            "text": safe(nextaction.gap_text(r, privacy), 300), "repair": safe(r.get("repair") or "", 300)} for r in rows[:n]]
    return {"state": q["state"], "errors": say(q["errors"], 10), "errors_total": len(q["errors"]),
            "gaps": say(q["gaps"], 20), "gaps_total": len(q["gaps"]),
            "parts": [{"number": p["number"], "of": p["of"], "steps": p["steps"][:20], "steps_total": len(p["steps"]),
                       "criteria": p["criteria"][:20], "after": sorted({r["part"] for r in p["references"] if r["part"]}),
                       "cursor": make_cursor("part", plan["id"], p["number"], generation, q["digest"])}
                      for p in q["parts"][:20]] if len(q["parts"]) > 1 else [],
            "parts_total": len(q["parts"]), "split": {k: q["split"][k] for k in ("of", "remaining")} if q["split"] else None}


def part(args):
    """One suggested part of the selected plan as the body of a new version, to read and edit before you save it. It names
    each step, what it waits for and what is left for later; the steps' own text stays with the plan the editor holds.
    Nothing is saved here."""
    from . import planquality
    cfg, rec, out = _start("part", args)
    plan, base = rec["plans"].get(rec["selected_plan"] or ""), rec["baselines"][rec["baseline"]]
    if not plan:
        raise ValueError("save a plan first")
    q = planquality.report(plan, base, plans=rec["plans"])
    number = read_cursor(args.get("cursor"), "part", plan["id"], out["profile_generation"], q["digest"])
    found = next((p for p in q["parts"] if p["number"] == number), None)
    if not found:
        raise ValueError("name one of the suggested parts; reload the view")
    body = planquality.part_body(plan, base, found["id"])
    out.update(workflow=rec["id"], revision=rec["revision"], ticket=rec["binding"]["ticket"], plan=plan["id"], number=number,
               of=found["of"], text=body["text"], part=body["part"], dispositions=body["dispositions"],
               steps=[{"id": x["id"], "depends_on": x["depends_on"]} for x in body["steps"]],
               note="A draft of its own. Nothing is saved before you press Save new plan version; the full plan stays.")
    companion.authorize(rec)
    return _finish(out)


def _gemini(view, privacy):
    """The advisory review; in privacy mode its answers by criterion ID, without the wording it was given or a job's reason."""
    if not privacy:
        return view
    return dict(view, reason=VEILED if view.get("reason") else None, report=dict(view["report"], labels={}) if view.get("report") else None)


def _comparison(found):
    """What a candidate changes against its parent (planquality.changes), for display: its sentence, the full counts and
    the lists a person has to see before choosing it. None for a candidate of an earlier version."""
    if not isinstance(found, dict):
        return None
    words = lambda rows: [safe(r.get("text") if isinstance(r, dict) else r, 300) for r in rows or []]  # noqa: E731
    return {"summary": safe(found.get("summary"), 600), "counts": dict(found.get("counts") or {}),
            **{k: bool(found.get(k)) for k in ("no_change", "regression", "unhelpful")},
            **{k: words(found.get(k)) for k in ("checks_added", "checks_removed", "tests_added", "tests_removed", "risks_added",
                                                "gaps_closed", "gaps_new", "gaps_unchanged")}}


def _renewal_problem(rec, current):
    """In approved/execution_ready: why this plan can't be approved again here, or "" when it can."""
    intent = companion.latest_intent(rec)
    if not intent:
        return "No earlier handoff to renew"
    way = _renewal(rec, intent)
    if way == "record_outcome":
        return "Record the outcome of the last handoff first, in Handoff"
    if companion.intent_state(intent) == "prepared" and not companion.intent_problem(rec, intent, current):
        return "Already approved; copy the prepared handoff from Handoff"
    return "" if way == "review_plan" else "Prepare this continuation again from Overview"


def _renewal(rec, intent):
    state = companion.intent_state(intent)
    if state in {"dispatching", "unknown"} or (state == "prepared" and intent.get("copied_at")):
        return "record_outcome"
    return "review_continuation" if intent.get("resume_stage") else "review_plan"


def _covered(rec, plan_id, privacy=False):
    """What approving this version would hand over: size, digest and open gaps, or why it can't be handed over whole."""
    try:
        got = handoffpacket.bind(rec, plan_id)
    except handoffpacket.Refusal as exc:
        return {"state": "blocked", "code": exc.code, "reason": _why_not(exc.code, str(exc), privacy)}
    return {"state": "complete", "code": None, "reason": None, "digest": got["digest"], "length": got["length"],
            "length_unit": got["unit"], "open_gaps": got["open_gaps"]}


# ---------------------------------------------------------------- plan text, changes, verification, jobs, handoff

def plan_page(wid, plan_id=None, offset=0, args=None):
    from . import companionplanning as planning
    args = dict(args or {}, workflow=wid)
    cfg, rec, out = _start("plan", args)
    pid = plan_id or rec["selected_plan"]
    if not isinstance(pid, str) or not _PID.fullmatch(pid) or pid not in rec["plans"]:
        raise ValueError("invalid plan")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("invalid plan page")
    version = rec["plans"][pid]
    digest = model.digest(version)
    if args.get("cursor"):
        offset = read_cursor(args["cursor"], "plan", pid, out["profile_generation"], digest)
    raw = version["text"]
    out.update(workflow=wid, plan=pid, digest=digest, source=version["source"], parent=version["parent"],
               baseline=version["baseline"], baseline_current=version["baseline"] == rec["baseline"],
               selected=pid == rec["selected_plan"], approved=pid == rec["approved_plan"], offset=offset,
               length=len(raw), exact=True)
    if offset == 0:
        out["sections"] = version["sections"]
        out["steps"] = version["steps"][:50]
        out["steps_more"] = len(version["steps"]) > 50
        out["assumptions"] = version.get("assumptions") or []
        base = args.get("base")
        if base:
            other = rec["plans"].get(version["parent"] if base == "parent" else base)
            out["diff"] = planning.diff(other, version) if other else None
    size = TEXT_PAGE
    while True:
        out["text"] = raw[offset:offset + size]
        if _size(out) <= MAX_BYTES or size <= 500:
            break
        size //= 2
        out.pop("diff", None) if size < TEXT_PAGE // 2 else None
    nxt = offset + size
    out["next"] = nxt if nxt < len(raw) else None
    out["cursor"] = make_cursor("plan", pid, nxt, out["profile_generation"], digest) if nxt < len(raw) else None
    companion.authorize(rec)
    return _finish(out)


def changes(args):
    """FLOW-01 delta: unread ingested evidence vs your acknowledged cursor, with provenance. Never acknowledges."""
    from . import companionevidence as evidence
    cfg, rec, out = _start("changes", args)
    _, rows = evidence.current_sources(rec)
    summary = evidence.delta(rec, rows)
    ids = evidence.unread(rec)
    gen = model.digest([rec["revision"], ids])[:32]
    offset = read_cursor(args.get("cursor"), "changes", rec["id"], out["profile_generation"], gen)
    items = []
    for sid in ids:
        row = evidence.resolve(rec, rows, sid)
        seen = rec["acknowledged"].get(sid) or (rec.get("imported") or {}).get(sid)
        items.append({"id": sid, "kind": row.get("kind"), "label": safe(row.get("label"), 200),
                      "outcome": row.get("outcome"), "observed_at": row.get("observed_at"),
                      "provenance": row.get("source_ref"), "state": row["state"], "change": "changed" if seen else "new",
                      "source_type": row.get("origin") or "captured"})
    items.sort(key=lambda r: (str(r.get("observed_at") or ""), r["id"]), reverse=True)
    out.update(workflow=rec["id"], revision=rec["revision"], ticket=rec["binding"]["ticket"], total=len(items),
               ingested=len(rec["ingested"]), acknowledged=len(rec["acknowledged"]), first_use=summary["first_use"],
               imported=len(rec.get("imported") or {}), watermark=summary["watermark"],
               unprocessed_total=summary["unprocessed_total"], legacy=summary["legacy"],
               label="No previous checkpoint" if summary["first_use"] and not items else
               "Changes since your last review" if items else "No new changes since your last review",
               note="Reading this never marks changes reviewed; use Mark changes reviewed")
    page, n = _page(items, offset, lambda rs: dict(out, items=rs, unread=[r["id"] for r in rs]))
    out.update(items=page, unread=[r["id"] for r in page], offset=offset, more=offset + n < len(items),
               cursor=make_cursor("changes", rec["id"], offset + n, out["profile_generation"], gen)
               if offset + n < len(items) else None)
    return _finish(out)


def verification(args):
    """FLOW-16 ledger recomputed from current evidence (nothing recorded): three separate measures."""
    from . import companionevidence as evidence
    cfg, rec, out = _start("verification", args)
    ctx = companion.context(rec)
    _, sources = evidence.current_sources(rec)
    led = evidence.ledger(rec, ctx, common.now_iso(), rows=sources)
    gen = model.digest([rec["revision"], led["context_digest"]])[:32]
    offset = read_cursor(args.get("cursor"), "verification", rec["id"], out["profile_generation"], gen)
    last = rec["verifications"][-1] if rec.get("verifications") else None
    out.update(workflow=rec["id"], revision=rec["revision"], ticket=rec["binding"]["ticket"], stage=rec["stage"],
               gemini=_gemini(geminireview.view(rec, geminireview.COMPLETION, cfg), out["privacy"]),
               baseline=led["baseline"], plan=led["plan"], context_digest=led["context_digest"],
               measures=led["measures"],
               definitions={"plan_coverage": "Advisory plan coverage from the latest evaluation; never verification",
                            "implementation_progress": "Evidenced implementation steps / approved implementation steps",
                            "functional_verification": "Verified criterion weight / applicable criterion weight"},
               recorded={"id": last["id"], "at": last["at"]} if last else None,
               closure=_closure(verificationstatus.decide(rec, led, sources), rec, out["privacy"], criteria=50, checks=50, others=20),
               runs=_runs(sources, evidence.applicable(ctx)), runs_total=sum(1 for r in sources.values() if r["kind"] in ("test", "ci")),
               note="Recomputed for display; Recheck saved evidence records an immutable result. Nothing runs tests.")
    if _size(out) > MAX_BYTES * 3 // 4:  # the ledger page keeps its room; what is open stays first
        out.update(closure=_closure(verificationstatus.decide(rec, led, sources), rec, out["privacy"]), runs=out["runs"][:10])
    rows = _ledger_rows(led["rows"], 10)
    page, n = _page(rows, offset, lambda rs: dict(out, rows=rs))
    out.update(rows=page, total=len(rows), offset=offset, more=offset + n < len(rows),
               cursor=make_cursor("verification", rec["id"], offset + n, out["profile_generation"], gen)
               if offset + n < len(rows) else None)
    return _finish(out)


def _runs(sources, current, limit=20):
    """The captured test and CI runs of this ticket a criterion or a listed check can rest on, newest first, each with whether it
    counts for the recorded state of the code."""
    out = []
    for r in sorted((r for r in sources.values() if r["kind"] in ("test", "ci")), key=lambda r: str(r.get("observed_at") or ""), reverse=True)[:limit]:
        applies, why = model.applies(r, current)
        out.append({"id": r["id"], "kind": r["kind"], "label": safe(r.get("label"), 120), "outcome": r.get("outcome"),
                    "observed_at": r.get("observed_at"), "applies": applies, "why": safe(why, 200)})
    return out


def jobs(args):
    """Local job records only: reading never reconciles, retries or enqueues."""
    from . import companionjobs, modelbudget
    cfg, rec, out = _start("jobs", args)
    rows = [companionjobs.public(j) for j in companionjobs.jobs(rec["id"])]
    active = [j for j in rows if j["state"] in companionjobs.ACTIVE
              and (rec["jobs"].get(j["id"]) or {}).get("status") != "cancelled"]
    try:
        budget = modelbudget.companion_summary(cfg)
        budget = {k: budget.get(k) for k in ("day", "cap", "remaining", "plan_call_ceiling", "plan_reason", "improve_estimate")} | \
            {"unknown": len(budget.get("unknown") or []), "jev": {k: (budget.get("jev") or {}).get(k)
                                                                 for k in ("daily", "per_task", "used", "reason")},
                                         "gemini": {k: (budget.get("gemini") or {}).get(k)
                                                    for k in ("used", "call_ceiling", "reason")}}
    except (OSError, ValueError, TypeError):
        budget = {"remaining": None, "plan_reason": "Budget ledger unavailable"}
    out.update(workflow=rec["id"], revision=rec["revision"], stage=rec["stage"],
               active=[_job(j) for j in active][:3], jobs=[_job(j) for j in reversed(rows)][:20], total=len(rows),
               budget=budget, poll_after_s=15, drafts=len(rec.get("drafts") or {}),
               note="Local job state only; reading never retries or starts work")
    return _finish(out, (lambda o: o.update(jobs=o["jobs"][:5]),))


def handoff(args):
    """The complete copy of the current approval, in pages: Prepared; not submitted. Never records or sends anything.

    Every page carries what a client needs to refuse a mixed, partial or outdated copy: the approval's identity, the
    length and digest of the whole text and this page's place in it (docs/handoff-integrity.md). With `plan`, the text
    an approval of that version would cover, to read before approving: state `preview`, which no client copies."""
    cfg, rec, out = _start("handoff", args)
    if args.get("plan"):
        return _preview(cfg, rec, out, args)
    intent = companion.latest_intent(rec)
    out.update(workflow=rec["id"], revision=rec["revision"], ticket=rec["binding"]["ticket"], stage=rec["stage"],
               state="prepared_not_submitted", label="Prepared; not submitted", text=None, next=None, cursor=None)
    try:
        text = companion.handoff_copy(rec)
    except handoffpacket.Refusal as exc:
        return _no_handoff(rec, intent, out, exc)
    who = handoffpacket.identity(rec["binding"])
    out.update(plan=intent["plan"], plan_digest=intent["plan_digest"], baseline=intent["baseline"],
               context_digest=intent["context_digest"], attempt=companion.attempt_id(intent),
               repository=_repo(rec["binding"]["location"]), checkout=who["checkout"],
               dispatch=companion.intent_state(intent), approved_at=intent["at"], expires_at=intent["expires_at"],
               copied=bool(intent.get("copied_at")), packet_digest=handoffpacket.sha(text), reason=None, code=None,
               note="Paste it into a separate ordinary Claude turn; normal permissions apply. Copying does not "
                    "start execution.")
    _packet_page(out, rec, args, text, "handoff")
    # The page is only as good as the approval at the end of this read.
    if companion.intent_expired(intent):
        out = {k: v for k, v in out.items() if k not in ("text", "next", "cursor", "packet_digest", "length", "offset")}
        return _no_handoff(rec, intent, dict(out, text=None, next=None, cursor=None),
                           handoffpacket.Refusal("expired", "approval expired; review current context and approve again"))
    if companion.get(rec["id"])["revision"] != rec["revision"]:
        raise ValueError("the task changed during this read; reload the view")
    return _finish(out)


def _no_handoff(rec, intent, out, exc):
    way = _renewal(rec, intent) if intent and rec["stage"] in {"approved", "execution_ready"} else None
    label, view, section = RENEWAL.get(way) or (None, None, None)
    out.update(state="unavailable", label="No current approved handoff", reason=_why_not(exc.code, str(exc), out["privacy"]), code=exc.code,
               dispatch=companion.intent_state(intent) if intent else None,
               attempt=companion.attempt_id(intent) if intent else None,
               recovery={"action": way, "label": label, "view": view, "section": section} if way else None)
    return _finish(out)


def _packet_page(out, rec, args, text, view):
    """One page of `text`, sized by the bytes really sent. The cursor belongs to this task, revision, scope and text."""
    content = model.digest([out["scope_generation"], rec["revision"], out["packet_digest"]])[:32]
    offset = read_cursor(args.get("cursor"), view, rec["id"], out["profile_generation"], content)
    handoffpacket.page(out, text, offset,
                       lambda n: make_cursor(view, rec["id"], n, out["profile_generation"], content), MAX_BYTES)


def _preview(cfg, rec, out, args):
    pid = args["plan"]
    if pid not in rec["plans"]:
        raise ValueError("invalid plan")
    out.update(workflow=rec["id"], revision=rec["revision"], ticket=rec["binding"]["ticket"], stage=rec["stage"], plan=pid,
               state="preview", label="Preview; not approved", reason=None, code=None, text=None, next=None, cursor=None)
    try:
        text, _ = handoffpacket.represent(rec, pid)
    except handoffpacket.Refusal as exc:
        out.update(state="unavailable", label="No complete handoff text", reason=_why_not(exc.code, str(exc), out["privacy"]), code=exc.code)
        return _finish(out)
    out["packet_digest"] = handoffpacket.sha(text)
    _packet_page(out, rec, args, text, "handoff-preview:" + pid)
    return _finish(out)


def drafts(args):
    """FLOW-04 audience drafts of one task: per audience its current version (`Source evidence changed` when the
    sources moved since), a regenerated version kept beside your edit with the diff, or a preview. Never saves."""
    from . import companiondrafts
    cfg, rec, out = _start("drafts", args)
    sel = {k: args[k] for k in ("flow", "investigation") if args.get(k)} or None
    out.update(workflow=rec["id"], revision=rec["revision"], ticket=rec["binding"]["ticket"], stage=rec["stage"],
               archived=bool(rec.get("archived")), **companiondrafts.view(rec, cfg, sel))
    companion.authorize(rec)
    return _finish(out, (lambda o: [a.update(versions=a["versions"][:3]) for a in o["audiences"]],
                         lambda o: [a["regenerated"]["diff"].update(text=a["regenerated"]["diff"]["text"][:800],
                                                                    truncated=True)
                                    for a in o["audiences"] if a.get("regenerated")],
                         lambda o: o["decisions"].update(current=o["decisions"]["current"][:2], history=[],
                                                         rejected=o["decisions"]["rejected"][:2])))


# ---------------------------------------------------------------- database context (DB-19 / DB-22)

def database_context(cfg, args):
    """The ≤ 8 KiB database_context of a session-local flow/investigation selection, or unavailable + reason."""
    flow, inv = args.get("flow"), args.get("investigation")
    if not flow and not inv:
        return {"available": False, "reason": "No database flow or investigation selected"}
    try:
        from . import dbaccess, dbtrace
        got = dbtrace.database_context(dbaccess.AccessContext(cfg), flow, inv, cfg=cfg)
    except Exception:  # noqa: BLE001 - database context is optional; the rest of the view still renders
        return {"available": False, "reason": "Database context unavailable"}
    ctx = got.get("database_context")
    if not ctx:
        return {"available": False, "reason": safe(got.get("reason") or "unavailable", 200)}
    ctx = dict(ctx, available=True)
    while _size(ctx) > DB_BYTES and ctx.get("observations"):
        ctx["observations"] = ctx["observations"][:-1]
    if _size(ctx) > DB_BYTES:
        return {"available": False, "reason": "Database context exceeds 8 KiB"}
    fid = ctx.get("flow_id")
    ctx["links"] = {"flow": "#/db?flow=%s" % fid, "evidence": "#/db?flow=%s&tab=evidence" % fid,
                    "journey": "#/db?flow=%s&tab=journey" % fid} if fid else {"workspace": "#/db"}
    return ctx


def database(args):
    cfg = common.load_config()
    out = _envelope("database", cfg, _privacy(args, cfg))
    if not generations(cfg)[4]:
        raise PermissionError("confirm your identity in setup first")
    out["database_context"] = database_context(cfg, args)
    return _finish(out)


# ---------------------------------------------------------------- one allowlisted entry point

def _validate(args):
    if not isinstance(args, dict) or set(args) - ARGS:
        raise ValueError("invalid companion read arguments")
    if _size(args) > INPUT_BYTES:
        raise ValueError("companion read arguments exceed 8 KiB")
    op = args.get("operation", "snapshot")
    if op not in OPERATIONS:
        raise ValueError("unknown companion read operation")
    for name, rx in (("workflow", _WID), ("ticket", _KEY), ("plan", _PID), ("flow", _DBID["flow"]),
                     ("investigation", _DBID["investigation"])):
        v = args.get(name)
        if v is not None and (not isinstance(v, str) or not rx.fullmatch(v)):
            raise ValueError("invalid %s argument" % name)
    base = args.get("base")
    if base is not None and base != "parent" and (not isinstance(base, str) or not _PID.fullmatch(base)):
        raise ValueError("invalid base argument")
    if args.get("cursor") is not None and (not isinstance(args["cursor"], str) or len(args["cursor"]) > 1024):
        raise ValueError("stale or invalid cursor; reload the view")
    if args.get("privacy") is not None and not isinstance(args["privacy"], bool):
        raise ValueError("privacy must be true or false")
    pins = args.get("pinned")
    if pins is not None and (not isinstance(pins, list) or len(pins) > 10
                             or not all(isinstance(p, str) and _KEY.fullmatch(p) for p in pins)):
        raise ValueError("pinned must list at most ten ticket keys")
    if args.get("group") is not None and args["group"] != "all" and args["group"] not in GROUP_LABELS \
            and args["group"] not in GROUP_SETS:
        raise ValueError("unknown planner group")
    status = args.get("status")
    if status is not None and (op != "attention" or status not in ATTENTION_STATUS):
        raise ValueError("status is active or quiet, for the attention read only")
    off = args.get("offset", 0)
    if isinstance(off, bool) or not isinstance(off, int) or not 0 <= off <= 10 ** 7:
        raise ValueError("invalid offset")
    req = args.get("requirement")
    if req is not None and (not isinstance(req, str) or not _GRAPH_REQ.fullmatch(req)):
        raise ValueError("invalid requirement argument")
    since = args.get("since")
    if since is not None and (isinstance(since, bool) or not isinstance(since, int) or not 0 <= since < 10 ** 9):
        raise ValueError("invalid since argument")
    if (req is not None or since is not None) and not op.startswith("graph_"):
        raise ValueError("requirement and since apply to the graph operations only")
    return op


def _graph(op, args):
    """The Evidence Graph operations: graphviews' own envelope, validated and access-checked there."""
    from . import graphviews
    return graphviews.read(dict({"view": op[len("graph_"):]},
                                **{k: args[k] for k in ("ticket", "requirement", "workflow", "since", "cursor", "privacy")
                                   if args.get(k) is not None}))


def read(args):
    op = _validate(args)
    if op.startswith("graph_"):
        return _graph(op, args)
    if op == "snapshot":
        return snapshot(args)
    if op == "planner":
        return planner(args)
    if op == "database":
        return database(args)
    if op == "attention":
        return attention(args)
    if op == "detail":
        return detail(args.get("workflow"), args)
    if op == "plan":
        return plan_page(args.get("workflow"), args.get("plan"), args.get("offset", 0), args)
    return {"review": review, "changes": changes, "verification": verification, "jobs": jobs, "part": part,
            "handoff": handoff, "drafts": drafts}[op](args)
