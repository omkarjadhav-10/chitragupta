# Linking a session to a handoff

A handoff in the [Companion](companion.md) is a text you copy into your own Claude Code session. Chitragupta doesn't
send it and doesn't see you paste it. What it can see is the work it captured afterwards. This page says when a
captured session may be linked to a handoff, and what to do when it can't.

## The rule

- **You link it.** Nothing starts because work was seen. A session that fits is offered; the task starts when you
  choose **Associate session**.
- **The work must be on that ticket, in that worktree, after the approval.** A session that was busy after the approval,
  but on another ticket, doesn't count, also when it worked on this ticket before.
- **It must come from a turn you started after the approval.** A turn that was already running can't be the copy.
- **Missing evidence proves nothing.** It doesn't show that work started, and it doesn't show that it didn't. Nothing is
  copied or sent again because a session wasn't found.
- Linking says work started. It never says that work is finished.

How a turn counts as work on a ticket:

| What was captured | Counts |
|---|---|
| The pasted copy itself (it carries the attempt's ID) | yes, also after the approval ran out, and on a branch named after another ticket |
| You named the ticket, or pasted its Jira title | yes |
| The session's branch names the ticket | yes |
| A short reply within 30 minutes of a turn about the ticket | yes |
| The ticket was only named to compare or look something up | no: *ambiguous* |
| The ticket was only carried over from a much earlier turn | no: *ambiguous* |
| A `/cg:` command, a session's start or end, a background result | no, it isn't work |
| A folder where only times are captured, or no repository | no |

The worktree is the folder itself. Another clone with the same branch, and a linked worktree of the same repository, are
other places. When a turn asked in one worktree runs a command in another, it still belongs to the first.

## What each answer means

| Answer | Reason (`code`) | What to do |
|---|---|---|
| Matched | `matched` | Associate the session. |
| Waiting | `no_session`, `no_activity`, `before_approval`, `running_turn`, `other_ticket`, `session_unknown` | Wait for the next background run (every five minutes), or choose the session that ran the copy. |
| Waiting | `capture_behind`, `events_waiting` | Events were captured but not read yet. Wait for the next run. |
| Waiting | `session_closed` | The session ended without that work. Choose another one, or record the outcome. |
| Ambiguous | `no_ticket_named`, `compared`, `carried` | Name the ticket in the session (or work on its branch), then try again after the next run. |
| Wrong scope | `other_worktree`, `other_profile` | Choose the session that worked in this worktree under this profile. |
| Stale | `task_changed`, `not_prepared` | Reload the task. |
| Stale | `handoff_closed`, `no_handoff` | The handoff is over, or there is none. Review and approve again to prepare one. |
| Stale | `profile_changed`, `expired_unsubmitted` | Record what happened to the handoff first (below). |
| Stale | `other_attempt` | That turn ran the copy of another approval. |
| Owner conflict | `worktree_owned` | Pause or cancel the other task that holds the worktree. Its session keeps running. |
| Uncertain | `dispatch_unknown`, `no_ticket_time`, `coverage_lost`, `approval_time` | Nothing can settle it by itself: record the outcome, or wait for new work. |
| Uncertain | `same_second`, `time_unknown`, `clock_ahead` | The order can't be told. The next turn on the ticket settles it. |
| Uncertain | `index_missing` | The background run hasn't read the captured events yet. Wait for it. |

A refusal changes nothing: the task keeps its stage, revision and owner.

## When the approval has run out

An approval lasts five minutes, and that only limits **copying**. Work you started from a copy can still be linked later:

- A turn that began while the approval was valid, or any later one when you recorded the copy (**Record as copied**) or its
  outcome is **Not sure**, or when the pasted copy itself was captured.
- If the approval had run out before the work began and no copy was recorded, it counts as a proposal nobody submitted.
  When you did submit it, record **Not sure** and associate the session then. When you didn't, record **Not submitted**
  and approve again.

Linking never makes the old text copyable again and never approves anything.

## After an interruption

- **The dashboard or the pane was closed**: nothing changed. Open the task again.
- **The background run stopped, or the computer restarted**: the next run goes on where the last one stopped. Nothing is
  counted twice.
- **It isn't known whether a handoff was submitted**: the attempt stays *unknown* until you associate its session or record
  what happened. No new handoff can be prepared before that.
- **Sessions from before the update**: the first runs read the captured events that are still kept (30 days by default) and
  fill in what each session worked on. For an older session only the ticket's citation is left, without a time. It is
  shown as *uncertain* and can't start a task; wait for new work, or record the outcome and approve again.

## What is kept

The background run writes `.worklog/cache/session-work.jsonl` from the events the hooks captured: for each turn the raw
line it began on, its times, the ticket and how it was named, the worktree, and the ID of a pasted copy. No prompt,
answer or note. It is never pushed.

- At most 40 turns per session, ticket and worktree and 6,000 in all, the newest ones, and never older than the captured
  events. When something was dropped, an answer that would need it says so instead of "no".
- It is derived. If you delete it, the next runs build it again from the captured events; until then every session is
  *uncertain*.

For code that builds on this: [the change note](changes/A16.md).
