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
(the same text, see [mcp.md](mcp.md)); the optional native Companion reads them as `graph_summary`, `graph_trace` and
`graph_changes` through its bridge (the same JSON as `--json`). On the dashboard, **Evidence graph** (More menu,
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
Resume tab and `/cg:resume` then show, for that task only: requirements **completed since**, evidence that **no
longer holds**, **new commits**, **new tests and runs** (outcome and applicability), **pull requests and release**,
**Jira changes** (requirements added, reworded, removed, restored; the source's completeness), what is still
**outstanding**, and the one next action. Each list shows at most 10 items beside its total.

A checkpoint from another profile generation, or one the history no longer reaches, counts as absent: the view says
why and still lists what is outstanding. When the graph is not built, rebuilding, behind its inputs or unreadable,
the section reads *unavailable* and the rest of the Resume view is exactly as before. The call goes one way: Resume
asks the graph; the graph never calls Resume, and the resume candidate offered never depends on it.

## Using the explorer on the dashboard

Open **Evidence graph** from the More menu (<kbd>g</kbd> <kbd>v</kbd>), from **Evidence graph** on a ticket's page, or
from the Companion's Verification tab, and pick a ticket.

- **Requirements**: each row shows the alias, the wording and the three statuses as an icon and a word; *Critical*
  marks what needs attention first. Requirements not confirmed in a task baseline and ones removed from Jira have their
  own groups. <kbd>↑</kbd> / <kbd>↓</kbd> move between requirements and <kbd>Enter</kbd> selects one.
- **Trace**: the selected requirement and one column per layer — plan steps, code, commits, tests, pull requests,
  release — read left to right. Each card says how it is linked: `observed · …`, `declared · …` or
  `inferred · 0.5 · …`; an inferred card is dashed and labelled *Inferred: a suggestion, not counted*. Select a card
  (<kbd>Tab</kbd> to it, <kbd>Enter</kbd>) to open its details in place: its source, lifecycle, the link and its
  evidence, whether it applies now and why, and who declared it. <kbd>Esc</kbd> closes it.
- **Filters**: *All links*, *Observed*, *Declared* or *Inferred*; *Include historical* adds earlier wording and
  superseded links; *Only gaps* keeps what does not count as it stands (historical, inferred, not applicable now) and
  shows the empty layers. Filters are part of the address, so they keep your selection and survive a reload.
- **Show as text**: the same trace as a nested list, for reading or copying.
- **Other evidence on this ticket**: commits, runs and pull requests of the ticket that are not linked to this
  requirement.
- **What changed**: the changes since the last one, or since a journal position you enter.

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
next action. After a profile change the graph answers "rebuilding" until the next background run, and changes from
before the change are "unavailable". Text from Jira, commits and PRs is shown as plain text: secrets are redacted and
links, paths and control characters are removed.

## Storage

- `<home>/.worklog/cache/evidence-graph.sqlite`: the index. It is derived; deleting it loses nothing.
- `<home>/data/graph/<KEY>.json`: per ticket, the requirement wording over time and a journal of what changed (at most
  200 entries and 4 MiB).

The background run updates both after the Companion step: dirty tickets first, then any ticket whose inputs changed,
at most 25 tickets or about 2 seconds per run. A ticket whose inputs did not change writes nothing.

## Rebuild and recovery

`cli graph rebuild` replaces the index from cached records. It waits for a running background tick to finish (the
same lock other commands use) and prints `skipped: a background run is in progress` if it cannot get it, changing
nothing. A history file is never rewritten: an interrupted update is completed at its own sequence number, and a file
that cannot be read is kept aside and restarted.

## Performance (measured)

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

- Jira identity is the key; the Jira instance is added when a task or a single configured instance supplies it.
- A repository is identified by its activity ledger, a task binding or its `repo.json`; otherwise by its folder name,
  marked as weak.
- Only links a developer declared reach a requirement. Commits that mention the ticket but were not mapped stay
  ticket-level evidence.
