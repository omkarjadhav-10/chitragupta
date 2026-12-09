---
name: log
description: Change the evening Jira worklog - log extra time or a meeting, leave, a half day, a holiday, a working weekend day, or resend a day's message.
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
| resend today's worklog (each request sends again) | `resend: 2026-10-17` |
| I'm working on ABC-1234 (my active ticket for the Jira worklog, from 10:30) | `active: 2026-10-17 10:30 ABC-1234` |

`active:` picks the In Development ticket whose Jira worklog gets this worktree's time from then on: the command adds
` in <this folder>` itself, so a pick here doesn't change your other worktrees. Use it only when they say they are
working on (or switched to) that ticket; "compare with" or "look at" another ticket is not a switch.

`time:` details: duration `2h`, `1h 30m` or `45m`; the start time is optional; the text is their words as a short past-tense worklog line (no file paths, SQL or code identifiers).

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

The command checks the line and appends it to `inbox.md`; report what it printed. If it says "Not added", fix the line from the grammar it prints and try once more, or ask. If the request is ambiguous (which ticket, which day, how long), ask instead of guessing. Never edit `inbox.md` or any other file yourself.

## Safety

Chitragupta's /cg: commands only read. While this command runs, Chitragupta's safety guard allows only read tools and Chitragupta's own helper (`run.py`): no file edits, no git, no `gh` / `glab` / `az` writes, no Jira or database writes, nothing else. If a step needs one of those, tell the user instead of trying.
