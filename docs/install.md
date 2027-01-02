# Install

Use this setup once for the shared worklog on Windows, macOS or Linux. After `/cg:setup`, connect
[local Codex](../README.md#codex), [Gemini CLI](../README.md#gemini-cli), [other MCP clients](../README.md#other-mcp-clients)
or a [custom editor](../README.md#custom-editors-and-scripts). The Claude Code plugin already includes its own hooks and MCP server.

## Requirements

- Windows with Git Bash, macOS or Linux. On Linux, use a systemd user session or a running cron service with `crontab`. See [hook and scheduler checks](scheduling.md#check-the-plugin-hooks).
- [Claude Code](https://code.claude.com/docs/en/quickstart) 2.1.295 or newer for Chitragupta’s safety checks. Check with `claude --version`.
- Python 3.10+ on `PATH`. The launcher looks for `python3` and then `python` on macOS and Linux. On Windows install the `py` launcher and check `py -3 --version`.
- Git

## The one command

```
claude plugin install cg --marketplace omkarjadhav-10/chitragupta
```

The [one-command installer](https://code.claude.com/docs/en/plugins/install#add-and-install-from-your-shell) requires Claude Code 2.1.292 or newer. You can also install in two steps. Both methods need 2.1.295 or newer for the safety checks to pass.

```
claude plugin marketplace add omkarjadhav-10/chitragupta
claude plugin install cg@chitragupta
```

Inside a session (2.1.275+), use `/plugin install cg --marketplace omkarjadhav-10/chitragupta`.

Run `claude plugin list` in your terminal and check that `cg@chitragupta` is enabled.

## First run

Open a new Claude Code session. Until setup has run, the plugin's SessionStart hook adds exactly one line and does nothing else:

> Chitragupta isn't set up yet — run /cg:setup to finish.

No events are recorded and nothing is written. Run **`/cg:setup`**.

### What `/cg:setup` checks and detects

- **Requirements.** Setup checks Python 3.10+, Git, the scheduler, Claude Code and the platform’s Python command. It reports any missing prerequisites.
- **Data home.** Setup offers the existing folder or defaults to `%USERPROFILE%\Chitragupta` on Windows and `~/Chitragupta` on macOS and Linux. It keeps data already in that folder.
- **Ticket prefixes, repos and Bruno collections.** It finds these in the folders your recent Claude Code sessions ran in: the repos, their branch names (`feature/ABC-1001-…` gives prefix `ABC`) and any `bruno.json` collections. You confirm the list or change it.
- **MCP servers.** It shows Slack, Jira and a database MCP as connected, signed out, unreachable, missing or unsupported. An unreachable or signed-out server keeps the check's short error text and time (`error`, `error_at` in `.worklog\cache\mcp-status.json`; caches from older versions say `offline`, read as unreachable), and doctor adds what the last background job saw.

### What it asks, in one message

1. The data home folder.
2. Your ticket prefixes (for example `ABC, OPS`).
3. The repos to watch and the Bruno collections to read.
4. An optional GitHub remote for the daily notes. It must be a **private** repository (see [privacy.md](privacy.md)).
5. Whether to register the [background job](scheduling.md). Choose yes for automatic processing every five minutes.
6. If you use Jira, which [pull request rule](worklog-planning.md#the-pull-request-rule) should apply to your draft worklogs.

### What it installs

- **Home pointer.** `%USERPROFILE%\.chitragupta\home` records which data home you chose.
- **Data home layout and config.** It creates the layout and `<home>\.worklog\config.json`. An existing config is merged, never replaced: keys are kept, lists only grow, and a backup is written to `.worklog\backups\`.
- **Stable runtime.** It copies the engine to `%USERPROFILE%\.chitragupta\runtime\<version>\`, with the launcher at `runtime\run.py`. The scheduled task and git hooks call this copy, so plugin updates never break them.
- **Background job.** Windows uses Task Scheduler with a Startup fallback. See [scheduling](scheduling.md) for launchd on macOS and systemd or cron on Linux.
- **The `chitragupta` recall skill.** It goes in `~/.claude/skills/chitragupta/`.
- **The CLAUDE.md block.** It is added to `~/.claude/CLAUDE.md` between `<!-- chitragupta:start -->` and `<!-- chitragupta:end -->`. The file is backed up first.
- **A doctor run** at the end. It includes **Safety: enforced**: every process, file write and tool call goes through the safety layer ([safety.md](safety.md)). It needs Claude Code 2.1.295 or newer for the internal calls' fail-closed guard hook.

Setup is idempotent: re-running it repairs or upgrades an install and never changes recorded data. When it finishes, start a new session so the recall skill and the CLAUDE.md block load, then try `/cg:today`.

## The `claude` path the scheduled task needs

The background job can have a shorter `PATH` than your terminal. Setup saves the executable in `paths.claude` in the data home’s `.worklog/config.json`. An existing path takes priority if the file is still there.

### macOS and Linux

Setup looks for an executable named `claude` in the absolute directories on your `PATH`, then in `~/.local/bin`. It keeps the launcher path even if the launcher is a symbolic link to a versioned binary.

If the Claude Code check fails, run `command -v claude` and `claude --version` in a new terminal. Start Claude Code from that terminal and rerun `/cg:setup`. If you moved the executable and the old one still exists, update `paths.claude` to the full path of the launcher you use. Run `/cg:doctor` to confirm the change.

### Windows

Setup looks for `claude.exe` in the following order.

1. `paths.claude` in config, if that file still exists. Setup replaces a recorded path that has disappeared, for example after Claude Code updated itself in place.
2. The native install: `%USERPROFILE%\.local\bin\claude.exe` (from `claude install`).
3. The fnm **default alias**: `%APPDATA%\fnm\aliases\default\…\claude.exe`, or the same under `%FNM_DIR%`.
4. nvm-windows' active-version link (`%NVM_SYMLINK%\…`).
5. The npm global install: `%APPDATA%\npm\node_modules\@anthropic-ai\claude-code\bin\claude.exe`.
6. `claude.exe` on `PATH`. A `fnm_multishells` path is resolved to the real Node folder behind it.

`.cmd` shims are never used. `/cg:doctor` fails the `claude` row when the only `claude` it finds is under `fnm_multishells`. That folder exists only while one shell is open, so the scheduled task can't use it.

To fix the `claude` row, do one of these:

- Run `claude install` to get the native binary.
- Set an fnm default alias (`fnm default <version>`).
- Repair the npm global install.
- Set `paths.claude` in config yourself.

## Connecting Slack (optional)

Slack is used for one thing: the 20:00 Jira-worklog message, sent to you as a direct message.

**Background jobs only.** Setup never adds Slack to your global Claude Code config, because that would load Slack's tools into every session. Instead `setup add-slack`:

1. Creates `<home>\.worklog\slack-sender\` and runs `git init` in it. That gives Claude Code a project folder to attach the server to.
2. Prints the one command that adds Slack's hosted MCP server (`https://mcp.slack.com/mcp`) in **local scope of that folder only**: `claude mcp add --transport http --scope local --client-id … --callback-port 3118 slack https://mcp.slack.com/mcp`. **You run it yourself**, in a terminal in that folder: Chitragupta never writes Claude Code's settings (`~/.claude.json`). Slack's hosted MCP has no dynamic client registration, so the command carries the client id Slack publishes for Claude, with callback port **3118**. You can override both with `jira_worklog.slack.server.client_id` and `callback_port`.
3. Prints the **one-time sign-in**: in the same terminal in `<home>\.worklog\slack-sender`, run `claude`, type `/mcp`, choose `slack`, select Authenticate, and finish the sign-in in the browser.

Then run `/cg:setup` again, or this command:

```
py -3 "$env:USERPROFILE\.chitragupta\runtime\run.py" setup slack-user [you@acme.test]
```

It looks up your Slack user ID and the send tool, and stores both in config. Sends then reuse the token from that sign-in. Each send is one short `claude -p` call that is allowed to use only the send tool, and the safety guard checks the call itself: only to your own user ID, plain text, no threads, files or scheduling.

To check it end to end, send yourself one short test DM (nothing else changes):

```
py -3 "$env:USERPROFILE\.chitragupta\runtime\run.py" setup slack-test
```

The claude.ai Slack connector and any Slack server in your user scope are **not** used by background jobs.

## Connecting Jira (optional)

The Jira jobs are written for the **`mcp-atlassian`** package. They use the server you already have in Claude Code, whatever you named it: Chitragupta reads Claude Code's server definitions (never changes them) and picks the one that runs `mcp-atlassian` (`uvx mcp-atlassian`, `pipx run mcp-atlassian`, `python -m mcp_atlassian`, an `mcp-atlassian` executable or the `ghcr.io/sooperset/mcp-atlassian` image). Turn the jobs on with `mcp.jira.enabled: true`.

- **One such server** in your user scope: it is used automatically, even if `mcp.jira.server` still says `mcp-atlassian`. Nothing to rename or repair.
- **A server named in `mcp.jira.server`** that exists is kept as your choice.
- **Several** (or several Jira instances): `/cg:setup` reports *ambiguous* and asks which one; nothing runs until you choose:

  ```
  py -3 "$env:USERPROFILE\.chitragupta\runtime\run.py" setup use-jira <server>
  ```

- **Only in one project** (that project's local scope or its approved `.mcp.json`): background jobs run in Chitragupta's own folder, so such a server isn't used on its own. Choose it with `setup use-jira <server> --project "<folder>"`; that project's local > project > user precedence then applies.

`setup mcp-status` (and doctor) shows the server in use, its scope and why it was chosen. Definitions are read again for every job, so a renamed or changed server is picked up at once. With Jira connected:

- Ticket titles and summaries come from the Jira card, fetched once per ticket and at most once a day.
- The evening summary subtracts time you already logged in Jira and mentions your comments and status changes.

The **official Atlassian remote MCP** (and the claude.ai Atlassian connector) is detected and reported as *present but not supported*. The jobs don't use it; support is on the [roadmap](roadmap.md).

## Connecting a database MCP (optional)

Any **read-only** database MCP that you have configured in Claude Code's user scope can supply:

- schema facts, which fill a DB flow's "Unknowns"
- QA worked examples: real before → after values for a ticket's flow, from QA only
- a verified table-link map in `knowledge/db-map.md`

Setup lists the user-scope servers that could be a database MCP and asks which one, if any, to use. It never picks for you. To choose one by hand:

```
py -3 "$env:USERPROFILE\.chitragupta\runtime\run.py" setup use-database <server>
```

This sets `mcp.database.server` and `mcp.database.enabled: true`. Then set `mcp.database.connections` (the QA connection) and, if your server's tools use other names, `mcp.database.tools`. See [configuration.md](configuration.md#mcp).

Every MCP job is read-only. Each job gets only the server it needs and its read tools; write tools are explicitly disallowed. A guard hook rejects anything that isn't a single read statement on an allowed (non-production) connection, with a row limit. See [privacy.md](privacy.md#mcp-jobs).

## What works without each

| Missing | What still works | What you lose |
|---|---|---|
| **Slack** | The evening message is still composed. It's saved in the daily note under `## Jira worklog` and in `data/timesheets/<day>.json`, and it's shown on the dashboard and in `/cg:today`. | Delivery. The daily note says *saved here, Slack isn't connected*, and Health says Slack isn't connected. Days composed before you connect Slack aren't sent later; use `/cg:log resend: <day>`. |
| **Jira** | Everything else. Ticket titles come from branch names. | Jira titles and summaries, and subtracting time already logged in Jira |
| **Database MCP** | DB flows built from what your sessions read, changed and ran | QA worked examples, schema facts and the verified link map |

Capture, ticket notes, daily notes, saved requests, DB flows, artifacts, timesheets and the dashboard need none of them.

## Refreshing a local plugin

After editing a directory marketplace or local checkout, load the updated plugin and start a session. Once setup is
complete, maintenance is enabled and the interval has elapsed, SessionStart can start one detached worker. The interval
is 10 minutes when the version and required files look current, otherwise 2 minutes. The worker must acquire its lock.
A busy tick or a failed copy can delay the change until the next eligible run. There is no file watcher. A scheduled
tick alone cannot discover an edited checkout.

The worker checks the Python package, dashboard assets, prompts, launcher, shipped skill template and vendored files,
even at the same version. It leaves an unchanged runtime and matching dashboard alone. Only setup updates the recall
skill installed in your Claude folder.

To check or repair now, run these commands **from the intended plugin folder**. On Windows use `py -3` for `python`.

```sh
python hooks/run.py runtime status --json
python hooks/run.py runtime install
python hooks/run.py dashboard ensure --json
```

`/cg:doctor` and status report the comparison, affected component and short build ID without repairing anything.
`current_ok` compares versions. Use `verified` and `state` to check content. Status through the stable launcher can
verify installed files against installation metadata. It cannot verify a separate checkout.

Explicit installation or `/cg:setup` selects the source for that version. A legacy install adopts its first successful
plugin refresh. Another checkout with different contents at the same version reports a conflict until you select it
explicitly. An older plugin leaves a newer runtime alone even if its launcher is missing. Repair from the newer
plugin. Reserve `runtime install --force` for a deliberate downgrade.

If a dashboard restart fails, the disk update remains installed. Check `.worklog/logs/maintenance.log` and
`.worklog/logs/dashboard.log` under the data home, then run ensure again. See [scheduling](scheduling.md) for the
one-time restart of a Windows Startup loop that predates this change.

## The weekly reminder

If Slack or Jira isn't connected, a SessionStart line reminds you at most once every 7 days. The line says what is missing and what that costs. To stop it:

```
py -3 "$env:USERPROFILE\.chitragupta\runtime\run.py" setup reminders off
```

`setup reminders on` turns it back on. `/cg:setup` offers this when you decline Slack or Jira. It sets `reminders.mcp` in config.

## Other setup commands

For installed commands use the stable launcher, `py -3 "$env:USERPROFILE\.chitragupta\runtime\run.py" …`. In `cmd.exe`, use `%USERPROFILE%` instead of `$env:USERPROFILE`.

| Command | Purpose |
|---|---|
| `setup check [--json] [--no-mcp]` | Requirements, data home, detections and MCP status, without changing anything |
| `setup apply --home DIR [--prefixes A,B] [--repos P,…] [--bruno P,…] [--github-remote URL] [--no-task \| --task]` | What `/cg:setup` runs. A declined task stays declined until `--task` |
| `setup ready [--json \| --export]` | [What you can do now](first-task.md), or the text for a bug report |
| `setup mcp-status [--json] [--cached]` | Slack / Jira / database MCP status |
| `setup add-slack [--client-id ID] [--callback-port N]` | Prepare Slack for background jobs and print the `claude mcp add` command to run (see above) |
| `doctor [--json] [--fast]` | Health checks, including **Safety: enforced** and the blocks in `security.log` ([safety.md](safety.md)); exits 1 if any check fails; never repairs |
| `runtime status` | Inspect the installed runtime. For a repair, [install from the intended plugin](#refreshing-a-local-plugin). |
| `install --status` | Scheduled-task status |
| `uninstall` | Remove the task, dashboard shortcut, runtime, recall skill, CLAUDE.md block and home pointer; keeps data, shares and backup zips |
