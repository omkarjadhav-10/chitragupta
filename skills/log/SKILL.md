---
name: log
description: Change the evening Jira worklog - log extra time or a meeting, remove a wrong time entry, leave, a half day, a holiday, a working weekend day, or resend a day's message.
disable-model-invocation: true
argument-hint: "<what to log, e.g. 1h on ABC-1234 at 18:30: sync with the team>"
allowed-tools:
  - Bash(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli log *)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli log *)
hooks:
  PreToolUse:
    - matcher: "*"
      hooks:
        - type: command
          command: py
          args: ["-3", "${CLAUDE_PLUGIN_ROOT}/hooks/run.py", "safety", "session"]
          timeout: 10
---

# /cg:log <what>

Request: `$ARGUMENTS`

Today's work day: !`py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli log --today`

Turn the request into ONE directive line. Resolve relative dates ("Monday", "yesterday", "on Friday") against the work day above:

| They say | Directive |
|---|---|
| log 1h on ABC-1234 at 18:30: synced with the team | `time: 2026-10-16 18:30 1h ABC-1234 Synced with the team on the rollout.` |
| I'm on leave Monday / Monday to Wednesday | `leave: 2026-10-20` / `leave: 2026-10-20..2026-10-22` |
| half day on Friday | `half-day: 2026-10-24` |
| 9 Nov is a holiday (Festival) | `holiday: 2026-11-09 Festival` |
| Saturday 25 Oct is a working day | `workday: 2026-10-25` |
| Monday isn't leave after all (removes the mark) | `clear: 2026-10-20` |
| that 8h on ABC-1234 yesterday was wrong (removes a `time:` entry) | `untime: 2026-10-16 8h ABC-1234` |
| send a day's message again (today or one of the last 3 days; each request sends again) | `resend: 2026-10-17` |
| I'm working on ABC-1234 (my active ticket for the Jira worklog, from 10:30) | `active: 2026-10-17 10:30 ABC-1234` |

`active:` picks the In Development ticket whose Jira worklog gets this worktree's time from then on, until it checks
out another branch: run in a repository, the command adds ` in <this folder>` itself, so a pick there doesn't change
your other worktrees. Run outside one, the line names no folder: it applies to every worktree and session that day
(your own ticket's branch still decides where it is checked out), and the command lists them; report that.
Use it only when they say they are working on (or switched to) that ticket; "compare with" or "look at" another
ticket is not a switch. A line copied from the worklog's note (`active: 2026-11-04 10:30 ABC-1003 in C:/work/shop-api`,
or `… in session:<id>` for a session outside a repository) already names its day and folder: pass it as it is. The
command then says how much of that day's time there was waiting for a pick from that time on, or warns that no work
was recorded there after it (so the pick changes nothing yet), and names a picked ticket that wasn't In Development
then; report that.

`time:` details: duration `2h`, `1h 30m` or `45m` (16h at most); the start time is optional; the text is their words as a short past-tense worklog line (no file paths, SQL or code identifiers).

`untime:` removes that day's `time:` entries of the ticket; add the start and the duration to remove only the one that
matches (`untime: 2026-10-16 18:30 1h ABC-1234`). To change a `time:` entry, remove it with `untime:`, then log the
right one with `time:`. You can restore a removed entry by logging the very same line. An identical line still
present in the calendar counts only once.

`resend:` before today's evening message has gone out sends the day so far; the evening message still follows at
the usual time, even when that early send was cut off. A day older than the last 3 days (`jira_worklog.late_days`) or a
later day is refused. The oldest of those days leaves the window when the next work day starts (`day_starts_at`); a
resend of it in the last 15 minutes before that gets a note that the next tick may no longer send it.

This records a local adjustment for the evening draft; it does not log time in Jira. For a request to reconstruct
several days without explicit ticket/time details, ask for an evidence-backed retrospective plan through the
Chitragupta recall skill first. Do not guess one directive, allocate a full workday from commit counts, or turn
the automatic timesheet into extra `time:` lines. Existing local time and Jira entries must be reconciled before
proposing additions. A reviewed plan still needs a clear request for the local corrections to apply here.

Then run exactly one command with the directive as the arguments, for example:
`py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli log leave: 2026-10-20`

Put a `time:` line's text in double quotes, for example
`py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli log time: 2026-10-16 18:30 1h ABC-1234 "Reviewed the PR & merged it"`.
Inside the quotes `&`, `( )`, `<`, `>`, `|` and `;` are fine; outside them the guard refuses the command. Use single
quotes instead when the text has a `$`, and leave out backticks and double-quote characters.

The command checks the line and appends it to `inbox.md`; a line without a date gets today's work day written in.
Report what it printed, including whether a "Corrected update" follows or a day that had no message now gets one. If it says "Not added", fix the line from the grammar it prints and try once more, or ask. If the request is ambiguous (which ticket, which day, how long), ask instead of guessing. Never edit `inbox.md` or any other file yourself.

## Safety

Chitragupta's /cg: commands only read. While this command runs, Chitragupta's safety guard allows only read tools and Chitragupta's own helper (`run.py`): no file edits, no git, no `gh` / `glab` / `az` writes, no Jira or database writes, nothing else. If a step needs one of those, tell the user instead of trying.
