# Companion: plan, resume and verify a ticket

The Companion turns a Jira ticket into a deliberate, recoverable task: pick the task for today, save an implementation
plan as an immutable version, review it, approve the exact version you want to hand to Claude, and later resume from
recorded evidence instead of from memory or conversation history. It works in the dashboard (**Companion** page), as
text through `/cg:plan` and `/cg:resume`, and, optionally, as a native pane inside Claude Code (see
[Native panes](#native-pane-optional)).

Chitragupta still never writes code, runs tests, creates branches or PRs, or changes Jira. **Prepare coding handoff**
(formerly Execute Plan) **saves your approval and prepares a prompt for you to paste into an ordinary Claude turn**
(*Prepared; not submitted*). That turn
runs under your normal Claude Code permissions; Chitragupta only notices its activity afterwards through capture.

## The workflow

1. **Daily Planner.** Lists your in-scope tickets and saved tasks, grouped as *New*, *Planned*, *Review incomplete*,
   *In development*, *Paused*, *Testing*, *PR review* and *Closed* (collapsed). Each row names its [next step](#the-next-step)
   and why it is suggested (pinned, blocked, resumable, priority, recent activity). Jira status and the task stage are kept apart: a
   Done ticket or an open PR doesn't complete a task. Selecting a ticket changes only what you are looking at, never
   who did earlier work. When a configured repository uses a directory link or a Windows short path, the planner and Resume match the saved task by its resolved repository location.
2. **Requirements.** A new task starts from a requirement baseline proposed from the cached Jira card: configured
   criteria fields first (`companion.criteria_fields`), then cited bullet lines under an *Acceptance criteria* heading.
   You confirm it before it counts. The card keeps at most 3,000 description characters and ten comments, so a
   criterion past the cut is listed as a gap and the baseline says *Requirements incomplete*; with no criteria at all
   coverage is *unavailable*, never 100%. When you have read the whole ticket and the list is complete, tick *I have read
   the ticket, and these are all of its requirements*; it is never ticked beforehand. Without it you can later close only
   the known work ([what closing claims](verification-scope.md)). Comments and your clarifications stay *proposed* until you accept them into a
   new local baseline; Jira is never edited. Criterion IDs survive rewording and reordering, removed criteria stay in
   the baseline history, and a split criterion shares its parent's weight.
3. **Plan.** Write a plan yourself (**Write a plan manually** has the focus on a new task), paste one Claude drafted,
   or press **Generate with Claude** (a paid, explicit model call;
   see [Budgets](#budgets-and-paid-calls)). A plan has ordered steps with dependencies, proposed files and components
   (cited from recorded evidence, or labelled *proposed new file*), database considerations, the criterion-to-step
   mapping, risks and edge cases, tests with expected outcomes, and verification steps; assumptions and missing
   information are listed apart from confirmed requirements. Every save is a new immutable version with its parent; a
   generated improvement is only a *candidate* until you select it. The editor lists the steps: add one, change its text,
   its criteria and which steps it waits for, say why a supporting step is needed, or remove one. Which steps are refused, what is only named as a gap, and
   how a large plan is split: [Plans for one session](session-plans.md).
4. **Review.** The **Review** tab (formerly Jev Review) shows each criterion as *Covered*, *Partial*, *Missing* or
   *Unverified* and the coverage score with its numerator and denominator. It always offers both **Improve with
   Claude** (one Claude revision plus one evaluation attempt, never a loop) and **Prepare coding handoff**, with one of
   them recommended. While live Jev is unavailable, no evaluation request is offered; the unavailable reason is shown
   and **Manual assessment** stays. See [Jev](#jev-evaluation). *What this plan leaves open* comes first: problems that block an
   approval, then gaps, which never do. A plan larger than one session offers its parts: **Open part 1 in the editor** fills the
   editor with that part's steps, and only you save it. Each *candidate* lists the checks, tests and gaps it adds,
   removes or leaves open against the version it was made from.
5. **Execute.** Shows the exact version and digest, the baseline, the target repository and location, the findings and
   the unresolved risks; your click saves the approval and a checkpoint first, then prepares the copy packet. The
   approval expires after five minutes and is invalidated by any change to the plan, the baseline, the recorded
   context or your profile. The approval covers the exact text you copy, with every section, criterion, assumption and
   open gap; read it in Review first. Every press of Copy checks the approval again. An approval saved by an earlier
   version needs one new review. See [handoff integrity](handoff-integrity.md). Only one execution owner may hold a
   working tree at a time.
6. **Track.** Your ordinary Claude session does the work. The background tick (every five minutes) checkpoints new
   evidence for open tasks — commits, files, tests, PRs, decisions — without acknowledging it. Associate the captured
   session with the approval when you see it (*Started*); a copy that never shows up stays *Prepared*. Only a session
   with work on this ticket, in this worktree, from a turn that began after the approval can be associated
   ([when and why not](session-recovery.md)).
7. **Pause and resume.** **Pause** checkpoints the task and keeps capture running (`/cg:pause` is different: it stops
   capture globally). **Resume Task** rebuilds the situation from durable records only — no conversation history — and
   offers only the actions that fit: reopen the saved plan and latest evaluation; continue interrupted development
   with *completed*, *pending*, *uncertain* and *revalidate* steps; finish outstanding tests; or continue an existing
   PR (never a second one). **Prepare continuation** (formerly Resume Execution) prepares a continuation packet the
   same way. Nothing is submitted or run.
   Pause, a checkpoint and **Mark changes reviewed** also note where the ticket's [Evidence Graph](evidence-graph.md)
   stood; the Overview tab and `/cg:resume` then add *Evidence graph since your checkpoint*: requirements completed
   since, evidence that no longer holds, new commits, tests and runs (with their outcome and whether they apply),
   pull request and Jira changes, what is still outstanding and the graph's one next action. It only adds to the
   view: when the graph is not built, rebuilding or behind it says *unavailable* and everything else is unchanged,
   and it never changes which resume candidate is offered.
8. **Verify.** **Recheck saved evidence** (formerly Verify Requirements; it runs no tests) recomputes a
   requirement-by-requirement ledger: *Verified*, *Partial*,
   *Missing* or *Unverified*, with the evidence, the revision it applies to and why older evidence stopped applying.
   There are two ways to close a task, each with its own form on **Evidence**: **Complete as verified**, when everything the
   ticket asks is confirmed and proven, and **Close the known work**, when only the known part is. Above them you see what
   still stops it and how to settle each point, and what stays unconfirmed. That stays visible after closing and in
   the planner: only a task closed as verified ever reads *Completed*. Every check you list when you request
   verification is mandatory and stays listed until it has a result; tick *May not be needed (optional)* while you type
   one that you may set aside later. [What closing a task claims](verification-scope.md) has the rules.

## What counts as evidence

| Measure | What it is | What it is not |
|---|---|---|
| Plan coverage | `100 × Σ(weight × c) / Σ weight` over the confirmed criteria, with Covered = 1, Partial = 0.5, Missing = Unverified = 0. Four equally weighted criteria classified Covered, Partial, Missing, Unverified score 37.5%. | Proof that the code works. Classifier confidence never changes it. |
| Implementation progress | Evidenced implementation steps / approved implementation steps (verification steps not counted). | A checked box, a model's report or lines changed. |
| Functional verification | Verified criterion weight / total weight, from current, applicable test, CI or recorded acceptance evidence. | An old passing run, a Jira Done status, a merged PR, Jev confidence or Claude saying it is done. |

Evidence applies to the current code only when the repository, location, HEAD, working-tree, configuration and
environment it was observed under are all known and equal the current observation. Captured test runs don't record
their working-tree state yet, so they show *Applicability unknown* and can't verify a criterion on their own. You can
record what you observed (**Record current context** on Overview and Evidence: HEAD commit, branch, working tree, configuration and
environment; labelled *developer-recorded*) and what you checked yourself (**Record a result (your own check or a captured
run)** on Evidence) for the criteria and listed checks it covers. No result counts until commit, clean working tree, configuration
and environment are all recorded; the form names what is missing before you record it. Later
changes make earlier evidence *historical*; it is never erased. Cited evidence is pinned into the task so pruning old
test records can't remove it.

**CI checks** are read for GitHub pull requests you raised (your confirmed account only), while they are open, as part
of the existing PR refresh: `gh api` GET of the check runs of the PR's head commit (100 per page, at most 3 pages, at
most 5 PRs and 60 seconds per repository refresh; never on render). Each run keeps only its name, status, conclusion,
attempt and times — no logs, output or links. The state always belongs to the current head: *CI checks passed on head
…*, *need attention*, *still running*, *partly read* (a rate limit, a permission error or the page cap keeps the earlier
runs as stale), *missing* (a check that ran on an earlier head hasn't run on this one) or *unavailable* (not read yet,
or GitLab / Azure DevOps: *not implemented for this host*). A pass on an earlier head never clears the current one, and
a re-run stays a separate attempt. A CI run is evidence like a test run: it counts toward a criterion only when you map
it, and because GitHub doesn't report the configuration and environment it ran with, it shows *applicability unknown*
rather than verifying a criterion by itself.

**Since your last checkpoint** lists ingested evidence you haven't acknowledged. Background ingestion, saving or
reopening never marks it read; only **Mark changes reviewed** does.

## The next step

One decision says what a task needs next: its name, the reason, what happens there, and why it comes before what you may have expected. The planner
row, Updates, Home, `/cg:plan`, `/cg:resume`, this page and the native pane show the same one. It is a suggestion about where to
go: opening a page, polling or choosing a task never writes, starts, copies or acknowledges anything.

The first of these that applies is the step. The others stay in sight below it (*2 more things to settle*, or *Also to settle* in the pane and as text):

1. **Whose work, which task**: your profile isn't confirmed, nothing is selected, or the task is no longer in your scope.
2. **Two possible truths**: the ticket has attempts in several repositories, the repository or its branch isn't clear, another task holds the working
   tree, or the last handoff may have been used. A handoff you recorded as copied leads to **Check last handoff**, not to another copy.
3. **What the next step rests on has changed**: the requirements, the plan, the approval (it holds for five minutes) or a proof; or news speaks against a
   closed task.
4. **A plan job** runs, is being cancelled, or nobody knows how it ended and what it cost.
5. **The release mapping** is open, or changes arrived since your last review.
6. **The ordinary step of the stage**, from **Create plan** to **Complete as verified**.
7. **History** of a closed or archived task.

A button that only takes you to a place says so: *Open captured sessions* leads to the list where **Associate session** is. When the step changes
while you read, the page says it once; the same step is never announced again.

**Choosing a task** changes only what you look at. The task on screen stays until the other one has been read, then the text, the address, your drafts
and the keyboard focus change together. If it can't be read you keep the earlier view: *Could not open ABC-1002 … Still viewing ABC-1001*, with **Try again**. After
a changed account or scope nothing of the old task stays on screen.

**Privacy mode** (`companion.privacy`, `--privacy`, or the pane's option) hides titles and every text that you, Jira or a tool wrote, and keeps steps, IDs, states,
counts and times. What you ask for by name still opens: a plan's text, a draft, an approved handoff. *Pause* and *Save checkpoint* then ask
for a new note, because the saved one can't be shown or kept.

## Decisions, impact, attention and drafts

- **Decisions** (Overview tab) come from the ticket's recorded knowledge items and their supersession: *Confirmed*,
  *Proposed*, *Needs review*, *Superseded* or *Recorded (captured; not confirmed)*, with history kept. Conflicting
  decisions are shown side by side for review, never merged. A failed approach recorded in another repository or
  environment is marked *context only, not a prohibition here*.
- **Impact** (Overview tab) lists what a change may touch, from recorded links only: the ticket's files, APIs, saved
  requests and tests, other tickets that share them, and the cached database impact results. Each suggestion says why,
  whether the link is *Explicit*, *Historical* or *Inferred*, and a *Proposed check (text only; nothing runs from
  here)*. With nothing recorded it says *No recorded impact links*, never "no impact" or "safe to change".
- **Updates** (`#/companion?view=updates`; the Focus band shows a one-line summary) pages ten at a time through every
  recorded alert with *Showing X-Y of N*, an Active / Acknowledged & snoozed filter and, from a native link, a
  This-ticket filter that never selects that task. **Acknowledge** hides an item until its
  evidence materially changes (a new UAT revision reopens it); **Snooze…** hides it for 1 hour, 1 day or 1 week. Both
  change only what you see: a required item stays in the full list and its delivery or completion gate is unchanged.
  The state is per profile in `data/workflows/.attention.json`.
- **Handoff drafts** (Handoff tab → Drafts): **PR reviewer**, **QA tester** and **Next developer session** templates
  built from the task's own evidence, each with purpose, verified changes, evidence, risks and questions, next action
  and a **Missing information** section. They never say all tests pass, deployed or accepted without current evidence,
  and self-reported parts are labelled. **Generate draft** (no model) and **Save new version** keep every version;
  regenerating never overwrites your edit, and a draft whose sources changed keeps your text with *Source evidence
  changed*. **Copy draft** rechecks your access and redaction; nothing is sent anywhere. Text form:
  `cli companion draft <w_…> --audience pr|qa|session`.

## Jev evaluation

Jev (TypeSafe's structured decision model) would classify each criterion against the saved plan. **Live Jev is off by
the current safety policy**: Chitragupta's network guard allows only GET to two hosts, and an inference POST needs a
separately reviewed safety-contract change first. Until then Jev Review shows *Evaluation unavailable — Jev unavailable
by current safety policy*, never a 0% or a passing score. You can still review the plan yourself (**Record
assessment**: a *developer assessment*, labelled as such and never shown as a Jev score), improve it, and execute it
after acknowledging that it wasn't evaluated.

The adapter's Jev Review tab shows **Evaluation**, the developer assessment (**Classify the criteria yourself** →
**Record assessment**), the candidate versions, and **Improve or execute** with **Improve Plan** and **Execute Plan**,
one marked *Recommended*. Without an evaluation, Execute asks you to acknowledge "the unresolved risks, the unavailable
Jev evaluation and the unknown working-tree state" for that exact version.

The adapter is built and tested against synthetic stubs only: one choice question per criterion (at most 50 per
request, 256 KiB each way), separate feasibility and risk questions, answer validation (unknown IDs, values or
non-finite numbers become *Unverified*), at most two retries and only for 429/529, a 30-second request timeout and a
120-second deadline, cancellation, and a payload check that refuses secrets, absolute paths, URLs, tool requests and
raw database keys before anything would be sent. The credential would be an environment-variable name only
(`jev.credential_env`), and the first use would require acknowledging what is shared with the provider. The pinned
model name and the request shape are unverified against the live service.

## Budgets and paid calls

**Generate Plan** and **Improve Plan** are off until you set *Companion planning: spend ceiling per call*
(`budget.companion_call_usd`, Settings → Models & budget). Each explicit call first reserves that amount of today's
model spend cap (`budget.model_daily_usd`) under a lock shared by every session; a call whose reservation doesn't fit is
refused before anything runs. At most two paid Companion jobs run at a time, one per task; a second click shows the
running job instead of starting another. A call that times out after it may have been accepted keeps its reservation
as *outcome unknown* and is never retried on its own: **Retry** says it may cost twice. The Claude call runs in
Chitragupta's sandbox with no tools, the plugin disabled and a 180-second limit; its output is validated (unknown
criteria, invented existing files, paths, secrets and tool requests are refused) and saved as a new version before any
evaluation. Jev would add its own subcap ($0.50 a day, $0.10 per task a day).

Reading, refreshing, switching tabs, opening a pane and polling a job never call a model, a provider, Git or a
database, and never start a job.

## Storage and recovery

To read a saved task from a script, run `python -m chitragupta.companion resume <w_…>` and decode the JSON
output as UTF-8, including on Windows. This command leaves the task unchanged.

Each task is `data/workflows/<w_…>/` in the data home: content-addressed, hash-checked checkpoints
(`checkpoints/<sha256>.json`) and one `head.json` replaced atomically last, so a crash leaves either the previous or
the new complete checkpoint, never a mix. Saves carry the revision you edited: a concurrent save from another session
gets *changed elsewhere* with your text kept. A full disk or a busy lock answers *Not saved* with your draft kept, and
nothing is handed off. When a task reports *recovery required*, `python -m chitragupta.companion recover <w_…>` moves
incomplete or orphaned files to `quarantine/` and re-links the ticket, idempotently; it never picks a checkpoint for
you. Jobs live under `jobs/`, the spend
ledger in `data/workflows/.budget.json`. The ticket record keeps only a short `workflows` reference. Workflow folders
stay on this machine: they are not pushed, shared or indexed for search, and the nightly local backup
(`storage.local_backup_dir`, when set) includes them like the rest of the data home. Plans, approvals and checkpoints
are kept until you archive a task; archiving keeps its history.

The planner and the Companion summary list many tasks, so a save also leaves the few facts a list needs (stage, revision,
folder, blockers; no plan text) in `data/workflows/.summaries/`. It is a shortcut, not a record: a list uses it only while
it matches the saved task and otherwise reads the task itself, and opening a page never writes it. You can delete that
folder at any time; lists then open slower until each task is saved again. What you may see is checked again for every
answer. After an upgrade the background run writes them for up to 50 tasks at a time; until then a first list of many
tasks is as slow as before.

## Browser page: tabs, deep links and recovery

When you open a task from the planner, focus moves to its heading. Press **Tab** to reach **Overview**,
then **Right Arrow** to open **Plan**. The arrow keys move focus and selection together.

The task tabs are **Overview**, **Plan**, **Review**, **Evidence** and **Handoff** (internal `view` names `resume`,
`plan`, `review`, `verify`, `handoff`). `#/companion?w=<w_…>&view=<name>[&section=…]` opens that tab and places and
focuses the section; an address without `view` opens Overview, so older links keep working. While a task or the
new-task form is open, the planner sits behind **Change task**. `#/companion?ticket=KEY` opens the requirement
baseline form, `…&new_attempt=1` the form for another repository (no attempt is picked for you). Opening or loading a
route never writes.

**Refresh saved data** rereads the cached projections and resets paged lists (*Saved data reloaded. External sources
were not checked.*); a failure keeps the earlier view, labelled, with Retry. An answer has a size limit: a list that was cut says how many entries are missing. **Plan → Requirements** shows the
baseline's criteria, completeness and gaps and the cached proposal; **Save revised requirements** uses the existing
requirements action (a reason is required; criterion IDs, weights and exclusions are kept, a new criterion never
reuses an ID from an earlier baseline, and the previous baseline's lineage and coverage carry forward, as do its assumptions unless you change them).
Its stage gates show the prerequisite instead: wait for or cancel a planning job, pause active work, resolve a
handoff outcome, or reopen a closed task. A failed or outcome-unknown plan job can be retried only from its job
status, with the duplicate-cost acknowledgement and budget shown; a refresh never retries.

## Native pane (optional)

The `companion/` folder is a separate, optional plugin (`cg-companion`) for Claude Code hosts with Mods support. See
[companion/README.md](../companion/README.md) for activation, the screens, the keyboard and the tested surfaces. One
pane, **Chitragupta**, has **Task**, **Tasks**, **Updates** and **More**. It renders projections it reads from its own
MCP server's read-only `companion_read` tool, and opens an exact dashboard page through that server's
`companion_open_workspace` action only when you press a browser button; it never writes a workflow, never calls a
model or provider, and never submits a prompt. Without it, everything above works in the dashboard and through
`/cg:plan` and `/cg:resume`.

Selection, suggestion and execution ownership stay separate. The snapshot's `next_action` is [the next step](#the-next-step) of the
selected task (a ticket selected without a workflow gets its own **Set up task**, never another ticket's card). It carries a
stable `id`, `label`, a `short` label for narrow panes, the reason and its `place`; [the contract](changes/A18.md#the-answer) lists
every field and every state. Without a selection, the
snapshot's `suggestion` names one task from saved, authorized work (an evidenced execution owner, else the top
unfinished workflow or recorded activity); it is never selected until you press **Use**.

**Updates** reads `attention` (`status` active or quiet, an optional `ticket` filter, ten rows a page, a cursor bound
to the profile, scope, filter and content). Its `active_total` is the profile-wide badge; `total` is the filtered
count. **Evidence** shows the attempt's three measures and criteria and the ticket-wide
[Evidence Graph](evidence-graph.md) trace (*All repository attempts*), selected by stable requirement ID, qualified
when the graph is behind its inputs, and never showing an unexplained passing run beside a failing combination.
## On the ticket page

A ticket's **Plan & verify** tab (`#/tickets/KEY?tab=plan`) is the same task workspace as this page (one loader, one
protected action path, the same drafts), limited to that ticket and driven by the ticket address: `w=` the attempt,
`view=` the task view, `section=` the section, `new_attempt=1` the another-repository form. Without `view` it opens on
the view where the task's stage is decided (Plan for a new task, Review for a drafted plan, Handoff once approved,
Evidence while verifying, Overview otherwise). A stage guide leads: the current stage, the version and [the next step](#the-next-step)
with its reason and one button. The button only opens the place; confirming a baseline, generating a candidate, approving a
version and copying a handoff stay separate buttons there, the optional paid calls with their budget beside them. It shows *2 of 3 requirements covered by
plan v2* and the first unresolved requirement, *Implementation evidence* and *Verification* apart, and earlier stages
and plan versions in folds. The copy button there reads **Copy prompt for Claude Code** and confirms *Prompt copied*
once the clipboard accepts it; you paste it into your own Claude Code session. The ledger says *No test run recorded for
AC-n* when a criterion has no test, CI or acceptance run among its source events. Opening the tab, refreshing or the
15-second check never generates, evaluates or approves anything. Unsaved drafts and forms are kept for the browser tab
(session storage, with the profile generation they were typed under) and survive a reload, as do the scroll position and
focus; a version conflict keeps your text and shows the newest saved version beside it; a revocation or a profile change
clears them. A ticket without a task shows the requirement-baseline form. Every `#/companion` route the native mod opens
is unchanged.

Attention items about a task attempt (blocked, stale, a handoff or plan job outcome unknown) carry the attempt
(`task`: workflow, repository, view and section), the attempt's next step (`next`) and its address on the ticket's Plan & verify tab
(`links.next`, `links.task`). Home shows one row per task, however many alerts it has.

## Known limits

- Live Jev is blocked by policy (above); the manual review path is not a Jev evaluation.
- Direct prompt submission into a Claude session is disabled: the host can't yet prove a queued prompt is revalidated
  or cancelled after a context switch, so execution always uses the copy packet.
- Working-tree state at test time isn't captured, so automated verification needs a test record with a captured
  context or your recorded context plus a scoped acceptance check.
- CI checks are read for GitHub only (`gh` on PATH as an executable; a `.cmd` shim is refused by the command guard),
  not for GitLab, Azure DevOps or GitHub Enterprise, and a CI run alone never verifies a criterion (its configuration
  and environment are unknown).
- The native pane is verified only with Claude Code's offline mod test kit; interactive terminal, Desktop and VS Code
  walkthroughs (painting, real focus traversal, resizing, docking, the OS browser launch) are not done (see the
  companion README). A remote or mobile surface cannot reach this machine's loopback dashboard.


## Gemini Decision 1

In **Settings → Models & budget**, set **Gemini Decision 1 review reservation (USD)** to a positive amount. Enable the Jira MCP and set `GEMINI_API_KEY` in the environment that starts the Companion runner. Restart the dashboard after changing its environment.

When Companion saves or selects a plan, including a Claude-generated plan, it queues a plan review. An improved candidate is reviewed when you select it. Completing a task queues a separate completion review. You can request another review from **Review** or **Evidence**, including during development. Each job first reads the actual Jira issue through the configured read-only MCP and checks its key and instance. If the read fails, review stops.

Gemini compares the Jira summary, description and configured acceptance criteria with the selected plan or the current requirement ledger and its mapped observations. The report includes a decision for the full ticket, including requirements absent from the local baseline, and a decision for each applicable baseline criterion and each distinct Jira acceptance item extracted from the issue. Requests can include up to 49 distinct criteria plus the full-ticket question. The choices are covered, partial, missing and unverified. The dashboard shows the Jira fetch time and flags historical results when the inputs change. A Gemini classification is advisory. The normal evidence gates and explicit completion decision still apply.

Each request uses the existing MCP budget for the Jira read and reserves the configured amount against the daily model budget for Google. Successful calls count the reservation as estimated spend. Google bills according to your account. Set the reservation to zero to turn off future reviews. [Google Decisions API reference](https://ai.google.dev/api/decisions)

The same reviews show outside the dashboard: `cli companion review` and `cli companion verification` print the setup gap, the latest request and the recorded answers; Source status and the Companion's capabilities report whether Gemini is configured; the jobs budget shows Gemini's calls today against its ceiling; and `/cg:doctor` has a **Gemini Decision 1** row (off, not ready and why, or ready).

Repository scope checks resolve both the saved task location and the selected repository paths. An explicitly configured symlink can therefore create and reopen a task at its resolved location.

In the browser Daily Planner, search loaded tasks by ticket, title or repository. The result count indicates when more tasks are available. Clear search or press Escape to restore the list. Expand Task details for the selection rationale, requirements and repository attempts.
The text commands show all changes in each returned page. Follow the printed `cli companion changes` continuation to read the next page. Planner continuations retain the selected stage, and continuation commands preserve privacy mode. Reading these pages does not acknowledge changes.
