# Using the Horizon dashboard

![Today with a sample pull request in Horizon](images/dashboard-today.png)

[See the phone layout in light mode](images/dashboard-mobile.png)

## Start with Today

Today starts with one next step. Use the main button to open the relevant ticket, pull request or setup page. Select **Details** for the full instructions and why the step came first. If a source is out of date, the warning stays visible.

Before you start, **Up next** shows up to two follow-ups. When the tracker records time, the scene changes. In the hour before your configured worklog send time, or once the day is closed, **Review worklog** helps you check your time. Source issues, stale reviews and delivery checks still take priority. **Worked on today** lists up to three tickets by recorded time. A session on a ticket does not mark it complete.

Today refreshes automatically when the background tracker saves changes. A confirmed merge clears the warning even while the delivery button has focus. A failed fetch, missing remote target or check older than three hours prompts verification. Local checks normally run every five minutes. Remote changes appear after a successful fetch, normally scheduled every 30 minutes. Run `/cg:check ABC-1001` with your ticket key to check sooner. If fetching is disabled, fetch the target in your checkout first. If Today cannot read an update, **Retry** reloads the saved view.

Open a preview when you need it. Only one opens at a time. Select it again or press **Escape** inside the preview to close it.

- **Active tickets** shows the unfinished tickets assigned to the account signed in through your Jira connection, as Jira gave them at the last check. The background sync checks every three hours by default. Opening, reloading or leaving the panel open never asks Jira and costs nothing. See [When Active tickets is checked](#when-active-tickets-is-checked).
- **Worklog** compares tracked time with your draft or saved Jira entries. The longer bar marks the larger total. Choose a date to review a recent worklog. The highlighted date opens the live view.
- **More actions** shows additional steps and delivery alerts. **View progress and sources** opens the activity breakdown.

Press **c** on Today to copy the current Jira message even with the preview closed. Copying leaves Jira unchanged. Press **p** to open the previous day's worklog.

**More → Task inbox** (press **g** then **b**) shows open requests from calls and messages across all days. Choose **Call** or **Message**, type a title and press **Enter**. [See the inbox](images/dashboard-work-inbox.png) or [learn how to edit and finish a task](worklog-planning.md#unassigned-work). Worklog shows the tasks for its selected day.

### When Active tickets is checked

Choose **Refresh Jira** for an earlier check on the next eligible background run. A recent result is reused for five minutes. Further clicks share one queued request. The list stays visible under the same account and project settings. [Scheduling](scheduling.md#refresh-assigned-tickets) explains the retry delays and the 15 to 1440 minute setting.

The scheduled check runs every three hours by default, when the daily budget allows. Each search uses one MCP job. Your worklog goes first. It keeps three jobs for the evening and, with Jira-aware attribution on, a share for ticket status checks during the day. With the default budget of ten, that share starts at three. The first line of the panel says when Jira was checked and when it can be checked next.

Automatic ticket cards, release checks, pull request lookups and database jobs leave room for the first Active tickets search of the workday and one follow-up. After the first search they leave room for the next one if it falls before the budget resets. Worklog reads and tickets you ask to add to your planner still take priority over that follow-up.

| The panel says | Meaning |
|---|---|
| *Checked 09:00. Next check after 12:00.* | The list is up to date |
| *Partial results* | Jira did not return or confirm every ticket. A ticket the last check left out stays, marked with when it was last seen |
| *The next check is due* | It runs with the next background sync. The list stays until then |
| *The last check failed* | The list is the one from the time shown. Retries normally wait 5, 15 and then 60 minutes. Authentication failures and rate limits can require a longer wait. After you reconnect Jira, **Refresh Jira** checks again without that wait |
| *All reserved for your worklog* or *daily limit … reached* | The list shows the last successful search. The budget resets at the start of your next workday. For an earlier check, choose **Review daily MCP job budget** and increase **Daily MCP job budget** in **Models & budget**. This also allows more background jobs on future days |
| *Cannot cover a ticket check* | The daily limit is too small even at the start of a new workday. Set it above the three evening jobs to allow a check |
| *The Jira connection failed* | The background sync leaves the server alone for up to two hours |
| *Jira has not been checked yet* | First use, or your Jira account, connection or projects changed. A list made under other settings is never shown |

If the computer was asleep or recording was paused, one check runs afterwards. The account must be confirmed in [Profile](dashboard.md), and preview buttons and Jira ticket cards must be on in Settings. A ticket disappears when a check no longer finds it, or at once when newer Jira data on this computer says it is finished or someone else's.

This list never adds worklog time and is not used as evidence for a worklog or a pull request.

### Add a ticket to your planner

A ticket you have not worked on yet has an **Add to planner** button after a successful check. The next background sync reads that ticket once more. It is added only if Jira still assigns it to you and it is unfinished. Then the row opens its **Plan & verify** tab and the Daily Planner lists it as new. No plan is made, no time is booked and nothing is written to Jira. If the ticket could not be confirmed, the row says why and you can try again. A request that could not be answered within a day lapses.

## Find a ticket

[See the ticket list on a phone](images/dashboard-tickets-phone.png)

[See the page controls](images/dashboard-ticket-pages.png). **Previous** and **Next** move through 50 tickets at a time. Search, sorting and filters cover all tickets in your scope and return you to the first page. Use **Back** after opening a ticket to return to the same page and row. **Quick find** (Ctrl+K) can jump to a ticket on any page.

Search by ticket key, title or summary. Open **Filters** to narrow the list by ownership, task stage, last activity, status, repository or delivery alerts. Closing the controls keeps your selections. **Clear filters** resets them.

Each row shows the ticket's checkpoint and the same next step as the planner. Select that step to open the relevant part of the task. After you record a copy, **Check last handoff** takes you back to the handoff without copying it again. On a phone these stack under the ticket title. Select **Why?** to see the reason for a recommendation. On desktop, **Extra columns** shows time, Jira status, repositories, findings, requests and a sortable ticket key. **Ticket map** opens the connections between tickets.

Open a ticket to see its goal, checkpoint, blockers and next action. Open **Ticket brief** for the supporting explanation. **Ticket details and release** shows the branch, date range, tracked time and release. Use **Switch ticket** or press **j** or **k** to open the list without leaving the ticket.

In **Search**, the first eight matches appear together. Narrow the list by result type or select **Show more** to keep reading. When you open a result and go back, the expanded list and keyboard focus return with you.

## Continue work

[See the Companion planner](images/dashboard-companion.png)

**Companion** opens with a suggestion and the Daily Planner. Use **Task details** for plan context and repository attempts. When a task is open, **Change task** brings back the planner. **Updates** shows the alerts behind the count in the header.

**Releases** summarizes checks for the month. **Upcoming** lists tickets awaiting review. **Ready** means the recorded checks passed. Use **Review evidence** to inspect delivery by repository, search for a commit, filter assignments or open the checklist. A reminder link takes you straight to its ticket.

## Review time

Use **Day**, **Week** or **Month** in **Worklog** to change periods. Open the date next to the heading to move to a different period.

- [Day](images/dashboard-worklog.png) compares recorded time, the Jira draft or saved entries, and unassigned minutes. **Why the totals differ** explains discrepancies when the reasons are available. **Compare activity and entries** opens the timeline.
- [Week](images/dashboard-worklog-week.png) compares each day and breaks down hours by ticket. Choose a day to open its entries. Expand the breakdown to see a ticket across days.
- [Month](images/dashboard-worklog-month.png) previews the selected date beside the calendar. Hover over a date or focus it with the keyboard to see each ticket and any unassigned time. Open the day for its entries or choose **View week**. A question mark indicates missing time and a plus sign indicates a partial day. Below the calendar you can review flagged days, mark days off and see period totals.

**Download CSV** exports the selected week or month.

In **Day**, select **Review for Jira** to [edit a ticket's description and time](images/dashboard-jira-worklog.png).
You can compare a rewrite with the original and save the local draft. To submit, first
[enable dashboard posting](worklog-planning.md#posting-reviewed-worklogs-to-jira), then choose **Save and review**
and **Post to Jira** for the ticket you checked. [See the phone layout](images/dashboard-jira-worklog-mobile.png).

**My progress** starts with the day's numbers. Expand an item for active tickets, milestones or source coverage. **History** shows your recorded ticket hours, distinct active days and dated completions. Select a month to open its worklog or a recently completed ticket to revisit the work. Unassigned time stays in Worklog. The weekly summary follows the totals. Open **Personal records** to compare days.

[See a sample History page](images/dashboard-history.png)

## Explore evidence

Open [Engineering insights](dashboard.md#engineering-insights) to find bugs, changed files and investigations that recur across your tickets. Choose a date range and a section. The first recurring bug opens with its evidence. Expand other patterns to see matching tickets. If only folders recur, the page selects **Folders** automatically.

Choose a requirement in **Evidence graph** to see its trace. **What changed** loads the journal. A shared requirement link opens its trace directly. **Ticket map** has a key for stage symbols and connections. **Knowledge** includes a searchable index, expandable request fields and integration notes. **Knowledge → Database** searches recorded tables, shows saved SQL and code references, and opens saved flows and investigations. Press **g** then **b** to go there directly.

## Manage the workspace

**Profile** opens on **Identity**. Edit your [developer details](progress.md#personalize-claude-code) and preview the summary for Claude Code. **Scope** controls which work counts, **Preferences** sets your workweek and progress options, and **Tracking** shows when each source was last read. Switching sections keeps your drafts. Review changes before saving.

In **Settings**, pick a section and then a topic. **All settings** remains available for a complete view.

**Setup** shows what you can do now: one next step, your saved ticket and any repair. The full checks run when you open them ([Your first task](first-task.md)). **Health** shows current problems with links to repairs. Open **All components and diagnostics** for detailed checks. The empty **Team notes** page links to sharing settings.

## Move between pages

**More** groups pages under Work, Explore and Account. **Pages** contains every destination on smaller screens. Use **Quick find** with Ctrl+K or Command+K to jump to a page, ticket or action. You can type a ticket key and press Enter at once: it waits for the ticket and opens Search if none matches. Press **?** for all keyboard shortcuts.

The dashboard starts in Dusk unless you have a saved preference. Switch between dark, light and system colors from the top bar. Use **Settings → Appearance** to change density, reduce motion or turn off landscapes. These preferences stay in this browser.

On a slow refresh, two small lights move across the forest. After eight seconds, **Stop** cancels the pending Today request. **Retry** reads the latest saved activity. Neither button stops recording or sends a worklog.
