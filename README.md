# Chitragupta

**Chitragupta** (`cg`) is a Claude Code plugin that turns your coding sessions into a searchable worklog on your computer. It writes daily notes, drafts standup updates and groups findings, queries and test results by ticket.

Suppose you spent yesterday investigating a checkout timeout. Today, ask Claude *“What caused the timeout on ABC-1001, and which tests did we run?”* Claude can look up the recorded findings, or you can open the ticket in the local dashboard.

[Install](#install) · [Verify setup](#verify-setup) · [Dashboard](#dashboard) · [Commands](#commands) · [Privacy](#privacy) · [Troubleshooting](#troubleshooting) · [Uninstall](#uninstall)

### Use another coding assistant

[Connect Codex, Gemini CLI or a custom editor](docs/assistants.md) to the same worklog.
Opt-in hooks capture work and recall the current ticket across assistants. Other clients can
send versioned JSON Lines or use the read-only MCP server for lookups. Claude Code needs no changes.

## Install

You can start without Jira, Slack, a database or a ticket number. Claude Code installs the plugin directly from GitHub. The Python runtime uses only the standard library.

### 1. Check your tools

Open PowerShell on Windows or a terminal on macOS or Linux. Run the checks below. If a command is missing, install the linked tool and open a new terminal.

| Tool | Check in your terminal |
| --- | --- |
| [Claude Code](https://code.claude.com/docs/en/quickstart) 2.1.295 or newer for the built-in safety checks | `claude --version` |
| [Git](https://git-scm.com/install/) (on Windows, install [Git for Windows](https://gitforwindows.org/) with Git Bash) | `git --version` |
| [Python](https://www.python.org/downloads/) 3.10 or newer | Windows · `py -3 --version`<br>macOS or Linux · `python3 --version` |

On macOS and Linux, `python` also works if `python3` is absent. For automatic notes, Windows uses Task Scheduler and macOS uses launchd. Linux needs a systemd user session or a running cron service with `crontab`.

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

- **Control what gets recorded.** Chitragupta saves redacted prompts, tool inputs and Claude replies locally. It can also read recent Claude Code transcripts to recover missed events. Capture can include projects outside the watched Git repositories. Add an empty `.worklog-ignore` file to exclude a folder and its subfolders, or [limit capture to specific paths](docs/configuration.md#core).
- **Check what reaches a model.** Background jobs can send redacted excerpts to Claude through `claude -p`. Notes recalled into a chat become part of that conversation. Optional [Gemini reviews](docs/companion.md#gemini-decision-1) send selected task information to Google.
- **Check repository access.** Chitragupta can fetch remote branch updates. It leaves your source files, working branch and pull requests unchanged.
- **Review notes before sharing.** Masking can miss names in free text. Keep your data home private.

Read the [privacy guide](docs/privacy.md) and [safety rules](docs/safety.md) for the full details.

## Troubleshooting

| Symptom | What to try |
| --- | --- |
| `/cg:setup` is missing | Run `/plugin` in Claude Code, enable `cg` and start a fresh session. |
| `claude` or Python is missing | Repeat the [version checks](#1-check-your-tools) in a new terminal. On Windows, check that Git Bash and the `py` launcher are installed. |
| Setup can’t find Claude Code | On macOS or Linux run `command -v claude`. On Windows use `where.exe claude`. Check the [executable path](docs/install.md#the-claude-path-the-scheduled-task-needs) and rerun `/cg:setup`. |
| Linux reports no scheduler | Sign in to a session with a systemd user manager, or install and start your distribution’s cron service. Confirm that `command -v crontab` prints a path if you use cron. |
| Activity is missing after five minutes | Check `/cg:pause status`. If paused, run `/cg:pause resume`. Otherwise, check for a `.worklog-ignore` file and run `/cg:doctor`. If the [background job](docs/scheduling.md) is missing, rerun `/cg:setup` and choose **yes** for the job. |
| The browser doesn’t open | Paste the address printed by `/cg:dashboard` into your browser on the same computer. If the port is busy, check [dashboard settings](docs/dashboard.md#configuration). |

For a support request, use **Copy diagnostics** on the dashboard’s **Setup** or **Health** page. [See what the report contains](docs/first-task.md#a-bug-report-without-private-data).

## Update

Run `claude plugin update cg@chitragupta` in your terminal. Start a new Claude Code session, run `/cg:setup` to refresh the runtime and recall skill, then restart Claude Code.

## Uninstall

Close your Claude Code sessions. Run the block for your system in a terminal. **Your notes, tickets, settings and backups are kept.**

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

- **Get started** · [Installation](docs/install.md) · [Your first task](docs/first-task.md) · [Configuration](docs/configuration.md) · [Dashboard](docs/dashboard.md)
- **Explore your work** · [Search](docs/search.md) · [Smart debugging](docs/debugging.md) · [Session plans](docs/session-plans.md) · [Verification](docs/verification-scope.md)
- **Contribute** · [Learning guide](docs/learning-guide.md) · [Architecture](docs/architecture.md) · [Design](docs/design.md) · [Development](docs/development.md) · [Roadmap](docs/roadmap.md) · [Changelog](CHANGELOG.md)

## License

[MIT](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
