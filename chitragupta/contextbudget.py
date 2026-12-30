"""Small local measurements for the context budget page.

One atomic append per observed operation. No prompt, argument, result, path, ticket
or session is copied to the cache. The existing spend ledger remains the
authority for model totals and limits.
"""
import datetime as dt
import json
import os
import re
import stat

from . import common
from .safety import mcp, paths

BYTES_PER_TOKEN = 4
# Many job names end in a ticket, project, provider or run id. Only the
# following fixed operation names may survive, including in recent calls.
MCP_JOBS = ("jira-card", "jira-completions", "jira-active", "jira-worklog-tickets", "jira-user",
            "jira-versions", "jira-release-scope", "jira-evening", "jira-worklog-check", "jira-worklog-post",
            "database-schema", "database-trace", "database-linkmap", "database-discovery", "db-trace", "git-host-prs")
MODEL = frozenset(("extract", "extract_delta", "consolidate", "brief", "curate", "supersede",
                   "worklog_condense", "dbflow", "dbflow_explain", "mcp", "companion_plan",
                   "companion_improve", "companion_continuation", "companion_verification", "other", *MCP_JOBS))
CLI = frozenset(("ticket", "today", "search", "progress", "timesheet", "branch", "branches", "graph", "db", "trace"))
RETRIEVAL = mcp.OWN_MCP_TOOLS | {"session_start", "ticket_recall", "debug", "knowledge"} | {"cli_" + op for op in CLI}
# Only generated file names. Never stat a path supplied by a tool or prompt.
_TICKET = re.compile(r"[A-Z][A-Z0-9]{1,9}-[0-9]{1,6}")
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_MAX_FILES = 24


def folder():
    return common.wl("cache", "context-budget-v1")


def path(day):
    return os.path.join(folder(), day + ".jsonl")


def _append(day, op, first, second):
    if (_DAY.fullmatch(day) and (op in RETRIEVAL or op in MODEL) and type(first) is int
            and (second is None or type(second) is int)):
        common.append_line(path(day), json.dumps([common.now_iso(), op, first, second], separators=(",", ":")))


def model_sample(day, purpose, tokens_in, tokens_out, job=""):
    """Capture the call at completion, before a worker batches it into health."""
    try:
        if purpose == "mcp":
            purpose = next((op for op in MCP_JOBS if job == op or job.startswith(op + "-")), "mcp")
        _append(day, purpose if purpose in MODEL else "other", tokens_in, tokens_out)
    except Exception:  # noqa: BLE001 - optional metrics never affect accounting
        pass


def _tokens(nbytes):
    return (nbytes + BYTES_PER_TOKEN - 1) // BYTES_PER_TOKEN


def _ticket(key, name="README.md"):
    if isinstance(key, str) and _TICKET.fullmatch(key):
        return common.hp("tickets", key, name)


def _daily(day):
    if _DAY.fullmatch(day):
        return common.hp("daily", day[:4], day[5:7], day + ".md")


def _baseline(files):
    """All or nothing. Only count a document once within one answer."""
    unique = set(files)
    if not unique or None in unique or len(unique) > _MAX_FILES:
        return None
    total = 0
    root = os.path.realpath(common.home())
    for name in unique:
        try:
            if os.path.commonpath([root, os.path.realpath(name)]) != root:
                return None
            st = os.stat(name, follow_symlinks=False)
        except (OSError, ValueError):
            return None
        if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= 64 * 1024 * 1024:
            return None
        total += _tokens(st.st_size)
    return total


def _record(cfg, op, text, files):
    if text and op in RETRIEVAL:
        used = _tokens(len(text.encode("utf-8")))
        _append(common.workday(common.now(), cfg), op, used, _baseline(files))


def hint(cfg, op, text, tickets):
    """Called only after the full-capture gate, for actual additionalContext."""
    try:
        _record(cfg, op, text, [_ticket(key) for key in tickets])
    except Exception:  # noqa: BLE001 - a missing metric must never suppress a hook
        pass


def _result_text(response):
    """Claude Code can pass the tool's text, content blocks or the MCP result."""
    if isinstance(response, dict):
        if response.get("isError") or response.get("is_error"):
            return ""
        response = response.get("content", response.get("text"))
    if isinstance(response, list):
        return "\n".join(block["text"] for block in response if isinstance(block, dict)
                         and block.get("type") == "text" and isinstance(block.get("text"), str))
    return response if isinstance(response, str) else ""


def _search_files(text, op):
    """Recognise only the worklog's own citations in the returned page."""
    prefix = common.hp("tickets") + os.sep
    for line in text.splitlines():
        if op == "knowledge":
            if " · " not in line:
                continue
            ref = line.rsplit(" · ", 1)[-1]
        else:
            marker = "  file: " if op == "cli_search" else "  "
            if not line.startswith(marker):
                continue
            ref = line[len(marker):]
        if ref.startswith(prefix):
            parts = ref[len(prefix):].split(os.sep)
            if len(parts) == 2 and parts[1] in ("README.md", "queries.md", "requests.md", "db-flow.md"):
                yield _ticket(*parts)


def _sources(op, args, text):
    # A series of pages is not a series of avoided full reads. Avoid crediting
    # even its first page. All pages still count toward returned context.
    if args.get("page") not in (None, "", 1, "1") or "… more: page=" in text:
        return []
    if op == "search" and (args.get("offset") not in (None, "", 0, "0") or "\nMore matches with offset=" in text):
        return []
    if op == "cli_search" and (args.get("offset") not in (None, "0") or "\nContinue with --offset " in text):
        return []
    if op == "get_ticket" and not args.get("section"):
        key = str(args.get("key") or "").strip().upper()
        return [_ticket(key)] if text.startswith("# " + key + " —") else []
    if op in ("get_day", "cli_today") and text.startswith("# ") and " tracked" in text[:90]:
        return [_daily(text[2:12])]
    if op in ("search", "knowledge", "cli_search"):
        return _search_files(text, op)
    if op == "cli_ticket" and text.startswith("# ") and "\nFiles:" in text:
        return [_ticket(text[2:].split()[0])]
    return []


def post_tool(cfg, inp):
    """Observe Chitragupta reads from PostToolUse. The MCP server stays read-only."""
    try:
        tool = inp.get("tool_name") or ""
        args = inp.get("tool_input") or {}
        response = inp.get("tool_response")
        if tool in ("Bash", "PowerShell"):
            argv = mcp.helper_args(args.get("command")) or []
            if len(argv) < 2 or argv[0] != "cli" or argv[1] not in CLI:
                return
            if isinstance(response, dict):
                if response.get("interrupted") or response.get("exitCode") or response.get("exit_code"):
                    return
                response = response.get("stdout")
            op = "cli_" + argv[1]
            if op == "cli_search":
                args = {}
                for i, arg in enumerate(argv[2:], 2):
                    if arg == "--offset" and i + 1 < len(argv):
                        args["offset"] = argv[i + 1]
                    elif arg.startswith("--offset="):
                        args["offset"] = arg.split("=", 1)[1]
        else:
            server, op = mcp.split_tool(tool)
            if server != mcp.OWN_MCP_SERVER or mcp.own_mcp_reason(op, inp.get("mcp_server")):
                return
            if op == "search" and args.get("type") == "knowledge":
                op = "knowledge"
        text = _result_text(response)
        if text and not text.startswith("No page "):
            _record(cfg, op, text, _sources(op, args, text))
    except Exception:  # noqa: BLE001 - malformed payload, unavailable cache, etc.
        pass


def prune(today):
    from .modelbudget import KEEP_DAYS
    oldest = (dt.date.fromisoformat(today) - dt.timedelta(days=KEEP_DAYS - 1)).isoformat()
    try:
        for name in os.listdir(folder()):
            if name.endswith(".jsonl") and _DAY.fullmatch(name[:-6]) and name[:-6] < oldest:
                try:
                    paths.delete(os.path.join(folder(), name))
                except OSError:
                    pass
    except OSError:
        pass
