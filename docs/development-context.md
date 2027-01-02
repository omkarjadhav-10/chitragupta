# Development Context

This is persistent project context requested by the repository owner. Use it alongside `CLAUDE.md` when developing Chitragupta. The contributor contract defines the rules; current code and `CHANGELOG.md` establish implementation details and release status.

## Session reliability

[Session recovery and checkpoints](session-reliability.md) describes the raw evidence contract.
Use `eventproof` for identity and tool completion, `reconcile` for bounded Claude transcript reads
and `sessionevents` for common attribution. Only the tick publishes `turncache` projections.
A cache hit must be equivalent to replay with current rules. Raw JSONL and saved JSON own history.
Never use the projection as posting authority or recover tool outputs during a rebuild.

## Why We Build It

Engineering knowledge becomes scattered across Claude Code sessions, tickets, branches, SQL queries, API requests, and investigation artifacts. Reconstructing that work wastes time and loses context between sessions.

Chitragupta preserves a persistent memory of engineering work: what happened, what was discovered, how to reproduce it, and whether changes reached their required delivery branches. Automatic daily notes, standups, and Jira-worklog drafts make that memory useful immediately. Future Claude sessions should retrieve recorded evidence and build on it.

## What We Build

The `cg` Claude Code plugin produces daily notes, ticket histories, reusable requests, database flows, artifacts, timesheets, and a knowledge base. Users access these through explicit `/cg:` commands, a local dashboard, and an automatic recall skill backed by read-only MCP tools.

Slack, Jira, database MCPs, and Git hosts are optional integrations. The core works without them. Evening worklogs are composed locally and optionally sent as a Slack DM to the user. The only Jira write is adding a reviewed worklog. `jirapost.py` accepts typed command approval or a separately enabled, single-entry dashboard confirmation (`dashboard/jiraactions.py`, `safety/approval.py`). Both paths check the review, existing worklogs and posted ledger before a pinned `jira_add_worklog` job. Dashboard edits share the posting draft and leave the evening message unchanged.

[Local worklogs](worklog-planning.md#local-worklog) replay the durable hook and transcript events,
Git checkout history, day records and calendar in `localworklog.py`. The dashboard and `cli worklog local`
read that projection without creating a draft. The shared timeline accepts exact-worktree HEAD moves
only where earlier branch evidence supports them. `worklogrefresh` includes measured branch candidates
in its existing scoped read queue. Jira evidence annotates local rows after branch decisions. Keep local
rows out of the sender, posting hash and posted ledger. The v2 disposable timeline cache retains the last
hook confirmation internally. An old cache is ignored and rebuilt from raw files. The refresh revision
is recomputed and attribution rules v7 require a fresh review for changed draft time. No canonical
records, credentials or past receipts are migrated.

## How It Works

Team Notes uses `share.py` for redacted publications, `teamnotes.py` for destination refresh, local receipts and optional diagnostic hints, and `teamsearch.py` for retrieval and explicit answers. Keep scheduled sync separate from publishing. Hooks read only the bounded local hint cache for team matches. Review evidence uses successful local publications and the current ticket scope. See [Team sharing](sharing.md).

The My progress PBC review uses `pbc.report` for the dashboard, CLI and read-only MCP tool.
It groups confirmed activity from Progress by ticket and joins only explicit, self-reported
impact notes. The `pbc-note` dashboard action checks the revision under a lock before saving
to `data/pbc/YYYY-MM.json`. Daily reflections stay private. See [Progress](progress.md#pbc-review).

The Releases board reads a scoped monthly projection from `release.month_overview(workspace=True)`.
`releasework.py` projects the private checklist, computes readiness and reminders on each evaluation,
and validates decisions under the agent lock via the dashboard's `release-work` action. Keep confirmation
records local and independent of Git, Jira and deployment evidence.
The guarded early agent step in `personalrelease.py` binds the private commit cache to the profile
and Jira source. Keep contribution rows read-only, separate from the assigned-ticket projection, and
count explicit authorship only. Use `personalrelease.record_reviews` under the agent lock for
reviewed replacements. The old and new IDs must be from the same repository. The dashboard receives
only actionable commit rows and aggregate counts. See [Release tracking](releases.md).

1. Fast hooks capture redacted session events without network or model calls.
2. A scheduled background tick normally runs every five minutes, also ingesting eligible transcripts, commits, requests, SQL scripts, and manual notes.
3. Constrained `claude -p` calls extract structured findings. Code validates results, merges stable identifiers, and renders documents while preserving personal notes. Extraction failures have a deterministic fallback.
4. JSON holds canonical records, Markdown provides readable outputs, and SQLite indexes search. The dashboard and MCP server expose this knowledge.

[Multi-agent capture](assistants.md) is opt-in. `assistants.py` maps local Codex and Gemini CLI hooks or a bounded
v1 JSON Lines stream into `hook._record`. The existing raw schema, tick and MCP tools are shared. External
session IDs encode a hash of the assistant and native ID with a readable suffix. Only Claude Code manages
command marks, session titles and maintenance. `hookrecall.py` checks the current personal scope before
returning one cached ticket. Run `python3 -m unittest tests.test_assistants` for cross-client regressions
and `python3 scripts/benchmark_assistants.py` for capture time and peak process memory on synthetic streams.

Database investigation ([database.md](database.md)) is one evidence-graph backend under `data/db/` for the dashboard's workspace, the CLI, MCP tools, search and recall: flows are explained from catalog, code and sample evidence with their basis labelled, a record is traced only through a reviewed plan the safety guard pins, and impact and comparison are computed from cached metadata. Every read is access-checked against the approved scope and never queries, and the live database MCP remains unverified (synthetic fixtures only).

The Companion ([companion.md](companion.md)) turns a ticket into a recoverable task under `data/workflows/`: requirement baselines, immutable plan versions, an explicit STATE-01 stage machine, hash-checked checkpoints published atomically with expected revisions, evidence drawn from canonical ticket records (ingest watermark apart from the acknowledged cursor), and one bounded projection service shared by the dashboard, `cli companion`, `/cg:plan`, `/cg:resume` and an optional native mod (`companion/`: one pane with Task, Tasks, Updates and More over the read-only `companion_read`, plus one explicit-press navigation action, `companion_open_workspace`, that opens an exact loopback dashboard page through `safety/browser.py`). Execution is never Chitragupta's: an approval prepares text the developer pastes into an ordinary Claude turn. Paid planning calls are explicit, reserved against the daily cap and off until a per-call ceiling is set; optional Gemini Decision 1 jobs refresh Jira and classify plan coverage or completion evidence through a fixed Google endpoint, live Jev evaluation remains blocked, and native panes are verified only with Claude Code's offline mod test kit.

The [personal ticket map](dashboard.md#my-ticket-map) projects every visible worklog ticket, whatever its Jira status, with its stage (`ticketmap.stage_of`), session minutes (`api._ticket_minutes`), dated day, ownership basis and connections directly from scoped records. The map (`pages/ticket-map.js` and `lib/starfield.js`) places dots over a local forest illustration, sizes them by tracked minutes and keeps the selected ticket, comparison, resource group and stage in the route. The `/api/ticket-map` response lists endpoints and tables shared by more than eight distinct scoped tickets in `groups` (key, kind, text and sorted ticket keys in `tickets`). Only the expanded group draws its connections. Smaller sets keep pairwise evidence in `edges`.

Branch delivery checks read branch tips after the scheduled fetch. The tracker rechecks unresolved gaps on a new fetch even if the tips did not change. Today expires unverified gaps and uses the progress freshness window. A shared QA squash can prove delivery without granting PR ownership. Unresolved alerts that depend on a target branch keep the linked repository eligible for checks after the activity window closes. Activity-derived time is approximate. A versioned stable runtime survives plugin path changes. Runtime code uses Python's standard library; the dashboard uses JavaScript modules and vendored Preact without a frontend build step.

A05: `deliveryhistory.py` decides whether a target still holds a change. `Repo.history(ref)` reads one bounded log per target tip and refresh, shared by every ticket; `History.trace` replays introductions, merges (git's three-way rule) and explicit reverts in graph order to present, absent or undecided; `verify` compares a revert's patch with its target's reversed patch. `delivery.Checker` turns that into cells with a `path` of full commit ids, and undecided reads `check` with a `review` code. Raise `deliveryhistory.ALGO` whenever a verdict rule changes: it is part of the saved signature, and `delivery.unsettled` makes tickets saved by older rules due once. Tests: `tests/test_a05_delivery.py`.

The Knowledge Connections tab builds a one-hop diagram from the local catalog and ticket-scoped endpoint traces. Normal extraction and explicit DB flow blocks record a route registration, handler definition and individually cited table accesses. The first binding on an existing ticket saves the original ticket under `.worklog/backups/endpoint-traces/`. The ticket DB flow and dashboard share the same relevance projection for these traces. Tickets in the map link to the Evidence Graph for requirement-level traces. The Evidence Graph also renders a ticket’s catalog neighborhood when Jira supplies no requirements.

The Horizon dashboard opens on one suggestion from `/api/home`. It uses the same ranking and scope as My progress and skips historical activity bucketing. Companion is checked for a fallback task on workdays with no ranked action. Active tickets, Worklog and More actions load on demand. Only the selected preview subscribes to updates. Active tickets reads a saved list through `/api/home?view=tickets`; only the background run searches Jira, every three hours by default or on request (the A10 paragraph below). Jira filters by `assignee = currentUser()` and the returned account ID must match a confirmed profile identity for that site. Background cursor changes only reread local data. Newer Jira cards and completions can invalidate results even without a local ticket record. This search leaves worklog eligibility and ticket history unchanged. Other page modules load when their routes open. See [Using the Horizon dashboard](dashboard-navigation.md).

`dashboard.api._home_overview` reads saved day totals and at most two follow-up titles. The workday boundary and `jira_worklog.send_at` determine when to refresh. The dashboard requests `/api/history` only on History. It reuses Ticket Map's visibility and contribution rules without building graph edges. Local SVG scenes live in `dashboard/app/scenes/` and `horizon.svg`. `horizon.css` controls the header artwork and delayed loading feedback. The `horizonStates` browser case checks day transitions, cancellation and appearance preferences.

The dashboard uses a locally illustrated focus panel. It retains top navigation with four destinations (Today, Tickets, Worklog, History; Search and Settings on the right, every other page under More), Today as one Continue action from the ranked next actions (`pages/today.js` over `lib/action.js`), a Worklog page whose Day view holds the worklog ledger and the Day Line and whose Week and Month views reuse the Timesheet parts (`pages/worklog.js`, `pages/timesheet.js`; `#/day/<date>` and `#/timesheet` redirect there in `lib/core.js`), one ticket workspace with three tabs (Overview, Plan & verify, Evidence; `pages/tickets.js`, the list in `pages/ticketlist.js`) where Plan & verify embeds the Companion's `TaskWorkspace` (`pages/companion.js`, loaded with the tab; the `#/companion` routes use the same component) and every earlier `?tab=` address maps to its tab and fold, evidence in ticket margins, and locally bundled Source Serif 4 / IBM Plex Sans fonts. Search offers browse links (Knowledge, Evidence, Team notes) before a query, and Settings is grouped into identity and scope, connections and capture (a repair beside each failing connection, through the existing allowlisted actions only), worklog delivery, appearance and other settings (`pages/settings.js`, `?group=` in the address). Dusk is the default theme; explicit browser preferences remain respected. Standalone ticket exports embed both fonts and their license notices. Browser checks select each theme explicitly and cover both at 1440, 1280 and 900 pixels.

The Tickets list and workspace share a route-loaded stylesheet (`tickets.css`). Tickets and Evidence graph share the Ticket Map status colors in `ticket-sky.css`. Their Horizon headers use local SVGs, omitted from exports. The dashboard classifies the status already in the summary with `ticketmap.stage_of` and the configured done statuses, without loading the map or fetching Jira cards. The ticket routes in `dashboard/ticketlist.py` share a per-home and per-profile cache. Each request scans file metadata and re-reads changed records. Quick find needs the scope, parent, title and last activity. The table groups visible workflows for filtering and sorts by first day and numeric issue number. It uses the planner's next step for the returned page. Sorting by next step evaluates all matching rows once and reuses those decisions on the page. Listings share the ticket scope and session index within one request. Jira priority and due dates are added only to returned rows. The unpaged API keeps its activity ordering. Recent work uses the existing timeline.

The Evidence graph uses the Tickets sky and starts with a local activity search. The dashboard-only projections in `graphexplorer.py` reuse graph readers and expose gap reasons, direct citations, cross-page search, bounded multi-parent paths, review, history, reverse impact and suggestions. The overview batches index reads. Database context uses `dbflows.Visible`. `evidence.js` holds the recorded evidence list, key findings and record links, and leads the page for a ticket without criteria. The page, `evidence.js` and `graph-tools.js` make local reads only. Confirming a link in the Companion invokes the existing revision-guarded evidence action and revalidates the proposed mapping against current records. See [Evidence Graph](evidence-graph.md).

Session recall includes a bounded summary of visible endpoint traces. Focused ticket tabs use summary counts while their detail is pending. Offline exports request the detail sections up front, and share previews request the selected sections before redaction. Gemini completion reviews read descriptions directly from the corresponding criterion’s pinned observations.

The [unassigned work inbox](worklog-planning.md#unassigned-work) combines a local task list with the existing
view of measured activity. `workinbox.py` serves both the dashboard and `cli log task:`. It creates its independent
versioned file on the first save, leaving existing records untouched. The dashboard uses `lib/work-inbox.js` for
all dates on `#/inbox` and one day on Worklog. Only measured activity and explicit worklog adjustments enter the
existing time calculations. Tests live in `tests/test_workinbox.py` and the `workInbox` browser case.

[Knowledge → Database](database.md#the-workspace) loads `pages/db.js` and `db.css` on demand. The
library uses `/api/db?view=library` for scoped counts, the table route for the saved text and
`/api/db/resolve` for flow candidates. Keep table matches independent of flow availability.
`lib/core.js` redirects legacy database addresses and moves the inner flow tab to `view`.
The `library` case in `scripts/ui/dbcheck.js` checks the path through a saved investigation.
The `databaseLibrary` regression covers copying SQL, ticket links, Settings and paging.

Knowledge opens on [Ask](dashboard.md#ask-about-your-work). The dashboard and MCP `search(type="knowledge")`
share `dashboard/answers.py` over personal ticket records. Only the dashboard rechecks fingerprinted worktree
citations through `endpoint_traces.worktree_checker`. Run `tests.test_knowledge_answers`, `tests.test_endpoint_traces`
and the `askKnowledge` browser case for this feature.

[Smart debugging](debugging.md) uses the search cache's indexed `bug_terms` table. `bugmatch.py` extracts symptoms and ranks live evidence. `debugging.py` reads a bounded shortlist for asynchronous tool failures, shell outcomes and pasted diagnostics. It returns redacted history in the session and publishes only references for Today. The dashboard checks visibility and evidence again. Tests live in `tests/test_debugging.py` and the `debugging` browser case.

[Context budget](dashboard.md#context-budget) uses `contextbudget.py` for one guarded append per operation.
The existing hooks observe the text that reaches a session. The read-only MCP server has no new side effects.
`dashboard/context.py` reads the model ledger and a bounded set of daily sample files. It caches counters and
the 20 latest rows per day, parses appended records incrementally and rebuilds after file replacement or
truncation. A missing cache cannot change model totals. Damaged samples or a day over the 2 MiB read limit
produce a partial-data warning. Tests live in `tests/test_context_budget.py` and the `contextBudget` browser case.

### Backend module boundaries

`agent.py` owns the tick and checkpoints. `sessionevents.py` reads and attributes raw events.
`jirapost.py` manages drafts, review and posting. `worklogresponses.py` validates read coverage, duplicates and receipts.
`mcpjobs.py` runs jobs using the server names and tool allowlists in `mcpconfig.py`.
The original modules still expose the helper functions used by existing readers.

## Development Priorities

- Preserve privacy, capture boundaries, and local ownership of data.
- Route side effects through `chitragupta/safety/`; keep work repositories read-only.
- Keep capture hooks fail-open and internal tool guards fail-closed.
- Preserve existing data formats through backed-up forward migrations.
- Test with isolated homes and synthetic data.
- Keep retrieved claims grounded in recorded evidence.

## Evolution

Unreleased runtime refresh. SessionStart keeps its cheap 600/120-second gate. `runtimebuild.scan` supplies one
content policy for the detached worker, setup, diagnostics and dashboard startup. `runtime.install` serializes
publication and selects a verified generation within the version. The dashboard compares the running build to that
target, and the Windows fallback loop runs a fresh stable-launcher tick per iteration. Exercise the isolated
same-version A/B upgrade and crash recovery with `python -B -m unittest tests.test_runtime.RuntimeLifecycle`.

The standalone engine became the plugin in 0.1. Subsequent releases added branch delivery tracking (0.2), centralized safety and an expanded dashboard (0.3), shared search, MCP recall, protected actions, sharing, and scheduler backends (0.4). Version 0.4.1 hardened guards, capture scope, MCP budgets, and diagnostics. Consult the current roadmap before treating platform support or redaction limitations as resolved.

Unreleased: release tracking (`release.py`) resolves each ticket's Jira release to a release branch per repo with recorded confidence, pins it in the delivery check, evaluates release / QA / UAT stages with freshness kept apart from status, and surfaces a planning brief, reminders and a monthly Releases overview; Jira release data comes from the existing card job plus two budgeted read-only jobs.

Unreleased: the developer profile (`profile.py`) is the single answer to "whose work is this". `Policy` decides ownership from confirmed identities only (commit author emails, provider accounts scoped to their instance, the Jira assignee compared with the confirmed account), and the commit scan, branch tracking, release scope, Jira facts, alerts, MCP tools, dashboard and progress all ask it. Suggestions (git config, host CLI self-accounts, a Jira lookup) carry their provenance and never activate on their own. A profile change reconciles records under a signature, backed up and archived rather than deleted. `activity.py` keeps per-repository ledgers of authored commits (numstat, patch-id equivalence, reachability) and author-filtered PRs. `progress.py` derives day metrics with known / zero / partial / stale / unknown, records, milestones, weekly wins and next steps, deterministically and without a model.

The dashboard's [developer profile](progress.md#personalize-claude-code) loads its own stylesheet and keeps drafts by
section. The dashboard, read-only preview and background cache share `profile.context_text`. The optional working style
only appears in the session version. The session hook checks `profile.session_context` before reading the cache so
an opt-out takes effect immediately. Neither preference changes the ownership signature.

Unreleased (review fixes): one personal projection (`profile.projection`, served by `dashboard.api.scope_index`) decides which ticket records any reader may return: current, your own history, a parent as context, or outside (never listed, returned by key, searched, exported or shared). Several accounts per provider instance; Jira assignee answers are bound to the confirmed account set (`Policy.jira_binding`), so an old account's answer is unknown. The Jira scope search is narrowed to confirmed accounts and projects, paged, rechecked row by row and merged without false absence (`release.merge_scope`). UAT deployment and acceptance are bound to the revision in UAT (`release.uat_revision` / `uat_evidence`). Development versus integration intent decides base and PR-target flags (`release.branch_intent`). Activity ledgers are keyed per location and progress deduplicates by canonical repository identity; git author filters are literal (`--fixed-strings`). Source status travels into records, milestones, next steps and weekly wins, and identity is reported apart from connection (`profile.connections`). The dashboard is action-first: Today and My progress open with the source line, the next action and five metric drilldowns (`lib/focus.js`); History holds wins, calendar and records; Releases and the release plan are compact with evidence on request; Profile keeps drafts across its four sections.

Version 0.5.0 introduced ticket briefs backed by current evidence. Version 0.5.1 leads with six cited questions and a next action, with capped core records and full retained evidence on demand. History compaction is additive and backed up; attribution follows the previous turn for narrow continuations. Background work batches repository PR reads, rotates fetches and path budgets, and records monotonic step timings.

Version 0.6.0 added the Evidence Graph (`graphmodel`, `graphbuild`, `graphstore`, `graphviews`): each requirement on a ticket's cached Jira card traced to plan steps, code changes, commits, test runs, pull requests and release evidence, every link labelled observed, declared, inferred or unknown, and plan coverage, implementation and verification kept as three statuses. It is derived from records already in the data home with no model, Git or provider call; the SQLite index can always be rebuilt, the per-ticket history file cannot, so it is published first and recovered before anything else. Verification is never more than the Companion's ledger. Unreleased: the summary of a ticket with CI check runs no longer fails.

Unreleased Evidence Graph hardening: only validated full Git object IDs establish direct commit equality; declared pins stay within their repository, and a file path without a unique captured source is non-counting. History schema 2 carries scope provenance and retention metadata, with a backed-up forward migration. Readers materialize one index generation and cap history to its published sequence; full rebuilds stage and activate atomically. Input signatures include content digests so equal-stat replacements are noticed. These changes preserve the cached-only, read-only graph contract.

Unreleased Evidence Graph reads (A06): `graphquery.Reader` selects a ticket's visible rows inside one read transaction, filters before it counts or pages, and decodes and redacts only the page; `graphviews` keeps one assembly per view for it and for `graphquery.Whole`, the unpaged reference (`CHITRAGUPTA_GRAPH_READS=full`, and what Resume uses). Both share one copy of the visibility rules, and `tests/test_a06_graph_performance.py` compares them on random graphs. Two partial indexes are added to an existing index file without a rebuild. Cost per page no longer grows with the ticket's unrelated evidence. See [the change note](changes/A06.md).

Unreleased Evidence Graph sync: `graphbuild.Shared` holds what the tickets of one `graphstore._sync_run` pass have in common (scope index, workflow checks, profile and configuration digests, `_stat` of repository and ledger files). `_settled` uses it only to skip an unchanged ticket; `_one` keeps its own fresh checks for every other one, and dirty tickets never use it. `_behind` (`cli graph status`) reads through it too. Tests: `tests/test_graph_store.py` (`Sync`).

Unreleased: the Jira jobs resolve the existing Claude Code server that runs the `mcp-atlassian` package (`jiraserver.py`: by definition, not name; user scope, or a chosen project's local > project > user scopes; ambiguous, missing, incompatible and scope reported, never guessed) through one path shared by the jobs, the allowlist, setup, doctor and the dashboard; skips and offline records carry the resolved source's identity. The Evidence Graph's requirement source carries a `reason` (`graphbuild.REASONS`, derived for older records by `source_reason`), and `graphviews.summary` adds `source_diagnostic` (gaps, the cached Jira job state from `jiraserver.diagnostic` and `kbjobs.card_queue`, dated observations, condition-specific actions) and a ticket-level `evidence` inventory when no requirement is read — all reads.

Unreleased: Jira-aware worklog attribution (`worklogattr.py`) keeps the ticket a turn is about (`_t`, knowledge) apart from the ticket whose Jira worklog gets its minutes. `agent.attribute` adds `_own` (a ticket you named in your own words, or its continuation) and `_ctx` (the worktree); `JiraWorklog.intervals` carries both; `Resolver` decides per working context from cached evidence only (`data/jira/_worklog/tickets.json` from the `jira-worklog-tickets` job, the activity PR ledgers, `active:` picks in the calendar). `timesheet.compose(measured=True)` makes the entries from allocated minutes without padding; `jirapost` builds the draft from a fresh preview and reconciles saved drafts. See [Jira-aware attribution](worklog-planning.md#jira-aware-attribution).

Unreleased (attribution pipeline): `worklogattr.mode` is on | blocked | off; blocked (no confirmed Jira account or no
development status) keeps everything measured and pending, never the per-turn estimate (`measured()` = not off).
`common.worklog_intent` reads only your own words (outside pasted content, code and links) as switch | named |
reference; `agent.attribute` carries it as `_intent`/`_refs`, also for time-only rows (`common.time_row_ticket`, used
by the hook without importing `agent`). `agent.dedupe_recovered` drops transcript copies of hooked events. A branch
of another ticket selects it only when verified (`JiraWorklog.verified_branch`: your recorded commit on that ref, or
your PR from it); your own In Development ticket's branch selects it directly (see "active ticket" below).
`Evidence.cut_points` and `worklogattr.split_at` decide a turn in parts at status/assignee changes, the read time
and picks; `active:` picks carry an optional worktree (`ctx`). `PRIndex` indexes your authored PRs once per build
(`JiraWorklog._attr_inputs` caches it and the Jira record by file signature; `ledger_reads` counts rebuilds of it).
`jiraworklog.nav_turns` gives branch-only turns zero minutes; `measured_lines` describes an entry only from evidence
overlapping its allocated windows, and `describe(measured=True)` rejects claims the evidence lacks
(`unsupported_claims`) and marks an evidence-free entry `needs_description` (draft `needs_comment`; the post skips it).
`jirapost.post_one` reports `unknown` when Jira's answer may be lost; `parse_existing` marks a worklog's author
(`mine`), so a colleague's worklog is never a duplicate. Acceptance tests: `tests/test_worklog_pipeline.py`; the
benchmark: `scripts/bench_worklog.py`.

Unreleased (turn capture): a prompt over the hook's limit keeps its beginning and end (`common.truncate_prompt`,
`PROMPT_CUT`), and the hook records the `intent` it read from the whole text, which `agent.prompt_facts` prefers.
`/cg:` prompts (`common.is_cg_command`) never select or carry a ticket. `agent.attribute` sets `_own` only for a
ticket you named or a short follow-up within `CONTINUE_S` of the previous turn's answer (a continuation is `named`,
never `switch`), and seeds each session's day with the tail of its previous work-day file (`prev_day_seed`, at most
`SEED_BYTES_MAX`). `common.read_branch` reads the work branch during a rebase or bisect (`_busy_branch`);
`ticket_from_branch` prefers a configured prefix and never takes a `NOT_PREFIX` look-alike. `recompute_minutes` zeroes
a group whose time moved to a ticket (`_zero_minutes`). Tests: `tests/test_turn_capture.py`.

Unreleased (active ticket): a selection records the context's branch it was made on (`worklogattr._sel`,
`_ctx_branch`: None for a turn in another repository of the session, `_in_ctx`); a pick, a switch or a named In
Development ticket holds on that branch until the worktree checks out another (`Resolver._held`; `_moved` runs at the
top of `decide`, so every path ends the hold), also from an earlier work day (`hold` on a carried selection), and
each `active:` pick applies once per context, at its time. A pick without `in` holds on no branch; `in session:<id>`
or `in time:<file>` names a context that is not a folder (`ctx_key`, `pick_folder`, printed in the hints). A plain
mention (`_intent` `named`, continuations included) of the selected ticket goes through `_active` like any other
turn: only a switch (or a legacy row without an intent) re-pins a selection. `Resolver._active` decides the branch's
ticket first: your In Development ticket's branch selects it (source `branch`), your Development Completed ticket's
verified branch goes to `_completed`, another status of yours is held. An explicit selection that left development
goes to `_left` (rule 3, or held on it), including one carried from a previous workday. `Resolver.resolve` uses a
single selection per context so a checkout in one session ends the hold in every session of the worktree.
`gittrack.branch_link` (cached records only) gives your manual link, then the name's key, then the record's ticket
from a commit message or the session that made the branch, reading a linked worktree's repository's records too
(`gittrack.repo_keys`, `main_worktree`: the `.git` file and `commondir`, bounded reads); `JiraWorklog.branch_link` and
`verified_branch` use it, and the link hint names the repository (`link_repo_name`). `PRIndex.verifies_branch`
checks the repository, source branch and ticket. Commit records with just a folder name cannot resolve an
ambiguous match across known repositories.
`Evidence._status_at` keeps an earlier history up to `history_at` when a later changelog read fails, and `dev_tickets`
names the ticket whose history is missing. `PRIndex._mine` compares the whole `profile.account_key`, and
`completeness(repos)` needs complete reads only of the ticket's repositories; with none on a Git host the latest
read of one without (`hostless`) is complete, and a Git host without your account (`unconfigured`) is fixable.
`cli._active_report` counts waiting time as the note does and lists where a pick without `in` applies. `summarize` groups kept-out rows by
cause (`code`, `params`) with a pasteable hint. `JiraWorklog._carried` replays the requested contexts in chronological
order inside `carry_days` and `CARRY_CAP_DAYS`, reusing cached intervals. Tests:
`tests/test_worklog_selection.py`.

<!-- A03 --> Unreleased (work timeline): `worktimeline.py` is pure. `JiraWorklog.controls(day)` gives the day's
zero-minute events beside `intervals(day)`: `branch` (the worktree was seen on another branch, taken from the captured
events before `nav_turns` drops branch-only turns, so a failed switch or a listing gives none) and `prompt` (a ticket
you named). `worktimeline.steps` orders them with the `active:` picks and the measured parts: by instant, then
checkout, prompt, pick for every folder, pick for this folder. `Resolver.resolve(intervals, controls)` applies each
once; `_part` keeps a turn's words from being replayed on its later parts, `_picked` asks (`choose`) when two picks of
one scope and instant name different tickets. Intervals carry `asked`, `turn` and `worked`. `_carried` replays
controls and folder picks too. Rows and the ordering contract: [A03](changes/A03.md); tests:
`tests/test_a03_work_timeline.py`.

Unreleased (worklog posting): the posted ledger is read per (day, ticket, part) (`jirapost.ledger_groups`), so a
comment edit never lifts the lock of an entry that may be in Jira, and a try refused before any call is recorded
`sent: false` and stays editable. With attribution on, each draft entry carries its `BASIS` (`measured`: the rules'
minutes before your edits; `windows`: the allocated minutes; `kept_out`: pending/held windows, only when you raised
it), unhashed, and `post` copies it into the ledger record. `jirapost._posted` reads a posted ticket per part as P (the
ledger), M (`measured`, else P) and J (its minutes in Jira now, `_in_jira`: the evening read's worklogs matched to
the posts by worklog id, then start and time, then start alone in facts read `FACTS_LAG` after the post; the rest are
your other worklogs). `reconcile` adds a follow-up entry (`part` 2, 3 …, `KEY#2`, saved in the draft's `follow_ups`
so an older reader of `entries` sees only first entries) for gross minutes (`measured_entries(gross=…)` via
`preview_view`) beyond Σmax(P, M, J) and your other worklogs, starting at `_first_free` outside the posted windows;
a dropped part suppresses only itself. `_cap` takes a posted ticket's surplus (Σmin(P, M, J) plus your other
worklogs beyond what the rules give it now) off the entries that now hold its recorded windows, earliest first; what
lands on a posted ticket moves on from there; what lands nowhere (held, pending, untimed) is only noted; records
without windows and start-less time keep the largest-first rule. Typed posts count as manual MCP runs, at most
`MAX_POSTS` per command. `jiraworklog._locked` hands the agent lock to the run (`agent.lock`) and saves no state once
`_held` says another run took it over; `post` checks it and refreshes it before every job, starts none after
`POST_BUDGET_S`, leaves the entries it didn't start without a ledger record, and reads `ledger_groups` again right
before each `pending` record (`_tries`). Tests: `tests/test_worklog_post_topup.py`, `tests/test_worklog_post_long.py`.

Unreleased (A01, the approval and the last read): `worklogbalance.py` is pure: `deduct` and `place` decide what is left
of a ticket after your own worklogs and where it starts, `review_basis` records what a review stood on (`scope_parts` as
digests, and per ticket the `signature` of your worklogs no post of Chitragupta's made), `compare` checks a later read
against it. `jirapost.rehash` hashes the basis into the draft (`d["basis"]`), never into an entry, so ledger keys are
unchanged; a draft without a basis is refused at the post. `rule_version(**parts)` is the hook for another decision that
belongs in the approval: `jirapost.rules()` passes the attribution version, and raising any part asks for a new review.
`post` runs the gate, `_reviewed` (configuration, scope, `ensure_range`, hash) and everything after it under the agent
lock; `_against_review` decides duplicate, held or free per entry from the complete read, `_boundary` rereads the
configuration, scope, membership and saved entry before each add. `keep_observed` writes the complete reads to
`data/jira/_preflight/<day>.json` (bound to server, accounts and work day); `_jira_view` puts an issue read there in
place of an older evening read, and `_balanced` corrects the preview's rows with it. `_place` sets `needs_timing` when no
uncovered block holds the remainder. The evening message and the dashboard preview still subtract only the evening read
(`jiraworklog.build`). Tests: `tests/test_a01_jira_posting.py`.

Unreleased (the pre-flight read): `jirapost.read_existing` starts every requested issue as unreadable. It
binds each result to the configured tool and the captured `issue_key`. Conflicting answers stay unreadable.
Preflight uses `worklog_check=True` in `mcpjobs.parse_stream` and `unwrap` to validate a single inline text
block before extracting JSON. It never follows a saved-result notice. The default parser for other jobs, including
add receipts, is unchanged. Explicit response keys must agree with the captured request, and a repeated ID
cannot count twice toward the total. A failed attempt remains uncertain unless its ledger record says `sent: false`.

`read_outcome` returns `COMPLETE`, `PARTIAL` or `UNREADABLE` with comparable rows and a fixed reason. Only
`COMPLETE` permits an add. The installed tool accepts only `issue_key`, so no further page is requested.
`parse_existing` remains the lenient decoder for evening reconciliation. Its caller `_jira_now` uses the
original row count and Jira total rule to decide whether a previously posted worklog is gone. The stricter
write checks do not change that decision. Tests live in `tests/test_jira_worklog_post.py` (`ReadOutcomeTests`
and `PreflightTests`).

Known residual: an `mcp-atlassian` build old enough to have no truncation support returns a list its own internal
paging cut short with no marker and no `total`. Nothing in that answer distinguishes it from a whole list, and
guessing the server's page size would permanently block an issue that genuinely has that many worklogs, with no page
argument to recover with, so such an answer is still read as complete. Builds that mark it (`truncated`) are held.

Unreleased (tick robustness and the evening message): `Agent.checkpoint` saves the store, then `state.json` and
health (model spend drained), and refreshes the agent lock; it runs after the safety net, after each extraction
chunk (with `files.<key>.resume` at the next chunk) and after each extracted session, and raises `LockLost` (as does
`save_state`) once `Lock.held()` is false. `extract_session` marks each finished day extracted and stops between days
or chunks when `time_up()` (`TICK_BUDGET_S`), and before any chunk whose `extract_timeout_s` would cross
`HARD_LIMIT_S` (`no_time_for`, only where `hard_limited()`). `save_state` keeps the on-disk session offsets and
`SCAN_STATE` while `store_failed`; `health.store_failed` (`n`, `next`) holds model work back (`model_on_hold`) until a
run that extracted saves the store. `run_sources` applies each item through `_each`; inbox lines are read with
`scan_inbox(defer=True)` and counted by `mark_inbox_read` only once applied (`inbox_retries`, `INBOX_RETRIES`).
Reads never turn a held file into an empty one: `common.read_json` / `read_text` mark a file they could not read
(`UNREAD`) or parse (`DAMAGED`) for this thread, `safety.paths.before_replace` refuses to replace the first and copies
the second, and `strict=True` raises `common.Unreadable`. Use `strict` wherever the result is changed and written back,
or where "nothing there" would be acted on (records, state, the posted ledger, sheets, notes). `Store.save` writes every
record it can and raises at the end, also when a read failed earlier (`Store.unreadable`), so `save_store` keeps the
offsets. `run_branches` works through a queue (`git_force`, then `state.branches_left` in its order, then the rest),
checkpoints every `BRANCH_SAVE_S`, stops at `BRANCH_BUDGET_S` after at least one ticket and leaves the rest in
`branches_left`; it saves a pending config change first, because the checkpoint marks the inbox line behind it as read.
A `Tracker` gets `late` (see "nothing runs without a limit" below) and `alive` (`owned`, before each repository). Its
`facts` (`gitfacts.Facts`) answer `Repo.is_ancestor`, `containing` and `deliveryhistory.verify` across clones and runs:
put only answers about full commit ids in it, never one about a branch name, from a failed call or a shallow clone.
Each checkpoint notes the tickets and days whose pages are still to be written (`state.unrendered`); use
`Agent.unrendered(kind)`, not the store's dirty sets, for work that follows a save.
`Agent.owned` (each step, `checkpoint`, `Store.guard`) raises `LockLost`; every command that builds an `Agent`
under a `Lock` sets `agent.lock`. `_extraction_failed` counts tries per chunk (`fail.parts`), and `_leave_out` needs
`state.extract_ok_at` later than the chunk's first failure. Request curation counts a failure towards
its pick without the model only the same way (`replay.curate`; `state.curate_ok_at` is its own proof).
`Lock.acquire` closes the file immediately after exclusive creation so Windows can reclaim a stale lock.
Its token is `<pid> <time> <random> <process space> <process start>`. `Lock.abandoned` counts a lock as left behind only when
`safety.commands.process_space` matches and `process_start(pid)` finds no such process, or a later one with the same
number; an older three-part token and anything uncertain wait for `LOCK_STALE_S`. `runtime._publish` asks it too.
So hold a `Lock` only in the process that took it: never pass one on to a child that outlives it.
`Lock.release` and `Lock.refresh` touch only their own token. `agent.attribute` drops a seeded (previous-day) turn
at a first `/cg:` prompt more than `CONTINUE_S` after it. `common.not_prefix(p, branch=True)` accepts `PROJECT_LIKE`. `timesheet.parse_directive` reports impossible dates, clock times and
durations (`MAX_MINUTES`) as `{"kind": "invalid", "reason"}`. The CLI and the inbox scan use `sources._time_change`
and the calendar's `untime_matches` predicate so a matching removal lets the same time entry be added again.
`timesheet.compose` uses measured entries in every attribution mode. `daily_target` is the calendar reference.
Only `timesheet.estimate` uses the legacy target-based layout. The inbox counts ticketless time after manual
windows, with retained day totals as a fallback. `jiraworklog.padded_sheet` keeps old padded messages out of new drafts.
`searchidx.search` pages visible identifiers before loading result bodies, with full counts and a zero-based offset.
The command palette invalidates both requests on input and close, including repeated queries.
`interval_blocks`
gives each block its `shares` of the union (held and pending rows included), and `_window_cuts` cuts a block by
exactly its share of a `time:` window. `JiraWorklog.changed` marks a changed day for a
correction or a first message; `tick` guards each day (`_compose_failed`), retries a stuck `composed` day after
`STUCK_S`, runs `KBJobs.pre_send_read` before a first message (`EVENING_RESERVE` 3), and `check_settled` corrects a
sent day once a later read settles its `pending_minutes`. An early `resend:` for today leaves the day's status as it
was; it saves that status in the sheet's optional `early_resend` until Slack answers, so a run stopped mid-send still
owes the evening message (`due_days` gives it as `first`, `_stuck` skips it). `request_resend` returns a `warning`
(`resend_warning`) for the window's oldest day within `RESEND_EDGE_S` of `day_starts_at`. Tests: `tests/test_tick_checkpoint.py`, `tests/test_branch_step.py`, `tests/test_worklog_directives.py`, `tests/test_evening_send.py`.

Unreleased (the message goes first): `Agent.message_first` runs between the slow steps and after each extracted
session, and sends what `JiraWorklog.message_due` says is due: `scan_sources` (the local half of `run_sources`), then
`_send_due` (config, `_keep_for_branches`, checkpoint, `_worklog`, checkpoint). Each run begins with `_resend_lines`, so a
new `resend:` line doesn't wait for the other days' summaries. A new step that can take minutes needs a
`message_first()` before it; a step that loops asks `message_due()` between its items (`run_branches`,
`Tracker.late`), and `release.refresh`, `KBJobs` and `curate_and_generate` get it as `give_way`. A day that stays due can't stop a run at every step:
`message_off` is set while a message is sent and stays set when that failed, and `MESSAGE_ROUNDS` limits the rest.
With less than `jiraworklog.MESSAGE_S` left before `HARD_LIMIT_S`, `message_left` is set: the slow steps end, while
`pathcheck` (it needs the tickets this run touched), the saves and the pages still run. `_keep_for_branches` writes
down what a run holds only in memory for its branch step: hook git events and forced tickets.
`extract.until(end)` limits every Claude call made inside it: `cap` cuts its timeout, `room` says whether to start one,
`over` tells a call that was cut from one that failed (no back-off, no failed try, no attempt in the Jira read's
cursor; `JobError.cut`). Pass a new call's timeout through `cap`. `JiraWorklog.tick` and `run_day` hold to `PREPARE_S`,
`WORDING_S` and `SEND_S` with it. A limit holds only because `safety.commands._run_nt` replaces `subprocess.run` on Windows:
that one, after a timeout, waits for every program the stopped one had started as well.
`Agent.began` is the process's start for a scheduled run (`safety.commands.process_age`). A failed try sets the
sheet's optional `retry_at` (`RETRY_MIN`), a failed request for it `request_retry_at`; `due_days` waits for the one that
counts, the day's own while that message is still to go out (`_owed`). The worklog's step can run twice in a run now, so `worklogrefresh.work` has a day measured again (`JiraWorklog.measure_again`) when its files changed since.
Tests: `tests/test_message_first.py`.

Unreleased (nothing runs without a limit): `Agent.part_end(seconds)` says when a part of a run has to stop, counted from
the run's start: at least `PART_MIN_S` from now, never past `TICK_BUDGET_S`. `Agent.late(seconds)` makes the stop signal
for a loop from it, which is also True once a message is due. Give one to every new step that loops over repositories,
keep what is left in `state.json`, and start there next time.
- `Tracker.refresh` (`REPOS_BUDGET_S`) keeps `state.repos_left`: `repos` in the order of the next run and `cut`, the one
  it stopped in (not fetched again at once: a remote that doesn't answer would eat every run). `Repo.cut` marks it. The
  others come back through `Tracker.kept`: current refs, stored branches and PRs, `Repo.kept` set, no events. They stay in
  `rx` on purpose. Without them their tickets would fall out of `branches_left`, Health would lose their PR source, and
  release branches would read as gone.
- A ticket's release check runs right after its delivery check, in the same queue. It must never run for a ticket whose
  delivery check waits: old cells with a fresh fetch time read as "confirmed missing". `branches_left.release` names the
  tickets owed their release check only, so that waiting there doesn't make an idle ticket due for a delivery check.
- `activity.tick` (`ACTIVITY_BUDGET_S`) keeps `state.activity_left`, the paths left over.
- Ask git once for what many tickets or branches need. `release.PrHeads` reads the commits of all qa / uat PR heads of a
  repository in one `git log` and answers every ticket from memory. A failed read is an error for every ticket, never "it
  carries nothing", and a head the clone doesn't have yet gets no answer. It avoids `--topo-order`: with it, one commit
  from a computer with a wrong clock hides everything behind it. `Repo.behind` counts for all branches in one call. When
  only the parent's tip in a branch record's `_sig` moved, `commit_facts` isn't run, except when the confirmed emails
  (`_who`) changed. `delivery.update_ticket` copies a new `behind` into the ticket without checking it again.
- Tests: `tests/test_slow_steps.py` (one of them lets every git call take ten seconds), `tests/test_branch_step.py`.

The `/cg:trace` command applies the same ticket visibility check as `/cg:ticket` and `/cg:branches` before reading saved database evidence.

`/cg:check` rejects malformed ticket arguments before invoking the branch-check engine, preventing a mistyped ticket from becoming an all-ticket check.

Unreleased (A02, per-ticket Jira evidence): `jiraevidence.py` validates one `jira-worklog-tickets` read and merges it
into `data/jira/_worklog/tickets.json` (version 2; its docstring is the record's reference). `search_coverage` calls a
page complete only on the provider's own evidence. `read_histories` and `observe` verify each ticket's changelog on its
own: `last_verified_at` never moves on an omitted, failed, truncated or contradictory answer. `created` is read with
status and assignee; `parse_moment` also reads the server's `YYYY-MM-DD HH:MM:SS <zone name>`. `scope()` gives the
`source_key` (source, instance, accounts) and `scope_key` (plus projects and statuses).
`mcpjobs.jira_worklog_tickets` computes the latter again from the saved config, and compares the agent lock's token,
before it publishes. `select_keys` keeps the caller's order under the 40-key cap. The version-1 fields are a
conservative view for `worklogattr.Evidence` (`legacy_issue`), kept until that reader uses `jiraevidence.load`. Tests:
`tests/test_a02_jira_evidence.py`; the contract: [changes/A02.md](changes/A02.md).

Unreleased (large MCP answers): above about 50,000 characters, whatever `MAX_MCP_OUTPUT_TOKENS` says, Claude Code puts
a 2 KB notice in the `tool_result` block and the answer in a file, which is gone once the job's process exits.
`mcpjobs.parse_stream` then reads the text from the same stream line's `tool_use_result` (`_streamed`), and only a
notice without it is a lost result (`lost_result`). The checks around a Jira post (`worklog_check=True`) take inline
text only, so they hold the entry instead. Tests: `tests/test_ticket_map_data.py`.

<!-- A04 --> Unreleased (PR links and observations): `prlink.py` is the one pure decision which ticket a PR is for (`resolve`
over the source ref, the whole title, the configured prefixes and unlinked keys; `of_item` for stored rows, legacy
included) and what its last sighting proves (`standing`, `approval`, `coverage`). `activity.collect_prs` numbers each good
list (`prs.generation`) and stamps the rows it returns (`last_seen_at`, `observed_generation`, `approved_head`); rows it
leaves out keep theirs, and `_verify_missing` reads at most `VERIFY_MAX` of them by branch in a later due read.
`progress.Ctx.prs` folds the copies of several checkouts and `_pr_action` says "merge it" only from a current sighting.
`activity.pr_evidence` gives the rows that prove you opened a PR, with a material revision that ignores fetch times,
review, head and merge state. Tests: `tests/test_a04_pull_requests.py`.

<!-- A07 --> Unreleased (eligibility): `worklogattr.Resolver` first chooses each part's ticket (`_chosen`, with the kind of
status it was in), then `_eligible`, called only from `resolve`, applies the pull request rule once: it changes the state,
reason and code, never the ticket, and leaves `proof` on the row. Never let a choice depend on whether a PR exists.
`worklogpolicy.py` is pure: the setting `jira_worklog.attribution.pr_policy` and its safe reading (`effective`),
`needs_pr`, and `day_match` / `day_edges` / `day_end` for this machine's clock against the profile's zone. Setup writes the
strict value into a new profile only (`setup.new_profile`); `migrate._policy_step` writes `completed_only` and its marker
in one locked write. `Evidence` reads `jiraevidence.load`: `state(key)` is decided by that ticket's own verified history,
`covers` / `dev_tickets` by a complete search. `PRIndex` takes ownership, link and unlinks from `activity.pr_evidence`;
`near` keeps the PRs that name a ticket and don't count, for the reason only. `jirapost.rules(cfg)` puts `RULES_V` and the
policy into the review basis; `_without_estimates` keeps the estimate of a switched-off resolver out of the draft unless the
rule is `completed_only`. Memos live on one resolver or index: never keep a decision across builds. Tests that need a
Jira record write it with `tests.test_worklog_attribution.jira_record`; the old suites state `PR_POLICY = "completed_only"`,
the strict ones are in `tests/test_a07_eligibility.py`. Contract: [changes/A07.md](changes/A07.md).

<!-- A08 --> Unreleased (background reads and late evidence): `worklogrefresh.py` decides, from cached records only, when
the attribution read is due (`plan`), for which tickets (`groups`, `batch`: worked, never read, oldest; the `asked`
cursor in `state.kbjobs.worklog_tickets` is bound to the record's `scope_key`) and how long a ticket that Jira's answer
left out waits (`cursor`: `waits`, `RETRY_S`, `RETRY_READS`). `work` keeps one work revision per day (`state.worklog_work`)
over measured turns, commits, Bruno runs, your comments, picks and `time:` lines; it replaces the raw files' mtime.
`KBJobs.worklog_refresh` runs first in the jobs step; Home's assignment job belongs right after it. `KBJobs._stopped`
(paused, lock lost, time used) guards every job. `JiraWorklog.check_settled` runs on every tick and marks at most one
automatic correction a day (`settlement` in the sheet, `correction_id`, `cutoff` and `sending_at` in the version); one
that may have reached Slack is never sent again by itself. `Lock.acquire` tells a file Windows is still deleting (busy)
from one that can't be written (`LockUnavailable`, tick outcome `lock-unavailable`), and `_guarded` lets `LockLost` end
the run. Tests: `tests/test_a08_background_work.py`; the contract: [changes/A08.md](changes/A08.md).

Unreleased (late status and kept reads): `worklogstart.py` is pure and says, per ticket and work day, from when your time
counts although the ticket's status came later (`starts`: `since`, `proofs`, `open`). `Resolver._state` and `_dev` read a
proven stretch as In Development, `_not_dev` is the only place that holds or parks time on a ticket in another status
(`status_other`, `not_moved`), and `_eligible` writes the proof into the reason. The starts come from the whole day's rows
(`Resolver(work=...)`), never from a build's window, and leave Jira comments out, because only some builds have them. Time
without a proof is pending until the ticket's history was read past the day's end: only pending time makes `check_settled`
correct a sent day. A late start cannot select a ticket in an unrelated worktree. Commit and PR proof must fall on the same work day
and precede the first development or completed status. A changed rule changes `RULES_V` (6). `kbjobs.reserve` is what every job but the attribution read
leaves in the daily budget: `EVENING_RESERVE` plus `status_reads_kept`. Only the Active tickets search and the planner
requests go down to it. Every other automatic job, and its "can it run" text, uses `kbjobs.enrichment_reserve`, which adds
`assignment_sync.reads_kept`. Never use `EVENING_RESERVE` alone. `worklogrefresh.plan(spread=...)` spaces the last kept reads until the evening message.
`_waiting_for_move` checks for pending moves before sending and after the work day ends, even without new activity.
`_select` gives the requested day priority and `refresh_warning` reports incomplete reads without discarding good rows.
`mcpjobs.asked_for()` marks this thread's jobs as asked for, counted in `manual_calls` like the CLI's `MCP_MANUAL`; never
set that variable in the dashboard, whose threads share it. `jiraworklog.refresh_facts` runs its reads inside it. Tests:
`tests/test_late_status.py`, `KeptReads` in `tests/test_a08_background_work.py`.

<!-- A09 --> Unreleased (planner reads): `companionviews._Read` collects one answer's ticket records, scope index and
authorized tasks once; `_cards` reuses a card only when every input object is the same one, and `companionplanning.arrange`
orders them per answer. The module caches hold file content, never a permission, and drop what the current profile no
longer needs. `workflowstore.save` leaves `slim()` of each published checkpoint in sixteen files under
`data/workflows/.summaries/`; `summaries()` uses an entry only when it names the published head and the checkpoint file is
unchanged, else it loads the checkpoint. Reads never write it; `write_summaries(limit)` fills in missing entries from the
background run (each file read once, the writer lock only for a file that lacks something). Raise
`workflowstore.SUMMARY` when `slim()` changes. Benchmark: `tests.test_companion_views.Scale`; work counts, invalidation
and access: `tests/test_a09_planner_performance.py`. See [the change note](changes/A09.md).

<!-- A10 --> Unreleased (Home's assigned tickets): `assignment_sync.py` owns the saved list
(`.worklog/cache/jira-active.json`), a background check every 180 minutes by default and the planner requests. This replaces the check on
open of PR #39. `plan(cfg, now, health)` is the one decision `KBJobs.tick` and the page share: setup, fresh, running,
failed (5, 15, 60 minutes), paused, budget, offline or due. `run` is called right after `worklog_refresh`, above
`kbjobs.reserve`, through `_job("jira", ...)`. Automatic enrichment, including early release and PR reads, uses
`kbjobs.enrichment_reserve` to keep room for scheduled searches within the same daily limit.
A failed or unproven search never replaces rows; a partial one keeps the
earlier rows it did not mention with their older `seen_at`; another binding (accounts, projects, source, done statuses)
shows nothing. [Time and assignment changes](time-and-sync.md) describes the newer explicit
`assignment-refresh` request, processed by the same job. The dashboard reads (`view`) and writes requests (`assignment-refresh` to `request_refresh` and `planner-add` → `queue`); `imports` reads the card
with `mcpjobs.jira_card(..., verify=)`, which refuses it before anything is saved, then uses `KBJobs.apply_card`. The list
and the requests are never worklog or PR evidence. Tests: `tests/test_a10_home_sync.py`; the contract:
[changes/A10.md](changes/A10.md).

<!-- A11 --> Unreleased (worklog speed): `JiraWorklog.snapshot` is one request on one set of inputs: calendar, evidence and
folder listings are read once in it, and `_decided` shares what a day makes of one folder's carried selection. Nothing decided
outlives it. `worklogcache.py` stores a day's timeline (`_read_timeline`: turns and checkouts, before any ticket, evidence or
calendar decision), used only when its raw files, the configuration, home, clock and reading code are the same by content.
Whatever `_read_timeline` or `Agent.day_events` comes to read from elsewhere must join `worklogcache.key` or `load`. Only
`jirapost.ensure_range` stores entries, never a view; `_reviewed` passes `stored=False`, so a post never stands on one.
`scripts/bench_worklog.py` checks its drafts against `EXPECTED` (update it only with a rule change) and measures two checkouts
with `--against`. Tests: `tests/test_a11_worklog_performance.py`; the contract: [changes/A11.md](changes/A11.md).

<!-- A13 --> `chitragupta/readiness.py` is the one answer to "what can you do now": the Setup page and Health (field `readiness` of
`/api/status`), `setup ready`, `setup check` and the end of `doctor` all show its texts. It reads saved files only and starts, asks,
queues and writes nothing, so it must never move behind `/api/setup`, which runs `doctor --fast`. `CODES` maps each reason code
to its state (`available`, `unknown`, `disabled`, `blocked`), its meaning and its repair; add a code there. A setting or a stored
sign-in is never proof that a connection works. `setup apply` leaves `.worklog/cache/setup-state.json` (how far it came, and whether
you wanted the scheduled task). Anything new in `export_text` must be a code, a version or a time. Tests:
`tests/test_a13_first_run.py` and `scripts/ui/first-use.js`; the contract: [changes/A13.md](changes/A13.md).

<!-- A14 --> Unreleased (plan quality): `workflowmodel.plan` refuses steps nobody can act on, for every writer; `step_problems` holds
those rules once. `planquality.py` is pure (no I/O, clock or model) and is the only judge of a saved version: `report` (errors
stop an approval, gaps never do, scores are no input), `split` / `part_body` (a group of steps is a suggestion until it is saved as a
version that names its full plan) and `changes` (two versions). Never judge a version when it is loaded, listed or shown. What the parser
adds to a generated plan is derived from that plan only and recorded in `details.derived`. New optional plan fields must stay absent when
unused, because a plan's ID is the digest of its content. `companionjobs.improve_advice` decides whether another paid improvement
may be suggested. Tests: `tests/test_a14_plan_quality.py`; the contract: [session-plans.md](session-plans.md),
[changes/A14.md](changes/A14.md).

<!-- A15 --> Unreleased (handoff integrity): `handoffpacket.py` (pure) builds the one text an approval covers. `new_intent` stores its
digest as `approvals[].packet`, for a first approval and a continuation; `companion.approved_text` rebuilds and compares it for
every read, so the snapshot's action, the detail, the copy and `record_dispatch` agree on whether an approval holds. It asks
`planquality.report` each time: an error, an exception, an unknown version or a foreign answer blocks. Pages are cut by the
encoded envelope (`handoffpacket.page`), positions count code points, and `_envelope` carries a placeholder `snapshot_id` so every
size check sees the final size. Both clients (`copyHandoff` in `pages/companion.js` and in the mod's `session.js`) follow the same
steps; change them together. Raise `handoffpacket.VERSION` with the format. Tests: `tests/test_a15_approved_handoff.py`; the contract:
[handoff-integrity.md](handoff-integrity.md) and [changes/A15.md](changes/A15.md).

<!-- A16 --> Unreleased (a session's proof): `sessionproof.decide` is the one pure decision whether a captured session may start
a handoff attempt; `companionexecution.observed_sessions` shows it and `associate` asks it again inside the writer lock
(`_claim`, through `workflowstore.save`'s callback, with the worktree's owner). Never add a second rule, and never start an
attempt from an observation alone. Its input is `sessionproof.Index`: references written by `Agent.ingest`
(`SessionReferences`) with their own read offsets, before `state.json` is saved; a failure there must never stop the run.
"It did not happen" is said only when `behind` and `lost` are false. `agent.attribute` gives events `_turn` and `_lookup` for
it, which decide no ticket. The copy packet must keep the ticket key and `Attempt: x_…` before the plan's text. Tests that
need a started task use `tests.test_companion_state.Base.session` (`turn=False`: an older record without a per-ticket time).
Tests: `tests/test_a16_session_attribution.py`; the contract: [changes/A16.md](changes/A16.md).

<!-- A17 --> Unreleased (closing a task): `verificationstatus.decide` is the one pure decision what closing a Companion task may
claim; `companion.resume` carries it as `closure`, and `complete` asks it again inside the writer lock (`companion._decided`). Never
work out elsewhere whether a task may be closed. Both closures, `verified` and `known_work`, use the stage `completed`: whoever shows,
counts or skips completed tasks asks `workflowmodel.closed_as` (lists: `slim()["closed"]`). A listed check stays text until a result
names its ID, which is a digest of its exact text: never change `check_id`. What came in after a closure is read from the ticket's live
rows (`companionevidence.sources`), never ingested, and only a failing or taken-back result or changed requirement words contradicts it. The
requirement ledger judges the saved results the same way: ask `companionevidence.judged`, not `workflowmodel.verification` with `rec["evidence"]`. A pin has
one coverage for all its criteria, so `map_evidence` gives another coverage a pin of its own. Raise `verificationstatus.V` with the format of
the decision and `workflowstore.SUMMARY` with `slim()`. Tests: `tests/test_a17_verification_scope.py` (`FIXTURES`); the contract:
[verification-scope.md](verification-scope.md) and [changes/A17.md](changes/A17.md).

<!-- A18 --> Unreleased (the next step): `nextaction.decide` is the one pure decision which step a Companion task has now, with its label, reason, place,
what waits and what else there is to settle. `companionviews.task_facts` collects its facts for one task, `_listed` for a list, which may open no
checkpoint: what a list needs beyond `workflowstore.slim` is `nextaction.saved(rec)`. Never add a rule for a next step to a page, hook or command, and never
word one there: add an `ACTIONS` entry with its label, a short label with the same verb and a place that `companionnav.DESTINATIONS` knows. A surface that can only
open a place uses `opens`, not the label. The page and the pane change the task on screen only when the new one has been read, and drop an answer that
started before the one they show. In privacy mode a new text field in an answer has to be listed in `companionviews.WRITTEN` (in a closing decision it
stays out by itself, `_quiet`), and a value a form starts from is left out, never replaced. Run `python -m tests.test_a18_next_action` after a change
of a state or label: it writes the matrix in [changes/A18.md](changes/A18.md), and a test keeps it current. Tests: `tests/test_a18_next_action.py` runs the page
and the pane in Node against the real API.
