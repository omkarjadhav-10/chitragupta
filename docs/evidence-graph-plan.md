# Evidence Graph implementation plan

**Goal** — A developer can start at a ticket, requirement or changed file, see the evidence that matters, understand its limits and decide what to do next. The same facts should support resuming work, reviewing a pull request and investigating a regression.

[Current feature](evidence-graph.md) · [Read architecture](changes/A06.md) · [Companion](companion.md) · [Database scope](database.md) · [Dashboard](dashboard.md)

## What ships together

The checkout now contains working backend and frontend changes for all five phases. The sections below retain the original design and validation targets. They are a release checklist, not a record that every target has passed. See [the user guide](evidence-graph.md#using-the-explorer-on-the-dashboard) for the current controls and limits.

| Phase | Implementation in this checkout | Validation entry point |
| --- | --- | --- |
| 1 | Ranked issues, incomplete states, filter-independent membership and gap navigation | `tests.test_graph_model`, `tests.test_graph_views`, `tests.test_graph_explorer` |
| 2 | Search and filter across pages, bookmarked verdicts, direct citations and task links | `graphPhases` and `graphReview` browser cases |
| 3 | Bounded graph traversal, diagram, zoom, selection and link list | Diamond and cycle tests, `scripts/ui/graph_flow.py` |
| 4 | Attention queue, event timeline, loss filter and review copy check | Overview and history tests, preview and copy browser assertions |
| 5 | Reverse traversal, scoped database relationships, repository matches and reviewed partial mappings | `tests.test_graph_explorer`, `scripts/ui/graph_flow.py` |

The compatibility boundary lives in `dashboard/server.py`. Additional dashboard views dispatch to `graphexplorer.read`. CLI and MCP request schemas retain the original three operations. The queue reports recorded verification and index availability. A ticket read checks freshness. Historical comparisons depend on retained transitions. Cross-ticket lookup uses recorded identities and omits weak matches. Manual screen-reader checks and reviewer task timings are separate release checks.

### Validation on synthetic data

- The dashboard walkthrough passed in light and Dusk. It exercises navigation, keyboard focus, narrow layouts, accessibility checks, history across profile changes, and the review clipboard. The separate Companion walkthrough confirmed one saved revision following an explicit confirmation and zero writes before it.
- The scale suite exercised a 200-ticket index, 1,500 commits linked to one requirement, a 200-entry journal and CI at its capture limits. The queue read tickets in two batches. Sharing scope and redaction decisions within a request brought the first page from an initial 6.3 seconds to 104–105 ms on the same Windows host. Load varied between runs.
- A follow-up comparison reused one 200-ticket fixture on that host. Separate processes ran main, the explorer twice, then main again. Each recorded the first request separately and measured 25 warm reads per operation. Warm p95 for the queue was 96 ms, relationships 55–56 ms and PR review 54–57 ms. The older 50 ms target remains open on both versions.
- Keyboard, virtual screen reader and automated accessibility checks covered the summary, task scope, diagram, link list, review preview and narrow forced-colors view. A desktop screen reader session and independent reviewer task timings remain open.

| Existing read | Main warm p95, two runs (ms) | Explorer warm p95, two runs (ms) |
| --- | --- | --- |
| Summary | 56.7, 56.6 | 53.4, 56.2 |
| Trace | 92.9, 61.5 | 60.4, 60.5 |
| Changes | 55.2, 59.4 | 63.0, 58.9 |

### Phase overview

| Order | Developer outcome | Backend work | Frontend work | Release gate |
| --- | --- | --- | --- | --- |
| [1](#phase-1--make-the-answers-consistent) | Trust a failure, gap or next action | One gap policy, filter semantics, scope and paging | Explain missing evidence and failures consistently | Same answer in every applicable surface |
| [2](#phase-2--explain-the-selected-requirement) | Find which task and revision need work | Scoped explanations and stable selection | Requirement navigator, inspector and ledger links | Identify the failing task on desktop and phone |
| [3](#phase-3--draw-the-recorded-relationships) | Follow and defend a connection | Complete, bounded edge traversal | Interactive relationship diagram and equivalent list | All eligible edges accounted for across pages |
| [4](#phase-4--support-daily-review) | Resume work and prepare a PR | Attention queue, time windows and review text | Landing page, diff and pre-PR review | Complete a review without reading raw IDs |
| [5](#phase-5--investigate-impact-and-review-suggestions) | Work backwards from a change | Reverse lookup, scoped joins and suggestions | Impact view, investigations and reviewed mappings | No guessed link counts as proof |

Build each numbered slice below as a reviewable change with its tests. Deliver phase 1 first. Phase 2 provides the inspector used by phase 3. The phase 4 history work can start once phase 1 establishes the gap semantics. Ship its review experience after phase 3 can link findings to paths. Phase 5 uses the selection, authorization and traversal contracts of all earlier phases.

## Original problems and implementation priorities

| Current behavior | Consequence for a developer | First change to make |
| --- | --- | --- |
| [The graph model](../chitragupta/graphmodel.py) computes the next action. [The dashboard](../chitragupta/dashboard/app/pages/graph.js) filters loaded evidence cards separately. | A missing check has no card to filter. A passing check can coexist with incomplete implementation. | Write a failing test for each case, then return the issue and its target from the model. |
| [Trace](../chitragupta/graphviews.py) gives the filtered set of reachable IDs to [the reader](../chitragupta/graphquery.py) to find other evidence. | Changing a filter can put an already linked commit in the other evidence group. | Test membership independently of display filters on both read paths. |
| Status reasons are attached to paged summary rows. A bookmarked trace can resolve even when its row is on a later page. | An exact link can open without the explanation a reviewer needs. | Return the selected row's scoped explanation independently of its offset. |
| The trace returns the first edge that reached each node. The serialized edge omits its endpoints. | Connecting adjacent cards would invent paths and hide multiple parents. | Build and test the endpoint-preserving read before adding interactive connectors. |
| The landing page knows ticket activity and stage. [The journal](../chitragupta/graphstore.py) records bounded changes per ticket. | Recent work alone cannot establish a new failure, lost verification or impact. | Use an authorized overview projection and retained transitions for review. Require recorded identity for reverse lookup. |

### One scenario to carry through all five releases

Use the discounted-order fixture in [the browser regressions](../scripts/ui/regressions.js). The layout checks use a simulated response. The [end-to-end check](../scripts/ui/graph_flow.py) builds a separate two-repository graph, follows the failing workflow and confirms a mapping in a temporary home.

1. **Find the failure.** `ABC-1001` has a confirmed requirement `ac2`. The API check passes and the web check fails for the same wording. Assert one failed requirement and two task results. The failure stays visible under **Only gaps**.
2. **Explain it.** Open the failure by alias, refresh using its canonical ID, and follow the ledger link. Assert the web workflow, mapped run, reason and revision match the stored citation. Return to the same requirement.
3. **Follow the evidence.** Add a second recorded path from a PR to that run. Expect one run with two relationships. Select each relationship in the diagram and the text list and compare the inspector.
4. **Review the change.** Record a fix and a passing run, then change the wording. Compare to the prior checkpoint. The review names the earlier pass and asks for verification against the new wording.
5. **Work backwards.** Start at the changed file. Show the direct link and a second proposed plan association separately. Reject the suggestion, then revoke the web workflow. Repeat the investigation and confirm that no hidden file, test, count or recommendation survives.

## Design direction

Keep the dashboard shell, the Tickets page's quiet surfaces and the Horizon forest header. Use the Ticket Map's focus behavior for exploring relationships. Preserve the Evidence Graph's precise status vocabulary and keyboard access.

- **Entry.** A shallow sky banner, a searchable list of recently active tickets, then one ranked queue when phase 4 lands. The ticket picker always reaches older tickets. No request per ticket. Keep the selected ticket when switching to Tickets, the map or Knowledge.
- **Overview.** Show the source and age, one specific next action and a comparison of plan coverage, implementation and verification. Counts use eligible requirements across all pages. Never average these three measures. Show how many are excluded, removed or unconfirmed. A pass in recorded scope does not imply a release.
- **Focus.** Choosing a requirement keeps nearby requirements within reach. Put the exact wording and status reasons first. Selecting an evidence item answers “What happened?”, “Why does it count here?” and “What should I check next?”. Keep raw references under details. Retain text mode for copying and keyboards.
- **Visual hierarchy.** Reuse `TicketSky` once per page, Source Serif 4 for titles, IBM Plex Sans for descriptions, mono for keys and short revisions. Match `tickets.css` surfaces, 14–16 px panels, 20 px masthead corners, 4 px spacing increments and the sunset selection accent. Reserve status colors for status with icon and text. Ticket stage colors belong to ticket stage only. No moving background or glowing text.
- **Responsive layout.** Above 1100 px use a compact navigator beside the trace. Show an adjacent inspector only if the canvas stays legible. At tablet widths put detail underneath. On phones show a single reading order with a return control and flat paths. Keep long aliases, translated text, file paths and 200% zoom usable. Use 44 px touch targets where possible and at least 24 px on every keyboard stop.
- **Interaction.** Preserve `#/graph?ticket=ABC-1001&req=ac2` and `basis`, `hist` and `gaps`. Prefer stable `gr_…` links. New `mode`, `node`, `edge`, `w` and `window` values must be validated. Ticket switches clear stale selections. Use history entries for opening a destination, replacement for temporary filters. Esc closes detail and restores focus. Arrows move in a requirement list, Enter selects. Never require a hover, color, drag or animation.
- **Motion.** A single 120–220 ms focus change is sufficient. Keep stable positions as filters or evidence change. Respect the dashboard motion preference and the operating system. At reduced motion, update immediately.

## Contracts for every phase

1. **One source of truth.** Keep `graphbuild.ticket_graph` and `graphmodel` responsible for evidence and status. Only unambiguous declared implementation mappings count. Only the Companion ledger determines verification for confirmed wording. Show a newer observed head as a separate concern. A PR check, file match or deployment alone never upgrades verification.
2. **Access first.** Use `graphviews._reading` and `graphquery.Reader`. Apply current profile, task, repository and location visibility to both endpoints before traversal, ranking, counts or labels. Recheck generation in `_finish`. Use `Whole` as the reference implementation. Redact before returning any text, including tooltips, explanations, diffs and copied text. Do not put raw paths, commands, record IDs from databases or free text in links.
3. **Reads stay local.** No hook changes, repository inspection, background job launch, provider, model or database query on page open. Use the existing standard-library runtime, local SQLite index, prebuilt records, Preact modules and local assets. Keep all graph GETs read-only. A developer-confirmed mapping belongs to the guarded Companion action.
4. **Bound every response.** Retain 8 KiB input, 64 KiB serialized envelope and 50 primary items per page. Use opaque signed cursors tied to normalized arguments, profile, visible scope and publication. The per-response `snapshot_id` hashes the page, so it can differ across pages. Compare the publication sequence and content for the same ticket. Cancel or ignore superseded requests. A 403 clears cached and rendered sensitive content. On stale cursor, discard incompatible pages and offer reload.
5. **Compatibility.** Preserve `summary`, `trace`, `changes`, their existing fields, CLI text, `get_graph` and native Companion reads. Extend `graphviews` validation, dispatch, `dashboard/server.py` query parsing and route tests together. Add new read operations to other consumers only with their schema, rendering, privacy and parity tests. Never send new operation names to an older client. Fallback to the existing list if a new view is unavailable.
6. **Durability.** Prefer projections over persistent fields. Maintain the history-first publication and recovery order. Never reconstruct missing history from the latest index. Rebuildable indexes can be added at sync. Any canonical format change needs a backed-up forward migration, old fixture, recovery test and documentation before rollout.

### Backend and frontend handoff

For each phase, land the synthetic records and expected results first, then the read and its contract tests, then the consuming UI. Use one fixture to check the Python envelope, the HTTP response and the text a developer sees. Extend `VIEWS`, `ARGS`, `OPERATION`, `_validate`, `_cursor_ref` and `read` in [graphviews.py](../chitragupta/graphviews.py) together with the `/api/graph` allowlist in [server.py](../chitragupta/dashboard/server.py). Reject arguments for the wrong view. Keep new views dashboard-only until other clients opt in.

| Proposed read | Request after validation | Response the UI needs |
| --- | --- | --- |
| `gaps` | Ticket, optional requirement, workflow and cursor | Ordered issues, reason, scope, target, matching total and continuation. A missing check can have zero evidence IDs. |
| `explain` | Ticket and requirement, optional workflow and node | Canonical requirement, revision, combined verdicts, scope verdicts, decisive citations and safe destination identifiers. |
| `subgraph` | Ticket and requirement, optional workflow, basis, history, expansion node and cursor | Root, nodes, edges with both endpoints, omitted counts, limit reason and continuation. |
| `overview` | Optional queue filter and cursor | Visible tickets in priority order, top issue per ticket, counts, source state and last indexed time. |
| `history` and `review` | Ticket, optional workflow, requirement and named window or validated bounds | Resolved interval, continuity, retained events or review sections, publication and omissions. |
| `impact` and `suggestions` | Ticket and scoped source identifier, optional workflow and cursor | Visible destinations, relationship basis, citations, limits and allowed next actions. |

Render links from allowlisted destination kinds and validated IDs using the existing `href` helper. Never accept an executable command or a URL from an evidence label. Keep each mode's selection and pending request separate. Cancel on navigation, clear stale detail immediately, then restore focus only if the arriving reply still matches the route.

## Phase 1 — Make the answers consistent

**Acceptance story.** The same requirement passes in one repository and fails in another. “Only gaps” leads to the failing evidence. Selecting Observed does not turn an existing declaration into unrelated ticket evidence.

### 1A. Model and backend

- [ ] Add pure issue classification alongside `graphmodel.next_action`. Input is the authorized requirement, its counted scopes, current revision, source health and applicable evidence. Return stable kind, severity, dimension, requirement ID, optional workflow, reason, evidence IDs and an allowlisted action target. Separate requirement issues from ticket-wide source or delivery warnings.
- [ ] Use the same classifier in `graphviews.summary`, `_compact` and `resume` at their respective scopes. Preserve the string `next_action` and add a structured target. Derive critical flags per row, including beyond the first 50 IDs. Exclude removed or excluded rows from work counts. Distinguish zero eligible criteria from successful completion.
- [ ] Rank deterministically by severity, category, ordinal, workflow and ID. Start with applicable failures and changed wording, then missing plans, historical checks, missing or partial implementation, incomplete verification and review items. Handle partial and unevaluated plans explicitly. Only emit the all-clear message if evaluation is complete and no relevant gap remains.
- [ ] Separate full visible relationship membership from filtered results in `trace` and `Reader.loose`. Compute membership before applying basis. Preserve the legacy basis semantics for direct associations and document how subsequent observed links provide context. Return counts for hidden matches and unloaded groups. Show older evidence separately. Do not label a link hidden by a filter as absent.
- [ ] Add a paged `view=gaps&ticket=…` with optional requirement and workflow. Derive reasons before paging, including missing steps and missing checks that have no node. Hydrate only the page. Keep failures without a ledger citation distinct from failed verification.

| Situation | Expected result | Suggested action |
| --- | --- | --- |
| Applicable mapped check failed | Failed, critical | Inspect the run in its task |
| Wording changed after confirmation | Unverified for current wording | Compare revisions and review baseline |
| Verified in recorded scope, newer tip observed | Retain verification and flag newer tip | Review what changed and recheck |
| Partial implementation or plan | Outstanding, even when tests pass | Identify uncovered steps |
| Only inferred or ambiguous association | No implementation credit | Inspect the suggestion |
| Stale or truncated source | State the limit and last observation | Show the relevant recovery guidance |
| PR merged, required target missing | Delivery concern, separate from verification | Inspect the delivery matrix |

### 1B. Frontend

- [ ] Replace independent gap guesses in `pages/graph.js` with the scoped result. Show “No matching evidence”, “Not yet loaded”, “No recorded evidence” and “Source unavailable” separately. Keep a reason and action visible when a gap has no evidence node.
- [ ] Open the action's exact requirement and workflow, including a result outside the first summary page. Use row IDs for disclosure state. Keep paging errors visible with retry. Drop incompatible replies on ticket, basis, history, generation or permission changes.

### Validate and release

- [ ] Extend `test_graph_model.py` with the full status matrix, exclusions and order permutations. Extend `test_graph_views.py` with the two-repository failure, a declared commit with observed PR, a test run reachable twice, hidden scope and a missing-node gap. Test every basis, history setting and page boundary.
- [ ] Compare SQL and `Whole` in `test_a06_graph_performance.py`, including byte-limited pages. Check `test_graph_resume.py`, CLI, MCP and dashboard for identical reasons at identical scope. Revoking the failing scope must remove its failure, references and counts.
- [ ] Serve a real mapped failure through `scripts/ui/graphhome.py`. In Playwright toggle gaps, basis and history, then change ticket during pagination. Assert the selected failure, focus, counts and absence of stale data. **Gate** — no filtered item reclassified as unrelated and no false all-clear in the matrix.

## Phase 2 — Explain the selected requirement

**Acceptance story.** From the ticket's Evidence tab a developer reaches the right task, sees why two repositories disagree and opens that task's verification ledger without guessing the workflow.

### 2A. Backend

- [ ] Start from `summary.rows[].compact`, `statuses.scopes` and `trace.requirement`. Add a bounded `view=explain` for a requirement and optional node. Return canonical ID, revision, authorized scope rows, decisive reasons, citation and applicability per mapping, observed time and short revision, coverage and a safe internal destination. Resolve aliases with `resolve_requirement`. Require a choice for ambiguous aliases.
- [ ] Source the explanation from ledger citations for the specific criterion and revision. Distinguish a captured result, a developer mapping, self-report and a pinned copy. Validate full Git IDs for equality within a repository, shorten only for display. Indicate unavailable working-tree or environment information. Keep unavailable counts unknown.
- [ ] Resolve deep links independently of summary offset. Preserve the requested row while loading its neighbors. Use a cursor or bounded adjacent window. Do not download every page to highlight one selection.

### 2B. Frontend

- [ ] Complete the navigator with search across eligible requirements, critical and excluded filters, visible result counts and previous/next. Keep the overview sortable. Make status explanations available by keyboard and touch. Never extrapolate totals from loaded rows.
- [ ] Add an inspector for the selected scope and evidence. Present outcome, short revision, observation time, why it counts, limits and next step in that order. Show the exact task ledger, linked commit, branch view or recorded test source when authorized. Allow copying a sanitized test command only when the full command is known and safe to display. Never run it.
- [ ] Preserve cause and selected row while switching between text and visual modes. Handle `behind`, `not_built`, `rebuilding`, revoked, no criteria, all removed, empty, truncated, and missing source separately. Keep Knowledge connections for permitted tickets without criteria.

### Validate and release

- [ ] Add `tests/test_graph_explain.py` for same alias across tasks, stale pins, old wording, partial sources, privacy, revoked location and a 120-requirement deep link. Verify no hidden repository name reaches rendered text or links.
- [ ] In `scripts/ui/regressions.js` walk Tickets → Evidence → Graph → correct ledger → Back. Check keyboard-only and touch, long text, 200% zoom, reduced motion and a screen reader. Verify focus returns to the original row, including after Load more.
- [ ] **Gate** — a reviewer can identify the failing repository, revision and reason without opening raw metadata, and can reach its ledger in at most two actions from the selected trace. No eager trace, history or per-task requests on overview.

## Phase 3 — Draw the recorded relationships

**Acceptance story.** One run can be mapped directly to a requirement, executed for a test case and recorded on a PR. Selecting it exposes all three connections without duplicating the run.

### 3A. Backend

- [ ] Add `view=subgraph&ticket=…&requirement=…`. Keep the existing first-reaching-edge trace for compatible clients. Return a root revision, node records with stable IDs and typed links containing ID, source, destination, type, basis, lifecycle, applicability, reason and counting effect. Include limits, continuation and omitted-neighbor counts.
- [ ] In `graphviews` and both readers, separate “already expanded node” from “already emitted edge”. Traverse an allowlist in deterministic breadth-first batches. Deduplicate by edge ID, preserve parallel bases and multiple parents, stop cycles and never traverse via a hidden intermediate. Handle equivalent commits, cherry-picks and squashes without transferring unproven delivery.
- [ ] Start with a six-hop default and a hard traversal budget of 250 visible nodes and 500 eligible edges per expansion. Measure fan-out at the SQL boundary. Page primary edge records with deduplicated endpoint stubs inside the byte limit. Repeat the root, never emit dangling IDs, and expose a bounded continuation for a high-degree node. A capped neighborhood must say it is incomplete.
- [ ] Keep missing endpoint, excluded, historical and weak identity explicit. For exact file matches, `mapping_edges` creates a plan-level suggestion. Offer it through the associated plan as context without creating an asserted requirement-to-file mapping.

### 3B. Frontend

- [ ] Create a separately loaded diagram module using positioned HTML controls and local SVG paths. Group by requirement revision, plan and implementation, verification, delivery. Route edges by their actual endpoints. A commit can lead to both a PR and a release fact. Keep tests on their own branch. Avoid decorative edges across empty layers.
- [ ] Stable sort by scope, type, label and ID. Collapse repeated runs by case and revision. Expand on demand. Highlight upstream and downstream paths on focus or selection. Label observed, declared, inferred and unknown with different line patterns and text. Make the inspector explain each selected relationship. Add Fit, zoom, reset and an equivalent navigable edge list.
- [ ] Show the selected path first on small screens. Keep isolated nodes visible with an explanation. Use keyed controls, resize observation and animation-frame layout batching. Never send untrusted labels as markup or diagram source.

### Validate and release

- [ ] Add `tests/test_graph_subgraph.py`. Compare the union of pages with an independent fixture edge set for diamonds, loops, parallel links, high fan-out, ambiguous revisions and hidden intermediates. Shuffle insertion order and repeat. Assert endpoint closure, no duplicates, bounded work, stable ordering and cursor rejection on republish.
- [ ] Browser tests select the same run via PR and test, inspect all parents, resize, zoom and switch to list. Assert the same accessible relationship names, no overlapping or clipped controls and no loss of selection. Visually inspect dense and sparse examples in both themes.
- [ ] **Gate** — every visible edge in the requested neighborhood is returned or explicitly pending, no fabricated path, and no dependency on graph rendering to inspect a fact.

## Phase 4 — Support daily review

**Acceptance story.** A developer opens the graph after a break, finds a changed requirement, compares wording since a checkpoint and copies a review summary that states what remains uncertain.

### 4A. Backend

- [ ] Add ticketless `view=overview` as an explicit validation exception. Use visible ticket keys, batched index reads and authorized status rows. Avoid a loop over `summary`, history files and content signatures. Rank by issue severity, then recent activity and stable key. Return a single actionable item per ticket with issue totals and last indexed time. Mark freshness as unchecked until individual validation. Never treat an unbuilt ticket as clean.
- [ ] Add `view=history` over the published journal. Support last checkpoint for a selected workflow, since yesterday, last successful verification for a selected criterion and task, last wording change, and a custom local date range. Resolve half-open date intervals using the configured time zone, including daylight saving changes. Preserve `changes&since=N` for existing callers.
- [ ] Use retained, continuous, authorized transitions only. Distinguish an event list from folded net changes. Keep absent checkpoints, pruned wording, profile changes, interrupted publication and truncated deltas explicit. Never infer an earlier success from today's state. Return before/after wording only when retained and visible.
- [ ] Add `view=review` with eligible counts by dimension, open concerns, recorded PR and delivery state, source limitations, timestamps and next steps. Generate redacted review text from that same authorized publication. If a complete review cannot fit, say what is omitted and offer pages. Never silently copy a partial review as complete.

### 4B. Frontend

- [ ] Add Needs attention beside Recent tickets, with failed, changed, unlinked, stale and recently verified views. A “recently verified” claim requires a retained verification transition. Keep a count of unavailable records distinct from unresolved gaps. Each row opens the exact issue.
- [ ] Replace journal-position entry as the primary control with named windows. Keep advanced sequence input. Show a chronological timeline and accessible wording diff. Add **What lost coverage?** to isolate newly invalidated evidence while preserving the reason and recorded time.
- [ ] Offer **Review before PR** from the ticket and trace. Show the copy preview, included scopes, unknowns and link back to each concern. Revalidate publication and scope before copying. If changed, refresh and request another click. Use the existing clipboard fallback. Never create a PR, post or send.

### Validate and release

- [ ] Add overview, time-window and review tests. Use 200 tickets, a 200-entry journal, same-second transitions, pass → fail → pass, empty range, midnight, lost checkpoint, revoked workflow and stale or rebuilding input. Assert bounded query counts with no per-ticket history hydration.
- [ ] Walk queue → failure → diff → review → copy. Compare preview and clipboard byte for byte. Simulate clipboard denial, a profile change before copy and missing history. Confirm nothing was sent and no write route was called.
- [ ] **Gate** — every recommendation opens a visible source or explains why it cannot. A truncated or stale review cannot claim readiness. The ordinary ticket picker still works with no index.

## Phase 5 — Investigate impact and review suggestions

**Acceptance story.** A developer starts at a changed file, sees related requirements and tests, follows a cited endpoint to a permitted table, and reviews a possible mapping. The original evidence stays unchanged until explicit confirmation.

### 5A. Backend

- [ ] Add `view=impact` for a visible node or authorized catalog object. Use `edges_dst` within a ticket. For cross-ticket candidates, derive keys from canonical repository plus normalized relative path, full commit ID in that repository, exact route identity, or approved connection plus qualified object. Never join by basename, short SHA, host fragment or table name alone.
- [ ] Reuse Companion impact, Knowledge connections, endpoint traces and database projections. Check ticket, repository, connection, environment and column scope independently before each join. Return evidence references and label direct, historical, inferred or unknown ties. Permit one cross-ticket hop initially. If an index is needed, build it only during sync and verify revocation at read time.
- [ ] Add `view=suggestions` with deterministic candidates from exact planned paths, explicit criterion mentions, named checks and prior confirmed associations. Show why each appeared, scope, conflicting evidence and missing prerequisites. Keep plan-level matches at plan level. Suppress duplicates and already mapped evidence. No confidence threshold grants coverage.
- [ ] Use `companionevidence.current_sources` and `map_evidence` via `companion.record_evidence` for eligible confirmations. Recheck task revision, repository, baseline, plan, source and criterion at submit. Validate existing action schema and guard. If unsupported, send the developer to the existing manual mapping flow. Keep graph reads free of writes. Let the regular sync refresh the graph.

### 5B. Frontend

- [ ] Add **What could this change affect?** on file, commit, endpoint and table details. Show direct relationships first, then earlier tickets and suggested regression checks with their basis. “No recorded links” leaves impact unknown.
- [ ] Expand ticket investigation without acceptance criteria. Group findings, API requests, queries, database flows, files, PRs and runs by source. Use scoped detail links instead of copying raw SQL or request bodies. Preserve the source diagnostic and make the absence of requirement coverage explicit.
- [ ] Add **Review suggested links** with a side-by-side source and target, scope and consequence. Hand off to Plan & verify for an explicit confirmation. Dismiss locally. Show pending refresh, stale revision, changed source and duplicate states. No bulk acceptance or automatic verification.

### Validate and release

- [ ] Extend `test_endpoint_traces.py`, `test_db_access.py`, `test_db_impact.py` and Companion tests. Add graph impact and suggestion fixtures for namesake repositories, mirrored paths, short hashes, ambiguous endpoints, changed patches, removed evidence and revoked database access. Compare statuses and history before and after reading suggestions.
- [ ] Exercise a no-criteria investigation, reverse impact, dismissal, confirmation, concurrent edit, retry and sync. Verify one audited Companion write for one valid confirmation, zero on browse or dismiss, no duplicate mapping after retry and no new coverage without the appropriate declaration or ledger evidence.
- [ ] **Gate** — every cross-ticket link is explainable and authorized at read time. Revocation removes its nodes, counts, suggestions and copied text. No new external calls or automatic writes.

## Validation and rollout checklist

Use temporary homes from `tests/support.py` and the browser harness. Extend `tests/graphfixture.py` and `scripts/ui/graphhome.py` together. Preserve the existing keyboard, lazy-loading, privacy and paging regressions. Keep rich, genuinely built graphs in addition to mocked exceptional responses.

| Fixture | Required observation |
| --- | --- |
| ABC-1001, two tasks, one passing and one failing | One requirement shows both task results and names the decisive failure |
| ABC-1002, no cached criteria | Useful investigation, clearly scoped source diagnostics, no invented coverage |
| ABC-1003, 60+ criteria, long labels | Second page selection, Back, meaningful empty states and no horizontal page overflow |
| ABC-1004, rewording and changed revision | Old wording stays historical, comparable only within an uninterrupted profile |
| High fan-out and many unrelated commits | Bounded hydration, edge continuation and responsive interaction |
| Scope revoked while a request is pending | No stale content, counts, labels or actionable links survive |

### Commands from the repository root

```powershell
# Focused graph checks
python -m unittest tests.test_graph_explorer tests.test_graph_scale
python scripts/ui/graph_flow.py
python -m unittest tests.test_graph_model tests.test_graph_views tests.test_graph_ui tests.test_graph_resume
python -m unittest tests.test_graph_store tests.test_graph_requirements tests.test_graph_evidence tests.test_graph_source_diagnostics
python -m unittest tests.test_a06_graph_performance tests.test_observed_head
python scripts/ui/run.py --no-db --shots notes/local-tests/graph-review

# Integration and release validation
python scripts/ui/run.py
python -m unittest discover -s tests -t .
python scripts/bump_version.py --check
python scripts/scan.py --all
claude plugin validate .
git diff --check
```

For measurement, run `tests.test_graph_scale` with `CG_SCALE_REPORT=1` on the same machine before and after each read-path change. Record cold and warm p50/p95 by operation, bytes, SQL rows hydrated, peak memory, build time, index size and history size. Use [the two existing fixtures](evidence-graph.md#performance-measured). Include the CI-heavy case and a new fan-out fixture. Compare against that run's baseline because old published timings vary by machine.

- **Correctness and safety.** All phase tests and reference parity pass. Zero unauthorized rows, off-machine requests, subprocesses or writes on graph reads. Verify positive, zero, missing and incomplete cases. Test malformed arguments and hostile labels. Re-run the offline Companion mod tests if its payload changes.
- **Performance.** Existing first-view gate under one second in the browser harness. Proposed review thresholds are a 10% p95 regression on existing reads, 250 ms warm p95 for a new first page and 100 ms for a local selection. Investigate misses on the same hardware before accepting a regression. Keep bounded-response and no-unrelated-hydration checks deterministic in CI.
- **Visual QA.** Capture 320, 390, 768, 900, 1280 and 1440 px in light and Dusk. Compare with adjacent Tickets and Ticket Map screens. Check long paths, compact density, forced colors, 200% zoom, keyboard-only navigation and reduced motion. No serious or critical axe findings. Record keyboard and screen-reader results separately from automated checks.
- **Usability.** With the synthetic scenarios, ask a reviewer to find the failing repository, explain an old pass, prepare a review and trace a file backwards. Record time, steps and wrong turns before and after. A false assertion of completion blocks release even if the task was faster.
- **Release evidence.** Each phase includes its fixture changes, expected versus observed results, screenshots, measurements, outstanding limitations and updates to `docs/evidence-graph.md`, `docs/dashboard.md`, development context and `CHANGELOG.md`. Include MCP, Companion and safety docs when their contracts change. Keep company data out of examples and screenshots.
- **Recovery.** Ship additive reads before switching the UI. Retain the existing trace and text view until parity holds. If a projection regresses, revert its UI entry and keep the previous read path. Never delete history, clear the user's ledger or relax authorization to recover a view. Test rebuild after interrupted publication and read compatibility before retiring any old shape.
