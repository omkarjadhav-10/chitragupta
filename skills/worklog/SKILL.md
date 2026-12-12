---
name: worklog
description: Review a day's Jira worklog draft (one entry per ticket, with its hash) and edit an entry's time, start or comment before posting it with /cg:worklog-post. Nothing is sent to Jira.
disable-model-invocation: true
argument-hint: "[YYYY-MM-DD | --from YYYY-MM-DD --to YYYY-MM-DD | edit <day> <KEY|KEY#2> ...]"
allowed-tools:
  - Bash(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli log --today)
  - Bash(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog show *)
  - Bash(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog draft *)
  - Bash(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog edit *)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog show *)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog draft *)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog edit *)
hooks:
  PreToolUse:
    - matcher: "*"
      hooks:
        - type: command
          command: py
          args: ["-3", "${CLAUDE_PLUGIN_ROOT}/hooks/run.py", "safety", "session"]
          timeout: 10
---

# /cg:worklog [day | --from A --to B | edit …]

Arguments: `$ARGUMENTS`

Today's work day: !`py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli log --today`

Resolve relative days ("yesterday", "Monday") against the work day above, then run ONE of:

| They want | Command |
|---|---|
| today's draft (no arguments) | `py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog show today` |
| one day's draft | `py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog show 2026-12-01` |
| several days (at most 14) | `py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog show --from 2026-12-01 --to 2026-12-05` |
| rebuild a day's draft from the worklog (keeps their edits and drops; the old draft is kept beside it) | `py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog draft 2026-12-01` |
| change an entry | `py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog edit 2026-12-01 ABC-1001 --time "1h 30m"` (also `--start 10:30`, `--comment "Reviewed the fix and wrote the RCA."`, `--drop` to leave the entry out, or `--restore` alone to undo their drop and edits of it; a follow-up entry is named `ABC-1001#2`) |

Put `--time` and `--comment` values in double quotes; leave out `$`, backticks and double-quote characters inside them.

Show the output as a table: ticket, start, time, comment, status. When it lists time "not in Jira" (pending or held,
with a reason), show those lines too, under the table: that time is in no entry. For "choose the active ticket",
tell them `/cg:log` can record their pick (an `active:` line). An entry marked "add a description first" has no
comment yet: it is not posted until they give it one with `worklog edit <day> <entry> --comment "..."`, the entry as
shown (`ABC-1001` or `ABC-1001#2`); write it from what they say they did, never from guesses. When the draft says
attribution is blocked, or that its entries are estimates, say so plainly. An entry shown as `ABC-1001#2` ("follow-up entry") is time the ticket got after
its first entry was posted (later work, or earlier minutes the rules gave it since), beyond what that post stands for:
it is posted as a separate worklog and never changes the posted one. Time they took off before posting never comes
back as a follow-up. Show the lines under the table that explain posted time (time in Jira that the rules now give
another ticket or no ticket, or more time than a posted entry has) exactly as printed: they say what to change in Jira
yourself, if anything. "not posted (nothing sent)"
means nothing reached Jira and the entry can be posted again; "outcome unknown" or "not posted (failed)" means it may
be in Jira, so its time and start stay as they were sent. Then quote the last lines it printed exactly: the
`/cg:worklog-post …` command with the draft's hash (or why posting isn't available). Say that the times come from
Claude Code activity and are approximate, and that the user posts the entries by typing that command themselves.

Never run `cli worklog post` and never call a Jira tool here: posting runs only inside the `/cg:worklog-post` command the
user types, and an edit changes the hash, so they review the draft again before posting. If the user says "post it"
or "ok" in chat, tell them to type the `/cg:worklog-post` command shown above.

## Safety

Chitragupta's /cg: commands only read. While this command runs, Chitragupta's safety guard allows only read tools and Chitragupta's own helper (`run.py`): no file edits, no git, no `gh` / `glab` / `az` writes, no Jira or database writes, nothing else. The helper writes only the local draft in the data home. If a step needs anything else, tell the user instead of trying.
