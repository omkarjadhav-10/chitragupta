# Time calculations and Jira assignment refresh

## Summary

The saved day records session time. Timed manual entries replace the activity they cover in combined reports. Jira has its own eligibility checks, prior worklogs and posting ledger. To inspect all three totals, select the recorded time on **Today** or expand **How was my time calculated?** in **Worklog → Day**. To refresh assignments, use **Today → Active tickets → Refresh Jira**.

This change keeps the Python standard-library runtime, the local data formats and the existing background worker. Jira assignment refresh uses a read-only search. Viewing a time breakdown cannot post a worklog.

## Audit and causes

The comparison point is `50c5ac2`. Hook JSONL and recovered transcripts feed the agent. It applies capture rules, deduplicates recovered events and attributes each turn. Saved day and ticket minutes feed Today, History, ticket detail, daily Markdown, progress and PBC evidence, and MCP `get_day`. The worklog additionally interprets navigation, time-only sessions, worktree evidence and provider facts. The calendar is the source of manual entries.

- Separate rounding of each ticket lost a minute when two shares were 2.5 minutes each. Repeated intervals on one ticket must share a single clock.
- The weekly, monthly, heatmap and MCP aggregation paths added manual durations without their windows. CLI hours omitted these adjustments. Jira already deducted the intersection, but preview metadata still used the original sum.
- Reports opened historical day files before applying the requested date filter. The old raw-file reader also allocated the entire prefix to count line numbers on resume.
- The old Active tickets list waited for the next scheduled search. A partial page could remove a cached ticket merely because its key occurred in an invalid or contradictory row. Some provider errors arrived as generic search failures.
- Calculation, persistence, cache access and presentation shared orchestration modules. Multiple implementations could change independently.

### Before

```mermaid
flowchart TD
    H["Hook and recovery"] --> A["Agent attribution"]
    A --> R["Round each saved bucket"]
    R --> S["Day and ticket records"]
    S --> D["Recorded views and CLI hours"]
    S --> W["Week, month and calendar"]
    S --> M["MCP aggregation"]
    C["Calendar entries"] --> W
    C --> M
    A --> J["Local worklog and Jira rules"]
    C --> J
    J --> P["Review and receipts"]
    T["Scheduled agent"] --> Q["Assigned search"]
    Q --> L["Cached list on Today"]
```

### After

```mermaid
flowchart TD
    H["Raw sessions and recovery"] --> A["Shared capture and turn rules"]
    A --> U["Interval union and allocation"]
    U --> S["Saved daily rollup"]
    S --> D["Recorded views and evidence"]
    S --> R["Daily adjustment calculation"]
    U --> R
    C["Manual entries"] --> R
    R --> V["Calendar, periods, CSV, CLI and MCP"]
    U --> W["Worklog timeline and eligibility"]
    E["Git, requests and Jira facts"] --> W
    C --> W
    W --> J["Measured entries and deductions"]
    J --> P["Review, preflight and receipts"]
    R --> B["Local time breakdown"]
    J --> B
    P -. "Read only" .-> B
```

```mermaid
flowchart TD
    F["Refresh Jira"] --> I["One scoped request"]
    I --> Q{"Due and allowed?"}
    T["Background tick"] --> Q
    Q -->|Wait| L["Keep valid cache"]
    Q -->|Yes| S["One read-only search"]
    S --> V{"Verified response?"}
    V -->|No| E["Record retry and reason"]
    E --> L
    V -->|Partial| M["Merge verified changes"]
    V -->|Complete| R["Replace list"]
    M --> D["Scoped list on Today"]
    R --> D
    L --> D
```

## Implementation by stage

| Stage | Delivered change | Main verification |
| --- | --- | --- |
| P0-01 | A pure interval sweep, workday clipping and total-preserving rounding. Saved rollups and worklog projections share the time primitives. | `test_time_engine`, `test_time_model`, `test_turn_capture` |
| P0-02 | Timed precedence, untimed additions, conflict review, conservative Jira flooring and shared daily report data. | `test_combined`, `test_manual_conflict_and_removal`, `test_worklog_post_topup` |
| P1-01 | A local read-only explanation, 40 blocks per page, keyboard-accessible rows and a link to the existing comparison view. | `test_breakdown_is_private_paged_and_read_only` and browser case `timeDetails` |
| P1-02 | Protected manual intent, coalescing, validated interval, failure classification, partial merge and scope checks. | `test_assignment_refresh`, `test_a10_home_sync` and browser case `assignmentRequest` |
| P1-03 | Extracted capture projection, period reports, JSON cache, worklog presentation and MCP formatting. The old entry points remain. | Dashboard, CLI, MCP, posting and worklog performance tests |

## How the minutes are calculated

1. Apply the configured capture rules and turn attribution. Ignore session start and end markers. Order valid timestamps per session by instant. The next prompt starts a new turn. A gap **greater than** the configured idle threshold splits a turn. The defaults are 15 minutes idle and a 5-minute reading allowance after the last event of each part. A zero allowance stays zero.
2. Clip intervals to the configured local workday. Each boundary is resolved independently so a day can span a clock change. The preceding day's session tail provides context only. Intervals include their start and exclude their end.
3. Sweep sorted boundaries. Count distinct active owners, including unticketed groups. Each instant counts once. Share it equally among different active keys. Repeated sessions on the same key increase its reference count only. A cumulative share clock uses integer microseconds and rational division for uneven shares. A summary needs O(n log n) sorting and linear additional space. Detailed shares cost additional space proportional to the memberships returned.
4. For recorded minutes, floor each share and distribute the missing whole minutes by largest fractional remainder. Ties prefer the allocation that rounds to an even number and then stable key order. The final sum equals the rounded daily union. Periods sum those daily allocations.
5. For combined time, replay only days that need a timed correction against saved capture. Pause automatic shares inside manual windows. Simultaneous entries on the same ticket count once. A conflict between tickets stays unassigned during the intersection. Preserve the original lines. In the draft, overlapping lines on one ticket join into one entry, and overlapping lines on different tickets are held for review. Untimed entries add their full amount. Correct a line with `/cg:log untime:` and `/cg:log time:`. See [worklog planning](worklog-planning.md#understand-the-days-total).
6. Local worklog evidence can include additional time-only sessions and configured lead-up estimates for commits and Bruno requests. Jira can also use cached comment evidence. Additional estimates exclude time already covered by session intervals. Branch changes and ticket selections refine ownership without creating duration. Jira eligibility checks use the existing profile, assignment, status and pull request policies. Jira floors per ticket after manual replacement and deducts existing worklogs. Preview, Slack composition and the review flow share this measurement. A daily target never increases recorded minutes.
7. The detailed view uses the same worklog snapshot and reconciles a draft in memory. Pending time is shown before manual replacement. Cached logged minutes and protected receipts can refer to the same Jira records. Remaining time is a review candidate subject to a fresh duplicate check and approval. Missing evidence is labeled. The page does not fetch Jira, invoke a model or authorize posting.

| Input | Result |
| --- | --- |
| 10:00–11:00 captured, 10:45–11:15 entered manually | 60 captured, 15 covered, 75 combined. The automatic ticket keeps 45 and the manual ticket gets 30. |
| 10:00–11:00 and 10:30–11:30 on different tickets | 90 unique minutes, 45 per ticket. |
| Two equally eligible tickets during the same five minutes | General allocation is 3 and 2. Jira allows 2 and 2 and shows one minute of remainder. |
| Three simultaneous sessions on one ticket for an hour | 60 minutes. |
| 09:00 and 09:30 with a 15-minute idle limit and 5-minute tails | Two five-minute windows and a 25-minute gap. |
| Historical 60 minutes, no raw evidence, 30-minute correction | The saved 60 remains intact. Combined reports retain 90 with overlap marked unknown. |

![Expanded worklog calculation and timeline using synthetic activity](images/dashboard-time-details.png)

### How 4h 55m can arise

For an illustrative day, one ticket has active intervals covering 09:00–11:30 (150 minutes), and another covers 11:00–13:55 (175 minutes). These are already active windows after any idle splits and allowances. Together they contain 325 session minutes. The 30 minutes from 11:00–11:30 occurred once. **325 − 30 = 295 minutes, or 4h 55m.** The tickets receive 135 and 160 minutes. There is no second deduction for idle time. With no adjustments, an eight-hour target has 3h 05m left. This example uses synthetic intervals only.

## Jira scheduling, storage and recovery

![Active tickets showing the refresh control and last successful Jira check](images/dashboard-assignment-refresh.png)

- A protected `POST /api/actions/assignment-refresh` accepts an empty JSON object. Host, Origin, token, request size and rate limits still apply. The existing agent performs the search under its lock. Multiple tabs and concurrent checks share the pending request. A result younger than five minutes is reused.
- The default scheduled interval remains 180 minutes. Set `mcp.jira.assignment_refresh_minutes` in Settings under Jira to an integer from 15 to 1440. A queued request waits for an eligible tick, normally within five minutes. Pausing, a server backoff or the evening budget reserve can delay it.
- The existing cache holds up to 100 rows. One search requests at most 50. A complete result replaces the list. A partial result updates verified rows, retires confirmed completed or reassigned keys, and labels retained rows with their previous observation time. Invalid searches preserve the last usable result. Reopened tickets can return on the next verified page.
- The single new intent file `.worklog/cache/jira-active-request.json` holds a timestamp, scope digest and list generation. A newer attempt consumes the intent. The next request replaces it. A stale, malformed, mismatched or 24-hour-old intent has no effect. Scheduled checks recover if it is missing. The accepted identity, source, project and status binding is rechecked before and after the call. A changed binding hides the old list.
- The job records its start before the search. An interruption leaves a retryable attempt. Ordinary retries wait 5, 15 and then 60 minutes. Authentication errors wait at least an hour, but **Refresh Jira** skips that wait, because only you can fix the sign-in. Rate limiting honors numeric retry seconds up to one day, otherwise at least 15 minutes. The dashboard shows a fixed failure category. It never needs the provider's raw error.
- Assignment search reuses the existing read-only MCP job. Card imports still need their own request. Assignment refresh cannot post a worklog or supply worklog evidence. Hooks and time calculations work offline.

## Upgrade and data safety

No migration or dependency change is needed. Existing JSON, JSONL, Markdown, SQLite data and original calendar lines stay in place. No historical backfill runs on upgrade. The previous assignment cache with full rows under `complete` remains readable. New successful checks retain the last complete timestamp without copying the rows again. The existing bounded timeline cache includes reader and time-engine source changes in its digest. Detailed blocks are request-local and never persisted.

An unchanged daily rollup leaves its update timestamp alone. Recalculation preserves a saved day when there are no usable raw records. When retained events cannot reproduce the saved allocation, reports preserve saved minutes and flag unknown timed overlap. A difference of one minute per ticket is only rounding by an earlier version, so the timed entry is still applied. While a day has events the background run has not read yet, its timed entries are applied to the events themselves. A provisional day view before the first rollup is labeled separately. Raw evidence lost to retention cannot be reconstructed.

The duration rules use review version 3. This conservatively asks for fresh review of older open drafts, even when the minutes happen to match. Existing approved artifacts and posted or unresolved ledger records stay on disk. The posting path still checks the review basis, ownership, protected ledger parts and fresh Jira worklogs. No approval is granted from inspection.

## Performance and storage measurements

Windows AMD64, Python 3.13.15. The same `scripts/benchmark_time.py` ran against an isolated archive of `50c5ac2` and this checkout on the same machine, alternating order in three pairs. The table uses the median of the three run medians. Each run times three calls, or five for repeated day, period and calendar queries, then takes one separate `tracemalloc` sample. The input list exists before tracing starts. Process peak working set includes input construction. A separate test suite was running, so small timing differences, particularly process startup and ticks, are noisy.

Synthetic data used 16 concurrent sessions, up to 300 ticket keys, 365 day files and a timed adjustment on the requested day. The Jira fixture supplied 50 rows, the search limit. The hook probe times an internal SessionStart subprocess with the early exit. The idle tick isolates scheduling and state work by mocking Git, transcript recovery, new work and delivery. These are local measurements, with no remote latency.

| Workload | Before ms | After ms | Before peak bytes | After peak bytes |
| --- | ---: | ---: | ---: | ---: |
| 1,000 events | 1.410 | 0.774 | 129,384 | 42,492 |
| 10,000 events | 12.068 | 8.480 | 843,800 | 272,124 |
| 100,000 events | 158.269 | 106.537 | 7,328,504 | 2,224,384 |
| Stored day API, preview off | 1.059 | 0.861 | 15,684 | 15,684 |
| One ISO week | 49.324 | 4.356 | 144,454 | 40,468 |
| One month | 50.974 | 4.434 | 144,453 | 40,047 |
| Single-day calendar with correction | 0.713 | 1.715 | 15,373 | 39,645 |
| Internal hook startup | 81.674 | 48.790 | 59,106 | 59,106 |
| Expanded time breakdown | N/A | 11.784 | N/A | 166,452 |
| Repeated rollup and save | 9.889 | 5.580 | 71,405 | 70,515 |
| Mocked 50-ticket refresh | 75.820 | 40.531 | 223,148 | 188,310 |
| Assignment tick without changes | 7.854 | 8.752 | 112,430 | 90,045 |
| Isolated idle agent tick | 45.288 | 52.874 | 94,748 | 96,108 |
| Process peak working set | — | — | 94,289,920 | 80,158,720 |

| File or storage check | Before | After |
| --- | ---: | ---: |
| Day API reads, total / distinct | 9 / 4 | 9 / 4 |
| Week reads, total / distinct | 364 / 364 | 14 / 4 |
| Month reads, total / distinct, after week | 0 / 0 | 13 / 3 |
| Calendar reads, total / distinct | 6 / 1 | 12 / 2 |
| Four detailed reads, total / distinct | N/A | 86 / 20 |
| Calendar total in minutes | 90 | 75 |
| Reporting fixture size / read-only growth / rewrites | 29,099 B / 0 B / 0 | 29,099 B / 0 B / 0 |
| New turn, distinct daily JSON files read / total read opens | 1 / 11 | 1 / 11 |
| New turn, growth / new or rewritten files | 977 B / 2 | 977 B / 2 |
| Unchanged rollup, growth / files rewritten | 0 B / 1 | 0 B / 0 |
| Jira cache after search | 15,463 B | 7,593 B |
| Jira fixture growth / new or rewritten files | 15,482 B / 3 | 7,612 B / 3 |
| Unchanged assignment runs, growth / rewrites / extra mock calls | 0 B / 0 / 0 | 0 B / 0 / 0 |
| Ten refresh requests, growth / files / extra mock calls | N/A | 157 B / 1 / 0 |
| Idle tick growth / existing state files updated | 0 B / 2 | 0 B / 2 |

The file counters cover the synthetic home only. Four due attempts, including the traced pass, caused exactly four mocked searches on each build. The added request did not run a search during the click. Idle ticks still update existing housekeeping files. The extra 157 bytes are the one expiring request. This exercise did not measure disk use over months of real activity.

### Trade-offs

- The previous week scan warmed almost the entire year. The following month needed zero extra opens but still traversed that history. The new reader bounds the year and period before opening day records. It loads raw evidence only when necessary to resolve timed corrections. This explains the extra calendar and warm-month reads. The single-day calendar now returns 75 instead of 90, at a median cost of 1.002 ms extra.
- An unchanged assignment check now consults the request file and validated schedule. The median cost rose by 0.898 ms. The idle path includes the same check. Idle ranges overlapped (41.837–58.982 ms before and 43.733–55.363 ms after). The measured median rose by 7.586 ms. No extra background service, provider call or ongoing storage growth was needed. The measurements do not establish that hook startup improved. Its process timings varied widely.
- Parsing complete JSONL records streams the file and counts old line numbers in 64 KiB chunks. The detailed view still computes the selected day's timeline and bounded carry evidence on demand. Pagination limits the reply and DOM. Computing the total still requires the entire day's evidence. Large simultaneous membership lists cost more than a summary. No extra persistent event index was introduced.

## Verification results

- **PR checks** - All 191 focused Python tests passed, including the new time and refresh tests, dashboard API, scoped assignment sync, static safety checks and worklog top-ups. The two new browser cases passed in both themes. The isolated proposed tree passed the full local deny-list and secret scan.
- **Windows limitations** - Wider checks encountered failures while setting up local Git clones, launching shell commands and creating junctions in the restricted Windows environment. The same operations also failed on the unchanged base. Run the full suite on a host with working Git Bash and junction support before treating it as green.
- **Targeted Python suite** — 774 tests in 263.983 seconds, 773 passed and one skipped on Windows because it needs a POSIX time zone switch. This run covers capture, turn attribution, calendar, CLI, MCP, settings, permissions, assignment, Jira eligibility, worklog composition, posting and recovery. After adding two example assertions, a final 41-test run across the time engine, refresh requests and cross-ticket posting passed. Counts overlap.
- **Regression reproduction** — the original synthetic 60 + 30 case yielded 60 captured, 60 local, 75 Jira, 90 week/calendar/MCP and 60 CLI. The revised result is 60 captured, 60 local and 75 across those combined reports. For two equal 2.5-minute shares the old recorded day was 4, the new one 5. The draft stayed at 4. Two overlapping manual entries on different tickets previously yielded a 120-minute calendar. The same fixture now gives 75, including 15 unassigned, and holds the two manual entries for correction.
- **Existing tests** — a January 1 fixture previously required the same calendar year on every week CSV mark. The original checkout reproduced that failure. The revised assertion checks the ISO week of every calendar mark, the exact set of marks, and the exact requested week for every activity row. An earlier test also detected the plugin changing while a synthetic runtime installation was in progress. Rerunning with stable source passed. The Windows test process used the working Python interpreter and the launcher's existing Python fallback because the separate `py` launcher could not discover an interpreter.
- **Browser** — `python scripts/ui/run.py` passed with 2,444 successful checks in the synthetic home. The new cases verify a lazy read, keyboard expansion, responsive layout, a single refresh request, failure and recovery. Both themes were checked at 320, 390, 768, 900, 1280 and 1440 pixels. External responses are simulated.
- **Version and plugin** — `python scripts/bump_version.py --check` passed at 0.6.0. `claude plugin validate .` passed with existing notices about root `CLAUDE.md` context and a missing catalog icon. `git diff --check` passed.


## Acceptance criteria

| # | Criterion | Status | Evidence |
| ---: | --- | --- | --- |
| 1 | Shared deterministic engine | PASS | `timeengine` is used by capture, reports and worklog projections. The seeded randomized union test runs 80 comparisons against a per-second oracle. |
| 2 | Automatic and manual overlap | PASS | `test_combined`, nested, conflicting, untimed, removal and no-ticket fixtures. |
| 3 | Concurrent sessions | PASS | `test_repeated_sessions` and `test_equally_eligible_parallel_worktrees` verify 60 and 45 + 45 minutes. |
| 4 | Rounding | PASS | `test_rounding`, `test_breakdown_rounding` and `test_jira_does_not_round_a_short_minute_up`. |
| 5 | Daily, weekly and monthly reconciliation | PASS | Calendar, week and month all give 75 in the correction fixture. |
| 6 | API, CLI, MCP and CSV consistency | PASS | `test_combined` checks both periods, 45 minutes on the automatic CSV row and 1.25 hours in MCP. |
| 7 | Inspect recorded time | PASS | Lazy read, keyboard interaction, redaction, pagination and `test_four_hours_fifty_five`. |
| 8 | Nonblocking Jira refresh | PASS | Browser action and `test_write_protection_and_coalescing` leave one intent. No provider call on click. |
| 9 | Preserve valid Jira cache | PASS | Invalid, duplicate, interrupted, offline, timeout, authentication and partial-result tests. |
| 10 | Limit external calls | PASS | Ten clicks produce zero extra calls in the benchmark. Repeated concurrent requests, reserve checks and rate-limit delay tests pass. |
| 11 | Modular responsibilities | PASS | Separate capture, reporting, presentation and cache modules. Fewer files read for one week. Public entry points exercised by targeted tests. |
| 12 | Existing features remain functional | UNVERIFIED | The integration and browser suites exercise existing workflows. Full compatibility cannot be certified while repository-wide tests fail. |
| 13 | Historical access | PASS | Retention, unreadable raw data, partial JSONL resume and existing older cache fixtures. |
| 14 | Approval and receipt protection | PASS | `test_read_only_breakdown_keeps_the_posted_hour_frozen`, posting, cap, replay and top-up tests use a fake Jira. |
| 15 | Memory and storage measured and optimized | PASS | Three paired runs show lower peak interval allocations, a smaller assignment cache and no repeated daily rewrite. Trade-offs are shown above. |
| 16 | Regression and integration validation | PARTIAL | Focused tests pass. The full local suite is not green. See the Windows limitations above. |
| 17 | Browser validation | PASS | Full browser harness completed in both themes. |
| 18 | Preserve safety boundaries | UNVERIFIED | Targeted Origin, Host, token, posting guard, profile and read-only checks pass. The proposed tree passed the scanner. OS-level junction and Git checks need a host that permits those operations. |
| 19 | Documentation and changelog | PASS | Architecture, configuration, dashboard, scheduling, worklog and safety guides plus the changelog are updated. |

## Limits

Windows was the available runtime. Linux, macOS, the full supported Python version matrix and live integrations remain unverified. The tests use temporary homes and mocked integrations. The fixtures use synthetic worklogs and stubbed integrations. Assignment freshness still depends on the scheduler and Jira availability. Profile and project changes can hide the last list until a new check succeeds. The retained historical totals cannot prove overlaps after source retention.

## Files changed

Paths below are relative to the repository root. The dashboard screenshots in `docs/images/` use synthetic records. Existing compatibility entry points remain in their original modules.

| Area | New files | Updated files |
| --- | --- | --- |
| Time and ingestion under `chitragupta/` | `timeengine.py`, `capturetime.py`, `timeviews.py` | `agent.py`, `common.py`, `sessionevents.py`, `timesheet.py` |
| Worklog under `chitragupta/` | `worklogsummary.py` | `jiraworklog.py`, `jirapost.py`, `localworklog.py`, `worklogattr.py`, `worklogcache.py`, `worktimeline.py` |
| Assignments and access under `chitragupta/` | `mcpformat.py` | `assignment_sync.py`, `mcpjobs.py`, `settings.py`, `cli.py`, `mcpserver.py` |
| Dashboard under `chitragupta/dashboard/` | `dayreports.py`, `readcache.py`, `timebreakdown.py` | `actions.py`, `api.py`, `assignments.py`, `server.py` |
| App under `chitragupta/dashboard/app/` | `lib/assignment-refresh.js`, `lib/time-details.js` | `pages/timesheet.js`, `pages/today.js`, `pages/worklog.js`, `worklog.css`, `horizon.css` |
| Validation | `scripts/benchmark_time.py`, `tests/test_assignment_refresh.py`, `tests/test_time_engine.py` | `scripts/ui/regressions.js`, `tests/test_dashboard.py`, `tests/test_worklog_post_topup.py` |
| Documentation | `docs/time-and-sync.md` | `CHANGELOG.md`, `docs/architecture.md`, `docs/configuration.md`, `docs/dashboard.md`, `docs/dashboard-navigation.md`, `docs/development-context.md`, `docs/safety.md`, `docs/scheduling.md`, `docs/worklog-planning.md` |

## Reproduce the checks

Use an isolated development checkout with the [development environment](development.md), synthetic fixtures, a configured local deny-list and the supported Python toolchain. From the repository root run the following commands. The browser harness uses the repository's existing Playwright dependency. Run `npm ci` in `scripts/ui` first if it is absent.

```sh
python -m unittest discover -s tests -t .
python -m unittest tests.test_time_engine tests.test_assignment_refresh tests.test_worklog_post_topup
python scripts/benchmark_time.py
python scripts/bump_version.py --check
python scripts/scan.py --all
claude plugin validate .
python scripts/ui/run.py
git diff --check
```

To reproduce the comparison, extract `git archive 50c5ac2` into a separate temporary directory, copy the same benchmark script into its `scripts` folder and run the two copies with the same Python executable. The benchmark uses isolated test homes, mocked providers and a synthetic clock. No live account is needed. For the UI, check the recorded-time link and the expandable rows in both themes, then exercise the mocked refresh and retry states. A scan failure remains a reason to withhold a commit.
