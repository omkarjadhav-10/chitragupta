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

The recall skill keeps Jira read-only. The approved table is a manual handoff marked **Prepared; not submitted**,
not an automatic Jira upload; to have Chitragupta add the entries, review them with `/cg:worklog` and type
`/cg:worklog-post` yourself (below). Approval alone does not resend Slack. Local corrections use the existing
`/cg:log` directive grammar; copying the whole plan into extra-time lines can double-count automatic time.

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
- **blocked**: enabled and the Jira MCP on, but no Jira account is confirmed (or no development status is
  configured). The worklog stays measured, every interval is *pending* with that reason, and the draft has no entries
  and says why. It never falls back to the turn's own ticket or a branch name, and never fills the daily target; a
  composed evening message or a saved draft from before can't put that time in a post either.
- **off**: `enabled` is `false`, or the Jira MCP is off. The worklog keeps its earlier behaviour (each turn's own
  ticket, stretched to the day's target), and the `/cg:worklog` draft says its entries are that estimate.

**Evidence.** The background tick runs one read-only job, `jira-worklog-tickets` (`mcpjobs.jira_worklog_tickets`):
one `jira_search` for tickets assigned to your confirmed Jira accounts in `attribution.dev_statuses` or
`attribution.completed_statuses` (names or ids, never a status category such as Done) within your profile's Jira
projects, plus the tickets your work touched; and one `jira_batch_get_changelogs` (status and assignee) for the tickets
already known. It runs when there is work newer than the last read, at most every `attribution.refresh_minutes` and
`attribution.reads_per_day` times a work day, within `mcp.daily_call_budget` and never from the 20:00 reserve. The
record is `data/jira/_worklog/tickets.json` (account ids only). PR authorship comes from the activity step's ledgers
(`data/activity/<repo>.json`): only PRs your confirmed provider account opened, linked to the ticket by their source
branch or title. Hooks stay offline and fast: they record nothing new.

**Rules.**

1. *Eligible tickets* are yours (assignee) and in a configured status **at the time of the work**, from the dated
   status and assignee history. Work after the last Jira read, or on a ticket whose history wasn't read yet, is
   *pending* with a reason and is settled by a later read; repeating a build gives the same result, and a later status
   change does not rewrite earlier minutes.
2. *One active In Development ticket per working context* (a worktree; a session outside a repository is its own).
   It is selected when it is your only In Development ticket, by your pick, by the selection that context had before
   (remembered across checkouts, restarts and up to `attribution.carry_days` work days), or by your **verified**
   working branch: a branch with a commit of yours recorded for that ticket, or the source branch of a PR of yours for
   it. A branch name that merely contains a key is not verified, so with two In Development tickets it selects
   nothing. Otherwise the interval stays *pending* ("choose the active ticket"): pick with `/cg:log`, which adds an
   `active: [YYYY-MM-DD] [HH:MM] <TICKET> in <this worktree>` line (the folder it runs in; a pick written without
   `in` applies to every context of the day). What you write in your own words decides (`common.worklog_intent`, text
   outside pasted content, code and links):
   - *a switch* ("Switch my work to ABC-1003", "Working on ABC-1003 now", "Continue the ABC-1003 cleanup") starts a
     new interval on that ticket;
   - *a reference* ("Compare ABC-1003 with ABC-1001", "Check ABC-1002 to confirm how the validation works for
     ABC-1001", "look at", "how … works", two keys at once) keeps the active ticket;
   - *a ticket named without either* ("Does ABC-1003 have the same bug?") while another is active stays *pending*
     with the smallest way to settle it: "if you switched to ABC-1003, add `active: 10:30 ABC-1003` with /cg:log";
   - a ticket seen on a checkout, in a URL, in pasted text or in code never switches.

   Work with no allocation of its own (a colleague's branch, a release branch, detached HEAD) goes to the active
   ticket. Its comment uses that work's own worklog lines when they are plain investigation ("Checked how the
   validation works on a related branch…": no other ticket key, no fix, change, test, deployment or PR claim), else one
   neutral line saying another branch was inspected, never the other ticket. Sessions in two worktrees are independent;
   a new session in the same worktree starts from that worktree's selection.
3. *Development Completed tickets* get only the time you spent explicitly on them (named in your own words, or a
   continuation of that) on a workday when your own PR for exactly that ticket was opened, to any target branch. A
   colleague's PR, your review, comment or merge, a PR from an earlier day, or a ticket key only in the target branch
   don't count. The PR is linked by its source branch or by a title naming only that ticket, its author is checked
   against your confirmed Git-host account and its creation time against the configured workday. The PR adds no
   minutes of its own: without measured preparation time the ticket gets none. Until such a PR shows up the time is
   *pending* ("waiting for authored PR evidence", plus which repository's read was partial or failed); once the day is
   over and a complete read of every repository's PRs after it still shows none, it is *held*. Merely inspecting that
   branch for your active ticket follows rule 2. Development time earned before a same-day move to Development
   Completed stays.
4. *Each minute once.* Overlapping sessions split their shared minutes evenly, as before. Only *allocated* minutes
   enter an entry: one entry per ticket, its measured minutes (rounded down to whole minutes), at its first real
   start, less what you already logged in Jira that day (your worklogs only: a colleague's time on the ticket never
   reduces yours). Nothing is stretched to `hours_per_day`, spread from other time, rounded up to `step_minutes` or
   booked on `unassigned_time` / a placeholder. Your `time:` lines and a leave day's `leave_ticket` stay as you set
   them; a `time:` line with a start takes its window's automatic minutes away, so the same minutes are never in both.
   A turn whose only tool calls check out, switch or list branches (`git checkout`, `switch`, `branch --list`,
   `status`, `fetch`) adds no minutes, and an open window with nothing happening is idle as before. Transcript events
   recovered after a restart that the hooks also captured are dropped, so they never add a second turn.
5. *Moments inside a turn.* A turn that runs across a status or assignee change, past the last Jira read, or past your
   `active:` pick is decided in parts, each by the state at that moment. Times before `day_starts_at` (a turn after
   midnight, a pick or a `time:` start such as `00:10`) belong to the same work day.

Each interval keeps a short reason ("ABC-1001 was active while ABC-1002 was inspected", "waiting for authored PR
evidence"). The closing note of the message and the draft table list what was kept out of Jira and why (local only:
the DM to yourself, the preview, the draft; never a Jira comment). `build()` returns every interval under
`attribution.intervals`, and the dashboard preview carries the same rows. The 20:00 message, the dashboard preview,
`/cg:today`, `/cg:worklog` and the MCP `get_day` tool (the recall skill's retrospective handoff, under "attributed
now") show the same entries; tracked time and the daily target stay visible as estimates beside them.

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

**Cost.** A build reads the Jira record and the PR ledgers once (`JiraWorklog._attr_inputs`) and reuses them while the
files are unchanged, so a hundred Development Completed intervals don't read the ledgers a hundred times. Previews and
rebuilds make no Jira, Git-host or model call. `scripts/bench_worklog.py` measures the draft path on a synthetic
14-day home (cold, warm, unchanged and one-change runs, with read and call counts), before and after a change.

## Posting reviewed worklogs to Jira

Chitragupta's one Jira write: it adds the worklog entries you reviewed, only when you type the post command yourself.
It is off until you turn it on in `/cg:setup` (`setup jira-worklog-post on`, which sets `mcp.jira.worklog_post`), and
it needs the Jira MCP (`mcp.jira.enabled`).

1. **Review the draft.** `/cg:worklog` (today), `/cg:worklog 2026-12-01`, or `/cg:worklog --from 2026-12-01 --to
   2026-12-05` (at most 14 days). The draft comes from the day's worklog: the composed evening message, else the same
   preview `/cg:today` shows (no Jira or model call). With [Jira-aware attribution](#jira-aware-attribution) on it is
   always built from a fresh preview, and a saved draft is brought in line with the rules each time it is shown or
   posted: your edits stay, an entry already posted stays exactly as it was, entries the rules no longer allow leave,
   and when the postable entries change so does the hash. The time kept out of Jira is listed under the entries. It has one entry per ticket (its time added up, the earliest start,
   the description lines as the comment; lines with paths, SQL, identifiers or other tickets are left out) and is saved
   in `data/jira/worklog-drafts/<day>.json`. Each entry and the draft carry a short hash, and the output ends with the
   exact command to type, for example `/cg:worklog-post 2026-12-01 3fa9c1d2e4b5`.
2. **Edit if needed.** `/cg:worklog edit 2026-12-01 ABC-1001 --time "1h 30m"`, `--start 10:30`,
   `--comment "Reviewed the fix and wrote the RCA."` or `--drop` (leave the ticket out). `cli worklog draft <day>`
   builds the draft again from the worklog (the previous one is kept as `<day>.prev.json`). Any change gives a new
   hash, so you review the table again before posting.
3. **Post.** Type the command yourself: `/cg:worklog-post 2026-12-01 3fa9c1d2e4b5` (or
   `/cg:worklog-post --from 2026-12-01 --to 2026-12-05 <hash>`). Telling Claude "ok, post it" does nothing: the safety
   guard accepts the post only in the turn of the command you typed, with exactly the arguments you typed. It refuses
   when the draft changed since its hash was shown.

For each entry the post first reads the issue's existing worklogs: an entry already posted by Chitragupta
(`data/jira/worklog-posted.json`) or already in Jira with the same start and time is skipped (a colleague's worklog is
never your duplicate). Every other entry is one Jira call that can add exactly that entry and nothing else. An entry
without a comment is not sent (*needs a description*). When the call may have reached Jira but its answer was lost (a
timeout), the entry is *unknown*: it stays unresolved, its time and start can't be changed, and the next post reads the
issue's worklogs first and finds it instead of adding it twice. Two posts at once run one after the other, so an entry
is added once. The report says, per entry, *posted* (with the Jira worklog id), *skipped* (posted before, or already
in Jira), *needs a description*, *unknown* or *failed* and why; retyping the command retries only the entries not yet
in Jira. Each call counts against `mcp.daily_call_budget`. Chitragupta never edits or deletes a Jira
worklog: change a posted one in Jira. See [safety](safety.md#the-one-jira-write) for how the gate works.

See [configuration](configuration.md) for evening-worklog settings and [safety](safety.md) for integration limits.
