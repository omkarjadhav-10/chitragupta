# Session pipeline audit before implementation

The comparison point is the working tree based on 50c5ac2, including the outstanding
time engine, worklog, dashboard, database and assignment changes. The local tracking
ref c29e4f3 was 13 commits ahead. It includes related time changes and separate
Git scheduling work. Mixing that ref into this comparison would change the workload.
A separate copy of the working files supplies the baseline. No production data is needed.

## What a prompt does

```mermaid
flowchart TD
  A["Prompt, tool or reply"] --> B["Hook and capture rules"]
  B --> C["Private daily JSONL"]
  D["Recent Claude transcript"] --> E["Session-wide fallback"]
  E --> C
  C --> F["Agent and turn attribution"]
  F --> G["Time and deterministic features"]
  F --> H["Pending digest and model"]
  G --> I["Day and ticket records"]
  H --> I
  I --> J["Markdown, search and recall"]
  I --> K["Worklogs and downstream views"]
```

## Dependency and regression matrix

The owner column identifies the durable authority, or names a disposable projection.
Rows group consumers sharing the same boundary. Test names refer to suites or test families under tests/.

| Producer → consumers | Input → output and owner | Write, failure, retry and deduplication | Compatibility and privacy boundary | Regression coverage |
|---|---|---|---|---|
| hooks.json, cg-hook, run.py → hook, assistants | native JSON or v1 → raw session JSONL, hook owns append | single append through safety.paths, fail open, no transport | five event types, scoped cwd, namespaces, time only, ignore and internal flags | hooks, assistants, capture_scope, turn_capture |
| hook → recall, debugging, contextbudget | cached ticket Markdown and error terms → local context | read or bounded local ledger, no error output stored | command guard, failed tools excluded, redaction | debugging, context budget, safety |
| sources → Agent.safety_net | local Claude JSONL → raw events, state.json owns byte cursor | recent files, first pass baseline, grace, skip on hook presence | no other assistant, project or include required for content | capture_scope, attribution, data_loss |
| sessionevents → Agent, sessionproof, Companion | relative raw keys and line numbers → attributed turns, bounded derived work references | reparse prefix, sort instants, previous-day seed, index catches up after failure | line citations, worktree, handoff, approval time, no prompt in proof | turn_capture, attribution, session recovery, companion |
| capturetime, timeengine → timesheet, timeviews, dayreports, Today | attributed activity → saved day and ticket minutes, raw when present | recompute affected day, union overlaps, fall back after retention | local day, idle gap and tail, manual calendar separate | time_engine, timesheet, dashboard |
| worktimeline, worklogcache → localworklog, worklogattr, jiraworklog | raw turns, Git, Jira cards and calendar → measured and reviewed drafts | invalidated day cache, separately prepared evening lines | measured, adjusted and eligible amounts differ, branch controls and explicit named turns | worklog_attribution, worklog_performance, time_engine |
| jiraworklog → jirapost, Slack | reviewed draft plus ledger → separately approved entry or scheduled message | existing duplicate checks, hashes, backoff and ledger own delivery | no reapproval or sending from replay, only approved destination | jira_worklog_post, worklog_post_topup, safety_redteam |
| capture, blocks, features → replay, apicalls, testruns, artifacts | tool inputs, outcome metadata and structured blocks → records and bounded queues | stable keys, block hashes, exceptions currently logged and skipped | no arbitrary output, HTTP and QA policies, optional collection | upgrade01, observed_head, tests, privacy |
| extract, prompts and schemas → store, kbnorm, sqlsent | pending raw ranges and known items → constrained JSON, stored by day and ticket | chunk retries, fallback, per-day offsets, stable merges, supersession history | redaction, modelbudget, sandbox, no tools, verified edits and sent SQL depend on event truth | extraction, kb, supersession, data_loss |
| store → render, brief, searchidx, MCP, dashboard | canonical JSON → notes, contexts, SQLite search and read-only views | atomic file writes, unrendered marks, refresh or rebuild caches | preserve manual sections, profile filters, local-only dashboard | render, brief, search, mcp, dashboard |
| features and store → dbflow, dbingest, graphstore, companion evidence | calls, queries, tests and saved records → derived graph and verification | incremental checkpoints, independent failures and rebuild | no execution from graph, environment and visibility gates | db_ingest, graph, companion |
| sources, gittrack → delivery, release, progress, profile, PBC, team notes | observed Git metadata, Jira, activity, saved ticket associations → separate ledgers and reports | provider refresh and existing reconciliation, stable keys | command text cannot prove merge or deployment, sharing is explicit | branch_tracking, delivery, release, progress, sharing |
| scheduler, plugin, runtimebuild, runtime → agent, ticklog, doctor | installed generation and config → locked run, health and timings | ownership checks, stale recovery, budget, due-message priority | no extra process in hooks, preserve OS scheduling | scheduling, runtime, plugin, data_loss |
| migrate, rebuild, backfill, retention → store, render, export | retained JSONL and historical JSON → backed-up data or derived views | explicit rebuild, restore manual material, prune only processed raw | no implicit historical model run, paths and schemas stable | migration, rebuild, upgrade, privacy, safety_static |

## Findings to reproduce

* The existence of any hook file advances the whole transcript cursor. A successful start can hide all subsequent missing events.
* The parser makes a post-tool row at invocation and ignores result records. A separate backfill parser also accepts error results. Both feed consumers that associate a post-tool row with completion.
* Enrichment rereads the whole transcript below a size ceiling. It checks times and text prefixes but does not reapply the message's directory policy. The backfill can replace unrelated raw tools.
* The read cursor precedes feature processing. Feature exceptions are swallowed. A short or failed extraction read can look like an empty successful day. Transcript offsets move before all appends succeed.
* Attribution rescans the raw prefix and counts its newlines again. Day reconciliation separately reads every session. Existing day union, calendar, review, and posting boundaries should remain in place.
* Transcript duplicates are removed only on some reads. One hook can shadow several occurrences. Stops compare without their answer text.
* The minimum character gate precedes the ended check. Current chunk resume by turn timestamp cannot distinguish two chunks from a single large turn.
* Search SQLite contains user-facing derived text and is rebuilt independently. It is unsuitable for owning ingestion checkpoints. Measure a separate disposable projection before relying on it.
