"""Read-only MCP harness and the worklog's MCP jobs (Jira cards / evening facts; database-MCP schema cards, QA trace,
link map). The Git-host PR job (hostmcp.py) runs through the same harness.

Every job is one `claude -p` call (haiku, lean flags) with only the server(s) and read tools that job needs:
  --strict-mcp-config --mcp-config <per-job file>   --allowedTools <job reads>   --disallowedTools <server writes>
  built by chitragupta.safety.claude: no built-in tools, dontAsk, and a fail-closed PreToolUse guard (profile mcp)
Raw tool results are taken from the stream-json events and written to local files; the model only picks the calls
and returns a short JSON. Never run from hooks; budget = mcp.daily_call_budget calls a day.

The database MCP is whatever server mcp.database.server names (no default: absent -> database jobs are skipped).
Its tool names come from mcp.database.tools {query, describe_table, list_tables, list_schemas, list_connections}
(defaults: run_query, describe_table, list_tables, list_schemas, list_connections), so any read-only database MCP
can be wired by config. Argument names (connectionId, schema, table, limit, sql) are that server's API.
"""
import datetime as _dt
import json
import os
import re
import time

from . import common
from . import extract
from . import modelbudget
from .redact import redact
from .safety import claude as builder, commands, paths
from .safety.mcp import CONNECTIONLESS_DEFAULT

MCP_DIR = None  # set lazily: <home>/.worklog/mcp


def mcp_dir():
    return common.wl("mcp")


def user_env(name):
    """Env var from this process, else the Windows user environment (set after this process started)."""
    v = os.environ.get(name)
    if v:
        return v
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return winreg.QueryValueEx(k, name)[0]
    except (ImportError, OSError):
        return None


_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-[^}]*)?\}")


def _refs(obj):
    return set(_REF.findall(json.dumps(obj)))


# --------------------------------------------------------------------------- server definitions

def claude_json():
    """Claude Code's .claude.json (read only), at the one path every reader uses (plugin.claude_json_path:
    $CLAUDE_CONFIG_DIR/.claude.json when that variable is set, else ~/.claude.json)."""
    from . import plugin
    return common.read_json(plugin.claude_json_path(), {}) or {}


_RUNTIME = {}  # credentials read from ~/.claude.json for this process only: passed to the job's env, never written

_SECRET_NAME = re.compile(r"(?i)(token|secret|password|passwd|api[_-]?key|credential|cookie|authorization|"
                          r"private[_-]?key|session)")


def _rt_var(name, what):
    return "CHITRAGUPTA_RT_" + re.sub(r"[^A-Z0-9]", "_", ("%s_%s" % (name, what)).upper())


def runtime_refs(name, s):
    """Replace literal credentials in a server definition (a copy) by ${CHITRAGUPTA_RT_...} references: auth headers,
    env values with a secret-looking name, and the value after a secret-looking --flag in the arguments. The values
    go only into this process's _RUNTIME and from there into the job process's environment, never into a file."""
    for k, v in list((s.get("headers") or {}).items()):
        if k.lower() in ("authorization", "x-api-key", "cookie") and not _REF.search(str(v)):
            var = _rt_var(name, k)
            _RUNTIME[var] = str(v)
            s["headers"][k] = "${%s}" % var
    env = s.get("env") if isinstance(s.get("env"), dict) else {}
    for k, v in list(env.items()):
        if _SECRET_NAME.search(k) and v not in (None, "") and not _REF.search(str(v)):
            var = _rt_var(name, k)
            _RUNTIME[var] = str(v)
            env[k] = "${%s}" % var
    args = s.get("args") if isinstance(s.get("args"), list) else []
    for i, a in enumerate(list(args)):
        if not isinstance(a, str) or not a.startswith("--") or not _SECRET_NAME.search(a.split("=", 1)[0]):
            continue
        if "=" in a:
            flag, v = a.split("=", 1)
            if v and not _REF.search(v):
                var = _rt_var(name, flag.lstrip("-"))
                _RUNTIME[var] = v
                args[i] = "%s=${%s}" % (flag, var)
        elif i + 1 < len(args) and isinstance(args[i + 1], str) and args[i + 1] and \
                not args[i + 1].startswith("-") and not _REF.search(args[i + 1]):
            var = _rt_var(name, a.lstrip("-"))
            _RUNTIME[var] = args[i + 1]
            args[i + 1] = "${%s}" % var
    return s


def server_def(name):
    """User-scope server definition from ~/.claude.json, credentials replaced (runtime_refs). The Jira server comes
    from jiraserver instead (job_config): it may be resolved from another scope or under another name."""
    s = (claude_json().get("mcpServers") or {}).get(name)
    if not s:
        raise JobError("server %s is not configured" % name, skip=True)
    return runtime_refs(name, json.loads(json.dumps(s)))


_CONTAINER = ("docker", "podman")


def _container_env(s, names):
    """A docker / podman definition passes env to the container only with `-e NAME`: add the narrowing names before
    the image (the copy in the per-job file only)."""
    args = s.get("args") if isinstance(s.get("args"), list) else None
    cmd = os.path.basename(str(s.get("command") or "")).lower()
    if not args or cmd.rsplit(".", 1)[0] not in _CONTAINER:
        return
    img = next((i for i, a in enumerate(args) if isinstance(a, str) and "mcp-atlassian" in a.lower()), None)
    if img is None:
        return
    have = {str(args[i + 1]).split("=", 1)[0] for i in range(len(args) - 1) if args[i] in ("-e", "--env")}
    add = []
    for n in names:
        if n not in have:
            add += ["-e", n]
    s["args"] = args[:img] + add + args[img:]


POST_TOOLS = ["jira_add_worklog"]  # the one Jira write (safety rule 6): what a jira-worklog-post job loads


def job_config(server, tools, job, cfg=None, write=False):
    """The per-job --mcp-config. `write` (only the jira-worklog-post job): the resolved Jira server with exactly
    POST_TOOLS enabled and its read-only mode off; anything else raises before a model call."""
    from . import jiraserver
    res, jdef = jiraserver.definition(cfg or {})
    if res["status"] != "resolved" and server == jiraserver.effective_name(cfg or {}, res):
        jiraserver.require(cfg or {})  # raises JobError(skip) with the full reason, before any model call
    if write and not (res["status"] == "resolved" and server == res["server"] and list(tools) == POST_TOOLS):
        raise JobError("the worklog post job runs only %s on the resolved Jira server" % ", ".join(POST_TOOLS))
    if res["status"] == "resolved" and server == res["server"]:
        # the Jira server: the existing definition the resolver found (any scope, any name), read fresh every job;
        # the server itself enforces read-only and loads only this job's tools
        s = runtime_refs(server, jdef)
        env = {k: v for k, v in (s.get("env") or {}).items()
               if not (k.startswith("CONFLUENCE_") and all(t.startswith("jira_") for t in tools))}
        env["READ_ONLY_MODE"] = "false" if write else "true"  # write: only POST_TOOLS load, the guard pins them
        env["ENABLED_TOOLS"] = ",".join(tools)
        s["env"] = env
        _container_env(s, ["READ_ONLY_MODE", "ENABLED_TOOLS"])
    else:
        s = server_def(server)
    _harden_git_host(server, s)
    path = os.path.join(common.wl("cache", "mcp"), job + ".json")
    common.write_json(path, {"mcpServers": {server: s}})
    return path, _refs(s)


def _harden_git_host(server, s):
    """A GitHub MCP server also runs in its own read-only mode with only the pull-request toolset (stdio: env;
    the hosted server: headers). The guard and the allowlist decide either way; this only narrows what loads."""
    entry = ((common.read_json(os.path.join(mcp_dir(), "allow.json"), {}) or {}).get("servers") or {}).get(server) or {}
    if entry.get("role") != "git-host" or entry.get("provider") != "github":
        return
    if s.get("url"):
        s.setdefault("headers", {}).update({"X-MCP-Readonly": "true", "X-MCP-Toolsets": "pull_requests"})
    else:
        s.setdefault("env", {}).update({"GITHUB_READ_ONLY": "1", "GITHUB_TOOLSETS": "pull_requests"})


# --------------------------------------------------------------------------- the call

class JobError(Exception):
    def __init__(self, msg, skip=False, transient=False, code=""):
        super().__init__(msg)
        self.code = code  # Jira answered, and what it said rules the ticket out: "key", "source", "owner", "status"
        self.skip = skip  # offline / signed out / over budget: skip quietly
        self.transient = transient  # a server still connecting ("pending") when the job started: worth a later retry


def budget_left(health, cfg, day):
    """Jobs left today. A unit is spent only by a run that made at least one MCP tool call (mcp.calls); runs that made
    none (a server down, the model gave up) are counted apart (mcp.empty) under their own cap of the same size, so a
    server that keeps failing can't start model calls without end."""
    m = health.setdefault("mcp", {})
    calls = m.setdefault("calls", {})
    cut = (_dt.date.fromisoformat(day) - _dt.timedelta(days=7)).isoformat()
    for counts in (calls, m.get("empty") or {}):
        for d in list(counts):
            if d < cut:
                del counts[d]
    budget = int(((cfg.get("mcp") or {}).get("daily_call_budget")) or 10)
    return min(budget - int(calls.get(day) or 0), budget - int((m.get("empty") or {}).get(day) or 0))


_SAVED = re.compile(r"(?:saved to:?)\s+((?:[A-Za-z]:[\\/]|/)[^\r\n]*?\.(?:txt|json))", re.I)  # Windows or POSIX path


def _persisted(content):
    """Full text of a tool result Claude Code moved to a file (the model only saw a preview). The file sits under
    ~/.claude/projects/; it is read and then deleted, so the data lives only in the local knowledge base."""
    if not isinstance(content, str) or "saved to" not in content:
        return None
    m = _SAVED.search(content)
    if not m or not os.path.isfile(m.group(1)):
        return None
    p = m.group(1)
    try:
        txt = common.read_text(p)
    except OSError:
        return None
    try:
        paths.delete(p, caller="mcpjobs.persisted")
    except OSError as e:  # a refused delete (safety.Blocked is a PermissionError) must not lose the text already read
        if not _DELETE_REFUSED:
            _DELETE_REFUSED.append(p)
            common.log("mcp", "saved tool result kept (delete refused: %s): %s" % (str(e)[:160], p))
    return txt


_DELETE_REFUSED = []  # the refusal is logged once per process

# Claude Code's notice for a tool result it moved to a file instead of passing inline (over MAX_MCP_OUTPUT_TOKENS).
_OVERSIZED = re.compile(r"exceeds maximum allowed tokens", re.I)
_OVERSIZED_CHARS = re.compile(r"result \(([\d,]+) characters\)", re.I)
MAX_OUTPUT_TOKENS_DEFAULT = 150000  # mcp.max_output_tokens: large Jira results arrive inline, not in a saved file


def max_output_tokens(cfg):
    """MAX_MCP_OUTPUT_TOKENS for a job's claude process (mcp.max_output_tokens, 25,000..1,000,000). Jobs run without
    session persistence, so a result Claude Code saves to a file is gone once the process exits: it must come inline."""
    try:
        v = int(((cfg or {}).get("mcp") or {}).get("max_output_tokens") or MAX_OUTPUT_TOKENS_DEFAULT)
    except (TypeError, ValueError, AttributeError):
        v = MAX_OUTPUT_TOKENS_DEFAULT
    return max(25000, min(1000000, v))


def oversized(content):
    """True when a tool result is Claude Code's "too large, saved to a file" notice rather than the result itself."""
    return isinstance(content, str) and len(content) < 4000 and bool(_OVERSIZED.search(content) or
                                                                    _SAVED.search(content))


def lost_result(res, tool_suffix):
    """A specific reason when a call of `tool_suffix` came back only as the oversized notice and its saved copy could
    not be read (jobs keep no session folder), else None."""
    for c in res.get("calls") or []:
        if str(c.get("name") or "").endswith("__" + tool_suffix) and c.get("oversized"):
            m = _OVERSIZED_CHARS.search(str(c.get("result") or ""))
            size = " (%s characters)" % m.group(1) if m else ""
            return "%s result too large%s and its saved copy was gone" % (tool_suffix, size)
    return None


def why_empty(res, tool_suffix):
    """Why `tool_suffix` gave nothing usable: the lost oversized result, else the tool's error, else the run's text."""
    calls = res.get("calls") or []
    return lost_result(res, tool_suffix) or next(
        (c["result"] for c in calls if c.get("is_error") and str(c.get("name") or "").endswith("__" + tool_suffix)),
        None) or next((c["result"] for c in calls if c.get("is_error")), None) or res.get("result") or "no result"


def _worklog_text(blocks):
    """One MCP text block. Never flatten an error, a mixed response or missing content into a valid list."""
    if len(blocks) != 1 or not isinstance(blocks[0], dict):
        return None
    block = blocks[0]
    if block.get("type") != "text" or set(block) - {"type", "text", "annotations", "_meta"}:
        return None
    return block.get("text") if isinstance(block.get("text"), str) else None


def unwrap(x, *, worklog_check=False):
    """Tool result text -> JSON: handles {"result": "<json>"}, [{"type":"text","text": ...}] and nested strings."""
    for _ in range(4):
        if isinstance(x, str):
            try:
                x = json.loads(x)
                continue
            except ValueError:
                return x
        if isinstance(x, list) and x and all(isinstance(i, dict) and "text" in i for i in x):
            x = _worklog_text(x) if worklog_check else "\n".join(i["text"] for i in x)
            continue
        if isinstance(x, dict) and set(x) == {"result"} and isinstance(x["result"], str):
            x = x["result"]
            continue
        break
    return x


def parse_stream(text, *, worklog_check=False):
    """stream-json lines -> {tools_loaded, calls:[{name,input,result,is_error}], out, usage, cost, result}"""
    calls, by_id = [], {}
    res = {"tools_loaded": [], "calls": calls, "out": None, "usage": {}, "cost": 0.0, "result": ""}
    for line in (text or "").splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        t = d.get("type")
        if t == "system" and d.get("subtype") == "init":
            res["tools_loaded"] = d.get("tools") or []
            res["mcp_servers"] = d.get("mcp_servers") or []
        elif t == "assistant":
            for c in (d.get("message") or {}).get("content") or []:
                if c.get("type") == "tool_use":
                    rec = {"id": c.get("id"), "name": c.get("name"), "input": c.get("input"), "result": None, "is_error": None}
                    calls.append(rec)
                    by_id[c.get("id")] = rec
        elif t == "user":
            for c in (d.get("message") or {}).get("content") or []:
                if isinstance(c, dict) and c.get("type") == "tool_result" and c.get("tool_use_id") in by_id:
                    content = c.get("content")
                    if worklog_check and isinstance(content, list):
                        content = _worklog_text(content)
                    elif isinstance(content, list):
                        content = "\n".join(x.get("text", "") for x in content if isinstance(x, dict))
                    err = bool(c.get("is_error"))
                    full = None if worklog_check else _persisted(content)
                    lost = False
                    if full is not None:  # Claude Code saved a large result to a file: take it raw from there
                        content, err = full, False
                    elif oversized(content):  # only the notice, and the saved copy is gone: not data
                        lost = True
                    target = by_id[c["tool_use_id"]]
                    if worklog_check and target.get("is_error") is not None:
                        target.update(result=None, is_error=True, oversized=True)
                    else:
                        target.update(result=content, is_error=err, oversized=lost)
        elif t == "result":
            res["usage"] = d.get("usage") or {}
            res["cost"] = float(d.get("total_cost_usd") or 0)
            res["result"] = d.get("result") or ""
            res["is_error"] = d.get("is_error")
            res["subtype"] = d.get("subtype")
            out = d.get("structured_output")
            if out is None and isinstance(d.get("result"), str):
                try:
                    out = json.loads(d["result"])
                except ValueError:
                    m = re.search(r"\{.*\}", d["result"], re.S)
                    try:
                        out = json.loads(m.group(0)) if m else None
                    except ValueError:
                        out = None
            res["out"] = out
    u = res["usage"]
    res["input_tokens"] = int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0) + \
        int(u.get("cache_creation_input_tokens") or 0)
    res["output_tokens"] = int(u.get("output_tokens") or 0)
    return res


def claude_exe(cfg):
    exe = extract.resolve_claude(cfg)
    if not exe:
        raise JobError("claude executable not found", skip=True)
    return exe


def run(job, servers, reads, writes, task, schema, cfg, health, day=None, max_turns=5, model="haiku", timeout=300,
        stdin_text=None, servers_override=None, keep_stream=True, pin=None, post_pin=None):
    """Run one read-only job. servers: {name: [tool names]} (reads per server). Returns parse_stream() result.
    keep_stream False (row-reading jobs): cache/mcp/<job>.last.jsonl gets one sanitized summary line (job, call
    count, tool names, rc) instead of the stream, so no raw row is kept there. pin: a plan pin file
    (<home>/.worklog/cache/db-jobs/<job>.pin.json) the call's guard then enforces (CHITRAGUPTA_DB_PIN).
    post_pin: the one exception to read-only (jirapost, safety rule 6): a post pin (<home>/.worklog/cache/jira-post/
    p_<id>.pin.json) naming one approved worklog entry; the job then runs under the jira-worklog-post guard profile,
    which allows only that entry's jira_add_worklog (CHITRAGUPTA_JIRA_POST_PIN), on the resolved Jira server only."""
    day = day or common.workday(common.now(), cfg)
    profile = "jira-worklog-post" if post_pin else "mcp"
    manual = common.env("MCP_MANUAL") == "1"  # CLI / asked-for runs: counted apart from the background budget
    if not manual and budget_left(health, cfg, day) <= 0:
        raise JobError("daily MCP call budget used up", skip=True)
    merged, refs = {"mcpServers": {}}, set()
    if not servers_override and common.env("MCP_OVERRIDE"):  # tests: stand-in servers
        servers_override = common.read_json(common.env("MCP_OVERRIDE"), {})
    from . import jiraserver
    jres = jiraserver.resolve(cfg or {})  # re-read every job: the Jira source of this run, if it uses that server
    jsrc = jres.get("source") if jres.get("status") == "resolved" and jres.get("server") in (servers or {}) else None
    if servers_override:
        merged["mcpServers"] = servers_override
    else:
        for srv, tools in servers.items():
            try:
                path, r = job_config(srv, tools, job + "-" + srv, cfg, write=bool(post_pin))
            except JobError as e:  # not configured / not resolved: why this job didn't start
                job_error(health, job, str(e))
                raise
            merged["mcpServers"].update(common.read_json(path)["mcpServers"])
            refs |= r
    cfg_path = os.path.join(common.wl("cache", "mcp"), job + ".json")
    common.write_json(cfg_path, merged)
    env_extra = dict(common.INTERNAL_ENV, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                     MAX_MCP_OUTPUT_TOKENS=str(max_output_tokens(cfg)))  # large results inline, never a lost file
    env_extra[common.DB_PIN_ENV] = os.path.abspath(pin) if pin else ""  # never inherited from this process
    env_extra[common.JIRA_POST_PIN_ENV] = os.path.abspath(post_pin) if post_pin else ""  # nor this one
    for name in refs:
        v = _RUNTIME.get(name) or user_env(name)
        if v:
            env_extra[name] = v
    missing = [n for n in refs if n not in env_extra]
    if missing:  # signed out: don't spend a model call to find out
        err = "missing env %s" % ",".join(sorted(missing))
        job_error(health, job, err)
        for srv in (servers or {}):
            server_down(health, srv, "signed-out", err, source=jsrc if srv == jres.get("server") else None)
        raise JobError("signed out: env %s not set" % ", ".join(sorted(missing)), skip=True)
    allow = common.read_json(os.path.join(mcp_dir(), "allow.json"), None)
    if not allow or any(s not in (allow.get("servers") or {}) for s in (servers or {})):
        ensure_files(cfg)  # never run a job without the read allowlist; a newly resolved Jira server gets its entry
    args = builder.build(claude_exe(cfg), task, profile, model,
                         common.prompt_path("jira_worklog_post.md" if post_pin else "mcp_job.md"), allowed=reads,
                         disallowed=writes, mcp_config=cfg_path, json_schema=schema, output="stream-json",
                         max_turns=max_turns, cfg=cfg)
    m = health.setdefault("mcp", {})
    t0 = time.time()
    common.ensure_dir(common.wl("sandbox"))
    rc, so, se = commands.run(args, "claude", cwd=common.wl("sandbox"), input_text=stdin_text or "", timeout=timeout,
                              env_extra=env_extra, cfg=cfg)
    res = parse_stream(so, worklog_check=job in ("jira-worklog-check", "jira-worklog-post"))
    # Budget: a unit only when the run made at least one MCP tool call; empty runs are counted apart (budget_left).
    ck = ("manual_calls" if manual else "calls") if res["calls"] else ("manual_empty" if manual else "empty")
    counts = m.setdefault(ck, {})
    counts[day] = int(counts.get(day) or 0) + 1
    last = os.path.join(common.wl("cache", "mcp"), job + ".last.jsonl")
    if keep_stream and job not in ("jira-worklog-post", "jira-worklog-check"):
        common.write_text(last, redact(so or "", mode="secrets"))
    else:  # replaces any earlier stream of this job name too
        common.write_text(last, json.dumps({"job": job, "at": common.now_iso(), "calls": len(res["calls"]),
                                            "tools": sorted({str(c.get("name")) for c in res["calls"]}), "rc": rc,
                                            "stream": "not kept"}) + "\n")
    res["seconds"] = round(time.time() - t0, 1)
    res["missing_env"] = missing
    srv_state = {s.get("name"): s.get("status") for s in res.get("mcp_servers") or []}
    srv_error = {s.get("name"): str(s.get("error") or "") for s in res.get("mcp_servers") or [] if s.get("error")}
    jl = m.setdefault("jobs", {})
    jl[job] = {"at": common.now_iso(), "in": res["input_tokens"], "out": res["output_tokens"], "cost": round(res["cost"], 4),
               "calls": len(res["calls"]), "servers": srv_state, "rc": rc}
    if jsrc:
        jl[job].update(source=jsrc, server=jres["server"])  # which existing Jira definition this run used
    modelbudget.record(health, day, "mcp", res["input_tokens"], res["output_tokens"], res["cost"])
    common.log("mcp", "%s rc=%s servers=%s calls=%s in=%s out=%s $%.4f" % (
        job, rc, srv_state, [c["name"] for c in res["calls"]], res["input_tokens"], res["output_tokens"], res["cost"]))
    # A server still "pending" in the init line but whose tools answered during the run was reachable after all.
    answered = {n for n in srv_state if any(str(c.get("name") or "").startswith(mcp_tool(n, "")) and
                                            c.get("result") is not None and not c.get("is_error") for c in res["calls"])}
    bad = [n for n, st in srv_state.items() if st != "connected" and not (_pending(st) and n in answered)]
    for n in srv_state:
        if n not in bad:
            server_ok(health, n, cfg)
    if bad:
        tail = _last_line(se)
        why = []
        for n in bad:
            state = server_state_of(srv_state[n])
            err = srv_error.get(n) or ("%s (%s)" % (srv_state[n], tail) if tail else str(srv_state[n]))
            if job in ("jira-worklog-post", "jira-worklog-check"):
                err = "Jira server unavailable"
            server_down(health, n, state, err, source=jsrc if n == jres.get("server") else None)
            why.append("%s %s: %s" % (n, state, err[:160]))
        job_error(health, job, "; ".join(why))
        ex = JobError("server " + "; ".join(why), skip=True, transient=all(_pending(srv_state[n]) for n in bad))
        ex.calls = len(res["calls"])  # skipped after the run: a call it made may have reached the server (jirapost)
        raise ex
    if rc != 0 and not res["out"]:
        job_error(health, job, "claude rc=%s" % rc)
        raise JobError("claude rc=%s: %s" % (rc, (se or so)[-300:].strip()))
    m.setdefault("job_errors", {}).pop(job, None)
    for c in res["calls"]:
        if c.get("is_error") and ("read-only guard" in str(c.get("result")) or "safety guard" in str(c.get("result"))):
            m.setdefault("denied", []).append({"at": common.now_iso(), "job": job, "tool": c["name"]})
            m["denied"] = m["denied"][-20:]
    return res


# --------------------------------------------------------------------------- server state (health.json "mcp")
#   offline       {server: ISO time}             a server the last job found unreachable or signed out (server-keyed only)
#   server_state  {server: {state, error, at}}   state: unreachable | signed-out | missing
#   job_errors    {job: {error, at}}             why a job failed (missing env, a server down, claude rc)
#   last_ok       {server: ISO time}             the last job that reached the server
# A successful job clears its servers' offline / server_state entries and the role's skip / last_skip_reason.

def _pending(status):
    """Claude Code reports a server it is still connecting to as "pending": a transient state, not a failure."""
    return str(status or "").strip().lower() == "pending"


def server_state_of(status):
    """Claude Code's server status (stream-json init or `claude mcp list`) -> unreachable | signed-out | missing."""
    st = str(status or "").lower()
    if "auth" in st or "sign" in st:
        return "signed-out"
    if st in ("missing", "not listed", "not configured"):
        return "missing"
    return "unreachable"  # failed / pending / timeout / anything else that isn't connected


def _last_line(text):
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    return redact(lines[-1], mode="secrets")[:200] if lines else ""


def server_down(health, server, state, error="", source=None):
    """`source`: the resolved Jira source identity (jiraserver.source_id) when `server` is the Jira server, kept in
    mcp.server_source so a changed definition isn't held back by the old one's failure."""
    m = health.setdefault("mcp", {})
    at = common.now_iso()
    m.setdefault("offline", {})[server] = at
    m.setdefault("server_state", {})[server] = {"state": state, "error": str(error or "")[:200], "at": at}
    if source:
        m.setdefault("server_source", {})[server] = source


def job_error(health, job, error):
    health.setdefault("mcp", {}).setdefault("job_errors", {})[job] = {"error": str(error or "")[:300],
                                                                       "at": common.now_iso()}


def role_of(cfg, server):
    """"jira" / "database" when `server` is that role's configured server, else None."""
    for role in ("jira", "database"):
        if server and server == server_name(cfg or {}, role):
            return role
    return None


def server_ok(health, server, cfg=None):
    """A job reached `server`: forget it was offline (also legacy entries keyed by a job name or a server list)."""
    m = health.setdefault("mcp", {})
    off = m.get("offline") or {}
    role = role_of(cfg, server)
    for k in list(off):
        legacy_job = role and k.startswith(role + "-") and k != server and             not common.parse_ts(off[k] if isinstance(off[k], str) else "")
        if server in str(k).split(",") or legacy_job:
            del off[k]
    (m.get("server_state") or {}).pop(server, None)
    (m.get("server_source") or {}).pop(server, None)
    m.setdefault("last_ok", {})[server] = common.now_iso()
    if role:
        (m.get("skip") or {}).pop(role, None)
        (m.get("skip_source") or {}).pop(role, None)
        lsr = m.get("last_skip_reason")
        if isinstance(lsr, dict):
            lsr.pop(role, None)


def offline_since(health, server):
    """ISO time a job last found `server` unreachable or signed out, or None."""
    v = ((health.get("mcp") or {}).get("offline") or {}).get(server)
    return v if isinstance(v, str) and common.parse_ts(v) else None


def tool_results(res, tool_suffix):
    out = []
    for c in res["calls"]:
        if c["name"].endswith("__" + tool_suffix) and c.get("result") is not None and not c.get("is_error") \
                and not c.get("oversized"):
            txt = c["result"]
            try:
                out.append((c["input"], json.loads(txt)))
            except (TypeError, ValueError):
                out.append((c["input"], txt))
    return out


# --------------------------------------------------------------------------- allowlist

# Allowlist entry for the Jira server, filed under the name of the server jiraserver resolves (the configured
# mcp.jira.server when it exists, else the one existing server that runs the mcp-atlassian package) and re-applied
# from here every day and whenever a job's server has no entry, so a renamed server works and new read tools reach
# existing installs.
JIRA_ALLOW_DEFAULT = {
    "read": ["jira_get_issue", "jira_search", "jira_batch_get_changelogs", "jira_get_worklog", "jira_get_user_profile",
             "jira_get_project_versions"],
    "write": ["jira_add_comment", "jira_add_issues_to_sprint", "jira_add_watcher", "jira_add_worklog",
              "jira_assign_issue", "jira_batch_create_issues", "jira_batch_create_versions",
              "jira_create_customer_request", "jira_create_issue", "jira_create_issue_link",
              "jira_create_remote_issue_link", "jira_create_sprint", "jira_create_version", "jira_delete_issue",
              "jira_download_attachments", "jira_edit_comment", "jira_link_to_epic", "jira_move_issue",
              "jira_move_issues_to_backlog", "jira_remove_issue_link", "jira_remove_watcher",
              "jira_transition_issue", "jira_update_issue", "jira_update_proforma_form_answers",
              "jira_update_sprint", "jira_update_version", "confluence_add_comment", "confluence_add_inline_comment",
              "confluence_add_label", "confluence_copy_page", "confluence_create_page",
              "confluence_create_page_from_template", "confluence_delete_attachment", "confluence_delete_page",
              "confluence_download_attachment", "confluence_download_content_attachments", "confluence_move_page",
              "confluence_reply_to_comment", "confluence_set_page_restrictions", "confluence_update_page",
              "confluence_update_page_section", "confluence_upload_attachment", "confluence_upload_attachments"],
}

ALLOW_DEFAULT = {"max_rows": 20, "servers": {"mcp-atlassian": JIRA_ALLOW_DEFAULT}}

# Allowlist entry for the database MCP, filed under the configured server name (mcp.database.server).
# The tool names are that server's tools.
DATABASE_ALLOW_DEFAULT = {
    "read": ["whoami", "list_connections", "list_schemas", "list_tables", "describe_table", "run_query",
             "get_artifact", "list_artifacts"],
    "write": ["create_artifact", "update_artifact", "archive_artifact", "create_write_request", "update_write_request"],
    "query_tools": ["run_query"],
    "connections": {"qa": "", "dev": ""},
    # tools called without a connection argument (identity, listing connections); every other tool of this server
    # must name exactly one allowed connection (safety/mcp.py connection_reason)
    "connectionless": list(CONNECTIONLESS_DEFAULT),
}


# Roles the jobs use -> the database MCP's tool names (config mcp.database.tools overrides each one).
DATABASE_TOOLS_DEFAULT = {"query": "run_query", "describe_table": "describe_table", "list_tables": "list_tables",
                          "list_schemas": "list_schemas", "list_connections": "list_connections"}


def db_tools(cfg):
    """{role: tool name} for the database MCP: mcp.database.tools over DATABASE_TOOLS_DEFAULT."""
    over = (((cfg or {}).get("mcp") or {}).get("database") or {}).get("tools") or {}
    out = dict(DATABASE_TOOLS_DEFAULT)
    for role in out:
        v = over.get(role) if isinstance(over, dict) else None
        if isinstance(v, str) and v.strip():
            out[role] = v.strip()
    return out


def db_tool(cfg, role):
    return db_tools(cfg)[role]


def _database_allow_entry(cfg):
    """DATABASE_ALLOW_DEFAULT with the configured tool names: a renamed tool replaces the default name in the read
    list (and in query_tools for the query role)."""
    entry = json.loads(json.dumps(DATABASE_ALLOW_DEFAULT))
    _apply_tool_names(entry, cfg, replace=True)
    return entry


def _apply_tool_names(entry, cfg, replace=False):
    """Make the configured (non-default) tool names readable; the query tool is also a query_tools entry, so the
    guard checks its statements. Default names are left exactly as they are."""
    for role, name in db_tools(cfg).items():
        default = DATABASE_TOOLS_DEFAULT[role]
        if name == default:
            continue
        lists = [entry.setdefault("read", [])]
        if role == "query":
            lists.append(entry.setdefault("query_tools", []))
        if role == "list_connections":
            lists.append(entry.setdefault("connectionless", list(CONNECTIONLESS_DEFAULT)))
        for lst in lists:
            if replace and default in lst:
                lst[lst.index(default)] = name
            elif name not in lst:
                lst.append(name)
    return entry


def allow_default(cfg=None):
    """Default allowlist: the Jira server's tools, plus the database MCP's under its configured name (if any), plus
    each configured Git-host server with its provider's classified read tools (hostmcp)."""
    from . import hostmcp
    allow = {"max_rows": ALLOW_DEFAULT["max_rows"], "servers": {server_name(cfg or {}, "jira"): jira_allow_entry()}}
    srv = server_name(cfg or {}, "database")
    if srv:
        allow["servers"].setdefault(srv, _database_allow_entry(cfg))
    for provider, name in hostmcp.configured(cfg or {}).items():
        allow["servers"].setdefault(name, hostmcp.allow_entry(provider))
    return allow


def configured(cfg):
    """True when some MCP job can run: Jira jobs enabled, database jobs enabled with a server name, or a Git-host
    server recorded by setup. Only then does the daily housekeeping write the guard files (.worklog/mcp/allow.json,
    readonly-settings.json)."""
    from . import hostmcp
    return enabled(cfg, "jira") or bool(enabled(cfg, "database") and server_name(cfg, "database")) or \
        bool(hostmcp.configured(cfg))


def jira_allow_entry(existing=None):
    """allow.json entry for the Jira server: the code's reads (only), the known writes plus any listed before."""
    e = dict(existing or {})
    e["read"] = list(JIRA_ALLOW_DEFAULT["read"])
    e["write"] = list(JIRA_ALLOW_DEFAULT["write"]) + sorted(set(e.get("write") or []) - set(JIRA_ALLOW_DEFAULT["write"]))
    return e


_RETIRED_READS = ("get_write_request",)  # never a read (the name floor denies it); dropped from older files


def db_guard_connections(cfg):
    """The connections the guard allows for the database MCP (allow.json `connections`), the one derivation every
    reader shares (dbaccess.approved_scope too): for each environment in qa_data.allowed_envs, its
    mcp.database.connections default, its mcp.database.allowed list and the mcp.database.scope connections that
    declare that environment. A name containing "prod" is always dropped; production is never allowed. A connection
    you revoked (dbaccess.revoke) is dropped until you restore it."""
    from . import dbaccess
    db = (cfg.get("mcp") or {}).get("database") or {}
    envs = (cfg.get("qa_data") or {}).get("allowed_envs") or ["qa"]
    scope = (db.get("scope") or {}).get("connections") if isinstance(db.get("scope"), dict) else None
    allowed = set()
    for env in envs:  # only connections of the allowed environments; production never
        allowed |= set(((db.get("allowed") or {}).get(env)) or [])
        if (db.get("connections") or {}).get(env):
            allowed.add(db["connections"][env])
        for c, e in (scope or {}).items() if isinstance(scope, dict) else []:
            if isinstance(e, dict) and isinstance(e.get("env"), str) and e["env"].strip().lower() == str(env).lower():
                allowed.add(c)
    gone = dbaccess.revoked()
    return sorted(a for a in allowed if isinstance(a, str) and a and "prod" not in a.lower() and a not in gone)


def mcp_tool(server, tool):
    return "mcp__%s__%s" % (server, tool)


def ensure_files(cfg):
    """allow.json (created once; the Jira, database and Git-host entries are refreshed from the code every day) and
    readonly-settings.json (regenerated)."""
    d = mcp_dir()
    common.ensure_dir(d)
    ap = os.path.join(d, "allow.json")
    allow = common.read_json(ap, None)
    if not allow:
        allow = allow_default(cfg)
    srv = server_name(cfg, "database")
    if srv:
        entry = allow.setdefault("servers", {}).setdefault(srv, _database_allow_entry(cfg))
        entry.setdefault("connectionless", list(CONNECTIONLESS_DEFAULT))
        entry["read"] = [t for t in entry.get("read") or [] if t not in _RETIRED_READS]
        _apply_tool_names(entry, cfg)
        entry["connections"] = db_guard_connections(cfg)
        from . import dbaccess  # an explicit mcp.database.scope: per-connection statement scope for the guard
        scopes, scope_args = dbaccess.guard_scopes(cfg)
        if scopes is None:
            entry.pop("scopes", None)
            entry.pop("scope_args", None)
        else:
            entry["scopes"], entry["scope_args"] = scopes, scope_args
    jname = server_name(cfg, "jira")  # under the resolved name, from the code: renames and new read tools apply
    allow.setdefault("servers", {})[jname] = jira_allow_entry(allow["servers"].get(jname))
    from . import hostmcp
    for provider, name in hostmcp.configured(cfg).items():  # re-classified every time: only the provider's reads
        allow.setdefault("servers", {})[name] = hostmcp.allow_entry(provider, allow["servers"].get(name))
    allow["max_rows"] = int((cfg.get("qa_data") or {}).get("max_rows_per_query") or 20)
    common.write_json(ap, allow)
    # Kept for inspection; every job passes the same settings inline (safety.claude.guard_settings, fail-closed).
    common.write_text(os.path.join(d, "readonly-settings.json"),
                      json.dumps(json.loads(builder.guard_settings("mcp", cfg)), indent=2) + "\n")
    return allow


DEFAULT_SERVERS = {"jira": "mcp-atlassian"}  # the database MCP has no default name: mcp.database.server


def configured_name(cfg, key):
    """The name in the config for "jira" / "database" (mcp.<key>.server), else the default ("" for the database)."""
    return ((((cfg or {}).get("mcp") or {}).get(key) or {}).get("server")) or DEFAULT_SERVERS.get(key, "")


def server_name(cfg, key):
    """MCP server name for "jira" / "database" ("" when the database server is not configured). Jira: the server
    jiraserver resolves from Claude Code's existing definitions (never only the configured name); when nothing
    resolves, the configured / default name (jobs then skip: jira_server)."""
    if key == "jira":
        from . import jiraserver
        return jiraserver.effective_name(cfg or {})
    return configured_name(cfg, key)


def enabled(cfg, key):
    """MCP jobs run only when mcp.<key>.enabled is true (absent config = off)."""
    return bool(((cfg.get("mcp") or {}).get(key) or {}).get("enabled", False))


# --------------------------------------------------------------------------- Jira jobs

CARD_SCHEMA = {"type": "object", "properties": {
    "found": {"type": "boolean"}, "title": {"type": "string"}, "type": {"type": "string"}, "status": {"type": "string"},
    "priority": {"type": "string"}, "sprint": {"type": "string"}, "parent": {"type": "string"},
    "summary": {"type": "string", "description": "2-3 plain sentences: the problem and where it stands"},
    "error": {"type": "string"}},
    "required": ["found", "title", "status", "summary"], "additionalProperties": False}


def _adf_text(x):
    """Plain text of a description or comment body (a string, or Atlassian document JSON)."""
    if isinstance(x, str):
        return x
    if isinstance(x, dict):
        return (x.get("text") or "") + " ".join(_adf_text(c) for c in x.get("content") or [])
    if isinstance(x, list):
        return " ".join(_adf_text(c) for c in x)
    return ""


def card_sources(raw, comments=10, description_chars=3000, comment_chars=500):
    """The Jira description and the last `comments` comments of a jira_get_issue result, redacted and cut, kept on the
    card as Recorded sources for the ticket brief. Comment authors are not kept.
    -> {"description": str, "comments": [{"id", "at", "text"}]}"""
    from .redact import redact
    iss = unwrap(raw)
    if not isinstance(iss, dict):
        return {"description": "", "comments": []}
    f = iss.get("fields") if isinstance(iss.get("fields"), dict) else {}
    desc = iss.get("description") if iss.get("description") is not None else f.get("description")
    lst = iss.get("comments") or (iss.get("comment") or {}).get("comments") or (f.get("comment") or {}).get("comments") or []
    out = []
    for c in lst[-comments:] if isinstance(lst, list) else []:
        if isinstance(c, dict):
            body = " ".join(_adf_text(c.get("body")).split())
            if body:
                out.append({"id": str(c.get("id") or ""), "at": str(c.get("created") or "")[:25],
                            "text": common.truncate(redact(body), comment_chars)})
    return {"description": common.truncate(redact(" ".join(_adf_text(desc).split())), description_chars), "comments": out}


# resolutiondate / statuscategorychangedate: when a Done ticket was completed (the personal ticket map's card basis)
CARD_FIELDS = ("summary,issuetype,status,priority,parent,issuelinks,description,comment,customfield_10020,labels,"
               "resolutiondate,statuscategorychangedate")


def card_fields(cfg):
    """The fields the card job reads: the base set, plus the fix versions, assignee and configured release / UAT
    fields when release tracking is on, the assignee whenever your Jira account is confirmed (ticket ownership) and the
    validated Companion acceptance-criteria fields (`companion.criteria_fields`) — all in the same single call."""
    from . import companionplanning, profile, release
    extra = release.card_fields(cfg) if release.enabled(cfg) else []
    if profile.Policy(cfg).jira_account() and "assignee" not in extra:
        extra.append("assignee")
    extra += [f for f in companionplanning.criteria_fields(cfg) if f not in extra]
    return ",".join([CARD_FIELDS] + [f for f in extra if f not in CARD_FIELDS.split(",")])


def jira_card(key, cfg, health, *, fresh_instance=None, verify=None):
    """One read-only job for a ticket's card, saved as data/jira/<KEY>.json. `fresh_instance`: only a new answer from
    that Jira site counts. `verify`: callable(raw issue) that raises JobError to refuse it. A refused answer is
    not saved anywhere, and no copy of the job's output is kept."""
    srv = server_name(cfg, "jira")  # resolved by jiraserver; run() skips with its reason when none resolves
    reads = [mcp_tool(srv, "jira_get_issue")]
    fields = card_fields(cfg)
    task = ("Call jira_get_issue once with issue_key=%s, fields=\"%s\", comment_limit=30. Then return the JSON. "
            "found=false only when the tool says the issue does not exist. summary: 2-3 plain sentences on the problem "
            "and where it stands." % (key, fields))
    res = run("jira-card-" + key, {srv: ["jira_get_issue"]}, reads, _writes(srv, cfg), task, CARD_SCHEMA, cfg, health,
              max_turns=3, **({"keep_stream": False} if verify else {}))
    raw = tool_results(res, "jira_get_issue")
    out = res.get("out") or {}
    rec = {"key": key, "fetched_at": common.now_iso(), "card": out, "raw": raw[0][1] if raw else None,
           "error": next((c["result"] for c in res["calls"] if c.get("is_error")), None), "fields": fields}
    issue = unwrap(rec["raw"])
    if fresh_instance is not None or verify:
        if (len(raw) != 1 or raw[0][0].get("issue_key") != key or not isinstance(issue, dict)
                or issue.get("key", key) != key or not out.get("found") or rec["error"] or out.get("error")):
            other = isinstance(issue, dict) and issue.get("key", key) != key
            raise JobError("No fresh Jira issue was returned for the requested key.", code="key" if other else "")
    if fresh_instance is not None:
        from urllib.parse import urlsplit
        from . import jiraserver
        expected_host = urlsplit(fresh_instance if "://" in fresh_instance else "//" + fresh_instance).hostname
        hosts = {host for host in (urlsplit(issue.get("self") or "").hostname,
                                   jiraserver.resolve(cfg).get("instance")) if host}
        if not expected_host or hosts != {expected_host}:
            raise JobError("Cannot confirm the Jira instance of this issue.", code="source")
        rec["instance"] = fresh_instance
    if verify:
        verify(issue)
    path = common.hp("data", "jira", key + ".json")
    old = common.read_json(path, {}) or {}
    if not raw and old.get("raw"):
        rec["raw"] = old["raw"]  # keep the last good copy
    if rec["raw"] and isinstance(out, dict):
        out.update(card_sources(rec["raw"]))  # description + last 10 comments: the brief's Recorded sources
    common.write_json(path, rec)
    if raw and out.get("found"):
        health.setdefault("mcp", {})["jira_auth_ok"] = common.now_iso()
    return rec


DONE_SCHEMA = {"type": "object", "properties": {"done": {"type": "boolean"}}, "required": ["done"],
               "additionalProperties": False}

COMPLETION_FIELDS = "status,assignee,resolutiondate,statuscategorychangedate"
COMPLETION_BATCH = 50  # jira_search returns at most 50 issues a call


def field_value(x):
    """A Jira field as mcp-atlassian returns it: the value itself, or {"value": ...} for a field it doesn't model."""
    return x.get("value") if isinstance(x, dict) and "value" in x and set(x) <= {"value", "field_id", "name"} else x


def _status_name(x):
    x = field_value(x)
    return str((x.get("name") if isinstance(x, dict) else x) or "").strip()


def _asked(fields):
    return {f.strip().lower() for f in str(fields or "").split(",") if f.strip()}


def card_completion(rec):
    """What a cached Jira record (data/jira/<KEY>.json) says about completion and ownership, from the newer of the card
    job's issue (`raw`, `fields`, `fetched_at`) and the completions job's block (`completion`). Reads only.
    -> {"status", "assignee", "assignee_read": the assignee was asked for (or present), "resolutiondate",
        "statuscategorychangedate", "date_read": the resolution date was asked for, "at", "source": card|completion}"""
    from . import release
    rec = rec if isinstance(rec, dict) else {}
    iss = unwrap(rec.get("raw"))
    iss = iss if isinstance(iss, dict) else {}
    get, has = release._getter(iss)
    asked = _asked(rec.get("fields"))
    card_at = str(rec.get("fetched_at") or "") if rec.get("raw") else ""
    out = {"status": _status_name(get("status")) or str((rec.get("card") or {}).get("status") or "").strip(),
           "assignee": get("assignee"), "assignee_read": "assignee" in asked or has("assignee"),
           "resolutiondate": field_value(get("resolutiondate")),
           "statuscategorychangedate": field_value(get("statuscategorychangedate")),
           "date_read": "resolutiondate" in asked, "at": card_at, "source": "card"}
    comp = rec.get("completion") if isinstance(rec.get("completion"), dict) else None
    if comp:
        c_at, k_at = common.parse_ts(comp.get("fetched_at")), common.parse_ts(card_at)
        if c_at and (not k_at or c_at >= k_at):  # the newest read wins
            asked_c = _asked(comp.get("fields"))
            out = {"status": _status_name(comp.get("status")) or out["status"], "assignee": comp.get("assignee"),
                   "assignee_read": "assignee" in asked_c, "resolutiondate": field_value(comp.get("resolutiondate")),
                   "statuscategorychangedate": field_value(comp.get("statuscategorychangedate")),
                   "date_read": "resolutiondate" in asked_c, "at": str(comp.get("fetched_at")), "source": "completion"}
    return out


def changelog_history(changes, ids=None):
    """Assignee and status changes per ticket from one jira_batch_get_changelogs result ([{"issue_id", "changelogs":
    [{"created", "items": [{"field", "from_id", "to_id", "to_string", ...}]}]}]), oldest first. Account ids only: no
    display name or email is kept. `ids` maps Jira issue ids to keys (from the search in the same job).
    -> {KEY: {"assignee": [{"at", "from_id", "to_id"}], "status": [{"at", "to"}]}}"""
    out = {}
    for ch in changes if isinstance(changes, list) else []:
        if not isinstance(ch, dict):
            continue
        key = str((ids or {}).get(str(ch.get("issue_id"))) or ch.get("issue_key") or ch.get("key") or "").upper()
        if not key:
            continue
        got = out.setdefault(key, {"assignee": [], "status": []})
        for h in ch.get("changelogs") or []:
            t = _local((h or {}).get("created")) if isinstance(h, dict) else None
            if not t:
                continue
            at = t.isoformat(timespec="seconds")
            for it in h.get("items") or []:
                if not isinstance(it, dict):
                    continue
                field = str(it.get("field") or "").strip().lower()
                if field == "assignee":
                    got["assignee"].append({"at": at, "from_id": str(it.get("from_id") or it.get("from") or "") or None,
                                            "to_id": str(it.get("to_id") or it.get("to") or "") or None})
                elif field == "status":
                    got["status"].append({"at": at, "to": str(it.get("to_string") or it.get("toString") or ""),
                                          "from": str(it.get("from_string") or it.get("fromString") or ""),
                                          "to_id": str(it.get("to_id") or it.get("to") or ""),
                                          "from_id": str(it.get("from_id") or it.get("from") or "")})
    for got in out.values():
        for part in got.values():
            part.sort(key=lambda r: common.parse_ts(r["at"]))
    return out


HISTORY_FIELDS = "assignee,status"  # the completions job's changelog: who it was assigned to, and when it moved
HISTORY_TRIES = 2  # a done ticket's history is asked for at most this many times when the changelog call fails


def jira_completions(keys, cfg, health):
    """One read-only job for up to COMPLETION_BATCH tickets: one jira_search (key in (...)) for their status, assignee
    and resolution dates, then one jira_batch_get_changelogs for the same keys (fields "assignee,status"). Each
    returned issue is merged into data/jira/<KEY>.json as an additive `completion` block (`raw`, `card` and `fields`
    are left as they are), like the evening job's `evening`; with the changelog it carries `assignee_history`
    ([{"at", "from_id", "to_id"}], account ids only) and `status_history` ([{"at", "to"}]). The values are taken from
    the raw results by code. A failed or oversized changelog keeps the search results: the block then says why
    (`changelog_error`) and counts the try (`history_tries`), and a history read before is kept.
    -> {KEY: the updated record} for the issues Jira returned."""
    from . import release
    keys = sorted({str(k).upper() for k in keys if k})[:COMPLETION_BATCH]
    if not keys:
        return {}
    srv = server_name(cfg, "jira")
    jql = "key in (%s)" % ", ".join(keys)
    task = ("Call jira_search exactly once with jql=%s, fields=\"%s\", limit=%d and no other arguments. "
            "Then call jira_batch_get_changelogs exactly once with issue_ids_or_keys=\"%s\" and fields=\"%s\". "
            "Results may be saved to files: that is expected, do not retry or read them. Then return {\"done\": true}." % (
                json.dumps(jql), COMPLETION_FIELDS, min(COMPLETION_BATCH, len(keys) + 1), ",".join(keys),
                HISTORY_FIELDS))
    res = run("jira-completions", {srv: ["jira_search", "jira_batch_get_changelogs"]},
              [mcp_tool(srv, "jira_search"), mcp_tool(srv, "jira_batch_get_changelogs")], _writes(srv, cfg), task,
              DONE_SCHEMA, cfg, health, max_turns=4, timeout=400)
    got = [unwrap(v) for _, v in tool_results(res, "jira_search")]
    if not got or not isinstance(got[0], dict):
        msg = lost_result(res, "jira_search") or \
            "jira_search returned nothing usable: %s" % str(why_empty(res, "jira_search"))[:200]
        job_error(health, "jira-completions", msg)
        raise JobError(msg, skip=True)
    changes = [unwrap(v) for _, v in tool_results(res, "jira_batch_get_changelogs")]
    changes = changes[0] if changes and isinstance(changes[0], list) else None
    ch_error = None
    if changes is None:  # the statuses, assignees and dates are kept; the history says why it is missing
        ch_error = str(why_empty(res, "jira_batch_get_changelogs"))[:300]
        job_error(health, "jira-completions", "jira_batch_get_changelogs: " + ch_error)
    issues = [i for i in got[0].get("issues") or [] if isinstance(i, dict)]
    hist = changelog_history(changes, {str(i.get("id")): str(i.get("key") or "").upper() for i in issues}) \
        if changes is not None else {}
    now, out = common.now_iso(), {}
    for iss in issues:
        key = str(iss.get("key") or "").upper()
        if key not in keys:  # only what was asked for
            continue
        get, _ = release._getter(iss)
        p = common.hp("data", "jira", key + ".json")
        rec = common.read_json(p, {}) or {}
        rec = rec if isinstance(rec, dict) else {}
        rec.setdefault("key", key)
        old = rec.get("completion") if isinstance(rec.get("completion"), dict) else {}
        comp = {"status": _status_name(get("status")), "assignee": get("assignee"),
                "resolutiondate": field_value(get("resolutiondate")),
                "statuscategorychangedate": field_value(get("statuscategorychangedate")),
                "fetched_at": now, "fields": COMPLETION_FIELDS}
        if key in hist:
            comp.update(assignee_history=hist[key]["assignee"], status_history=hist[key]["status"],
                        history_fields=HISTORY_FIELDS, history_at=now)
        elif "assignee_history" in old:  # read before: kept until a new read replaces it
            comp.update({k: old[k] for k in ("assignee_history", "status_history", "history_fields", "history_at")
                         if k in old})
        else:
            comp["history_tries"] = int(old.get("history_tries") or 0) + 1
            comp["changelog_error"] = ch_error or "no changelog returned for this ticket"
        rec["completion"] = comp
        common.write_json(p, rec)
        out[key] = rec
    return out


WORKLOG_LIMIT = 50  # one jira_search page
WORKLOG_KEYS = 40   # tickets whose changelog one read asks for


def _jql_list(values):
    return ", ".join(v if re.fullmatch(r"\d+", v) else json.dumps(v) for v in values)


ACTIVE_FILTER = "assignee = currentUser() AND statusCategory != Done"
ACTIVE_LIMIT = 50  # one jira_search page


def active_assignee(value, binding):
    person = field_value(value)
    return isinstance(person, dict) and (person.get("accountId") or person.get("account_id")) in binding["ids"]


def status_category(value):
    """The category of a raw Jira status in lower case ("done", "in progress", "indeterminate", ...), or ""."""
    status = field_value(value)
    status = status if isinstance(status, dict) else {}
    got = next((status[k] for k in ("statusCategory", "status_category", "category") if status.get(k)), "")
    if isinstance(got, dict):
        got = got.get("key") or got.get("name")
    return str(got or "").strip().lower()


def jira_active(cfg, health, binding):
    """One bounded Jira search for Home (assignment_sync). Every row is checked against the raw answer: your confirmed
    account, a configured project, a status that isn't done. What proves the page to be the whole result is decided as
    for the worklog's read (jiraevidence.read_search). Writes nothing.
    -> {"rows": [{"key", "title", "status"}], "partial": bool, "gone": [keys on the page that aren't yours or are done]}"""
    from . import jiraevidence, release, store
    srv = binding["server"]
    jql = ACTIVE_FILTER
    if binding["projects"]:
        jql += " AND project in (%s)" % ", ".join(binding["projects"])
    jql += " ORDER BY updated DESC, key ASC"
    want = {"jql": jql, "fields": "summary,status,assignee", "limit": ACTIVE_LIMIT}
    task = ('Call jira_search exactly once with jql=%s, fields="%s", limit=%d '
            'and no other arguments. Do not retry. Return {"done": true}.' % (json.dumps(jql), want["fields"], ACTIVE_LIMIT))

    def fail(msg):
        job_error(health, "jira-active", msg)
        return JobError(msg)
    res = run("jira-active", {srv: ["jira_search"]}, [mcp_tool(srv, "jira_search")], _writes(srv, cfg),
              task, DONE_SCHEMA, cfg, health, max_turns=3, keep_stream=False)
    pages, other = _asked_calls(res, srv, "jira_search", want, ("fields",))
    got = jiraevidence.read_search(pages[0], ACTIVE_LIMIT) if pages else None
    if got is None:
        raise fail("Could not verify Jira search")
    found, why, _ = got
    if "provider_error" in why:
        raise fail("Incomplete Jira search")
    partial, rows = bool(why) or other or len(pages) > 1, {}
    for row in found[:ACTIVE_LIMIT]:
        key, get = row["key"], release._getter(row["issue"])[0]
        if not store.TICKET_RX.fullmatch(key) or common.is_placeholder(key):
            continue
        if binding["projects"] and key.split("-")[0] not in binding["projects"]:
            continue
        if not active_assignee(get("assignee"), binding):
            partial = True  # the filter asked for your tickets only
            continue
        name = _status_name(get("status"))
        if name.lower() in binding["done"] or status_category(get("status")) == "done":
            continue
        rows[key] = {"key": key, "title": redact(str(get("summary") or ""))[:240], "status": redact(name)}
    seen = {str(i.get("key") or "").strip().upper() for i in pages[0]["issues"] if isinstance(i, dict)}
    return {"rows": list(rows.values()), "partial": partial,
            "gone": sorted(k for k in seen - set(rows) if store.TICKET_RX.fullmatch(k))}


def worklog_tickets_query(cfg, keys=(), ids=None):
    """(jql, why) of the attribution read: tickets assigned to your confirmed Jira accounts in the configured
    development statuses (names or ids; never a status category) within your profile's Jira projects, OR the given keys
    (the tickets your work touched, so a colleague's ticket is known to be someone else's). None without an account.
    ids: the accounts to ask for, when only some of yours are on the Jira instance read (jiraevidence.scope)."""
    from . import profile, worklogattr
    pol = profile.Policy(cfg)
    ids = sorted(pol.jira_ids()) if ids is None else list(ids)
    s = worklogattr.settings(cfg)
    statuses = s["dev_statuses"] + s["completed_statuses"]
    if not ids:
        return None, "no Jira account is confirmed in your profile"
    if not statuses:
        return None, "no development status is configured"
    mine = "assignee in (%s) AND status in (%s)" % (", ".join(json.dumps(i) for i in ids), _jql_list(statuses))
    projects = [p for p in pol.p["projects"] if re.fullmatch(r"[A-Z][A-Z0-9_]{0,19}", p or "")]
    if projects:
        mine += " AND project in (%s)" % ", ".join(projects)
    keys = [k for k in keys if re.fullmatch(r"[A-Z][A-Z0-9_]{0,19}-\d{1,7}", k) and pol.project_in_scope(k)]
    jql = "(%s)" % mine + (" OR key in (%s)" % ", ".join(keys) if keys else "")
    return jql + " ORDER BY key ASC", ""


def _agent_lock():
    """Who holds the agent lock now (its token), or ""."""
    return common.read_text(common.wl("locks", "agent.lock"))


def _asked_calls(res, srv, tool, want, listed):
    """The results of `tool` on this server for exactly the arguments asked for (jiraevidence.call_matches), and
    whether any other call of it was made (an error, another query, another server)."""
    from . import jiraevidence
    calls = [c for c in res["calls"] if str(c.get("name") or "").endswith("__" + tool)]
    ours = {"calls": [c for c in calls if c["name"] == mcp_tool(srv, tool)]}
    good = [unwrap(v) for inp, v in tool_results(ours, tool) if jiraevidence.call_matches(inp, want, listed)]
    return good, len(calls) > len(good)


def jira_worklog_tickets(cfg, health, keys=(), priority=()):
    """One read-only job for Jira-aware worklog attribution (worklogattr): one jira_search (worklog_tickets_query,
    fields status, assignee and created) and one jira_batch_get_changelogs (fields status and assignee) for at most
    WORKLOG_KEYS tickets: `priority` first, then `keys`, in the order given (jiraevidence.select_keys; a set is
    sorted). Code, not the model, takes the values from the raw results, and only from the calls it asked for.
    jiraevidence decides what they prove and merges them into data/jira/_worklog/tickets.json (its docstring has the
    record); a version-1 record is copied to .worklog/backups/jira-evidence/ first. Account ids only; no names or
    emails are kept.
    An incomplete search is recorded as partial (its rows are kept, `read_at` stays the last complete one). A search
    that can't be used raises JobError with everything kept as it was; so does a result that arrives after your
    accounts, source, projects or statuses changed, or (nothing is written then) after another run took the agent
    lock. -> the record."""
    from . import jiraevidence, profile, worklogattr
    path, pol = worklogattr.tickets_path(), profile.Policy(cfg)
    sc = jiraevidence.scope(cfg)
    if pol.jira_ids() and not sc["ids"]:
        raise JobError("no Jira account confirmed in your profile is on the Jira instance the jobs use", skip=True)
    sel = jiraevidence.select_keys(priority, keys, WORKLOG_KEYS, pol.project_in_scope)
    keys = sel["selected"]
    jql, why = worklog_tickets_query(cfg, keys, sc["ids"])
    if not jql:
        raise JobError(why, skip=True)
    srv = server_name(cfg, "jira")
    task = "Call jira_search exactly once with jql=%s, fields=\"%s\", limit=%d and no other arguments. " % (
        json.dumps(jql), jiraevidence.SEARCH_FIELDS, WORKLOG_LIMIT)
    tools = ["jira_search"]
    if keys:
        task += "Then call jira_batch_get_changelogs exactly once with issue_ids_or_keys=\"%s\" and fields=\"%s\". " % (
            ",".join(keys), HISTORY_FIELDS)
        tools.append("jira_batch_get_changelogs")
    task += "Results may be saved to files: that is expected, do not retry or read them. Then return {\"done\": true}."
    since, lock = common.now(), _agent_lock()
    now = since.isoformat(timespec="seconds")

    def fail(msg):
        if _agent_lock() == lock:
            old = common.read_json(path, {})
            common.write_json(path, dict(old if isinstance(old, dict) else {}, error=str(msg)[:300], failed_at=now,
                                         last_attempt_at=now, selected_keys=keys, coverage=jiraevidence.coverage(
                                             "failed", now, detail=msg, limit=WORKLOG_LIMIT)))
        job_error(health, "jira-worklog-tickets", msg)
        return JobError(str(msg)[:300], skip=True)
    try:
        res = run("jira-worklog-tickets", {srv: tools}, [mcp_tool(srv, t) for t in tools], _writes(srv, cfg), task,
                  DONE_SCHEMA, cfg, health, max_turns=len(tools) + 2, timeout=300)
    except JobError as e:
        fail(e)
        raise
    if _agent_lock() != lock:
        raise fail("another run took over while Jira was read; this result was not saved")
    if jiraevidence.scope(common.load_config())["scope_key"] != sc["scope_key"]:
        raise fail("your Jira accounts, source, projects or statuses changed while Jira was read; this result was not "
                   "used")
    pages, other = _asked_calls(res, srv, "jira_search", {"jql": jql, "fields": jiraevidence.SEARCH_FIELDS,
                                                          "limit": WORKLOG_LIMIT}, ("fields",))
    got = jiraevidence.read_search(pages[0], WORKLOG_LIMIT) if pages else None
    if got is None:
        if not pages and tool_results(res, "jira_search"):
            raise fail("jira_search was not called with the query asked for")
        raise fail(lost_result(res, "jira_search") or "jira_search returned nothing usable: %s" %
                   str(why_empty(res, "jira_search"))[:200])
    rows, reasons, proof = got
    if other:
        reasons.append("provider_error")
    if len(pages) > 1:
        reasons.append("repeated")
    if keys and not pages[0]["issues"]:
        reasons.append("requested_absent")
    cov = jiraevidence.coverage("partial" if reasons else "complete", now, dict.fromkeys(reasons),
                                None if reasons else proof, len(rows), pages[0].get("total"), WORKLOG_LIMIT)
    batches = _asked_calls(res, srv, "jira_batch_get_changelogs", {
        "issue_ids_or_keys": ",".join(keys), "fields": HISTORY_FIELDS}, ("issue_ids_or_keys", "fields"))[0] if keys else []
    changes = batches[0] if batches and all(b == batches[0] for b in batches) else None
    hists = jiraevidence.read_histories(changes, keys, {r["id"]: r["key"] for r in rows if r["id"]}, common.now())
    old = common.read_json(path, {})
    old = old if isinstance(old, dict) else {}
    s = worklogattr.settings(cfg)
    rec = jiraevidence.merge(old, rows, cov, hists, sel, since, common.now(), sc, cfg)
    rec.update(binding=pol.jira_binding(), jql=jql, error=None,
               statuses={"dev": s["dev_statuses"], "completed": s["completed_statuses"]},
               reads=dict(old["reads"]) if isinstance(old.get("reads"), dict) else {})
    if reasons:
        rec["error"] = "the search was incomplete (%d tickets%s): %s" % (
            len(rows), " of %d" % cov["total"] if cov["total"] else "", cov["detail"])
        more = {"continuation", "not_last", "capped", "total_mismatch"} & set(reasons)
        job_error(health, "jira-worklog-tickets", rec["error"] + (": narrow the statuses or projects" if more else ""))
    if keys and not rec["histories"]["verified"]:
        rec["changelog_error"] = str(why_empty(res, "jira_batch_get_changelogs"))[:300] if changes is None else \
            "no usable changelog for the %d tickets asked for (%s)" % (len(keys), ", ".join(
                sorted({h["state"] for h in hists.values()})))
        job_error(health, "jira-worklog-tickets", "jira_batch_get_changelogs: " + rec["changelog_error"])
    day = common.workday(common.now(), cfg)
    rec["reads"] = {d: n for d, n in rec["reads"].items() if d >= day} if day else {}
    rec["reads"][day] = int(rec["reads"].get(day) or 0) + 1
    jiraevidence.backup(path, old)
    common.write_json(path, rec)
    return rec


def _user_of(x):
    """The user record of one jira_get_user_profile result ({"success", "user": {...}} or the user itself), or {}."""
    u = unwrap(x)
    u = u if isinstance(u, dict) else {}
    return u.get("user") if isinstance(u.get("user"), dict) else u


def jira_user(email, cfg, health):
    """One read-only job for the profile's identity suggestions: jira_get_user_profile for your primary email and, when
    that finds no account, once more with user_identifier="me" (the account the Jira server is signed in as, Jira's
    /myself). Returns the unwrapped result with an account ({"success", "user": {...}}), plus "_identifier": "email"
    or "me" (which lookup found it), or {}; it is only ever a suggestion to confirm."""
    srv = server_name(cfg, "jira")
    task = ("Call jira_get_user_profile with user_identifier=%s and no other arguments. If that result has no "
            "account_id (an error, or no user), call jira_get_user_profile exactly once more with "
            "user_identifier=\"me\". Make no other calls. Then return {\"done\": true}." % json.dumps(email))
    res = run("jira-user", {srv: ["jira_get_user_profile"]}, [mcp_tool(srv, "jira_get_user_profile")], _writes(srv, cfg),
              task, DONE_SCHEMA, cfg, health, max_turns=4)
    raw = tool_results(res, "jira_get_user_profile")
    for inp, val in raw:
        u = _user_of(val)
        if str(u.get("account_id") or u.get("accountId") or "").strip():
            got = unwrap(val)
            got = dict(got) if isinstance(got, dict) else {"user": u}
            who = str((inp or {}).get("user_identifier") or "").strip().lower() if isinstance(inp, dict) else ""
            got["_identifier"] = "me" if who == "me" else "email"
            return got
    if not raw:
        err = lost_result(res, "jira_get_user_profile") or next(
            (c["result"] for c in res["calls"] if c.get("is_error")), None)
        if err:
            raise JobError("jira_get_user_profile: %s" % str(err)[:200])
    return {}


def jira_versions(project, cfg, health):
    """Release tracking: one read-only job, jira_get_project_versions for one project. The versions (id, name,
    release date, released / archived) are taken from the raw result by code and merged into
    data/jira/_versions/<PROJECT>.json (a renamed version keeps its id and its old name). -> the catalog."""
    from . import release
    srv = server_name(cfg, "jira")
    task = ("Call jira_get_project_versions exactly once with project_key=%s. Results may be saved to files: that is "
            "expected, do not retry or read them. Then return {\"done\": true}." % json.dumps(project))
    res = run("jira-versions-" + project, {srv: ["jira_get_project_versions"]}, [mcp_tool(srv, "jira_get_project_versions")],
              _writes(srv, cfg), task, DONE_SCHEMA, cfg, health, max_turns=3)
    got = [unwrap(v) for _, v in tool_results(res, "jira_get_project_versions")]
    lst = got[0] if got else None
    if isinstance(lst, dict):
        lst = lst.get("versions") or lst.get("values") or lst.get("result")
    path = release.versions_path(project)
    old = common.read_json(path, {}) or {}
    if not isinstance(lst, list):
        err = why_empty(res, "jira_get_project_versions")
        old.update(project=project, error=str(err)[:300], failed_at=common.now_iso())
        common.write_json(path, old)
        raise JobError("jira_get_project_versions returned nothing usable: %s" % str(err)[:200], skip=True)
    rec = release.merge_catalog(old, release.parse_versions(lst, project), common.now_iso())
    rec["project"] = project
    common.write_json(path, rec)
    return rec


def jira_release_scope(cfg, health):
    """Release tracking: the scope search (release.scope_query: releases.jira.scope_jql narrowed to your confirmed Jira
    accounts and Jira projects), read a page at a time: at most releases.jira.scope_max_pages pages of scope_limit
    rows in one read-only job (one model call, within the daily MCP budget), resuming where an unfinished pass
    stopped. Pages are checked and every row rechecked by release.merge_scope before anything is kept in
    data/jira/_releases/scope.json; a partial pass or a failed page never replaces what was known. -> that record."""
    from . import release
    j = release.settings(cfg)["jira"]
    path = release.scope_path()
    old = common.read_json(path, {}) or {}
    jql, why = release.scope_query(cfg)
    if not jql:
        release.save_scope(None, None, cfg, common.now_iso(), error=why)
        raise JobError(why, skip=True)
    srv = server_name(cfg, "jira")
    size = max(1, min(100, int(j.get("scope_limit") or 50)))
    pages = max(1, min(20, int(j.get("scope_max_pages") or 4)))
    from . import profile
    cyc = release.scope_cycle(old, jql, profile.Policy(cfg).jira_binding(), common.now())
    start, tok = int(cyc.get("next") or 0), cyc.get("token")
    first = ("start_at=%d" % start) if not tok else ("page_token=%s" % json.dumps(tok))
    task = ("Call jira_search with jql=%s, fields=%s, limit=%d and %s, and no other arguments. If that page's result "
            "says more issues follow (start_at plus the issues returned is below total, or it gives a nextPageToken and "
            "isLast is not true), call jira_search again with the same jql, fields and limit and the next start_at (or "
            "page_token=<nextPageToken>), at most %d calls in all. Results may be saved to files: that is expected, do "
            "not read them. Then return {\"done\": true}." % (json.dumps(jql), json.dumps(release.scope_fields(cfg)),
                                                              size, first, pages))
    try:
        res = run("jira-release-scope", {srv: ["jira_search"]}, [mcp_tool(srv, "jira_search")], _writes(srv, cfg), task,
                  DONE_SCHEMA, cfg, health, max_turns=pages + 2, timeout=400)
    except JobError as e:  # timeout, signed out, budget: recorded, the last good rows kept
        release.save_scope(None, jql, cfg, common.now_iso(), error=str(e))
        raise
    got = [(inp if isinstance(inp, dict) else {}, unwrap(v)) for inp, v in tool_results(res, "jira_search")][:pages]
    errs = [c["result"] for c in res["calls"] if c.get("is_error") and str(c.get("name") or "").endswith("__jira_search")]
    if not got:
        err = lost_result(res, "jira_search") or (errs[0] if errs else None) or res.get("result") or "no result"
        release.save_scope(None, jql, cfg, common.now_iso(), error=err)
        raise JobError("jira_search returned nothing usable: %s" % str(err)[:200], skip=True)
    if errs and len(got) < pages:  # a later page failed (permissions, a timeout): it counts as a failed page
        got.append(({}, {"error": str(errs[-1])[:200]}))
    rec = release.merge_scope(old, got, cfg, common.now_iso(), jql, size, cycle=cyc)
    common.write_json(path, rec)
    if rec.get("error"):
        raise JobError("jira_search: %s" % rec["error"][:200], skip=True)
    return rec


def jira_evening(day, tickets, cfg, health):
    """One read-only job at 20:00 for the day's tickets: jira_search (comments, worklogs, status) + changelogs.
    The model only makes the two calls; the facts are extracted here from the raw results (Claude Code moves large
    results to files, which parse_stream reads), so long comment texts never pass through the model."""
    srv = server_name(cfg, "jira")
    keys = sorted(tickets)
    jql = "key in (%s)" % ", ".join(keys)
    # Changelogs of the status field only: the evening needs status moves, and every field's history made the result
    # too large to pass inline.
    task = ("Call jira_search exactly once with jql=%s, fields=\"status,comment,worklog\", limit=%d and no other arguments. "
            "Then call jira_batch_get_changelogs exactly once with issue_ids_or_keys=\"%s\" and fields=\"status\". "
            "Results may be saved to files: that is expected, do not retry or read them. Then return {\"done\": true}." % (
                json.dumps(jql), min(50, len(keys) + 1), ",".join(keys)))
    res = run("jira-evening", {srv: ["jira_search", "jira_batch_get_changelogs"]},
              [mcp_tool(srv, "jira_search"), mcp_tool(srv, "jira_batch_get_changelogs")], _writes(srv, cfg), task,
              DONE_SCHEMA, cfg, health, day=day, max_turns=4, timeout=400)
    search = [unwrap(v) for _, v in tool_results(res, "jira_search")]
    changes = [unwrap(v) for _, v in tool_results(res, "jira_batch_get_changelogs")]
    if not search or not isinstance(search[0], dict):
        msg = lost_result(res, "jira_search") or \
            "jira_search returned nothing usable: %s" % str(why_empty(res, "jira_search"))[:200]
        job_error(health, "jira-evening", msg)
        raise JobError(msg, skip=True)
    facts = evening_facts(day, search[0], changes[0] if changes else None, cfg)
    rec = {"day": day, "fetched_at": common.now_iso(), "jql": jql, "facts": facts,
           "raw": search[0], "changelogs": changes[0] if changes else None}
    if not changes:  # comments and worklogs are kept; this day's status history is missing, and says why
        rec["changelogs_error"] = str(why_empty(res, "jira_batch_get_changelogs"))[:300]
        job_error(health, "jira-evening", "jira_batch_get_changelogs: " + rec["changelogs_error"])
    common.write_json(common.hp("data", "jira", "_evening", day + ".json"), rec)
    for iss in search[0].get("issues") or []:  # keep the per-ticket copy current too
        p = common.hp("data", "jira", iss.get("key", "_") + ".json")
        rec = common.read_json(p, {}) or {}
        rec.update(key=iss.get("key"), evening=iss, evening_at=common.now_iso())
        common.write_json(p, rec)
    return facts


def _me(cfg):
    """The ownership policy (profile.Policy): your confirmed Jira account and commit emails."""
    from . import profile
    return profile.Policy(cfg)


def _mine(author, pol):
    return pol.person_mine(author) is True


def _local(ts):
    t = common.parse_ts(ts) if isinstance(ts, str) else None
    if t is None and isinstance(ts, str):
        try:
            t = _dt.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%f%z")
        except ValueError:
            return None
    return t.astimezone() if t else None


def evening_facts(day, search, changes, cfg):
    start, end = common.day_bounds(day, cfg)
    pol = _me(cfg)
    ids = {}
    # status_history: every status change in the changelogs, whatever day it fell on (times kept exactly). Personal
    # progress reads it across neighbouring evening files, so a completion near midnight in another time zone than
    # this machine's is counted on the right profile day, once.
    out = {"comments": [], "worklogs": [], "status_changes": [], "status_history": []}
    for iss in search.get("issues") or []:
        key = iss.get("key")
        ids[str(iss.get("id"))] = key
        for c in iss.get("comments") or (iss.get("comment") or {}).get("comments") or []:
            t = _local(c.get("created"))
            if t and start <= t < end and _mine(c.get("author"), pol):
                body = " ".join(str(c.get("body") or "").split())
                out["comments"].append({"ticket": key, "time": t.isoformat(timespec="seconds"), "text": body[:300]})
        for w in (iss.get("worklog") or {}).get("worklogs") or []:
            t = _local(w.get("started"))
            if t and start <= t < end and _mine(w.get("author"), pol):
                out["worklogs"].append({"ticket": key, "started": t.isoformat(timespec="seconds"),
                                        "minutes": int(round(int(w.get("timeSpentSeconds") or 0) / 60))})
    for ch in changes or []:
        key = ids.get(str(ch.get("issue_id"))) or ch.get("issue_key") or ch.get("key")
        for h in ch.get("changelogs") or []:
            t = _local(h.get("created"))
            if t:
                for it in h.get("items") or []:
                    if it.get("field") == "status":
                        out["status_history"].append({"ticket": key, "time": t.isoformat(timespec="seconds"),
                                                      "from": it.get("from_string"), "to": it.get("to_string"),
                                                      "mine": _mine(h.get("author"), pol)})
            if not (t and start <= t < end):
                continue
            for it in h.get("items") or []:
                if it.get("field") == "status":
                    out["status_changes"].append({"ticket": key, "time": t.isoformat(timespec="seconds"),
                                                  "from": it.get("from_string"), "to": it.get("to_string"),
                                                  "mine": _mine(h.get("author"), pol)})
    return out


def _writes(srv, cfg=None):
    a = (allow_default(cfg)["servers"].get(srv) or {}).get("write") or []
    allow = common.read_json(os.path.join(mcp_dir(), "allow.json"), None)
    if allow:
        a = ((allow.get("servers") or {}).get(srv) or {}).get("write") or a
    return [mcp_tool(srv, t) for t in a]


# --------------------------------------------------------------------------- database MCP jobs

def database_conn(cfg, env="qa", table=None):
    """Connection for a table: by its schema (mcp.database.schema_map), else the env's default connection."""
    db = (cfg.get("mcp") or {}).get("database") or {}
    if table and "." in table:
        parts = table.lower().split(".")
        for sch in parts[:-1][::-1]:
            c = (db.get("schema_map") or {}).get(sch)
            if c and (not env or c.startswith(env)):
                return c
        if db.get("schema_map"):
            return ""  # a schema we can't place: never guess a connection
    return ((db.get("connections")) or {}).get(env) or ""


def _db(srv, *tools):
    return [mcp_tool(srv, t) for t in tools]


def _db_server(cfg):
    srv = server_name(cfg, "database")
    if not srv:
        raise JobError("no database MCP server configured (mcp.database.server)", skip=True)
    return srv


# Catalog statements of the schema-card job. Every one is a single catalog SELECT of <= 20 rows with an ORDER BY, so
# the same database gives the same rows; the write-verb patterns sit inside string literals, where the query guard's
# keyword check doesn't look. {schema} / {table} / {names} are filled only with [A-Za-z0-9_] identifiers (_ident).
_PG_VERBS = "(insert[[:space:]]+into|update|delete[[:space:]]+from|merge[[:space:]]+into)[[:space:]]+(only[[:space:]]+)?"
CATALOG_SQL = {
    "postgres": {
        "triggers": ("SELECT c.relname AS table_name, t.tgname AS trigger_name, pg_get_triggerdef(t.oid) AS trigger_def, "
                     "p.prosrc AS function_src FROM pg_trigger t JOIN pg_class c ON t.tgrelid = c.oid "
                     "JOIN pg_namespace n ON c.relnamespace = n.oid JOIN pg_proc p ON p.oid = t.tgfoid "
                     "WHERE NOT t.tgisinternal AND n.nspname = '{schema}' AND c.relname IN ({names}) "
                     "ORDER BY c.relname, t.tgname LIMIT 20"),
        # a write verb on the schema-qualified name anywhere, or on the bare name in a routine of the same schema
        "writers": ("SELECT n.nspname AS schema_name, p.proname AS name, CASE p.prokind WHEN 'p' THEN 'procedure' "
                    "ELSE 'function' END AS kind, p.prosrc AS src FROM pg_proc p JOIN pg_namespace n "
                    "ON p.pronamespace = n.oid WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') "
                    "AND (p.prosrc ~* '" + _PG_VERBS + "\"?{schema}\"?[.]\"?{table}\"?([^a-z0-9_]|$)' "
                    "OR (n.nspname = '{schema}' AND p.prosrc ~* '" + _PG_VERBS + "\"?{table}\"?([^a-z0-9_.]|$)')) "
                    "ORDER BY n.nspname, p.proname LIMIT 20"),
    },
    "mssql": {
        "triggers": ("SELECT TOP 20 OBJECT_NAME(t.parent_id) AS table_name, t.name AS trigger_name, m.definition AS trigger_def, "
                     "m.definition AS function_src FROM sys.triggers t JOIN sys.sql_modules m ON m.object_id = t.object_id "
                     "WHERE OBJECT_SCHEMA_NAME(t.parent_id) = '{schema}' AND OBJECT_NAME(t.parent_id) IN ({names}) "
                     "ORDER BY OBJECT_NAME(t.parent_id), t.name"),
        "writers": ("SELECT TOP 20 OBJECT_SCHEMA_NAME(o.object_id) AS schema_name, o.name AS name, o.type_desc AS kind, "
                    "m.definition AS src FROM sys.sql_expression_dependencies d "
                    "JOIN sys.sql_modules m ON m.object_id = d.referencing_id JOIN sys.objects o ON o.object_id = m.object_id "
                    "WHERE o.type IN ('P', 'FN', 'TF', 'IF', 'TR') AND (d.referenced_id = OBJECT_ID('{schema}.{table}') "
                    "OR (d.referenced_schema_name = '{schema}' AND d.referenced_entity_name = '{table}')) "
                    "AND (m.definition LIKE '%UPDATE%' OR m.definition LIKE '%INSERT%' OR m.definition LIKE '%DELETE%' "
                    "OR m.definition LIKE '%MERGE%') ORDER BY OBJECT_SCHEMA_NAME(o.object_id), o.name"),
    },
}


def _ident(x):
    return re.sub(r"[^A-Za-z0-9_]", "", str(x or ""))


def triggers_sql(ctype, schema, names):
    """The triggers of `names` (bare table names) in one schema, with their function source; None for other types."""
    sqlset = CATALOG_SQL.get(ctype)
    if not sqlset:
        return None
    return sqlset["triggers"].format(schema=_ident(schema), names=", ".join("'%s'" % _ident(n) for n in names))


def writers_sql(ctype, schema, table):
    """Routines that may write schema.table (one table per query); None for other types. The final say is
    _write_ops on each returned source: a routine that only reads the table goes under `references`."""
    sqlset = CATALOG_SQL.get(ctype)
    if not sqlset:
        return None
    return sqlset["writers"].format(schema=_ident(schema), table=_ident(table))


SCHEMA_DONE = {"type": "object", "properties": {"done": {"type": "boolean"}}, "required": ["done"], "additionalProperties": False}


def conn_type(cfg, conn):
    t = ((((cfg.get("mcp") or {}).get("database") or {}).get("types")) or {}).get(conn)
    if t:
        return t
    return "mssql" if "mssql" in conn else ("mongodb" if "mongo" in conn else ("elasticsearch" if "-es" in conn else "postgres"))


def rows(result):
    """Query-tool result of the database MCP (JSON rows, or a text line such as 'N row(s) in Xms' followed by a JSON
    array) -> list of dicts."""
    r = unwrap(result)
    if isinstance(r, list):
        return [x for x in r if isinstance(x, dict)]
    if isinstance(r, str):
        i = r.find("[")
        if i >= 0:
            try:
                v = json.loads(r[i:])
                return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []
            except ValueError:
                return []
    return []


_TARGET = r"((?:[\w\"\[\]]+\.){0,2})[\"\[]?%s[\"\]]?(?![\w.])"  # [db.][schema.]name, quoted or bracketed


def _hits(src, table, proc_schema, verb):
    """Matches of `verb` + a target naming `table` (schema.table): qualified with its schema, or bare inside a routine
    of the same schema (proc_schema None: a trigger function on the table, so a bare name counts)."""
    parts = table.lower().split(".")
    name, schema = parts[-1], (parts[-2] if len(parts) > 1 else "")
    out = []
    for m in re.finditer(r"(?is)%s\s+(?:only\s+)?%s" % (verb, _TARGET % re.escape(name)), src or ""):
        qual = [q.strip("\"[]").lower() for q in m.group(1).split(".") if q]
        if qual:
            if schema and qual[-1] != schema:
                continue
        elif schema and proc_schema is not None and str(proc_schema).lower() != schema:
            continue
        out.append(m)
    return out


_VERBS = (("insert", r"\binsert\s+into"), ("update", r"\bupdate"), ("delete", r"\bdelete(?:\s+from)?"),
          ("merge", r"\bmerge(?:\s+into)?"))


def _write_ops(src, table, proc_schema=None):
    """Which writes (insert, update, delete, merge) a routine's source makes on `table`; [] = it only reads it."""
    return [op for op, verb in _VERBS if _hits(src, table, proc_schema, verb)]


def _writes_of(src, table, proc_schema=None):
    """Columns a proc/function/trigger body writes on `table`: UPDATE ... SET a = .., INSERT INTO t (a, b), NEW.a :=."""
    if not src:
        return []
    out = []
    for m in _hits(src, table, proc_schema, r"\bupdate"):
        sm = re.match(r"(?is)\s+(?:as\s+\w+\s+)?set\s+(.*?)(?:\bwhere\b|\bfrom\b|;|\breturning\b|$)", src[m.end():])
        if sm:
            out += [c for c in re.findall(r"(?:^|,)\s*(?:\w+\.)?[\"\[]?(\w+)[\"\]]?\s*=(?!=)", sm.group(1))]
    for m in _hits(src, table, proc_schema, r"\binsert\s+into"):
        im = re.match(r"\s*\(([^)]*)\)", src[m.end():])
        if im:
            out += [c.strip(" \"[]\n\t") for c in im.group(1).split(",")]
    out += re.findall(r"(?i)\bNEW\.(\w+)\s*:=", src)
    seen = []
    for c in out:
        if c and c not in seen:
            seen.append(c)
    return seen


def _query_rows(call):
    """Rows of one query call, or None when the answer is unknown (an error, no result, text that isn't rows)."""
    if not call or call.get("is_error") or call.get("result") is None:
        return None
    r = unwrap(call["result"])
    if isinstance(r, list):
        return [x for x in r if isinstance(x, dict)]
    if isinstance(r, str):
        i = r.find("[")
        if i >= 0:
            try:
                v = json.loads(r[i:])
            except ValueError:
                return None
            return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else None
        if re.match(r"(?i)\s*(?:0 rows?\b|0 row\(s\)|no rows)", r):
            return []
    return None


def _merge_named(old, new, now):
    """Upsert by name: returned entries get last_seen (first_seen kept); known ones not returned stay, marked
    missing_since (never dropped). Sorted by name, so the same rows give the same list."""
    by = {e.get("name"): dict(e) for e in old or [] if isinstance(e, dict) and e.get("name")}
    for e in new:
        prev = by.get(e["name"]) or {}
        by[e["name"]] = dict(e, first_seen=prev.get("first_seen") or now, last_seen=now)
    seen = {e["name"] for e in new}
    for n, e in by.items():
        if n not in seen and not e.get("missing_since"):
            e["missing_since"] = now
    return [by[n] for n in sorted(by)]


def schema_cards(tables, cfg, health, env="qa", focus_columns=None):
    """Batch (<= 10 tables, one connection) schema cards in ONE model turn: describe_table for each table, one
    triggers query per schema and one writers query per table (all written here, matched back by their exact SQL).
    The card is built in Python from the raw rows -> data/db-schema/<connection>/<schema>.<table>.json and merged into
    the existing one: a source whose call failed, is missing or was changed keeps its old data and fetched_at
    (rec["sources"]); a known writer missing from a good run is kept with missing_since."""
    srv = _db_server(cfg)
    q_tool, d_tool = db_tool(cfg, "query"), db_tool(cfg, "describe_table")
    tables = list(tables)[:10]
    conn = database_conn(cfg, env, tables[0] if tables else None)
    if not conn:
        raise JobError("no database MCP %s connection configured" % env, skip=True)
    tables = [t for t in tables if database_conn(cfg, env, t) == conn]
    ctype = conn_type(cfg, conn)
    default_schema = "dbo" if ctype == "mssql" else "public"
    by_schema = {}
    for t in tables:
        parts = t.split(".")
        by_schema.setdefault(parts[-2] if len(parts) > 1 else "", []).append(parts[-1])
    calls, built = [], {}  # built: exact SQL -> ("triggers", schema) | ("writers", table)
    for sch, names in by_schema.items():
        for n in names:
            calls.append("%s connectionId=%s%s table=%s" % (d_tool, conn, " schema=%s" % sch if sch else "", n))

    def query(sql, what):
        built[sql] = what
        calls.append("%s connectionId=%s limit=20 sql=%s" % (q_tool, conn, json.dumps(sql)))
    if ctype in CATALOG_SQL:
        for sch, names in by_schema.items():
            query(triggers_sql(ctype, sch or default_schema, names), ("triggers", sch))
        for t in tables:
            parts = t.split(".")
            query(writers_sql(ctype, parts[-2] if len(parts) > 1 else default_schema, parts[-1]), ("writers", t))
    task = ("Make ALL of these tool calls in a single turn (parallel), with exactly these arguments, then return "
            "{\"done\": true}. Do not make any other call, do not retry, do not read saved outputs.\n" +
            "\n".join("%d. %s" % (i + 1, c) for i, c in enumerate(calls)))
    res = run("database-schema", {srv: [d_tool, q_tool]}, _db(srv, d_tool, q_tool),
              _writes(srv, cfg), task, SCHEMA_DONE, cfg, health, max_turns=3, timeout=600)
    desc = {}
    for inp, val in tool_results(res, d_tool):
        desc[str(inp.get("table") or "").lower()] = unwrap(val)
    got = {}  # ("triggers", schema) | ("writers", table) -> rows, or None when unknown
    for c in res["calls"]:
        if not c["name"].endswith("__" + q_tool):
            continue
        what = built.get(str((c.get("input") or {}).get("sql") or "").strip())  # a changed statement is unknown
        if what and got.get(what) is None:
            got[what] = _query_rows(c)
    now = common.now_iso()
    unsupported = "" if ctype in CATALOG_SQL else "not supported for %s" % ctype
    saved = []
    for t in tables:
        parts = t.split(".")
        name, sch = parts[-1], (parts[-2] if len(parts) > 1 else "")
        p = card_path(conn, t)
        old = common.read_json(p, {}) or {}
        rec = card_record(t, conn, env, ctype, old, desc[name.lower()] if name.lower() in desc else NO_RESULT,
                          got.get(("triggers", sch)), got.get(("writers", t)), now, unsupported, default_schema)
        save_card(p, rec)
        saved.append(p)
    return saved, res


NO_RESULT = object()  # card_record: the describe call gave no answer (distinct from an answer that is None)


def card_path(conn, table):
    return common.hp("data", "db-schema", _safe(conn), _safe(table) + ".json")


def save_card(p, rec):
    common.write_json(p, json.loads(redact(json.dumps(rec, ensure_ascii=False), mode="secrets")))


def card_record(t, conn, env, ctype, old, describe, trows, wrows, now, unsupported="", default_schema=None,
                mark_hidden=False):
    """One table's schema card from this run's raw results merged into the card it had (`old`): `describe` is the
    describe result or NO_RESULT, `trows` / `wrows` the triggers / writers rows or None when that call gave no
    answer. A source without an answer keeps its old data and fetched_at with an error; a known writer missing from
    a good run is kept with missing_since. `mark_hidden`: a routine row without source text is a reference with
    definition "unavailable" (the account can't read its definition)."""
    parts = t.split(".")
    name, sch = parts[-1], (parts[-2] if len(parts) > 1 else "")
    if default_schema is None:
        default_schema = "dbo" if ctype == "mssql" else "public"
    target = t if sch else "%s.%s" % (default_schema, name)
    ocard = old.get("card") or {}
    sources = {k: dict(v) for k, v in (old.get("sources") or {}).items() if isinstance(v, dict)}

    def kept(source, why):
        sources.setdefault(source, {"fetched_at": old.get("fetched_at") or ""})["error"] = why
    rec = {"table": t, "connection": conn, "env": env, "type": ctype, "fetched_at": now}
    if describe is not NO_RESULT:
        rec["describe"], found = describe, True
        sources["describe"] = {"fetched_at": now, "error": ""}
    else:
        rec["describe"], found = old.get("describe"), bool(ocard.get("found"))
        kept("describe", "no describe result")
    if trows is not None:
        tg = []
        for r in trows:
            if str(r.get("table_name") or "").lower() != name.lower():
                continue
            m = re.search(r"(?i)\b(BEFORE|AFTER|INSTEAD OF)\s+(.+?)\s+ON\b", str(r.get("trigger_def") or ""))
            tg.append({"name": r.get("trigger_name"), "event": (m.group(1) + " " + m.group(2)) if m else "",
                       "sets_columns": _writes_of(r.get("function_src"), t) or
                       sorted(set(re.findall(r"(?i)\bNEW\.(\w+)\s*:=", str(r.get("function_src") or ""))))})
        sources["triggers"] = {"fetched_at": now, "rows": len(tg), "error": ""}
    else:
        tg = ocard.get("triggers") or []
        kept("triggers", unsupported or "no triggers result")
    if wrows is not None:
        wr, refs = [], []
        for r in wrows:
            src = str(r.get("src") or "")
            e = {"name": "%s.%s" % (r.get("schema_name"), r.get("name")), "kind": str(r.get("kind") or "").lower()}
            ops = _write_ops(src, target, r.get("schema_name"))
            if ops:
                wr.append(dict(e, ops=ops, writes=_writes_of(src, target, r.get("schema_name")), reads=[]))
            elif mark_hidden and not src:
                refs.append(dict(e, definition="unavailable"))  # named, but its source can't be read
            else:
                refs.append(e)  # names the table but doesn't write it
        writers = _merge_named(ocard.get("writers"), wr, now)
        references = _merge_named(ocard.get("references"), refs, now)
        sources["writers"] = {"fetched_at": now, "rows": len(wrows), "truncated": len(wrows) >= 20, "error": ""}
    else:
        writers, references = ocard.get("writers") or [], ocard.get("references") or []
        kept("writers", unsupported or "no writers result")
    rec["sources"] = sources
    rec["card"] = {"table": t, "found": found, "triggers": tg, "writers": writers, "references": references}
    return rec


def migrate_schema_writers(dry_run, notes, backup):
    """kb5-db-schema-writers: schema cards listed every routine whose source named the table as a writer. Entries
    with no write move to `references`, and each card gets `sources` from its fetched_at. Backs up data/db-schema."""
    root = common.hp("data", "db-schema")
    todo = []
    for dp, _, fns in os.walk(root) if os.path.isdir(root) else []:
        for fn in sorted(fns):
            if not fn.endswith(".json") or fn.startswith("_"):
                continue
            p = os.path.join(dp, fn)
            rec = common.read_json(p, None)
            if not isinstance(rec, dict) or not isinstance(rec.get("card"), dict):
                continue
            card = rec["card"]
            moved = [w for w in card.get("writers") or [] if isinstance(w, dict) and not w.get("writes") and not w.get("ops")]
            if not moved and isinstance(rec.get("sources"), dict) and "references" in card:
                continue
            todo.append((p, rec, moved))
    if not todo:
        return
    backup([root])
    for p, rec, moved in todo:
        card = rec["card"]
        at = rec.get("fetched_at") or ""
        if moved:
            card["writers"] = [w for w in card.get("writers") or [] if w not in moved]
            card["references"] = sorted((card.get("references") or []) +
                                        [{"name": w.get("name"), "kind": w.get("kind") or ""} for w in moved],
                                        key=lambda e: str(e.get("name")))
            notes.append("%s: %d routine(s) that only name the table moved to references" % (rec.get("table"), len(moved)))
        card.setdefault("references", [])
        if not isinstance(rec.get("sources"), dict):
            rec["sources"] = {k: {"fetched_at": at} for k in ("describe", "triggers", "writers")}
        if not dry_run:
            common.write_json(p, rec)
    notes.append("%d schema card(s) updated" % len(todo))


TRACE_SCHEMA = {"type": "object", "properties": {
    "steps": {"type": "array", "items": {"type": "object", "properties": {
        "table": {"type": "string"}, "key": {"type": "string", "description": "column = value used to find the row(s)"},
        "values": {"type": "string", "description": "the relevant columns and their actual values, short"},
        "note": {"type": "string"}}, "required": ["table", "key", "values", "note"], "additionalProperties": False}},
    "changes": {"type": "array", "items": {"type": "object", "properties": {
        "table": {"type": "string"}, "column": {"type": "string"}, "before": {"type": "string"}, "after": {"type": "string"}},
        "required": ["table", "column", "before", "after"], "additionalProperties": False}},
    "summary": {"type": "string"}}, "required": ["steps", "changes", "summary"], "additionalProperties": False}


def _card(cfg, table, env="qa"):
    conn = database_conn(cfg, env, table)
    return common.read_json(common.hp("data", "db-schema", _safe(conn), _safe(table) + ".json"), {}) or {}


def _cols(card):
    d = card.get("describe")
    return [c for c in d if isinstance(c, dict) and c.get("name")] if isinstance(d, list) else []


TRACE_GUESS = ("start table guessed from the key's name (a guess, never a mapping; basis inferred): check it before "
               "relying on the example")
_TRACE_BAD = re.compile(r"['\\\x00-\x1f\x7f]")


def _trace_literal(value, column):
    """The legacy example's literal: a number only when the card declares the column an integer type and the value
    is written as a whole number; any other value is quoted as written. A value with a quote, a backslash or a control
    character is declined by the caller (never stripped)."""
    from . import dbconnector
    kls, _ = dbconnector.column_class((column or {}).get("dataType") or (column or {}).get("data_type") or "")
    return value if kls == "integer" and re.fullmatch(r"-?(?:0|[1-9]\d{0,17})", value) else "'%s'" % value


def trace_plan(start_ids, flow_tables, cfg, env="qa", report=None):
    """-> (start_table, start_value, [(table, connectionId, sql)]). Keys come from the schema cards: the start table by
    its id, tables with a foreign key to it, and its audit table. Only needed columns, newest first, <= 20 rows.
    An id key names its entity (orderId -> orders); mcp.database.entity_prefixes lists system prefixes to strip
    first (e.g. "legacy" for legacyOrderId). That start table is a name-similarity guess (TRACE_GUESS), never a
    mapping. A value containing a quote, backslash or control character is declined and reported in `report` (a
    list), never stripped; a numeric-looking value is a number only for a column the card declares integer."""
    vals = [kv.split("=", 1) for kv in start_ids if "=" in kv]
    tables = sorted(flow_tables)
    start = None
    prefixes = [p for p in (((cfg.get("mcp") or {}).get("database") or {}).get("entity_prefixes") or []) if p]
    ent_rx = (r"(?i)^(%s)|id$" % "|".join(re.escape(p) for p in prefixes)) if prefixes else r"(?i)id$"
    for k, v in vals:
        if _TRACE_BAD.search(v):
            if report is not None:
                report.append("the value of %s contains a quote, backslash or control character: declined (never "
                              "stripped)" % k[:40])
            continue
        ent = re.sub(ent_rx, "", k).lower()
        for t in tables:
            name = t.split(".")[-1].lower()
            if ent and name.rstrip("s") == ent.rstrip("s") and any(c["name"] == "id" for c in _cols(_card(cfg, t, env))):
                start = (t, v)
                break
        if start:
            break
    if not start:
        return None, None, []
    st, sv = start
    sname = st.split(".")[-1].lower()
    plan = []
    for t in tables:
        card = _card(cfg, t, env)
        cols = _cols(card)
        if not cols:
            continue
        names = [c["name"] for c in cols]
        key = None
        if t == st:
            key = "id"
        else:
            for c in cols:
                ref = str(c.get("references") or "").lower()
                if ref.endswith("%s.id" % sname):
                    key = c["name"]
                    break
            if not key and t.split(".")[-1].lower().startswith(sname) and "id" in names:
                key = "id"  # audit / history copy of the start table
        if not key:
            continue
        tiers = [lambda n: n in (flow_tables.get(t) or []),
                 lambda n: re.search(r"(?i)lock|status|attempt|reason|result|event|role|active", n) and not n.endswith("_mod"),
                 lambda n: n in ("rev", "revtype") or re.search(r"(?i)(occurred|updated|locked|revoked)_at$", n)]
        phi = {c["name"] for c in cols if c.get("isPhiField")}  # columns the server flags as patient data
        pick = [key] + [n for tier in tiers for n in names if tier(n) and n != key and n not in phi]
        pick = list(dict.fromkeys(pick))[:12]
        order = next((n for n in ("rev", "occurred_at", "updated_at", "created_at", "id") if n in names and n != key or n == "rev"
                      and n in names), None)
        ctype = conn_type(cfg, card.get("connection") or database_conn(cfg, env, t))
        cl = ", ".join(pick)
        lit = _trace_literal(sv, next((c for c in cols if c["name"] == key), None))
        if ctype == "mssql":
            sql = "SELECT TOP 20 %s FROM %s WHERE %s = %s%s" % (cl, t, key, lit, (" ORDER BY %s DESC" % order) if order else "")
        else:
            sql = "SELECT %s FROM %s WHERE %s = %s%s LIMIT 20" % (cl, t, key, lit, (" ORDER BY %s DESC" % order) if order else "")
        plan.append((t, card.get("connection") or database_conn(cfg, env, t), sql))
    return st, sv, plan[:8]


def qa_trace(ticket, start_ids, flow_tables, cfg, health, before=None, env="qa"):
    """Follow a real QA record through the flow's tables in ONE model turn: the SELECTs are planned here from the
    schema cards (trace_plan); the model runs them in parallel and summarises the journey with the actual values.
    The legacy example keeps its sampled rows in data/qa-trace/<KEY>.json (secrets masked). Its start table is a
    name-similarity guess (labelled, basis inferred); a declined start value is reported, never stripped; a model
    `change` is kept as observed only when its before value is in the recorded snapshot and its after value in the
    newest row read now, otherwise it is labelled "model summary, unvalidated"."""
    srv = _db_server(cfg)
    q_tool = db_tool(cfg, "query")
    declined = []
    st, sv, plan = trace_plan(start_ids, flow_tables, cfg, env, report=declined)
    if not plan:
        raise JobError("no trace plan for %s (%s)" % (ticket, "; ".join(declined) or
                                                       "schema cards missing or no start id"), skip=True)
    task = (
        "Ticket %s, QA. Make ALL of these %s calls in a single turn (parallel), with exactly these arguments; no "
        "other calls, no retries:\n%s\nThen return the journey table by table with the actual values (key = the WHERE "
        "condition; values = the relevant columns of the newest row and how many rows came back)%s." % (
            ticket, q_tool, "\n".join("%d. %s connectionId=%s limit=20 sql=%s" % (i + 1, q_tool, c, json.dumps(q))
                                      for i, (t, c, q) in enumerate(plan)),
            ("; values recorded before the replay: %s - report what changed in 'changes'" % json.dumps(before)[:1500])
            if before else "; leave 'changes' empty"))
    res = run("database-trace-" + ticket, {srv: [q_tool]}, _db(srv, q_tool), _writes(srv, cfg), task,
              TRACE_SCHEMA,
              cfg, health, max_turns=3, timeout=600)
    got = [{"sql": c["input"], "rows": rows(c["result"])[:20]} for c in res["calls"]
           if c["name"].endswith("__" + q_tool) and not c.get("is_error")]
    out = dict(res.get("out") or {})
    out["changes"] = [_trace_change(c, before, got) for c in out.get("changes") or [] if isinstance(c, dict)]
    rec = {"ticket": ticket, "env": env, "connection": plan[0][1], "fetched_at": common.now_iso(), "start_ids": start_ids,
           "start": {"table": st, "value": sv, "basis": "inferred", "how": TRACE_GUESS}, "declined": declined,
           "trace": out, "queries": got}
    common.write_json(common.hp("data", "qa-trace", ticket + ".json"),
                      json.loads(redact(json.dumps(rec, ensure_ascii=False, default=str), mode="secrets")))
    return rec


def _snapshot_value(before, table, column):
    """The value of table.column in the recorded before-snapshot ({table: {column: value}} or [{table, column,
    value}]), or a sentinel when it isn't there."""
    if isinstance(before, dict):
        row = before.get(table)
        if isinstance(row, dict) and column in row:
            return row[column]
    if isinstance(before, list):
        for b in before:
            if isinstance(b, dict) and b.get("table") == table and b.get("column") == column and "value" in b:
                return b["value"]
    return NO_RESULT


def _trace_change(c, before, got):
    """A model-written before/after kept as observed only when both values come from real observations."""
    t, col = str(c.get("table") or ""), str(c.get("column") or "")
    was = _snapshot_value(before, t, col)
    now = [q["rows"][0].get(col) for q in got if t and t in json.dumps(q.get("sql"))
           and q.get("rows") and isinstance(q["rows"][0], dict) and col in q["rows"][0]]
    ok = was is not NO_RESULT and str(was) == str(c.get("before")) and bool(now) and str(now[0]) == str(c.get("after"))
    return dict(c, validated=ok, basis="observed before and after" if ok else "model summary, unvalidated")


def _split(col):
    """'schema.table.column' (optionally db-prefixed) -> (schema, table, column)."""
    parts = col.split(".")
    if len(parts) < 3:
        return None
    return parts[-3], parts[-2], parts[-1]


def link_sql(ctype, frm, to, n=20):
    fs, ft, fc = frm
    ts, tt, tc = to
    if ctype == "mssql":
        return ("SELECT COUNT(*) AS sampled, COUNT(t.%s) AS matched FROM (SELECT DISTINCT TOP %d f.%s AS v FROM %s.%s f "
                "WHERE f.%s IS NOT NULL) s LEFT JOIN %s.%s t ON t.%s = s.v" % (tc, n, fc, fs, ft, fc, ts, tt, tc))
    return ("SELECT COUNT(*) AS sampled, COUNT(t.%s) AS matched FROM (SELECT DISTINCT f.%s AS v FROM %s.%s f WHERE f.%s "
            "IS NOT NULL LIMIT %d) s LEFT JOIN %s.%s t ON t.%s = s.v" % (tc, fc, fs, ft, fc, n, ts, tt, tc))


def link_map(candidates, tables, cfg, health, env="qa"):
    """Verify candidate links (same connection) with one aggregate query each, all in ONE model turn: sample <= 20
    distinct non-null values on the 'from' side and count how many exist on the 'to' side. Cross-database candidates
    are listed as unverified. -> data/db-schema/_linkmap.json"""
    srv = _db_server(cfg)
    q_tool = db_tool(cfg, "query")
    jobs, links, seen = [], [], set()
    for frm, to, why in candidates:
        a, b = _split(frm), _split(to)
        if not a or not b or (frm, to) in seen:
            continue
        seen.add((frm, to))
        ca, cb = database_conn(cfg, env, frm.rsplit(".", 1)[0]), database_conn(cfg, env, to.rsplit(".", 1)[0])
        if not ca or ca != cb:
            links.append({"from": frm, "to": to, "sampled": 0, "matched": 0, "evidence": why + "; cross-database, not sampled"})
            continue
        jobs.append((frm, to, why, ca, link_sql(conn_type(cfg, ca), a, b)))
    jobs = jobs[:12]
    if jobs:
        task = ("Make ALL of these %s calls in a single turn (parallel), with exactly these arguments, then return "
                "{\"done\": true}. No other calls, no retries.\n" % q_tool +
                "\n".join("%d. %s connectionId=%s limit=20 sql=%s" % (i + 1, q_tool, j[3], json.dumps(j[4]))
                          for i, j in enumerate(jobs)))
        res = run("database-linkmap", {srv: [q_tool]}, _db(srv, q_tool), _writes(srv, cfg), task, SCHEMA_DONE,
                  cfg,
                  health, max_turns=3, timeout=600)
        got = {}
        for c in res["calls"]:
            if c["name"].endswith("__" + q_tool) and not c.get("is_error"):
                r = rows(c["result"])
                if r:
                    got[str((c.get("input") or {}).get("sql") or "").strip()] = r[0]
        for frm, to, why, conn, sql in jobs:
            r = got.get(sql.strip())
            links.append({"from": frm, "to": to, "connection": conn, "evidence": why,
                          "sampled": int((r or {}).get("sampled") or 0), "matched": int((r or {}).get("matched") or 0),
                          "checked": bool(r)})
    hier = {}
    for t in sorted(tables):
        parts = t.split(".")
        if len(parts) < 2:
            continue
        conn = database_conn(cfg, env, t)
        hier.setdefault((conn, parts[-2]), []).append(parts[-1])
    rec = {"env": env, "fetched_at": common.now_iso(), "result": {
        "links": links, "hierarchy": [{"database": c, "schema": s, "tables": sorted(v)} for (c, s), v in sorted(hier.items())]}}
    common.write_json(common.hp("data", "db-schema", "_linkmap.json"), rec)
    return rec


def _safe(s):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(s))[:120]
