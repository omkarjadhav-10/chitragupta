"""Which existing Claude Code MCP server the Jira jobs use: the one resolution path for setup, doctor, the jobs, the
allowlist and the dashboard.

The source of truth is the user's own Claude Code configuration, read only (never edited, renamed or replaced):

    user     <claude config>/.claude.json  top-level  mcpServers
    local    <claude config>/.claude.json  projects[<path>].mcpServers
    project  <path>/.mcp.json               mcpServers   (only the servers the user approved in Claude Code)

Precedence for one project is local > project > user, as in Claude Code. Background jobs run in Chitragupta's own
sandbox folder, so only the user scope applies unless a selection names a project (`mcp.jira.project`): then that
project's local and project sources apply too. A server that exists only in some project's scope is never treated
as user-global.

A server is compatible by its definition, not its name: a stdio definition that launches the `mcp-atlassian` package
(`uvx mcp-atlassian[@x.y]`, `pipx run mcp-atlassian`, `python -m mcp_atlassian`, an `mcp-atlassian` executable, the
`ghcr.io/sooperset/mcp-atlassian` image). The official Atlassian remote MCP (a URL on atlassian.com / atlassian.net)
and the claude.ai Atlassian connector have other tool names: they are reported as incompatible, never used.

Selection, in order:
  1. the configured name (`mcp.jira.server`, else the legacy default `mcp-atlassian`) when it exists in the
     applicable sources and isn't the official remote server: used as it is (how "explicit" / "legacy-default");
  2. otherwise exactly one compatible server in the applicable sources: used automatically (how "auto"), with no
     config write and nothing for the user to repair;
  3. several compatible servers: "ambiguous" (never guessed; `setup use-jira <server>` picks one);
  4. none: "scope" (one exists only in a project or local scope that doesn't apply, or isn't approved there),
     "incompatible" (only the official remote server / connector) or "missing".

Everything is re-read on every call, so a renamed or changed definition is picked up by the next job. The result
never carries a credential: no env, header or argument value, only names, scopes, the Jira host and a fingerprint
(a truncated SHA-256 of the whole definition, so a changed token or URL gives a new source identity).
"""
import datetime as _dt
import hashlib
import json
import os
import re
from urllib.parse import urlparse

from . import common

LEGACY_DEFAULT = "mcp-atlassian"
STATUSES = ("resolved", "ambiguous", "missing", "incompatible", "scope")
COMPATIBLE = "mcp-atlassian"
REMOTE = "atlassian-remote"
UNKNOWN = "unknown"
PACKAGE = "mcp-atlassian"
IMAGE = "sooperset/mcp-atlassian"
MAX_PROJECTS = 500  # projects whose scopes are looked at for the "only in a project" diagnostic

_VERSION_CUT = re.compile(r"(@|==|>=|<=|~=|!=|\[|<|>)")


# --------------------------------------------------------------------------- reading Claude Code's definitions

def claude_json():
    """Claude Code's global state file, read only (mcpjobs.claude_json: the one reader, patched in tests)."""
    from . import mcpjobs
    return mcpjobs.claude_json() or {}


def _servers(d):
    return {k: v for k, v in ((d or {}).get("mcpServers") or {}).items() if isinstance(k, str) and isinstance(v, dict)} \
        if isinstance(d, dict) else {}


def _project_entry(cj, folder):
    key = common.norm_path(folder)
    for p, pv in ((cj or {}).get("projects") or {}).items():
        if isinstance(pv, dict) and common.norm_path(p) == key:
            return pv
    return {}


def _read(path):
    d = common.read_json(path, {}) if os.path.isfile(path) else {}
    return d if isinstance(d, dict) else {}


def _approval(cj, project):
    """name -> True when Claude Code would load that .mcp.json server for `project`: approved by
    enableAllProjectMcpServers or enabledMcpjsonServers, and not in disabledMcpjsonServers (the project's entry in
    .claude.json and the user, project and local settings files)."""
    from . import plugin
    srcs = [_project_entry(cj, project), _read(os.path.join(plugin.claude_dir(), "settings.json")),
            _read(os.path.join(project, ".claude", "settings.json")),
            _read(os.path.join(project, ".claude", "settings.local.json"))]
    every = any(s.get("enableAllProjectMcpServers") is True for s in srcs)
    on, off = set(), set()
    for s in srcs:
        on |= {x for x in s.get("enabledMcpjsonServers") or [] if isinstance(x, str)}
        off |= {x for x in s.get("disabledMcpjsonServers") or [] if isinstance(x, str)}
    return lambda name: name not in off and (every or name in on)


def project_sources(cj, project):
    """(local servers, approved .mcp.json servers, unapproved .mcp.json names) for one project folder."""
    local = _servers(_project_entry(cj, project))
    shared = _servers(_read(os.path.join(project, ".mcp.json")))
    ok = _approval(cj, project) if shared else (lambda n: False)
    return local, {n: s for n, s in shared.items() if ok(n)}, sorted(n for n in shared if not ok(n))


# --------------------------------------------------------------------------- classification

def _words(s):
    out = [str(s.get("command") or "")] + [str(a) for a in s.get("args") or [] if isinstance(a, (str, int, float))]
    return [w.strip() for w in out if str(w).strip()]


def kind_of(sdef):
    """A server definition -> "mcp-atlassian" (the supported package) | "atlassian-remote" | "unknown"."""
    s = sdef if isinstance(sdef, dict) else {}
    url = str(s.get("url") or "")
    if url:
        host = (urlparse(url).hostname or "").lower()
        if host in ("atlassian.com", "atlassian.net") or host.endswith((".atlassian.com", ".atlassian.net")):
            return REMOTE
        return UNKNOWN  # a URL can't say which program serves it
    words = _words(s)
    for i, w in enumerate(words):
        low = w.lower().replace("\\", "/")
        if IMAGE in low:  # the image (any registry / tag) or the project's own git URL
            return COMPATIBLE
        for part in [low] + ([low.split("=", 1)[1]] if low.startswith("--") and "=" in low else []):
            base = part.rsplit("/", 1)[-1]
            for ext in (".exe", ".cmd", ".bat"):
                if base.endswith(ext):
                    base = base[:-len(ext)]
            if _VERSION_CUT.split(base, 1)[0] == PACKAGE:
                return COMPATIBLE
        if low in ("mcp_atlassian", "mcp_atlassian.__main__") and i > 0 and words[i - 1] == "-m":
            return COMPATIBLE
    return UNKNOWN


def instance_of(sdef):
    """The Jira host a definition points at (JIRA_URL in its env or arguments), lower case, or ""."""
    s = sdef if isinstance(sdef, dict) else {}
    url = str((s.get("env") or {}).get("JIRA_URL") or "") if isinstance(s.get("env"), dict) else ""
    words = _words(s)
    for i, w in enumerate(words):
        if not url and w.upper().startswith("JIRA_URL="):
            url = w.split("=", 1)[1]
        elif not url and w.lower() == "--jira-url" and i + 1 < len(words):
            url = words[i + 1]
        elif not url and w.lower().startswith("--jira-url="):
            url = w.split("=", 1)[1]
    if not url or "${" in url:
        return ""
    return (urlparse(url if "://" in url else "https://" + url).hostname or "").lower()


def fingerprint(sdef):
    """A non-secret identity of the whole definition: 16 hex characters of its SHA-256."""
    blob = json.dumps(sdef if isinstance(sdef, dict) else {}, sort_keys=True, ensure_ascii=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _row(name, sdef, scope, project=None, applies=True):
    """A candidate: `applies` False for a server found only in another project's scope (diagnostics only)."""
    k = kind_of(sdef)
    return {"server": name, "scope": scope, "project": project, "kind": k, "compatible": k == COMPATIBLE,
            "applies": applies, "instance": instance_of(sdef), "fingerprint": fingerprint(sdef)}


# --------------------------------------------------------------------------- resolution

def selection(cfg):
    """(configured server name or "", configured project folder or "") from mcp.jira."""
    j = ((cfg or {}).get("mcp") or {}).get("jira") or {}
    j = j if isinstance(j, dict) else {}
    return str(j.get("server") or "").strip(), str(j.get("project") or "").strip()


def _view(cj, project):
    """name -> (definition, row) for the sources that apply: user, plus local > project for a selected project."""
    view = {n: (s, _row(n, s, "user")) for n, s in _servers(cj).items()}
    unapproved = []
    if project:
        local, shared, unapproved = project_sources(cj, project)
        for n, s in shared.items():
            view[n] = (s, _row(n, s, "project", project))
        for n, s in local.items():
            view[n] = (s, _row(n, s, "local", project))
    return view, unapproved


def _elsewhere(cj, project, name):
    """Rows of compatible (or `name`d) servers that exist only in some other project's local or project scope."""
    out = []
    for p in list(((cj or {}).get("projects") or {}))[:MAX_PROJECTS]:
        if project and common.norm_path(p) == common.norm_path(project):
            continue
        local = _servers(_project_entry(cj, p))
        shared = _servers(_read(os.path.join(p, ".mcp.json"))) if os.path.isdir(p) else {}
        for scope, servers in (("local", local), ("project", shared)):
            for n, s in servers.items():
                r = _row(n, s, scope, p, applies=False)
                if r["compatible"] or n == name:
                    out.append(r)
    return out


def _where(row):
    if row["scope"] == "user":
        return "user scope"
    return "%s scope of %s" % (row["scope"], row["project"])


def source_id(res):
    """The identity of what a result points at: server, scope, project and fingerprint when resolved; else a hash of
    the configured name and the candidates that apply. A job's skip and offline records carry it, so a changed source
    isn't held back by an older source's failure."""
    if res.get("status") == "resolved":
        return "%s|%s|%s|%s" % (res.get("server"), res.get("scope"), res.get("project") or "", res.get("fingerprint"))
    cand = sorted("%s/%s/%s/%s" % (c["server"], c["scope"], c.get("project") or "", c["fingerprint"])
                  for c in res.get("candidates") or [] if c.get("applies", True))
    cand.append("%s/%s" % (res.get("configured"), res.get("configured_project") or ""))
    return "unresolved|%s" % (hashlib.sha256("\n".join(cand).encode("utf-8")).hexdigest()[:16])


def _resolve(cfg, cj=None, connectors=None, full=False):
    """-> (result, definition or None). `cj` is Claude Code's .claude.json (read here when None); `connectors` the
    names `claude mcp list` showed (claude.ai connectors aren't in .claude.json); `full` also lists servers that
    exist only in other projects' scopes."""
    cj = claude_json() if cj is None else (cj or {})
    configured, project = selection(cfg)
    name = configured or LEGACY_DEFAULT
    how_named = "explicit" if configured and configured != LEGACY_DEFAULT else "legacy-default"
    view, unapproved = _view(cj, project)
    rows = [r for _, r in view.values()]
    res = {"status": "missing", "server": None, "scope": None, "project": None, "how": None, "kind": None,
           "instance": "", "fingerprint": None, "configured": name, "configured_project": project or None,
           "candidates": rows, "reason": ""}

    def done(status, row, how, reason):
        res.update(status=status, reason=reason)
        if row is not None:
            res.update(server=row["server"], scope=row["scope"], project=row["project"], how=how, kind=row["kind"],
                       instance=row["instance"], fingerprint=row["fingerprint"])
        res["source"] = source_id(res)
        return res, (json.loads(json.dumps(view[row["server"]][0])) if row is not None else None)

    named = view.get(name)
    note = ""
    if named and named[1]["kind"] != REMOTE:
        r = named[1]
        return done("resolved", r, how_named, "server %r (%s%s), %s" % (
            r["server"], _where(r), "; runs the mcp-atlassian package" if r["compatible"] else "",
            "the selected server" if how_named == "explicit" else "the default name"))
    if named:
        note = "%r is the official Atlassian remote MCP, which the jobs can't use; " % name
    elif name in unapproved:
        note = "%r is in %s's .mcp.json but not approved in Claude Code; " % (name, project)
    else:
        note = "the configured %r isn't defined%s; " % (name, " for %s" % project if project else " in user scope")
    compat = [r for r in rows if r["compatible"]]
    if len(compat) == 1:
        r = compat[0]
        return done("resolved", r, "auto", note + "using %r (%s), the only server that runs the mcp-atlassian "
                                                 "package" % (r["server"], _where(r)))
    if len(compat) > 1:
        hosts = sorted({r["instance"] for r in compat if r["instance"]})
        return done("ambiguous", None, None, note + "%d servers run the mcp-atlassian package (%s)%s; pick one with "
                    "`setup use-jira <server>`" % (len(compat), ", ".join("%r in %s" % (r["server"], _where(r))
                                                                         for r in compat),
                                                   " for %d Jira instances" % len(hosts) if len(hosts) > 1 else ""))
    other = _elsewhere(cj, project, name) if full else []  # reads other projects' files: only when asked
    if other:
        res["candidates"] = rows + other
        o = other[0]
        return done("scope", None, None, note + "%r exists only in the %s, which background jobs don't use; to use "
                    "it run `setup use-jira %s --project \"%s\"`" % (o["server"], _where(o), o["server"], o["project"]))
    if project and unapproved:
        return done("scope", None, None, note + "the .mcp.json servers of %s that aren't approved in Claude Code "
                    "aren't used (%s)" % (project, ", ".join(unapproved)))
    remote = [r["server"] for r in rows if r["kind"] == REMOTE] + \
        [n for n in connectors or [] if str(n).lower().startswith("claude.ai") and "atlassian" in str(n).lower()]
    if remote:
        return done("incompatible", None, None, "the official Atlassian remote MCP (%s) is present but not supported "
                    "by v0.1.0 jobs: its tools differ; they need a server that runs the mcp-atlassian package"
                    % ", ".join(remote))
    return done("missing", None, None, note + "no Claude Code MCP server runs the mcp-atlassian package")


def resolve(cfg, cj=None, connectors=None, full=False):
    """The structured result (never a credential):
    {"status": resolved | ambiguous | missing | incompatible | scope, "server", "scope": user | local | project,
     "project", "how": explicit | legacy-default | auto, "kind", "instance", "fingerprint", "source",
     "configured", "configured_project", "candidates": [{"server", "scope", "project", "kind", "compatible",
     "applies", "instance", "fingerprint"}], "reason"}. `full` also looks at other projects' local and project
    scopes (status "scope" instead of "missing"); jobs and cheap readers leave it off."""
    return _resolve(cfg, cj, connectors, full)[0]


def definition(cfg, cj=None, full=False):
    """(result, a copy of the resolved server's definition or None): for the per-job config only."""
    return _resolve(cfg, cj, full=full)


def effective_name(cfg, res=None):
    """The resolved server's name, else the configured (or legacy default) name."""
    res = res or resolve(cfg)
    return res.get("server") or res.get("configured") or LEGACY_DEFAULT


def require(cfg):
    """(result, definition) of a resolved server, else mcpjobs.JobError(skip) with the full reason (other projects'
    scopes looked at too); no model call."""
    from . import mcpjobs
    res, sdef = definition(cfg, full=True)
    if res["status"] != "resolved":
        raise mcpjobs.JobError("Jira MCP %s: %s" % (res["status"], res["reason"]), skip=True)
    return res, sdef


def for_selection(server, project=None, cj=None):
    """What `setup use-jira` would record: the candidate row for `server` in the sources of `project` (or user
    scope), or None."""
    cj = claude_json() if cj is None else (cj or {})
    view, _ = _view(cj, project or "")
    got = view.get(server)
    return got[1] if got else None


# --------------------------------------------------------------------------- diagnostics (read only)

def backoff(health, cfg, res=None, backoff_s=None):
    """The Jira role's skip back-off as it applies to the source that resolves now:
    {"at", "reason", "source", "applies": bool, "why"}; `applies` is False when the skip was recorded for a different
    source (or an older install's skip named another server). None when there is no skip."""
    from . import kbjobs
    m = (health or {}).get("mcp") or {}
    at = (m.get("skip") or {}).get("jira")
    if not at:
        return None
    res = res or resolve(cfg)
    lsr = m.get("last_skip_reason")
    reason = lsr.get("jira") if isinstance(lsr, dict) else (lsr if isinstance(lsr, str) else "")
    rec = (m.get("skip_source") or {}).get("jira") if isinstance(m.get("skip_source"), dict) else None
    cur = res.get("source") or source_id(res)
    if rec:
        same = rec == cur
    else:  # recorded before sources were kept: it was about the configured name
        same = res.get("status") != "resolved" or res.get("server") == res.get("configured")
    t = common.parse_ts(at)
    window = kbjobs.OFFLINE_BACKOFF_S if backoff_s is None else backoff_s
    live = bool(t and (common.now() - t).total_seconds() < window)
    return {"at": at, "reason": str(reason or ""), "source": rec, "applies": bool(live and same),
            "why": "backing off until %s" % (t + _dt.timedelta(seconds=window)).isoformat(timespec="seconds")
            if live and same else ("recorded for another source" if live else "expired")}


# The status word setup, doctor and the Evidence Graph show for a result that didn't resolve (one wording everywhere).
WORDS = {"ambiguous": "ambiguous", "missing": "missing", "incompatible": "unsupported", "scope": "scope"}


def status_word(res):
    """"resolved", or the word setup / doctor show for an unresolved result (ambiguous, missing, unsupported, scope)."""
    st = (res or {}).get("status")
    return "resolved" if st == "resolved" else WORDS.get(st, st or "unknown")


def diagnostic(cfg, health=None, key=None, full=False, res=None):
    """Read-only Jira source diagnostic for Stage-2 surfaces: the resolution, the back-off as it applies to that
    source and, with `key`, the latest card job record and error for that ticket. Never a credential, nothing written.
    `full`: resolve as setup / doctor do (other projects' scopes looked at too: "scope" rather than "missing"); `res`:
    a resolution already made. -> {"source": resolve(), "enabled", "backoff", "job", "job_error", "offline",
    "server_state", "last_ok"}"""
    from . import mcpjobs
    health = health if health is not None else (common.read_json(common.wl("health.json"), {}) or {})
    health = health if isinstance(health, dict) else {}
    m = health.get("mcp") or {}
    res = res or resolve(cfg, full=full)
    srv = res.get("server")
    job = "jira-card-%s" % key if key else None
    jobs, errs = m.get("jobs") or {}, m.get("job_errors") or {}
    rec = jobs.get(job) if job and isinstance(jobs, dict) else None
    err = errs.get(job) if job and isinstance(errs, dict) else None
    st = (m.get("server_state") or {}).get(srv) if srv else None
    stsrc = (m.get("server_source") or {}).get(srv) if srv and isinstance(m.get("server_source"), dict) else None
    return {"source": res, "enabled": mcpjobs.enabled(cfg or {}, "jira"), "backoff": backoff(health, cfg, res),
            "job": rec, "job_error": err,
            "offline": mcpjobs.offline_since(health, srv) if srv else None,
            "server_state": dict(st, current=(not stsrc or stsrc == res.get("source"))) if isinstance(st, dict) else None,
            "last_ok": (m.get("last_ok") or {}).get(srv) if srv else None}
