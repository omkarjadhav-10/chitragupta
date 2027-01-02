---
name: setup
description: Set up or repair Chitragupta - pick the data home, confirm ticket prefixes, repos and Bruno collections, install the runtime, scheduled task, recall skill and CLAUDE.md block, connect Slack, Jira and a database MCP, then run doctor.
disable-model-invocation: true
argument-hint: "[--home <folder> | jira-worklog-post dashboard|on|off]"
allowed-tools:
  - Bash("${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" setup check *)
  - Bash("${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" setup ready *)
  - Bash("${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" setup mcp-status *)
  - Bash("${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" doctor *)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" setup check *)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" setup ready *)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" setup mcp-status *)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" doctor *)
hooks:
  PreToolUse:
    - matcher: "*"
      hooks:
        - type: command
          shell: bash
          command: '"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" safety session'
          timeout: 10
---

# /cg:setup

Setup is idempotent: re-running it repairs or upgrades an install and never changes recorded data. Keep it to a few short exchanges. Write every command with the literal path below; shell variables don't survive between commands.

Launcher: `"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook"`

## Change worklog posting on an existing installation

If `$ARGUMENTS` is exactly one of the three requests below, run only the matching launcher command, report
its result and stop. Keep every other setting unchanged. Never pass arbitrary arguments to the launcher.

- `jira-worklog-post dashboard` → `"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" setup jira-worklog-post dashboard` enables **Post to Jira** after a single-entry review in Worklog and enables the typed command.
- `jira-worklog-post on` → `"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" setup jira-worklog-post on` enables only the typed `/cg:worklog-post` command.
- `jira-worklog-post off` → `"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" setup jira-worklog-post off` disables both.

These commands never post a worklog. Posting still requires a connected Jira MCP.

## 1. What is already known

!`"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" setup check --json`

Summarise in a short list: requirements (Python 3.10+, git, the OS and its scheduler backend, Claude Code version, Python launcher) with anything failing first; the current data home if one is set; detected ticket prefixes, repos and Bruno collections; Slack / Jira / database / Git-host MCP status; what is already installed. If `last_setup.state` is `stopped`, `running` or `failed`, say first that the last setup did not finish and that this one completes it; nothing they chose earlier is lost. If a requirement fails, say how to fix it and stop.

## 2. Ask only what can't be detected

In ONE message, ask them to confirm or change:
- **Data home** — the folder that holds the worklog. Default: the current home if there is one, else `%USERPROFILE%\Chitragupta` (or `$ARGUMENTS` if they passed `--home`). Existing data there is kept.
- **Ticket prefixes** (e.g. `ABC, OPS`) — offer the detected ones.
- **Repos** to watch and **Bruno collections** — offer the detected ones.
- **GitHub remote** for the daily notes (optional; a private repo URL, or none).
- **Scheduled task** `Chitragupta` (runs the background tick at logon and every 5 minutes) — yes unless they say no. If `last_setup.task` is `declined`, say that they declined it earlier and that it stays off unless they want it now.
- **Pull request rule for Jira time** (only if they use Jira): whether automatic worklog time needs their own PR for the ticket, opened the same work day. `authored_same_workday` (strict) asks for it In Development and Development Completed, `completed_only` only for Development Completed. A new profile gets the strict rule. For an existing one, say which rule is in effect (`pr_policy` in the check) and that it stays unless they choose the other one. Never switch it without their answer.

## 3. Apply

Run, with their answers (lists comma-separated):

`"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" setup apply --home "<folder>" --prefixes <A,B> --repos "<path>,<path>" --bruno "<path>"` plus `--github-remote <url>` if given, `--no-task` if they declined the task, `--task` if they declined it earlier and want it now, and `--pr-policy <value>` only if they chose a pull request rule. Tell them what the `pr-policy` step of the result says; `setup pr-policy <value>` changes it later.

Report what it did in a few lines. If it fails, show the error and stop.

## 4. MCP servers (each optional)

`"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" setup mcp-status --json`

- **Slack** (the 20:00 Jira-worklog DM). If missing, offer `setup add-slack`: it prepares a folder for background jobs only and prints the one `claude mcp add --scope local …` command plus a one-time browser sign-in. Chitragupta never writes Claude Code's settings itself, so the user runs that command (in a terminal in the printed folder) — walk them through it; don't run it for them. When signed in, run `setup slack-user` to store their Slack user ID, then offer `setup slack-test` (one short DM to themselves) to confirm it works. Without Slack the evening worklog is still composed and saved in the daily note, just not sent.
- **Jira** (a server that runs the `mcp-atlassian` package, whatever its name): used for ticket titles, the requirements on ticket cards and to subtract time already logged in Jira. The `jira` row names the existing Claude Code server in use and why (`resolution.how`: `auto` when it is the only such server, which needs nothing from them; `explicit` when they chose it). Never ask them to rename, edit or add an MCP server for Chitragupta. Only when the row's status is `ambiguous`, show its `choices` (with each candidate's scope and Jira host from `resolution.candidates`), ask which one, then run that `setup use-jira <server>` command; never pick one for them. When it is `scope`, the server exists only in one project: say so and offer the `setup use-jira <server> --project "<folder>"` command from the detail. If it reports the official Atlassian remote server (`unsupported`), say it is present but not supported by v0.1.0 jobs. Without Jira, titles come from branch names. With Jira connected, explain that adding reviewed worklogs is off by default. Only change it if they ask. Offer the three modes above and use the exact command they choose.
- **Database MCP** (QA worked examples in DB flows, schema facts): if candidate servers are listed, ask which one (or none), then `setup use-database <server>`. Never pick one for them.
- **Git host MCP** (`git_host`: an Azure DevOps or GitHub MCP server): only needed for repos whose host CLI (`az`, `gh`) isn't installed; then PRs are read through that server's read tools only, one budgeted job per repo per refresh. If the row says `detected`, ask whether to use it (or not), then `setup use-git-host <server>`; it reports the read tools it allows (every other tool of that server stays blocked). Never pick one for them.

Run each of these only after they agree.

If they decline Slack or Jira for good, ask whether to stop the weekly "connect Slack/Jira" reminder; if yes, run `"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" setup reminders off` (`on` turns it back on).

## 5. Your developer profile (optional)

This decides which commits, PRs and tickets count as theirs everywhere (see the plugin's `docs/progress.md`). Nothing is confirmed without them.

`"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" cli profile discover --hosts`

It lists suggestions with where each came from: a repo's `git config user.email`, and the account `gh` / `glab` / `az` is signed in as (one read each). Show them as a short list with the source, and say plainly that a repo's email or a CLI's account may not be theirs. Ask which ones are theirs. Never pick for them, and never offer bot identities. For each one they name, run `"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" cli profile confirm <id>`. If they use Jira and have set a primary work email, offer `cli profile discover --jira` (one read-only Jira lookup) and confirm the same way. Then show `cli profile check`. A provider left unconfirmed stays visibly "unconfigured": that is fine.

Name, focus, time zone, scope and preferences are set on the dashboard's Profile page (`/cg:dashboard`, then `g i`).

## 6. Check

`"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" doctor`

Show the failing rows with their fix, or "all checks passed". Doctor ends with "What you can do now": pass on its `Next` step and, if there is one, the saved task. Parts listed as optional are not faults; never call them broken. Finish with: start a new Claude Code session so the `chitragupta` recall skill and the CLAUDE.md block load; try `/cg:today`.

## Safety

Chitragupta's /cg: commands only read. While this command runs, Chitragupta's safety guard allows only read tools and Chitragupta's own helper (`run.py`): no file edits, no git, no `gh` / `glab` / `az` writes, no Jira or database writes, nothing else. If a step needs one of those, tell the user instead of trying.
