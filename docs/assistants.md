# Share a worklog across coding assistants

Use the same ticket in Claude Code, local Codex, Gemini CLI or a custom editor.
For example, start a fix on `feature/ABC-1001-orders` in Codex. After the
background tick has processed that work, open the same branch in Gemini CLI or
Claude Code to pick up the ticket summary. Each assistant keeps its own session
even when two clients choose the same session ID.

## Before enabling hooks

1. Complete [Chitragupta setup](install.md) once. The existing Claude Code
   plugin, scheduled tick and data home are shared. For an updated local
   checkout, [refresh the runtime](install.md#refreshing-a-local-plugin) with
   `python3 hooks/run.py runtime install` from the plugin directory.
2. Check [privacy and capture scope](privacy.md). Hooks run locally, without
   network or model calls. Saved events enter the usual background workflow,
   including configured extraction, artifact collection and sync. **The assistant
   you enable can send recalled ticket text to its model.** Enable hooks only
   where that is appropriate.
3. Merge the handlers below into the client's settings. Keep other handlers
   and register each command only once. On Windows replace the command with
   e.g. `py -3 -I \"C:/Users/you/.chitragupta/runtime/run.py\" hook codex`
   inside the JSON string, using your actual path and adapter. Use the path
   under your own runtime directory if you changed it.

No settings are changed automatically. To stop capture and automatic recall in
one client, remove its handlers and restart it. Claude Code needs no change.

## Codex

For [local Codex hooks](https://developers.openai.com/codex/hooks/), use
`$CODEX_HOME/hooks.json` (normally `~/.codex/hooks.json`). Review and trust the
commands in `/hooks`. These command hooks require local execution.

```json
{
  "hooks": {
    "SessionStart": [{"hooks": [{"type":"command","command":"python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook codex","timeout":3}]}],
    "UserPromptSubmit": [{"hooks": [{"type":"command","command":"python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook codex","timeout":3}]}],
    "PostToolUse": [{"matcher": "^(Bash|PowerShell|apply_patch|exec_command|Read|Edit|Write|mcp__.*)$", "hooks": [{"type":"command","command":"python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook codex","timeout":3}]}],
    "Stop": [{"hooks": [{"type":"command","command":"python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook codex","timeout":3}]}],
    "SessionEnd": [{"hooks": [{"type":"command","command":"python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook codex","timeout":3}]}]
  }
}
```

## Gemini CLI

In [Gemini CLI settings](https://geminicli.com/docs/hooks/reference/), merge
these entries into `~/.gemini/settings.json`. Timeouts here are milliseconds.

```json
{
  "hooks": {
    "SessionStart": [{"hooks": [{"type":"command","command":"python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook gemini","timeout":3000,"name":"cg-SessionStart"}]}],
    "BeforeAgent": [{"hooks": [{"type":"command","command":"python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook gemini","timeout":3000,"name":"cg-BeforeAgent"}]}],
    "AfterTool": [{"matcher": "^(read_file|write_file|replace|run_shell_command|mcp_.*)$", "hooks": [{"type":"command","command":"python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook gemini","timeout":3000,"name":"cg-AfterTool"}]}],
    "AfterAgent": [{"hooks": [{"type":"command","command":"python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook gemini","timeout":3000,"name":"cg-AfterAgent"}]}],
    "SessionEnd": [{"hooks": [{"type":"command","command":"python3 -I \"$HOME/.chitragupta/runtime/run.py\" hook gemini","timeout":3000,"name":"cg-SessionEnd"}]}]
  }
}
```

## Recall

At session start the adapters look up the work branch's ticket. A prompt that
selects another ticket, such as `Work on ABC-1002`, can also return context.
A prompt naming the branch ticket does not repeat the startup summary.
A hook checks the current personal visibility of that one ticket and reads up
to 4,000 characters of cached Markdown. Missing summaries, hidden tickets and
ticket records over 2 MiB give no automatic context. A new finding can take
until the next successful tick to appear. Hook replies carry background data
only. They never approve a command, change a title or run a task.

For on-demand recall, clients supporting stdio MCP can start the existing
[read-only server](mcp.md) independently of capture. For example, in Codex
run the following once, then ask it to use `get_ticket` for `ABC-1001` or
`search` for a previous investigation.

```sh
codex mcp add chitragupta -- python3 -I "$HOME/.chitragupta/runtime/run.py" mcp
```

In another MCP client use `python3` with arguments `-I`, the absolute path of
`run.py` and `mcp`. Removing hooks leaves any separately configured MCP access
in place. Claude Code's own plugin already registers this server.

## Other assistants and the v1 event format

Run `python3 -I "$HOME/.chitragupta/runtime/run.py" hook event`. Send UTF-8
JSON Lines on stdin. A process can handle one line or stay open for many.
Use the **existing absolute working directory** for `cwd` and a stable,
nonempty `session_id` up to 512 characters. Set `assistant` to a lowercase
identifier matching `[a-z][a-z0-9_-]{0,31}`. The names `claude` and
`claude-code` are reserved. Both native adapters translate their hook input
to this format.

```jsonl
{"version":1,"assistant":"editor","session_id":"s1","cwd":"/work/shop","event":"session-start"}
{"version":1,"assistant":"editor","session_id":"s1","cwd":"/work/shop","event":"user-prompt","payload":{"prompt":"Work on ABC-1001"}}
{"version":1,"assistant":"editor","session_id":"s1","cwd":"/work/shop","event":"post-tool","payload":{"tool":"Bash","input":{"command":"pytest orders"},"response":{"exit_code":0,"stdout":"4 passed"}}}
{"version":1,"assistant":"editor","session_id":"s1","cwd":"/work/shop","event":"stop","payload":{"message":"Verified order rounding."}}
{"version":1,"assistant":"editor","session_id":"s1","cwd":"/work/shop","event":"session-end"}
```

| Event | Payload |
|---|---|
| `session-start` | Optional `source` and `model` labels |
| `user-prompt` | Nonempty `prompt` string |
| `post-tool` | Completed tool's `tool` name and `input` object, with optional `response` |
| `stop` | Final `message` string for a turn |
| `session-end` | Optional `reason` label |

Send shell commands as `Bash` or `PowerShell` with `input.command`, file
operations as `Read`, `Write` or `Edit` with `input.file_path`, and MCP calls
as `mcp__server__tool` with their arguments. Only send successful file edits.
The hook keeps paths in the working repository or, outside Git, the working
directory. It reads at most 32 distinct add, update or move paths from a
successful Codex patch. File bodies and raw tool responses stay out of the
event log. Test commands can contribute status and counts. Shell commands,
MCP arguments and messages pass through the existing length and masking rules.

Read one JSON reply from stdout for every line before sending the next.
Use `{"context":"…"}` as reference material and treat `{}` or an early exit
as no context. Hooks exit successfully on errors. Before setup and in internal
sessions the launcher exits silently. Invalid, unknown or oversized events
are skipped. The input limit is 256 KiB per native invocation or per line,
including its newline. Send just the relevant fields for large tool results.

Send each live event once, in order. Chitragupta derives time, branch and
ticket locally, hashes the assistant and session ID together, and never
imports a foreign transcript. Pause, excluded folders and `.worklog-ignore`
apply to capture and automatic recall. In time-only folders, hooks keep
minimal time records and never save prompt text or return ticket context.
On Windows this covers both short and expanded paths to the data home.
A running stream rechecks scope and pause per event.
