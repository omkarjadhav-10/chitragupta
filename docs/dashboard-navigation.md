# Using the Horizon dashboard

![Today with a sample release decision in Dusk](images/dashboard-today.png)

[See the phone layout in light mode](images/dashboard-mobile.png)

## Start with Today

Today starts with one next step. Use the main button to open the relevant ticket, pull request or setup page. Select **Details** for the full instructions and why the step came first. If a source is out of date, the warning stays visible.

Today refreshes automatically when the background tracker saves changes. A confirmed merge clears the warning even while the delivery button has focus. A failed fetch, missing remote target or check older than three hours prompts verification. Local checks normally run every five minutes. Remote changes appear after a successful fetch, normally scheduled every 30 minutes. Run `/cg:check ABC-1001` with your ticket key to check sooner. If fetching is disabled, fetch the target in your checkout first. If Today cannot read an update, **Retry** reloads the saved view.

Open a preview when you need it. Only one opens at a time. Select it again or press **Escape** inside the preview to close it.

- **Active tickets** checks Jira each time you open it. It shows unfinished tickets assigned to the account signed in through your Jira connection, with their current Jira statuses. The account must be confirmed in Profile and the tickets must be in your selected projects. If a background sync is running, the panel waits up to five minutes and checks Jira automatically when the agent becomes free. Closing the panel cancels a pending retry. Waiting uses no Jira calls. Each search uses one call from the daily MCP budget. The panel hides results after five minutes, when newer Jira evidence conflicts, or when a check fails. Use **Refresh Jira** to check again while the panel is open. Expand the first five rows to see more. Partial results are marked when the first 50 issues do not cover the list or ownership or status could not be verified. **Browse tickets** opens the wider local history. [See the preview](images/dashboard-active-tickets.png).
- **Worklog** compares tracked time with your draft or saved Jira entries. The longer bar marks the larger total. Choose a date to review a recent worklog. The highlighted date opens the live view.
- **Other actions** shows additional steps and delivery alerts. **View progress and sources** opens the activity breakdown.

Press **c** on Today to copy the current Jira message even with the preview closed. Copying leaves Jira unchanged. Press **p** to open the previous day's worklog.

## Find a ticket

[See the ticket list on a phone](images/dashboard-tickets-phone.png)

Search by ticket key, title or summary. Open **Filters** to narrow the list by ownership, task stage, last activity, status, repository or delivery alerts. Closing the controls keeps your selections. **Clear filters** resets them.

Each row includes the ticket's checkpoint and next action. On a phone these stack under the ticket title. Select **Why?** to see the reason for a recommendation. On desktop, **Extra columns** shows time, Jira status, repositories, findings, requests and a sortable ticket key. **Ticket map** opens the connections between tickets.

Open a ticket to see its goal, checkpoint, blockers and next action. Open **Ticket brief** for the supporting explanation. **Ticket details and release** shows the branch, date range, tracked time and release. Use **Switch ticket** or press **j** or **k** to open the list without leaving the ticket.

In **Search**, the first eight matches appear together. Narrow the list by result type or select **Show more** to keep reading. When you open a result and go back, the expanded list and keyboard focus return with you.

## Continue work

[See the Companion planner](images/dashboard-companion.png)

**Companion** opens with a suggestion and the Daily Planner. Use **Task details** for plan context and repository attempts. When a task is open, **Change task** brings back the planner. **Updates** shows the alerts behind the count in the header.

**Releases** keeps overdue tickets, unresolved dates and pending stages visible. Expand a ticket for the command and evidence behind its next step.

## Review time

[See a sample worklog with a time discrepancy](images/dashboard-worklog.png)

In **Worklog**, use **Day**, **Week** or **Month** to change the period. The day view shows a progress dial when a target applies. The time beside it includes any hours over the target. If the totals disagree, **Why the totals differ** explains the calculation when the underlying reasons are available. **Compare activity and entries** opens the detailed timeline. The weekly ticket breakdown includes its CSV download. The month previews the most recent three days that need review and offers the full list.

**My progress** starts with the day's numbers. Expand an item for active tickets, milestones or source coverage. **History** opens with weekly wins. Open **Personal records** to compare days.

## Explore evidence

Choose a requirement in **Evidence graph** to see its trace. **What changed** loads the journal. A shared requirement link opens its trace directly. **Ticket map** has a key for stage symbols and connections. **Knowledge** includes a searchable index, expandable request fields and integration notes. **Database investigation** keeps scope and coverage visible while you choose a starting point or a saved flow.

## Manage the workspace

**Profile** separates Identity, Scope and Preferences. You can switch sections without losing your drafts. Review the effect of changes before saving. In **Settings**, pick a section and then a topic. **All settings** remains available for a complete view.

**Setup** lists the checks that need attention first. Expand a check to see its fix. **Health** shows current problems with links to repairs. Open **All components and diagnostics** for detailed checks. The empty **Team notes** page links to sharing settings.

## Move between pages

**More** groups pages under Work, Explore and Account. **Pages** contains every destination on smaller screens. Use **Quick find** with Ctrl+K or Command+K to jump to a page, ticket or action. Press **?** for all keyboard shortcuts.

The dashboard starts in Dusk unless you have a saved preference. Switch between dark, light and system colors from the top bar. Density and motion controls are in **Settings → Appearance**.
