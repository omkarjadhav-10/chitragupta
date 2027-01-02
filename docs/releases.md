# Release tracking

Release tracking answers five questions per ticket, with the evidence behind each answer:

1. Which Jira release is the ticket scheduled for, and on what date?
2. Which release branch should development start from, in each repository the ticket touches?
3. Where should each PR go, and what is the next step?
4. Are the ticket's changes in the release branch, in QA and, when UAT is required, in UAT?
5. Which of my tickets are scheduled this month, and what is still missing?

It builds on [branch tracking](branch-tracking.md): the same branches, PRs and delivery check, pinned to the branch that ships the ticket's Jira release. The scheduled agent uses the existing read-only Jira jobs and can fetch remote-tracking refs. Your working tree, Git host and Jira issues stay unchanged. Branch names and commands it shows are suggestions for you to review and run yourself.

It is off until you turn it on: `"releases": {"enabled": true}` in `<home>/.worklog/config.json`, or **Track releases** on the dashboard's Settings page (group *Releases & UAT*). With many tickets, the first pass after that can take a few background runs. Each one saves what it checked, and the next one goes on from there.

## My tickets and commits

![Personal release counts and missing commits on sample tickets](images/dashboard-release-gaps.png)

Releases opens at the next scheduled month. The version picker separates your assignments from your
contributions. A ticket assigned elsewhere appears as **My commits only** when you authored code for
that release. You can inspect those changes without taking over the ticket or its checklist.
**Assigned to me** hides contributions. The release total counts a distinct patch once per repository,
even across clones. A change missing from both Release and UAT contributes one gap to that ticket.
Each destination also has a separate count. Only missing changes appear in the commit list and copied checklist.
Delivered commits still count toward the personal total. Unverified checks are counted separately and
cannot trigger a missing-commit reminder. Search by ticket, missing commit hash, subject, branch or repository.

The first eligible background run each hour checks non-merge commits from the last 90 days in watched
repositories with release branches. Configure the Jira account and every Git author email in **Profile**.
The check requires a ticket key in the subject or a development branch name. It checks unreleased Jira
versions for your assignments and for exact keys from your own changes. Jira refreshes every 12 hours
by default and when new keys appear, subject to the existing daily budget and source availability.
An incomplete search retains the last good result. Check the Git and Jira timestamps above the list.

A pinned or mapped shipping branch takes precedence. A unique exact date match can be used to compare
commits while the release plan still awaits confirmation. Check the displayed branch names. **Local only**
means the change was found on a local branch outside the remote-tracking history. Check whether earlier
local work has been superseded before promoting it. An unavailable or stale comparison shows **Unknown**.
Today links to outstanding changes on workdays. The Releases reminder stays visible across months.
Branch membership alone does not establish deployment or UAT acceptance.

### Reviewed replacements

A rewrite may change the commit message, patch and ticket number. After comparing the actual changes,
a local review can associate a discarded version with one or more delivered replacements. The agent
validates the full Git object IDs, developer and repository before saving the decision in
`.worklog/release-replacements.json`. It applies only while all replacements have verified release
evidence. If a replacement is missing from UAT, the reminder points to that version. Identical
subjects alone cannot suppress a warning.

## Working through a release

1. Open **Releases** and choose **Enable release tracking**. Check the Jira search status and your confirmed
   account under **Profile**. **Refresh view** rereads local evidence. The scheduled run refreshes integrations.
2. Use the release picker to see a single version or a whole month. **Assigned to me** narrows the list to
   confirmed assignments. Review **Overdue**, **Release date unresolved** and unplanned tickets below the list.
   A ticket from the Jira release search can be tracked before you start coding. For an active assignment without
   a record, **Add to planner** uses the existing background ownership check.
3. Choose **Review** on a ticket. Select the fix version if there are several. If Jira supplies no date, enter
   a local one. A later scheduled Jira version takes precedence. Choose **Set target branches** per repository.
   Only fetched names are offered. Confirm the shipping branch even for a QA-only strategy.
   Wait for the background check or use `/cg:check ABC-1001`. Review individual commits across release, QA and UAT.
4. Choose whether UAT is required or leave it to Jira. Add each script and task in execution order. Select
   every environment it needs and optionally set an earlier reminder date. Suggested SQL filenames come from
   ticket files, artifacts and saved scripts. Review these suggestions before adding them. Confirm the list is
   complete, including when no scripts are needed.
5. Open **Work by environment** to check all visible tickets together. Verify any shared scripts with your team
   before running them. Perform work through your normal deployment process. **Record run** saves a timestamp
   and an optional short reference. Each environment is independent. **Undo** reopens a check. Never paste SQL,
   credentials or database results here. Chitragupta cannot execute a script or verify a manual run.
6. Confirm UAT deployment for the current changes, then acceptance after UAT work is complete. **Ready** also
   requires every listed environment check, including production if selected. Use **Copy checklist** for a
   handoff of the filtered tickets. A change to the scheduled release, targets or ticket patches requires
   another review. Earlier confirmations remain visible for rechecking until replaced.

The background check raises reminders for delivery gaps, pending UAT work when the changes reach the branch,
due tasks and incomplete releases within three days or already overdue. Today links to urgent checks on current
tickets on working days. No external notification is sent by the board.

## Separate facts

These are kept apart and never derived from one another:

| Fact | Comes from |
|---|---|
| Release identity | The ticket's Jira fix version: project + version id (the name only while no id is known). |
| Planned date | The version's release date in Jira, else a configured Jira date field (`releases.jira.planned_date_field`). |
| Date in the release's name | Shown ("name says December 14th") and used to rank suggestions. Never a planned date. A fiscal label such as `FY99` is never turned into a calendar year. |
| Release branch | Per repository, resolved as below. A release named for one date can ship from a branch named for another. |

## Which release counts

- **One fix version:** that one.
- **Several fix versions:** none is chosen. The ticket shows *ambiguous* with the candidates, no development base is recommended, and a reminder asks you to choose: `/cg:branch release-pick ABC-1001 10001` (version id or exact name; `-` clears).
- **None, or Jira not read yet:** *unresolved* or *unknown*, never "no release" when Jira simply hasn't been read.
- **The ticket moves to another release:** the previous assignment is kept under `history` with the branch each repository used. Development branches started from the previous release branch and PRs still targeting it are flagged (`old-release-base`, `old-release-pr`). Earlier PRs stay on record; nothing is retargeted for you.

## Which branch ships it, per repository

Resolved separately for every repository, in this order:

1. **Your choice for one ticket:** `/cg:branch release-branch ABC-1001 service-ui <branch>`.
2. **Your mapping:** `releases.repos.<repo>.branches`, keyed by the Jira version id or its exact name. A version renamed in Jira keeps its id, and the versions catalog remembers its old names, so a mapping by the old name still matches. Set it with `/cg:branch release-map service-api "FY99 December 14th Release" release/ABC-9000/7th-dec-release`.
3. **An unambiguous structured link:** the Jira version's description names an existing release branch, or names a ticket key that exactly one release branch carries (a release coordination ticket such as `ABC-9000` in `release/ABC-9000/7th-dec-release`).
4. **Suggestions to confirm:** release branches this ticket or other tickets of the same release already used, and branch names whose date or month matches. A suggestion is never treated as certain.

A mapping alone doesn't prove the branch exists. Each result records `state`, `source`, `confidence`, whether it exists (remote or only local) and `verified_at` (the time the refs were last fetched, by Chitragupta or anyone else):

| State | Meaning | Used as the release that counts? |
|---|---|---|
| `confirmed` | Your choice or mapping, and the branch exists | yes |
| `linked` | A structured link, and the branch exists | yes |
| `mapped-missing` | Mapped, but no such branch in the fetched refs | no |
| `mapped-unverified` | Mapped, but this machine has no refs for the repository | no |
| `suggested` | Candidates only; you confirm with `release-map` | no |
| `unresolved` | Nothing matches; the missing decision is named | no |

Only `confirmed` and `linked` branches are pinned as the release target of the [delivery check](branch-tracking.md#the-delivery-check). The PreToolUse guard also warns when a new ticket branch is cut from, or a PR targets, another release branch than the pinned one.

### Which repositories a ticket touches

A repository counts when it has branches or PRs for the ticket. Other release repositories (those under `releases.repos`, or whose strategy starts from the release role) are shown as *candidates* ("If ABC-1001 changes service-ui: start from …"), never assumed. `/cg:branch release-repos ABC-1001 service-api` sets the list by hand (`-` clears).

## The workflow it follows

The steps come from the repository's branching strategy. For the release-then-QA-integration workflow use the built-in strategy `release-then-qa-sync`:

1. Create the development branch from the release branch, develop, PR it into the release branch, merge.
2. Create a new QA integration branch **from `qa`**, merge the **release branch** into it, resolve conflicts there, PR it into `qa`, merge.
3. UAT, when required, by the path you configure (below).

`release-then-qa` (the QA branch brings in your release-based branch) and the other strategies keep working; the next step is worded from each strategy's steps.

## Stages per repository

For each affected repository, from the delivery check's evidence (ancestry, same patch, squash PRs, reverts):

| Stage state | Meaning |
|---|---|
| `present` | Every commit of the ticket is in the destination. |
| `partial` | Some are (for example later commits not yet promoted). The detail says how many, and when the stage was complete before. |
| `missing` | None are, and the refs are fresh. |
| `unknown` | Can't be confirmed: refs stale or the last fetch failed, the release target isn't the resolved branch, or the source wasn't read. Never reported as missing. |
| `not_started` | No commits yet. |
| `not_applicable` | UAT not required. |

A merged PR proves that merge, not that later commits arrived or that anything was deployed. Commits pushed after a PR merged, reverted commits and conflict-resolved cherry-picks keep their own status.

**PRs** are listed per destination (release, QA, UAT) with state, dates and notes such as *closed unmerged; superseded by #12* or *followed by #14*. A shared QA integration PR is linked to every ticket whose commits its head carries (same commit or same patch), marked *shared, carries 1/1*; it is never credited as ownership of those tickets and never invented for a ticket it doesn't carry. A colleague's PR can be listed before its commits are fetched: it is looked at again after the next fetch.

**Development or integration.** Each of the ticket's branches is classified first. An *integration* branch carries the ticket's commits without being named for it (linked by commit message or patch), or starts from `qa` / `uat` and is named or used as one (a `qa` / `uat` token in its last name segment, or a PR back into that base). Everything else is a *development* branch, whatever it started from, and is checked against the resolved release branch. A PR is classified by its source: from a base branch it is a promotion, from an integration branch it is integration, otherwise it is the ticket's development work.

**Flags:** a development branch started from another release branch, from `main`, from `qa` / `uat` or any other base role (`wrong-base`, only for recorded starts: shared history alone never proves where a branch started); one started from a branch that isn't a known base stays *unproven*, listed, never dropped. A development PR into another release branch or into `main` (`wrong-target`) or straight into `qa` / `uat` (`dev-into-integration`), with the resolved release branch as the corrective target. Integration and promotion PRs are never flagged. The previous-release variants above stay.

**Freshness** is kept apart from status: refs fetched time, a failed fetch, a failed PR source, and whether open PRs are visible at all (with PR data from merge commits only they aren't, so the next step says "skip this if it's already open").

## UAT

**Requirement** is `required`, `not_required` or `unknown`, from (in order) your choice (`/cg:branch uat ABC-1001 required`), a configured Jira label (`releases.jira.uat_labels`), or the configured Jira field (`releases.jira.uat_field`, values mapped by `releases.jira.uat_values`). An empty or absent field is `unknown`, never "not required".

**Destination and path** are set per repository in `releases.repos.<repo>.uat`, or taken from a strategy step into the `uat` role:

```json
"uat": {"branch": "uat", "promotion": {"kind": "pr", "from": "uat", "brings": "cherry-pick"}}
```

`kind` is `pr` (a promotion branch from `from`, then a PR into the UAT branch), `sync` (the UAT branch receives `sync_from` at its next sync) or `unspecified` (your team's process; tracking still checks the branch). Without any of these, the UAT destination is reported as not configured.

When UAT is required and a destination branch is set, it becomes one more column of the delivery check. Four facts stay separate: required; changes in the UAT branch; **deployed** to UAT; **accepted**.

Deployment and acceptance belong to one **revision**: the exact set of the ticket's changes (every live repository's commits, by patch identity) that the UAT branch carries. When all of them are present a revision is recorded with the time it was first seen; a follow-up commit makes a new one. Evidence counts for a revision only when it came after that time:

- your own confirmation for exactly that revision: `/cg:branch uat-deployed ABC-1001`, `/cg:branch uat-accepted ABC-1001` (a later commit needs it again);
- a Jira status transition into a status listed in `releases.jira.uat_deployed_statuses` / `uat_accepted_statuses` (the evening check's status history), timed after the revision reached UAT;
- a Jira status read after then that changed into a listed status.

A status that already said *Accepted* before the latest changes reached UAT is the earlier changes' acceptance: kept under `uat.history`, shown as such, never the current one's ("Jira still says 'Accepted' from before the latest changes reached UAT: confirm it for the current ones"). A failed Jira read isn't an observation at all (its status is the last good card's), and with no read since the revision reached UAT the evidence is *unverified*. A ticket is ready only with deployment and acceptance for the revision in UAT now.

## Reminders

Recomputed from the evidence on every tick; showing one never clears it. A reminder goes away only when the evidence changes:

- UAT required but the changes aren't in the UAT branch (again after later commits) — with the next step.
- UAT branch has the (latest) changes but their deployment or acceptance is unverified, with what was seen and how to confirm it.
- UAT requirement unknown — asks you to settle it.
- Several fix versions, an unconfirmed release branch, a wrong base or target.

They appear on the ticket page, the Releases page, `get_alerts`, and in the session brief. Nothing is added to your prompts; the session brief comes once per session start (and after a resume, clear or compaction).

## The planning brief

When a session starts on a ticket's branch, the session context (written by the background tick, read by the SessionStart hook with its age) includes:

```text
Release plan for ABC-1001 (computed 2026-12-02 10:15; refresh with /cg:check ABC-1001):
Release: FY99 December 14th Release (planned 2026-12-14, Jira version release date); name says December 14th (shown only, never the planned date)
Repository service-api:
  Development base: release/ABC-9000/7th-dec-release (confirmed; your mapping …; refs fetched 2026-12-02 09:40)
  Development PR target: release/ABC-9000/7th-dec-release
  Observed: feature/ABC-1001-x ← release/ABC-9000/7th-dec-release [ok]; PR #51 feature/ABC-1001-x→release/ABC-9000/7th-dec-release merged
  Release: present (all 2 commits in release/ABC-9000/7th-dec-release) · QA: missing (none of 2 commits in qa)
  UAT: required (Jira customfield_10100 = Yes) → uat (PR from a branch cut from uat); missing (none of 2 commits in uat)
  Next: QA next: create a QA integration branch from qa (`git switch -c feature/ABC-1001-x-qa origin/qa`), merge release/ABC-9000/7th-dec-release into it (`git merge origin/release/ABC-9000/7th-dec-release`), resolve conflicts there, push, then PR feature/ABC-1001-x-qa → qa.
Jira read 2026-12-02 09:00.
```

Before development it names the base and the PR target; during development it flags mismatches; after the release merge it explains the QA integration step; after QA it lists what UAT still needs. When the base isn't certain it says so and gives no command. The same brief starts `/cg:branches <KEY>` and `get_branch_status`.

## The monthly overview

`/cg:branches` with no key (or `/cg:branches 2026-12`), `list_tickets(release="2026-12")` in recall, and the dashboard's **Releases** page show your tickets grouped by the planned release date of the month (default: this month in your profile's time zone and `day_starts_at` boundary, the same day My progress shows), with **Overdue** (planned before today, not ready; listed when you look at the current month or a later one, so late work stays in sight while planning ahead) and **Release date unresolved**. Each ticket keeps its per-repository detail; a ticket is *ready* only when every affected repository has every required stage present on fresh refs, its release branches are confirmed, and UAT is settled (required UAT also needs deployment and acceptance evidence for the changes in UAT now). A *Ready* computed longer ago than `releases.stale_hours` is shown as not ready, with "refresh with /cg:check", until a refresh confirms it again.

The dashboard shows the selected release first. Open a ticket to see per-repository evidence, reminders, ownership and freshness. A partial or failed search keeps earlier tickets visible.

"My tickets" (`releases.scope`): assigned to one of your confirmed Jira accounts, a development branch named for the ticket with your commits, or Claude Code work you did on it. An assignee answer is kept with the accounts it was compared with: after you change or remove a Jira account, an answer recorded for the old one is *unknown* until Jira is read again, never "assigned to you". Authoring a shared integration PR never makes a ticket yours. Tickets in `branching.ignore_tickets`, placeholders, keys Jira says don't exist and tickets in `releases.jira.exclude_statuses` (cancelled and the like) are left out.

## Jira reads

All through the read-only Jira MCP harness, in the background tick, within `mcp.daily_call_budget` and never from the evening reserve:

- **Ticket cards** (existing job, same single call) also read `fixVersions`, `assignee` and the configured fields.
- **Scope search** (`releases.jira.scope_jql`, default tickets with a fix version updated in 120 days), always narrowed to `assignee in (<your confirmed Jira ids>)` and `project in (<your Jira projects>)` (an `assignee = currentUser()` in your JQL is replaced: the signed-in account isn't evidence), ordered by key. Not run at all with no confirmed Jira account. One job every `scope_refresh_hours` (12) reads at most `scope_max_pages` (4) pages of `scope_limit` (50) rows in one model call; a pass that didn't reach the last page resumes from where it stopped 15 minutes later (within the daily budget), and a pass older than a day starts again. Every page is checked (an error object, a permission message or text is a failed page, never an empty result) and every row rechecked (another project or another assignee is rejected and counted under `rejected`) before `data/jira/_releases/scope.json` keeps its release facts. Rows are deduplicated by key. Only a complete pass, from the first page to the last, may drop a ticket it no longer returns (listed under `removed`); an unfinished or failed pass keeps earlier rows (marked `stale` until seen again) with the error and its time, so an overdue scope-only ticket stays in view.
- **Versions catalog:** one `jira_get_project_versions` per project at most every `versions_refresh_hours` (24), for projects whose tickets have fix versions; `data/jira/_versions/<PROJECT>.json`. It supplies ids and release dates when the MCP returns version names only.

At most two release jobs per tick. A failed job is recorded with its error and retried after the usual back-off; the release then shows its Jira read time and error rather than a guess.

## Configuration

`releases` in `config.json` (all optional; see [configuration.md](configuration.md#releases)):

```json
"releases": {
  "enabled": true,
  "jira": {"uat_field": "customfield_10100", "uat_values": {"required": ["yes"], "not_required": ["no"]},
           "uat_accepted_statuses": ["UAT Done"], "scope_limit": 50, "scope_max_pages": 4},
  "repos": {
    "service-api": {"branches": {"10001": "release/ABC-9000/7th-dec-release"},
                    "uat": {"branch": "uat", "promotion": {"kind": "pr", "from": "uat", "brings": "cherry-pick"}}},
    "service-ui": {"branches": {"FY99 December 14th Release": "release/ABC-9000/7th-dec-release"}}
  }
}
```

with `"branching": {"repos": {"service-api": {"strategy": "release-then-qa-sync"}, …}}`.

## Inbox lines

`/cg:branch` writes one of these to `inbox.md`; the tick applies it (`/cg:check` at once). Mappings go to the config through the config write path (backup, history); per-ticket choices go to the ticket's `release_override`.

```text
release-map: <repo> "<release id or name>" <branch>
release-unmap: <repo> "<release id or name>"
release-pick: <TICKET> "<release id or name>"|-
release-branch: <TICKET> <repo> <branch>|-
release-repos: <TICKET> <repo> [<repo> …]|-
uat: <TICKET> required|not_required|unknown
uat-deployed: <TICKET>
uat-accepted: <TICKET>
```

`uat-deployed` / `uat-accepted` record your confirmation for the changes in the UAT branch now (refused when they aren't all there yet); a later commit needs a new confirmation.

## Files

| File | Holds |
|---|---|
| `data/tickets/<KEY>.json` → `release` | Releases, selection, history, per-repo branch resolution, dev branches, PRs per destination, shared PRs, stages, flags, next step, freshness; UAT facts, reminders, readiness |
| `data/tickets/<KEY>.json` → `release_override` | Your per-ticket choices |
| `data/tickets/<KEY>.json` → `release_work` | Optional checklist, review, per-environment confirmations and up to 80 removed entries |
| `data/jira/_releases/scope.json` | The scope search: release facts per issue (with `seen_at`, `stale`), the accounts it was checked against (`binding`), `complete`, `total`, `collected`, the pass in progress (`cycle`), `rejected` counts, `removed`, `error` / `failed_at` |
| `data/jira/_versions/<PROJECT>.json` | Versions catalog with previous names |

The record is additive: existing data needs no migration, and switching tracking off removes only the `release` record (your overrides stay).

## Limits

- Where a branch was originally created can't be proven from ancestry; only a recorded start (command or reflog) is judged.
- Deployment and acceptance use configured Jira evidence or explicit confirmation for the current changes.
- With PR data from merge commits only, open, draft and closed PRs are invisible; QA and release steps are worded accordingly.
- Suggestions from branch-name dates are hints; a holiday-shifted release always needs your mapping.
