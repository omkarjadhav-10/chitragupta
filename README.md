# Chitragupta

Named for Chitragupta, who keeps the record of every deed. `cg` is short for Chitragupta.

Chitragupta is a Claude Code plugin that writes your worklog for you. Hooks record what happens in your Claude Code sessions. A background task turns those records into:

- a **daily note** with a summary, a standup draft and a section for each ticket
- **ticket notes** with findings, root causes, queries, the APIs you called, saved requests you can replay, a DB-flow map and the files you produced
- a [**smart debugging assistant**](docs/debugging.md) that finds similar historical errors, root causes and applied fixes in Claude Code and on Today, with QA and test evidence where available
- a local **knowledge base** of tables, APIs, integrations and branches
- **branch tracking** per ticket: its branches and their parents, the PRs, and whether every commit reached every branch your branching strategy requires, with warnings on the ticket page, at session start, while you work and at 20:00 (see [docs/branch-tracking.md](docs/branch-tracking.md))
- **release tracking** (opt-in): the Jira release each ticket ships in, the release branch to start from and target in each repo it touches, whether its changes reached release, QA and required UAT, UAT reminders, a planning brief at session start and a monthly Releases overview (see [docs/releases.md](docs/releases.md))
- a **developer profile** that decides which commits, PRs and tickets are yours (confirmed identities only, never a display name or a guess) and a **My progress** view: today's authored commits, committed changes, PRs raised and merged, a calendar, personal records, weekly wins, a short reflection and next steps, with zero kept apart from unknown (see [docs/progress.md](docs/progress.md))
- a **Companion** for deliberate task work: a Daily Planner of your tickets, requirement baselines from Jira with their gaps named, immutable plan versions (written by you or drafted by Claude on request), an exact approved plan handed to your own Claude session as text to paste (Chitragupta never runs it), and resume / verify from recorded evidence after a restart, with coverage, progress and verification kept apart (see [docs/companion.md](docs/companion.md))
- an **evening Jira-worklog summary** (8 h laid out as Jira entries), sent to you on Slack at 20:00 if Slack is connected
- a **dashboard** on `127.0.0.1`: today (with the exact 20:00 message), any past day, tickets, timesheet, knowledge, search, team notes and settings, with a command palette, live updates and keyboard shortcuts
- a read-only **MCP server**, so Claude asks the worklog through 14 tools (`search`, `get_ticket`, `get_day`, `get_timesheet`, `get_branch_status`, `get_db_table`, `get_db_flow`, `get_db_investigation`, `get_db_impact`, `get_db_comparison`, `list_tickets`, `get_alerts`, `get_progress`, `get_graph`) instead of reading files; about 200 tokens per session with tool search (see [docs/mcp.md](docs/mcp.md))

The engine uses only the Python standard library. Plugin hooks and [background jobs](docs/scheduling.md) have launchers for Windows, macOS and Linux. Slack, Jira and a database MCP are optional. Daily notes stay local unless you configure a private GitHub remote. Companion can also send a Jira ticket and the selected plan or mapped evidence to Google for an opt-in [Gemini review](docs/companion.md#gemini-decision-1).

### Use another coding assistant

[Connect Codex, Gemini CLI or a custom editor](docs/assistants.md) to the same worklog.
Opt-in hooks capture work and recall the current ticket across assistants. Other clients can
send versioned JSON Lines or use the read-only MCP server for lookups. Claude Code needs no changes.

## Install

You need Claude Code, Python 3.10+ and Git. Use `python3` or `python` on macOS and Linux. On Windows install Git Bash and the `py` launcher.

```
claude plugin install cg --marketplace omkarjadhav-10/chitragupta
```

This one-command form needs Claude Code 2.1.292 or later. On an older version, run:

```
claude plugin marketplace add omkarjadhav-10/chitragupta
claude plugin install cg@chitragupta
```

Inside a session (Claude Code 2.1.275 or later) you can use `/plugin install cg --marketplace omkarjadhav-10/chitragupta`. If the repository is private, the install uses the git credentials you already have.

Then open a new session and run **`/cg:setup`**. Until setup has run, Chitragupta records nothing; each session shows one line: *Chitragupta isn't set up yet — run /cg:setup to finish.*

Setup asks where to keep the data home (default `%USERPROFILE%\Chitragupta`). It detects your ticket prefixes, repos and Bruno collections, then installs the background task. Finally it offers to connect Slack, Jira and a database MCP. See [docs/install.md](docs/install.md).

## Commands

| Command | What it does |
|---|---|
| `/cg:today [YYYY-MM-DD]` | Time per ticket so far today, plus a preview of tonight's Jira-worklog message (nothing is sent) |
| `/cg:share <KEY> [sections] [--level team\|public]` | Share picked sections of a ticket with your team as a redacted bundle (preview first; written only when the scan passes); `--notes` lists your team's shared notes. See [docs/sharing.md](docs/sharing.md) |
| `/cg:ticket <KEY> [--brief] [--export [--mode team\|shareable]]` | Everything recorded for a ticket: summary, root causes, time, saved requests, DB flow, artifacts, branches, file paths; `--brief` writes the ticket's brief now (one model call, none when nothing changed); `--export` saves the whole page as one HTML file |
| `/cg:branches <KEY>` | The ticket's release plan, branches, PRs, delivery check per target and alerts; without a key (or with `YYYY-MM`) the monthly release overview |
| `/cg:check [KEY]` | Fetch the watched repos and refresh branches, PRs and the delivery check now |
| `/cg:branch link\|unlink\|abandon\|restore\|strategy …` | Fix branch tracking by hand: a wrong link, an abandoned branch, a repo's or ticket's strategy; `release-map`, `release-pick`, `release-branch`, `release-repos` and `uat` record release decisions |
| `/cg:timesheet [week\|month] [date] [csv]` | Hours per ticket by day (week) or by ISO week (month), with leave and holidays; optional CSV |
| `/cg:progress [today\|week\|month\|records\|wins] [date]` | Your authored commits, committed changes, PRs raised and merged and completed tickets, with unknown kept apart from zero; records and weekly wins; `reflect "…"` saves a short note on what moved forward. See [docs/progress.md](docs/progress.md) |
| `/cg:trace <KEY>` | The ticket's DB flow (tables and columns it changes, before → after) and its QA worked example; it can fetch a fresh example if a database MCP is connected |
| `/cg:db table\|flow\|impact\|compare\|investigation\|plan <target>` | Navigate the cached database-flow evidence: a table's passport, a business flow, the impact of a change, a comparison of two permitted environments or snapshots, your investigations, or a trace plan to review; a live trace runs only when you explicitly ask |
| `/cg:search <words> [--rebuild]` | Search everything recorded (tickets, findings, queries, requests, branches, PRs, tables, APIs, DB links, daily notes) with filters by type, ticket, repo and date; shows the file to read for each result |
| `/cg:log task: call Review the refund flow` | Save a [task without a Jira ticket](docs/worklog-planning.md#unassigned-work). Use `message` for a request received in writing. |
| `/cg:log <what>` | Change the evening worklog: extra time or a meeting, leave, a half day, a holiday, a working weekend day, or resend a day |
| `/cg:worklog [day \| --from A --to B]` | Review a day's Jira worklog draft (one entry per ticket, with its hash) and edit an entry's time, start or comment. Nothing is sent |
| `/cg:worklog-post <day> <hash>` | Add the reviewed draft's entries to Jira as worklogs: Chitragupta's one Jira write, off until you turn it on in `/cg:setup`, and only when you type this command with the draft's hash. See [docs/worklog-planning.md](docs/worklog-planning.md#posting-reviewed-worklogs-to-jira) |
| `/cg:plan [KEY]` | The Daily Planner as text: your tasks by stage with why each is suggested; planning, approval and handoff happen on the dashboard's Companion page. See [docs/companion.md](docs/companion.md) |
| `/cg:resume [KEY]` | Where a task stopped: its stage, evidenced progress, changes since your last review and the one next action. Reads only; it doesn't resume capture (that's `/cg:pause resume`) and never starts work |
| `/cg:graph <KEY> [requirement]` | A ticket's Evidence Graph: each Jira requirement traced to its plan steps, code, tests and runs, PRs and release evidence, with plan coverage, implementation and verification kept apart, what changed and the one next action. Reads cached records only. See [docs/evidence-graph.md](docs/evidence-graph.md) |
| `/cg:pause [resume\|status]` | Pause or resume capture |
| `/cg:dashboard [day DATE \| ticket KEY \| page]` | Open the local dashboard in your browser, starting it first if needed |
| `/cg:setup` | Set up, repair or upgrade (safe to re-run; never changes recorded data) |
| `/cg:doctor` | Check hooks, the background tick, runtime, scheduled task, recall skill, CLAUDE.md block, Slack/Jira/database MCP and recent errors. It only diagnoses and never changes anything. |

You type the `/cg:` commands yourself; Claude never runs them on its own. Setup also installs a **recall skill** (`chitragupta`) that Claude does use on its own. Ask it things like "what did I find on ABC-1001?", "standup for yesterday" or "I was on leave Friday", and it answers from the worklog or adds the right line to `inbox.md`.

## Dashboard

Run `/cg:dashboard`, use the **Chitragupta** shortcut setup adds to the Start menu, or install it as an app from Chrome or Edge.

![The Today page with synthetic data](docs/images/dashboard-today.png)

- **Today**: time against the day's target, the day lane by lane per ticket, delivery alerts, and tonight's Jira entries with a copy button per field
- **Tickets**: filter and sort every ticket; each ticket has tabs for its findings, Branches & PRs, DB flow, saved requests (copy as curl), queries, artifacts, timeline and notes, and exports as one HTML file
- **Timesheet**: a month calendar against your targets, leave and holidays marked, weekly bars, hours per ticket and a CSV export
- **Knowledge**: [Database](docs/database.md) for saved SQL, code references, table links and investigations, plus APIs and integrations
- **Search** across everything, **Health**, a **Setup** checklist, and **Settings** for appearance

<kbd>Ctrl</kbd> <kbd>K</kbd> opens a command palette from anywhere and <kbd>?</kbd> lists the keyboard shortcuts. The page updates live, works offline, is checked against WCAG 2.2 AA in both themes, and listens only on `127.0.0.1`. See [docs/dashboard.md](docs/dashboard.md).

## What Chitragupta will never do

Chitragupta only reads your work. It never edits a codebase, never runs a git command that changes history or branches in a work repo, never creates, approves, comments on, merges or closes a PR, never changes a branch, pipeline, Azure resource or Jira issue, and never writes to a database (one `SELECT` at a time, on QA). Its one Slack action is a DM to you. Its one Jira action, off until you turn it on, is adding the worklog entries you reviewed, only when you type `/cg:worklog-post` with the draft's hash. It writes only to its own folders, never to Claude Code's settings.

This is enforced in code, not just promised: one safety layer checks every process, file write, query and tool call against an allowlist, fails closed, logs every block to `security.log` (shown on Health and by `/cg:doctor`), and has no off switch. Your own sessions are never affected outside a `/cg:` command. See [docs/safety.md](docs/safety.md).

## Privacy

- **Local by default.** Raw events, ticket notes, the knowledge base and the config never leave the machine.
- **What can be pushed.** If you set a GitHub remote, only `daily/**`, `README.md`, `.gitignore` and `.gitattributes` are pushed. They go only after a check confirms the repository is private, and only after a public redaction pass.
- **Masking.** Secrets and personal data are masked when captured, before any model call and before any commit.
- **Model calls.** These run as `claude -p` with no built-in tools, nothing pre-approved but the job's read tools, and a fail-closed guard on every tool call. MCP jobs are read-only: only `SELECT`-style reads on QA connections. The one exception is the worklog post job, whose guard allows only the one `jira_add_worklog` call you approved.
- **Your work repos are only read.** Branch tracking runs hardened read-only git through the safety layer; its only network calls are `git fetch` into remote-tracking refs (never pruning) and your Git host's own CLI (`gh`, `glab`, `az`) with its own sign-in.
- **Known limit.** Names written in free text are not reliably masked. Review the daily notes before you push them anywhere shared.

Details are in [docs/privacy.md](docs/privacy.md).

## Uninstall

Stop the dashboard, then remove Chitragupta's pieces outside the data home. Run these in PowerShell:

```
py -3 "$env:USERPROFILE\.chitragupta\runtime\run.py" dashboard stop
py -3 "$env:USERPROFILE\.chitragupta\runtime\run.py" uninstall
claude plugin uninstall cg@chitragupta
```

`uninstall` removes the `Chitragupta` scheduled task, the dashboard shortcut, the stable runtime, the data home's git pre-commit hook (it calls that runtime), the recall skill and the CLAUDE.md block (backed up first), plus the home pointer. **It keeps all your data**: daily notes, tickets, the knowledge base, config and the data home's git repo, plus share targets and clones and the backup zips.

## Docs

What is not finished or not verified yet is in the [roadmap](docs/roadmap.md) and in each feature doc's limits section.

[Learn the codebase](docs/learning-guide.md#follow-a-captured-event) · [Install](docs/install.md) · [Configuration](docs/configuration.md) · [Branch tracking](docs/branch-tracking.md) · [Release tracking](docs/releases.md) · [Safety](docs/safety.md) · [Privacy and data](docs/privacy.md) · [Dashboard](docs/dashboard.md) · [Database investigation](docs/database.md) · [Companion](docs/companion.md) · [What a completion says](docs/verification-scope.md) · [Plans for one session](docs/session-plans.md) · [Evidence Graph](docs/evidence-graph.md) · [Dashboard design](docs/design.md) · [MCP server](docs/mcp.md) · [Search](docs/search.md) · [Sharing](docs/sharing.md) · [Scheduling](docs/scheduling.md) · [Architecture](docs/architecture.md) · [Development](docs/development.md) · [Roadmap](docs/roadmap.md) · [Changelog](CHANGELOG.md)

## License

MIT — see [LICENSE](LICENSE). Third-party components are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
