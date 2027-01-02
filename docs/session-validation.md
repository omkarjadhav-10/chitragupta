# Session reliability engineering report

## Status

This report describes the working tree before it was merged with `main`, and its counts, timings and
decision belong to that tree. Later changes are covered by the regression tests, not by the
measurements below. The CI result of the pull request decides whether the merged code can ship.

## Decision at the time

**Hold production rollout.** Partial recovery, evidence filtering and incremental replay have
synthetic coverage. The workspace still has scanner findings and failing integration tests.
The supported CI matrix has not run on this working tree. Validate a clean integration branch
before shipping. No production data, network provider, model account, external posting,
commit, push or release was used for this work.

The comparison point is the working tree based on `50c5ac2`. It already included significant
uncommitted time, assignment, dashboard and database changes. The local tracking reference
advanced to `8a06b02` during this work. The checkout remains on its original branch,
32 commits behind that reference. No attempt was made to incorporate those commits.
The baseline used a separate filesystem copy including the outstanding local work.
One database access test appeared separately during validation. These results describe the
local checkout, not the remote branch.

The [before audit](session-audit.md) traces the dependency chain. The
[operating guide](session-reliability.md) contains architecture and sequence diagrams,
identity rules, safety limits, storage layout, retention, upgrade, recovery and rollback.

## Confirmed causes and decisions

| Observation | Cause | Change and tradeoff |
|---|---|---|
| A recorded start concealed missing work | The scanner advanced to EOF on a session-wide hook match | Compare occurrences after grace. This costs more than skipping an entire session. |
| A repeated prompt disappeared or a delayed delivery was counted again | A single hook could match many occurrences. Reads disagreed on deduplication. | Use native IDs when present, otherwise consume matching hook positions once. Distinct native calls survive. Retain raw citations. |
| An attempted edit or failed query could become proof | The transcript parser emitted at invocation. A second parser interpreted tool results independently. | Keep bounded invocation references and require successful paired results. Guard edits, SQL, calls, tests and Git evidence. Preserve unknown status. |
| Scope could be bypassed on replay | Enrichment reopened a transcript outside the original message checks | Use the same captured, scoped raw evidence for ingestion, extraction and rebuild. Older missing intermediate messages may remain missing. |
| A failed append or feature could lose its retry | Cursor changes preceded completion and feature errors could be swallowed | Publish a page after appends, retain the last successful raw offset, retry with bounded backoff, and reschedule unfinished minute updates. |
| An incomplete extraction read appeared successful | Empty results and a read failure shared the same path | Require the expected end offset. Preserve pending work on failure. An explicit rebuild stops on incomplete input. |
| A long session was repeatedly parsed | Line numbering and attribution rescanned the prefix. Computing minutes reread the day. | Reuse independently validated line counts, turn context and interval anchors. Prefix hashes still read bytes. |
| Short exchanges never qualified and repeated reads filled model input | Size was checked before end or idle. Digests repeated equivalent reads. | Qualify a short completed exchange once and compress consecutive reads within a turn. More short exchanges can become billable. |
| A stopped long turn replayed completed chunks | The old resume point identified the turn start | Save a continuation line plus timestamp and upper line boundary. Checkpoint completed chunks. |
| Unsupported citations could appear authoritative | The supplied line number could be outside the available evidence | Check line membership where raw line times are available. Fall back to turn evidence. A valid reference still needs semantic review. |

The selected storage change is an optional, bounded projection. JSONL stays append-only and
JSON remains authoritative for human and provider records. Replacing the store, installing
another service or changing worklog math would expand migration risk without fixing the
observed losses. The worker keeps its existing lock, deadline, message priority, model hold,
budget and store-before-state checkpoints. Local appends do not wait for AI. Model failure
keeps deterministic fallbacks and the existing retry and left-out policies. There is no
distributed transaction across files or across a provider call and a local write.

## File inventory

Paths below are relative to the repository root. Only the changes for this task are listed.
Other local modifications in these files and elsewhere are outside this report.

| Responsibility | Files |
|---|---|
| Identity, execution proof, transcript paging and turn cache, new | `chitragupta/eventproof.py`, `chitragupta/reconcile.py`, `chitragupta/turncache.py` |
| Hooks, assistant adapters, transcript input and pause | `chitragupta/hook.py`, `chitragupta/assistants.py`, `chitragupta/sources.py`, `chitragupta/cli.py`, `chitragupta/dashboard/actions.py` |
| Worker, attribution and worklog projection | `chitragupta/agent.py`, `chitragupta/sessionevents.py`, `chitragupta/worktimeline.py`, `chitragupta/worklogcache.py` |
| Extraction, feature processing and rebuild | `chitragupta/extract.py`, `chitragupta/features.py`, `chitragupta/rebuild.py`, `chitragupta/store.py` |
| Evidence consumers | `chitragupta/kbnorm.py`, `chitragupta/sqlsent.py`, `chitragupta/replay.py`, `chitragupta/testruns.py` |
| Dashboard status and Health | `chitragupta/dashboard/api.py`, `chitragupta/dashboard/app/pages/health.js` |
| Regression tests and benchmark, new | `tests/test_session_reliability.py`, `scripts/benchmark_sessions.py` |
| Guides and release notes | `CHANGELOG.md`, `docs/architecture.md`, `docs/configuration.md`, `docs/development-context.md`, `docs/privacy.md` |
| Audit, guide and report, new | `docs/session-audit.md`, `docs/session-reliability.md`, `docs/session-validation.md` |

## Validation method

Windows AMD64, synthetic test homes, disposable repositories, loopback services, fake clocks
and stubbed model outputs. The comparison copied the benchmark script to the original checkout.
The first red suite had 9 failures and 1 error in 11 tests. A later incremental suite had
3 failures in 16. A failed extra pre-extraction checkpoint changed disk-full behavior. Removing
that extra checkpoint restored both existing save-order tests. A contradictory hook wrapper
could also trigger an incorrect diagnostic. The fix keeps the original runner check.

A final two-session failure injection exposed another issue. An unreadable file could make
the rest of a day appear complete. The worker now keeps the saved total and retries that
day, including across restarts. The active recent-ticket list is also compacted during
large imports. A follow-up check passed all 184 tests on Python 3.13 and all 53 on 3.10.

```text
python -m unittest tests.test_session_reliability tests.test_time_engine tests.test_time_model tests.test_unassigned_work tests.test_attribution tests.test_turn_capture tests.test_tick_checkpoint tests.test_data_loss tests.test_rebuild
python -m unittest tests.test_session_reliability tests.test_time_engine
```

The focused command used the modules below with `python -m unittest`. The same selection ran
with the available Python 3.10 executable. Eight additional regression cases were run as part
of the final `tests.test_session_reliability` suite. Counts from overlapping runs are separate.

```text
python -m unittest tests.test_session_reliability tests.test_debugging tests.test_tick_checkpoint tests.test_time_engine tests.test_data_loss tests.test_attribution tests.test_a16_session_attribution tests.test_assistants tests.test_capture_scope tests.test_turn_capture tests.test_kb_queries_sent tests.test_record_attribution tests.test_rebuild_history tests.test_rebuild tests.test_kb_migrations tests.test_worklog_attribution tests.test_worklog_pipeline tests.test_localworklog
```

The complete module comparison used one `python -m unittest tests.<module>` process for each
`tests/test_*.py` file with at most seven workers. It avoids losing the whole comparison on
a long-running integration test. This is separate from single-process discovery and can
expose machine-load and installation races. No assertions, timeouts, Git hooks or scanners
were disabled.

| Run | Observed result |
|---|---|
| Original module comparison | 3,605 tests in 197 modules, 3,481 passed, 107 failures, 7 errors, 10 skipped |
| First modified module comparison | 3,622 tests in 198 modules, 3,491 passed, 113 failures, 8 errors, 10 skipped. This intermediate run included 16 new tests and one unrelated additional test. |
| Comparison of failure names | All 114 baseline failures or errors also occurred in this run. Seven additional results are accounted for below. |
| Corrected checkpoints and diagnostics | `tests.test_tick_checkpoint` 21/21 and `tests.test_debugging` 15/15 passed on rerun. |
| Runtime and installation | `tests.test_runtime` 24/24 passed after a 40-second timeout. The two setup cases and plugin maintenance case passed together after source edits stopped. Earlier runs observed a package changing during copying. |
| `python -m unittest tests.test_session_reliability` | 31/31 on Python 3.13.15 and 31/31 on Python 3.10.22 in the time-focused runs, followed by an additional SQL approval regression in the final selection. Includes delayed and failed results, page splits, duplicate delivery, scope, rotation, damaged state and SQLite, failed writes, model outage, false citations, Health and randomized differential replay. |
| `python scripts/bump_version.py --check` | Passed. Both manifests and package agree on 0.6.0. |
| `claude plugin validate .` | Passed with warnings for root CLAUDE.md context and missing directory icon. The validator also reports limits on folder scanning. |
| `git diff --check` | Passed. New files were checked separately for control characters and trailing whitespace. |

The final extended selection added `tests.test_time_model` and `tests.test_unassigned_work`
and included all 32 reliability cases. The command was run against the updated source.

```text
python -m unittest tests.test_session_reliability tests.test_debugging tests.test_tick_checkpoint tests.test_time_engine tests.test_data_loss tests.test_attribution tests.test_a16_session_attribution tests.test_assistants tests.test_capture_scope tests.test_turn_capture tests.test_kb_queries_sent tests.test_record_attribution tests.test_rebuild_history tests.test_rebuild tests.test_kb_migrations tests.test_worklog_attribution tests.test_worklog_pipeline tests.test_localworklog tests.test_unassigned_work tests.test_time_model
```

Both Python 3.13 and Python 3.10 finished with 410 passed, one skipped and zero failures or errors.
The larger worklog tests emitted existing unclosed-file ResourceWarnings.

## Baseline failures

The names and counts below are reproducible on the original modules. This identifies
pre-existing failures in this environment without asserting that every cause is external.

| Suite group | Failures and errors | Evidence |
|---|---:|---|
| `test_a05_delivery`, `test_branch_step`, `test_branch_tracking`, `test_git_host_mcp`, `test_home_delivery` | 25, 7, 16, 3, 13 | Local Git fixtures could not clone or exercise the expected transport. |
| `test_personal_releases`, `test_relations`, `test_release_tracking`, `test_replaced_repos`, `test_share` | 1, 3, 27, 5, 1 | Git and repository fixture failures affect release and team-sharing coverage. |
| `test_db_model`, `test_safety_redteam` | 1, 4 | Junction creation denied, local clone and commit failures, hostile-config control did not execute. |
| `test_hook_launcher`, `test_mcpserver`, `test_replay_safety` | 2, 1, 1 | Launcher exits with Windows status 3221225794 or returns no protocol output. |
| `test_upgrade01`, `test_upgrade02` | 3, 1 | Shell-driven mock HTTP status and Bruno output missing, and a local commit test failed. |

## Final verification and scope

* `python scripts/scan.py --all` returned 91 deny-list hits, all in the existing untracked
  `Chitrgupta-review-report/` folder. No hit was reported in the files listed above.
  The folder and local scanner rules were left intact. The repository release gate remains red.


* The 386-test focused selection passed on both Windows interpreters (385 passed, one
  skipped per interpreter). A separate `python -m unittest tests.test_branch_guard` rerun
  passed 10/10 with a 195 ms p95 against its 200 ms limit. Two loaded runs measured 230
  and 231 ms, so the margin is small. The seven extra module-level failures have passing
  reruns. This is not a claim that the entire suite passed.
* `npm ci --offline --no-audit --no-fund` installed the locked development dependencies in
  the disposable baseline's `scripts/ui` using the existing local package cache. The checkout
  already had the matching Playwright Core. `python scripts/ui/run.py` used local Chromium
  against a synthetic server. Of 2,444 checks, 2,437 passed before and 2,436 passed after.
  Both failed the existing daily-metrics frame and six axe target-size checks on ticket
  database flow, requests and evidence in light and dark themes. One additional light-theme
  database-flow first view exceeded the threshold at 1,067 ms (baseline 960 ms). It did not
  reproduce on the dark pass. A second run using `python scripts/ui/run.py --no-db` had
  1,611 successful checks and the same seven existing failures. Database-flow first views
  passed at 775 and 732 ms. The timing is variable and needs a quiet-host check. Health passed
  layout, accessibility, read-only and error checks.
* Python 3.11 and 3.12, Linux and macOS were unavailable locally. The supported CI matrix
  was not triggered, as publishing this work was outside scope. Cross-platform behavior,
  production delivery, live provider effects, actual AI quality and cost are unverified.
* `python scripts/benchmark_sessions.py --snapshot` compared a 100-row, two-ticket session
  with fixed local time, a stubbed extraction and the same configuration. All 14 payloads
  matched after excluding the search latency field (5 ms versus 7 ms). The comparison
  covered raw text, day JSON, ticket JSON, day and ticket Markdown, context, dashboard,
  worklog, time breakdown, MCP day, releases, progress, PBC and search. This covers one
  deterministic scenario. Additional recovery intentionally changes incomplete histories.

## Measurements

Run `python scripts/benchmark_sessions.py` on each checkout using the same benchmark file
and interpreter. Numbers below are from the sequential before/after comparison on the same
machine. Other tests were running. Single samples are sensitive to contention. The delta
probe repeats ten times, idle three times. Cold ingestion, one append including the saved
minute rollup and time-only recomputation are single samples in milliseconds. Seed data
has a prompt every 50 events and repeated reads to stress long turns. This represents a
highly compressible workload.

| Sessions / events / tickets | Cold before / after | Idle median before / after | Append before / after | Minute calculation before / after | Append CPU seconds before / after |
|---|---:|---:|---:|---:|---:|
| 1 / 10,000 / 1 | 631 / 1,203 | 1.55 / 12.76 | 520 / 152 | 345 / 30 | 0.453 / 0.047 |
| 10 / 1,000 / 20 | 196 / 429 | 2.46 / 11.42 | 37 / 99 | 32 / 24 | 0.031 / 0.016 |
| 100 / 10,000 / 200 | 2,230 / 3,071 | 16.89 / 30.18 | 394 / 188 | 372 / 151 | 0.406 / 0.141 |
| 1,000 / 100,000 / 1,000 | 24,046 / 26,285 | 499.95 / 238.13 | 10,001 / 1,633 | 8,371 / 1,337 | 6.594 / 1.609 |

| Session count | Delta median / p95 before (ms) | Delta median / p95 after (ms) | Rows decoded before / after | Peak traced bytes before / after | Total bytes before / after | Added SQLite bytes |
|---|---:|---:|---:|---:|---:|---:|
| 1 long | 160.18 / 165.78 | 9.45 / 18.73 | 10,001 / 1 | 16,939,764 / 304,315 | 1,854,466 / 1,891,390 | 36,864 |
| 10 | 3.19 / 4.51 | 4.20 / 13.91 | 101 / 1 | 161,209 / 34,316 | 235,115 / 264,387 | 28,672 |
| 100 | 2.00 / 2.73 | 3.01 / 3.76 | 101 / 1 | 161,336 / 34,377 | 2,117,016 / 2,282,760 | 159,744 |
| 1,000 | 4.68 / 31.78 | 3.16 / 4.09 | 101 / 1 | 161,540 / 34,486 | 20,082,617 / 21,600,793 | 1,458,176 |

Peak Python memory is scoped to a single delta read with `tracemalloc`. The long-session
peak fell about 98%. The largest cold run used 8.67 versus 12.88 CPU seconds. File-open
audit counts on that cold run rose from 3,002 to 4,002 reads and stayed at one Python write
open. Append went from 1,003 to 1,004 read opens and one write open. SQLite native I/O,
subprocesses and operating-system block counts are outside this instrumentation.
Whole-day validation still reads file bytes and visits each file. This improves parsing
and memory on cache hits at a measurable cold-start and storage cost. It does not make
all work proportional to the number of new events.

| Other probe | Before | After | Interpretation |
|---|---:|---:|---|
| Missing prompts recovered, first eligible page | 0/100 | 100/100 | Zero duplicate recovered prompts after a second scan |
| Reconciliation time | 2.08 ms | 382.72 ms | Original scanner skipped the session. The new run appended 100 rows. |
| Model digest characters | 339,806 | 29,553 | 91.3% smaller on this repeated-read input |
| Planned model chunks | 3 | 1 | Potential calls only. No real model or token billing measured. |
| Interleaved SessionStart median / p95 | 235.07 / 244.70 ms | 234.75 / 242.52 ms | Process startup included |
| Interleaved prompt median / p95 | 276.25 / 288.77 ms | 284.11 / 309.05 ms | Slightly slower, repeat on a quiet host |
| Dashboard Today median / p95 | 0.55 / 20.50 ms | 1.00 / 25.33 ms | In-process, synthetic home |
| Search median / p95 | 1.35 / 7.10 ms | 1.85 / 12.28 ms | Same query, changed recovered data |
| Search index rebuild | 143.82 ms | 173.90 ms | Increased recovered input |
| 1,000 / 10,000 assistant events | 10.11 / 73.22 s | 9.70 / 96.92 s | Counts validated, large batch slower under concurrent load |
| Isolated idle tick | 122.50 ms | 63.76 ms | Separate time benchmark, variable host load |
| Time benchmark process peak | 80,879,616 bytes | 80,408,576 bytes | Process-wide, separate from delta memory |

Hook latency uses `python scripts/benchmark_sessions.py --compare-hooks <trusted-baseline>`
with 20 launches per version per event, alternating order. A prior non-interleaved run
showed much higher variance (SessionStart median 217 versus 399 ms). It cannot establish a
steady-state latency guarantee. The other benchmarks were `python scripts/benchmark_time.py`,
`python scripts/benchmark_assistants.py` and `python scripts/benchmark_dashboard.py --runs 5`.
With 10,000 synthetic tickets the dashboard first page returned 50 tickets with a warm
median of 84.94 ms and p95 of 94.21 ms. The cold quick-find request took 110.9 seconds on
the loaded host. This is an outstanding scalability risk. No UI timing was used as evidence
of provider freshness.

The updated checkout completed `python scripts/benchmark_sessions.py --stress` with
1,000 sessions, 1,000,000 events and 1,000 tickets. Cold ingestion took 109.41 seconds
(77.36 CPU seconds). Idle median / p95 were 219 / 245 ms. An append including the daily
rollup took 3.435 seconds, of which the separate time calculation measured 3.121 seconds.
The delta read decoded one event, took 3.59 / 4.15 ms median / p95 and peaked at 160,999
traced bytes. The synthetic home used 190,362,921 bytes including 4,194,304 SQLite bytes.
The original million-event run was omitted because the old day replay materializes all
events at once and the host had under 2 GiB free. There is no baseline speedup claim at
this scale. The smaller paired numbers above predate the final minute retry and recent-list
bound. The stress run included those changes.
The added test cases use forced small pages, long sessions, random arrival order and
restart boundaries. Detection still depends on available transcripts and running ticks.
The normal three-minute grace plus the next scheduled run is an expected delay, not a
measured end-to-end freshness guarantee.

## Additional evidence and release risks

SQL arguments in search or write-approval requests no longer count as execution.
Recognized query methods and the configured database query method are eligible.
A custom tool with an unrecognized name may require configuration.

The richer `python scripts/benchmark_sessions.py --evidence` fixture included a successful
edit, a SQL tool, a recorded HTTP status, a queued Markdown artifact and a stubbed two-step
database flow. Twenty outputs matched after normalizing temporary roots and omitting search
latency. The ticket contained an API call, a file, two query records, two flow steps and a
table relationship. The additional outputs were a ticket view, summary, artifact queue,
MCP ticket, MCP timesheet and branch status. This tests local representations, not external
delivery or the contents of a real artifact.

`python scripts/benchmark_debugging.py --runs 10` also verified expected lookup counts on
1,000 and 10,000 tickets. At 10,000, the index built in 113,888 ms. Warm median / p95 were
2.72 / 3.83 ms for a distinct match, 13.03 / 15.22 ms for common matches and 1.42 / 3.12 ms
for a miss. This is a separate read-only diagnostic lookup benchmark.

Remaining boundaries include the following.

* Native IDs and result evidence vary by assistant. Missing IDs, clock skew, identical
  operations across day boundaries, old cursors that already skipped gaps, rotated files
  without trustworthy timestamps, or an unavailable producer can leave gaps or duplicates.
  Recovery does not retroactively import previously baselined data. A transcript does not
  identify every internal producer. Keep internal jobs in their private sandbox.
* Partial raw files, damaged checkpoints and denied reads need attention. Index loss degrades
  speed. A new cache is useful only after an eligible successful ingest. Small or mixed files,
  late arrivals, changed settings and cache eviction can force full replay. Origins must be
  append-only for raw byte offsets to remain meaningful. Same-length in-place replacement
  of a fully consumed raw file does not schedule an automatic historical rebuild.
* The scan is paged, but reconciliation can still scan a day's corresponding raw session
  to find matches. Cold replay, a backlog of many files and preparation of a large model
  digest can still be expensive. Existing session cursors can grow with retained transcript
  count. Memory tests here do not establish a hard process-wide ceiling.
* A completed tool is an observation from its producer. Conflicting or missing metadata can
  lose evidence. Complex SQL wrappers may be missed. The normal post-tool hook contract is
  still trusted. Summaries, historical claims, informal notes and provider data have different
  strengths of evidence. A late prompt can change attribution on replay without automatically
  moving a previously saved model item.
* Review the failing integration fixtures on an unrestricted supported runner, repeat cold
  and warm latency checks, review the outstanding scan findings with their owner, integrate
  the newer branch deliberately, and run CI before deployment. No migration of the canonical
  data or rollback of real user records was performed.

## Downstream regression matrix

| Functionality | Previous behavior | New behavior | Compatibility status | Validation performed | Result | Remaining risk |
|---|---|---|---|---|---|---|
| Claude hooks and recall | Scoped append and cached context | Optional identity and completion fields | Additive | Hook and context tests, interleaved launches | Local capture passed | Shell launchers blocked in two tests |
| Other assistants | Namespaced adapters | Preserve safe IDs, reject negative results | Same v1 envelope | Assistant suite and 10,000-row stream | Counts passed, one suite skip | Large stream latency varied |
| Missing prompts and answers | Hook presence suppressed the file | Per-event comparison and retry | Intentional correction | Start-only, middle gaps, replay, 100 missing | 100 recovered, zero duplicates in probe | Old skipped offsets remain respected |
| Tool results | Invocation alone could count | ID pairing and failure veto | More conservative | Delayed read, edits, cancelled writes, SQL, tests, HTTP, PR | Passed | Opaque or out-of-order results can remain unknown |
| Repetition and delayed hooks | One matching hook hid repeated events | One-use matching, native IDs and physical references | Intentional correction | Random ordering, repeats and late arrivals | Passed | No-ID ambiguity |
| Capture privacy | Second read could bypass scope | Scoped raw replay and pause windows | Tightened | Ignore, time-only, resume, private paths, sandbox and rotation tests | Passed in focused suite | Manual pause-file deletion, old source metadata |
| Raw history and recovery | Offsets could advance past failed work | Store-before-state, verified read length, retry | Existing keys retained | Disk-full, partial writes, damaged state, retry and lock tests | Passed | No cross-file transaction |
| Turn attribution and session evidence | Prefix replay, separate derived index | Verified continuation and fallback replay | Same attribution rules | Clean replay differential, A16, capture and day boundary tests | Passed | Scope changes and late evidence can force replay |
| Time and timesheets | Shared interval and rounding engine | Same engine with verified anchors for saved minutes | No formula change | Random interval union, overlaps, worktree, manual and timesheet fixtures | Passed | Only tested scenarios establish parity |
| Local worklogs, calendar, Jira drafts | Recomputed from private history | Shared deduplicated event stream | Existing draft and adjustment semantics | Local worklog, attribution, pipeline, two snapshots | Passed | Incomplete sources affect drafts |
| Posting and Slack | Review gates and delivery ledgers | No change to permissions or transport | Preserved | Jira posting suite, top-up and worklog tests | 81 posting tests passed | No live submission or delivery |
| AI extraction and fallbacks | Size gate, replay and chunk retries | Short exchange trigger, compressed reads, line resume | Intentional trigger change | Stub model outage, rate-limit and chunk tests | Passed | Real cost and model quality unknown |
| Ticket JSON, briefs, Markdown and notes | Stable merges and preserved manual sections | Checked line references and scoped inputs | Readable historical schema | Rebuild, migrations, render, brief and snapshots | Passed | Some pre-upgrade claims lack evidence |
| SQL, edits and knowledge | Completion inferred too broadly | Stronger evidence gates | Older transcript claims retained, new proof stricter | Query, record and file evidence tests, rich snapshot | Passed | Unrecognized client syntax |
| API replay, Bruno and artifacts | Request and artifact queues | Separate observed attempts, no transcript file reread | Existing queue format | Synthetic HTTP and artifact queue, replay and upgrade tests | Partial | Shell-driven replay and Bruno failures in baseline |
| Database flow and Evidence Graph | Derived from scoped records | Same boundaries, stricter source proof | Preserved | Database ingestion, migration, privacy, graph and flow suites | Partial | Windows junction test denied |
| Branch, delivery and releases | Cached Git and provider evidence | Only eligible tool evidence reaches tracking | Provider contract unchanged | Branch status snapshot, guard, tracking and release tests | Partial | Local Git transport failures |
| Progress, PBC, profile and team sharing | Derived activity and separately shared records | Same consumers | Local parity | Progress, PBC and release snapshots, profile and sharing tests | Reports matched | Team repository clone failed |
| Search and MCP | Separate search index and local views | Same query and tool contracts | Preserved | Search rebuild, lookup probes, MCP snapshots | Local outputs matched | Windows MCP launcher returned no output |
| Dashboard and Health | Last run and warnings | Adds six bounded numeric processing fields | Additive route response | Health privacy test, browser and local API probes | Health passed | Existing layout and target sizes, variable timing |
| Setup, scheduler, upgrades and rollback | Existing generation and migration locks | Optional cache created on demand | No mandatory conversion | Runtime, setup, plugin, scheduler, rebuild and migration tests | Runtime rerun passed | Shell upgrade checks failed on baseline |
| Safety and repository release gates | Guard, scanner and pre-commit | Same gates in force | No exceptions added | Static safety, red-team, version, validation and scan | Release blocked | Existing scan hits, denied junction and transport tests |
