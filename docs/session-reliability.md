# Session recovery and checkpoints

A session can have a start and still be missing a prompt, a tool or an answer. The next
background runs compare eligible Claude records to the raw events already captured.
No configuration change is needed. Current hooks, scheduled runs, local worklogs, approvals,
provider settings and normal raw retention still apply.

## Reading Health

Health shows how many events were recovered in the last run and how many sessions have
pending summaries or retries. Processing delays, incomplete evidence and damaged records are
separate from the existing last-run and provider status. A pending summary can be a short
exchange still below the threshold. A delayed record is a reason to check disk space and
run `/cg:doctor` if the delay persists. Confirm the day's timeline before approving a worklog.
Recovered activity is evidence of work, never permission to post. A successful refresh cannot
prove that a missing source existed.

## Ownership and data flow

```mermaid
flowchart TD
  C["Claude Code"] --> H["Scoped hooks"]
  A["Other assistant adapters"] --> H
  C --> T["Local Claude transcripts"]
  H --> R["Private raw JSONL"]
  T --> M["Check scope and pair results"]
  R --> M
  M -->|Missing eligible event| R
  R --> D["Resolve duplicates and attribute turns"]
  P["Verified turn checkpoint"] --> D
  D --> P
  D --> F["Features and time intervals"]
  D --> E["Redacted pending digest"]
  E --> S["Saved ticket and day JSON"]
  F --> S
  S --> V["Markdown, search, MCP and dashboard"]
  R --> W["Worklog replay and review"]
  S --> W
  W --> J["Separate posting approval and ledger"]
```

The hooks append redacted input to `.worklog/raw/<day>/<session>.jsonl` using the existing
safety layer. They perform no migrations, model calls or network requests. Event type, session,
source, occurrence time, folder, repository, branch, ticket and payload remain compatible.
New full rows add a capture time, capture mode and processing version. When available, native
source, prompt, turn, tool, agent and parent session identifiers are separate from the derived
`event_id`. Claude transcript positions and result references are local provenance. The
assistant namespace and worktree remain tied to the session and working folder. Use the
session, raw day and physical line number when checking a citation. Derived identifiers
are private matching aids.

`state.json` owns offsets, turn backlog, retries and unfinished work. Saved ticket and day JSON,
manual notes, calendar adjustments, provider records and ledgers keep their existing owners.
Search, the Evidence Graph, session references, worklog-day caches and the turn cache are
separate projections. Rebuilding a projection confers no permission to send or post.

## Reconciliation

```mermaid
sequenceDiagram
  participant T as Tick holding the lock
  participant F as Local transcript
  participant R as Raw JSONL
  participant S as Saved records and state
  T->>F: Read a page from the saved position
  T->>T: Check scope, pause interval and tool identity
  T->>R: Compare eligible occurrences
  alt Missing eligible event
    T->>R: Append a redacted row
  else Duplicate or excluded
    T->>T: Count without copying content
  end
  alt Entire page succeeds
    T->>S: Checkpoint transcript position
  else Write fails or lock is lost
    T->>T: Keep earlier durable position for retry
  end
  T->>R: Read complete raw lines
  T->>S: Save deterministic results before advancing state
  T->>S: Checkpoint successful extraction chunks
```

* The first scan baselines existing transcripts. The worker checks files modified in the last
  48 hours. A new file gets a three-minute hook grace period. A closed laptop, a busy tick
  or a backlog can increase that delay. Missing end hooks are handled by existing idle rules.
  No synthetic end, merge or deployment event is invented.
* A page starts at a byte cursor and stops after 2,000 records or a target of 8 MiB,
  finishing the current line. A partial line waits. Malformed lines and complete lines over
  4 MiB are counted and skipped. A shrink or a changed 256-byte boundary triggers replay
  with the recorded exclusions. The marker is a change detector, not proof of unchanged
  transcript history. A same-size rewrite preserving time and boundary can escape detection.
* A local repository or explicit include is required for full recovery. Each message needs a
  valid absolute folder and timestamp. Internal, sidechain, foreign-session, excluded and
  ignored messages are skipped. A time-only event stores timing and permitted ticket metadata
  in the separate time directory. A session with existing hook-only time rows is treated
  conservatively because they lack a folder. Transcript tool paths are checked separately.
  A link or a short Windows name counts as the folder it leads to, for the session's folder and for
  the folders in your settings.
  Removing a marker cannot reconstruct a skipped interval from the raw file.
* Pause and resume through the existing commands or dashboard. `capture-resumed` stores up to
  64 exclusion windows. Older windows collapse to a conservative cutoff. A marker that cannot be
  read now stops reconciliation. A damaged one is replaced by a cutoff at the current time, so
  unread work from before that moment is not recovered. Directly deleting `PAUSED` between ticks loses the interval information.
* Native IDs take priority. Otherwise recovery compares normalized input, event type, session,
  folder and occurrence time within 120 seconds, consuming one occurrence at a time.
  Two different known native IDs cannot match by text alone. Late hook rows are compared
  to earlier recovered rows without rewriting raw citations. Without a stable source ID an
  identical same-source delivery cannot always be distinguished from another real action.
  The worker keeps at most 512 recent fuzzy pairs per transcript and 512 consumed hook
  positions per day for two days. It drops old match windows after seven inactive days.
  The cursor remains while the transcript exists so a later resume can continue.
* A tool invocation stays pending until a result with its ID arrives. Up to 128 hashed IDs
  and byte references per transcript survive restart. The invocation is reread and checked
  against its checksum, directory and current rules. Unmatched results, expired references
  and evictions are counted. Inactive pending references expire after 30 days. A result
  preceding its invocation cannot verify success. An explicit error, rejection, cancellation
  or nonzero exit vetoes a success signal. Without an explicit flag, the structured result Claude
  Code writes for that tool is the success signal. An opaque result without positive evidence stays
  unknown: the call is kept as activity, proves nothing, and gives way to a later hook that confirms it. A completed hook remains valid under the existing post-tool contract. A historical
  transcript invocation without result proof cannot verify a new edit or sent statement.
* The tool result body is transient. Tests retain bounded status and counts, HTTP captures
  can retain status codes, and PR creation can retain recognized links. A successful process
  can still return an HTTP error. Neither a command nor a link proves a merge or deployment.
  A successful editing tool is evidence of a completed edit, not an independent diff or commit.
  SQL evidence uses successful query methods, including the configured database query
  method, or a recognized SQL client command. A write request alone is not execution.
  Existing historical knowledge is left intact. Older claims may require manual review.

## Incremental processing and time

The agent owns a private disposable SQLite projection at `.worklog/cache/turns-v1.sqlite`.
A separate file avoids coupling capture to search rebuilds. The table `checkpoints` contains
`name` (hashed path, primary key), `offset`, `body` (versioned JSON bytes), `checksum`, `day`
and `changed`. The body records the physical line count, source and previous-day digests,
configuration and code fingerprint, clock, folder rules, ticket parent dependencies, turn
continuation state, time anchors and a bounded identity filter. No prompt or tool output is
required. The table keeps at most 1,024 rows of at most 128 KiB each. Files below 12 KiB
use ordinary replay. At most 64 rows wait for a write transaction. Old entries are removed
with retention. SQLite may reuse free pages without shrinking the file.

Reads verify the exact raw prefix and previous-day bytes, row checksum, scope and parent
facts. This costs sequential I/O. It avoids reconstructing historical event objects on
a hit. A potential duplicate in the identity filter forces exact replay. Late timestamps,
mixed transcript history, configuration changes, unavailable storage, overlarge projections
and older schemas also fall back to raw history. A cache miss is safe. The index never
advances ingestion or extraction offsets.

For saved minutes, compact rows keep each prompt, boundary, idle split, location and ticket
change. Only an interior event in an ordered run within the configured idle gap can be
omitted. If any file lacks a verified projection the whole day uses normal replay. When a file cannot
be opened, the existing saved total stays in place and the day remains queued for retry.
Both paths use the same interval, tail, clipping, overlap and rounding code. Worklog
approval, manual adjustments, branch changes and calendar rules are evaluated by their
existing consumers. A late event can alter the replayed timeline. It does not silently
rewrite old model findings or previously posted worklogs.

## Extraction

Local capture and deterministic processing run before model work. Only unextracted, eligible
events feed the digest. Consecutive identical reads inside one turn can share an entry with
a count and last line. Prompts, edits and outcomes remain separate. Ingestion, backfill and
rebuild use scoped raw evidence without reopening unrestricted transcripts. This can reduce
context for older sessions whose intermediate text never reached raw storage.

The normal size and scheduling triggers remain. An ended or idle exchange can qualify early
after a non-lookup prompt and an answer or completed tool reach 40 estimated content units.
This may increase calls for short sessions. A partial extraction retries from its unfinished
chunk using time and line. Invalid model line references fall back to available turn evidence.
The model can still misinterpret valid evidence. Review important conclusions against raw
citations and independent Git, test or provider records.

## Upgrade and recovery

1. Back up the private data home with the worker stopped. Include hidden files, raw data,
   configuration, ledgers and any manual notes. Keep that backup private. Test the existing
   migration dry run and an isolated copy first.
2. The existing launcher loads the new modules. No package, service, new credentials or
   bulk import is required. Optional state fields and the private cache appear on demand.
   Missing cache entries are populated by eligible ingestion. No automatic historical model
   run or posting is scheduled by an upgrade.
3. For a busy or broken cache, first let a later tick retry. With the worker stopped, the
   disposable turns database alone can be moved aside. Leave state, raw files, tickets,
   drafts, notes and ledgers in place. A missing index costs replay time.
4. On disk errors, restore free space and check access. The agent backs off from five minutes
   up to six hours. A forced tick can retry. An event whose processing fails three times, or
   eight times on disk errors, is left out of ticket features so the later ones can go on. Its raw
   line and time stay, and Health counts it for seven days. An interrupted append can leave a partial final
   line. Preserve the original and verify source evidence before repairing it. A damaged
   state file needs the last known good private checkpoint. Do not reset offsets to zero.
5. For a rollback, stop the worker and restore the previous plugin generation. A matched
   backup is the safest way to restore earlier semantics. Preserve newer raw files and
   reconcile posted entries independently before any further approval. A previous build
   may lack newer privacy guards. Never run two writers on the same home.
6. Use `agent rebuild ABC-1001 --dry-run` to inspect an explicit rebuild. An actual rebuild
   can spend model budget and is limited by retained evidence. The existing rebuild makes
   a backup. Routine cache recovery does not require it.

See the [original audit](session-audit.md) and [validation report](session-validation.md)
for measured costs, environment limits and the downstream matrix.
