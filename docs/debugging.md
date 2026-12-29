# Smart debugging assistant

When a tool fails in Claude Code, Chitragupta looks for similar errors in your ticket history. **Today → Similar bugs** shows the best match, its recorded cause and the fix applied on that ticket. Use the arrows to compare up to three tickets. Select a ticket key to open its history. **Hide** collapses the panel.

![Today showing a matching order failure and the fix on a synthetic ticket](images/dashboard-debugging.png)

For example, a retry might produce `IntegrityError: duplicate key violates unique constraint "orders_ref"`. The assistant can find an older ticket that mentions the same constraint even if the order number and stack trace changed. The older fix is a lead. Check that the failing operation and cause agree before using it.

## When it runs

- A failed tool call, including a shell or MCP tool, triggers an asynchronous lookup. Interruptions are ignored.
- The normal shell hook also recognizes nonzero exits, failed test summaries, diagnostic stderr when no exit status was reported, and captured HTTP 4xx or 5xx responses. For an HTTP result it compares the status and request path.
- You can paste a diagnostic into a normal prompt. Include the exception or error line. This also works for errors from a terminal outside Claude Code. Chitragupta does not watch other terminals or application logs.

Claude Code receives a short summary as [asynchronous hook context](https://code.claude.com/docs/en/hooks#run-hooks-in-the-background) on a subsequent turn. Its reply may use that context. The dashboard updates independently, including when the session is idle. The latest match stays on Today for an hour. Consecutive repeats of the same signature in the same session and work context are suppressed for five minutes.

## What the evidence means

| Label | Evidence |
|---|---|
| Root cause | A current finding with its recorded confidence. Your explicit root cause correction takes precedence. |
| Applied fix | A fix marked applied by the worklog, based on an edit or commit to a file named in the finding. Proposed fixes are omitted. |
| Ticket passed QA | The historical ticket's Jira status is in your configured `brief.verified_statuses`. |
| Test passed on rerun | A recorded test command failed at or before the fix note and passed later in the same session and day. Its latest recorded result for that session and day must still be a pass. |
| Verification unknown | The worklog recorded an applied fix without either of those signals. |

A rerun can cover other work. A QA status describes the whole ticket. Neither establishes that the same change will fix a new failure. The assistant runs no commands, edits no code and makes no changes to Jira.

## History, privacy and limits

The existing background job indexes errors, relevant findings and ticket problems when ticket records change. To make future investigations easier to find, record the error, explain its cause, name the file changed by the fix and rerun the failing test. Missing evidence stays missing. A new installation needs some recorded history. After upgrading, the next search index update builds the additional lookups. `/cg:search --rebuild` can build them immediately.

The assistant compares error codes, exception classes and significant words. It favors specific identifiers, evidence of a fix and work in the same repository. It skips the current ticket when the hook can identify it, checks personal visibility against the live ticket record and ignores archived, superseded and flagged items. Generic errors and different wording can yield no result. Very common errors can miss older matches because each lookup has a fixed budget.

The comparison runs locally, with no extra model calls or remote requests. As with other session context, redacted excerpts of the historical tickets enter your Claude Code conversation. A pasted prompt follows the existing [capture rules](privacy.md). The assistant stores no new copy of live error text, command output or stack traces. Its local cache holds only the latest match time, a repeat fingerprint, ticket keys, symptom fingerprints and match reasons. Deleting `.worklog/cache/debug-match.json` clears that preview. Today reads the evidence again and drops matches that have become unavailable.

Paused, time-only, internal and ignored sessions receive no hints. If the search cache is missing, busy or damaged, the hook exits silently. A normal search index update can repair it. See [backend checks](development.md#debugging-lookup-benchmark).
