"""Shared helpers: paths, config, atomic I/O, work-day maths, ticket detection, git HEAD.

Kept import-light because hook.py loads it on every Claude Code event.
"""
import datetime as _dt
import hashlib
import json
import os
import re
import threading
import time

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
ENGINE_DIR = PACKAGE_DIR  # legacy name, kept for callers
PROMPTS_DIR = os.path.join(PACKAGE_DIR, "prompts")


def user_dir():
    """Per-user runtime and settings folder (%USERPROFILE%\\.chitragupta)."""
    return os.path.abspath(os.environ.get("CHITRAGUPTA_USER_DIR")
                           or os.path.join(os.path.expanduser("~"), ".chitragupta"))


DEFAULT_HOME = os.path.join(os.path.expanduser("~"), "Chitragupta")


def home_pointer():
    return os.path.join(user_dir(), "home")


def home():
    """Data home: $CHITRAGUPTA_HOME, else the pointer file, else ~/Chitragupta."""
    h = os.environ.get("CHITRAGUPTA_HOME")
    if not h:
        try:
            with open(home_pointer(), encoding="utf-8-sig") as f:
                h = f.read().strip()
        except OSError:
            h = ""
    return os.path.abspath(h or DEFAULT_HOME)


def env(name, default=None):
    """CHITRAGUPTA_<name>, falling back to the legacy WORKLOG_<name>."""
    v = os.environ.get("CHITRAGUPTA_" + name)
    if v is None:
        v = os.environ.get("WORKLOG_" + name)
    return default if v is None else v


def internal():
    """True inside the engine's own child processes (claude -p, git): hooks must ignore them."""
    return os.environ.get("CHITRAGUPTA_INTERNAL") == "1" or os.environ.get("WORKLOG_INTERNAL") == "1"


DB_PIN_ENV = "CHITRAGUPTA_DB_PIN"


def db_pin_path():
    """The plan pin a database row-trace job gave its own `claude -p` call ("" when none). It only adds a restriction
    to the guard (safety.mcp.pin_reason: every call must be one of the job's pinned calls); without it the ordinary
    guard decides alone, as for every other job."""
    return os.environ.get(DB_PIN_ENV) or ""


JIRA_POST_PIN_ENV = "CHITRAGUPTA_JIRA_POST_PIN"


def jira_post_pin_path():
    """The post pin a Jira worklog post job gave its own `claude -p` call ("" when none): the one approved entry the
    jira-worklog-post guard allows (safety.mcp.jira_post_reason). Without it that profile allows nothing."""
    return os.environ.get(JIRA_POST_PIN_ENV) or ""


# Set on every child process. Both names until the old worklog hooks are retired.
INTERNAL_ENV = {"CHITRAGUPTA_INTERNAL": "1", "WORKLOG_INTERNAL": "1"}


def prompt_path(name):
    """A prompt or schema file: a user override in <home>/.worklog/prompts wins over the packaged one.
    `name` is relative to the prompts folder, e.g. "extract.md" or "schemas/extract.json". A stale override schema
    (written for an older version: it lacks a field the packaged schema requires) is ignored, and so is the prompt
    of the same name, which was written for it; agent.log says so once."""
    parts = name.split("/")
    packaged = os.path.join(PROMPTS_DIR, *parts)
    override = wl("prompts", *parts)
    if not os.path.isfile(override):
        return packaged
    kind = parts[-1].rsplit(".", 1)[0]
    if (name.endswith(".md") or name.startswith("schemas/")) and stale_override(kind):
        return packaged
    return override


_STALE_LOGGED = set()


def _missing_fields(pack, over, path=""):
    """Fields `pack` (a JSON schema) requires that `over` doesn't define, at any depth, as dotted paths."""
    if not isinstance(pack, dict) or not isinstance(over, dict):
        return []
    have = over.get("properties") or {}
    out = [path + k for k in pack.get("required") or [] if k not in have]
    for k, v in (pack.get("properties") or {}).items():
        if k in have:
            out += _missing_fields(v, have[k], path + k + ".")
    if isinstance(pack.get("items"), dict):
        out += _missing_fields(pack["items"], over.get("items"), path)
    return out


def stale_override(kind):
    """The fields an override of schemas/<kind>.json lacks (a non-empty list: stale), else []."""
    over_p = wl("prompts", "schemas", kind + ".json")
    pack_p = os.path.join(PROMPTS_DIR, "schemas", kind + ".json")
    if not os.path.isfile(over_p) or not os.path.isfile(pack_p):
        return []
    over, pack = read_json(over_p, None), read_json(pack_p, None)
    missing = _missing_fields(pack, over) if isinstance(over, dict) else ["(not a JSON schema)"]
    if missing and over_p not in _STALE_LOGGED:
        _STALE_LOGGED.add(over_p)
        log("agent", "prompt override for %s is stale (no %s): using the packaged %s.md and schema" % (
            kind, ", ".join(missing[:5]), kind))
    return missing


def wl(*parts):
    """Path inside <home>/.worklog."""
    return os.path.join(home(), ".worklog", *parts)


def hp(*parts):
    """Path inside <home>."""
    return os.path.join(home(), *parts)


def norm_path(p):
    """Comparable form of a path: forward slashes, lower case, no trailing slash."""
    if not p:
        return ""
    if isinstance(p, str) and os.path.isabs(p):  # an absolute path's form never changes: computed once
        hit = _NORM.get(p)
        if hit is None:
            if len(_NORM) > 20000:
                _NORM.clear()
            hit = _NORM[p] = os.path.abspath(p).replace("\\", "/").rstrip("/").lower()
        return hit
    p = os.path.abspath(p).replace("\\", "/").rstrip("/")
    return p.lower()


_NORM = {}


def path_within(child, parent):
    c, p = norm_path(child), norm_path(parent)
    return bool(p) and (c == p or c.startswith(p + "/"))


# --------------------------------------------------------------------------- config

DEFAULT_EXAMPLE_TICKET = "ABC-1234"  # the built-in example key (a placeholder only when listed in placeholder_tickets)

DEFAULT_CONFIG = {
    "worklog_home": "",
    "github_remote": "",
    "ticket_prefixes": [],
    "capture_scope": {"include_paths": [], "exclude_paths": []},
    "watched_repos": [],
    "git_author_emails": [],
    "bruno_collections": [],
    "sql_script_dirs": [],
    "sql_script_globs": [],
    "env_branches": ["qa", "uat", "staging", "master", "main", "develop"],
    "branch_fetch": False,
    "day_starts_at": "04:00",
    "models": {"extract": "haiku", "consolidate": "sonnet", "curate": "sonnet", "dbflow": "sonnet"},
    "artifacts": {"watch_dirs": [], "push_binary_types": [], "text_max_bytes": 2000000, "binary_max_bytes": 25000000},
    "extract_triggers": {"min_new_chars": 1500, "idle_minutes": 10, "max_interval_minutes": 20},
    "push_interval_minutes": 30,
    "raw_retention_days": 30,
    "paths": {"python": "", "pythonw": "", "claude": "", "git": ""},
    # fetch of remote-tracking refs in watched repos (precise merge status); false = no writes inside .git at all
    "git": {"allow_fetch": True},
    "extra_sensitive_patterns": [],
    "allow_patterns": [],
    # Example ticket key shown in generated text (daily "unfiled artifacts" hint, README examples).
    "render": {"example_ticket": DEFAULT_EXAMPLE_TICKET},
    "reminders": {"mcp": True},  # weekly SessionStart line when Slack/Jira isn't connected
    # MCP jobs are off until configured; the database MCP's server name comes only from the user's config.
    # Jira issue types that only group work: they never get time or items themselves, their children do
    "jira": {"parent_issue_types": ["Epic", "Initiative"]},
    "mcp": {"daily_call_budget": 10, "jira": {"enabled": False}, "database": {"enabled": False, "label": "database MCP"}},
}


def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(strict=False):
    """config.json over the defaults. One that can't be read or parsed counts as empty, unless `strict` (a background
    run, which would file its work by the wrong rules): then it raises."""
    path = wl("config.json")
    cfg = read_json(path, {}, strict=strict)
    if not isinstance(cfg, dict) or path_mark(path) == DAMAGED:
        if strict:
            raise Unreadable("%s is damaged (not valid JSON): repair it first" % path)
        cfg = {}
    cfg = _merge(json.loads(json.dumps(DEFAULT_CONFIG)), cfg)  # deep copy: callers may mutate cfg
    set_placeholders(cfg)
    if not cfg.get("worklog_home"):
        cfg["worklog_home"] = home().replace("\\", "/")
    return cfg


def save_config(cfg, source="engine", base=None):
    """Save config changes through the one config write path (configstore: lock, backup, history). With `base` (the
    config as loaded) only the keys that changed since are written, onto the current file, so a change made
    elsewhere in the meantime (the dashboard, setup) is never overwritten."""
    from . import configstore
    if base is None:
        raw, _ = configstore.read_raw()
        return configstore.write(cfg, raw, source)
    diff = configstore.flat_diff(base, cfg)
    return configstore.update({d["key"]: d["new"] for d in diff}, source) if diff else None


# --------------------------------------------------------------------------- atomic I/O

def ensure_dir(p):
    from .safety import paths
    paths.makedirs(p)


def write_text(path, text):
    """Atomic UTF-8 (no BOM) write with LF newlines, through the path guard. Returns True if content changed."""
    from .safety import paths
    return paths.write_text(path, text)


class Unreadable(OSError):
    """A file that is there can't be read now: another program holds it, or it may not be read. Not the same as no file:
    what is built without its content must never replace it."""


READ_WAIT_S = (0.02, 0.05, 0.1, 0.2, 0.4)
UNREAD, DAMAGED = "unread", "damaged"
_READS = threading.local()  # .marks: {file this thread could not read: UNREAD | DAMAGED}, see safety.paths.before_replace


def _read_marks():
    if not hasattr(_READS, "marks"):
        _READS.marks = {}
    return _READS.marks


def _mark_key(path):
    return os.path.normcase(os.path.abspath(path))


def path_mark(path):
    """UNREAD or DAMAGED when this thread's last read of `path` failed that way, else None."""
    marks = _read_marks()
    return marks.get(_mark_key(path)) if marks else None


def clear_mark(path):
    _read_marks().pop(_mark_key(path), None)


def clear_marks():
    """A new background run in a process that stays up starts without the last one's failed reads."""
    _read_marks().clear()


def read_bytes(path):
    """A file's bytes. On Windows another program (a virus scanner, a backup, a sync client) can hold a file for a moment:
    waited for, 0.8 seconds at most."""
    for wait in READ_WAIT_S + (None,):
        try:
            with open(path, "rb") as f:
                return f.read()
        except PermissionError:
            if wait is None or os.name != "nt" or not os.path.isfile(path):
                raise
            time.sleep(wait)


def _load(path, strict):
    """The file's bytes; None when there is no file or, unless `strict`, when it can't be read. That is remembered until
    this thread reads the file, so nothing made without its content replaces it (safety.paths.before_replace)."""
    try:
        data = read_bytes(path)
    except OSError as e:
        if isinstance(e, FileNotFoundError) or not os.path.exists(path):
            if _read_marks():
                clear_mark(path)
            return None
        _read_marks()[_mark_key(path)] = UNREAD
        if strict:
            raise Unreadable("%s can't be read: %s" % (path, e.strerror or e.__class__.__name__)) from e
        return None
    if _read_marks():
        clear_mark(path)
    return data


def decode_text(data):
    """Text a person or another program saved: UTF-8, or UTF-16 with its byte order mark. Else line by line, a line that
    is not UTF-8 in the system's older code page, so one such line never costs the rest."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    out = []
    for line in data.split(b"\n"):
        try:
            out.append(line.decode("utf-8"))
        except UnicodeDecodeError:
            out.append(line.decode("mbcs" if os.name == "nt" else "cp1252", "replace"))
    return "\n".join(out)


def read_text(path, default="", strict=False):
    """A text file (decode_text) with LF newlines; `default` without one, or when it can't be read (`strict`: Unreadable)."""
    data = _load(path, strict)
    return default if data is None else decode_text(data).replace("\r\n", "\n").replace("\r", "\n")


def write_json(path, obj):
    return write_text(path, json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True) + "\n")


def read_json(path, default=None, strict=False):
    """A JSON file; `default` ({}) without one, or when it can't be read (`strict`: Unreadable). A damaged file counts as
    none too: a copy of it is kept before anything replaces it."""
    blank = {} if default is None else default
    try:
        data = _load(path, strict)
        return blank if data is None else json.loads(data.decode("utf-8-sig"))
    except ValueError:  # not UTF-8, not JSON, or no usable path
        _read_marks()[_mark_key(path)] = DAMAGED
        return blank


def append_line(path, text):
    from .safety import paths
    paths.append_text(path, text.rstrip("\n") + "\n")


def log(name, msg, max_bytes=1_000_000, keep=5):
    """Append to .worklog/logs/<name>.log with simple size rotation."""
    path = wl("logs", name + ".log")
    try:
        if os.path.exists(path) and os.path.getsize(path) > max_bytes:
            from .safety import paths
            for i in range(keep - 1, 0, -1):
                src = "%s.%d" % (path, i)
                if os.path.exists(src):
                    paths.replace(src, "%s.%d" % (path, i + 1))
            paths.replace(path, path + ".1")
        append_line(path, "%s %s" % (now_iso(), msg))
    except OSError:
        pass


# --------------------------------------------------------------------------- time

def now():
    return _dt.datetime.now().astimezone()


def now_iso():
    return now().isoformat(timespec="seconds")


_TS_OFFSET = re.compile(r"([+-]\d{2})(\d{2})$")  # Jira's "+0000"
_TS_FRACTION = re.compile(r"\.(\d+)(?=[+-]\d{2}:\d{2}$|$)")


def _pad_fraction(m):
    return "." + (m.group(1) + "000000")[:6]


def iso_text(s):
    """A timestamp string in the form datetime.fromisoformat reads on every supported Python. Jira writes
    `…T10:00:00.000+0000`; Python 3.10 needs the offset as +00:00 and a fraction of 3 or 6 digits."""
    s = str(s).strip().replace("Z", "+00:00")
    if "T" in s or " " in s:
        s = _TS_FRACTION.sub(_pad_fraction, _TS_OFFSET.sub(r"\1:\2", s))
    return s


def parse_ts(s):
    """ISO timestamp (Jira's form too, see iso_text) -> aware local datetime (None on failure)."""
    if not s:
        return None
    try:
        d = _dt.datetime.fromisoformat(iso_text(s))
        if d.tzinfo is None:
            d = d.astimezone()
        return d.astimezone()
    except ValueError:
        return None


def day_offset(cfg):
    try:
        hh, mm = (cfg.get("day_starts_at") or "04:00").split(":")
        return _dt.timedelta(hours=int(hh), minutes=int(mm))
    except ValueError:
        return _dt.timedelta(hours=4)


def workday(dt, cfg):
    """Work day (YYYY-MM-DD) a moment belongs to; work before day_starts_at counts as the previous day."""
    if isinstance(dt, str):
        dt = parse_ts(dt)
    if dt is None:
        dt = now()
    return (dt.astimezone() - day_offset(cfg)).date().isoformat()


def day_bounds(day, cfg):
    """[start, end) of a work day as aware datetimes."""
    d = _dt.date.fromisoformat(day)
    # Resolve both local midnights independently. DST days can last 23 or 25 hours.
    start = _dt.datetime.combine(d, _dt.time()) + day_offset(cfg)
    return start.astimezone(), (start + _dt.timedelta(days=1)).astimezone()


def hhmm(ts):
    d = parse_ts(ts) if isinstance(ts, str) else ts
    return d.strftime("%H:%M") if d else ""


def fmt_minutes(m):
    m = int(round(m or 0))
    if m < 60:
        return "%dm" % m
    return "%dh %02dm" % (m // 60, m % 60)


# --------------------------------------------------------------------------- tickets

# Uppercase look-alikes that are never tickets.
TICKET_DENY = {
    "UTF", "SHA", "ISO", "HTTP", "HTTPS", "TLS", "SSL", "RFC", "AES", "RSA", "MD", "UTC", "GMT", "CVE",
    "X", "V", "HL", "PID", "OBX", "OBR", "MSH", "PV", "ORC", "NK", "IN", "GT", "AL", "DG", "NTE", "EVN",
    "SPM", "ES", "ECMA", "WIN", "JDK", "JRE", "JAVA", "PY", "NODE", "IPV", "TCP", "UDP", "PORT", "COVID",
    "SQL", "API", "LTS", "RC", "GPT", "CLAUDE", "OPUS", "SONNET", "HAIKU", "FABLE", "TODO", "STEP", "PHASE",
    "GATE", "TEST", "ROUND", "PR", "ID", "IDS", "WEEK", "DAY", "Q", "FY", "H", "LEVEL", "TIER",
}
_TICKET_ANY = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{1,9})-(\d{1,6})(?![A-Za-z0-9])")
_TICKET_ANY_I = re.compile(r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]{1,9})-(\d{1,6})(?![A-Za-z0-9])")
# Words in branch names that are never a ticket prefix someone hasn't configured (setup's detection and the branch
# rule share it): branch kinds, base names, and tool or version names ("S3-2", "V2-1", "OPENAPI3-1"; see not_prefix).
NOT_PREFIX = set(TICKET_DENY) | {
    "FEATURE", "FEAT", "BUGFIX", "BUG", "FIX", "HOTFIX", "RELEASE", "REL", "CHORE", "DEPENDABOT", "RENOVATE",
    "SPRINT", "VERSION", "BUILD", "MAIN", "MASTER", "DEVELOP", "DEV", "QA", "UAT", "STAGING", "PROD", "TASK",
    "STORY", "EPIC", "ISSUE", "WIP", "TMP", "TEMP", "BACKUP", "WORKTREE", "AGENT", "REVERT", "MERGE", "SPIKE",
    "DOCS", "REFACTOR", "PERF", "CI", "BUMP", "UPDATE", "PATCH", "MINOR", "MAJOR",
    "ISSUES", "BUGS", "GH", "GHSA", "PULL", "MR", "EC2", "K8S", "I18N", "L10N", "A11Y",
}
# a single letter with digits (S3, V2, H2) or a tool name with its version (OPENAPI3, HTTP2, OAUTH2, PY3, ES6, JAVA17)
_VERSION_LIKE = re.compile(r"^(?:[A-Z]\d+|(?:VER|OPENAPI|SWAGGER|HTTP|OAUTH|ES|PY|PYTHON|JAVA|JDK|JRE|NODE|NET|PHP|GO|"
                           r"UTF|SHA|MD|IPV|TLS|SSL|ANGULAR|REACT|VUE|SPRING|JUNIT|LOG4J|GRADLE|MAVEN)\d+)$")


# NOT_PREFIX words that are also common real Jira project keys: setup never suggests them, but a branch's
# DEV-123 / QA-12 still counts (and its prefix is learned), as it always did
PROJECT_LIKE = {"DEV", "QA", "UAT", "TASK", "STORY", "CI"}


def not_prefix(p, branch=False):
    """True for an uppercase word that looks like a ticket prefix but is not one (NOT_PREFIX, or a version-like
    name). Used only for prefixes nobody configured: a configured prefix is always a prefix. `branch`: the branch
    rule, which still accepts PROJECT_LIKE words (DEV-123)."""
    p = str(p or "").upper()
    if branch and p in PROJECT_LIKE:
        return False
    return p in NOT_PREFIX or bool(_VERSION_LIKE.match(p))


_KEY_RX = re.compile(r"^([A-Za-z][A-Za-z0-9]{1,9})-(\d{1,6})$")
_PLACEHOLDERS = frozenset()  # set by load_config(): the example keys of the loaded config


def ticket_key(s):
    """Canonical form of a ticket key (ABC-0042 -> ABC-42), or None."""
    m = _KEY_RX.match(str(s or "").strip())
    return "%s-%s" % (m.group(1).upper(), int(m.group(2))) if m else None


def placeholder_tickets(cfg):
    """Ticket keys that are examples, never work: the configured example tickets (render.example_ticket,
    jira_worklog.example_ticket) and the optional `placeholder_tickets` list. The built-in default example is a
    placeholder only when it is listed there. They are never detected as tickets and never get time, a hub or a
    Jira call."""
    cfg = cfg or {}
    out = set()
    for v in ((cfg.get("render") or {}).get("example_ticket"), (cfg.get("jira_worklog") or {}).get("example_ticket")):
        k = ticket_key(v)
        if k and k != DEFAULT_EXAMPLE_TICKET:
            out.add(k)
    lst = cfg.get("placeholder_tickets") or []
    for v in lst if isinstance(lst, list) else []:
        k = ticket_key(v)
        if k:
            out.add(k)
    return frozenset(out)


def set_placeholders(cfg):
    global _PLACEHOLDERS
    _PLACEHOLDERS = placeholder_tickets(cfg)


def is_placeholder(t):
    """True for a configured example ticket key (see placeholder_tickets) of the last loaded config."""
    return bool(t) and bool(_PLACEHOLDERS) and ticket_key(t) in _PLACEHOLDERS


def find_tickets(text, prefixes):
    """Ticket keys in free text, limited to configured prefixes, in order of appearance (unique). Configured
    example keys (placeholder_tickets) are never tickets."""
    if not text or not prefixes:
        return []
    allowed = {p.upper() for p in prefixes}
    out = []
    for m in _TICKET_ANY.finditer(text):
        p = m.group(1)
        if p in allowed and p not in TICKET_DENY:
            key = "%s-%s" % (p, int(m.group(2)))
            if key not in out and key not in _PLACEHOLDERS:
                out.append(key)
    return out


DEFAULT_PARENT_TYPES = ["Epic", "Initiative"]
_PASTED = re.compile(r"<pasted_content[^>]*>(.*?)(?:</pasted_content>|\Z)", re.S | re.I)
_CRUMB_SEP = re.compile(r"\s+[/>»›]\s+")
_CARD_CACHE = {}


def _crumb_line(line, prefixes):
    """The ticket ids of a breadcrumb line ("ABC-1000 / ABC-1001", "Spaces / Shop / ABC-1000 > ABC-1001", or a line
    that is only an id), else None."""
    s = line.strip()
    if not s:
        return None
    ids = find_tickets(s, prefixes)
    if not ids:
        return None
    if ticket_key(s) and ids == [ticket_key(s)]:
        return ids
    parts = _CRUMB_SEP.split(s)
    if len(parts) > 1 and all(len(p.split()) <= 4 for p in parts) and ticket_key(parts[-1].strip()):
        return ids
    return None


def _card(key):
    """data/jira/<KEY>.json "card" (cached per file version; {} when there is none)."""
    p = hp("data", "jira", key + ".json")
    try:
        st = os.stat(p)
        mt = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    hit = _CARD_CACHE.get(p)
    if hit and hit[0] == mt:
        return hit[1]
    card = read_json(p, {}).get("card") or {}
    card = card if isinstance(card, dict) else {}
    _CARD_CACHE[p] = (mt, card)
    return card


def parent_issue_types(cfg):
    lst = ((cfg or {}).get("jira") or {}).get("parent_issue_types")
    return [str(x) for x in (lst if isinstance(lst, list) else DEFAULT_PARENT_TYPES)]


def is_parent_ticket(key, cfg, others=()):
    """True when the ticket is a parent issue (an Epic, an Initiative…): its Jira card's type is one of
    jira.parent_issue_types, or another candidate's card names it as its parent. Parents never get time or items."""
    if not key:
        return False
    types = {t.lower() for t in parent_issue_types(cfg)}
    if str(_card(key).get("type") or "").lower() in types:
        return True
    for o in others:
        par = str(_card(o).get("parent") or "").strip().upper() if o != key else ""
        if par == key or par.startswith(key + " "):
            return True
    return False


def is_task_notification(text):
    """A system-injected background result, rather than a new user ticket selection."""
    return bool(re.match(r"^\s*<task-notification(?:\s|>)", str(text or "")))


def prompt_ticket(text, prefixes, cfg=None, branch_ticket=None):
    """(ticket, src) a prompt is about, or (None, None). An id typed in your own words wins (src "prompt") over one in
    pasted text (`<pasted_content>` blocks and Jira header / breadcrumb lines; src "jira-title"). A breadcrumb gives its
    LAST id (the issue itself; the ones before it are its parents). Within the highest-priority source, prefer the
    work-branch ticket when named, otherwise the first own-words key (breadcrumbs keep their last child). Parent issue types never win (is_parent_ticket):
    the next candidate does, or nobody, so the branch or the carried ticket decides."""
    if not text or not prefixes:
        return None, None
    text = str(text)
    if is_task_notification(text):
        return None, None  # a background agent result is not a new user ticket selection
    own, crumbs, pasted, parents = [], [], [], []

    def lines_of(block, is_pasted):
        run = []  # consecutive breadcrumb lines (blank lines between them allowed)

        def flush():
            if len(run) == 1 and not is_pasted:  # one id alone on a line of your own text: your words
                own.append(run[0])
            elif run:
                crumbs.append(run[-1])
                parents.extend(run[:-1])
            del run[:]
        for line in block.splitlines():
            ids = _crumb_line(line, prefixes)
            if ids:
                run.extend(i for i in ids if i not in run)
                continue
            if line.strip():
                flush()
                (pasted if is_pasted else own).extend(find_tickets(line, prefixes))
        flush()
    pos = 0
    for m in _PASTED.finditer(text):
        lines_of(text[pos:m.start()], False)
        lines_of(m.group(1), True)
        pos = m.end()
    lines_of(text[pos:], False)
    cands, had = [], set()
    for k, src in [(k, "prompt") for k in own] + [(k, "jira-title") for k in crumbs + pasted + parents]:
        if k not in had:
            had.add(k)
            cands.append((k, src))
    keys = [c[0] for c in cands]
    for group, src, last in ((own, "prompt", False), (crumbs, "jira-title", True),
                             (pasted, "jira-title", False), (parents, "jira-title", False)):
        eligible = [k for k in group if cfg is None or not is_parent_ticket(k, cfg, keys)]
        if eligible:
            default = eligible[-1] if last else eligible[0]
            return (branch_ticket if branch_ticket in eligible else default), src
    return None, None


# --------------------------------------------------------------------------- worklog intent (Jira-aware attribution only)

_URL = re.compile(r"\b(?:https?|ftp)://\S+|\bwww\.\S+|\b[\w-]+(?:\.[\w-]+)+/\S*", re.I)
_CODE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.S)
_SWITCH = (r"(?:switch(?:ing|ed)?|mov(?:e|ing|ed)|chang(?:e|ing|ed))\s+(?:my\s+|our\s+|the\s+)?(?:work\s+|focus\s+|"
           r"context\s+|attention\s+)?(?:over\s+)?to"
           r"|(?:start(?:ing|ed)?|begin(?:ning)?|resum(?:e|ing|ed)|pick(?:ing)?\s+up|tak(?:e|ing)\s+up)"
           r"(?:\s+work(?:ing)?)?(?:\s+on|\s+with)?"
           r"|(?:work(?:ing)?|focus(?:ing)?)\s+on|continu(?:e|ing)(?:\s+(?:with|on|working\s+on))?"
           r"|back\s+(?:on|to)|let'?s\s+(?:do|work\s+on|move\s+to|start(?:\s+on)?)|now\s+on")
_SWITCH_TAIL = r"\s+(?:the\s+|my\s+)?(?:ticket\s+|issue\s+|story\s+|bug\s+|task\s+)?"
_SWITCH_TO = re.compile(r"\b(?:%s)%s([A-Za-z][A-Za-z0-9]{1,9})-(\d{1,6})(?![0-9A-Za-z])" % (_SWITCH, _SWITCH_TAIL), re.I)
_REFERENCE = re.compile(
    r"\b(?:compar(?:e|es|ing|ed|ison)|vs\.?|versus|similar|same\s+as|as\s+(?:in|done\s+in|on)|differ(?:s|ence)?|"
    r"check(?:ing|ed)?\s+how|see\s+how|look(?:ing|ed)?\s+(?:at|into)|refer(?:ence|ring)?|borrow|copy\s+from|"
    r"based\s+on|inspect(?:ing|ed)?|confirm(?:ing)?\s+how|how\s+(?:\S+\s+){0,6}?(?:works?|does|did|handles?|"
    r"is\s+done|was\s+done))\b|\blike\s+(?:in\s+|on\s+)?[A-Z][A-Z0-9]{1,9}-\d+|[A-Z][A-Z0-9]{1,9}-\d+'s\b", re.I)


def worklog_intent(text, prefixes, cfg=None):
    """What a typed prompt says about your work, for the Jira worklog only (worklogattr; the knowledge ticket `_t`
    stays prompt_ticket's): (kind, ticket, refs).
      "switch"     you said you move your work to `ticket` ("switch my work to ABC-1003", "work on ABC-1003")
      "named"      `ticket` is the one ticket you named in your own words, without saying why (a plain mention)
      "reference"  tickets named to compare or inspect ("compare ABC-1003 with ABC-1001", "check how ABC-1002 does
                   it", or more than one ticket at once): `refs`; never a switch
      None         no ticket in your own words
    Your own words exclude pasted blocks, Jira header and breadcrumb lines, code, and URLs: a key inside a link or a
    paste is never intent. Deterministic and offline (hooks may call it)."""
    if not text or not prefixes or is_task_notification(text):
        return None, None, []
    own_text, run = [], []

    def flush():
        if len(run) == 1 and ticket_key(run[0].strip()):  # one id alone on a line of your own text: your words
            own_text.append(run[0])
        del run[:]
    for part in _PASTED.split(str(text))[::2]:  # the text outside <pasted_content> blocks
        for line in _URL.sub(" ", _CODE.sub(" ", part)).splitlines():
            if _crumb_line(line, prefixes):
                run.append(line)  # a Jira header or breadcrumb run (lines that are only ids) is pasted context
            elif line.strip():
                flush()
                own_text.append(line)
        flush()
    own_s = "\n".join(own_text)
    keys = [k for k in find_tickets(own_s, prefixes) if cfg is None or not is_parent_ticket(k, cfg)]
    if not keys:
        return None, None, []
    known = set(keys)
    for m in _SWITCH_TO.finditer(own_s):  # one pass over the text, however many keys it names
        k = "%s-%d" % (m.group(1).upper(), int(m.group(2)))
        if k in known:
            return "switch", k, [x for x in keys if x != k]
    if len(keys) > 1 or _REFERENCE.search(own_s):
        return "reference", None, keys
    return "named", keys[0], []


def time_row_ticket(prompt, prefixes, cfg):
    """What a time-only row keeps of a prompt instead of its text: {"ticket", "ticket_src", "intent"} (the hook, the
    safety net and the capture-scope conversion all write it; agent.time_intent reads it). A /cg: command names no
    ticket (is_cg_command)."""
    if is_cg_command(prompt):
        return {"ticket": None}
    t, src = prompt_ticket(prompt or "", prefixes, cfg)
    wi = worklog_intent(prompt or "", prefixes, cfg)
    out = {"ticket": t}
    if t:
        out["ticket_src"] = src
    if wi[0]:
        out["intent"] = [wi[0], wi[1], list(wi[2])]
    return out


def workday_instant(day, hhmm, cfg):
    """The aware moment of a wall-clock "HH:MM" on work day `day`: a time before day_starts_at belongs to the next
    calendar date (work after midnight still counts for the work day it continues)."""
    h, m = map(int, str(hhmm).split(":"))
    d = _dt.date.fromisoformat(day)
    off = day_offset(cfg or {})
    if _dt.timedelta(hours=h, minutes=m) < off:
        d += _dt.timedelta(days=1)
    return _dt.datetime.combine(d, _dt.time(h, m)).astimezone()


def breadcrumb_parents(text, prefixes):
    """{child: [parents]} from the breadcrumb runs of a prompt ("Shop / ABC-1000 / ABC-1001": ABC-1000 is the parent
    of ABC-1001, the run's last id), in your own text or pasted. A lone id is no breadcrumb."""
    out = {}
    if not text or not prefixes:
        return out
    run = []

    def flush():
        if len(run) > 1:
            out.setdefault(run[-1], [])
            out[run[-1]] += [p for p in run[:-1] if p not in out[run[-1]]]
        del run[:]
    for line in _PASTED.sub(lambda m: "\n" + m.group(1) + "\n", str(text)).splitlines():
        ids = _crumb_line(line, prefixes)
        if ids:
            run.extend(i for i in ids if i not in run)
        elif line.strip():
            flush()
    flush()
    return out


def work_branch_ticket(branch, cfg, repo=None):
    """A work branch's ticket. Base and environment branches (release/…, qa, uat, main…: the repo's branching bases,
    gitcmd.repo_conf) name no ticket of their own, and neither does a parent issue (is_parent_ticket)."""
    if not branch or branch.startswith("detached@"):
        return None
    if branch.split("/")[0].lower() == "release":
        return None
    from . import gitcmd
    bases = gitcmd.repo_conf(cfg, gitcmd.repo_key(repo) if repo else "")["bases"]
    if gitcmd.role_of(branch, bases):
        return None
    t = ticket_from_branch(branch, cfg.get("ticket_prefixes") or [])
    return None if t and is_parent_ticket(t, cfg) else t


def ticket_for_turn(cfg, prompt_t=None, prompt_src="prompt", branch=None, repo=None, own_repo=None, carry=None, carry_recent=False):
    """(ticket, src) for one turn (a prompt and every event until the next one), the single rule for time and
    knowledge: the ticket the turn's prompt named (src "prompt", or "jira-title" for pasted Jira text; see
    prompt_ticket) -> an eligible continuation of the previous turn (carry_recent, decided by agent.attribute)
    -> the session's own work branch (src "branch") -> the last named ticket (src "carry")."""
    if prompt_t:
        return prompt_t, prompt_src or "prompt"
    if carry_recent and carry:
        return carry, "carry-recent"
    own = not (repo and own_repo) or norm_path(repo) == norm_path(own_repo)
    bt = work_branch_ticket(branch, cfg, own_repo or repo) if own else None
    if bt:
        return bt, "branch"
    if carry:
        return carry, "carry"
    return None, None


def ticket_from_branch(branch, prefixes):
    """Ticket key from a branch name. A key with a configured prefix (matched case-insensitively) anywhere in the name
    wins; only without one does another UPPERCASE key count (and is later auto-added to config), and never one whose
    prefix is a known look-alike (not_prefix: BUG-7, ISSUE-42, S3-2, V2-1, OPENAPI3-1…; DEV-123 or QA-12 still count)."""
    if not branch:
        return None
    allowed = {p.upper() for p in prefixes or []}
    other = None
    for m in _TICKET_ANY_I.finditer(branch):
        p = m.group(1).upper()
        key = "%s-%s" % (p, int(m.group(2)))
        if p in TICKET_DENY or p[0].isdigit() or key in _PLACEHOLDERS:
            continue
        if p in allowed:
            return key
        if other is None and m.group(1).isupper() and not not_prefix(p, branch=True):
            other = key
    return other


def new_branch_prefix(branch, prefixes):
    """The unconfigured prefix of a branch's ticket, to learn, or None (ticket_from_branch never gives a look-alike)."""
    t = ticket_from_branch(branch, prefixes)
    if t:
        p = t.split("-")[0]
        if p not in {x.upper() for x in prefixes or []} and not not_prefix(p, branch=True):
            return p
    return None


# --------------------------------------------------------------------------- git (no subprocess)

def find_repo_root(cwd):
    """Walk up from cwd to the directory containing .git (file or folder)."""
    try:
        d = os.path.abspath(cwd)
    except (TypeError, ValueError):
        return None
    for _ in range(40):
        if os.path.exists(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent
    return None


def _git_dir(repo_root):
    g = os.path.join(repo_root, ".git")
    if os.path.isdir(g):
        return g
    txt = read_text(g).strip()
    if txt.startswith("gitdir:"):
        p = txt[7:].strip()
        if not os.path.isabs(p):
            p = os.path.join(repo_root, p)
        return os.path.normpath(p)
    return None


def read_branch(repo_root):
    """Current branch from .git/HEAD (follows worktree gitdir). Detached -> short sha, except while a rebase or a
    bisect runs: then the branch being rebased or bisected (_busy_branch)."""
    if not repo_root:
        return None
    gd = _git_dir(repo_root)
    if not gd:
        return None
    head = read_text(os.path.join(gd, "HEAD")).strip()
    if head.startswith("ref:"):
        ref = head[4:].strip()
        return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
    if not head:
        return None
    return _busy_branch(gd) or ("detached@" + head[:8])


def _busy_branch(git_dir):
    """The branch a rebase (rebase-merge/head-name, rebase-apply/head-name) or a bisect (BISECT_START) in progress
    started from, or None: bounded reads of small files, and only a plain branch name counts."""
    for rel, full in ((("rebase-merge", "head-name"), True), (("rebase-apply", "head-name"), True),
                      (("BISECT_START",), False)):
        text = (_read_small(os.path.join(git_dir, *rel), 1024) or "").strip()
        if not text:
            continue
        if not full and _COMMIT_ID.match(text):
            continue  # a bisect started from a detached HEAD
        ref = text if full else "refs/heads/" + text
        if ref.startswith("refs/heads/") and _ref_ok(ref):
            return ref[len("refs/heads/"):]
    return None


CONTROL_FILE_MAX = 4096              # HEAD, a gitdir file, commondir, one loose ref
PACKED_REFS_MAX = 2 * 1024 * 1024
_COMMIT_ID = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


def _read_small(path, limit=CONTROL_FILE_MAX):
    """The text of a small Git control file; None when it is missing, unreadable, not UTF-8 or over the bound."""
    try:
        if os.path.getsize(path) > limit:
            return None
        with open(path, "rb") as f:
            data = f.read(limit + 1)
    except OSError:
        return None
    if len(data) > limit:
        return None
    try:
        return data.decode("utf-8")
    except ValueError:
        return None


def _ref_ok(ref):
    """A ref name this resolver will turn into a path: under refs/, no traversal, nothing a shell or path could bend."""
    if not ref.startswith("refs/") or "\\" in ref or ".." in ref or ref.endswith(("/", ".lock", ".")):
        return False
    if any(ord(ch) < 33 or ord(ch) == 127 or ch in "~^:?*[" for ch in ref):
        return False
    return all(part and not part.startswith(".") for part in ref.split("/"))


def _resolve_ref(git_dir, common_dir, ref):
    """The commit a ref names: a loose file (the worktree's own, then the shared one), else `packed-refs`."""
    parts = ref.split("/")
    for base in dict.fromkeys((git_dir, common_dir)):
        path = os.path.join(base, *parts)
        if os.path.lexists(path) and not os.path.isdir(path):
            text = _read_small(path)
            return text.strip() if text else None   # present but unreadable is unknown, never "look elsewhere"
    packed = _read_small(os.path.join(common_dir, "packed-refs"), PACKED_REFS_MAX)
    for line in (packed or "").splitlines():
        if line[:1] in ("#", "^") or " " not in line:
            continue
        sha, name = line.split(" ", 1)
        if name.strip() == ref:
            return sha
    return None


def _read_head(repo_root):
    dot = os.path.join(repo_root, ".git")
    if os.path.isdir(dot):
        git_dir = dot
    else:   # a linked worktree or submodule: `.git` is a file naming the real directory
        text = (_read_small(dot) or "").strip()
        target = text[7:].strip() if text.startswith("gitdir:") else ""
        if not target or any(ord(ch) < 32 for ch in target):
            return None
        git_dir = os.path.normpath(target if os.path.isabs(target) else os.path.join(repo_root, target))
        if not os.path.isdir(git_dir):
            return None
    head = (_read_small(os.path.join(git_dir, "HEAD")) or "").strip()
    if not head.startswith("ref:"):
        sha = head   # detached
    else:
        ref = head[4:].strip()
        if not _ref_ok(ref):
            return None
        common_dir, shared = git_dir, os.path.join(git_dir, "commondir")
        if os.path.lexists(shared):   # a linked worktree keeps its HEAD here and its refs in the main directory
            named = (_read_small(shared) or "").strip()
            if not named or any(ord(ch) < 32 for ch in named):
                return None
            common_dir = os.path.normpath(named if os.path.isabs(named) else os.path.join(git_dir, named))
            if not os.path.isdir(common_dir):
                return None
        sha = _resolve_ref(git_dir, common_dir, ref)
    if (_read_small(os.path.join(git_dir, "HEAD")) or "").strip() != head:
        return None   # HEAD moved while it was being read
    return sha if sha and _COMMIT_ID.match(sha) else None


def read_head(repo_root):
    """The full commit id HEAD names right now, read from the repository's `.git` files: no process, bounded reads,
    and None for anything unexpected (reftable, a malformed or oversized file, a ref name that is not a plain
    `refs/…` path, a HEAD that moved during the read). It says what is checked out at this moment, nothing more."""
    try:
        return _read_head(repo_root) if repo_root and isinstance(repo_root, str) else None
    except Exception:  # noqa: BLE001  (a hook path: never raise)
        return None


# --------------------------------------------------------------------------- processes

# Processes start only through chitragupta.safety.commands.run(argv, purpose).

def launcher():
    """Stable launcher (~/.chitragupta/runtime/run.py). Anything persisted outside the engine
    (scheduled task, git pre-commit hook, MCP guard hook, replay.sh) calls this, never a
    versioned plugin path, because the plugin folder moves on every update."""
    return os.path.join(user_dir(), "runtime", "run.py")


def python_exe(cfg=None, windowless=False):
    import sys
    paths = (cfg or load_config()).get("paths") or {}
    exe = paths.get("pythonw" if windowless else "python") or sys.executable
    if windowless and not paths.get("pythonw") and os.name == "nt":
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        exe = w if os.path.exists(w) else exe
    return exe


def self_command(module, *args, cfg=None, windowless=False):
    """argv that runs `chitragupta.<module>` through the stable launcher."""
    return [python_exe(cfg, windowless), launcher(), module, *[str(a) for a in args]]


def git_exe(cfg=None):
    cfg = cfg or load_config()
    return (cfg.get("paths") or {}).get("git") or "git"


# --------------------------------------------------------------------------- misc

def session_assistant(sid):
    """The adapter's stable namespace survives the tick and older readers. Legacy IDs stay untouched."""
    match = re.fullmatch(r"[0-9a-f]{32}-cg-([a-z][a-z0-9_-]{0,31})", str(sid or ""))
    return match[1] if match else "claude"


def trim_hook_caches():
    """Keep a streaming hook's path and Jira lookups small, even across many different projects."""
    if len(_NORM) > 256:
        _NORM.clear()
    if len(_CARD_CACHE) > 32:
        _CARD_CACHE.clear()
    clear_marks()


def stable_id(*parts):
    s = "|".join(normalize_title(str(p)) for p in parts)
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:10]


def normalize_title(s):
    s = (s or "").lower()
    s = re.sub(r"[`*_\"'()\[\]{}.,:;!?]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def truncate(s, n):
    s = s or ""
    return s if len(s) <= n else s[: max(0, n - 20)] + " …[truncated]"


PROMPT_CUT = "\n…[truncated]…\n"
PROMPT_HEAD_MIN = 500  # agent.dedupe_recovered compares a prompt's first 500 characters


def truncate_prompt(s, n):
    """A prompt kept to n characters as its head and its tail, so what you type after a long paste (the ticket, what to
    do) survives. The head keeps two thirds (at least PROMPT_HEAD_MIN characters); the tail starts after a whitespace,
    so it never begins inside a word or a token."""
    s = s or ""
    if len(s) <= n:
        return s
    keep = max(0, n - len(PROMPT_CUT))
    head = min(keep, max(PROMPT_HEAD_MIN, keep * 2 // 3))
    window = s[len(s) - (keep - head):] if keep > head else ""
    m = re.search(r"\s", window)
    tail = window[m.end():] if m else ""
    return s[:head] + PROMPT_CUT + tail


def prompt_cut(text):
    """True when a stored prompt was shortened (truncate_prompt, or truncate for rows written before it)."""
    t = str(text or "")
    return PROMPT_CUT in t or t.endswith(" …[truncated]")


_CG_PROMPT = re.compile(r"^\s*(?:/cg:[A-Za-z0-9_-]+(?:\s|$)|<command-(?:message|name)>\s*/?cg:[A-Za-z0-9_-]+)")


def is_cg_command(text):
    """True for a prompt that runs one of Chitragupta's own /cg: commands. Such a prompt is about the worklog, never a
    ticket selection: a ticket it names (`/cg:ticket ABC-1002`) is a lookup."""
    return bool(_CG_PROMPT.match(str(text or "")))


def scope_allows(cwd, cfg):
    """Capture-scope check shared by hooks and the transcript safety net."""
    if not cwd:
        return False
    if path_within(cwd, home()):
        return False
    scope = cfg.get("capture_scope") or {}
    for p in scope.get("exclude_paths") or []:
        if path_within(cwd, p):
            return False
    inc = scope.get("include_paths") or []
    if inc and not any(path_within(cwd, p) for p in inc):
        return False
    return True


IGNORE_FILE = ".worklog-ignore"
_IGNORE_WALK_MAX = 40


def path_ignored(path):
    """True when a `.worklog-ignore` file sits in `path` or in any folder above it, up to and including the user's
    home folder (never above it), or up to the drive root for paths outside the home folder. So a nested repo
    inside an ignored checkout (its own git repo, a dev data home…) is ignored too. A few stat calls and no cache:
    cheap enough for a hook, and a marker added while the tick runs counts at once."""
    if not path:
        return False
    try:
        d = os.path.abspath(path)
    except (TypeError, ValueError):
        return False
    stop = norm_path(os.path.expanduser("~"))
    for _ in range(_IGNORE_WALK_MAX):
        if os.path.exists(os.path.join(d, IGNORE_FILE)):
            return True
        if norm_path(d) == stop:
            return False
        parent = os.path.dirname(d)
        if parent == d:
            return False
        d = parent
    return False


def repo_ignored(repo_root):
    """A repo (or any folder) is ignored when it, or a folder above it, has `.worklog-ignore` (see path_ignored)."""
    return bool(repo_root) and path_ignored(repo_root)


def is_home_folder(path):
    """True for the user's home folder itself (not a folder below it); case-insensitive on Windows."""
    if not path:
        return False
    try:
        a = os.path.normcase(os.path.abspath(path)).rstrip("\\/")
    except (TypeError, ValueError):
        return False
    return a == os.path.normcase(os.path.abspath(os.path.expanduser("~"))).rstrip("\\/")


def capture_mode(cwd, cfg):
    """What capture does for a session in `cwd`, one rule set for the hooks and the transcript safety net:
    "time" inside the data home and in the home folder itself (timestamp + ticket mentioned, never content), None
    when not captured (outside the capture scope, `.worklog-ignore` here or above, Chitragupta's runtime and settings
    folder), else "full". Folders below the home folder (repos, notes) stay "full"."""
    if not cwd:
        return None
    if path_within(cwd, home()):
        return "time"
    if not scope_allows(cwd, cfg) or path_within(cwd, user_dir()) or path_ignored(cwd):
        return None
    if is_home_folder(cwd):
        return "time"
    return "full"


def own_folders():
    """Chitragupta's own folders: the data home, the runtime and settings folder, and the plugin (or runtime copy)
    this code runs from."""
    return [home(), user_dir(), os.path.dirname(PACKAGE_DIR)]


def in_own_folder(path):
    return bool(path) and any(path_within(path, p) for p in own_folders())


def temp_dirs():
    """The system temp folder(s): scratch and test folders live there, never work to learn from. The same places
    tempfile.gettempdir() looks (that module is only for chitragupta/safety)."""
    cands = [os.environ.get(k) for k in ("TMPDIR", "TEMP", "TMP")]
    if os.name == "nt":
        cands += [os.path.join(os.environ.get("LOCALAPPDATA") or "", "Temp") if os.environ.get("LOCALAPPDATA") else "",
                  os.path.join(os.environ.get("SystemRoot") or "C:\\Windows", "Temp")]
    else:
        cands += ["/tmp", "/var/tmp", "/usr/tmp"]
    out = []
    for p in cands:
        if p and norm_path(p) not in [norm_path(x) for x in out]:
            out.append(p)
    return out


def learnable_path(path, cfg):
    """May the engine learn settings (a new ticket prefix, a repo to watch) from work in this folder? Only from
    captured work: inside the capture scope, not ignored (.worklog-ignore here or above), not under the system temp
    folder, and not inside Chitragupta's own folders (data home, runtime, plugin)."""
    if not path or not scope_allows(path, cfg) or in_own_folder(path):
        return False
    if any(path_within(path, t) for t in temp_dirs()):
        return False
    return not path_ignored(path)
