---
name: worklog-post
description: Add the Jira worklog draft you reviewed with /cg:worklog to Jira - only when you type this command with the draft's hash. Off until turned on in /cg:setup.
disable-model-invocation: true
argument-hint: "<YYYY-MM-DD> <hash> | --from YYYY-MM-DD --to YYYY-MM-DD <hash>"
allowed-tools:
  - Bash(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog post *)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog post *)
hooks:
  PreToolUse:
    - matcher: "*"
      hooks:
        - type: command
          command: py
          args: ["-3", "${CLAUDE_PLUGIN_ROOT}/hooks/run.py", "safety", "session"]
          timeout: 10
---

# /cg:worklog-post <day> <hash>

Arguments, exactly as the user typed them: `$ARGUMENTS`

They must be a day (`YYYY-MM-DD`, `today` or `yesterday`) and the 12-character draft hash that `/cg:worklog` showed,
or `--from <day> --to <day> <hash>`. If they are anything else (missing, a relative day like "Monday", more words),
do not run anything: say the command needs the day and hash that `/cg:worklog` prints, and stop.

Otherwise run exactly one command, with the arguments copied unchanged and in the same order, with a 600000 ms
timeout (each entry is its own Jira call):

`py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog post <the arguments>`

for example `py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli worklog post 2026-12-01 3fa9c1d2e4b5`.

Report what it printed, one line per entry (a follow-up entry is named like `ABC-1001#2`: more time on that ticket,
posted as its own worklog): posted (with the Jira worklog id), skipped because it was posted before or is already in
Jira, not posted because it needs a description, outcome unknown (Jira may have added it; the next typed command reads
Jira first and finds it), failed with "not sent" (nothing reached Jira, for example because one command starts
entries for at most 8 minutes, or because that issue's existing worklogs could not be read completely, so adding
could have duplicated one; they can review the issue in Jira and type the command shown by `/cg:worklog` again
later), or failed and why. A "not sent" entry for one issue does not stop the others: report each line as printed. If the
command has not finished when the timeout ends, do not run it again: say the post may still be running and that
`/cg:worklog` shows which entries are in Jira. If it says "Not posted", show the reason: when the draft changed, tell
them to review it again with `/cg:worklog` and type the new command; when the command would post more entries than
one command may, tell them to review fewer days with `/cg:worklog --from <day> --to <day>` and type the command it
shows. Never run it a second time, never change the arguments, and never call a Jira tool yourself.

## Safety

This is the one Jira write Chitragupta has: it adds worklog entries only, only the reviewed draft whose hash was typed,
and only from this command typed by the user (the safety guard refuses the post in any other turn, with other
arguments, or from a chat "ok"). The post itself runs in Chitragupta's own pinned job; in this session the guard still
allows only read tools and Chitragupta's own helper: no file edits, no git, no Jira or database write tools, nothing
else. If a step needs one of those, tell the user instead of trying.

### Confirming a Jira add

A post is confirmed only by the exact pinned add call returning a positive numeric
worklog ID: a nested `worklog.id`, or a direct worklog with matching start and
duration. JSON and single text wrappers are accepted; generic success text,
missing IDs, contradictory fields and error bodies do not confirm a post.
An unknown or conservatively failed sent attempt may already be in Jira. Check
Jira, then type the newly reviewed command again; a complete preflight is required
before any new add. A matching worklog resolves the existing part instead.
Legacy posted records without credible IDs are held for verification rather than
reset. Pending attempts preserve the reviewed entry; a failed final ledger save
does not report success. Never manually delete the ledger or repost blindly.
