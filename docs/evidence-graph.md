# Evidence Graph

The Evidence Graph answers one question per requirement: **what supports it, and how strongly?** Each requirement read
from a ticket's Jira card is traced to the plan steps that address it, the code and commits that implement it, the
tests and runs that check it, the pull requests that carry it and the release evidence that ships it. Every link
says where it came from.

It is built from records Chitragupta already keeps: the ticket record, the cached Jira card, Companion task records
(baselines, plans, evidence pins, the verification ledger), branch, PR and CI records, and the activity ledgers.
Nothing new is collected. Building it starts no process, never inspects a repository, and never calls Jira, a Git host
or a model.

## What you can ask

| Command | Answer |
|---|---|
| `/cg:graph ABC-1001` or `cli graph summary ABC-1001` | Every requirement with its three statuses, counts, what is critical or ambiguous, stale evidence, how complete the Jira source was, and one next action |
| `/cg:graph ABC-1001 ac2` or `cli graph trace ABC-1001 --requirement ac2` | One requirement: its wording over time, then plan steps, code changes, commits, tests and runs, pull requests and release evidence, each with the link that reached it; then the ticket's evidence not linked to it |
| `cli graph changes ABC-1001 [--since N]` | What changed since the last change (or since sequence `N`): requirements added, reworded, removed or restored, new code and test evidence, evidence that no longer applies, delivery changes, status changes, gaps opened or closed |
| `cli graph status` | What the index holds and how many of your tickets it is behind on |
| `cli graph rebuild` | Replace the index from cached records (see [Rebuild and recovery](#rebuild-and-recovery)) |

Claude can ask the same three questions through the read-only MCP tool `get_graph(key, view?, requirement?, since?)`
(the same text, see [mcp.md](mcp.md)); the optional native Companion's `companion_read` tool answers them as
`graph_summary`, `graph_trace` and `graph_changes` (the same JSON as `--json`). The Companion pane's bridge asks only
for `graph_summary` and builds a requirement's trace from those rows. On the dashboard, **Evidence graph** (More menu,
<kbd>g</kbd> <kbd>v</kbd>, `#/graph?ticket=ABC-1001`) lists the requirements with their three statuses and the next
action; `/api/graph` serves the same envelope (see [dashboard.md](dashboard.md)).

A requirement is named by its id (`gr_…`), by the alias a task's baseline gives it (`ac2`), or by its order on the
card (`R3`). When two tasks on the ticket both use `ac1`, add `--workflow w_…`. Long answers end with
`More: pass cursor …`; rerun the same command with `--cursor`. `--json` prints the full envelope, `--privacy` hides
requirement text, commit subjects, PR titles and plan step text (ids, states, counts and short shas remain).

## When a ticket has no requirements

Requirements come only from the cached Jira card (`data/jira/<KEY>.json`, written by the background card job), so
the summary says exactly why there are none. Its `Source:` line gives the source **state** (`current`, `partial`,
`inaccessible`, unchanged) and a **reason**:

| Reason | Meaning |
|---|---|
| `not_cached` | No card is cached for the ticket yet. This says nothing about Jira itself: no read was made |
| `not_found` | The card job's read said the issue doesn't exist |
| `read_failed` | The last read failed (its error is shown); with earlier card content kept, the state is `partial` |
| `empty` | Read successfully, but the card has no recognizable acceptance criteria (state `current`) |
| `truncated` | Read, but the description or a criteria field hit its cap (or there were too many criteria) |
| `partial` | Read with other gaps: a configured criteria field not collected, criteria that couldn't be separated |
| `read` | Read with criteria and no gap |

The reason is stored beside the state (`requirements.source.reason` in the ticket's history file and in the index's
source row); tickets built before it existed get one derived from their stored state and gaps, so nothing is rebuilt.

Below it: each source **gap** (`Gap:`), and, when no requirement is read, what the Jira card jobs look like from the
records already on disk — which existing Claude Code server they resolve to (the same resolver and wording as
`/cg:setup` and doctor: resolved, ambiguous, scope, unsupported or missing), whether the jobs and card reads are on,
today's job budget, whether the ticket is in the recent-activity queue (active in the last 7 work days), a back-off
that applies to the current server, and the last card job's error. A skip or failure recorded for an earlier server
definition, or before a later successful read, is listed as `Earlier (<time>): …`: a dated observation, never the
current state.

The **next action** then names the actual condition: choose one of your existing servers (`setup use-jira <server>`,
with `--project` for a project-scoped one) when several fit or the only one is project-scoped; add a server that runs
the `mcp-atlassian` package when none does; turn the jobs or card reads on; wait out a back-off (until when, and why)
or today's spent budget; check the key when Jira said it doesn't exist; add acceptance criteria when the card has
none; or refresh the card yourself with `py -3 "<plugin>/hooks/run.py" agent jira-card ABC-1001` — a command you run,
which makes one model call through the read-only Jira job and caches the card (the graph never runs it). It never
asks you to rename your MCP server. Whether the index is **behind** its inputs is a separate fact: when both apply,
the summary says both (`Also:`), and a card cached after the last build reads as "sync the graph", not "refresh".
In that case the source and gap lines describe the last build, not the disk: they read `Source (last build):` and
`Gap (last build):`, a `Card now:` line gives the cached card's read time, and the JSON sets
`source_diagnostic.as_of_build`.

When no requirement is read but the ticket has recorded commits, code changes or test runs, the summary adds a bounded
**evidence inventory** (counts and the three most recent of each, after the profile, task, location and privacy
filters; with `--privacy` only kinds, states, short shas and times). A commit recorded both by its full SHA and by
the short prefix a session saw counts once. A test run shows its status, the part of the command that runs the test
runner (not the `cd`, `git` or redirections around it) and its pass/fail counts; when the runner lies past the part
of the command that was recorded, it says so. A recorded command that runs no test runner (a `mvn test-compile`
captured before the detector learned that goal) is not counted as a test run; the summary says how many were left
out (`evidence.totals.test_runs.not_tests`). It is ticket-level evidence with no requirement
association: it is not implementation or verification coverage, and neither ticket prose nor a test run ever becomes
a requirement. The JSON envelope carries all of this as `snapshot.reason`, `source_diagnostic` (`reason`,
`reason_text`, `gaps`, `error`, `card`, `jira`, `observations`, `actions`) and `evidence`.

## In Resume

When you pause a Companion task, record a checkpoint or mark changes reviewed, the task notes the ticket's journal
position (`graph_checkpoint: {seq, at, profile_generation}`; nothing is noted while the graph is not built). The
Overview tab and `/cg:resume` then show, for that task only: requirements **completed since**, evidence that **no
longer holds**, **new commits**, **new tests and runs** (outcome and applicability), **pull requests and release**,
**Jira changes** (requirements added, reworded, removed, restored; the source's completeness), what is still
**outstanding**, and the one next action. Each list shows at most 10 items beside its total.

A checkpoint from another profile generation, or one the history no longer reaches, counts as absent: the view says
why and still lists what is outstanding. When the graph is not built, rebuilding, behind its inputs or unreadable,
the section reads *unavailable* and the rest of the Resume view is exactly as before. The call goes one way: Resume
asks the graph; the graph never calls Resume, and the resume candidate offered never depends on it.

## Using the explorer on the dashboard

[Desktop diagram](images/evidence-graph.png) · [Phone trace](images/evidence-graph-phone.png)

Open **Evidence graph** from the More menu (<kbd>g</kbd> <kbd>v</kbd>), from a ticket's Actions or Evidence tab,
or from the Companion's Evidence tab. The start page shows recently active tickets with what each has on record.
Search every ticket by key, title or repository. A ticket's dot and status describe its work stage. Verification is
shown separately after you open the ticket. Use **Plan & verify**, **Ticket map** or **Knowledge connections** to
continue with the same ticket, or the **Ticket** list to switch to another one.

### A ticket without acceptance criteria

The page leads with what is recorded:

- **Where it stands** is the ticket's summary, how the Jira card was read and when the evidence was last updated.
  **How to add them** explains how to get requirements. Any other reason for having none shows its next action here.
- **Key findings** lists up to five current root causes, fixes and decisions, root causes first. Each links to the
  finding on the ticket page.
- **Recorded evidence** lists every commit, pull request, file, test run and release fact by day, newest first.
  Choose a kind, or search by message, file, PR number or commit. Select a record to see its details and
  **What could this affect?** A test run whose outcome was not captured shows its counts and says so. It is never
  shown as passed.
- **Release PRs that carry this ticket** holds pull requests opened for a release or a sync that contain the
  ticket's commits. They are counted apart from the ticket's own pull requests.
- **Connection map** shows the tables, APIs and integrations the ticket mentions. Choose a kind to show only those.

This is ticket-level evidence. It is not implementation or verification coverage. The address keeps the chosen kind
(`ev=`), so a reload or a shared link opens the same list.

### A ticket with requirements

- **Requirements**: each row shows the alias, the wording and the three statuses as an icon and a word; *Critical*
  marks what needs attention first. Requirements not confirmed in a task baseline and ones removed from Jira have their
  own groups. <kbd>↑</kbd> / <kbd>↓</kbd> move between requirements and <kbd>Enter</kbd> selects one.
- **Requirement trace** opens on selection. On wide screens, the list stays alongside the trace. On a phone the
  trace comes first. **Back to requirements** returns to the corresponding row. Each loaded requirement has separate
  reasons for its plan, implementation and verification results. **Evidence by repository** shows each task's
  results and opens that task's verification ledger. **Find requirement** searches beyond the loaded page. Select
  **Has gaps**, **Critical** or **Excluded** to narrow the list. A bookmark can open a later row directly.
  Expand **Why these results?** to inspect direct citations for the current wording.
- **Evidence cards** are grouped into plan steps, code, commits, tests, pull requests and release. Each card shows
  the first link that reached it, such as `observed · …`, `declared · …` or
  `inferred · 0.5 · …`; an inferred card is dashed and labelled *Inferred: a suggestion, not counted*. Select a card
  (<kbd>Tab</kbd> to it, <kbd>Enter</kbd>) to open its details in place: its source, lifecycle, the link and its
  evidence, whether it applies now and why, and who declared it. <kbd>Esc</kbd> closes it.
- **Filters** apply to the selected trace. *Observed*, *Declared* and *Inferred* filter the initial associations.
  Follow-on links may have another basis. *Include historical* adds earlier wording and superseded links. When
  multiple revisions are available, open **Compare wording**. *Only gaps* keeps failed results, ambiguous or inferred
  associations and historical or inapplicable evidence among the loaded linked items. These are review prompts.
  The verification verdict comes from the ledger. Filters stay in the address on reload.
- **Show as text**: the same trace as a nested list, for reading or copying.
- **Other evidence on this ticket** includes commits, runs and pull requests outside the displayed trace.
  When the default trace has no linked items, this group opens automatically if it contains evidence.
  Use **Plan & verify** to review the mapping before treating any of it as coverage.
  A basis filter now hides matching associations without moving their nodes into this group.
- **Needs attention** on the start page ranks visible tickets by their first matching issue. Filter by failure,
  changed wording, unlinked implementation or stale evidence. **Verified in last 7 days** requires a retained
  verification transition and a still-verified requirement. The index keeps up to 50 such transitions per ticket
  from the current profile. An older index may need another sync before it can supply these dates.
  Source freshness is checked when you open a ticket. **Inspect** goes directly to the requirement. A missing check can show up under
  **Only gaps** even if there is no card. A mapped plan can show **Covered** and still need evaluation.
  That review appears after failures and missing links.
- **Relationships** draws recorded links, including a test run reached through several parents. Select a node
  to inspect its incoming and outgoing links. Use **Link list** for the same edges in text. Phones start in
  the list. Review the limits before drawing conclusions about missing links.
- **Investigate impact** opens the same recorded evidence list and starts from a file, commit, test, PR or release
  fact. Expand **What could this affect?**
  for upstream requirements and associated checks. Earlier relationships are optional. Exact paths and full
  commit IDs can connect tickets when the repository identity is strong. Ticket-level Knowledge connections
  provide the session-cited API and handler trail. Database relationships are separately scoped by the
  authorized database graph. An empty result leaves impact unknown.
- **Review suggested links** lets you dismiss a suggestion for this visit or open **Plan & verify**.
  A source can explicitly mention an acceptance criterion, a changed test can have a previous mapping, or a
  changed file can match the exact path named by a plan. File matches require a step choice. Confirm only
  after checking the source and target. The Companion saves partial evidence. The next sync refreshes the
  graph. A suggestion, a click to review it or a dismissal never changes coverage.
- **What changed** lists transitions in the latest update, since yesterday, over a work-day range or after
  a recorded checkpoint, verification or wording change. Select a requirement for task-specific windows.
  **Lost coverage** isolates gaps that opened. An unavailable or truncated baseline is explained. **Journal
  position** retains the earlier folded comparison.
- **Review before PR** previews coverage counts, unresolved issues, recorded PR checks, release facts and source limits.
  Load all pages before copying. A change in the publication or profile requires another review. Copying
  never posts or creates a PR.

### Dashboard read contract

The existing summary, trace and changes retain their CLI and MCP operations. Additional dashboard-only
`GET /api/graph` views are `overview`, `gaps`, `find`, `explain`, `subgraph`, `review`, `history`,
`investigate`, `impact`, `catalog` and `suggestions`. Only overview omits the ticket. Each projection uses the
current profile and a bounded paged response. An access denial clears the selected ticket.

`investigate` takes `kind`, `scope` (`own` or `shared` pull requests) and `query`. Items come newest first across time
zones, undated last. `totals` counts each kind as the summary's inventory does, with `shared` pull requests apart, and
`not_tests` counts recorded commands that run no test runner. A CI check counts as a test run. In privacy mode a
search matches only what is shown, so it can't confirm hidden text.

The diagram starts with up to 50 wording revisions and follows up to six hops, 250 nodes and 500 edges.
A partial neighborhood identifies pending nodes. Expanding one shows its direct links. Impact displays up to
50 requirements and 20 checks. Cross-ticket matching inspects up to 50 exact candidates and marks a capped
lookup. Counts and check lists concern recorded data only.

## The evidence model

Every link carries one **basis**:

| Basis | Meaning | Example |
|---|---|---|
| observed | Chitragupta saw it in a record | a commit's files, a PR's commits, a CI run on a PR head |
| declared | a developer stated it | a plan step that addresses `ac2`, an evidence pin mapping a test run to `ac1` |
| inferred | a suggestion with a confidence | a commit that touches exactly the file a plan names |
| unknown | not enough to say | a run whose commit was not captured |

Only declared links count towards implementation, and only the Companion's verification ledger decides
verification. Inferred links are listed and never counted.

## The three statuses

Each requirement has three separate statuses. They are never merged into one score.

- **Plan coverage**: Covered, Partial, Missing or Unverified. Whether the plan the task is judged by (the approved
  plan, else the selected one) addresses the requirement, from the task's evaluation or its step mapping. A
  requirement reworded after the plan was made is *Unverified (requirement changed after this plan)*.
- **Implementation**: Linked, Partial, Unverified association or None. Linked means every implementation step for
  the requirement has a declared link to a commit or change. *Unverified association* means the ticket has changes,
  but none is linked to this requirement.
- **Verification**: Verified within recorded scope, Partial, Failed, Historical only or Unverified. This is the
  Companion's verification ledger, shown on the wording its baseline confirmed. The graph never shows more than the
  ledger. If Jira's wording moved on, the current wording is *Unverified* until a baseline confirms it.

When several tasks cover one requirement, the ticket's line shows the least favourable state among the tasks you can
see, and each task's own line is listed under it.

## What is not proof

- A passing test run counts only where it applies: the run records the commit it ran on, and the graph compares it
  with the pull request heads and branch tips it knows. A newer head is shown as a gap; it is never assumed tested.
- A pinned copy of a run or commit that is no longer kept ("pinned copy; source no longer retained") keeps the weight
  the ledger gives it and is never shown as new.
- Self-reported evidence (a manual acceptance or code inspection you recorded) is labelled self-reported.
- Requirements come from the cached card. A card cut at 3,000 characters or a failed read is a named gap, and a
  partial read never removes a requirement.

## Access and privacy

Every read checks the ticket against your current profile first; a ticket outside it reads as "Not available". Tasks
in repositories your profile no longer includes are left out entirely: their links, aliases, statuses, counts and
next action. The filter runs before anything is counted, ordered or cut into pages. Page cursors are bound to the
published content and, when something is left out, to what is visible: after a revocation or a new publication an old
cursor asks you to reload the view instead of resuming in the wrong place. After a profile change the graph answers "rebuilding" until the next background run, and changes from
before the change are "unavailable". Text from Jira, commits and PRs is shown as plain text: secrets are redacted and
links, paths and control characters are removed.

## Storage

- `<home>/.worklog/cache/evidence-graph.sqlite`: the index. It is derived; deleting it loses nothing. Five tables
  (nodes, edges, requirements, sources, meta). A change of its schema or of the builder's version rebuilds every ticket.
  Two small read indexes over the rows that can count as ambiguous or stale (`nodes_flagged`, `edges_flagged`) are
  added to an older file by the next sync, in one transaction and without a rebuild; until then reads give the same
  answers, slower.
- `<home>/data/graph/<KEY>.json`: per ticket, the requirement wording over time and a journal of what changed. This is
  the one file a rebuild cannot recreate. Bounds: at most 200 journal entries, 50 requirement snapshots, 100 items per
  list in one entry, 20,000 items in one state, and 4 MiB. Old journal entries and requirement occurrences are
  compacted with retention metadata; if current requirements alone exceed the bound, the update fails and keeps the
  previous file.
- `<home>/.worklog/locks/evidence-graph.lock`: one writer of the index and the history files at a time.

All three stay on your machine; nothing is pushed or shared (see [privacy.md](privacy.md)).

The background run's step `evidence_graph` updates both after the Companion step: dirty tickets first, then any ticket
whose inputs changed, at most 25 tickets or about 2 seconds per run (checked between tickets, so one large ticket can
overrun it). An unchanged ticket does not rewrite its graph or history. A run that stops before scanning every
ticket saves a progress cursor in the index. "Changed" is decided by a signature over the
inputs' SHA-256 content digests, sizes and times plus a digest of the settings that shape the graph; the graph's own
files are not part of it. A source that moves during a build is deferred instead of published as fresh.
Nothing runs while capture is paused.

## Rebuild and recovery

`cli graph rebuild` stages a complete index from cached records, then activates it in one SQLite transaction. A
failed stage leaves the previous complete index readable. It waits for a running background tick to finish (the
same lock other commands use) and prints `skipped: a background run is in progress` if it cannot get it, changing
nothing. A rebuild keeps existing journal positions; a changed cached source can advance a journal while staging,
and readers show only history through the index's published position until activation.

Each update publishes in two steps: the history file first (written whole, then swapped in), then the index rows in
one SQL transaction. Before the next update of a ticket, recovery compares the two: an index behind its history file
is brought up to it, an interrupted publish is completed at its own sequence number, and nothing is ever written
twice. A structurally corrupt history file is moved aside as `<KEY>.json.corrupt-<time>`, reported in the run log
and restarted; it is never replaced silently. Losing it resets that ticket's change history only; the current graph
is rebuilt from the cached records as before. A valid history file over 4 MiB remains untouched and blocks that
ticket's rebuild until reviewed.

Within one process, graph readers close a ticket's history file before a writer
replaces it. This avoids Windows file sharing conflicts. The writer releases
the file lock before updating SQLite, so readers can finish their queries.

History schema 2 adds retention and repository provenance. Existing schema-1 files are backed up before a forward
migration changes them; the migration is safe to repeat. A history file from a future schema is left untouched and
reported as unsupported. An old delta without enough scope information is withheld from changes and Resume.

After a profile change every index row is removed before anything is rebuilt, and the graph answers "rebuilding"
until the next background run. The history files stay, but their earlier entries are not shown under the new
profile.

### If the index looks wrong

The index can always be thrown away; the history files cannot. In this order:

1. `cli graph status` says whether the index is built, how many tickets are behind and the last problem.
2. `cli graph rebuild` replaces every row from the cached records and keeps the journal positions.
3. If the file itself is damaged, the graph reads as *not built* and the next background run starts a new file.
   Deleting `<home>/.worklog/cache/evidence-graph.sqlite` while nothing runs has the same effect. Leave
   `<home>/data/graph/` alone.
4. To check an answer against the slower path that loads the whole ticket before it filters and pages, set
   `CHITRAGUPTA_GRAPH_READS=full` for that command (or for the dashboard process) and ask again. Both paths apply the
   same access rules and give the same answer, cursors included; a difference is a bug worth reporting.

## Performance (measured)

A read's cost follows the page it returns, not the ticket. Measured 2026-12-25 on Windows 11 (10.0.26300), Intel64
Family 6 Model 170, 18 CPUs, Python 3.13.15, with `CG_SCALE_REPORT=1 python -m unittest
tests.test_graph_scale.FixtureB.test_fixture_b_reads_without_ci`: one ticket with 120 requirements, 1,500 commits
and 3,302 nodes, 200 calls per view, the version before and this one right after each other. Nothing else was running,
but the laptop was on battery, which slows it. The times depend on the machine; the work per read does not.

| View | Before, p50 / p95 | After, p50 / p95 | Before: decoded / redacted | After: decoded / redacted |
|---|---:|---:|---:|---:|
| `summary` | 147.5 / 162.5 ms | 16.3 / 21.1 ms | 13,490 / 721 | 271 / 60 |
| `trace` (R1) | 384.4 / 411.4 ms | 19.1 / 23.3 ms | 13,489 / 10,900 | 212 / 151 |
| `changes` | 126.4 / 144.6 ms | 13.1 / 17.3 ms | 13,489 / 361 | 215 / 7 |

The design target is a p95 under 50 ms per view. Every view meets it here, and so does a `trace` of a requirement linked
to all 1,500 commits (33.2 / 41.9 ms). With several test runs sharing the machine, `trace` reached 59 ms and the
1,500-commit trace 99 ms. On this fixture `changes` has no published history to show, so its time covers that answer
only. Peak memory of a read (`tracemalloc`) went from 28-29 MiB to 1.3-4.6 MiB. The first read in a new process took
59-126 ms under load (219-743 ms before). The index grew by 8 KiB.

The background run looks up once per pass what its tickets share: your personal scope, the task checks, the profile,
and the hashes of repository and activity files. Each ticket's own record, card and tasks are still read for itself,
and a ticket that looks changed goes through the full checks again before anything is built or deleted. A shared file
that changes during a pass is picked up by the next one. With 200 tickets, on the same machine on battery and
alternating with the version before: a complete scan with nothing changed took 185-252 ms (1.8-2.6 s before; target
100 ms, open), and a run that rebuilds one changed ticket 298-525 ms (1.9-3.4 s before; target 200 ms, open).

### Measurement of 2026-11-26

Synthetic measurement, 2026-11-26: Windows 11 (10.0.26200), Intel64 Family 6 Model 170, 18 CPUs,
Python 3.13.15. `CG_SCALE_REPORT=1 python -m unittest tests.test_graph_scale -v` passed all four tests in
908.719 seconds. Fixture A has 200 tickets, 14,520 nodes; Fixture B has 120 requirements and 1,500 commits,
with 4,502 nodes at the CI caps or 3,302 without CI. The 200 calls per view are in process and use an isolated
synthetic home. These are one-run observations; the design targets remain unmet where marked.

| Measure | Fixture A | Fixture B | Design target |
|---|---:|---:|---:|
| Full rebuild / large ticket build | 20.871 s | 20.201 s with CI; 11.133 s without | — |
| Complete no-change scan | 3.042 s (30 s budget, no writes) | 39.8 ms with CI | < 100 ms |
| Dirty one-ticket `sync` call | 2.011 s, including the following background scan | — | < 200 ms |
| `summary` p50 / p95 | 29.0 / 44.5 ms | 532.7 / 1,164.2 ms without CI | p95 < 50 ms |
| `trace` p50 / p95 | 43.0 / 51.4 ms | 1,515.3 / 1,984.0 ms without CI | p95 < 50 ms |
| `changes` p50 / p95 | 35.8 / 52.8 ms | 522.0 / 1,136.4 ms without CI | p95 < 50 ms |
| Index | 13.8 MiB | 4.20 MiB with CI | — |
| Large-ticket build peak (`tracemalloc`) | — | 24.1 MiB with CI; 17.2 MiB without | — |
| Large-ticket history, 200 entries | — | 742.8 KiB with CI | — |

The 50-item and 64-KiB response caps held, including 36 pages for the large ticket. At that
time a read materialized the ticket's whole graph for each page, so the read latency target was missed. The background
run processes its first ticket even if opening or preparing the index takes two seconds. It checks the time budget before starting each subsequent ticket. A bounded run that
stops before scanning all tickets writes its progress cursor; the no-write measurement above gave the complete
scan a 30-second budget.

### Earlier measurement

Measured once with `CG_SCALE_REPORT=1 python -m unittest tests.test_graph_scale -v` on 2026-11-17: Windows 11
(10.0.26200), Intel64 Family 6 Model 170, 18 CPUs, Python 3.13.15, synthetic records in a temp home, other work
running on the machine. One run, so treat the numbers as an order of magnitude. The targets are the design's, to
compare against; they are not promises.

| Measure | Fixture A: 200 tickets | Fixture B: one large ticket | Target |
|---|---|---|---|
| Full rebuild / build | 13.7 s | 17.7 s with the CI caps, 6.8 s without | — |
| No-change sync | 1,172 ms (missed) | 37 ms | < 100 ms |
| One-ticket sync | 1,431 ms (missed) | (the build above) | < 200 ms |
| `summary` p50 / p95 | 14 / 23 ms | 175 / 630 ms (missed) | p95 < 50 ms |
| `trace` p50 / p95 | 21 / 33 ms | 428 / 485 ms (missed) | p95 < 50 ms |
| `changes` p50 / p95 | 17 / 27 ms | 149 / 175 ms (missed) | p95 < 50 ms |
| Index size | 13.4 MiB | 4.1 MiB | — |
| Peak memory (`tracemalloc`) | — | 24.0 MiB | — |
| History file | — | 624 KiB at 200 journal entries | — |

Fixture A: 200 tickets, 800 requirements, 5,000 commits over 6 repositories, 2,000 test runs, 400 pull requests, 40
workflows (14,520 nodes). Fixture B: 120 requirements, 1,500 commits, the 50-test cap, a pull request at the CI caps
(three heads of 300 check runs), three workflows, a full 200-entry journal (4,502 nodes). Fixture B's timed reads
run without its CI runs, as first measured (the summary of a ticket with CI runs failed then; it is fixed and
checked at the CI caps). The guards held in every run: each response at most 64 KiB and 50 items a page, a no-change
sync wrote nothing, and reads started no process and opened no connection. A single large ticket is not split across
background runs, so its build can overrun the 2-second budget of one run.

## Limits

These are the limits that ship. The graph says so where it applies, rather than guessing.

- Requirement-level implementation and verification links exist only where a developer mapped evidence in the
  Companion; elsewhere the graph says *Unverified association* / *Unverified*. Commits that mention the ticket but
  were not mapped stay ticket-level evidence.
- Test cases are commands, not individual tests. Code changes are files, not hunks or symbols.
- A captured run records the HEAD the hook observed after a simple command, not a proven execution revision, and
  nothing about the working tree, configuration or environment, so a run never verifies anything alone. Commands that
  change directory or can move HEAD record no head. Runs recorded before this was added know nothing.
- A repository is identified by its activity ledger, a task binding or its `repo.json`; otherwise by its folder name,
  marked as weak. When two repositories share a folder name and nothing separates them, the nodes say *ambiguous*
  and are not merged.
- Evidence mapped to plan steps before pins recorded their plan has no plan binding; where the step cannot be proven
  it is shown as ambiguous and does not count as linked.
- A commit pin is restricted to its canonical repository. Direct commit equality needs a full 40- or 64-character
  hexadecimal object ID. An unresolved pin remains a labelled pinned copy and does not count as implementation.
  A file path without a unique captured checkout and observation does not identify a code revision and cannot link
  every recorded change of that path.
- Change history across a profile change is not shown; it restarts under the new profile.
- Jira identity is the key; the Jira instance is added only when a task or a single configured instance supplies it.
  Jira text beyond 3,000 characters is not read; the source is then *partial*, and a partial read never removes a
  requirement.
- CI evidence: GitHub only, your own open pull requests, the latest three heads of each.
- Jev: recorded evaluations only. Jev never proposes links, and live Jev stays blocked by policy.
- The native Companion's Requirement trace is verified with the offline mod test kit only (see below).
- The change journal starts when the graph is first built for a ticket; earlier history is not reconstructed.
- A content signature reads cached input files, so an equal-size, equal-time replacement is detected on the next
  sync. Large homes can miss the old latency target; see the measured results above.

## Not verified

- The native pane's Requirement trace was tested in Claude Code's offline mod test kit (`claude plugin test
  companion`), not as a painted pane in a running session.
- No real Jira, Git host or CI provider was called: every test reads synthetic cached records.
- The dashboard page was checked with the browser checks in `scripts/ui/` against a synthetic home.

Opening a ticket starts with the requirements overview unless the address selects a trace. For a ticket without
requirements, the dashboard displays its recorded Knowledge connections when available. During index preparation,
**Knowledge connections** opens the independent catalog explorer.

See the [five-phase implementation plan](evidence-graph-plan.md) for design decisions and release checks.
