# Roadmap

v0.4.0 brings settings and actions to the dashboard, the DB map, past days, a persistent search index, a read-only MCP server, the exact 20:00 preview, team sharing, PR data through a Git host's MCP, base-branch relations and the background job on macOS and Linux. Later:

- **Live hook checks.** Run the [capture and guard checks](scheduling.md#check-the-plugin-hooks) in a real Claude Code session on each operating system after a launcher change.
- **Official Atlassian remote MCP support.** Jira jobs need the `mcp-atlassian` server. The official remote server, and the claude.ai Atlassian connector, are detected but reported as unsupported.
- **Better free-text name redaction.** Names in labelled fields are masked; names written into prose are not reliably masked yet.
- **Per-server MCP response times.** `claude mcp list` reports one time for the whole check.
- **Fix buttons on Setup** and a Slack test message from the dashboard.
