---
name: dashboard
description: Open Chitragupta's local dashboard in the browser, starting it first if it isn't running.
disable-model-invocation: true
argument-hint: "[day YYYY-MM-DD|today|yesterday|-N | ticket KEY | page]"
allowed-tools:
  - Bash("${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" dashboard open *)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" dashboard open *)
  - Bash("${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" dashboard open)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" dashboard open)
hooks:
  PreToolUse:
    - matcher: "*"
      hooks:
        - type: command
          shell: bash
          command: '"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" safety session'
          timeout: 10
---

# /cg:dashboard

Run `"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" dashboard open [ROUTE]` once. It starts the server in the background when it isn't running (or replaces an older copy) and opens the page in the default browser.

ROUTE comes from `$ARGUMENTS`: `day <YYYY-MM-DD | today | yesterday | -N>` for a day (`-3` = three days back), `ticket <KEY>` for a ticket, or a page name (`companion`, `timesheet`, `knowledge`, `search`, `insights`, `context-budget`, `health`, `setup`, `settings`). Leave it out for Today. Use only those shapes; never pass anything else. If the output says "Not a day", show that line as it is.

Give the address from the output on its own line (it is `http://127.0.0.1:<port>/…`, local only). If the output says another program holds the port, say so and suggest `/cg:doctor`. If the command failed because this version has no dashboard, say that in one line and suggest `/cg:today` or `/cg:ticket` instead. Don't start anything else.

## Safety

Chitragupta's /cg: commands only read. While this command runs, Chitragupta's safety guard allows only read tools and Chitragupta's own helper (`run.py`): no file edits, no git, no `gh` / `glab` / `az` writes, no Jira or database writes, nothing else. If a step needs one of those, tell the user instead of trying.
