# Chitragupta

**Chitragupta** (`cg`) turns coding sessions in Claude Code, local Codex and Gemini CLI into one searchable worklog on your computer. It writes daily notes, drafts standup updates and groups findings, queries and test results by ticket.

Suppose you investigated a checkout timeout in Codex yesterday. Today, ask Claude *“What caused the timeout on ABC-1001, and which tests did we run?”* Claude can look up the recorded findings, or you can open the ticket in the local dashboard.

[Supported platforms](#supported-platforms) · [Install](#install) · [Verify setup](#verify-setup) · [Dashboard](#dashboard) · [Commands](#commands) · [Privacy](#privacy) · [Troubleshooting](#troubleshooting) · [Uninstall](#uninstall)

## Supported platforms

Chitragupta runs on **Windows, macOS and Linux**. For all assistants, [install the Claude Code plugin](#install) and run `/cg:setup` once on the computer where your assistant runs. This installs the shared runtime. Choose **yes** for the background job to process sessions automatically. Only Claude Code provides the `/cg:` commands.

| Assistant | Record new work | Look up saved work | Setup |
| --- | --- | --- | --- |
| Claude Code | Plugin hooks | Automatic recall and built-in MCP tools | [Install the plugin](#install) |
| OpenAI Codex (local) | Optional command hooks | Automatic ticket recall with hooks, optional MCP tools | [Connect Codex](#codex) |
| Gemini CLI | Optional command hooks | Automatic ticket recall with hooks, optional MCP tools | [Connect Gemini CLI](#gemini-cli) |
| GitHub Copilot in VS Code, Cursor and other local stdio MCP clients | No capture through MCP | Read-only tools | [Configure MCP](#other-mcp-clients) |
| Custom editors and scripts | Send v1 JSON Lines | Read the returned ticket context | [Connect an editor](#custom-editors-and-scripts) |

## Install

Already ran `/cg:setup`? Skip to [Codex](#codex), [Gemini CLI](#gemini-cli), [other MCP clients](#other-mcp-clients) or [custom editors](#custom-editors-and-scripts). You can start without Jira, Slack, a database or a ticket number.

### 1. Check your tools

Run `claude --version` and `git --version` in a terminal. You need [Claude Code](https://code.claude.com/docs/en/quickstart) 2.1.295 or newer for the safety checks, [Git](https://git-scm.com/install/) and [Python](https://www.python.org/downloads/) 3.10 or newer. The runtime uses only the Python standard library.

| Operating system | Check Python | [Background processing](docs/scheduling.md) |
| --- | --- | --- |
| Windows (PowerShell, with [Git Bash](https://gitforwindows.org/) installed) | `py -3 --version` | Task Scheduler with a Startup fallback |
| macOS | `python3 --version` | launchd |
| Linux | `python3 --version` | systemd user timer or a running cron service with `crontab` |

If a command is missing, install the tool and open a new terminal. On macOS and Linux, if your Python 3.10+ executable is `python`, substitute it for `python3` in all examples, including hook commands.

### 2. Install the plugin in your terminal

```sh
claude plugin install cg --marketplace omkarjadhav-10/chitragupta
```

Run `claude plugin list`. Look for **`cg@chitragupta`** with status **enabled**.

<details>
<summary>Other ways to install</summary>

To add the marketplace and install the plugin separately, run these two commands in your terminal.

```sh
claude plugin marketplace add omkarjadhav-10/chitragupta
claude plugin install cg@chitragupta
```

If you already have Claude Code open, you can instead type `/plugin install cg --marketplace omkarjadhav-10/chitragupta` there. Start a new session after installing.

</details>

### 3. Finish setup in Claude Code

Open a terminal in a Git project you work on. Run `claude` and sign in if prompted. **Type commands that start with `/` inside Claude Code.** Recording starts only after you finish setup.

```text
/cg:setup
```

For a first install, you can use the choices below. Background summaries can use Claude tokens even if you skip all optional connections. [See what gets recorded](#privacy).

| Setup asks about | What to choose |
| --- | --- |
| Data home | Accept `%USERPROFILE%\Chitragupta` on Windows or `~/Chitragupta` on macOS and Linux. This folder holds your notes and settings. |
| Ticket prefixes | For a ticket like `ABC-1001`, enter `ABC`. Leave this empty if you work without tickets. |
| Repositories and Bruno collections | Confirm the projects you want to watch for Git activity. Skip Bruno if you don’t use it to test APIs. |
| Scheduled job | Choose **yes**. It processes captured sessions every five minutes. |
| GitHub remote and integrations | Leave the remote blank and skip [optional connections](#optional-connections). You can add them later. |
| Developer profile | Confirm only your own accounts and Git email addresses, or skip this for now. |

Setup installs a background copy of Chitragupta in `~/.chitragupta` and a recall skill in `~/.claude/skills/chitragupta`. It backs up an existing `~/.claude/CLAUDE.md` before adding instructions for Claude.

## Verify setup

Type `/exit` in Claude Code, then run `claude` again in your project so the recall skill loads.

1. Run `/cg:doctor`. Look for **Safety** marked **enforced**. An empty worklog and disconnected optional services are normal on a new install.
2. Run `/cg:dashboard`. Your browser should open **Today** at `http://127.0.0.1:7419/` by default.
3. Ask Claude a regular project question, such as *“Where does this project handle timeouts?”* If you use tickets, include the key in your prompt or branch name.
4. After the next background run, usually within five minutes, run `/cg:today`. You should see an estimate of your time. Your daily note is in `daily/YYYY/MM/YYYY-MM-DD.md` inside the data home. If it’s still empty, [check the background job](#troubleshooting).

**Working without a ticket?** Try `/cg:log task: call Review the refund flow`. The request appears immediately in [More → Task inbox](docs/images/dashboard-work-inbox.png). Saving a request adds no time and sends nothing to Jira. [Learn about unassigned work](docs/worklog-planning.md#unassigned-work).

## Connect another assistant

Complete [setup in Claude Code](#install) first. Choose either connection or both.

- **Hooks** record new activity and bring back a saved ticket summary when you start on its branch or switch tickets in a prompt.
- **Model Context Protocol (MCP)** lets you ask for saved work on demand. Adding the [read-only server](docs/mcp.md) alone leaves session recording off in that client.

Use the same local account as the installation. If you changed the runtime folder, adjust the path to `run.py` in every command. When editing JSON, **keep your existing settings**. If an event already exists, append the Chitragupta handler to its array only once. Review [what gets recorded and shared](#privacy) before connecting an assistant.

### Codex

After [Claude Code setup](#install), run `codex --version` in a terminal to check the CLI. The [command hooks](https://developers.openai.com/codex/hooks/) below run in local Codex sessions only.

**To record sessions**, create or edit `$CODEX_HOME/hooks.json` (by default `~/.codex/hooks.json` or `%USERPROFILE%\.codex\hooks.json`). Merge the hooks for your OS with any existing entries.

<details>
<summary>Codex hooks for Windows</summary>

Replace `C:/Users/you` in all five commands with your Windows profile path. Keep the forward slashes.

```json
{
  "hooks": {
    "SessionStart": [{
      "hooks": [{"type": "command", "command": "py -3 -I \"C:/Users/you/.chitragupta/runtime/run.py\" hook codex", "timeout": 3}]
    }],
    "UserPromptSubmit": [{
      "hooks": [{"type": "command", "command": "py -3 -I \"C:/Users/you/.chitragupta/runtime/run.py\" hook codex", "timeout": 3}]
    }],
    "PostToolUse": [{
      "matcher": "^(Bash|PowerShell|apply_patch|exec_command|Read|Edit|Write|mcp__.*)$",
      "hooks": [{"type": "command", "command": "py -3 -I \"C:/Users/you/.chitragupta/runtime/run.py\" hook codex", "timeout": 3}]
    }],
    "Stop": [{
      "hooks": [{"type": "command", "command": "py -3 -I \"C:/Users/you/.chitragupta/runtime/run.py\" hook codex", "timeout": 3}]
    }],
    "SessionEnd": [{
      "hooks": [{"type": "command", "command": "py -3 -I \"C:/Users/you/.chitragupta/runtime/run.py\" hook codex", "timeout": 3}]
    }]
  }
}
```

</details>

<details>
<summary>Codex hooks for macOS or Linux</summary>

```json
{
  "hooks": {
    "SessionStart": [{
      "hooks": [{"type": "command", "command": "python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook codex", "timeout": 3}]
    }],
    "UserPromptSubmit": [{
      "hooks": [{"type": "command", "command": "python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook codex", "timeout": 3}]
    }],
    "PostToolUse": [{
      "matcher": "^(Bash|PowerShell|apply_patch|exec_command|Read|Edit|Write|mcp__.*)$",
      "hooks": [{"type": "command", "command": "python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook codex", "timeout": 3}]
    }],
    "Stop": [{
      "hooks": [{"type": "command", "command": "python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook codex", "timeout": 3}]
    }],
    "SessionEnd": [{
      "hooks": [{"type": "command", "command": "python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook codex", "timeout": 3}]
    }]
  }
}
```

</details>

Restart Codex. Open `/hooks` in the CLI or **Settings → Hooks** in the desktop app, review the Chitragupta commands and trust them. Start a new session to [check capture](#check-the-connection).

**To look up saved work**, add [MCP tools](https://developers.openai.com/codex/mcp/) by running the block for your OS in a terminal.

Windows PowerShell

```powershell
codex mcp add chitragupta -- py -3 -I "$env:USERPROFILE\.chitragupta\runtime\run.py" mcp
codex mcp list
```

macOS or Linux

```sh
codex mcp add chitragupta -- python3 -I "$HOME/.chitragupta/runtime/run.py" mcp
codex mcp list
```

### Gemini CLI

After [Claude Code setup](#install), run `gemini --version` in a terminal to check the CLI.

**To record sessions**, merge the [Gemini hooks](https://geminicli.com/docs/hooks/) for your OS into `~/.gemini/settings.json` (Windows `%USERPROFILE%\.gemini\settings.json`). Keep any existing entries.

<details>
<summary>Gemini CLI hooks for Windows</summary>

Replace `C:/Users/you` in all five commands with your Windows profile path. Keep the forward slashes.

```json
{
  "hooks": {
    "SessionStart": [{
      "hooks": [{"type": "command", "command": "py -3 -I \"C:/Users/you/.chitragupta/runtime/run.py\" hook gemini", "timeout": 3000, "name": "cg-SessionStart"}]
    }],
    "BeforeAgent": [{
      "hooks": [{"type": "command", "command": "py -3 -I \"C:/Users/you/.chitragupta/runtime/run.py\" hook gemini", "timeout": 3000, "name": "cg-BeforeAgent"}]
    }],
    "AfterTool": [{
      "matcher": "^(read_file|write_file|replace|run_shell_command|mcp_.*)$",
      "hooks": [{"type": "command", "command": "py -3 -I \"C:/Users/you/.chitragupta/runtime/run.py\" hook gemini", "timeout": 3000, "name": "cg-AfterTool"}]
    }],
    "AfterAgent": [{
      "hooks": [{"type": "command", "command": "py -3 -I \"C:/Users/you/.chitragupta/runtime/run.py\" hook gemini", "timeout": 3000, "name": "cg-AfterAgent"}]
    }],
    "SessionEnd": [{
      "hooks": [{"type": "command", "command": "py -3 -I \"C:/Users/you/.chitragupta/runtime/run.py\" hook gemini", "timeout": 3000, "name": "cg-SessionEnd"}]
    }]
  }
}
```

</details>

<details>
<summary>Gemini CLI hooks for macOS or Linux</summary>

```json
{
  "hooks": {
    "SessionStart": [{
      "hooks": [{"type": "command", "command": "python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook gemini", "timeout": 3000, "name": "cg-SessionStart"}]
    }],
    "BeforeAgent": [{
      "hooks": [{"type": "command", "command": "python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook gemini", "timeout": 3000, "name": "cg-BeforeAgent"}]
    }],
    "AfterTool": [{
      "matcher": "^(read_file|write_file|replace|run_shell_command|mcp_.*)$",
      "hooks": [{"type": "command", "command": "python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook gemini", "timeout": 3000, "name": "cg-AfterTool"}]
    }],
    "AfterAgent": [{
      "hooks": [{"type": "command", "command": "python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook gemini", "timeout": 3000, "name": "cg-AfterAgent"}]
    }],
    "SessionEnd": [{
      "hooks": [{"type": "command", "command": "python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook gemini", "timeout": 3000, "name": "cg-SessionEnd"}]
    }]
  }
}
```

</details>

Restart Gemini CLI and open `/hooks panel`. Check that all five `cg-` hooks are enabled, then [check capture](#check-the-connection).

**To look up saved work**, add [MCP tools](https://geminicli.com/docs/tools/mcp-server/) for your user account by running the block for your OS in a terminal.

Windows PowerShell

```powershell
gemini mcp add --scope user chitragupta py -- -3 -I "$env:USERPROFILE\.chitragupta\runtime\run.py" mcp
gemini mcp list
```

macOS or Linux

```sh
gemini mcp add --scope user chitragupta python3 -- -I "$HOME/.chitragupta/runtime/run.py" mcp
gemini mcp list
```

### Other MCP clients

After [setup](#install), merge the `chitragupta` entry below into the `mcpServers` object in your local client’s user settings. This gives the client read-only access to your worklog.

| Client | User configuration |
| --- | --- |
| [GitHub Copilot in VS Code](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) | `~/.copilot/mcp-config.json` or `$COPILOT_HOME/mcp-config.json` if set. To limit access to three lookup tools, add `"tools": ["get_day", "get_ticket", "search"]` inside `chitragupta`. |
| [Cursor](https://cursor.com/docs/context/mcp) | `~/.cursor/mcp.json` |

Replace `/home/you` with your **absolute home directory** (for example, `/Users/you` on macOS). On Windows, substitute your profile path and use `"command": "py"` and `"args": ["-3", "-I", "C:/Users/you/.chitragupta/runtime/run.py", "mcp"]`.

```json
{
  "mcpServers": {
    "chitragupta": {
      "type": "stdio",
      "command": "python3",
      "args": ["-I", "/home/you/.chitragupta/runtime/run.py", "mcp"]
    }
  }
}
```

If your client uses a different settings format, enter the same command and arguments as a local **stdio** server. The dashboard URL is for your browser only. Restart the client and [check the connection](#check-the-connection).

### Custom editors and scripts

To record activity from an editor with no built-in adapter, have your integration launch the following command and send [v1 JSON Lines](docs/assistants.md#other-assistants-and-the-v1-event-format) on standard input.

| System | Command |
| --- | --- |
| Windows PowerShell | `py -3 -I "$env:USERPROFILE\.chitragupta\runtime\run.py" hook event` |
| macOS or Linux | `python3 -I "$HOME/.chitragupta/runtime/run.py" hook event` |

Replace `/work/shop` with an existing absolute project path and keep the same `session_id` throughout the session.

```jsonl
{"version":1,"assistant":"editor","session_id":"s1","cwd":"/work/shop","event":"session-start"}
```

Read one reply per line. A `context` field contains saved ticket text and `{}` means there’s no context to display.

### Check the connection

- **Hooks** · Ask a question in a tracked project, such as *“Where do we handle checkout timeouts?”* Include a real ticket key if you use one. After the next background run (usually within five minutes), check **Worklog → Day** in the [dashboard](#dashboard). A new ticket may have no summary yet.
- **MCP** · In a new session, check for `chitragupta` in the tool list (`/mcp` in Codex or Gemini CLI). Ask *“Use Chitragupta’s `get_day` tool to show today’s work.”* An empty day is valid on a fresh install.

## Dashboard

![Today with a suggested pull request and two next steps](docs/images/dashboard-today.png)

**Today** suggests what to work on next. **Tickets** brings together the plan, changes and evidence for each task. **Worklog** lets you review estimated time by day, week or month and export a CSV. **History** shows recorded ticket time, active days and completed tickets across your worklog.

Use **Ctrl+K** or **⌘K** to find a ticket or page. Press **?** for shortcuts. The [dashboard tour](docs/dashboard-navigation.md) shows how to explore the [ticket map](docs/dashboard.md#my-ticket-map), [recurring bugs](docs/dashboard.md#engineering-insights) and [token usage](docs/dashboard.md#context-budget).

## Commands

Type these in Claude Code. Replace `ABC-1001` with a ticket you’ve worked on.

| Task | Command |
| --- | --- |
| Review today’s activity and preview the evening update | `/cg:today` |
| Find an earlier investigation | `/cg:search checkout timeout` |
| Read a ticket’s findings, requests and fixes | `/cg:ticket ABC-1001` |
| See where a planned task stopped | `/cg:resume ABC-1001` |
| Review a week of estimated hours | `/cg:timesheet week` |
| Check a Jira draft before posting | `/cg:worklog` |
| Pause recording, check its state or start it again | `/cg:pause`, `/cg:pause status`, `/cg:pause resume` |

You can also ask *“Draft my standup from yesterday’s work”* or *“Which tickets touched the orders table?”* Claude can search your notes through the [read-only worklog tools](docs/mcp.md).

<details>
<summary>More commands for planning, debugging, delivery and sharing</summary>

| Command | What it does |
| --- | --- |
| `/cg:plan` | Show the [daily planner](docs/companion.md) and suggested next steps. |
| `/cg:graph ABC-1001` | Trace [requirements to code, tests and releases](docs/evidence-graph.md). |
| `/cg:progress week` | Review [your commits, pull requests and completed tickets](docs/progress.md). |
| `/cg:branches ABC-1001` | Check [branches and pull requests](docs/branch-tracking.md). Omit the key for the [release overview](docs/releases.md). |
| `/cg:check ABC-1001` | Refresh delivery checks for the ticket. |
| `/cg:branch link <repo> <branch> ABC-1001` | Link a branch to a ticket in the worklog. |
| `/cg:trace ABC-1001` | Review the ticket’s database changes and available QA examples. |
| `/cg:db table shop.orders` | Inspect [saved database evidence](docs/database.md) for a table. |
| `/cg:ticket ABC-1001 --export` | Save the ticket as a single HTML file. |
| `/cg:share ABC-1001` | Preview a [redacted bundle](docs/sharing.md) before sharing it. |
| `/cg:log 1h on ABC-1001 at 10:00: team meeting` | Add a meeting to the local draft. |
| `/cg:dashboard health` | Open diagnostics in the browser. |
| `/cg:setup` | Reconfigure or repair the installation while keeping recorded work. |

</details>

## Optional connections

Run `/cg:setup` again when you’re ready to connect a service.

- **[Jira](docs/install.md#connecting-jira-optional)** uses `mcp-atlassian` to read ticket details and time already logged. Posting is off by default. Run `/cg:setup jira-worklog-post dashboard` to [review and post one entry at a time](docs/worklog-planning.md#posting-reviewed-worklogs-to-jira) from **Worklog → Day → Review for Jira**. You can also review a draft with `/cg:worklog` and type `/cg:worklog-post <day> <hash>` yourself.
- **[Slack](docs/install.md#connecting-slack-optional)** sends the evening worklog to you as a direct message, by default at 20:00.
- **[Database](docs/install.md#connecting-a-database-mcp-optional)** adds schema details and read-only QA examples through a database server that supports the Model Context Protocol (MCP).
- **[Private GitHub repository](docs/privacy.md#what-is-pushed)** syncs redacted daily notes and supporting Git files. Raw session events, ticket folders and configuration stay out of the sync.

## Privacy

- **Control what gets recorded.** Chitragupta saves redacted prompts, tool inputs and assistant replies locally. It can also read recent Claude Code transcripts to recover missed events. [Other assistants](docs/assistants.md) supply live events only. Capture can include projects outside the watched Git repositories. Add an empty `.worklog-ignore` file to exclude a folder and its subfolders, or [limit capture to specific paths](docs/configuration.md#core).
- **Check what reaches a model.** Background jobs can send redacted excerpts from any connected assistant to Claude through `claude -p`. An assistant can send recalled notes and MCP results to its own model. Optional [Gemini reviews](docs/companion.md#gemini-decision-1) send selected task information to Google.
- **Check repository access.** Chitragupta can fetch remote branch updates. It leaves your source files, working branch and pull requests unchanged.
- **Review notes before sharing.** Masking can miss names in free text. Keep your data home private.

Read the [privacy guide](docs/privacy.md) and [safety rules](docs/safety.md) for the full details.

## Troubleshooting

| Symptom | What to try |
| --- | --- |
| `/cg:setup` is missing | Run `/plugin` in Claude Code, enable `cg` and start a fresh session. |
| Codex or Gemini can read notes but new work is missing | Check the [Codex](#codex) or [Gemini CLI](#gemini-cli) hooks separately. Verify the path to `run.py` in each command, especially on Windows. Restart the client and check `/hooks` in Codex or `/hooks panel` in Gemini CLI. |
| `claude` or Python is missing | Repeat the [version checks](#1-check-your-tools) in a new terminal. On Windows, check that Git Bash and the `py` launcher are installed. |
| Setup can’t find Claude Code | On macOS or Linux run `command -v claude`. On Windows use `where.exe claude`. Check the [executable path](docs/install.md#the-claude-path-the-scheduled-task-needs) and rerun `/cg:setup`. |
| Linux reports no scheduler | Sign in to a session with a systemd user manager, or install and start your distribution’s cron service. Confirm that `command -v crontab` prints a path if you use cron. |
| Activity is missing after five minutes | Check `/cg:pause status`. If paused, run `/cg:pause resume`. Otherwise, check for a `.worklog-ignore` file and run `/cg:doctor`. If the [background job](docs/scheduling.md) is missing, rerun `/cg:setup` and choose **yes** for the job. |
| The browser doesn’t open | Paste the address printed by `/cg:dashboard` into your browser on the same computer. If the port is busy, check [dashboard settings](docs/dashboard.md#configuration). |

For a support request, use **Copy diagnostics** on the dashboard’s **Setup** or **Health** page. [See what the report contains](docs/first-task.md#a-bug-report-without-private-data).

## Update

Run `claude plugin update cg@chitragupta` in your terminal. Start a new Claude Code session, run `/cg:setup` to refresh the runtime and recall skill, then restart Claude Code.

## Uninstall

To **disconnect one assistant**, remove its Chitragupta hook entries. If you added MCP, run `codex mcp remove chitragupta` or `gemini mcp remove --scope user chitragupta` in a terminal, or remove the `chitragupta` server entry from your editor’s settings. Restart the client.

To **uninstall the shared runtime and plugin**, disconnect any other assistants first and close your Claude Code sessions. Run the block for your system in a terminal. **Your notes, tickets, settings and backups are kept.**

**Windows PowerShell**

```powershell
py -3 "$env:USERPROFILE\.chitragupta\runtime\run.py" dashboard stop
py -3 "$env:USERPROFILE\.chitragupta\runtime\run.py" uninstall
claude plugin uninstall cg@chitragupta
```

**macOS or Linux**

```sh
python3 "$HOME/.chitragupta/runtime/run.py" dashboard stop
python3 "$HOME/.chitragupta/runtime/run.py" uninstall
claude plugin uninstall cg@chitragupta
```

If you used `python` in step 1, use it in place of `python3` here. If you never ran setup, only the final command is needed.

## Docs

- **Get started** · [Installation](docs/install.md) · [Coding assistants](docs/assistants.md) · [Your first task](docs/first-task.md) · [Configuration](docs/configuration.md) · [Dashboard](docs/dashboard.md)
- **Explore your work** · [Search](docs/search.md) · [Smart debugging](docs/debugging.md) · [Session plans](docs/session-plans.md) · [Verification](docs/verification-scope.md)
- **Contribute** · [Learning guide](docs/learning-guide.md) · [Architecture](docs/architecture.md) · [Design](docs/design.md) · [Development](docs/development.md) · [Roadmap](docs/roadmap.md) · [Changelog](CHANGELOG.md)

## License

[MIT](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
