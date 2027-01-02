# Scheduling: the background run on each OS

Chitragupta's background run (`agent tick`) turns captured events into daily files, ticket notes and the 20:00 message. It runs every 5 minutes and at login, through one backend per OS. `chitragupta/scheduler.py` is the one interface: `/cg:setup` registers it, `setup scheduler --repair` (and the dashboard's Settings) re-register it when it is missing or differs, `/cg:doctor` reports it, and uninstall removes it.

| OS | Backend | Files | Runs |
|---|---|---|---|
| Windows | Task Scheduler task `Chitragupta` | the task (XML in `.worklog\cache\`); if Task Scheduler refuses it, one hidden launcher `Chitragupta.vbs` in your Startup folder | every 5 minutes and at logon |
| macOS | launchd LaunchAgent `dev.chitragupta.tick` | `~/Library/LaunchAgents/dev.chitragupta.tick.plist` | every 5 minutes (`StartInterval` 300) and at login (`RunAtLoad`), as a background process |
| Linux | systemd user timer | `~/.config/systemd/user/chitragupta.service` and `chitragupta.timer` | every 5 minutes on the clock, 1 minute after login, and a run missed while asleep or off is caught up (`Persistent=true`) |
| Linux without a systemd user session | cron | one line in your crontab, marked `# chitragupta` | every 5 minutes |

Every backend runs the same command: the Python that set it up, Chitragupta's stable launcher (`~/.chitragupta/runtime/run.py`), `agent tick --from-task`, in the data home. launchd, systemd and cron start with a short `PATH`, so the job sets one that includes the Python's folder, `~/.local/bin` (Claude Code's native install), `/opt/homebrew/bin` and `/usr/local/bin`.

Every fresh invocation uses the active build. An eligible [plugin maintenance run](install.md#refreshing-a-local-plugin)
can publish changes even at the same version. Scheduled jobs keep their original command and registration.

The Windows Startup fallback runs one hidden `agent loop`. It waits for one guarded `agent tick --from-task` child
to finish, sleeps for the configured interval, then starts the next child through the stable launcher. Each child
reads the pause state, takes the normal tick lock and checks the dashboard. Changes take effect between ticks.

**One-time transition for older Startup loops.** A loop already running the old in-process implementation cannot
adopt this behavior by itself. After its tick finishes, sign out and back in once to restart that loop. Normal
scheduled tasks and loops already using the new implementation need no restart.

## Commands

```
python -m chitragupta setup scheduler            # status: registered, up to date, last result
python -m chitragupta setup scheduler --repair   # register again if missing or different
```

The status says *current* when the job is exactly what setup would write now (for example after the runtime moved), and *differs: repair* otherwise.

## Run records

Every background run appends one line to `.worklog\logs\ticks.jsonl`: `{"at", "outcome", "ms", "steps"}` (`steps`: milliseconds per tick step, which the slow-run warning reads; a message sent in the middle of another step counts in both), where `outcome` is `ok`, `error`, `skipped-busy` (another run held the agent lock), `lock-unavailable` (the lock file can't be written: see below) or `skipped-upgrade` (an upgrade was in progress). A skipped run can't write `health.json` (the run holding the lock owns it), so this file is where skips show; the run that holds the lock keeps it to the last 50 lines.

A step that fails inside a run that still finishes (pending summaries, a commit, Bruno, SQL or inbox item, profile, activity, artifacts, curate, pathcheck, day close, the Jira worklog, the MCP jobs, the database ingest, the Companion checkpoint, the planner summaries, the Evidence Graph, including tickets the graph could not index, the search index, including records it had to leave out) is logged to `agent.log` and kept in `health.json` `step_errors` until that step next succeeds. It shows as a warning on the Health page, in `get_alerts` and at session start, and in `/cg:doctor`'s *recent errors* row, which also lists each MCP job's last failure and a Slack send that keeps failing.

When Claude Code hooks recorded events in the last hour but no background run has succeeded for over 30 minutes, SessionStart, `/cg:doctor` (the *last tick* row), the Health page and the MCP server's `get_alerts` show one warning line, with how the runs since the last good one ended (for example `skipped-busy x6`). A new install gets 30 minutes before it counts.

**The lock.** One run at a time writes the data home. A run that finds `.worklog/locks/agent.lock` held leaves at once; commands you type wait for it. Windows can refuse the file for a moment while another run is still deleting it: that is tried again for a quarter of a second, then counts as busy. When the file or its folder can't be written at all (permissions, a full disk, an old lock that can't be removed), nobody is busy and waiting doesn't help: commands stop at once with "the lock file agent.lock can't be written", and the background run records `lock-unavailable`, which the stale-run warning lists. Hooks take no lock and keep capturing.

A run that is stopped from outside can't remove its lock: Windows and systemd end a run after 20 minutes, also when the computer slept through part of them. The lock names the run's process, when that process started and the computer it runs on, so the next run (or the command you typed) sees that the process is gone, takes the lock over at once and notes it in `.worklog/logs/agent.log`. It goes on from what the stopped run had saved. When that can't be told for certain, the lock is taken over 30 minutes after its last use: a lock from another computer or from WSL on the same data home, or one written by an earlier version. Installing a runtime waits for a running run, not for the lock of a stopped one.

A run that goes quiet for a long time, as when the computer sleeps, can lose the lock to the next one. It then stops at its next step and saves nothing more: the data is the other run's.

### Files that can't be read

On Windows another program (a virus scanner, a backup, a sync client) can hold a file for a moment. Chitragupta waits up to 0.8 seconds for it. A file that still can't be read is never taken for an empty one and never replaced:

| What can't be read | What happens |
|---|---|
| `config.json`, `state.json` or `health.json` | The background run ends at once and changes nothing. The next one tries again. |
| A ticket, a day or a catalog in `data/` | The other records are saved. What the run read from the raw events is read again by the next run, and Health shows that the knowledge base could not be saved. |
| A page with your notes | The page keeps its content until its next change. |
| A file in `_drop/`, a watched folder, an SQL or Bruno file | It is offered again by the next run; the other files are handled. |
| The list of posted worklogs, a day's worklog sheet, your calendar | The command or action stops with that reason. Nothing is posted or sent. |

A file that can be read but is **damaged** (not valid JSON) is copied to `.worklog/backups/damaged/<time>-<name>` before a new one replaces it, and Health names it for 7 days. Two are never started again: a damaged `config.json` stops the background run, and a damaged list of posted worklogs (`data/jira/worklog-posted.json`) stops posting, until you repair it or move it away.

Text files don't have to be UTF-8. UTF-16 files with a byte order mark are read as such, and a line that isn't UTF-8 is read in the system's older code page. Pages Chitragupta writes are always UTF-8.

## When there is more to do than one run can finish

Windows and systemd end a run after 20 minutes. Reading repositories takes most of a run, above all when the network is slow, the computer is short of memory or a base branch has just moved. So these three parts have a time limit, counted from the start of the run:

| Part | Stops after | Left over, in `state.json` |
|---|---|---|
| Repositories: fetch, branches, pull requests | 5 minutes | `repos_left` |
| Tickets: the delivery check, then [release tracking](releases.md), one ticket after the other | 8 minutes | `branches_left` |
| Your commits and pull requests for [progress](progress.md) | 10 minutes | `activity_left` |

- The next run begins with what was left over. `.worklog/logs/agent.log` says how much it was.
- When model calls before them took longer, each part still gets a minute, unless the run is already 15 minutes old.
- Each repository is saved when it is done, the ticket checks every minute. A run that is stopped all the same loses only what it was doing at that moment.
- A worklog message that is due ends all three at once ([when the evening message goes out](#when-the-evening-message-goes-out)).

**A repository that is left over** keeps what its last read found. Its tickets are still checked: with the branches and pull requests on record, against the base branches your clone has now. Nothing is reported missing because a repository was left out. A new branch, commit or pull request shows after one of the next runs. The time of its last fetch stays as it was, so release tracking still says when its data is old. A repository that was never read before appears after its first read, which can take more than one run when it has hundreds of branches.

`/cg:check` has no such limit: it reads what you ask for at once.

## When the evening message goes out

The first background run after `jira_worklog.send_at` (20:00) sends the day's message, before the steps that can take minutes:

1. It reads new session events, commits and `inbox.md` lines. This takes seconds.
2. It prepares the message: summaries of sessions that have none yet, then the Jira reads. Together they get 7 minutes at most, the summaries the first half of that. The message goes out without what isn't ready by then: time without a summary still counts, but its entry asks for a description.
3. It words the message and sends it.
4. Then come the hourly release check, the other summaries, the branch checks, the activity ledger, the request sets and the MCP jobs.

A run that is already going at 20:00 sends the message when its current step ends. The longest steps stop early for it: after the session being summarised, the ticket whose branches or release are being checked, the request set being sorted or the MCP job that is running. A `resend:` line, a "Corrected update" and the next try of a failed send go first in the same way.

Windows and systemd end a run after 20 minutes, and a send that is cut off could reach you twice. So a run that started more than 9½ minutes ago doesn't begin a message: it ends its slow steps, and the next run starts with the message. A run counts its time from the start of its process, sleep included, because the scheduler's 20 minutes can go on while the computer sleeps.

Two things follow from sending first:

- PRs and branches are as the last run saw them. When a later check gives time to a ticket, the day gets its ["Corrected update"](#corrections-after-the-message). The delivery check in the message stays as it was sent.
- Nothing is sent while the computer sleeps. The first run after it wakes sends the message.

**A send that fails** is tried again 5 minutes, 15 minutes, an hour and 4 hours after the try before it: five tries in all. So when Slack can't be reached for more than about 80 minutes, the message can come up to 4 hours after it is back. From the third failed try on, Health shows a warning with the time of the next one. After the last one, or when you don't want to wait, `resend: <day>` sends it.

## When Jira is read for the worklog

With Jira-aware attribution on, the background run reads your tickets in one read-only job (`jira-worklog-tickets`) when there is a reason to:

- work after the last complete read: measured turns, a commit, a Bruno run or a Jira comment of yours. A commit alone counts, also one this run has just found. A touched file, `git status` or a branch listing doesn't. At most every `attribution.refresh_minutes`.
- a ticket of your work that Jira was not asked about yet, or a history not asked for yet (more than 40 tickets take several reads). A history is asked for 10 minutes after the last read.
- your accounts, projects, Jira server or statuses changed: at once.
- a ticket is still waiting for a move into development before the evening message. When sent time is still waiting for that move, a regular read checks again after the work day ends, even without a new session.

One read asks for the histories of at most 40 tickets: those you worked on first, then those never read, then the oldest; with more than that they take turns.

**A ticket whose history Jira leaves out** is asked for again after 10 minutes and after an hour, then not before the next work day unless another read is due anyway. At most two reads a day are made for that alone, and never the day's last one. Its time stays pending with the reason.

The limits are `attribution.reads_per_day` and the daily MCP budget, with the evening's part kept. Half of the rest of that budget is kept for these reads (3 of the default 10 calls), so other jobs can't use it up. When only those are left, they are spread over the time until the evening message. Right before the evening message one more read may run from the evening's part. The message never waits for a read that can't run, and [7 minutes at most](#when-the-evening-message-goes-out) for one that can. `health.json` `jira_worklog.jira_read` says what the read is waiting for: `state` (`idle`, `waiting`, `blocked`, `read`, `failed`), `reason`, `next_at`, the last attempt, the last good read, whether the last search was complete, and the tickets left out.

To read now, press **Refresh from Jira** on the Worklog page or run `agent worklog-show --jira`. It reads the selected day's tickets first, then the comments and worklogs for both observed and assigned work, outside these limits. If Jira omits a history or returns an incomplete search, the preview keeps the usable results and tells you what is missing. Over 40 tickets on the selected day, the next refresh gives priority to those left out. The other Jira jobs carry on, and the next background read comes after `attribution.refresh_minutes` as usual.

## Corrections after the message

When a Jira read, a PR of yours or a branch link arrives after the evening message and gives at least 5 minutes that it left pending to a ticket, the day gets one "Corrected update", 15 minutes later (`correction_debounce_minutes`), up to `late_days` back. Work done after the message doesn't count towards it. Time that ends up kept out for good (no PR was opened that day) sends nothing. There is at most one such update a day:

- a `resend:` or a `time:` line of yours in the meantime takes its place;
- if the evidence is gone again before it is sent, nothing is sent;
- if Slack doesn't confirm it, it is not sent again by itself. Health says so and names the `resend:` line.

Nothing is ever posted to Jira by this.

## What Chitragupta may run here

Only its own job, enforced by the command and path guards ([safety.md](safety.md)):

- `launchctl print | bootout gui/<uid>/dev.chitragupta.tick` and `launchctl bootstrap gui/<uid> <its plist>`; nothing else.
- `systemctl --user` with `daemon-reload`, or `enable | start | stop | disable | is-enabled | is-active | status` of `chitragupta.service` / `chitragupta.timer`; never system units, never another unit.
- `crontab -l`, and `crontab -` only with a table whose other lines are exactly your current ones (the guard reads `crontab -l` itself and compares) and at most one `# chitragupta` line.
- Files: the plist and the two unit files, and creating their folders when they don't exist yet.

## Defaults on macOS and Linux

The data home is `~/Chitragupta` and the runtime `~/.chitragupta`, as on Windows. The background job uses the Python 3 that ran setup.

## Check the plugin hooks

Claude Code starts the quoted `bin/cg-hook` in the plugin directory for capture and the `/cg:` session guard. It uses `python3` then `python` on macOS and Linux. On Windows the shell is Git Bash and the launcher prefers `py -3` (`pyw -3` for Stop and SessionEnd, which need no output). PowerShell tool commands can still call the Windows launcher directly.

1. From a development checkout, run `python3 -m unittest tests.test_hook_launcher tests.test_cli.SkillFilesTest` (use `py -3` on Windows). This checks the registered commands and exercises capture, redaction and guard decisions with synthetic input.
2. After setup, start a fresh Claude Code session. Run `/cg:doctor` and check the hook and safety status. Run `/cg:today` and check that a normal session on a ticket branch is recorded after the next tick.
3. If events are missing, check the Python version and PATH in the shell used by Claude Code, and the executable bit on `bin/cg-hook`. Capture fails open so that a missing interpreter does not interrupt normal work. The session guard cannot enforce a decision if it never starts.

The launcher tests run shell commands directly. They do not exercise Claude Code itself or install a real launchd, systemd or cron job.

## Refresh assigned tickets

Active tickets normally checks Jira every three hours. Change `mcp.jira.assignment_refresh_minutes`
in Settings to choose 15–1440 minutes. **Refresh Jira** requests an earlier check on the next eligible
background tick. Repeated requests reuse the pending check. A result less than five minutes old is reused.
The request expires after 24 hours. Recording must be active, Jira and ticket cards enabled, and a confirmed
account available. A limited budget, a paused recorder or a disconnected server can delay the next check.
Retry delays normally grow from 5 to 15 to 60 minutes. Authentication errors wait at least an hour, unless you choose **Refresh Jira** after reconnecting.
Rate limits wait at least the reported numeric retry delay, capped at a day, or 15 minutes by default.
Only the existing background job reads Jira. No worklog posting permission is involved.
