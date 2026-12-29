"""Resolve configured MCP servers and tool names and maintain their read allowlists."""
import json
import os

from . import common
from .safety import claude as builder
from .safety.mcp import CONNECTIONLESS_DEFAULT


def mcp_dir():
    return common.wl("mcp")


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
