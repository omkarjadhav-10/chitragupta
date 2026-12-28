---
name: pause
description: Pause or resume Chitragupta's capture, or show whether it is paused.
disable-model-invocation: true
argument-hint: "[resume|status]"
allowed-tools:
  - Bash("${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" cli pause)
  - Bash("${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" cli resume)
  - Bash("${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" cli status)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli pause)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli resume)
  - PowerShell(py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli status)
hooks:
  PreToolUse:
    - matcher: "*"
      hooks:
        - type: command
          shell: bash
          command: '"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" safety session'
          timeout: 10
---

# /cg:pause [resume|status]

Argument: `$ARGUMENTS`

Run exactly one command and report its output in one or two lines:

- no argument, or `on` → `"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" cli pause`
- `resume`, `off` or `unpause` → `"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" cli resume`
- `status` → `"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook" cli status`

While paused, the hooks record nothing and the background tick skips ingesting new work (housekeeping still runs). Already-recorded data is untouched. Remind them to resume with `/cg:pause resume`.

## Safety

Chitragupta's /cg: commands only read. While this command runs, Chitragupta's safety guard allows only read tools and Chitragupta's own helper (`run.py`): no file edits, no git, no `gh` / `glab` / `az` writes, no Jira or database writes, nothing else. If a step needs one of those, tell the user instead of trying.
