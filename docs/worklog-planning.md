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

Chitragupta keeps Jira read-only. The approved table is a manual handoff marked **Prepared; not submitted**,
not an automatic Jira upload. Approval alone does not resend Slack. Local corrections use the existing
`/cg:log` directive grammar; copying the whole plan into extra-time lines can double-count automatic time.

See [configuration](configuration.md) for evening-worklog settings and [safety](safety.md) for integration limits.
