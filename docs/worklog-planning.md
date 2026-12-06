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

## Posting reviewed worklogs to Jira

Chitragupta's one Jira write: it adds the worklog entries you reviewed, only when you type the post command yourself.
It is off until you turn it on in `/cg:setup` (`setup jira-worklog-post on`, which sets `mcp.jira.worklog_post`), and
it needs the Jira MCP (`mcp.jira.enabled`).

1. **Review the draft.** `/cg:worklog` (today), `/cg:worklog 2026-12-01`, or `/cg:worklog --from 2026-12-01 --to
   2026-12-05` (at most 14 days). The draft comes from the day's worklog: the composed evening message, else the same
   preview `/cg:today` shows (no Jira or model call). It has one entry per ticket (its time added up, the earliest start,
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
(`data/jira/worklog-posted.json`) or already in Jira with the same start and time is skipped. Every other entry is
one Jira call that can add exactly that entry and nothing else. The report says, per entry, *posted* (with the Jira
worklog id), *skipped* (posted before, or already in Jira) or *failed* and why; retyping the command retries only the
entries not yet in Jira. Each call counts against `mcp.daily_call_budget`. Chitragupta never edits or deletes a Jira
worklog: change a posted one in Jira. See [safety](safety.md#the-one-jira-write) for how the gate works.

See [configuration](configuration.md) for evening-worklog settings and [safety](safety.md) for integration limits.
