"""Set Chitragupta up (idempotent; re-running it is both repair and upgrade). Never modifies data files.

    python -m chitragupta setup check [--json] [--no-mcp]
        Python, git, scheduler, Claude Code, hook launcher; the data home; detected repos, ticket prefixes and Bruno
        collections (from Claude Code session folders); MCP status; what is installed.
    python -m chitragupta setup apply --home DIR [--prefixes A,B] [--repos P,…] [--bruno P,…] [--no-task | --task]
                                       [--github-remote URL] [--json]
                                       [--pr-policy authored_same_workday|completed_only]
        Pointer, home layout, config merge (keeps every key you have), migrate, runtime, scheduled task,
        recall skill, CLAUDE.md block; ends with doctor and what you can do now. `--no-task` is remembered: a later run
        leaves the scheduled task out too, until one is given `--task`.
    python -m chitragupta setup ready [--json | --export]
        What you can do now, from saved state only (readiness.py): no process, no provider, nothing written. `--export`:
        the text for a bug report (codes, versions and times only).
    python -m chitragupta setup mcp-status [--json] [--cached]
    python -m chitragupta setup add-slack [--client-id ID] [--callback-port N]
    python -m chitragupta setup slack-user [email]
    python -m chitragupta setup use-database <server>
    python -m chitragupta setup use-jira <server> [--project <path>] [--force]
    python -m chitragupta setup use-git-host <server> [--provider azure-devops|github]
    python -m chitragupta setup jira-worklog-post on|dashboard|off
        on enables the typed command, dashboard also enables single-entry dashboard confirmation. Default off.
    python -m chitragupta setup pr-policy [authored_same_workday|completed_only]
        jira_worklog.attribution.pr_policy: which automatic Jira worklog time needs your own PR of the same work day.
        Without a value: the rule in effect. A new profile gets authored_same_workday; an existing one keeps its rule
        until you choose here or on the settings page.
    python -m chitragupta setup scheduler [--repair] [--json]
        The background job for this OS (Task Scheduler, launchd, systemd timer or cron): its status, or register it
        again when it is missing or differs from what setup would write.

Slack runs only for background jobs: the server is added in *local* scope of <home>/.worklog/slack-sender/ (its own
git root), never user scope. Jira jobs use the existing Claude Code server that runs the `mcp-atlassian` package,
whatever its name (jiraserver: picked automatically when there is one, `use-jira` when there are several). The
database MCP is whichever
configured server you pick with `use-database`. A Git host's MCP server (Azure DevOps, GitHub) you pick with
`use-git-host` becomes the read-only PR source for repos on that host when its CLI isn't installed.
"""
import json
import os
import re
import shutil
import sys
import time

from . import __version__
from . import common
from . import plugin
from .safety import paths as sp

MD_START, MD_END = "<!-- chitragupta:start -->", "<!-- chitragupta:end -->"
SKILL_NAME = "chitragupta"
SLACK_URL = "https://mcp.slack.com/mcp"
MIN_PYTHON = (3, 10)

PLUGIN_ROOT = os.path.dirname(common.PACKAGE_DIR)
# <plugin>/user-skill/... or runtime/<version>/user-skill/... (runtime.install copies it); placeholders {{HOME}},
# {{LAUNCHER}} (also {{HOME_POSIX}}, {{DAY_STARTS_AT}}, {{VERSION}}, {{PYTHON}}); anything else stays literal.
SKILL_TEMPLATES = [os.path.join(os.path.dirname(common.PACKAGE_DIR), "user-skill", "chitragupta", "SKILL.md")]
BLOCK_TEMPLATES = [os.path.join(common.PACKAGE_DIR, "templates", "claude_md_block.md")]

RUNNER = None  # tests: callable(args, cwd=None, timeout=…) -> (rc, stdout, stderr) for git / claude / py calls


def _run(args, purpose, cwd=None, timeout=60):
    """A process through the command guard (purposes: probe, git-probe, claude, git-home)."""
    if RUNNER is not None:
        return RUNNER(args, cwd=cwd, timeout=timeout)
    from .safety import commands
    return commands.run(args, purpose, cwd=cwd, timeout=timeout)


def _claude_exe(cfg=None):
    from . import extract
    try:
        return extract.resolve_claude(cfg or common.load_config())
    except Exception:  # noqa: BLE001
        return None


def _fwd(p):
    return os.path.abspath(p).replace("\\", "/")


# --------------------------------------------------------------------------- environment

def _version_of(args, cwd=None, purpose="probe"):
    try:
        rc, so, se = _run(args, purpose, cwd=cwd, timeout=30)
    except Exception as e:  # noqa: BLE001
        return False, str(e)
    text = (so or se or "").strip().splitlines()
    return rc == 0, (text[0] if text else "rc %s" % rc)


def environment(cfg=None):
    rows = []
    v = sys.version_info
    rows.append({"name": "python", "ok": v >= MIN_PYTHON, "detail": "%d.%d.%d (%s)" % (v[0], v[1], v[2], sys.executable)})
    git = (cfg or {}).get("paths", {}).get("git") or shutil.which("git") or "git"
    ok, d = _version_of([git, "--version"], purpose="git-probe")
    rows.append({"name": "git", "ok": ok, "detail": d if ok else "git not found: %s" % d})
    from . import scheduler
    label = scheduler.method_label(cfg)
    rows.append({"name": "os", "ok": not label.startswith("Linux, but"), "detail": label})
    from . import extract
    exe = _claude_exe(cfg)
    if exe:
        ok, d = _version_of(exe + ["--version"])
        d = "%s (%s)" % (d, exe[-1])
        if extract.unstable(exe[-1]):
            ok, d = False, d + " — this path only exists in the current shell; the scheduled task can't use it"
    elif os.name != "nt":
        ok, d = False, ("claude executable not found on PATH or in ~/.local/bin. Check `command -v claude` "
                        "or set paths.claude in %s" % common.wl("config.json"))
    else:
        ok, d = False, ("claude executable not found where the scheduled task can reach it. Fix one of: "
                        "run `claude install` (native, %%USERPROFILE%%\\.local\\bin), repair the npm global copy, "
                        "or set paths.claude in %s" % common.wl("config.json"))
    rows.append({"name": "claude", "ok": ok, "detail": d})
    if os.name == "nt":
        py = shutil.which("py")
        ok, d = _version_of([py, "-3", "--version"]) if py else (False, "`py` launcher not on PATH")
        rows.append({"name": "py -3", "ok": ok, "detail": d})
    else:
        # The plugin has already started this interpreter. Check the same PATH order as bin/cg-hook.
        exe = shutil.which("python3") or shutil.which("python")
        rows.append({"name": "hook launcher", "ok": bool(exe), "detail": exe or "python3 or python needed on PATH"})
    return rows


def home_state():
    ptr = common.read_text(common.home_pointer()).strip() or None
    return {"resolved": common.home(), "env": os.environ.get("CHITRAGUPTA_HOME") or None, "pointer": ptr,
            "pointer_file": common.home_pointer(), "default": common.DEFAULT_HOME, "set_up": plugin.is_set_up(),
            "config_exists": os.path.isfile(common.wl("config.json"))}


# --------------------------------------------------------------------------- detections

_BRANCH_TICKET = re.compile(r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]{1,9})-(\d{1,6})(?![0-9])")
NOT_PREFIX = common.NOT_PREFIX  # shared with the branch rule (common.not_prefix)
_PRUNE = {".git", "node_modules", "target", "build", "dist", "bin", "obj", ".venv", "venv", "__pycache__", ".idea",
          ".gradle", ".vs", ".vscode", "out", ".next", "coverage"}


def session_cwds(limit_dirs=300, files_per_dir=5, lines_per_file=40):
    """Working folders of recent Claude Code sessions (from <claude dir>/projects/*/*.jsonl)."""
    root = os.path.join(plugin.claude_dir(), "projects")
    seen, out = set(), []
    try:
        dirs = sorted((os.path.join(root, d) for d in os.listdir(root)), key=os.path.getmtime, reverse=True)
    except OSError:
        return []
    for d in dirs[:limit_dirs]:
        try:
            files = sorted((os.path.join(d, f) for f in os.listdir(d) if f.endswith(".jsonl")),
                           key=os.path.getmtime, reverse=True)[:files_per_dir]
        except OSError:
            continue
        for fp in files:
            try:
                with open(fp, encoding="utf-8", errors="replace") as f:
                    for _ in range(lines_per_file):
                        line = f.readline()
                        if not line:
                            break
                        if '"cwd"' not in line:
                            continue
                        try:
                            cwd = json.loads(line).get("cwd")
                        except ValueError:
                            continue
                        if cwd:
                            key = common.norm_path(cwd)
                            if key not in seen:
                                seen.add(key)
                                out.append(cwd)
                            break
            except OSError:
                continue
    return out


def local_branches(repo, cap=500):
    """Local branch names from .git (refs/heads + packed-refs), without running git."""
    gd = common._git_dir(repo)
    if not gd:
        return []
    cd = common.read_text(os.path.join(gd, "commondir")).strip()
    if cd:
        gd = os.path.normpath(os.path.join(gd, cd))
    names = set()
    heads = os.path.join(gd, "refs", "heads")
    for dp, _, fns in os.walk(heads):
        for fn in fns:
            names.add(os.path.relpath(os.path.join(dp, fn), heads).replace("\\", "/"))
            if len(names) >= cap:
                break
    for line in common.read_text(os.path.join(gd, "packed-refs")).splitlines():
        parts = line.split(" ", 1)
        if len(parts) == 2 and parts[1].startswith("refs/heads/"):
            names.add(parts[1][len("refs/heads/"):].strip())
    cur = common.read_branch(repo)
    if cur and not cur.startswith("detached@"):
        names.add(cur)
    return sorted(names)[:cap]


def prefixes_from_branches(branches):
    """{PREFIX: set(ticket keys)} for ticket-like names in branch names."""
    found = {}
    for b in branches:
        for m in _BRANCH_TICKET.finditer(b):
            p = m.group(1).upper()
            if common.not_prefix(p) or p[0].isdigit():
                continue
            found.setdefault(p, set()).add("%s-%d" % (p, int(m.group(2))))
    return found


def bruno_collections(repo, max_depth=4, max_entries=20000):
    out, n = [], 0
    base = repo.rstrip("\\/").count(os.sep)
    for dp, dns, fns in os.walk(repo):
        n += len(dns) + len(fns)
        if "bruno.json" in fns:
            out.append(dp)
        if dp.count(os.sep) - base >= max_depth or n > max_entries:
            dns[:] = []
        else:
            dns[:] = [d for d in dns if d not in _PRUNE and not d.startswith(".")]
    return out


def detect(cfg=None):
    cfg = cfg or {}
    home = common.home()
    repos, seen = [], set()
    for cwd in session_cwds() + list(cfg.get("watched_repos") or []):
        root = common.find_repo_root(cwd) if os.path.isdir(cwd) else None
        if not root or common.path_within(root, home) or common.norm_path(root) in seen:
            continue
        seen.add(common.norm_path(root))
        repos.append(root)
    pref, info = {}, []
    for r in repos:
        br = local_branches(r)
        for p, keys in prefixes_from_branches(br).items():
            pref.setdefault(p, set()).update(keys)
        info.append({"path": _fwd(r), "branches": len(br), "ignored": common.repo_ignored(r)})
    prefixes = [{"prefix": p, "tickets": len(k), "examples": sorted(k)[:3]}
                for p, k in sorted(pref.items(), key=lambda kv: (-len(kv[1]), kv[0]))]
    bruno = []
    for r in repos:
        bruno += [_fwd(b) for b in bruno_collections(r)]
    return {"repos": info, "prefixes": prefixes, "suggested_prefixes": [x["prefix"] for x in prefixes if x["tickets"] >= 2],
            "bruno": bruno, "configured_prefixes": list(cfg.get("ticket_prefixes") or [])}


# --------------------------------------------------------------------------- MCP status

STATUS_WORDS = (("Connected", "connected"), ("Needs authentication", "signed out"), ("Failed", "unreachable"))
# Status words that mean "the server could not be reached"; "offline" is what older versions wrote to mcp-status.json.
UNREACHABLE = ("unreachable", "offline")


def _list_lines(text):
    for line in (text or "").splitlines():
        if ": " not in line or " - " not in line:
            continue
        name, rest = line.split(": ", 1)
        yield name.strip(), rest.rsplit(" - ", 1)[-1]


def parse_mcp_list(text):
    """`claude mcp list` lines -> {server name: connected | signed out | unreachable | <raw>}."""
    return {name: next((v for k, v in STATUS_WORDS if k in state), state.strip()[:40]) for name, state in _list_lines(text)}


def parse_mcp_errors(text):
    """`claude mcp list` lines -> {server name: the short status text} for servers that aren't connected."""
    out = {}
    for name, state in _list_lines(text):
        if "Connected" not in state:
            out[name] = re.sub(r"^[^\w(]+", "", state.strip())[:160]
    return out


def _servers(cj):
    return {k: v for k, v in (cj.get("mcpServers") or {}).items() if isinstance(v, dict)}


def local_servers(cj, folder):
    """Servers in Claude Code's local scope for `folder` (projects[<path>].mcpServers)."""
    key = common.norm_path(folder)
    for p, pv in (cj.get("projects") or {}).items():
        if common.norm_path(p) == key and isinstance(pv, dict):
            return {k: v for k, v in (pv.get("mcpServers") or {}).items() if isinstance(v, dict)}
    return {}


def _url(s):
    return str(s.get("url") or "")


def _is_slack(name, s):
    return "slack.com" in _url(s) or name.lower() == "slack"


def _is_atlassian_remote(name, s):
    return "atlassian.com" in _url(s) or "atlassian.net" in _url(s)


def mcp_list(folder, cfg=None, timeout=90, errors=None):
    """Run `claude mcp list` in `folder` (its local scope included). None when claude can't be run. `errors`, a dict,
    receives the short status text of each server that isn't connected."""
    exe = _claude_exe(cfg)
    if not exe:
        return None
    rc, so, se = _run(exe + ["mcp", "list"], "claude", cwd=folder if os.path.isdir(folder) else common.home(), timeout=timeout)
    if rc != 0 and not so:
        return None
    if errors is not None:
        errors.update(parse_mcp_errors(so))
    return parse_mcp_list(so)


def mcp_status(cfg=None, probe=True, listing=None):
    """Slack, Jira and database MCP status for background jobs; written to <home>/.worklog/cache/mcp-status.json.
    Reads Claude Code's .claude.json (never writes it); `probe` runs `claude mcp list` for live state."""
    from . import mcpjobs, slack
    cfg = cfg or common.load_config()
    cj = common.read_json(plugin.claude_json_path(), {}) or {}
    user = _servers(cj)
    sender = slack.sender_dir()
    local = local_servers(cj, sender)
    errors = {}
    if listing is None and probe:
        listing = mcp_list(sender, cfg, errors=errors)
    probed = listing is not None
    listing = listing or {}
    checked = common.now_iso()

    def live(name):
        return listing.get(name) or ("configured" if not probed else "not listed")

    def problem(row):
        """An unreachable or signed-out server keeps the check's short error text and time."""
        if row.get("server") and row.get("status") in UNREACHABLE + ("signed out",):
            row["error"] = errors.get(row["server"]) or ("Failed to connect" if row["status"] in UNREACHABLE
                                                          else "Needs authentication")
            row["error_at"] = checked
        return row

    # Slack: Slack's hosted MCP in local scope of the sender folder (background only).
    sl = next((n for n, s in local.items() if _is_slack(n, s)), None)
    scfg = ((cfg.get("jira_worklog") or {}).get("slack") or {})
    if sl:
        st = live(sl)
        detail = "server %r in local scope of %s" % (sl, sender)
        if st == "connected" and not scfg.get("self_user_id"):
            detail += "; run `setup slack-user` to store your Slack user ID"
        slack_row = problem({"status": st, "server": sl, "detail": detail})
    else:
        slack_row = {"status": "missing", "server": None,
                     "detail": "no background Slack server (run `setup add-slack`)"}
        if any(_is_slack(n, s) for n, s in user.items()):
            slack_row["detail"] += "; a user-scope Slack server exists but background jobs don't use it"
    if any(n.lower().endswith(" slack") and n.lower().startswith("claude.ai") for n in listing):
        slack_row["detail"] += "; the claude.ai Slack connector is not used by background jobs"
    slack_row["user_id_stored"] = bool(scfg.get("self_user_id"))

    # Jira: the existing server jiraserver resolves (the one resolution path the jobs and the allowlist use).
    jira_row = jira_status(cfg, cj, listing, live, problem)
    jname = jira_row.get("server") or mcpjobs.configured_name(cfg, "jira")

    # Database: whichever configured server the user picked (mcp.database.server).
    dcfg = ((cfg.get("mcp") or {}).get("database") or {})
    from . import hostmcp
    hosts_found = hostmcp.candidates(user)
    skip = {sl, jname} | {n for n, s in user.items() if _is_slack(n, s) or _is_atlassian_remote(n, s)} | \
        {c["server"] for c in hosts_found} | \
        {c["server"] for c in (jira_row.get("resolution") or {}).get("candidates") or [] if c.get("compatible")}
    candidates = sorted(n for n in user if n not in skip)
    dname = dcfg.get("server") or ""
    if dname and dname in user:
        db_row = problem({"status": live(dname), "server": dname, "detail": "server %r (user scope)" % dname})
    elif dname:
        db_row = {"status": "missing", "server": dname, "detail": "mcp.database.server %r is not configured in Claude "
                                                                  "Code" % dname}
    else:
        db_row = {"status": "missing", "server": None,
                  "detail": ("not chosen; pick one with `setup use-database <server>`: %s" % ", ".join(candidates))
                  if candidates else "no candidate server configured"}
    db_row.update(enabled=bool(dcfg.get("enabled")), candidates=candidates)

    # Git host: a read-only PR source when no host CLI is installed (Azure DevOps / GitHub MCP, user scope).
    chosen = hostmcp.configured(cfg)
    rows = []
    for c in hosts_found:
        rows.append(dict(c, status=live(c["server"]), configured=chosen.get(c["provider"]) == c["server"]))
    for p, n in chosen.items():
        if not any(r["server"] == n for r in rows):
            rows.append({"server": n, "provider": p, "status": "missing", "configured": True})
    use = [r for r in rows if r["configured"]]
    if use:
        st = "connected" if any(r["status"] == "connected" for r in use) else use[0]["status"]
        detail = "; ".join("%s server %r (%s read tools)" % (hostmcp.LABEL[r["provider"]], r["server"],
                                                           len(hostmcp.read_tools(r["provider"]))) for r in use)
    elif rows:
        st, detail = "detected", "not chosen; to read PRs through it when no host CLI is installed: %s" % ", ".join(
            "`setup use-git-host %s`" % r["server"] for r in rows)
    else:
        st, detail = "missing", "no Azure DevOps or GitHub MCP server in user scope (optional: PRs come from the host " \
                                "CLI or merge commits)"
    host_row = {"status": st, "server": use[0]["server"] if use else None, "detail": detail, "servers": rows}

    slack_row["state"] = slack.state(cfg)  # ready | off | not_connected (user id + send tool stored?)
    res = {"checked": checked, "probed": probed, "slack": slack_row, "jira": jira_row, "database": db_row,
           "git_host": host_row, "jobs_configured": mcpjobs.configured(cfg)}
    if plugin.is_set_up():
        try:
            common.write_json(plugin.mcp_status_cache(), res)
        except OSError:
            pass
    return res


from .jiraserver import WORDS as JIRA_STATUS  # noqa: E402  (one wording for setup, doctor and the Evidence Graph)


def jira_status(cfg, cj, listing=None, live=None, problem=None):
    """The Jira row of mcp_status from jiraserver.resolve: status (connected / configured / ... for the resolved
    server; ambiguous | missing | unsupported | scope otherwise), server, detail, enabled, source and the whole
    resolution (names, scopes, fingerprints; never a credential)."""
    from . import jiraserver
    listing = listing or {}
    res = jiraserver.resolve(cfg, cj, connectors=list(listing), full=True)
    if res["status"] == "resolved":
        name = res["server"]
        if res["scope"] == "user" and live is not None:
            st = live(name)
        else:  # `claude mcp list` runs in the sender folder: another project's scope isn't listed there
            st = listing.get(name) or "configured"
        row = {"status": st, "server": name, "detail": res["reason"]}
        row = problem(row) if problem else row
    else:
        row = {"status": JIRA_STATUS.get(res["status"], res["status"]), "server": None, "detail": res["reason"]}
        if res["status"] == "ambiguous":
            row["choices"] = ["setup use-jira %s%s" % (c["server"], ' --project "%s"' % c["project"] if c["project"]
                                                       else "") for c in res["candidates"] if c["compatible"]]
        elif res["status"] == "incompatible":
            row["server"] = next((c["server"] for c in res["candidates"] if c["kind"] == jiraserver.REMOTE), None)
    row.update(enabled=bool(((cfg.get("mcp") or {}).get("jira") or {}).get("enabled")), source=res.get("source"),
               resolution=res)
    return row


def cached_mcp_status():
    return common.read_json(plugin.mcp_status_cache()) or None


# --------------------------------------------------------------------------- installed pieces

def frontmatter_name(text):
    head = (text or "")[:2048]
    if not head.lstrip("﻿").startswith("---"):
        return None
    m = re.search(r"^name:\s*['\"]?([^'\"\r\n]+?)['\"]?\s*$", head, re.M)
    return m.group(1).strip() if m else None


def skill_installed():
    p = plugin.skill_path()
    if not os.path.isfile(p):
        return {"installed": False, "ours": False, "path": p}
    name = frontmatter_name(common.read_text(p))
    return {"installed": name == SKILL_NAME, "ours": name == SKILL_NAME, "name": name, "path": p}


def check_markers(text):
    """None when the markers are usable (absent, or one start before one end); else the problem."""
    a, b = text.count(MD_START), text.count(MD_END)
    if a == 0 and b == 0:
        return None
    if a != 1 or b != 1:
        return "found %d start and %d end markers" % (a, b)
    if text.find(MD_START) > text.find(MD_END):
        return "end marker comes before the start marker"
    return None


def block_installed():
    p = plugin.claude_md_path()
    t = common.read_text(p)
    return {"installed": MD_START in t and MD_END in t and check_markers(t) is None, "path": p,
            "problem": check_markers(t)}


def installed(cfg=None):
    from . import runtime, scheduler
    return {"runtime": runtime.status(), "task": scheduler.status(), "skill": skill_installed(),
            "claude_md_block": block_installed()}


# --------------------------------------------------------------------------- templates

def template(candidates):
    for p in candidates:
        if os.path.isfile(p):
            return p, common.read_text(p)
    return None, None


def render_template(text, cfg=None):
    cfg = cfg or common.load_config()
    home = common.home()
    values = {"HOME": home, "HOME_POSIX": home.replace("\\", "/"), "DAY_STARTS_AT": cfg.get("day_starts_at") or "04:00",
              "VERSION": __version__, "LAUNCHER": common.launcher(), "PYTHON": common.python_exe(cfg)}
    if os.name != "nt":
        # The installed recall skill uses the stable runtime, independent of the plugin checkout.
        text = text.replace('py -3 "{{LAUNCHER}}"', '"{{PYTHON}}" "{{LAUNCHER}}"')
    for k, v in values.items():
        text = text.replace("{{%s}}" % k, v)
    return text


def install_skill(cfg=None):
    """Write the recall skill to <claude dir>/skills/chitragupta/SKILL.md; an existing file is replaced only when
    its frontmatter name is ours."""
    src, text = template(SKILL_TEMPLATES)
    if not text:
        return {"ok": False, "detail": "recall skill template not found (%s)" % ", ".join(SKILL_TEMPLATES)}
    body = render_template(text, cfg)
    if frontmatter_name(body) != SKILL_NAME:
        return {"ok": False, "detail": "template %s does not declare `name: %s`" % (src, SKILL_NAME)}
    dest = plugin.skill_path()
    if os.path.exists(dest):
        name = frontmatter_name(common.read_text(dest))
        if name != SKILL_NAME:
            return {"ok": False, "detail": "%s belongs to another skill (name: %s); not overwritten. Move it away and "
                                           "re-run setup." % (dest, name)}
    changed = common.write_text(dest, body)
    return {"ok": True, "detail": "%s %s" % (dest, "written" if changed else "unchanged")}


def block_text(cfg=None):
    src, text = template(BLOCK_TEMPLATES)
    if not text:
        return None
    body = render_template(text, cfg)
    if MD_START in body and MD_END in body:
        body = body[body.find(MD_START) + len(MD_START):body.find(MD_END)]
    return "%s\n%s\n%s" % (MD_START, body.strip("\n"), MD_END)


def upsert_block(text, block):
    i, j = text.find(MD_START), text.find(MD_END)
    if i >= 0 and j > i:
        return text[:i] + block + text[j + len(MD_END):]
    return (text.rstrip("\n") + "\n\n" if text.strip() else "") + block + "\n"


def remove_block(text):
    i, j = text.find(MD_START), text.find(MD_END)
    if i < 0 or j < i:
        return text
    before, after = text[:i].rstrip("\n"), text[j + len(MD_END):].lstrip("\n")
    return (before + "\n\n" + after if before and after else before + after).strip("\n") + "\n"


def backup_once(path, run_id):
    """<file>.chitragupta.bak, written at most once per setup run."""
    if not os.path.isfile(path) or _BACKED_UP.get(path) == run_id:
        return None
    bak = path + ".chitragupta.bak"
    sp.copy(path, bak)
    _BACKED_UP[path] = run_id
    return bak


_BACKED_UP = {}


def install_block(cfg=None, run_id=None):
    block = block_text(cfg)
    if not block:
        return {"ok": False, "detail": "CLAUDE.md block template not found (%s)" % ", ".join(BLOCK_TEMPLATES)}
    path = plugin.claude_md_path()
    try:
        cur = common.read_text(path, strict=True)
    except common.Unreadable as e:  # never replaced by a file with only our block in it
        return {"ok": False, "detail": "%s; nothing was changed, run setup again" % e}
    problem = check_markers(cur)
    if problem:
        return {"ok": False, "detail": "%s: %s; fix the chitragupta markers by hand" % (path, problem)}
    new = upsert_block(cur, block)
    if new == cur:
        return {"ok": True, "detail": "%s block unchanged" % path}
    bak = backup_once(path, run_id or time.time())
    common.write_text(path, new)
    return {"ok": True, "detail": "%s block written%s" % (path, " (backup %s)" % bak if bak else "")}


# --------------------------------------------------------------------------- config

def _split(values):
    out = []
    for v in values or []:
        out += [x.strip() for x in re.split(r"[,;]", v) if x.strip()]
    return out


def _union(old, new, key=lambda x: x):
    out, seen = list(old or []), {key(x) for x in old or []}
    for x in new:
        if key(x) not in seen:
            seen.add(key(x))
            out.append(x)
    return out


def merged_config(existing, home, prefixes=(), repos=(), bruno=(), github_remote=None):
    """User keys are never dropped; lists only grow; scalars change only when given explicitly (or are empty)."""
    cfg = json.loads(json.dumps(existing or {}))
    if not cfg.get("worklog_home"):
        cfg["worklog_home"] = home.replace("\\", "/")
    cfg["ticket_prefixes"] = _union(cfg.get("ticket_prefixes"), [p.upper() for p in prefixes], key=str.upper)
    cfg["watched_repos"] = _union(cfg.get("watched_repos"), [_fwd(r) for r in repos], key=common.norm_path)
    cfg["bruno_collections"] = _union(cfg.get("bruno_collections"), [_fwd(b) for b in bruno], key=common.norm_path)
    if github_remote is not None:
        cfg["github_remote"] = github_remote
    paths = cfg.setdefault("paths", {})
    py = sys.executable
    pyw = os.path.join(os.path.dirname(py), "pythonw.exe")
    found = {"python": py, "pythonw": pyw if os.path.isfile(pyw) else "", "git": shutil.which("git") or ""}
    for cli in ("gh", "glab", "az"):  # Git host CLIs for PR data (branch tracking); their own sign-in, no token stored
        found[cli] = shutil.which(cli) or ""
    for k, v in found.items():
        if not paths.get(k) and v:
            paths[k] = v.replace("\\", "/")
    # claude: record a path the scheduled task can reach; replace one that no longer exists
    # (an in-place Claude Code update can move it).
    if not (paths.get("claude") and os.path.isfile(paths["claude"])):
        from . import extract
        exe = extract.resolve_claude({"paths": {}})
        if exe and len(exe) == 1 and not extract.unstable(exe[0]):
            paths["claude"] = exe[0].replace("\\", "/")
    return cfg


def new_profile(existing, home):
    """No configuration and no earlier records in `home`: setup is creating this profile. Records without a config are
    a profile whose config was lost: it keeps the older rules."""
    traces = ((".worklog", "config.json"), (".worklog", "state.json"), (".worklog", "health.json"), (".worklog", "raw"),
              ("data", "meta.json"), ("data", "tickets"), ("data", "days"))
    return not existing and not any(os.path.exists(os.path.join(home, *p)) for p in traces)


def policy_line(cfg):
    """What setup says about the pull request rule: the one in effect, and the strict one when it isn't that."""
    from . import worklogpolicy as W
    line = "PR rule for Jira time: " + W.describe(cfg)
    if W.effective(cfg)["value"] == W.COMPLETED_ONLY:
        line += ". Stricter: `setup pr-policy %s` (%s)" % (W.STRICT, W.LABELS[W.STRICT])
    return line


def set_policy(value):
    """Your choice of the pull request rule, through the settings validation. -> {"ok", "detail"}."""
    from . import configstore, settings
    from . import worklogpolicy as W
    if settings.check_locked(W.KEY, value, common.load_config()):
        return {"ok": False, "detail": "%s isn't one of the rules: use %s" % (value, " or ".join(W.POLICIES))}
    configstore.update({W.KEY: value}, "setup")
    return {"ok": True, "detail": policy_line(common.load_config())}


def read_raw_config():
    """(cfg or None, error). Missing file -> ({}, None)."""
    from . import configstore
    return configstore.read_raw()


def write_raw_config(cfg, before, source="setup"):
    """Through the one config write path (lock, backup, history). None when nothing changed, else the backup path
    or "new"."""
    from . import configstore
    p = common.wl("config.json")
    existed = os.path.exists(p)
    res = configstore.write(cfg, before if existed else None, source)
    if not res["changes"]:
        return None if existed else "new"
    return res["backup"] or "new"


# --------------------------------------------------------------------------- apply

MIGRATE_WAIT_S = 120  # how long setup waits for a running tick to release the agent lock
LAYOUT = (".worklog", os.path.join(".worklog", "logs"), os.path.join(".worklog", "cache"), "_drop")


def _record(state, steps=(), task=None):
    """What readiness.setup_state reads: how far this setup came, and whether you wanted the scheduled task. Best effort."""
    from . import readiness
    try:
        common.write_json(readiness.setup_path(), {
            "v": 1, "state": state, "at": common.now_iso(), "version": __version__,
            "task": task or readiness.setup_state().get("task"), "failed": [s["step"] for s in steps if not s["ok"]]})
    except OSError:
        pass


def apply(home, prefixes=(), repos=(), bruno=(), task=None, github_remote=None, run_doctor=True, pr_policy=None):
    """-> {ok, home, steps: [{step, ok, detail}], doctor: [...], ready: {...}}. Validates first; stops before writing
    anything when config.json or the CLAUDE.md markers are unreadable. `task` None: as you chose last time, else yes."""
    home = os.path.abspath(os.path.expanduser(home))
    run_id = "%d-%f" % (os.getpid(), time.time())
    steps = []
    res = {"ok": False, "home": home, "steps": steps}

    def step(name, ok, detail):
        steps.append({"step": name, "ok": bool(ok), "detail": detail})
        return ok

    in_plugin = common.path_within(home, PLUGIN_ROOT) and not common.env("DEV")  # DEV: git-ignored .dev-home
    if in_plugin or common.path_within(home, common.user_dir()):
        step("validate", False, "the data home can't be inside the plugin or %s" % common.user_dir())
        return res
    from . import readiness
    saved_env = os.environ.get("CHITRAGUPTA_HOME")
    env_note, started = "", False
    if saved_env and common.norm_path(saved_env) != common.norm_path(home):
        env_note = " (CHITRAGUPTA_HOME=%s is set and overrides the pointer in this environment)" % saved_env
    os.environ["CHITRAGUPTA_HOME"] = home
    try:
        before, err = read_raw_config()
        problem = check_markers(common.read_text(plugin.claude_md_path()))
        if err or problem:
            step("validate", False, err or "%s: %s" % (plugin.claude_md_path(), problem))
            return res
        from . import configstore, worklogpolicy
        if pr_policy is not None and pr_policy not in worklogpolicy.POLICIES:
            step("validate", False, "--pr-policy: use %s" % " or ".join(worklogpolicy.POLICIES))
            return res
        step("validate", True, "config.json and CLAUDE.md readable")
        fresh = new_profile(before, home)

        common.write_text(common.home_pointer(), home + "\n")
        step("pointer", True, "%s -> %s%s" % (common.home_pointer(), home, env_note))

        for d in LAYOUT:
            common.ensure_dir(os.path.join(home, d))
        step("layout", True, "%s (+ .worklog, _drop)" % home)
        kept_off = task is None and readiness.task_declined()
        task = not kept_off if task is None else bool(task)
        _record("running")
        started = True

        cfg = merged_config(before, home, prefixes, repos, bruno, github_remote)
        if pr_policy or fresh:  # your answer, else the strict rule for a new profile; an existing one is never changed
            configstore.set_key(cfg, worklogpolicy.KEY, pr_policy or worklogpolicy.STRICT)
        b = write_raw_config(cfg, before)
        step("config", True, "config.json %s" % ("unchanged" if b is None else "created" if b == "new"
                                                 else "updated (backup %s)" % b))

        from . import migrate
        m = migrate.run(wait_s=MIGRATE_WAIT_S)  # waits for a running tick; "skipped" = busy, nothing changed
        if m.get("skipped"):
            step("migrate", False, "%s; re-run `setup apply` in a few minutes" % m["skipped"])
        else:
            step("migrate", not m.get("error"), m.get("error") or ("already done" if m.get("already") else
                                                                    "; ".join(m.get("changes") or [])))
        now = common.load_config()
        step("pr-policy", worklogpolicy.effective(now)["value"], policy_line(now))

        from . import runtime
        try:
            r = runtime.install()
            outcome = "kept (newer)" if r.get("kept_newer") else "updated" if r["changed"] else "unchanged"
            step("runtime", r["verified"], r.get("detail") or "%s %s" % (r["path"], outcome))
        except Exception as e:  # noqa: BLE001
            step("runtime", False, "runtime install failed: %s" % e)

        if task:
            from . import scheduler
            t = scheduler.register(common.load_config())
            step("task", t["ok"], t["detail"])
        else:
            step("task", True, "skipped, as you chose earlier (--task registers it)" if kept_off else "skipped (--no-task)")
        if task:
            from . import dashboard as dash
            from . import install
            sc = install.write_shortcuts(dash.url(dash.port(common.load_config()), "today"))
            step("shortcut", sc["ok"], sc["detail"])

        s = install_skill()
        step("skill", s["ok"], s["detail"])
        bl = install_block(run_id=run_id)
        step("claude_md", bl["ok"], bl["detail"])
        registered = next(s["ok"] for s in steps if s["step"] == "task")
        _record("done" if all(s["ok"] for s in steps) else "failed", steps,
                "declined" if not task else "registered" if registered else "failed")
        started = False

        if run_doctor:
            from . import doctor
            if saved_env is None:
                os.environ.pop("CHITRAGUPTA_HOME", None)  # the pointer resolves to `home` now
            res["doctor"] = doctor.run(probe=True, task_expected=task)
            res["ready"] = readiness.read(build=_build())
        res["ok"] = all(s["ok"] for s in steps)
        return res
    except BaseException:  # stopped (Ctrl+C) or failed in between: the next look at Setup says so
        if started:
            _record("stopped", steps)
        raise
    finally:
        if saved_env is None:
            os.environ.pop("CHITRAGUPTA_HOME", None)
        else:
            os.environ["CHITRAGUPTA_HOME"] = saved_env


# --------------------------------------------------------------------------- MCP actions

def add_slack(client_id=None, callback_port=None):
    """Prepare <home>/.worklog/slack-sender/ (its own git root) for Slack's hosted MCP, for background jobs only, and
    print the one `claude mcp add --scope local …` command and the browser sign-in for you to run. Chitragupta never
    writes Claude Code's settings itself."""
    from . import slack
    cfg = common.load_config()
    sender = slack.sender_dir()
    common.ensure_dir(sender)
    out = {"ok": False, "folder": sender, "steps": []}
    if not os.path.exists(os.path.join(sender, ".git")):
        rc, so, se = _run([common.git_exe(cfg), "init", "-q", sender], "git-home", timeout=60)
        if rc != 0:
            out["error"] = "git init failed: %s" % (se or so).strip()
            return out
        out["steps"].append("git init %s (so Claude Code keys the local scope to this folder)" % sender)
    cj = common.read_json(plugin.claude_json_path(), {}) or {}
    existing = next((n for n, s in local_servers(cj, sender).items() if _is_slack(n, s)), None)
    srv = ((cfg.get("jira_worklog") or {}).get("slack") or {}).get("server") or {}
    client_id = client_id or srv.get("client_id")
    callback_port = callback_port or srv.get("callback_port")
    if existing:
        out["steps"].append("Slack server %r already in local scope of %s" % (existing, sender))
    else:  # Chitragupta never writes Claude Code's settings (~/.claude.json): you run this one command yourself
        from . import slack as _slack  # Slack's MCP has no dynamic client registration: always send a client id
        out["command"] = "claude mcp add --transport http --scope local --client-id %s --callback-port %s slack %s" % (
            client_id or _slack.DEFAULT_CLIENT_ID, callback_port or _slack.DEFAULT_CALLBACK_PORT, srv.get("url") or SLACK_URL)
        out["steps"].append("run this once in %s (it registers Slack for that folder only): %s" % (sender, out["command"]))
    if client_id or callback_port:
        raw, err = read_raw_config()
        if raw is not None:
            before = json.loads(json.dumps(raw))
            s = raw.setdefault("jira_worklog", {}).setdefault("slack", {}).setdefault("server", {})
            if client_id:
                s["client_id"] = str(client_id)
            if callback_port:
                s["callback_port"] = int(callback_port)
            write_raw_config(raw, before)
    out["ok"] = True
    out["sign_in"] = ([
        "Open a terminal in %s and run: %s" % (sender, out["command"])] if out.get("command") else [
        "Open a terminal in %s" % sender]) + [
        "Run `claude`, type /mcp, choose slack, then Authenticate and finish the sign-in in the browser",
        "Exit that session, then run `/cg:setup` again (or `setup slack-user`) to store your Slack user ID",
    ]
    return out


def slack_user(email=None):
    """Store my Slack user ID and the send tool (the existing `agent slack-discover`)."""
    from . import agent
    return agent.main(["slack-discover"] + ([email] if email else []))


def use_database(server, force=False):
    cj = common.read_json(plugin.claude_json_path(), {}) or {}
    if server not in _servers(cj) and not force:
        return {"ok": False, "detail": "%r is not a user-scope MCP server in %s (use --force to set it anyway)"
                                       % (server, plugin.claude_json_path())}
    raw, err = read_raw_config()
    if raw is None:
        return {"ok": False, "detail": err}
    before = json.loads(json.dumps(raw))
    db = raw.setdefault("mcp", {}).setdefault("database", {})
    db.update(server=server, enabled=True)
    write_raw_config(raw, before)
    return {"ok": True, "detail": "mcp.database.server = %s (enabled)" % server}


def use_jira(server, project=None, force=False):
    """Pick which existing Claude Code server the Jira jobs use, when several could (status ambiguous) or one lives in
    a project's scope: records mcp.jira.server (and mcp.jira.project for a project or local scope server) through the
    config store. Claude Code's own settings are only read; the server's definition, credentials and name stay as
    they are. A server that doesn't run the mcp-atlassian package needs --force; the official Atlassian remote MCP is
    refused (its tools differ)."""
    from . import configstore, jiraserver, mcpjobs
    cj = common.read_json(plugin.claude_json_path(), {}) or {}
    project = os.path.abspath(project) if project else None
    row = jiraserver.for_selection(server, project, cj)
    where = "project %s (its local, project or user scope)" % project if project else "Claude Code's user scope"
    if row is None:
        hint = ""
        if not project:
            other = [c for c in jiraserver.resolve({"mcp": {"jira": {"server": server}}}, cj, full=True)["candidates"]
                     if c["server"] == server and c.get("project")]
            if other:
                hint = '; it exists in the %s scope of %s: add --project "%s"' % (
                    other[0]["scope"], other[0]["project"], other[0]["project"])
        return {"ok": False, "detail": "%r is not an MCP server in %s%s" % (server, where, hint)}
    if row["kind"] == jiraserver.REMOTE:
        return {"ok": False, "detail": "%r is the official Atlassian remote MCP: the Jira jobs can't use its tools; "
                                       "pick a server that runs the mcp-atlassian package" % server}
    if not row["compatible"] and not force:
        return {"ok": False, "detail": "%r doesn't run the mcp-atlassian package the Jira jobs are written for (use "
                                       "--force if it does)" % server}
    raw, err = read_raw_config()
    if raw is None:
        return {"ok": False, "detail": err}
    keep = row["project"] if row["scope"] != "user" else None
    configstore.update({"mcp.jira.server": server, "mcp.jira.project": keep}, "setup")
    cfg = common.load_config()
    res = jiraserver.resolve(cfg, cj)
    if res["status"] == "resolved" and mcpjobs.configured(cfg):
        mcpjobs.ensure_files(cfg)  # the allowlist entry under the chosen name
    on = mcpjobs.enabled(cfg, "jira")
    return {"ok": res["status"] == "resolved", "server": server, "scope": row["scope"], "project": keep,
            "resolution": res,
            "detail": "mcp.jira.server = %s%s: %s%s" % (server, ", mcp.jira.project = %s" % keep if keep else "",
                                                       res["reason"], "" if on else
                                                       "; the Jira jobs are off (mcp.jira.enabled)")}


def use_git_host(server, provider=None, force=False):
    """Record a Git host's MCP server as the read-only PR source for repos on that host without a CLI:
    mcp.git_host.<provider> = {server, enabled}, and its allow.json entry (role git-host, the provider's classified
    read tools; everything else on that server stays blocked)."""
    from . import hostmcp, mcpjobs
    cj = common.read_json(plugin.claude_json_path(), {}) or {}
    sdef = _servers(cj).get(server)
    if sdef is None and not force:
        return {"ok": False, "detail": "%r is not a user-scope MCP server in %s (use --force to set it anyway)"
                                       % (server, plugin.claude_json_path())}
    provider = provider or hostmcp.detect_provider(server, sdef)
    if provider not in hostmcp.PROVIDERS:
        return {"ok": False, "detail": "can't tell which Git host %r serves; pass --provider %s"
                                       % (server, "|".join(hostmcp.PROVIDERS))}
    raw, err = read_raw_config()
    if raw is None:
        return {"ok": False, "detail": err}
    before = json.loads(json.dumps(raw))
    raw.setdefault("mcp", {}).setdefault("git_host", {})[provider] = {"server": server, "enabled": True}
    write_raw_config(raw, before)
    mcpjobs.ensure_files(common.load_config())
    reads = hostmcp.read_tools(provider)
    return {"ok": True, "provider": provider, "server": server, "read": reads,
            "detail": "mcp.git_host.%s.server = %s (enabled); read tools: %s; every other tool of that server is "
                      "blocked" % (provider, server, ", ".join(reads))}


# --------------------------------------------------------------------------- CLI

def _build():
    """The build of the code that runs here, for readiness.read. Reads the package files only."""
    from . import runtime
    try:
        return runtime.source_build().id[:16]
    except (OSError, RuntimeError):
        return None


def check(probe_mcp=True):
    from . import readiness, worklogpolicy
    cfg = common.load_config()
    out = {"version": __version__, "environment": environment(cfg), "home": home_state(), "detected": detect(cfg),
           "installed": installed(cfg), "pr_policy": dict(worklogpolicy.effective(cfg), line=policy_line(cfg))}
    out["mcp"] = mcp_status(cfg, probe=probe_mcp) if probe_mcp else cached_mcp_status()
    out["last_setup"] = {k: readiness.setup_state().get(k) for k in ("state", "at", "version", "task")}
    out["ready"] = readiness.read(cfg, build=_build())
    return out


def _opt(argv, name, many=False):
    vals, i = [], 0
    while i < len(argv):
        a = argv[i]
        if a == name and i + 1 < len(argv):
            vals.append(argv[i + 1])
            i += 2
            continue
        if a.startswith(name + "="):
            vals.append(a.split("=", 1)[1])
        i += 1
    return vals if many else (vals[-1] if vals else None)


def _print_rows(rows, key="name"):
    for r in rows:
        print("  [%s] %-14s %s" % ("ok" if r.get("ok") else "!!", r.get(key), r.get("detail", "")))


def _human_check(c):
    print("Chitragupta %s setup check" % c["version"])
    _print_rows(c["environment"])
    h = c["home"]
    print("home: %s (%s)" % (h["resolved"], "set up" if h["set_up"] else "not set up"))
    d = c["detected"]
    print("repos: %s" % (", ".join(r["path"] for r in d["repos"]) or "none found"))
    print("ticket prefixes: %s" % (", ".join("%s (%d)" % (p["prefix"], p["tickets"]) for p in d["prefixes"]) or "none"))
    print("bruno collections: %s" % (", ".join(d["bruno"]) or "none"))
    if h["set_up"]:
        print(c["pr_policy"]["line"])
    for k, v in (c.get("mcp") or {}).items():
        if isinstance(v, dict):
            print("mcp %-8s %s: %s" % (k, v.get("status"), v.get("detail")))
    from . import readiness
    print(readiness.text(c["ready"]))


def main(argv):
    from . import readiness
    cmd = argv[0] if argv else "check"
    rest = argv[1:]
    as_json = "--json" in rest
    if cmd == "check":
        c = check(probe_mcp="--no-mcp" not in rest)
        print(json.dumps(c, indent=1)) if as_json else _human_check(c)
        return 0
    if cmd == "apply":
        home = _opt(rest, "--home")
        if not home:
            print("setup apply needs --home DIR", file=sys.stderr)
            return 2
        res = apply(home, prefixes=_split(_opt(rest, "--prefixes", True)), repos=_split(_opt(rest, "--repos", True)),
                    bruno=_split(_opt(rest, "--bruno", True)),
                    task=False if "--no-task" in rest else True if "--task" in rest else None,
                    github_remote=_opt(rest, "--github-remote"), pr_policy=_opt(rest, "--pr-policy"))
        if as_json:
            print(json.dumps(res, indent=1))
        else:
            print("Chitragupta setup: %s" % res["home"])
            _print_rows(res["steps"], key="step")
            if res.get("doctor"):
                print("doctor:")
                _print_rows(res["doctor"])
            if res.get("ready"):
                print(readiness.text(res["ready"]))
        return 0 if res["ok"] else 1
    if cmd == "ready":
        r = readiness.read(build=_build())
        print(json.dumps(r, indent=1) if as_json else r["export"].rstrip("\n") if "--export" in rest else readiness.text(r))
        return 0 if r["ready"] else 1
    if cmd == "mcp-status":
        st = cached_mcp_status() if "--cached" in rest else mcp_status(probe=True)
        if as_json or not st:
            print(json.dumps(st, indent=1))
        else:
            for k in ("slack", "jira", "database", "git_host"):
                if k in st:
                    print("%-8s %s: %s" % (k, st[k]["status"], st[k]["detail"]))
        return 0
    if cmd == "add-slack":
        res = add_slack(_opt(rest, "--client-id"), _opt(rest, "--callback-port"))
        if as_json:
            print(json.dumps(res, indent=1))
        else:
            print("\n".join(res["steps"] + ([res["error"]] if res.get("error") else [])))
            if res.get("sign_in"):
                print("One-time sign-in:\n" + "\n".join("  %d. %s" % (i + 1, s) for i, s in enumerate(res["sign_in"])))
        return 0 if res["ok"] else 1
    if cmd == "slack-user":
        pos = [a for a in rest if not a.startswith("--")]
        return slack_user(pos[0] if pos else None)
    if cmd == "scheduler":
        from . import scheduler
        res = scheduler.repair(common.load_config()) if "--repair" in rest else scheduler.status(common.load_config())
        print(json.dumps(res, indent=1) if as_json else res["detail"])
        return 0 if res.get("ok", res.get("installed")) else 1
    if cmd == "use-database":
        pos = [a for a in rest if not a.startswith("--")]
        if not pos:
            print("setup use-database <server>", file=sys.stderr)
            return 2
        res = use_database(pos[0], force="--force" in rest)
        print(json.dumps(res, indent=1) if as_json else res["detail"])
        return 0 if res["ok"] else 1
    if cmd == "use-jira":
        proj = _opt(rest, "--project")
        pos = [a for a in rest if not a.startswith("--") and a != proj]
        if not pos:
            print("setup use-jira <server> [--project <path>] [--force]", file=sys.stderr)
            return 2
        res = use_jira(pos[0], project=proj, force="--force" in rest)
        print(json.dumps(res, indent=1) if as_json else res["detail"])
        return 0 if res["ok"] else 1
    if cmd == "use-git-host":
        pos = [a for a in rest if not a.startswith("--")]
        prov = _opt(rest, "--provider")
        pos = [a for a in pos if a != prov]
        if not pos:
            print("setup use-git-host <server> [--provider azure-devops|github]", file=sys.stderr)
            return 2
        res = use_git_host(pos[0], provider=prov, force="--force" in rest)
        print(json.dumps(res, indent=1) if as_json else res["detail"])
        return 0 if res["ok"] else 1
    if cmd == "slack-test":  # one short DM to yourself; touches no worklog or timesheet state
        from . import slack
        text = "Chitragupta test message: Slack is connected (sent %s)." % common.now().strftime("%Y-%m-%d %H:%M")
        res = slack.send(common.load_config(), text, {})
        print("sent" if res.get("ok") else "not sent: %s" % res.get("error"))
        return 0 if res.get("ok") else 1
    if cmd == "jira-worklog-post":
        pos = [a for a in rest if not a.startswith("--")]
        if len(pos) != 1 or pos[0] not in ("on", "dashboard", "off"):
            print("setup jira-worklog-post on|dashboard|off", file=sys.stderr)
            return 2
        if not os.path.isfile(common.wl("config.json")):
            print("Chitragupta isn't set up yet (no %s)" % common.wl("config.json"), file=sys.stderr)
            return 1
        from . import configstore, jirapost
        configstore.update({jirapost.SETTING: pos[0] != "off", jirapost.DASHBOARD_SETTING: pos[0] == "dashboard"}, "setup")
        print("Posting reviewed Jira worklogs is %s." % {
            "on": "enabled only for the typed /cg:worklog-post command",
            "dashboard": "enabled for Worklog > Day > Review for Jira and the typed /cg:worklog-post command",
            "off": "off for the dashboard and the typed command"}[pos[0]])
        return 0
    if cmd == "pr-policy":
        pos = [a for a in rest if not a.startswith("--")]
        if not os.path.isfile(common.wl("config.json")):
            print("Chitragupta isn't set up yet (no %s)" % common.wl("config.json"), file=sys.stderr)
            return 1
        res = set_policy(pos[0]) if pos else {"ok": True, "detail": policy_line(common.load_config())}
        print(res["detail"], file=sys.stdout if res["ok"] else sys.stderr)
        return 0 if res["ok"] else 2
    if cmd == "reminders":
        pos = [a for a in rest if not a.startswith("--")]
        if not pos or pos[0] not in ("on", "off"):
            print("setup reminders on|off", file=sys.stderr)
            return 2
        path = common.wl("config.json")
        if not os.path.isfile(path):
            print("Chitragupta isn't set up yet (no %s)" % path, file=sys.stderr)
            return 1
        from . import configstore
        configstore.update({"reminders.mcp": pos[0] == "on"}, "setup")
        print("weekly reminder to connect Slack/Jira: %s" % pos[0])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass  # pythonw has no console
    sys.exit(main(sys.argv[1:]))
