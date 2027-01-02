# Retrospective worklog planning

Ask the Chitragupta recall skill to "prepare a Jira worklog plan for last week" or supply an explicit date range.
It builds a reviewable table from daily notes, ticket history, recorded commits and PRs, and available read-only
Jira evidence. The recall skill does this itself from Chitragupta's read-only tools and files (there is no separate
planning engine), so its checks are instructions it follows, not computed guarantees. `/cg:timesheet` remains an activity estimate; `/cg:log` records explicit local adjustments.

The plan uses your confirmed profile, working timezone and calendar. It checks ticket scope and creation dates,
maps epic evidence to appropriate children, and separates existing Jira entries from local drafts and manual
time. Missing or incomplete evidence is shown as a gap. Commit volume does not establish hours worked, and
the configured daily target is not proof of a full day's work.

Review the dated rows, durations, starts, descriptions and evidence before requesting local corrections. The
table includes daily and ticket totals, existing versus additional time, skipped days and unresolved rows.
Proposed starts respect lunch and existing entries; timezone conversions preserve the actual instant instead
of applying a fixed previous-day rule. Unverified rows stay out of the proposed total.

The recall skill keeps Jira read-only. Its plan is a manual handoff marked **Prepared; not submitted**.
To add entries, [review them in Worklog or use the typed command](#posting-reviewed-worklogs-to-jira).
Approval alone does not resend Slack. Local corrections use the existing
`/cg:log` directive grammar; copying the whole plan into extra-time lines can double-count automatic time.

## Local worklog

Open **Worklog → Day → Local worklog** to check measured time while Jira is offline. Expand a
source to inspect the activity windows and the reason a match is waiting. The same activity can
also appear in the Jira draft further down the page. Never add these totals together.

For a read-only replay from the plugin checkout, run either command. A range can cover up to
14 workdays by date. The commands use your configured data home and current profile.

```sh
python -m chitragupta cli worklog local 2026-11-04
python -m chitragupta cli worklog local --from 2026-11-02 --to 2026-11-06 --json
```

Suppose you spend one measured hour on `feature/ABC-1001-cache`, switch branches, then work
six hours and twenty minutes on `fix/abc-1002-retry`. With the ABC prefix configured, the two
local rows total 7h 20m even before the first Jira read. The draft can still be empty.

- **Tracked time** comes from the saved session totals when available. **Local worklog** replays
  measured turns, ignores navigation-only turns and includes the configured lead time for recorded
  commits and request runs. Overlaps count once, divided among distinct active tickets. The windows
  show activity before this division. An idle gap, a checkout or a daily target creates no minutes.
- A branch observation belongs to the recorded worktree. A matching, dated HEAD checkout can
  refine the switch time inside a turn when work continues. Current HEAD, a namesake repository and
  a branch seen only in another worktree cannot recover a missing timeline. A manual branch link
  takes priority. An unlink excludes that branch association. If a branch or a captured commit
  subject names several tickets, review the candidates before assigning the time.
- Use `/cg:log active: 2026-11-04 10:30 ABC-1002 in C:/work/shop-api` to select the ticket in that
  worktree from the stated time until a checkout. Picks follow the existing carry window. For an
  exact correction, `/cg:log time: 2026-11-04 10:30 30m ABC-1002 Tested retries.` replaces the
  activity it covers. The full manual entry stays in adjustments. Untimed additions stay separate.
  Conflicting choices require review. Check the actual clock times before applying corrections.

The local assignment and Jira match are independent. **Waiting for Jira** includes missing or stale
history. The background job refreshes within the configured limits. **Review Jira match** flags a
different owner, an out-of-scope ticket or contradictory evidence. A verified match means the
attribution rules accept that interval. PR policy, previous posts, manual changes, deductions and
the final preflight still apply. No local view or refresh posts time to Jira.

Replaying a day uses retained raw activity, Git records and calendar decisions. If raw activity has
expired, saved totals can remain visible but may have no recoverable intervals. The local view may
then contain only commit or request windows. Missing hours are never filled by guessing which
branch was active. Check existing Jira entries before adding any missing time by hand.

## Unassigned work

### Save a request without a ticket

Open **More → Task inbox**, choose **Call** or **Message**, type what needs doing and press **Enter** or **Add task**.
For example, choose **Message** and enter “Share the release checklist”. **Details** lets you add who asked, a
note and any whole minutes already spent. All three are optional. You can save a request even with Jira off and
no activity recorded. The inbox only uses what you enter. It never listens to calls or reads chat history.

**Task inbox** shows the open count across all workdays. Choose **Edit** to correct the task or add details, **Mark done**
to finish it, or **Done → Reopen** to bring it back. To remove an entry, use **Edit → Delete task → Delete permanently**.
**Worklog → Day** shows only tasks captured for the selected workday. Pick an earlier day there to record a missed request.

In Claude Code, you can also type one of the following commands.

```text
/cg:log task: call Review the refund flow
/cg:log task: message Share the release checklist
/cg:log task: 2026-10-16 message Check the export
```

A task saves immediately. Its minutes are a personal note and never increase tracked time, reduce unassigned
activity or change a Jira draft. If a ticket arrives later, review the recorded activity before logging any time.

### Review recorded time

**Today → Worklog** links to the **Unassigned work inbox** in **Worklog → Day**. Time without a ticket still counts toward
tracked time. For example, 90 minutes without a ticket shows 1h 30m in the inbox. An hour on ABC-1001 plus seven
unassigned hours shows eight hours tracked, one hour in the draft and seven in the inbox. A daily target never
adds minutes to a ticket.

Use **Review activity** to check the day line. With Jira attribution off, **Prepare a /cg:log command** lets you
choose a ticket, start, duration and description for one continuous stretch. Review the command and run it in
Claude Code. A timed entry replaces overlapping recorded minutes. Work outside its window remains in the inbox.
When only a day total survives, there are no original intervals to match against. Check the day before adding
time by hand. With Jira-aware attribution on, review the reasons and any suggested corrections for held time.

Saved messages stay in the delivery history. If a saved estimate exceeds the recorded time for a ticket,
the dashboard and the next draft use the current preview for its entries. Nothing is posted by opening the inbox.

## Jira-aware attribution

Which ticket's Jira worklog gets each measured minute is decided apart from which ticket a turn is *about*. A turn's
knowledge ticket (`_t`: findings, requests and lines, decided by `agent.attribute` and `common.ticket_for_turn`) is
the ticket **observed**; it can be a colleague's ticket whose branch you checked out. The worklog ticket comes from
`chitragupta/worklogattr.py`, deterministically, from cached records only (no Jira, Git-host or model call while the
message, a preview or the draft is built), so the 20:00 message, the dashboard's Jira preview, `/cg:today` and the
`/cg:worklog` draft always agree.

It has three modes (`worklogattr.mode`):

- **on**: `jira_worklog.attribution.enabled` is not `false`, the Jira MCP is on, a Jira account is confirmed in your
  profile and a development status is configured. The rules below decide every minute.
- **blocked**: enabled and the Jira MCP on, but no Jira account is confirmed, no development status is configured, or
  the [pull request rule](#the-pull-request-rule) has no usable value. The worklog stays measured, every interval is *pending* with that reason, and the draft has no entries
  and says why. It never falls back to the turn's own ticket or a branch name, and never fills the daily target; a
  composed evening message or a saved draft from before can't put that time in a post either.
- **Off** when `enabled` is `false` or the Jira MCP is off. The observed ticket is an estimate of which issue you
  worked on. Its duration comes from its recorded intervals and manual entries. Each ticket's time already logged
  in Jira comes off that ticket's automatic minutes first, then its manual entries. With the strict pull request
  rule and the Jira MCP on, automatic assignments stay held. Only manual entries and leave can be posted.

**Evidence.** The background tick runs one read-only job, `jira-worklog-tickets` (`mcpjobs.jira_worklog_tickets`):
one `jira_search` for tickets assigned to your confirmed Jira accounts in `attribution.dev_statuses` or
`attribution.completed_statuses` (names or ids, never a status category such as Done) within your profile's Jira
projects, plus the tickets your work touched; and one `jira_batch_get_changelogs` (status and assignee) for the tickets
already known. It runs when there is work newer than the last read, at most every `attribution.refresh_minutes` and
`attribution.reads_per_day` times a work day, within `mcp.daily_call_budget` and never from the 20:00 reserve. Half of
the budget outside that reserve is kept for these reads (3 of the default 10 calls), so ticket cards, Home's list and
the other jobs can't use it up. **Refresh from Jira** on the Worklog page runs the read when you ask for it, outside
all these limits. It checks the selected day's tickets first and flags missing histories or an incomplete search.
Before the evening message, a read runs if there is newer work or a ticket still waiting for a status change.
It uses the evening reserve outside `refresh_minutes` and `reads_per_day`, leaving room for the facts call and its retry.
It never holds the message up for long ([time limits](scheduling.md#when-the-evening-message-goes-out)).
If the message still has time waiting for a move, the background job checks again after the work day ends, within its
normal limits. A later read that settles pending time can send one "Corrected update" within `late_days`.
The record is `data/jira/_worklog/tickets.json` (account ids only). Hooks stay offline and fast: they record nothing new.

What a read proves:

- *Each ticket stands on its own history.* A ticket you pick, name or work on the branch of counts for the time its
  dated history covers, even when the search that returned it was incomplete. A changelog that is missing, cut or
  failed later changes nothing up to the last time it was read whole.
- *"Your only In Development ticket" needs a complete search.* After an incomplete one (more pages, no proof that the
  list is whole) that time stays pending, and so does the question whether a ticket that isn't listed is yours.
- *Nothing counts before the ticket was created.* When Jira's creation time can't be read, time before the first dated
  sign of the ticket waits for you.
- *A read belongs to your Jira server, accounts, projects and statuses.* After you change one of them it proves nothing
  until the next read; a project you remove stops counting at once.

PR authorship comes from the activity step's ledgers (`data/activity/<repo>.json`): PRs your confirmed provider account
opened, each tied to one ticket or to none by the same decision Today and My progress show
([progress](progress.md)). A `/cg:branch unlink` applies here too.

**Rules.**

1. *Eligible tickets* are yours (assignee) and in a configured status **at the time of the work**, from the dated
   status and assignee history. Work after the last Jira read, or on a ticket whose history wasn't read yet, is
   *pending* with a reason and is settled by a later read; repeating a build gives the same result, and a later status
   change does not rewrite earlier minutes. The one exception is a ticket whose
   [status was changed late](#a-status-changed-late). When a later read gets a ticket's status but not its history, the
   history read before still decides the work up to that earlier read. A ticket whose history is missing holds up only
   the decisions that need it (its branch, a pick of it, or whether another ticket is your only one In Development), and
   the reason names that ticket.
2. *One active In Development ticket per working context* (a worktree; a session outside a repository is its own).
   It is decided in this order:
   - **Your pick or your own words.** An `active:` pick, a switch in your own words, or naming your In Development
     ticket while nothing is active selects it, and it holds on the branch where you made it until that context
     checks out another branch, on the next work days too (a turn in another repository of the same session checks
     nothing out). Pick with `/cg:log`, which adds an
     `active: [YYYY-MM-DD] [HH:MM] <TICKET> in <this worktree>` line (the folder it runs in). A session outside a
     repository is named `in session:<id>`, as the note's ready line gives it. A pick written without `in` (what
     `/cg:log` writes outside a repository, and says so) applies to every context of the day but holds on no branch,
     so your own ticket's branch still decides in a worktree on it. A pick applies once, at its time: to the sessions
     running in that context then and to later sessions there. Two picks for the same folder and time that name
     different tickets of yours wait for you. A checkout in any of those sessions ends the hold for the entire
     worktree. It does so even when you did no work on the other branch. A failed switch or a listing is no checkout.
     Returning to the old branch does not restore it. If your selected ticket leaves
     In Development, its minutes stay with it even when you selected it on an earlier workday. Development
     Completed follows rule 3. In another status, time is *held* on the ticket unless its
     [status was changed late](#a-status-changed-late). Reassignment ends the pick.
   - **Your own ticket's branch.** The branch's ticket is your `/cg:branch link` for it, else the key in its name, else
     the ticket branch tracking found from the commit messages on it or the session that created it (never a patch-id
     match). When that ticket is yours and In Development it becomes the active ticket, with or without a commit. When
     it is Development Completed, rule 3 decides if the branch is verified as yours (a commit of yours recorded for that
     ticket on it, the source branch of a PR of yours for it, or your link). This proof belongs to the repository
     where you worked, including its linked worktrees. The same branch name elsewhere does not count. Without
     verification the time stays *pending* with the `/cg:branch link` command that settles it. In another status
     the time is *held* on it, with a `time:` line to log it anyway or for another ticket, unless its
     [status was changed late](#a-status-changed-late). Work on your own ticket's branch is never "inspected".
   - **The context's selection**: made earlier that day, or carried from the last `attribution.carry_days` work days
     (a day with work, or a work day or half day in your calendar; at most 14 calendar days back), across checkouts
     and restarts. The resolver follows the workdays in that window in order, so an intervening day on the
     same branch preserves your pick without extending its expiry. A colleague's branch, a release branch,
     detached HEAD or a comparison you asked for is inspected for it.
   - **With no selection**, your only In Development ticket. With several, the time stays *pending* ("choose the
     active ticket") with a ready `active:` line for each.

   What you write in your own words decides (`common.worklog_intent`, text outside pasted content, code and links):
   - *a switch* ("Switch my work to ABC-1003", "Working on ABC-1003 now", "Continue the ABC-1003 cleanup") starts a
     new interval on that ticket;
   - *a reference* ("Compare ABC-1003 with ABC-1001", "Check ABC-1002 to confirm how the validation works for
     ABC-1001", "look at", "how … works", two keys at once) keeps the active ticket;
   - *a ticket named without either* ("Does ABC-1003 have the same bug?") while another is active stays *pending*
     with the smallest way to settle it: "if you switched to ABC-1003, add
     `active: 2026-11-04 10:30 ABC-1003 in C:/work/shop-api` with /cg:log (and another for ABC-1001 from when you went
     back to it)". Naming the ticket that is already selected, or a short follow-up, is such a mention too: it never
     ties the selection to the branch you are on, so after a checkout your own ticket's branch decides and the
     mention there waits for you;
   - a ticket seen on a checkout, in a URL, in pasted text or in code never switches.

   Work with no allocation of its own (a colleague's branch, a release branch, detached HEAD) goes to the active
   ticket. Its comment uses that work's own worklog lines when they are plain investigation ("Checked how the
   validation works on a related branch…": no other ticket key, no fix, change, test, deployment or PR claim), else one
   neutral line saying another branch was inspected, never the other ticket. Sessions in two worktrees are independent;
   all sessions in the same worktree share the latest selection.
3. *Development Completed tickets* get only the time you spent explicitly on them (named in your own words, a short
   follow-up within 30 minutes of that, or work on its branch verified as yours) on a workday when your own PR for
   exactly that ticket was opened, to any target branch. A colleague's PR, your review, comment or merge, a PR from an
   earlier or later day, or a ticket key only in the target branch don't count. The PR's source branch and title must
   name that ticket and no other: when one of them names two tickets, or they disagree, the PR counts for none of them.
   Its author is checked against your whole confirmed Git-host account (provider, instance and account id) and its
   creation time against the configured workday. The PR adds no minutes of its own: without measured preparation time
   the ticket gets none, and preparation before the PR was opened that day counts. Until such a PR shows up the time is
   *pending* on that ticket ("waiting for authored PR evidence") and the reason says what is needed. When a repository's
   PR read was partial, or its Git host has no confirmed account of yours, the reason names it and how to fix it:
   install the Git host's CLI and confirm your account in `/cg:setup`, or take the repository out of your profile. A
   repository with no Git host configured never holds this up; when none of your repositories has one, no PR can be
   shown, and the time is *held* once a read after the day finds that. Once the day is over and a complete later read of
   the repositories where the ticket has branches or commits (every repository when none is known) still shows none, it
   is *held*. A comparison you ask for on that branch follows rule 2. Development time earned before a same-day move
   to Development Completed stays, unless the strict rule below asks for the PR there too.
4. *Each minute once.* Overlapping sessions split their shared minutes evenly, as before. Only *allocated* minutes
   enter an entry: one entry per ticket, its measured minutes (rounded down to whole minutes), at its first real
   start, less what you already logged in Jira that day (your worklogs only: a colleague's time on the ticket never
   reduces yours; it comes off the ticket's measured minutes first, then off its `time:` lines). Nothing is stretched
   to `hours_per_day`, spread from other time, rounded up to `step_minutes` or booked on `unassigned_time` / a
   placeholder. Your `time:` lines and a leave day's `leave_ticket` stay as you set them; a `time:` line with a start
   takes its window's automatic minutes away, so the same minutes are never in both. When sessions ran in parallel
   in that window, each loses only its own share of it (two sessions side by side over a 30-minute `time:` line lose
   15 minutes each), so the window is never taken away twice. Held and pending work counts in that split too: a
   session that shared time with held work outside the window keeps that share, and loses only its share inside.
   A turn whose only tool calls check out, switch or list branches (`git checkout`, `switch`, `branch --list`,
   `status`, `fetch`) adds no minutes, and an open window with nothing happening is idle as before. Transcript events
   recovered after a restart that the hooks also captured are dropped, so they never add a second turn.
5. *Moments inside a turn.* A turn that runs across a status or assignee change, past the last Jira read, past your
   `active:` pick, or across a checkout after which it went on working is decided in parts, each by the state at that
   moment. What you typed at its start counts once: a later pick or checkout is not undone by it. At one moment a
   checkout comes first, then your prompt, then a pick for every folder, then a pick for this one. Times before `day_starts_at` (a turn after
   midnight, a pick or a `time:` start such as `00:10`) belong to the same work day.

### A status changed late

You start on a ticket, create its branch and commit, and move it to In Development hours later. Its time then counts
from your **first recorded work on it that work day**, not from the move, when one of these shows that you were
developing it:

- **The move.** The ticket went into a development status later the same work day.
- **Your commit or PR.** Both your computer and your profile must place it on that work day. It must fall between
  ticket creation and the first development or completed status. A ticket already past development, in testing for
  example, has to be moved back the same day.

First work is a turn about the ticket or on its branch, a commit, a Bruno run, or your own words naming it. Checking out
its branch, comparing with it or commenting in Jira is not. Time before the ticket was created or assigned to you never
counts.

Until something shows it, the time is *pending* (reason code `not_moved`) and the note says what to do: "ABC-1001 was To
Do: move it to In Development the same day, or commit to it, and this time counts". When a Jira read after the day still
shows neither, it is *held*, and only a `time:` line logs it. A move that Jira shows after the evening message sends one
"Corrected update".

A late move covers work on that ticket and its continuation in the same worktree. Unrelated sessions in other
worktrees keep their own minutes even if this is the only ticket you move. The strict rule still asks for your PR. A counted minute says why it counts: "it was To
Do then and counts from your first work on it that day (09:00): it moved to In Development at 16:00".

### The pull request rule

`jira_worklog.attribution.pr_policy` says which automatic time needs that same-day PR of yours:

| Value | In Development | Development Completed |
|---|---|---|
| `authored_same_workday` (strict; new profiles) | needs your PR | needs your PR |
| `completed_only` (existing profiles until you change it) | no PR needed | needs your PR |

- The ticket is chosen first, by the rules above. Then the pull request rule is applied once. Time that lacks a PR stays
  on its ticket as pending or held; it never moves to another ticket, and another ticket's PR never attracts it.
- With the strict rule the PR must also be in a repository the ticket has work in: the one you worked in, or one with a
  branch or commit of the ticket. A PR with the same key in an unrelated repository doesn't count.
- Your own `time:` lines and leave are your word, not measured time: they need no PR, and they never let the automatic
  time around them in.
- Set it with `setup pr-policy <value>` (`/cg:setup`) or on the dashboard's settings page. Changing it asks for a new
  review of every draft you haven't posted. What is in Jira already stays as it is.
- An existing profile gets `completed_only` written down once by an upgrade step, with a backup. Nothing but you ever
  switches a profile to the strict rule. An unknown value, or a value removed from the configuration after that step,
  blocks automatic time with the reason until you choose.

Why time waits for a PR, by reason code:

| Code | Meaning | Who settles it |
|---|---|---|
| `pr_wait` | no PR of yours for the ticket has been seen that day | your PR, then the next PR read |
| `pr_stale` | a repository's PR read failed or is missing | the next PR read |
| `pr_other_day` | your PR for it was opened on another work day | your PR of that day |
| `pr_author` | a PR of that day isn't by an account confirmed as yours | your own PR |
| `pr_repo` | your PR is in a repository without work of the ticket (strict) | branch tracking, once it sees the ticket's branch there |
| `pr_link` | a PR of that day names two tickets, or you unlinked its branch | you |
| `pr_partial` | a PR read stays incomplete until a setting changes | you |
| `pr_day` | this computer's clock and your profile's time zone put the PR, or the work, on different work days | you: make the two match |
| `pr_missing` | the day is over and a complete read shows none (held) | nothing: it stays out |

A work day runs from `day_starts_at` to `day_starts_at` on the wall clock, so it has 23 or 25 hours when the clock
changes.

Each interval keeps a short reason ("ABC-1001 was active while ABC-1002 was inspected", "waiting for authored PR
evidence") and a reason code. The closing note of the message and the draft table list what was kept out of Jira and
why (local only: the DM to yourself, the preview, the draft; never a Jira comment). Time kept out for the same cause
and ticket is one item: its minutes added up, from its earliest time. Items come in up to three parts:
**Needs you** (choose the active ticket, confirm a ticket you named, work on someone else's ticket, a ticket to move to
In Development, a branch not verified as yours, a partial PR read, a PR that names two tickets, two clocks that
disagree, attribution blocked), each
with what settles it, ready to paste with the day and the worktree where a line does; **Settles by itself** (waiting for
a Jira read, a status history or your PR); and
**Kept out** (held). For example: "Not in the Jira entries (1h 10m): Needs you: 40m from 10:00 (choose the active
ticket: ABC-1001, ABC-1002: add `active: 2026-11-04 10:00 ABC-1001 in C:/work/shop-api` or
`active: 2026-11-04 10:00 ABC-1002 in C:/work/shop-api` with /cg:log). Settles by itself: 30m from 14:05 (waiting for
a Jira read after the last one at 14:00)." When you add an `active:` line, `/cg:log` says how much of that day's time
in that folder was waiting for a pick from its time on (counted as the note counts it), or warns when no work of
that day was recorded there after it (a pick typed in another folder changes nothing). A line without a folder lists
every worktree and session it applies to, and a picked ticket that wasn't yours and In Development then is named.
`build()` returns every interval under `attribution.intervals`, and the dashboard preview carries the same rows. The
20:00 message, the dashboard preview, `/cg:today`, `/cg:worklog` and the MCP `get_day` tool (the recall skill's
retrospective handoff, under "attributed now") show the same entries; tracked time and the daily target stay visible
as estimates beside them.

**Descriptions.** Each entry's comment comes only from that ticket's allocated evidence of that day: its worklog
lines whose window overlaps the allocated minutes, the plain-investigation lines of work inspected for it, session notes
from those windows, and your own Jira comments and status moves that day. Never an older finding of the ticket, a
colleague's status move, or time that was pending, held or on another day. One line is used as it is; a few short
ones are joined; more are condensed by the model into one or two sentences, action first ("Checked…", "Traced…",
"Reproduced…", "Updated…", "Verified…", "Documented…", "Raised a PR…"), in work order. The condense call learns
wording from `jira_worklog.description_examples` and the comments you edited in drafts of the last 30 days (the
synthetic examples in `jiraworklog.EXAMPLES` when there are none), as wording only. A condensed line that claims a fix,
change, test, deployment, PR or QA result the entry's evidence doesn't show is rejected (`unsupported_claims`; a status
move supports only where the ticket went). An entry with nothing to describe it shows **Add a description** and needs
a comment (`/cg:worklog edit <day> <KEY> --comment "…"`) before it can be posted; the placeholder is never sent to
Jira. A comment you edit stays through rebuilds; when the measured content changes the hash changes, so you review it
again.

**Cost.** A build, or a whole range, reads the Jira record, the PR ledgers and branch tracking's records once
(`JiraWorklog.snapshot`), so a hundred Development Completed intervals don't read the ledgers a hundred times and every day
of a range is decided on the same evidence. Previews and rebuilds make no Jira, Git-host or model call.

`/cg:worklog` also keeps what it read from a day's raw events (the measured turns and the checkouts, no prompt text) in
`.worklog/cache/worklog-days/`, and uses it while that day's events, your settings and the version are the same, compared
by content. Everything decided from it (tickets, pull requests, picks, descriptions, what is in Jira) is worked out again
each time, and a post doesn't use it at all. A damaged entry is ignored. You can delete the folder at any time: the next
`/cg:worklog` only takes a little longer. Details: [A11](changes/A11.md).

`scripts/bench_worklog.py` measures the draft path on a synthetic 14-day home, with either pull request rule, and compares two
checkouts with `--against`.

## Posting reviewed worklogs to Jira

Chitragupta can add a worklog to a Jira issue. Posting is off by default and requires a connected
`mcp-atlassian` Jira server with permission to log work. Choose a mode in Claude Code.

| Command | What it enables |
| --- | --- |
| `/cg:setup jira-worklog-post dashboard` | Single-entry confirmation in Worklog and the typed command |
| `/cg:setup jira-worklog-post on` | The typed command alone, including on installations that already enabled it |
| `/cg:setup jira-worklog-post off` | Local review and editing only |

### Review one entry in the dashboard

1. Open **Worklog → Day**, choose the date and select **Review for Jira**. Pick a ticket. Check the
   assignment and replace any estimated time with the time you actually spent. Enter a local start
   and a duration such as `45m` or `1h 30m` (1 minute to 16 hours).
2. Edit **Work description** by hand or choose **Rephrase with Claude**. This sends just the selected
   wording to Claude and counts against the daily model budget. Compare it with the original and choose
   **Use suggestion** or **Keep mine**. You can still edit the result. Use plain sentences, up to 40
   words per line and 1,000 characters in total. Remove secrets, file names and other ticket IDs.
3. Choose **Save and review**. Check the ticket, date, UTC offset, start, duration and description.
   **Back to edit** lets you make changes. Closing the review leaves the saved draft on this machine.
   With posting disabled, choose **Save draft**. Both paths share the local draft with `/cg:worklog`.
   The activity timeline, clipboard message and evening Slack delivery stay unchanged.
4. Choose **Post to Jira** to add just this entry. Chitragupta first checks Jira for an existing match.
   Return to **Review for Jira** to see the worklog ID, or choose **Next entry** to review another ticket.
   Make any corrections to an already posted worklog in Jira itself.

If the five-minute confirmation expires or the draft changes, reload the entries and review again.
If the result is uncertain, check the issue in Jira. **Review again** keeps the original values so
the next duplicate check can find a worklog that Jira received. No background task submits or retries entries.

### Review a draft with the typed command

1. **Review the draft.** `/cg:worklog` (today), `/cg:worklog 2026-12-01`, or `/cg:worklog --from 2026-12-01 --to
   2026-12-05` (at most 14 days). The draft comes from the day's worklog: the composed evening message, else the same
   preview `/cg:today` shows (no Jira or model call). With [Jira-aware attribution](#jira-aware-attribution) on it is
   always built from a fresh preview, and a saved draft is brought in line with the rules each time it is shown or
   posted: your edits stay, an entry already posted stays exactly as it was, entries the rules no longer allow leave,
   and when the postable entries change so does the hash. With attribution off a saved draft is brought in line the
   same way when it may be behind the worklog: it was built from the preview, it is today's, or the evening message
   was composed after it. The time kept out of Jira is listed under the entries. It has one entry per ticket (its time
   added up; its earliest start in the work day, so a turn after midnight counts as later than one the evening
   before, and a `time:` line without a start never sets it; the description lines as the comment) and is saved in
   `data/jira/worklog-drafts/<day>.json`. Lines with paths, SQL, identifiers or other tickets, and lines in which the
   privacy pass masked a value (a long number, a token), are never a comment; with attribution on, an entry with time
   that none of its own lines can describe (such a line, or measured time merged with a described `time:` line) needs
   a description from you. Each entry and the draft carry a short hash, and the output ends with the exact command to
   type, for example `/cg:worklog-post 2026-12-01 3fa9c1d2e4b5`.
2. **Edit if needed.** `/cg:worklog edit 2026-12-01 ABC-1001 --time "1h 30m"`, `--start 10:30`,
   `--comment "Reviewed the fix and wrote the RCA."`, `--drop` (leave the entry out) or `--restore` (undo your drop
   and edits of that entry: it is the measured entry again). `cli worklog draft <day>` builds the draft again from the
   worklog and keeps your edits and drops (the previous one is kept as `<day>.prev.json`). Any change gives a new
   hash, so you review the table again before posting. An entry already in Jira can't be edited or restored; one whose
   outcome is unknown keeps the time and start that were sent (its comment can change), and `--restore` after you
   dropped it brings it back exactly as it was sent. Dropping it leaves out that entry only: later time on the ticket
   still comes as a follow-up entry.
3. **Post.** Type the command yourself: `/cg:worklog-post 2026-12-01 3fa9c1d2e4b5` (or
   `/cg:worklog-post --from 2026-12-01 --to 2026-12-05 <hash>`). Telling Claude "ok, post it" does nothing: the safety
   guard accepts the post only in the turn of the command you typed, with exactly the arguments you typed. It refuses
   when the draft, or what its review counted ([below](#what-the-review-counted)), changed since its hash was shown.

**What a post stands for.** With attribution on, an entry already posted stays exactly as it was sent, and the
ledger also keeps what the rules measured for it then and the minutes of the day it stood for. A post stands for the
larger of what it sent, what the rules measured then and what the latest evening read finds of it in Jira (an
*unknown* outcome counts as sent). So time you took off before posting, by an edit or by rounding, never comes back
later.

**More time after a post.** When the ticket's measured time grows past what its post stands for (more work that
evening, evidence such as your PR showing up after the post, or a pick that gives it earlier minutes), the rest
becomes a follow-up entry, `ABC-1001#2` (then `#3`, …). Its time is the ticket's measured time and its `time:` lines
(before your Jira time is taken off), less what its posts stand for and less your other worklogs on it that day. It
starts at the ticket's first minute not already in Jira, before or after the posted entry, else right after the
posted entry. Its comment is the ticket's lines the posted entries don't already have, else it needs a description.
Less than 5 minutes is left out. A follow-up entry is reviewed, hashed, edited (`/cg:worklog edit 2026-12-01
ABC-1001#2 …`) and posted like any other, through the same typed command; it never changes the posted one. The draft
file keeps follow-up entries in `follow_ups`, apart from the first entries, so an older version of Chitragupta never
reads `ABC-1001#2` as the whole ticket. If you added a `time:` line for such time because an earlier version told you
to, it now counts twice (your line and the measured time): remove the line with `untime:`, or edit or drop the
follow-up entry. With attribution off a draft has one entry per ticket a day, so the draft says how much more the
ticket has than its posted entry, for you to add in Jira yourself.

**Less time after a post.** When the rules now give a posted ticket less than the rules' time its post holds in Jira
(they decided the day again, for example after a later commit, pick or status read), those minutes are not offered
again on another ticket. They are held back from the entries that hold the posted minutes now, earliest first, and
each parallel ticket takes only its measured share. For example, when a posted hour moves to two tickets that
shared that hour equally, the draft holds back 30 minutes on each. A timed manual entry takes precedence over
automatic work in its window, even if Jira already covers the manual entry. The draft explains the adjustment, for example: "ABC-1001: 2h is in Jira, but the rules now give it 1h; that time is not offered
again on another ticket (held back: 1h of ABC-1002). If it belongs to another ticket, change the worklog in Jira
yourself." Other entries keep their time. Minutes that went to no ticket (held or pending now, or removed with
`untime:`) hold nothing back: the draft only says how much, and you change or delete the worklog in Jira yourself if
it isn't that ticket's work. Minutes that went to another posted ticket move on from there the same way, so they
never reach Jira twice. Your own other worklogs on the ticket that day, and changes you made to the posted worklog in
Jira (lowered, moved or deleted), count once an evening read after the post shows them. Time you added by an edit
before posting holds nothing back, except minutes that were pending or held then and are another ticket's now. A post
from before this version, and a `time:` line without a start, have no minutes of the day to follow: their surplus
comes off the postable entries largest first, as before. An entry cut this way starts at its first minute outside the
posted entries and the minutes they stood for, else right after the posted entry it falls in (unless you set its
start). Your own time edits are cut too; the edit is kept as you gave it and counts again once that time is no longer
in Jira, and `worklog edit` shows the draft as the post will see it.

### What the review counted

Besides its entries, the hash you type covers what the review stood on: its **scope** (the Jira server, your confirmed
Jira accounts, your projects and included tickets, the worklog statuses, the work-day boundary and time zone, the
attribution mode and the version of the rules) and, for each ticket in the draft, **the worklogs of yours in Jira that
day** that Chitragupta did not add itself. The draft keeps both under `basis` (the scope as digests only). The entries'
own hashes, and so the receipts in the ledger, are what they were.

**Amount.** Your own worklogs on a ticket that day come off its measured time first, then off its `time:` lines, summed
in seconds and rounded up once. A colleague's never count.

**Start.** What is left starts at the ticket's first uncovered minute that has room for it: with an hour measured at
10:00 and 30 minutes of yours at 10:00 in Jira, the draft offers 30 minutes at 10:30. Pieces of work less than
`idle_minutes` apart are one block. When the rest lies in separate pieces around your worklogs, the entry is marked **set
its start first** and is not posted until you say when it was (`/cg:worklog edit <day> <KEY> --start HH:MM`, with
`--time` for less). When your worklogs lie outside the ticket's measured time, an entry whose time is scattered over the
day keeps its earliest start, as entries always have. A start you set yourself stays; the draft says when it runs into a
worklog of yours.

**At the post.** Everything is read again under the agent lock, your approval included, and once more right before each
add:

- The scope changed (a project removed, another account, another Jira server): nothing is added, for any entry. Tickets
  outside your projects also leave the draft, unless you included them in your profile.
- Jira holds a worklog of yours that the review did not count, or one it counted is gone: that ticket's entries of that
  day are not sent. The other tickets are.
- A worklog that day has an author Chitragupta can't compare with your account (some Jira servers send only a display
  name): the entry waits too, unless the evening read knows whose worklog it is.
- An entry changed in another window meanwhile is not sent.

A complete read is kept in `data/jira/_preflight/<day>.json` (your worklogs of that day only, and those without a
comparable author, never a name). Until a newer evening read replaces it, the next `/cg:worklog` builds on it: the draft
shows the remainder, says what is in Jira already, and gives a new hash to approve. With attribution off the ticket assignment is
an estimate. A newer preflight worklog on that ticket requires you to check the time or start before posting. A draft saved by an earlier version has no `basis`: show it once more before posting.

Jira has no "add only if absent". A worklog someone adds in the seconds between the last read and the add is not seen,
and both stay: the next review shows it.

For each entry the post first reads the issue's existing worklogs: an entry already posted by Chitragupta
(`data/jira/worklog-posted.json`, looked up by day, ticket and part, so neither a new comment nor a rebuild posts it
again) or already in Jira with the same start and time is skipped (a colleague's worklog is never your duplicate, and
neither is one the review already took off the ticket's time).
Every other entry is one Jira call that can add exactly that entry and nothing else. Only a read that is both
readable and provably whole lets an entry through, and it decides that issue alone ([When the read is
incomplete](#when-the-read-is-incomplete)). An entry without a comment is not
sent (*needs a description*). When the call may have reached Jira but its answer was lost (a timeout), the entry is
*unknown*, and when Jira answered with an error it is *failed*: either way it stays unresolved for that day, ticket
and part, its time and start can't be changed, and the next post reads the issue's worklogs first and finds it instead
of adding it twice. When nothing was sent (the issue's worklogs couldn't be read, the job was refused before it
started or made no call, or the safety guard stopped the call) the report says *not sent*: nothing reached Jira, the
entry stays as editable as before, and retyping the command tries it again. Two posts at once run one after the other, so an entry is
added once. The report says, per entry, *posted* (with the Jira worklog id), *skipped* (posted before, or already in
Jira), *needs a description*, *set its start*, *unknown*, *not sent* or *failed* and why; retyping the command retries only the entries
not yet in Jira. A typed post counts with the other runs you ask for, apart from `mcp.daily_call_budget`, so it neither
fails because the background budget is used up nor takes the 20:00 reserve. One command posts at most 30 entries:
when a range has more, it is refused before anything is sent, and you post fewer days at a time. It also starts no
entry after 8 minutes: the entries it didn't reach are *not sent*, and typing the command again posts them.
Chitragupta never edits or deletes a Jira worklog: change a posted one in Jira. See
[safety](safety.md#the-one-jira-write) for how the gate works.

### When the read is incomplete

A worklog is added only when Jira's answer for that issue proves the entry is not there yet. The call succeeding is
not that proof: the answer has to be a worklog list, and it has to be all of the issue's worklogs. Each requested
issue starts as unread and only its own answer changes that.

**What counts as a whole list.** Jira can return a plain list or an object with a `worklogs` list, including
an empty list. Any issue key in the answer or its rows must match the requested issue. A page must start at
the first worklog, fit within its capacity and agree with its declared total. A full page needs a matching total
or an explicit final-page flag. A continuation such as `hasMore: true`, a truncation flag or a repeated worklog
ID means the check cannot prove that every record was seen.

Every row needs a start time with a time zone and a positive duration. If several fields describe the duration,
they must agree. Jira shows 8 hours as `1d` and 5 days as `1w`; such a text is accepted beside Jira's own seconds
when both say the same length. If your Jira counts days or weeks differently, a worklog shown that way still holds
the issue. A matching row without an ID still prevents a duplicate and is shown with `?`. An invalid ID
holds the issue and stays out of the report and ledger.

**Why an entry is held.** A malformed or incomplete answer holds the entry. The report gives a short reason
without quoting Jira. No add job starts and no new ledger record is written. A new entry remains editable.
If a previous attempt might have reached Jira, even if the call reported an error, its time and start remain
locked and the report says *unknown*. A previous attempt marked `sent: false` remains eligible for a fresh check.

**One issue does not hold another.** The decision is per issue, and it applies to every day of a range and every part
of a follow-up entry. In a batch where one issue reads completely and another does not, the complete issue's eligible
entries are posted and only the other issue's are held; the command's overall result still reports the held ones, so
*not sent* entries are never counted as a success.

**No pages are followed.** The installed `jira_get_worklog` takes an issue key and nothing else — there is no offset,
limit or cursor to ask with — so a page that is not provably whole is held rather than followed, and no extra Jira
call is ever made to try. Review the issue in Jira and type a fresh `/cg:worklog-post` once the worklogs can be read;
a complete answer then skips an entry that is already there and posts the one that is not.

See [configuration](configuration.md) for evening-worklog settings and [safety](safety.md) for integration limits.

### Confirming a Jira add

A post is confirmed only by the exact pinned add call returning a positive numeric
worklog ID: a nested `worklog.id`, or a direct worklog with matching start and
duration. JSON and single text wrappers are accepted; generic success text,
missing IDs, contradictory fields and error bodies do not confirm a post.
An unknown or conservatively failed sent attempt may already be in Jira. Check
Jira, then type the newly reviewed command again; a complete preflight is required
before any new add. A matching worklog resolves the existing part instead.
Legacy posted records without credible IDs are held for verification rather than
reset. Pending attempts preserve the reviewed entry; a failed final ledger save
does not report success. Never manually delete the ledger or repost blindly.

PR coverage retains separate reads for distinct checkout locations. A shared
folder alias includes all matching reads, while an exact canonical repository ID
or checkout path selects its own coverage. An unknown remote identity cannot
verify a PR; a partial read cannot establish absence. The positive authored-PR
rule and configured workday boundary are unchanged.

## Understand the day's total

Open Worklog → Day → **How was my time calculated?**. Expand a block to inspect its time and source.
Session windows include reading allowances. Overlap is counted once and gaps have already been excluded.
The Week and Month totals include manual adjustments. Timed entries take priority inside their windows,
while untimed entries add their full duration. A conflicting ticket stays unassigned for the shared window.
Overlapping manual lines on one ticket become one draft entry with both descriptions, and the shared minutes count once.
Overlapping lines on different tickets are held from the Jira draft until corrected. Review the original entries, then
use `/cg:log untime: 2026-11-04 10:45 30m ABC-1002` to remove an incorrect entry and add its replacement
with `/cg:log time:`. A missing timeline leaves the historical amounts in place and marks overlap as unknown.
Activity recorded since the last background run is included when a day has a timed entry, so its total can be a few minutes
ahead of the recorded time.
See [time and assignment changes](time-and-sync.md) for examples and limits.
