# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Changed
- Jira worklog attribution decides from what you wrote and what is verified. A ticket you *switch* to in your own words ("Switch my work to ABC-1003", "Continue the ABC-1003 cleanup") starts a new interval; a *comparison* or reference ("Compare ABC-1003 with ABC-1001", "check how … works for ABC-1001") keeps the active ticket; a ticket merely named while another is active stays pending with the one line that settles it (`active: 10:30 ABC-1003` with `/cg:log`). Links, code and pasted text never switch. A branch selects a ticket only when it is your verified working branch (a commit of yours recorded on it for that ticket, or your PR from it), so with two In Development tickets a branch name alone selects nothing. A turn running across a status or assignee change, the last Jira read or your pick is decided in parts; `active:` picks made with `/cg:log` apply to the worktree it runs in (`active: … <KEY> in <folder>`), and times before `day_starts_at` stay on the same work day. With attribution enabled but no Jira account confirmed, the worklog is *blocked*: everything stays measured and pending with that reason, never the per-turn estimate or a padded day, and a composed evening message or saved draft can't put that time into a post. With attribution off (or no Jira MCP) the `/cg:worklog` draft says its entries are estimates.
- Worklog descriptions come only from the ticket's own evidence of that day: lines overlapping its allocated minutes, plain-investigation lines of work inspected for it, session notes from those windows, and your own Jira comments and status moves; never an older finding, a colleague's status move, or pending/held time. Condensed descriptions are one or two sentences, action first, and learn wording from `jira_worklog.description_examples` and the comments you edited in recent drafts (wording only); a condensed line claiming a fix, change, test, deployment, PR or QA result the evidence doesn't show is discarded. An entry with nothing to describe it shows **Add a description** and is not posted until you give it a comment; the placeholder never reaches Jira.
- The MCP `get_day` tool shows the attributed entries ("attributed now", the same as `/cg:worklog`) and the time kept out of Jira with reasons, beside the message as it was sent; the recall skill's retrospective plan takes tickets and minutes from there.
- My ticket map shows every ticket in your worklog, not only Done ones: each visible ticket record (not a parent kept for context, never an outside ticket), whatever its Jira status (added to a release branch, ready for UAT, in development, to do, or no Jira card), and regardless of your tracking start. Each dot carries its current Jira `status` and a `stage` (*Done*, *Release/UAT*, *In progress*, *Not started*, *Unknown*; `ticketmap.stage_of`, decided by the status name first and Jira's status category for names it doesn't recognise), shown by colour, dot shape and a text marker, with a legend and stage filter chips with counts (**All** by default, kept in the address as `?stage=`). Its `day` says how it was dated (`day_kind`: *completed*, *reached status* from the status history, or *last worked* from your recorded work, with `source` *worklog*), and its `basis` gains *assigned to you now* for a ticket not done and *in your worklog* when no assignment or work of yours is found. The header counts tickets per stage, the API adds `counts` (per stage, basis and day kind, and the cards waiting to be read again), the node detail and the copied brief show status, stage, day and basis, and the map works without a confirmed Jira account (no assignment labels, with a hint). An empty map now means no visible ticket in your worklog. `progress.done_statuses` only labels a ticket Done on the map; progress counts are unchanged. The batched completions job also reads the status history of visible tickets that are not done (when never read, or when a newer card shows another status), after the Done tickets and within the same caps (50 keys a call, two calls a work day, each ticket once a day, at most two history tries, never from the 20:00 reserve). See [My ticket map](docs/dashboard.md#my-ticket-map).
- My ticket map counts a Done ticket you contributed to, not only one assigned to you when it was completed: one you were assigned at any time before completion (recorded ownership or Jira's assignee history), or one with your own work on it (commits by a confirmed email on the ticket or on a ticket branch whose own range was found, time you logged in Jira, or at least `progress.contribution_minutes` of your session time up to the completion day). A ticket only viewed or mentioned stays off. Each dot says why it counts (*assigned to you at Done*, *assigned to you before Done*, *your work*, *included by you*; API field `basis`, with `evidence` for your work), and the empty map's "not yours" count now means no contribution was found. See [My ticket map](docs/dashboard.md#my-ticket-map).
- The batched Jira completions job also calls `jira_batch_get_changelogs` once for the same tickets (fields `assignee,status`). The ticket's `completion` block gains `assignee_history` (account ids only) and `status_history`; the last move into a Done status refines the completion time, and the assignee changes are added to the ticket's ownership history at their times, bound to your confirmed Jira account, so personal progress's owned-at-completion check can use them too. A failed or oversized changelog keeps the search results and says why. Done tickets read before this change are asked for their history once (at most twice after a failure), within the existing daily caps, budget and 20:00 reserve.
- Discovery and polish. An empty Search now offers **Browse** links to Knowledge (tables and links, APIs, integrations, connections), Database investigations (the investigation workspace, the Evidence graph) and Team notes, without a request; **Back** from a result returns to the query with that result focused. <kbd>⌘</kbd> <kbd>K</kbd> is shown on a Mac (Ctrl K and ⌘ K both open the palette everywhere). Settings is grouped into **Identity and scope**, **Connections and capture**, **Worklog delivery**, **Appearance** and **Other settings**, kept in the address (`#/settings?group=`); *Connection status* puts a repair beside each failing connection using only the existing actions (Resume capture, Check again, Repair of the background job) or a link to the page that fixes it, other sections name a current problem with a link there, and Health's problems link to it too. The first view of a page reads each address once (the first live cursor no longer refetches everything, and identical reads already on the way share one request), so Today, Search and Settings make about half the requests they did. Reduced motion (Settings or the system) now stills every animation and transition, the Evidence graph's ticket picker and Setup's long paths fit a 320 px phone, and a browser regression walks all of this at 320, 390, 768 and 1440 px and 200% zoom. Two dashboard threads writing the same file at once (two MCP checks) no longer collide on one temporary file.
- Worklog Day, Week and Month. The heading, date switcher (*Next* unavailable past today) and Day / Week / Month links stay in one place in every view. **Day** lists the entries in aligned columns (start, ticket and description as the widest, duration; start and duration in tabular numerals, stacked above the description on phones), keeps **Copy Jira entries** in view beside them and copies exactly the selected date's worklog (the button, <kbd>c</kbd> and the palette's *Copy tonight's Jira message* now read it the same way). *Tracked time* and *Draft Jira total* are labelled apart; a difference says its size and its recorded reason (or that none is recorded) with **Compare activity and entries**, which opens the Day Line and the new *Recorded adjustments* and stays open on reload. The draft lists what limits it: Jira data older than two hours, no Jira read yet, lines condensed at 20:00, a missing timeline, entries without a start, a failed send with Slack's answer. **Week** answers where the time went: each ticket's time per day and in total with the week's own CSV, and each day opens its entries. **Month** answers which day needs review: one calendar marking past working days **? Missing** or **+ Partial** in words and symbols as well as colour, a *Needs review* list, the month's own CSV, and *Commits and PRs* for the activity calendar that moved here from History; every day opens its entries. History keeps weekly wins and records and links to the month. The per-ticket table across weeks or months is folded and read only when opened. `/api/timesheet` and `/api/timesheet.csv` accept `key=` for one week or month; `/api/calendar` adds ticket `titles`. Every earlier address (`#/day/…`, `#/timesheet`, `#/history?month=`) still works. [Pages](docs/dashboard.md#pages).
- One ticket workspace. A ticket now has three tabs: **Overview** (*Where it stands*: goal, checkpoint, changes since review and next action, a blocking missing release decision first; then the brief, **Your notes** and **Delivery: branches, PRs and release**, the earlier Notes and Branches & PRs tabs), **Plan & verify** (the Companion's task view for the ticket, embedded, with a stage guide in the workflow's verbs, *2 of 3 requirements covered by plan v2*, implementation evidence and verification labelled apart, and **Copy prompt for Claude Code** confirming *Prompt copied*) and **Evidence** (requirements and findings with their named sources, then Requests, DB flow, Queries, Artifacts and Timeline grouped by the question they answer, each loading when opened, and **Open the evidence graph**). The header labels *Jira · status* and *Task · stage* apart, lets you choose between attempts in several repositories, and moves Export, Export to share and Share into a labelled **Actions** menu. Every earlier `?tab=` address opens its new tab with the exact section open; an evidence link adds a history entry so **Back** returns to the claim. The **Tickets** list leads each row with the title and key, then the checkpoint or blocker and the next action from the Daily Planner, adds Ownership and Task stage filters (paused work included), keeps search, sort and scroll on Back, offers **Clear filters** on an empty result and links the release overview when release tracking is on. Companion drafts and forms survive a page reload in the same browser tab, and a version conflict shows the newest version beside your kept text. **Today** can rank a Companion task that needs a decision and opens it at the exact attempt and section. Every `#/companion` route is unchanged. [Pages](docs/dashboard.md#pages), [Companion on the ticket page](docs/companion.md#on-the-ticket-page).
- Dashboard navigation, Today and a new Worklog page. The bar has three destinations, **Today**, **Tickets** and **Worklog**, with **Search** and **Settings** on the right (Settings shows the count of current problems); every other page stays in **More** / **Pages**, the command palette and its <kbd>g</kbd> shortcut (<kbd>g</kbd> <kbd>w</kbd> opens Worklog). **Today** answers what needs you first: the title and date on one line, one tinted next-action panel from the existing ranked next actions (setup, then source recovery, then your PRs and tickets) with the ticket key and title, the reason and one filled button, **Also needs you** (the other next actions and delivery alerts, listed once, three rows, then *View all*), one quiet Worklog row and *Browse tickets*; **Set up tracking** on first use, **Collecting activity** during the first collection, **All caught up** only when every source is current; the source line, the day's numbers, milestone and active tickets fold under *Sources and activity*. Today reads the new bounded `/api/today?view=summary` (totals and the worklog, no lanes, commits or alerts). **Worklog** (`#/worklog`) has Day, Week and Month tabs: Day holds the tracked time, the draft (or sent / failed) entries with the draft Jira total, their copy buttons and **Copy Jira entries**, Refresh from Jira / Preview exactly and the send history (moved from Today), with the Day Line, recorded adjustments and the day's tickets, events and alerts under *Compare activity and entries*; Week and Month are built from the Timesheet. A copy that the clipboard refuses now shows the text beside the button to select. `#/day/YYYY-MM-DD` and `#/timesheet` bookmarks open the matching Worklog view in place. Nothing recorded or stored changed. [Layout](docs/dashboard.md#layout).
- Dashboard loading uses an opening daily ledger with turning pages and appearing record lines, with a still book for reduced-motion preferences.
- Dashboard startup defers database, Companion and graph page code until navigation. Opening prints immediate progress, and the page shows a reduced-motion-aware loading indicator during startup and deferred page loads.

- Quieter dashboard: pages show what needs you and keep the rest one click away. Today shows the source line only when a source needs attention or setup, hides *Your active tickets* when none is yours, folds the day summary, lists three delivery alerts (the rest link to the filtered Tickets page) and puts **Send again** with the send history. A ticket's Overview opens on the brief, with its queries, tables and APIs under one fold. Settings shows one group at a time (**All settings** shows every group) and folds each repository's branch settings; a refused value opens its group. Companion task cards show priority, Jira status and blockers, with the action and stage under *Task details*. History folds the calendar key and each record's coverage. Nothing recorded or stored changed. [Layout](docs/dashboard.md#layout).
- Today prioritizes next actions, active tickets, delivery alerts and the worklog. Activity counts and detailed timelines, ticket time lists and branch events are available on demand.
- Browser Companion task cards keep supporting details expandable. Loaded-task search includes repositories, announces result counts, provides an empty state and supports Clear search and Escape.
- Companion CLI continuation commands retain the planner stage and privacy mode. Resume and changes show every entry on the returned page and provide a working continuation command.
- Terminal Companion search includes repository names, shows loaded-match counts and offers Clear search. Task details expand to show rationale, criteria and blockers.
- `/cg:today` instructions use the configured send time and describe cached worklog previews accurately.
- `/cg:check` rejects an invalid ticket argument before starting a repository check.
- `/cg:trace` checks the current ticket scope before showing saved database flows or QA examples.
- Companion accepts explicitly configured repository symlinks when creating and reopening tasks by comparing resolved repository locations.
- Ticket graphs open the first available requirement trace and show recorded catalog connections for tickets without criteria. The DB map resolves column references to their owning tables.
- Offline ticket exports and selected share sections load their saved evidence before redaction. Focused ticket tabs show recorded counts before loading details. Session recall includes endpoint traces, and Gemini completion reviews preserve the description of each mapped evidence observation.
- Knowledge Connections and ticket DB flow notes now trace an HTTP endpoint through its handler to each cited table operation, with repository, revision, file and line evidence. [Capture and navigation](docs/dashboard.md#knowledge-connections).
- Evidence Graph hardening: full Git object IDs and repository-scoped pins prevent weak or foreign links from counting; file pins without a unique recorded source remain ambiguous. Reads use one committed index generation and only its published history; cursors bind privacy and content. History schema 2 has bounded retention and a backed-up migration, full rebuilds stage and activate atomically, and content signatures detect equal-stat input changes. Main MCP `get_graph` advertises continuation and filters. See [Evidence Graph](docs/evidence-graph.md).
- Worklog recall now prepares retrospective plans with evidence citations, ticket creation and child-ticket checks, existing-worklog reconciliation, calendar-aware scheduling, and daily/ticket totals. Hours remain estimates or explicit user reports; reviewed plans are manual Jira handoffs, preserving read-only access. `/cg:log` and `/cg:timesheet` clarify local versus submitted time. See [worklog planning](docs/worklog-planning.md).
- Companion native pane (`cg-companion` 0.3.0) rebuilt around **Task**, **Tasks**, **Updates** and **More** in one **Chitragupta** pane, replacing Focus / Evidence / Attention and the separate Daily Planner, Jev Review, PR Review and Database Investigation bodies (their pane IDs stay registered and draw the new bodies for the main selection). **Task** shows the selected ticket and repository, its stage, **Where you left off** (saved summary and recorded time, or *No saved checkpoint yet.*) and one **Next step** with exactly one primary button; without a selection it offers one labelled suggestion (*Pick up saved work?*, or *Choose work to view / Suggested from saved activity / No Companion plan saved.*) with **Use TICKET**, never an implicit selection. **Tasks** has **Ticket key** (Find looks the ticket up in saved data; no Jira fetch), **Filter tasks**, **Filter loaded tasks**, five cards a page with *Showing X–Y of N*, and **Choose a repository attempt** for several attempts. **Updates** pages ten at a time through every active recorded alert (the badge is the profile-wide count) with This task / Acknowledged & snoozed filters, **View issue** details and **Source status** counted apart; acknowledging stays in the browser. **More** holds Plan details, Drafts, Task actions, Database, Source status, Appearance and Advanced help. See [companion/README.md](companion/README.md).
- Companion selection is transactional: a new selection commits with its snapshot only after the read succeeds in the current profile; a failure keeps the previous task and the typed key (*Could not open ABC-1002. Still viewing ABC-1001.*, Retry) and late replies are dropped. `/clear` and `/resume` keep a valid selection (*New conversation. Still viewing ABC-1001.*); closing and reopening the pane keeps it; a committed switch closes the compatibility panes and clears an independent database view. Selecting never creates, approves, executes or acknowledges anything.
- Browser Companion: tabs **Overview**, **Plan**, **Review**, **Evidence**, **Handoff**; **Refresh saved data** (cached read only; says *Saved data reloaded. External sources were not checked.*, keeps an earlier view labelled on failure and resets paged lists); **Prepare coding handoff**, **Prepare continuation**, **Recheck saved evidence**, **Copy approved handoff**, **Generate with Claude**, **Improve with Claude** (formerly Execute Plan, Resume Execution, Verify Requirements, Copy approved plan, Generate Plan, Improve Plan with Claude; backend calls and gates unchanged). No actionable evaluation request is shown while live Jev is unavailable; manual assessment stays. `/cg-plan TICKET` now opens Tasks with the key typed in.

### Added
- `tests/test_worklog_pipeline.py`: acceptance scenarios from captured events through a stubbed Jira post (comparison for the active ticket, accidental checkout, two In Development tickets, worktrees with restart and recovered transcripts, Development Completed PR rule, status changes, midnight, unconfirmed or stale evidence, descriptions, already-logged time, every exit agreeing, lost answers and concurrent posts, call counts), with synthetic description fixtures in `tests/fixtures/worklog_descriptions.json`.
- `scripts/bench_worklog.py`: benchmarks the draft path (cold, warm, unchanged and one-change runs) on a synthetic 14-day home, with median/p95 and read and call counts, for any checkout (`--repo`), so a change can be measured before and after.
- Jira-aware worklog attribution (`worklogattr.py`), on when the Jira MCP is on and a Jira account is confirmed in your profile (`jira_worklog.attribution`). Each measured interval is *allocated*, *held* or *pending* with a short reason: your assigned tickets in your team's In Development statuses (`dev_statuses`, names or ids) are eligible at the time of the work, from dated status and assignee history; each worktree keeps one active In Development ticket (the only one, your pick, its earlier selection across checkouts and restarts, or your own working branch; else pending until you pick), switched only by a ticket you name in your own words, never by a checkout or pasted text; Development Completed tickets (`completed_statuses`) get your explicit time only on a day your own PR for that exact ticket was opened, to any target. The Jira entries carry measured, allocated minutes only (one per ticket, nothing stretched, redistributed, rounded up or put on a placeholder); the closing note and the draft list what was kept out and why. A new read-only background job, `jira-worklog-tickets` (one `jira_search` and one changelog call, `data/jira/_worklog/tickets.json`), reads your tickets within the daily budget; PR authorship comes from the existing activity ledgers. A new inbox line, `active: [YYYY-MM-DD] [HH:MM] <TICKET>` (through `/cg:log`), records your pick. The 20:00 message, previews and the `/cg:worklog` draft decide the same way; with attribution on, the draft is always built fresh and a saved draft is reconciled when shown or posted (your edits kept, posted entries untouched, a new hash when the postable entries change). See [Jira-aware attribution](docs/worklog-planning.md#jira-aware-attribution).
- Posting reviewed worklogs to Jira, Chitragupta's one Jira write (safety rule 6 now names it; everything else in Jira stays read-only). `/cg:worklog [day | --from A --to B]` (`cli worklog show|draft|edit`) builds a draft from the day's worklog (the composed evening message, else the sender's preview; no Jira or model call) in `data/jira/worklog-drafts/<day>.json`: one entry per ticket with its time spent in Jira's form, start, comment (description lines that pass the worklog line check) and a content hash, plus a draft hash; `edit` changes an entry's time, start or comment or drops it, and every change gives a new hash. `/cg:worklog-post <day> <hash>` (or `--from A --to B <hash>`) adds the entries only when `mcp.jira.worklog_post` is on (default off; changed only with `/cg:setup`, `setup jira-worklog-post on|off`; shown read-only on the dashboard), only in the turn of that command typed by you (the `cg-expand` mark records the typed arguments, the session guard arms a one-use approval only for that turn's exact `cli worklog post` call, `safety/approval.py`), and only when the typed hash is the draft's hash now. It reads the issues' existing worklogs first and skips entries already posted (ledger `data/jira/worklog-posted.json`) or already in Jira with the same start and time; each other entry is one internal job under the new `jira-worklog-post` guard profile, which allows only the resolved Jira server's `jira_add_worklog`, once, with exactly the approved `issue_key`, `time_spent`, `started` and `comment` (post pin `CHITRAGUPTA_JIRA_POST_PIN`). Jobs count against `mcp.daily_call_budget`; refusals are logged and shown on Health. See [Posting reviewed worklogs to Jira](docs/worklog-planning.md#posting-reviewed-worklogs-to-jira) and [The one Jira write](docs/safety.md#the-one-jira-write).
- `progress.contribution_minutes` (default 30, 1 to 480): the session time on a ticket, up to its completion day, that makes it your work on My ticket map.
- [My ticket map](docs/dashboard.md#my-ticket-map) connects personally completed tickets through Jira links and shared technical evidence, with searchable dots, side-by-side investigation notes and a copyable debugging brief.
- The dashboard’s **Knowledge → Connections** tab shows recorded relationships among tickets, APIs, tables, integrations and code components. Select a neighbor to follow its links or open the ticket’s requirement trace. [Knowledge connections](docs/dashboard.md#knowledge-connections).
- Companion can use Gemini Decision 1 alongside Jev to compare a saved plan or completion evidence with a fresh Jira read. Opt in through Models & budget and view the dated results under Review and Evidence. [Setup and behavior](docs/companion.md#gemini-decision-1).
- Companion deep links: `#/companion?w=<w_…>&view=resume|plan|review|verify|handoff[&section=…]` opens and focuses that tab and section (older links open Overview), `#/companion?ticket=KEY&new_attempt=1` the another-repository form, and `#/companion?view=updates[&filter_ticket=KEY][&alert=…]` the new **Updates** view (ten alerts a page, Acknowledge / Snooze / Show again, a ticket filter that never selects the task). While a task is open the planner sits behind **Change task**.
- `companion_open_workspace`, the native pane's one navigation action (`chitragupta/companionnav.py`): an explicit button press opens an exact, re-authorized local dashboard destination (profile, setup, health, task setup, another repository, a task's tabs, Updates, delivery `#/tickets/KEY?tab=branches`, the evidence graph, the database workspace). It accepts only a destination name and validated IDs, starts this data home's dashboard when it is down but never stops or replaces a running one (`dashboard.ensure(replace=False)`; an older, foreign or other-home dashboard is reported and left alone), coalesces repeated presses and returns no token or private path. The OS browser is asked only through the new browser guard `safety/browser.py`, which accepts nothing but `http://127.0.0.1:<configured port>/#/…` and is now also what `/cg:dashboard` uses. The pane says *Opening Plan in your browser…*, *Browser requested for ABC-1001 · Plan.*, or *Could not open your browser.* with the exact address, **Copy address** and **Retry**.
- Companion read `attention` (MCP `companion_read`, `GET /api/companion?operation=attention`): the complete authorized alert set ten rows a page with `status` (active / quiet), an optional `ticket` filter, `active_total`, `quiet_total`, the filtered `total` and a cursor bound to the profile, scope, filter and content. The snapshot adds a `suggestion` and stable `id` / `destination` / `section` on `next_action` beside the existing `label` and `kind`; the planner accepts the combined group `plan_review`.
- Browser **Plan → Requirements**: the baseline's criteria, completeness and gaps with the cached proposal, and **Save revised requirements** through the existing requirements action, behind its stage gates; explicit retry of a failed or outcome-unknown plan job from its job status, with the duplicate-cost acknowledgement.
- `setup use-jira <server> [--project <path>] [--force]` picks which of your existing Claude Code Jira MCP servers the Jira jobs use, when several could (`/cg:setup` offers it only then; it never picks for you). It records only `mcp.jira.server` and, for a server in a project's local or `.mcp.json` scope, `mcp.jira.project`, through the normal config path. Claude Code's settings, the server's definition, credentials and name are never changed.
- Evidence graph: a ticket with no requirements now says why and what would change it ([docs/evidence-graph.md](docs/evidence-graph.md#when-a-ticket-has-no-requirements)). The requirement source carries a reason beside its unchanged state (`not_cached`, `not_found`, `read_failed`, `empty`, `truncated`, `partial`, `read`; older records get one derived from what they hold). `cli graph summary`, `/cg:graph`, MCP `get_graph` and the JSON envelope (`snapshot.reason`, `source_diagnostic`, `evidence`) show the reason, every source gap, and, read from records already on disk, the resolved Jira server (same wording as `/cg:setup` and doctor), whether the card jobs are on, today's budget, the recent-activity queue, a back-off for the current server and the last card job's error; failures recorded for an earlier server or before a later successful read appear only as dated `Earlier (…)` lines. The next action names the actual condition (choose an existing server with `setup use-jira`, jobs or card reads off, back-off until when, budget spent, outside the 7-work-day queue, key not in Jira, no acceptance criteria, or refresh the card yourself with `hooks/run.py agent jira-card <KEY>`, which makes one model call) instead of "no requirements read from Jira yet", never asks you to rename your MCP server, and names a behind index separately. With no requirement read, recorded commits, code changes and test runs are listed as a bounded ticket-level inventory (after the profile, task, location and privacy filters) that claims no implementation or verification coverage. The dashboard's empty state shows the same reason and counts. Reads stay free of writes, processes, network and model calls.

### Fixed
- A ticket you name after a long paste is no longer lost. Prompts over 4,000 characters keep their beginning and their end (marked `…[truncated]…`), in the hooks and the transcript safety net. For a shortened prompt the engine uses the ticket and worklog intent the hook read from the whole text, which also fixes lines recorded before.
- `/cg:` commands no longer select a ticket. `/cg:ticket ABC-1002` or `/cg:log active: …` keeps the previous turn's ticket, changes neither the carried ticket nor the continuation window, and never counts as your own words for the Jira worklog.
- Jira worklog: only a short follow-up within 30 minutes of what you named counts as your own words (`_own`). A ticket reached through the session's older carried ticket or the branch no longer overrides a later `active:` pick or shows "you named …". A continuation counts as a plain mention, never a new switch.
- A quick reply after a long agentic turn ("yes, go ahead") keeps the ticket you named. The 30-minute continuation window now runs from Claude's answer, not from the start of the previous turn.
- A turn that runs past `day_starts_at`, and its short follow-ups, keep their ticket. Each session's day is read with the tail of its previous work-day file as context, but the general carried ticket does not cross days.
- During a rebase or a bisect the work branch's ticket is kept: the branch is read from `rebase-merge/head-name`, `rebase-apply/head-name` or `BISECT_START` instead of reporting a detached HEAD.
- Branch names: a configured prefix anywhere in the name wins over another uppercase key, and known look-alikes (`BUG-7`, `ISSUE-42`, `S3-2`, `V2-1`, `OPENAPI3-1`…) are never taken as tickets or learned as prefixes. Setup's detection uses the same list.
- Test runs, requests, artifacts, `worklog-*` blocks and the untracked-files sweep are filed under the turn's ticket, the same one its time goes to, never under a release branch's or another repo's ticket.
- Day totals no longer count time twice: a recompute sets a repo/branch group to 0 when its time moved to a ticket, and a day whose events all dropped out (an ignored folder) keeps no minutes.
- Jira worklog: a build read every PR ledger once per Development Completed interval; it now reads the Jira record and the ledgers once and reuses them while unchanged, and a day range (`/cg:worklog --from --to`, the post) builds every day from one Agent, sharing the earlier days' carry-over (`scripts/bench_worklog.py`, 14 busy days with 100 completed-ticket intervals: 300 ledger reads to 3, 14 Agents to 1, median 2.0 s to 1.0 s). A turn that only checked out, switched or listed branches no longer adds minutes, a transcript recovered after a restart no longer adds a second copy of hooked turns, and a `time:` line with a start removes the automatic minutes of its window, so no minute counts twice. Time you already logged in Jira is subtracted only when it is yours; a colleague's worklog is never your duplicate. A post whose answer Jira lost is reported *unknown* (not failed) and stays unresolved until the next post finds it in Jira; an entry without a comment is reported *needs a description* and nothing is sent.
- Jira worklog: checking out a colleague's branch to answer a question about your own ticket no longer puts that time on their ticket. The evening worklog gave each interval to the turn's knowledge ticket, and a session's current branch decided that ticket ahead of the one you were working on; the entries were then stretched to the day. With Jira-aware attribution (below) the observed ticket and the ticket that receives the minutes are kept apart, and the inspection time goes to your active ticket with a neutral comment line.
- My ticket map was empty although Done tickets existed. Large Jira results were lost: jobs keep no session folder, so a result Claude Code saved to a file was gone before it was read. MCP jobs now set `MAX_MCP_OUTPUT_TOKENS` (`mcp.max_output_tokens`, default 150000), and the evening job asks for status changelogs only. A result that is still too large fails with "*tool* result too large … and its saved copy was gone" instead of "nothing usable". See [configuration](docs/configuration.md#mcp).
- A Jira server still connecting (`pending`) at 20:00 no longer loses the day's evening Jira facts. They are retried on later ticks that evening, up to three attempts in all. A server reported pending whose tools answered counts as connected.
- **Look up my Jira account** unwraps the tool's result, takes the instance from the Jira server's URL, and falls back to `me` when no account matches your email. Card ownership reads the cached issue correctly.
- Jira cards now ask for `resolutiondate` and `statuscategorychangedate`. Tickets whose cached record lacks the assignee or a Done ticket's resolution date are read in one batched job: one `jira_search` call for up to 50 tickets, within the budget. Each answer is added as a `completion` block to `data/jira/<KEY>.json`, and the ticket's ownership is recorded from it. My ticket map falls back to a Done card's resolution date when evening history has no completion. Each dot shows its basis, and an empty map explains why. See [My ticket map](docs/dashboard.md#my-ticket-map).
- Jira timestamps (`2026-03-05T10:00:00.000+0000`) are read on Python 3.10. Its `fromisoformat` rejects a `+0000` offset, so on 3.10 those times, and the work days computed from them, came out empty.
- The dashboard's command palette keeps what you type as soon as it opens. It cleared its search box after the page was drawn, so on a slow machine the first keystrokes could be wiped and **Enter** or a click ran the wrong item; rows also keep their identity while tickets and search results arrive.
- `/cg:branches` with no argument shows the monthly release overview again. Typed without an argument, Claude Code leaves the skill's `$0` placeholder as it is, so the command received a literal `$0` and answered "Not a ticket key". `cli ticket`, `cli trace` and `cli branches` now read an unsubstituted placeholder as no argument; `/cg:ticket` and `/cg:trace` say "none given".
- `/cg:progress reflect` saves a note that contains `&`, `<`, `>`, `( )`, `|` or `;`. The session guard refused every helper call with one of those characters, even inside quotes, so the note was never saved (and `/cg:log` text was rewritten to get past it). The guard now reads quotes the way bash and PowerShell do: those characters pass inside quotes, and `$` passes inside single quotes. The `/cg:log` and `/cg:progress` instructions quote the free text. [The session guard](docs/safety.md).
- The session guard refuses `( )` and `{ }` outside quotes in a helper call. PowerShell runs a parenthesised argument as a command, so `… run.py cli today (<cmdlet>)` passed both the guard and the skill's `allowed-tools` during a `/cg:` command. It also refuses typographic quotes and `\"` inside double quotes, where the two shells disagree on where a string ends. `/cg:doctor`'s Safety row has two more canned checks.
- `/cg:doctor` fails the runtime row when the runtime holds the plugin's version with different files. A plugin loaded from a folder changes without a version bump, and maintenance refreshes the runtime only on a new version, so the background tick and the dashboard ran older code than the `/cg:` commands while doctor said ok. [Runtime layout](docs/architecture.md#runtime-layout).
- Companion 0.3.1 can be installed separately from the marketplace for local Desktop Code sessions. Hidden panes skip detail reads, and More groups actions for the selected task.
- Evidence Graph sync advances by at least one ticket on a nonempty queue with a positive budget, even when preparing the index consumes the time allowance.
- Transcript recovery now picks up an active session after the initial three-minute hook grace period, even when new messages keep updating its file.
- The Companion planner, Resume and Evidence Graph now resolve repository paths consistently, including configured directory links and Windows path aliases. Standalone ticket exports omit unused modules and dashboard-only stylesheet links.
- Background failures now reach a surface. A tick step that fails while the run still finishes (profile, activity, artifacts, curate, pathcheck, Jira worklog, MCP jobs, database ingest, Companion checkpoint, Evidence Graph, including tickets the graph could not index) is kept in `health.json` `step_errors` until it next succeeds and shows as a warning on Health, in `get_alerts` and at session start; before, it was only in `agent.log`. A Slack send that keeps failing joins those warnings. `/cg:doctor`'s *recent errors* row lists failed steps, each MCP job's last failure and a failing Slack send. Health shows **Job problems** (each background MCP job's last failure), and its *Last skip* line, which never appeared, now names the role and reason. The curate step no longer logs as "replay failed". [Run records](docs/scheduling.md#run-records).
- `get_alerts` lists a commit or PR source whose last read failed, as Today's *Needs you* does.
- Gemini Decision 1 reviews reach the CLI and doctor: `cli companion review` / `verification` print the review's setup gap, latest request and recorded answers; Source status, the Companion capabilities and the jobs budget include Gemini; `/cg:doctor` has a Gemini row. [Gemini Decision 1](docs/companion.md#gemini-decision-1).
- Search finds endpoint traces (method and path, handler, host, repo and tables) as API results (index schema 3, rebuilt once). A catalog entry shared by several tickets stays findable when its first ticket is outside your personal scope but another is in it, labelled with the in-scope ticket.
- A ticket with endpoint traces but no DB-flow steps now counts its traces in `get_ticket`, `cli ticket` and the dashboard's ticket counts.
- The nightly backup skipped any folder named `raw`, `logs`, `locks` or `sandbox` anywhere, including inside a ticket's artifacts, and included `.worklog/backups` and the cursor signing key `db-view.key`. It now skips Chitragupta's own folders by their place in the data home and leaves out the key and the migration backups.
- `agent rebuild`'s backup now also copies the selected tickets' `data/history/<KEY>.jsonl` and `data/graph/<KEY>.json`.
- Docs: the native Companion's bridge reads `graph_summary` only (its `companion_read` tool answers all three graph operations).
- `/cg:db flow` (and the dashboard and MCP flow reads) no longer get stuck on an empty page: when a page plus its step graph went over 64 KiB, the smaller second try still counted the first page's steps, returned no steps and a cursor at the same place, so every next page was the same empty page. A page now always holds at least one step and the cut repeats until the page fits. The `/cg:` guard's refusal and `/cg:db` now say to run the helper without a pipe or redirect.
- `/cg:check` now applies new `branch-*`, `strategy:`, `release-*` and `uat:` lines from `inbox.md` before it refreshes, as `/cg:branch` and the CLI promised ("/cg:check applies it now"); before, they waited for the next tick. Every other inbox line stays for the tick, and the check says how many lines it applied.
- `/cg:setup` step 5 ran `hooks/run.py profile …`, which isn't an entry point; it now runs `cli profile discover|confirm|check`. A test checks every launcher entry a command names.
- MCP `search` accepts `type` `pr` and `dblink` (both indexed and offered by `/cg:search`); `get_db_investigation` advertises its `q` filter.
- Dashboard Database: an investigation is matched to its flow by flow ID (two flows with the same title no longer share investigations or the Focus header).
- Dashboard Evidence graph: **What changed** pages past the first fifty changes with **Load more changes** instead of dropping them.
- Dashboard: actions that were allowlisted and documented but had no control now have one: **Pause capture** / **Resume capture** on Health's Capture card, **Refresh metadata** on a database object, **Confirm the mapping** on a flow step with an unresolved mapping, **Ticket** link / unlink on an investigation, and **Save checkpoint** beside the Companion's Pause. The shortcuts dialog lists <kbd>g</kbd> <kbd>c</kbd> (Companion).
- `profile.technologies` now reaches the profile line Claude sees (*Prefers: …*), as its setting described.
- Docs: README and the 0.6.0 changelog linked two reports that were never added to `docs/`; broken anchor to the Companion's native pane; the dashboard's write list (the action count, caps, `db-*` and `companion` actions, and the `mcp-check` contradiction); the architecture diagram's "read-only" dashboard; the native Database view described as not built; `ticks.jsonl` rows carry `steps`; `models.companion_plan`, `models.dbflow_explain`, `companion.privacy`, `dashboard.preview_buttons` and four prompt overrides were undocumented; worklog planning is done by the recall skill, not an engine step.
- Dashboard no longer freezes: the Evidence graph's read connection to its index was shared by the dashboard's request threads, and two graph requests at once (opening the Evidence graph page asks for the summary and the changes together) could deadlock the whole dashboard process, so every page stopped loading. Each thread now keeps its own read connection.
- Dashboard Evidence graph page: the source badge follows the source reason, so a Jira card read without acceptance criteria shows as *Jira card read · no acceptance criteria* (information), not a green success with "(unavailable)"; with no requirements and an unchanged card, *Behind* is said quietly; and a ticket with no requirements shows **Evidence on this ticket** (its recorded commits, code changes and test runs, ticket-level and not coverage) instead of asking you to select a requirement.
- Companion browser buttons: a dashboard that holds its port but never answers is reported as *not answering* with the restart command, instead of *another app holds the port*; the health check waits up to 2 s, so a dashboard slowed by memory pressure is not mistaken for a foreign app.
- Companion: explicitly selecting a ticket without a workflow no longer recommends a different ticket's planner card; its next action is its own **Set up task**.
- Companion native: an unavailable evaluation that carries a denominator reads *Evaluation unavailable*, never *0 of N*; timestamps with an offset are converted to real UTC and a time without a zone is *Time unknown*; a graph behind its inputs says *Evidence may be out of date* with its build time and never shows *All … verified*; the requirement trace selects by stable ID, so a refresh or reordering keeps your place; delivery opens `tab=branches` (the obsolete `tab=delivery` landed on Overview); section-specific read failures are shown beside retained details.
- Evidence graph: a compact trace no longer pairs a failing combined verification with an unexplained passing run; it shows the failing run, or labels another run *Other recorded result*.
- Browser Companion: the sources summary no longer counts *Unavailable* sources as current.
- Companion requirements revision keeps the previous baseline's lineage, coverage and assumptions, never gives a new criterion an ID an earlier baseline used, and is refused while a plan job is planning.
- Evidence graph summary of a ticket without requirements: when a Jira card was cached after the last build, the source and gap lines are labelled `(last build)` with a `Card now:` line, instead of saying no card is cached; a commit recorded by both its full SHA and its short prefix counts once in the evidence inventory; test runs show the part of the command that runs the test runner, with its counts, instead of the `cd` / `git` text in front of it.
- Test capture no longer records `mvn test-compile`, `gradle testClasses` or other goals that only build the tests as test runs; such commands recorded earlier are left out of the evidence inventory's test runs and counted apart.
- Jira jobs find the Jira MCP server you already use in Claude Code by its definition, not a fixed name: a server that runs the `mcp-atlassian` package under any name (for example `jira`) is used even when the config still names `mcp-atlassian`, so ticket cards (and the requirements read from them) are fetched again. One resolver (`chitragupta/jiraserver.py`) serves the card, evening, release and identity jobs, their allowlist entry, `/cg:setup`, doctor and the dashboard's Health page. A still-valid selection is kept; several candidates or Jira instances are reported as *ambiguous* instead of guessed; a server that exists only in a project's local or `.mcp.json` scope is never treated as user-global (`scope`), and the official Atlassian remote MCP stays *unsupported*. Definitions are re-read for every job, so a renamed or changed server is picked up at once, and a skip or offline record is tied to the server definition it was about, so it no longer holds back a newly resolved one for two hours.
- Per-job MCP configs no longer carry literal credentials from a stdio server's environment or a secret-looking `--flag value` argument: like auth headers, they become `${CHITRAGUPTA_RT_…}` references whose values reach only the job's process. A Docker / Podman definition also passes the read-only narrowing (`READ_ONLY_MODE`, `ENABLED_TOOLS`) into the container.
- Evidence graph: the summary of a ticket whose pull request has recorded CI check runs no longer fails (`cli graph`, `/cg:graph`, MCP `get_graph`, the dashboard's Evidence graph page and the Companion trace). A CI run on an earlier head counts as stale evidence.

## [0.6.0] - 2026-11-16

### Added
- Documentation: current architecture guide (kept as a local working note; never added to `docs/`, see [architecture.md](docs/architecture.md)) and 16 diagrams in one standalone HTML explain capture, processing, database discovery/tracing/impact, Companion planning/lifecycle/recovery, delivery, recall, requests, outputs, model usage, safety and runtime. Each view includes component details, source links, decision points and integration limits, with diagram navigation, zoom and individual SVG export.
- Documentation: PRD implementation report (kept as a local working note; never added to `docs/`) maps the Companion, database and evidence-graph requirements to current code, tests, remaining work and verification limits.
- **Companion** ([docs/companion.md](docs/companion.md)): a ticket becomes a recoverable task in `data/workflows/` (local only). Content-addressed, hash-checked checkpoints and an atomic head; every save carries the revision it edited (a concurrent save keeps your text as a conflict); *Not saved* on a full disk or busy lock with the draft kept; `python -m chitragupta.companion recover <w_…>` quarantines incomplete files. Stages follow one explicit table (new → planning → planned → review → approved → execution ready → in development → awaiting verification / PR review → completed, with pause, reopen, cancel and archive); blocked, stale, cancelled and execution-status-unknown are overlays that keep the stage. Jira status never drives the stage.
- Companion **Daily Planner** (dashboard **Companion** page, `/cg:plan`, `cli companion planner`): your in-scope tickets and tasks in eight stage groups with *why* each is suggested; several attempts or repositories give a chooser, never a guess. Requirement baselines are proposed from the cached Jira card (configured `companion.criteria_fields`, now also requested by the card read, then cited acceptance-criteria lines): the 3,000-character cut, failed reads and missing criteria are named gaps, comments stay proposals until you accept them (Jira is never edited), and criterion IDs survive rewording and reordering.
- Companion plans: manual or Claude-drafted versions are immutable with their parent and diff; **Generate Plan** / **Improve Plan** are explicit paid jobs (`agent companion-job`, tool-less constrained call, 180 s, one per task, two at most) that reserve their ceiling (`budget.companion_call_usd`, new in Settings → Models & budget, `0` = off) against the daily cap in a ledger every session shares; output is validated (unknown criteria, invented existing files, paths, secrets and tool requests refused) and saved before any evaluation; an improvement is only a candidate until selected; a timeout after possible acceptance stays *outcome unknown* and is never retried on its own.
- Companion **Jev Review**: per-criterion Covered / Partial / Missing / Unverified, weighted coverage with its numerator and denominator (37.5% for one of each; confidence never changes it), comparisons that keep regressions and non-comparable baselines visible, **Improve Plan** and **Execute Plan** with one recommended, and a separate *developer assessment*. Live Jev is blocked by the safety policy (*Evaluation unavailable*, never 0% or a pass); the adapter (request building, answer validation, retries only on 429/529, timeouts, cancellation, payload checks) is tested with stub transports only.
- Companion execution handoff: **Execute Plan** saves an exact, expiring approval (plan and context digests, target location, one execution owner per working tree) before preparing the text to paste into an ordinary Claude turn (*Prepared; not submitted*); dispatch states prepared / started / rejected / unknown / cancelled are recorded by you or by captured activity, never by a resend. Chitragupta still runs nothing.
- Companion resume and verification: the tick step `companion` checkpoints new ticket evidence for open tasks without acknowledging it (**Mark changes reviewed** does); **Resume Task** (`/cg:resume`, `cli companion resume`) rebuilds from durable records only and shows stage-specific actions (interrupted planning, development with completed / pending / uncertain / revalidate steps, outstanding tests, an existing PR, a ticket switch) and recovery states (moved or missing repository, deleted branch, changed requirements); **Verify Requirements** keeps plan coverage, evidenced implementation progress and functional verification apart and never verifies from an old pass, a Jira status, a merged PR or a model's report; cited evidence is pinned so pruning can't erase it.
- CI checks for GitHub PRs you raised: during the existing PR refresh, `gh api` GET of the head commit's check runs (≤ 3 pages, ≤ 5 PRs and 60 s per repository; names, states, attempts and times only), kept per head in the ticket's `git.repos.<repo>.ci`; the Companion shows the current head's state (passed / need attention / running / partly read / missing / unavailable) and never lets an earlier head's pass clear it. GitLab and Azure DevOps say *CI checks unavailable: not implemented for this host*. No new command-guard entry was needed.
- Companion handoff **Drafts** (PR reviewer, QA tester, next developer session; deterministic, with a *Missing information* section, versions that never overwrite your edit, *Source evidence changed*, `cli companion draft`), **Attention** acknowledge and snooze (1 hour / 1 day / 1 week; presentation only, `data/workflows/.attention.json`, reopened by materially new evidence), **Decisions** with supersession and conflicts shown, and **Impact** suggestions from recorded links and cached database impact (*No recorded impact links* when there are none; checks are text only).
- Optional native companion (`companion/`, separate plugin `cg-companion`): Focus / Evidence / Attention and workflow panes rendered from a read-only MCP bridge (`companion_read`); verified with Claude Code's offline mod test kit only. The dashboard's `GET /api/companion` and protected `companion` action serve the same projections.
- Database investigation, first part (cached records only; no query on any view): a canonical graph in `data/db/` built by the background step `dbingest` (only with an approved `mcp.database.scope` connection) or `cli db ingest` from schema cards, tickets' DB-flow records, the QA link map and mappings you confirm (`cli db map-confirm`). Table names resolve only through the one approved connection whose scope holds their schema; code citations are checked against the selected repositories (file, lines, content hash); session notes stay unvalidated and inferred; the consolidated summary is a proposal that can't invent tables or citations.
- Table passports (connection and environment, columns, keys, relationships by layer, readers and writers with the owner unknown, routines and triggers, per-source state, coverage and freshness; *Writers incomplete* instead of ever *No writers*), bounded metadata discovery through the database MCP (10 describes a batch, resumable, partial listings never remove an object) and business flows: ordered steps where evidence orders them, column lineage across connections and engines, and gaps with the next useful evidence, labelled *Code model; deployed revision unknown*. Saved flows keep versions and your notes.
- The `worklog-dbflow` block may carry `event` (with operation `publish` / `consume`), `mapping`, `repo`, `revision`, `path`, `path_conditions` and `async`; old blocks and records are read as before.
- Dashboard **Database investigation** (`#/db`): environment label and scope, start candidates, *Explain flow*, *Record journey* and *Evidence* tabs, and the `/api/db/workspace`, `/api/db/passport`, `/api/db/flows`, `/api/db/flow` and `/api/db/resolve` routes ([docs/dashboard.md](docs/dashboard.md)). MCP: `get_db_flow`, and `get_db_table` adds the qualified passport. CLI: `db table|flow|flows|resolve|ingest|map-confirm`.
- **Record investigations** (database flow D2): trace one record across approved connections through an explicit, reviewed, bounded plan (key fields from metadata incl. tenant / composite fields, typed values never stripped or converted; deterministic mappings only, an evidenced lookup as its own bounded step; 20 rows / step, 10 queries, 2 at a time, 30 s statement, 120 s overall, 256 KiB of sanitized values; a plan fingerprint the run must echo). Jobs run in phases, each with its own plan pin; derived phases only with a provider-side timeout or cancellation. Per-step observations (*Observed*, *Not observed within this query scope* — never a failure or data loss —, *Not queried*, *Access denied*, *Failed*, *Truncated*, *Mapping unresolved*), personal saved investigations with notes, corrections, a ticket link and a local handoff draft. Dashboard *Record journey* tab and the `db-plan`, `db-trace-run`, `db-trace-cancel`, `db-note-save`, `db-investigation-attach`, `db-handoff-save`, `db-mapping-confirm`, `db-metadata-refresh` actions; `/api/db/investigations|investigation|plan|job|handoff|context` reads. MCP `get_db_investigation` (11 tools). CLI `db plan|run|status|cancel|investigations|investigation|note|handoff|context`; agent `db-trace` / `db-discover`.
- **Change impact, comparison and drift** (database flow D3, cached metadata only: no query, no model): `cli db impact <object|column> [--change rename|type|nullability|default|semantic|application_only] [--refresh]` lists the recorded readers, writers, triggers, foreign-key dependents, carried values and their consumers, entry points and tickets with the relation path, *Direct evidence* vs *Inferred association*, stale / unavailable flags, why the change kind reaches each and a suggested check (text only; nothing runs), plus coverage limits; nothing recorded reads "No recorded impact links". `cli db compare <left> <right> [--objects …] [--confirm schema.table] [--refresh]` compares two permitted connections (objects pair only through a mapping you confirmed; the same name is a candidate) or two metadata snapshots (`conn@<snapshot>`, `cli db snapshots <conn>`; one is taken after each metadata refresh): added / removed / changed / unchanged / not comparable / unavailable, engine-aware types, both snapshot times; a missing object from a partial or denied listing is unavailable, never removed; a side that is not permitted is refused with the reason. `cli db reconcile` (and the tick, after ingestion) marks saved flows and investigations *Requires revalidation* when a source, a scope or a cited file they depend on changed (versions, runs and notes kept), drops cached results of revoked connections. MCP `get_db_impact` and `get_db_comparison` (13 tools; they read cached results only), `/api/db/impact|impacts|compare|comparisons|snapshots`, and the explicit command `/cg:db table|flow|impact|compare|investigation|plan`.
- Search indexes the database records you may see (`dbobject`, `dbflow`, your `dbinvestigation`; never a value, key, SQL text, objective or note), access-checked on every result.
- Database workspace, finished ([docs/database.md](docs/database.md)): the environment label and coverage line on every database view; a focus header (last observed, unresolved, next) with **View evidence** and **Review trace plan**; **Known impacts** and **Compare metadata** as contextual actions on a flow step, a passport and each column, opening the cached results with a protected compute over cached metadata (`db-impact-compute`, `db-compare-compute`; confirm a same-named pair from the dialog); a graph grouped by database connection, services and events, with line styles and labels for cited, asynchronous, inferred and unknown edges and an equivalent table with direction and boundary; a specific next step for every job state and observation status; status announcements; unsaved notes kept through refreshes.
- `docs/database.md`, and browser walkthroughs of the seven database tasks at 390–1440 px in both themes plus a keyboard pass (`scripts/ui/dbcheck.js`, run by `scripts/ui/run.py` against the synthetic scenario and the fake database MCP; dev only).
- Migration `db1-canonical-graph`: the existing DB flows, schema cards and link map become the canonical graph (backup first; legacy files untouched; ambiguous legacy names stay unresolved; re-running adds nothing).
- Release tracking (`releases.enabled`, off by default; [docs/releases.md](docs/releases.md)): each ticket's Jira release (fix version identity, planned date, the date in its name kept as a separate fact) resolved per repository to a release branch (your mapping, an unambiguous structured link, else suggestions to confirm) with source, confidence and verification time recorded. Ambiguous fix versions and unconfirmed branches stay visible and never yield a development base.
- Per affected repository: development branches and their recorded start, PRs per destination (follow-up, closed and superseded PRs kept; a shared QA integration PR linked to every ticket whose commits it carries), release / QA / UAT stages from the delivery check's evidence (present, partial, missing, unknown, not started, not applicable), wrong-base and wrong-target flags, a moved release kept in history with old targets flagged, and one next step following the repository's strategy.
- UAT as `required` / `not_required` / `unknown` from a configured Jira field or label or your choice; the UAT destination and promotion path per repository; branch inclusion, deployment and acceptance tracked separately (deployment and acceptance only from configured Jira statuses). Reminders are recomputed from evidence every tick and never cleared by being shown.
- A planning brief per repository in the session context (with the cached context's age), `/cg:branches <KEY>` and `get_branch_status`; the monthly release overview through `/cg:branches [YYYY-MM]`, `list_tickets(release=...)` and the dashboard's Releases page, with overdue and unresolved-date groups and per-repo detail. Release and UAT reminders also appear in `get_alerts`.
- Dashboard: a **Releases** page (`#/releases?month=YYYY-MM`) and, on a ticket, a *Release:* line in the header and a **Release plan** section at the top of Branches & PRs; a reminder count on the ticket list. Shareable exports drop the release plan's PR links like the other PR links.
- Built-in strategy `release-then-qa-sync`: a QA integration branch cut from `qa` merges the release branch, then PRs into `qa`.
- `/cg:branch release-map|release-unmap|release-pick|release-branch|release-repos|uat`, applied through `inbox.md`; a *Releases & UAT* group on the Settings page.
- Jira: the card job also reads fix versions, assignee and the configured release / UAT fields (same call); two budgeted read-only jobs read the scope search for the monthly overview and each project's versions catalog (`jira_get_project_versions`, added to the Jira read allowlist).
- Developer profile ([docs/progress.md](docs/progress.md)): display name, primary email, confirmed commit emails (`git_author_emails`), provider accounts scoped to their instance (`profile.accounts`: Jira account id, GitHub / GitLab / Azure DevOps accounts), repositories and Jira projects in scope, focus, role, technologies, time zone, history range and collaborative tickets with a reason. Edited on the dashboard's **Profile** page or with `/cg:setup`'s new profile step, always through the settings write path. Tokens, bot identities and look-alike addresses are refused.
- Identity suggestions with their provenance: each watched repo's `git config user.email` (daily, local), the account `gh` / `glab` / `az` is signed in as (on request), and the Jira account for your primary email (one read-only job, on request). A suggestion counts only after you confirm it (`profile confirm <id>`). Status per provider shows ok / unconfigured / partial / error and why.
- One ownership policy (`profile.Policy`) applied in collection, records, alerts, the dashboard, `/cg:` commands, MCP and exports. Jira tickets are yours when assigned to your confirmed account or included by you; commits when their author email is confirmed (never the committer's); PRs when your confirmed account authored them. A reassigned ticket keeps your earlier activity and its ownership history (you / other / unassigned, never the other person's identity), but stops being current.
- **My progress** (dashboard, `/cg:progress`, CLI `progress`, MCP `get_progress`). Today's authored commits, committed changes (+added / -deleted after visible exclusions), shared and co-authored commits apart, PRs raised (drafts labelled) and merged, and tickets completed from Jira status history. Each metric is known / zero / partial / stale / unknown with why. Evidence drill-down, a month calendar, a week view, personal records with ties and coverage, factual milestone messages, deterministic weekly wins with redacted copy text, a local self-reported daily reflection (`data/reflections/`), and up to three next steps from your PRs and current tickets (none on a day off; no streaks).
- Per-repository activity ledgers (`data/activity/`, tick step `activity`): authored commits from `git log --numstat --root --no-merges` with exact author recheck, co-author trailers, patch-id equivalence for rebases and cherry-picks, reachability after rewrites, squash-merge integration, and future-dated commits left unresolved. PRs come from author-filtered host requests (`gh pr list --author`, `glab mr list --author`, `az repos pr list --creator`), rechecked by account before they are stored.
- Session start adds one compact profile line (name, focus, scope, ownership rule, what isn't confirmed; no email or id). `list_tickets(mine=true)` and `get_progress` are new on the MCP server (9 tools).
- Settings: a *Developer profile* group (`profile.*`, `progress.exclude_globs`, `progress.done_statuses`).
- The Tickets page says why each ticket is yours or not and gains an *Only mine now* filter; `/cg:doctor` reports the profile per provider (an unresolvable time zone fails it; nothing confirmed yet doesn't).
- One personal projection for every ticket reader ([docs/progress.md](docs/progress.md#the-personal-projection)): a record is *current*, *history* (your own earlier or collaborative work), *context* (the Jira parent of one of your tickets) or *outside* (none of your work on it). Outside records aren't listed, returned by key (dashboard, `get_ticket`, `get_branch_status`, `/cg:ticket`, `/cg:branches`), searched, exported, shared or alerted on; they answer only that they are outside and why.
- Several confirmed accounts per provider instance (a work and an older account on `github.com`): PRs are asked for once per account and attributed to it, and the profile preview counts only the removed account's PRs.
- `/cg:branch uat-deployed|uat-accepted <KEY>`: your own confirmation of UAT deployment or acceptance for exactly the changes in the UAT branch now.
- Dashboard: a **History** page (`#/history`, `g y`) with weekly wins, the activity calendar and personal records; Today and My progress open with a source line, the next action and five metric buttons, each opening its own definition, counted events, what was left out and its sources; Health lists *Your sources* with the same connection words as Profile.
- **Evidence Graph** ([docs/evidence-graph.md](docs/evidence-graph.md)): each requirement read from a ticket's Jira card is traced to its plan steps, code changes, commits, tests and runs, pull requests and release evidence, every link labelled observed, declared, inferred or unknown, with three separate statuses (plan coverage, implementation, verification from the Companion's ledger). Built by the background run from cached records only (`<home>/.worklog/cache/evidence-graph.sqlite`, a per-ticket history in `data/graph/`); no process, repository, Jira or model call. Read it with `/cg:graph <KEY> [requirement]` or `cli graph summary|trace|changes|status`; `cli graph rebuild` replaces the index. Every read is checked against the current profile.
- Evidence Graph for Claude and the native Companion: the read-only MCP tool `get_graph(key, view?, requirement?, since?)` answers with the same text as `cli graph` (summary, a requirement's trace, changes), and the Companion bridge gains `graph_summary`, `graph_trace` and `graph_changes` (the same JSON envelope). The own-tool list the session guard allows gains `get_graph`; the `tools/list` result is now 3,783 characters (about 950 tokens when loaded upfront; the test cap moves from 3,500 to 3,800). See [docs/mcp.md](docs/mcp.md).
- Dashboard **Evidence graph** page (`#/graph?ticket=<KEY>`, More menu, `g` `v`): a ticket's requirements with plan coverage, implementation and verification as separate icon-and-word statuses, the source line, freshness and the one next action, with not-built, rebuilding, behind, no-requirements, all-verified and revoked states. Read through the new read-only `GET /api/graph` (the same envelope as `cli graph --json`; 403 with `revoke` outside your profile, 400 on bad input); the page refreshes when the index changes. See [docs/dashboard.md](docs/dashboard.md).
- Evidence graph explorer on the dashboard: select a requirement to see its trace as one column per layer (plan steps, code, commits, tests, pull requests, release), each card saying how it is linked (observed, declared, or inferred with its confidence and labelled as not counted) with its details opening in place; **Show as text**, filters by link basis, *Include historical* and *Only gaps* (kept in the address), the ticket's other evidence and **What changed**. Keyboard: arrows and Enter in the list, Tab and Enter on cards, Esc closes. Linked from the ticket page and the Companion's Verification tab. See [docs/evidence-graph.md](docs/evidence-graph.md).
- Evidence graph in Companion **Resume**: pausing a task, recording a checkpoint or marking changes reviewed notes where the ticket's graph stood (`graph_checkpoint`, a new optional field on the task record; older records load unchanged); the Resume tab and `/cg:resume` then show *Evidence graph since your checkpoint* — requirements completed since, evidence that no longer holds, new commits, tests and runs (outcome and applicability), pull request and Jira changes, what is outstanding and the one next action, at most 10 per list. Not built, rebuilding or behind reads *unavailable* and leaves the rest of Resume as it was. See [docs/evidence-graph.md](docs/evidence-graph.md#in-resume).
- Optional native companion (`cg-companion`): the **Evidence** tab opens with a **Requirement trace** for the ticket from one `graph_summary` read (a new allowlisted bridge read: ticket, cursor and privacy only) — one requirement's wording, plan, implementation and verification status, the commit, run and pull request, the top gap and the dashboard address of its full trace, starting on the first critical or unverified requirement; **Previous** / **Next** read nothing. See [docs/companion.md](docs/companion.md#native-pane-optional).

### Changed
- Companion evidence mapped to plan steps now records the plan it was mapped under (`plan` on the pinned evidence). Mapping the same source to steps of another plan version becomes its own pin, so a step id reused in a later version is never taken for the same step. Evidence mapped before this has no `plan` and is read, reconciled and verified exactly as before.
- A captured test run now records the commit HEAD pointed at when the command returned (`context.head`, with `head_basis: "observed after run"`, the location and, when an activity ledger already knows it, the repository id). It is read from the repository's `.git` files with no process, only for commands that neither change directory nor can move HEAD (`cd`, `-C <dir>`, `git checkout`, `git commit`, … record nothing), and it is an observation, not proof of the revision the test ran against. Older test records are unchanged.
- A saved flow's "may be stale" now comes from the sources and scopes it depends on (no rebuild when it is opened). An object a complete listing no longer shows leaves name lookups while a current one matches. The MCP tools no longer list `page` in their schemas (still accepted; a cut answer names it). A repeated metadata-refresh request queues one job.
- Flow steps are numbered by evidenced stage: steps with no order between them share a number, a separate path starts again at 1 (never a list position).
- Change impact: `--env` / `--connection` (MCP and dashboard: `env`, `connection`) narrow a name several environments share instead of being ignored; the headline counts exactly the listed items, links and tickets apart (*3 affected: 2 recorded impact links (…) and 1 ticket …*); a mapping into a column also lists the component whose cited code implements it (*Implements the mapping (writer)*, same citation).
- `/cg:trace`'s QA example: a start value with a quote is declined and reported (never stripped); a numeric-looking value is a number only for an integer column; the start table is labelled a name-similarity guess; a model before/after is kept as observed only when both values were read, else *model summary, unvalidated*. Its sampled rows stay in `data/qa-trace/<KEY>.json`.
- A QA link-map sample is no longer called *verified*: links say *Sample matched NN% (m of n, QA, date)* with the basis *Observed in a sample* (dashboard, DB map, Knowledge, `get_db_table`, `knowledge/db-map.md`'s *Sampled links*). API fields: `verified` → `sample_matched` (with `sample`), statuses `sample_matched` / `sample_partial` / `sample_weak` / `not_sampled`. The **DB map** navigation entry is now **Database**; `#/db/<table>` pages are unchanged.
- Navigation is Today, Tickets, Releases, History, then Profile and Health; My progress, Timesheet, Knowledge, DB map, Search, Team notes, Setup and Settings are under More (every address still works).
- Releases puts Overdue and Release date unresolved first, shows each ticket as one row (pending repositories, one next action) with stacked per-repository blocks on request instead of a wide table, and folds ready tickets. The ticket's release plan says the release once, then per repository the development base, PR target, Release, QA, UAT and next step; blockers once; evidence and provenance on request.
- Profile has three groups (Identity with the suggestions beside your confirmed identities, Scope, Preferences and tracking), one review button each, and keeps unsaved edits as page-level drafts.
- The Jira scope search is always narrowed to your confirmed Jira accounts and Jira projects (an `assignee = currentUser()` is replaced; no confirmed account, no search), read page by page (`releases.jira.scope_max_pages`, default 4, resumable), every row rechecked before it is kept. The default `scope_jql` no longer names the assignee.
- UAT deployment and acceptance count only for the revision (the exact changes) now in the UAT branch, from evidence observed after it got there; earlier changes' evidence is kept as history.
- Development branches and PRs are told apart from integration and promotion ones; a development branch from `main`, `qa` or another base, and a development PR into `main` or straight into `qa` / `uat`, are flagged with the resolved release branch as the target.
- The monthly release view, overdue releases and reminders use the profile's time zone and day boundary; a cached *Ready* older than `releases.stale_hours` is shown as not ready until refreshed.
- Personal records come only from completely collected days; milestones and weekly wins say "at least" for a partial or stale count and never compare it with a record. A recorded PR approval from a disconnected or stale source becomes "check its current state", and setup and recovery come first among next steps. Profile, My progress and Health report a confirmed identity apart from whether the last read worked.
- Activity ledgers are kept per repository location (`data/activity/<folder>-<hash>.json`); a folder-name ledger is read only for the same folder and carried over. Two clones of one repository count their commits and PRs once.
- Reconciling the profile (rules version 2, once, backed up) quarantines commit records whose author can't be verified, like other archived records.
- The delivery check uses the release branch confirmed for the ticket's Jira release as its release target when release tracking is on, and checks the UAT branch when UAT is required.
- The branch guard also warns when a new ticket branch is cut from, or a PR targets, another release branch than the one confirmed for the ticket's Jira release.
- `get_alerts`, release and UAT reminders and the monthly release overview leave out tickets Jira assigns to someone else (or reassigned away from you); `get_alerts` and the dashboard's *Needs you* strip say how many they left out. The release overview counts a "your development branch" ticket only from commits authored by a confirmed email.
- The commit scan reads only the profile's repositories and rechecks each commit's author email exactly; new day and ticket commit records keep that email (`ae`, local only). PR records gain their author (`author`: id / login, no name or email). The Jira card job also asks for the assignee whenever a Jira account is confirmed.
- After an identity or scope change the next tick backs up and moves commit records no longer authored by a confirmed email to `commits_excluded` (kept and labelled, restored when they are yours again), in ticket records and in day records whose evening worklog wasn't sent, and imports the newly confirmed email's commits.

### Fixed
- `agent db-trace` with an unknown job ID ends with "no such job" instead of failing (a missing record read as empty).
- A ticket or recall request by key returned another developer's cached ticket in full (dashboard API, `get_ticket`, search, export).
- After changing or removing the Jira account, release tracking's cached "assigned to you" kept the old account's tickets yours; assignee answers are now bound to the confirmed accounts and unknown otherwise.
- A Jira scope search that returned one page, or an error object, replaced the whole scope as if complete, so tickets vanished from the month view.
- An old Jira *Accepted* status (even from a failed read) could make later UAT changes ready.
- A confirmed commit email with `+` (or other regex characters) collected nothing: git's `--author` treated it as a pattern. Author and co-author filters are now literal (`--fixed-strings`).
- Two clones of the same repository doubled commits, lines and PRs; two repositories with the same folder name shared one activity ledger.
- Adding a second account on the same host replaced the first.
- Showing emails and ids on the Profile page discarded an unsaved edit.
- Releases and Profile scrolled sideways on narrow screens.
- Ticket completions near midnight could be missed when the profile's time zone and this machine's put them on different days.
- MCP jobs on macOS and Linux read a large tool result that Claude Code saved to a file (a POSIX path); only Windows drive paths were recognised before.
- Tests no longer assume the machine's clock is UTC+05:30 (fixtures use the local timezone), and the Windows-only path-guard tests are skipped elsewhere, so CI passes on its UTC runners.
- The commit scan's `--author` pattern also matched look-alike addresses (`dev@acme.test` matched `xdev@acme.test`); every result is now rechecked exactly.
- With no `git_author_emails`, branch tracking counted every commit as yours; it is now unknown and never counted as yours (the delivery check is unchanged).
- The database workspace's start box kept an earlier kind when the address changed, and a value typed right after the page opened could be reset.
- Flowchart diagrams (a ticket's DB flow, the database graph) drew at a 300 px default width, unreadable until zoomed; they now draw at their natural size inside the pan-and-zoom view.

### Security
- With an explicit `mcp.database.scope`, the older DB map (`/api/db`, `/api/db/table`, `#/db/<table>`) shows only connections approved now: a connection removed from the scope, revoked or in a blocked environment no longer lists its tables, columns or sampled links there.

## [0.5.1] - 2026-10-25

### Added
- Briefs select up to five key queries and three context queries. Default query views keep both groups visible; short dated SQL candidates help preserve early cause evidence.

- Gzip negotiation for dashboard JSON responses, including explicit identity and HEAD handling.
- Monotonic per-step tick timings and a Health warning for background runs over 60 seconds.
- A grounded six-question summary and concrete next action alongside the preserved full brief, with a backed migration and the existing single-call budget/triggers. Jira, grouped git changes and actual verification facts win over model wording; only owner provenance overrides the cause.
- Additive record/scenario relevance, explanations and literal-query variants retain all evidence while separating core work from supporting context and noise; a backed migration covers existing tickets.
- A learning guide maps captured events, ticket knowledge, time, delivery and the interface to the project's code and documentation.

### Changed
- Ticket pages, hubs, exports and SessionStart lead with six cited answers; Full brief preserves the previous explanation behind one disclosure. Epic child rows answer the same six questions, and verification chips open recorded proof.
- Migrated tickets show capped core lists with meaningful pre-pick ordering and honest not-yet-ranked labels. Full evidence stays behind All recorded and generated companions; the dashboard loads heavy tabs, archives and hub text on demand. Global DB maps filter noise and unresolved reviews.
- The existing brief call also selects validated core query, table, API and scenario ids. DB-flow consolidation receives the problem and current cause/fix without adding a relevance model call.
- The quiet Mix dashboard has primary navigation and More pages, a Day Line and worklog ledger, ticket evidence margins, a monthly timesheet, concise Health summaries and a sticky settings review bar. Night ink is the default; saved choices remain respected. Fonts and licenses are embedded in ticket exports.

### Fixed
- Focused Epic query files, SessionStart and core API lists keep retained child evidence under the children instead of presenting it as Epic knowledge.

- Summary citations open and focus supporting query evidence even when its lazy response takes longer than one animation cycle.

- Cache empty branch commit facts and invalidate them when the remote tip moves, avoiding repeated unchanged-ticket rewrites.
- Make path verification converge with fair ticket budgets, committed-file cache priority, and terminal unknown-repo results.
- Stagger background fetches across ticks, with at most two due repositories and fair rotation after failures.
- Batch host CLI pull-request refreshes once per repository and reuse open-PR checks until due.
- Reuse one off-ticket record profile per ticket during merges and migrations, retaining self-evidence exclusion.
- Six-question summaries show the newest logical changes and count earlier groups; fallback unknowns prioritize current blockers, questions and risks while preserving grounded model choices first.
- Ticket change facts group cherry-picked copies by delivery patch id and preserve old SHA citation aliases; stash snapshots are excluded from commit capture and summary changes.
- Focused hubs retain labelled title hints and core scenario effects; SessionStart retains the core DB summary and recorded query companions show sent/raw provenance.
- Ordinary owner notes beginning with keep/move and unresolved review commands remain inbox notes; only successfully resolved commands are consumed.
- Record review flags appear in Needs review with copyable inbox keep/move commands for query ids, table keys and API keys; moves copy additively and archive the original.
- K8 reviews queries, tables and APIs as well as findings, preserving records and owner decisions; existing tickets receive flags through a backed-up migration.
- Multi-ticket prompts prefer a named work-branch key, retaining first-own-words and last-breadcrumb behavior otherwise. Configured shared hotfix bases remain excluded from branch attribution.
- Follow-ups continue the immediately previous turn within thirty minutes: notifications inherit any source, while unnamed typed prompts of at most twelve words inherit only an own-words chain. Branch-decided questions end that chain; tools do not renew its window.
- Queries, tables, APIs and files follow their own turn and carry their own timestamp, with trusted raw/SQL times preferred over model or chunk times.
- Parallel tickets use separate Day Line tracks; Jira entries without a start time remain in the ledger with an explanation.
- Older media-query APIs keep appearance setup working, including saved density and motion choices.
- Finding evidence no longer creates repeated landmarks, More references an existing menu, and j/k opens the ticket switcher before moving visible focus.
- Printed dashboard pages and standalone exports force light colors so ink stays visible when backgrounds are omitted, including before the appearance script runs.
- Ticket Overview renders delivery alerts and their accessible alert region once.
- Supersession skips a final singleton when no comparison context fits, avoiding a model call that cannot supersede anything.
- Rebuild and interrupted migration retries do not duplicate archived history versions.
- Brief rendering reads passing evidence directly and retains older passing-test citations beyond the recent-facts window.
- Rebuild restoration unions prior and re-extracted histories, preserving both through compaction.
- Terse re-mentions preserve richer explanations and do not promote confidence. Identical updates are no-ops; brief freshness ignores whitespace and case.
- Item history uses content deduplication, chronological snapshots without evidence, and a five-version inline bound. Older versions remain in an additive archive; existing data is backed up before migration.
- Extracted notes accept corrections; only inbox/user provenance protects owner wording. Identical owner-note retries do not count as updates, and evidence is capped at ten.
- Recompute Jira-only verification in both directions when status or configuration changes.
- Resolve an exact current-item citation with an item: prefix while rejecting unknown or historical ids.
- Keep dashboard activity fixtures deterministic around midnight.
- Wrap long brief method names and owner corrections on phones, keep ticket actions below the heading, and lead with generated content without repeating the legacy summary.


### Security
- Allow guarded names-only `ls-tree` reads for path verification; reject output-file and repository-redirect options. Document existing `ls-files` reads alongside the safety red-team coverage.

### Migration
- Backed `kb51-record-review`, `kb51-relevance` and `kb51-summary` steps add review/relevance fields and six-section summaries while preserving canonical evidence and the previous brief.
- `kb51-record-provenance` backs up tickets/catalog before marking unknown historical origins as legacy, without moving records or inventing times.
- `kb51-history-compact` backs up canonical tickets and existing history archives, then retains the first and newest four snapshots inline. Older versions remain in additive, content-deduplicated `data/history/<KEY>.jsonl` files.

## [0.5.0] - 2026-10-24

Knowledge you can trust, and a one-minute brief per ticket. Work is filed under the ticket you name, old conclusions
are superseded instead of piling up, file paths and queries are checked against what really happened, time is counted
once, and every ticket page opens on a short, evidenced brief. Includes a data migration (backed up first).

### Added
- **Ticket brief.** Each ticket gets a short brief (`tk["brief"]`, `chitragupta/brief.py`): Root cause (or "Why this
  change" for a Story or Task), Helpful findings, How it works today, Proposed fix, Fixes made, How it works after the
  fix and Possible cons (*Recorded* or *Suggested*), about 400 words. One JSON-schema model call (`models.brief`, else
  `models.consolidate`) over the ticket's current items and deterministic facts, never raw events. Every claim must
  cite an evidence id (an item, `commit:`, `pr:`, `jira:`, `query:`, `table:`, `replay:`, `test:`); claims that cite
  nothing, a missing or superseded id, or a path, table, endpoint or class the ticket's verified records don't contain
  are dropped and listed. "Fixes made" and the statuses come from git, PR and Jira data, never from model text. Your
  inbox correction (`ABC-1001: root cause: …`, `fix: …`, `cons: …`) replaces the model's wording and survives
  regeneration. Written at day close when its inputs changed, by `/cg:ticket <KEY> --brief`, and by the dashboard's
  **Refresh brief** (new allowlisted action `brief-refresh`); "New findings since …" shows when it is out of date.
- The ticket page, the hub `README.md`, the single-file export, the SessionStart context and the MCP server's
  `get_ticket` (new section `brief`) lead with the brief; everything extracted stays one click away under
  *All findings*. An Epic (any `jira.parent_issue_types`) gets no brief: its page lists its child tickets.
  `docs/design.md` documents the dashboard's tokens and the brief's components.
- **`agent rebuild <KEY...> | --all`** rebuilds tickets' knowledge from the raw events on disk under the current rules.
  `--dry-run` prices it from the spend ledger and writes nothing; a real run takes the agent lock, refuses over
  `rebuild.cap_usd`, backs up first, archives the old extracted items (never deletes them; your notes stay current),
  re-extracts, recomputes minutes (keeping `minutes_before_rebuild`), runs supersession and the brief, and re-renders
  hubs and INDEX. Daily files are not touched.
- **Model spend ledger and daily cap.** Every internal model call records tokens and cost per day and purpose
  (`health.model_usage`). `budget.model_daily_usd` ($3) gates supersession and briefs (never extraction);
  `brief.daily_cap` (8). Health, doctor and the dashboard show today's spend against the cap. `models.*` accept
  explicit model ids.
- Extraction inputs for the brief: raw line numbers (items keep `ref: raw/<day>/<session>.jsonl:<line>`), how-it-works
  `phase` (before / after / both), fix `state` (proposed / applied when an edit or commit touches a file it names), a
  `risk` item kind, deterministic test-run records, and the Jira card's description and last 10 comments (redacted).
- `jira.parent_issue_types` (Epic, Initiative), `turn_tail_minutes`, `idle_minutes`, `rebuild.*` settings.

### Changed
- **Ticket attribution (K1, K2).** Each turn's ticket is decided once, for time and knowledge alike: the ticket named
  in the prompt (or a pasted Jira title) → the work branch of the session's own repo (never release/, environment or
  base branches) → the last ticket named in the session. Raw events record `ticket_src`. A pasted breadcrumb gives its
  last id; an id typed in your own words beats one in pasted text; a parent issue never receives time or items.
- **Time (K10).** Minutes are turn intervals (prompt → last event of the turn, + `turn_tail_minutes` 5, split at
  `idle_minutes` 15), counted once across parallel sessions and split between their tickets. Session start/end events
  no longer count; commits and Bruno runs count as the 15 minutes before them; Bruno file times count only today.
- **Supersession (K3).** At day close one per-ticket call (budget-gated) marks older root causes, decisions and
  findings on the same subject as superseded (kept, collapsed, linked to their replacement); text is never rewritten
  and your notes are never superseded. Git-action TODOs (rebase, push, open a PR, merge, cherry-pick) close from
  branch and PR data. The extractor's "already recorded" list is split per ticket and refreshed per chunk.
- **Titles and status (K4, K9).** A title comes only from the Jira card or you; guesses are kept as a labelled hint
  and the key is shown until then. The Jira status and the inferred status are stored and shown apart. A delivery
  stage computed from branch and PR data leads the hub, dashboard and SessionStart context; a TL;DR sentence that
  contradicts it is marked outdated.
- **Verified specifics (K6).** Changed files come only from edits and commits; other paths are checked with read-only
  `git rev-parse <sha>:<path>` and hidden until verified. `queries.md` lists only SQL that was actually sent, each
  with its raw line; SQL that was only mentioned stays in the data under *Not run*.
- **One record per thing (K7).** APIs (method + path template), tables (schema-qualified), queries (normalised SQL) and
  files are deduplicated; merged records keep every source and old ids as aliases; one Code map.
- **Off-ticket items (K8)** are flagged under *Needs review*, never moved or deleted; inbox `KEY: keep <id>` /
  `KEY: move <id> OTHER` resolve them (a move copies and archives).
- **Jira cards (K5)** are fetched for every ticket active in the last 7 days whose card is missing or stale.
- **Replay safety (K11).** Steps that change a shared record are flagged in `requests.md` and need `--yes` in
  `replay.sh` outside local; a restore step only when the before-state was captured; repeat steps get their own
  `.bru` so `bru run` matches `replay.sh`.
- Schema cards (O2): writer detection is one ordered, schema-aware catalog query per table; a routine is a writer only
  when its source writes the table; known writers are never dropped by a failed or empty run.
- Raw capture older than `raw_retention_days` is pruned once processed on every install, not only after a push (O7).

### Fixed
- The home folder itself is captured time-only (O1); raw events from folders that are now ignored are never
  extracted (O5); extraction state survives copying or moving the data home (O4).
- A privacy check that returns unknown now pauses the push and says so, as `docs/privacy.md` promised (O6).
- Doctor and Health show the security log's counts and layer breakdown from the same window, with other plugins'
  entries apart (O3).
- `docs/architecture.md` says what uninstall removes and keeps (O9).

### Migration
Forward-only steps, each backing up what it changes to `.worklog/backups/chitragupta-<step>-<time>/` first, run by
the next tick or `migrate`: `raw-relative-keys`, `kb5-db-schema-writers`, `kb5-dedupe-keys`, `kb5-title-status`,
`kb5-paths-verified`, `kb5-queries-sent`, `kb5-todo-objects`, `kb5-schema-version` (`data/meta.json` 4 → 5). Nothing
is deleted. Existing hubs keep their old content until you run `agent rebuild`.

## [0.4.1] - 2026-10-20

Fixes from the end-to-end audit of 19 Oct: the `/cg:` guard's scope, read-only gaps in the query and command guards,
capture leaks from dev folders, MCP budget and status, and run records.

### Security
- Query guard: comments and literals are read in one pass, and syntax that SQL dialects read differently is refused
  instead of guessed (MySQL `/*! */` and `/*M! */`, nested comments, a backslash before a closing quote, dollar
  quoting, quotes inside `[brackets]`, `#` or `--` without a space before a quote, bracket or `;` on the same line).
  `-- ` comments end at CR or LF.
- Query guard: catalog reads skip the row limit only when every FROM / JOIN / APPLY source is a catalog object.
- MCP guard: with `connections` configured, every database tool call names exactly one allowed connection (no fallback
  to the server's default); routing arguments (env, server, database …) must name an allowed one too. Exempt tools
  are the explicit `connectionless` list in allow.json (default whoami, list_connections); a query tool never is.
- Command guard: internal `claude` calls need `-p` / `--print` as the first argument.
- Slack: the sender always runs with `--strict-mcp-config` and only the Slack server, in `local` mode too (the
  local-scope definition is passed as is; no token is copied); the command guard no longer exempts the sender folder.

### Fixed
- `/cg:` session guard acts only for the prompt that ran the `/cg:` command. A synchronous `UserPromptExpansion` hook,
  matched to the `/cg:` command names only, records that prompt's `prompt_id`, and the guard compares it with each
  tool call's `prompt_id`. Your next prompt, an interrupted (Esc) command or a resumed session is no longer blocked.
  The transcript fallback and the UserPromptSubmit mark are gone. With no `prompt_id`, the guard does not act.
- The `/cg:` skills' guard hook no longer uses `onFailure: block`, and `run.py safety session` exits 0 when the
  package can't load, so a broken install never blocks your session. Internal calls' guard still fails closed.
- Other plugins' MCP tools called during a `/cg:` command are still denied ("not a Chitragupta tool; skip this call
  and don't retry it"), but logged with `"category": "other-plugin"` and not counted as blocks on Health, in
  `/cg:doctor` or by `get_alerts`.
- Query guard no longer over-blocks reads: a query tool's own `limit` (number or digit string, 1..max_rows) caps the
  rows so the statement needs no TOP / LIMIT; a SELECT without FROM needs no limit; a SQL call with a `filter`
  argument isn't sent to the MongoDB check; a select-list column named `copy` passes.
- Capture: `.worklog-ignore` now covers every folder below it, up to your home folder, so a repo nested inside an
  ignored checkout is no longer captured.
- Ticket prefixes and watched repos are learned only from captured work: never from folders outside the capture
  scope, ignored folders, the system temp folder or Chitragupta's own folders.
- The transcript safety net applies the hooks' capture rules to every message's folder (time-only in the data home,
  nothing in excluded, ignored or Chitragupta folders) and recovers full content only inside a git repo or an include
  path, so home-folder sessions no longer appear under "Other work" through it.
- Artifacts are never filed from ignored folders, the data home, the runtime folder or the plugin.
- The configured example ticket (`render.example_ticket`, `jira_worklog.example_ticket`) is never detected as a
  ticket, never gets time in the evening worklog, a hub or a Jira call.
- MCP jobs: a daily budget unit is counted only when a job made at least one MCP tool call; jobs that made none are
  counted apart under their own cap. While a server is known unreachable or signed out, background Jira/database jobs
  wait, with one probe job at most every 2 hours, and one failed job stops that server's other jobs in the same run.
- Evening worklog: a retry after a failed Slack send is recorded as `retry` and reuses the Jira facts fetched in the
  last 30 minutes instead of reading Jira again.
- MCP status: "unreachable" (was "offline") and "signed out" are told apart and keep the check's error text and
  time; health keeps `mcp.offline` per server only, adds `mcp.server_state` and `mcp.job_errors`, and the next job
  that reaches a server clears its offline/skip marks. Older status caches and health files still read.
- Jira allowlist: the entry is filed under `mcp.jira.server` and refreshed from the code daily, so a renamed Jira
  server works and new read tools reach existing installs. `get_write_request` is no longer listed as a database read.
- MCP jobs: a large tool result saved to a file is used even when its delete is refused.
- `/cg:check` says "Fetched" only for repos it actually fetched; the CLI help lists `check` among the commands that
  write (Chitragupta's own branch data). The data home's README says only `daily/` is pushed and QA values may stay
  local. Stale docs corrected (branch-tracking limits, dashboard write actions, install requirements).

### Added
- `placeholder_tickets` (default `[]`): more example ticket keys that are never treated as tickets.
- `/cg:` commands may use Chitragupta's own read-only MCP tools (`mcp__plugin_cg_chitragupta__*`) without an
  allow.json entry.
- Background-run records in `.worklog/logs/ticks.jsonl` (ok, error, skipped-busy, skipped-upgrade, duration; last
  50), and a warning on SessionStart, `/cg:doctor`, Health and `get_alerts` when hooks recorded events in the last
  hour but no background run succeeded for over 30 minutes.
- security.log: timestamps carry the local UTC offset (older lines still read), and the caller is taken from the
  stack when the code doesn't name one.

### Changed
- A Slack send that makes no call now says whether the Slack server connected and whether the send tool loaded.
- Contributor rule 1 has one documented exception: the synchronous `UserPromptExpansion` hook for `/cg:` commands.

### Internal
- tests/support.py: the restore runs as the last cleanup; the whole run gets a sandbox user folder; leftover temp
  folders fail the test.

## [0.4.0] - 2026-10-18

### Added
- **Settings page with a single config write path.** Every setting the dashboard may change, with validation shared by page and server, a review (now → after saving), history in `settings-history.jsonl` and undo; locked items are shown only. `configstore.py` is now the one way config changes (setup, the engine and the dashboard), with a lock, a backup and history; the engine saves only the keys it changed.
- **Live MCP status** on Health and Settings: Check now, an automatic check when the page opens (at most every 5 minutes), the same code as `/cg:doctor`, shown next to the last background job's view.
- **Past days:** `#/day/<date>` shows the message as sent with its send history, the day's branch and PR events and its tickets' alerts, with a date picker; `/cg:dashboard day today|yesterday|-N|YYYY-MM-DD`.
- **Dashboard write protection:** an allowlist of write routes, each checked for Host, Origin, a per-start page token, JSON, size and rate. First actions: pause/resume capture and the live MCP check.
- **More settings:** on/off switches for Jira ticket cards and evening facts, the QA trace, the weekly link map, the daily push, request curation and artifacts (all on unless switched off, so existing setups don't change); per repo, the base branch names, the base relations (with *Detect from the repo*) and the PR source.
- **Today shows the exact 20:00 message:** the preview is the sender's own builder, with "Jira data as of …", lines marked *condensed at 20:00*, and **Refresh from Jira** / **Preview exactly** (within the daily MCP budget; can be hidden in Settings). A sent day has **Send again**, and its send history says when Slack was off or not connected.
- **Health shows the search index** (entries, build and update times) with **Rebuild index**.
- **Search page filters:** ticket, repo and date range (kept in the address); repo chips on results; tables and DB links open in the DB map.
- **Mark a day from the Timesheet page** (leave, half day, holiday, extra workday, or remove the mark), and **`clear: <day>`** in `inbox.md` / `/cg:log` to undo a mark.
- **Share from the dashboard and read your team's notes:** a ticket's **Share…** dialog (preview, then share), the Team notes page (`#/team`), and Settings for share targets, level and your name. Settings and Health show the background job for this OS with **Repair**, and Health lists each repo's PR source and last refresh.
- **DB map page** (`#/db`): databases → schemas → tables in the side list, with search; per table its columns (type, keys, personal-data flag), its links with how well each was verified in QA (verified, likely or not verified, with the sampled-row counts), who reads and writes it, its tickets and saved queries, and a direct or two-hop neighbourhood diagram with a table version. The whole map is drawn only on request.
- **Search index** ([docs/search.md](docs/search.md)): one persistent SQLite index (`.worklog\cache\search.sqlite`) for the dashboard, `/cg:search` and the MCP server. It now also covers saved and captured requests, branches, PRs and DB links; each result names the data-home file to read. Updated incrementally after every render (by content hash), rebuilt on a schema change or with `/cg:search --rebuild`. Filters by type, ticket, repo and date range (`/api/search?q=&type=&ticket=&repo=&from=&to=&limit=`).
- **`/cg:search <words> [--rebuild]`**: the top results with the file to read for each.
- **Read-only MCP server** (`chitragupta`, started from `bin/cg-mcp`): 8 tools (`search`, `get_ticket`, `get_day`, `get_timesheet`, `get_branch_status`, `get_db_table`, `list_tickets`, `get_alerts`) answer in compact Markdown with file paths, at most 8,000 characters per page. The recall skill uses them before reading files. Chitragupta's own background calls switch the plugin off. See [docs/mcp.md](docs/mcp.md).
- **PR data through a Git host's read-only MCP server** (Azure DevOps, GitHub) when the host CLI isn't installed: `/cg:setup use-git-host <server>` records it and allows only that provider's classified PR and branch read tools; one budgeted job per repo per refresh; `branching.repos.<repo>.pr_source` takes `auto`, `cli`, `mcp` or `git`; Health and Settings show each repo's PR source and its last refresh.
- **The background run on macOS and Linux** ([docs/scheduling.md](docs/scheduling.md)): a launchd LaunchAgent on macOS, a systemd user timer on Linux (catch-up after sleep), and one marked crontab line where systemd user units aren't available, behind one interface with Windows' Task Scheduler task. Setup registers it, `setup scheduler [--repair]` shows and repairs it, doctor reports whether it is current, uninstall removes it. The command guard allows `launchctl`, `systemctl --user` and `crontab` for Chitragupta's own job only; a crontab change must leave every other line as it was. The hooks still start with `py -3` until the `bin/cg-hook` launcher is switched in.
- **Team sharing** ([docs/sharing.md](docs/sharing.md)): `/cg:share <KEY>` previews the sections you pick at the `team` (default) or `public` level, with what each section loses, then writes a bundle (`README.md` + `ticket.html`) to a share folder or a team Git repo. Nothing is written when the deny-list or secret scan finds anything. A git target commits and pushes `shares/` only, never forced, never rewriting history. `--notes` lists your team's bundles. `cli ticket --export --mode team`.

### Changed
- **The worklog preview is the 20:00 message.** One builder makes the message for the sender and every preview (`/cg:today`, `agent worklog-show`): Jira comments, time already in Jira subtracted, condensed descriptions, closing note, delivery check, correction header. A preview uses the last Jira data ("Jira data as of HH:MM") and cached condensed lines, marks lines still "condensed at 20:00", and calls neither Jira nor the model. `worklog-show --jira` refreshes the Jira data (one read job) and `--exact` condenses now, both within the daily MCP budget ([docs/configuration.md](docs/configuration.md)).
- **Calendar marks count every copy, like `resend:`** (mark, clear, mark again works), and a day keeps only its newest mark. `time:` lines are still read once.
- **`resend:` can be repeated.** Every new copy of a `resend:` line sends the day again (other inbox lines are still read once); `/cg:log resend: <day>` always adds one. Each send, resends included, is kept in the day's history. Migration `inbox-counts` converts the inbox state, backing up `state.json` first.

### Fixed
- The path guard could refuse a write in the data home on Windows when another thread was deleting a file there at the same moment (Windows resolves such a file into NTFS's `$Deleted` folder); it now judges the file by its folder.
- Ticket exports are smaller: pages an export never shows are left out (about 170 KB instead of 310 KB without diagrams).
- The date pickers (Today's "Go to a day", the Timesheet month) now show the focus ring on each part, including the browser's calendar button.
- `agent worklog-show` could make a model call while labelled read-only.
- GitHub and GitLab repos passed the local folder to `gh` / `glab --repo` instead of `owner/repo`; the host path is now kept apart (`remote_path` in `repo.json`).
- A shareable export kept the ticket README's "My notes"; every shared level now removes them.

### Security
- The path guard opens SQLite files only through `paths.sqlite_connect` (write roots checked, `ATTACH` and `VACUUM INTO` refused); the static check rejects any other `sqlite3.connect` of a file.

## [0.3.0] - 2026-10-18

### Security
- **Chitragupta only reads, enforced in code** ([docs/safety.md](docs/safety.md)). A new package, `chitragupta/safety/`, is the only code that starts a process, changes a file or opens a network connection, and nothing turns it off:
  - **Command guard:** every process goes through `run(argv, purpose)` with an allowlist per purpose. Work-repo git is read-only (rule 2) and hardened so a repo's own config can't make a read run a program (pager, external diff, textconv, fsmonitor, `ext::`, hooks). `fetch` updates only `refs/remotes/<remote>/*`, writes no `FETCH_HEAD`, and is skipped while git holds a lock. `gh` / `glab` do list and view only, `api` with GET only. `az` gets a five-command allowlist with `--output json`. The data-home sync never forces a push and stages only the push paths.
  - **Path guard:** writes only under Chitragupta's own roots (the full list is in the docs). `..`, UNC and device paths, alternate data streams and junctions out of a root are refused.
  - **Query guard:** one classifier for every statement, with Unicode look-alikes and zero-width tricks normalised first. Newly refused: `EXPLAIN ANALYZE`, `pg_try_advisory_*`, `lo_*` and more side-effect functions.
  - **MCP tool guard:** read tools from `allow.json` only, plus a floor the allowlist can't lift (a tool named like a write is never a read). Slack can send only to your own user ID: no threads, drafts, files or scheduling, at most 8,000 characters.
  - **Internal calls:** one builder for every `claude -p`. No built-in tools, an explicit `--allowedTools`, `--permission-mode dontAsk --permission-prompts none`, only the job's MCP server, the sandbox folder, and a PreToolUse guard with `onFailure: block`, so a guard error denies the call. Needs Claude Code 2.1.295 or newer.
  - **`/cg:` commands:** each skill registers a fail-closed session guard. While a `/cg:` command runs, only read tools and Chitragupta's own helper pass. Outside one, your own work is never blocked.
  - **Violations:** every block goes to `%USERPROFILE%\.chitragupta\logs\security.log`. It is counted on Health and reported by `/cg:doctor`, which now shows **Safety: enforced**.
- The MCP guard used to fail open: a crash let the tool call through. It now denies.
- The Slack sender had no tool guard (hooks were off). It now has one, with the recipient checked in code.

### Added
- **Dashboard 2.0, read side** ([docs/dashboard.md](docs/dashboard.md)): a new look and layout (navigation, a side list per page, the page), live updates, and these pages:
  - **Today**: time against the day's target, the day lane by lane per ticket with commits, delivery alerts across all tickets, tonight's Jira entries with a copy button per field; **past days** at `#/day/<date>`
  - **Tickets**: filter by text, status, repo, alerts and last active; sort any column. **Ticket**: a header that stays in view and tabs (Overview, Branches & PRs, DB flow, Requests, Queries, Artifacts, Timeline, Notes)
  - **Timesheet**: a month calendar shaded against each day's target with leave, half days, holidays and extra workdays, weekly bars, a day panel, hours per ticket and CSV
  - **Knowledge**: the DB map (zoom, pan, links verified by the QA link map), the API catalog and integrations
  - **Search** over tickets, findings, queries, APIs, tables, artifacts and daily notes; **Setup** (the doctor checks as a checklist with the fix for each); **Settings** (theme, density, motion)
  - **Command palette** (Ctrl+K) and **keyboard shortcuts** (`?` lists them)
  - Health adds the scheduled task, MCP calls blocked by the read-only guard, each MCP server's state from the last `claude mcp list`, and *Copy diagnostics*
- **Open it like an app:** `/cg:dashboard [day|ticket|page]` now opens the page in your browser; setup adds a **Start menu** shortcut (`dashboard shortcut --desktop` adds one to the Desktop); Chrome and Edge can install it as an app with its own window (web app manifest; no offline copy of your data).
- **Accessibility:** WCAG 2.2 AA, checked with axe on every page in both themes; skip link, landmarks, visible focus, WAI-ARIA tabs, dialogs, combobox and live region; text or table versions of every chart and diagram; status never shown by colour alone.
- New read-only endpoints: `/api/day/<date>`, `/api/calendar`, `/api/knowledge`, `/api/search` (in-memory SQLite FTS5, or a plain scan), `/api/setup`, `/api/events` (Server-Sent Events). `/api/tickets` adds alerts and branches, `/api/tickets/<KEY>` the README, `/api/status` the cached MCP status and search stats.
- `scripts/ui/`: browser checks on a synthetic home (axe, keyboard, palette, layouts, no outgoing requests).
- **Base relations** (`branching.repos.<repo>.relations`: `cut_from`, `merges_into`, `syncs_from`): the branch graph draws bases from their real fork points and the merges between them; missing delivery cells say how the change will arrive (verdicts unchanged). `cli relations detect` proposes them from local refs (read-only), `cli relations set` saves them.

### Changed
- `setup add-slack` prints the `claude mcp add --scope local …` command for you to run. Chitragupta never writes Claude Code's settings (`~/.claude.json`).
- The recall skill no longer runs `replay.sh` itself (it sends real requests); it shows you the command.
- `replay.sh` and `bruenv` keep their temp files in `<home>/.worklog/tmp` (pruned after two days) instead of the system temp folder.
- New settings: `git.allow_fetch` (default `true`), `mcp.database.read_only_login` (Health warns until it's `true`).
- `mermaid_check` no longer runs `mmdc`.
- The page is now ES modules under `chitragupta/dashboard/app/` with a vendored Preact (MIT), and a stricter Content-Security-Policy: no inline script at all. `page.html` is gone.
- A ticket export is the new page with its scripts and styles inlined; it keeps the tabs, opens offline and carries its own CSP that blocks every request.
- The dashboard still writes nothing: settings and actions come in the next update.

### Removed
- `CHITRAGUPTA_GUARD_ALLOW` (it pointed the guard at another allowlist).

### Fixed
- Health read an MCP status field nothing wrote; it now reads the cached `claude mcp list` result.
- Ticket page: the DB-flow tables can be scrolled from the keyboard, and dark mode meets contrast everywhere.

## [0.2.1] - 2026-10-18

### Fixed
- The evening Jira worklog crashed while composing a weekend or holiday with only short stretches of ticket time: every block rounded below one 30-minute step, and the empty entry table failed. It now reports that there is nothing to log for that day.

## [0.2.0] - 2026-10-17

### Added
- **Branch tracking per ticket** ([docs/branch-tracking.md](docs/branch-tracking.md)). For every ticket: its branches and the parent each came from (captured command, reflog, or inferred and labelled), its commits, its PRs (source → target, state, review, merge), and a delivery check of every commit against every branch the repo's strategy requires (in target · same change · via squash PR · PR open · missing · reverted · check by hand). No model calls.
  - **Strategies are config:** `release-then-qa`, `qa-only` and `qa-cherry-pick` built in, per-repo base names, per-ticket rules (for example by Jira parent), and `ignore_tickets`.
  - **Alerts:**
    - commits pushed after their PR merged, or in one target but not another
    - commits only on an abandoned branch
    - a wrong parent, or a PR into an unexpected base (with the commits it would carry)
    - unpushed commits, changed-patch cherry-picks, stale or approved-but-unmerged PRs
  - **PR data:** from `gh`, `glab` or `az repos` with the CLI's own sign-in; without one, from the PR merge commits on the base branches.
  - **Work repos are read-only:** all git goes through one allowlisted wrapper (`gitro`), with a unit test that scans for mutating calls. `git fetch` only updates remote-tracking refs, never prunes, and waits out git lock files.
- **Where it shows:**
  - the dashboard ticket page (alert banner, graph, delivery matrix, branches and PRs tables) and the ticket README
  - one line at session start for a ticket with alerts
  - a `Delivery check` block after the closing note of the 20:00 Slack message (same send, Jira entries unchanged)
  - one summary line per ticket in the daily file
  - the recall skill
- **Guard:** a PreToolUse hook warns (or asks, with `branching.guard_mode: ask`) when Claude Code creates a branch from a parent, or a PR into a base, that doesn't fit the ticket's strategy. It fails open and finishes in well under 200 ms.
- **Commands:**
  - `/cg:branches <KEY>`
  - `/cg:check [KEY]` (fetch and refresh now)
  - `/cg:branch link|unlink|abandon|restore|strategy` (one `inbox.md` line each)
  - `/cg:ticket <KEY> --export [--mode shareable]`: the whole ticket page as one self-contained HTML file
- **Migration `branch-tracking`** (`schema_version` 4). It backs up first, seeds `data/git/<repo>/` from `data/branches.json` and the current reflogs, and adds `"branching"` to the config. The tick runs pending migrations itself.

### Changed
- `knowledge/branches.md` shows parent, unpushed commits and where each branch lives. Delivery moved to each ticket's page.
- Setup records the paths of `gh`, `glab` and `az` when found.

### Removed
- `branch_fetch` (it ran `git fetch --prune`). Fetching is now `branching.fetch`, and it never prunes.

## [0.1.0] - unreleased

The first release. It takes an existing standalone worklog engine and makes it the `cg` Claude Code plugin, with a read-only dashboard and a first run that works with or without Slack and Jira.

### Added
- **The `cg` plugin, Chitragupta.**
  - Manifests and a marketplace (`chitragupta`) for the one-command install: `claude plugin install cg --marketplace omkarjadhav-10/chitragupta`.
  - Hooks for SessionStart (sync), UserPromptSubmit, PostToolUse, Stop and SessionEnd (async). They run through `hooks/run.py`, and every hook fails open.
- **The engine, as the `chitragupta` package.** It is ported with parity: on a copy of a live data home, the old and new engines produced 397 of 404 files byte-identical, and the 7 differences were justified. The package covers:
  - capture
  - the background tick
  - extraction and consolidation
  - daily notes and ticket notes
  - the knowledge base
  - saved and replayable requests (Bruno, `requests.md`, `replay.sh`)
  - DB flows with Mermaid
  - artifacts
  - redaction (`local` / `secrets` / `public`)
  - allowlisted git push with a private-repo check
  - the 20:00 Jira worklog with Slack sending
  - read-only Jira and database-MCP jobs behind a guard
  - the nightly backup
- **Commands:** `/cg:today`, `/cg:ticket`, `/cg:timesheet`, `/cg:trace`, `/cg:log`, `/cg:pause`, `/cg:dashboard`, `/cg:setup` and `/cg:doctor`. They are explicit-only and backed by a read-only `cli` module; only `log` and `pause` write anything.
- **The `chitragupta` recall skill.** Claude invokes it on its own. Setup installs it to `~/.claude/skills/chitragupta/`, along with a CLAUDE.md block between `<!-- chitragupta:start -->` and `<!-- chitragupta:end -->`.
- **`/cg:setup`** (`setup check|apply|mcp-status|add-slack|slack-user|slack-test|use-database|reminders`).
  - It is idempotent and never changes recorded data.
  - It checks requirements and detects ticket prefixes, repos and Bruno collections from recent sessions.
  - It merges config without dropping keys.
  - It installs the runtime, the `Chitragupta` scheduled task (falling back to the Startup folder), the recall skill and the CLAUDE.md block.
  - It shows the Slack, Jira and database MCP status.
- **`/cg:doctor`.** It diagnoses only and never repairs. It checks Python, git, `claude`, the data home, config, hooks, the last tick, the last push, the runtime, the task, the recall skill, the CLAUDE.md block, the MCP status and recent errors.
- **A stable runtime** at `%USERPROFILE%\.chitragupta\runtime\<version>`, with `current` and `run.py`. It outlives plugin updates and is refreshed atomically. The newest two versions are kept, and it never downgrades.
- **SessionStart maintenance.** A detached, throttled process that refreshes the runtime, keeps the dashboard running and refreshes the MCP status cache.
- **First-run behaviour.** Until setup has run, SessionStart shows one line, *Chitragupta isn't set up yet — run /cg:setup to finish.*, and records nothing.
- **A read-only dashboard** on `127.0.0.1:7419` with Today, Tickets, Timesheet (with CSV) and Health pages.
  - Its security: Host and Origin checks, GET/HEAD only, no CORS, a strict CSP and a token-guarded shutdown.
  - Mermaid 11.17.2 is vendored. The dashboard autostarts and is replaced when the version changes.
- **Working without MCPs.**
  - **Without Slack**, the evening worklog is composed and saved in the daily note and `data/timesheets/` ("saved here, Slack isn't connected"), and Health reports Slack as not connected.
  - **Without Jira**, ticket titles come from branch names.
  - **Without a database MCP**, DB flows come only from sessions.
- **A weekly reminder** to connect Slack or Jira, with an off switch: `setup reminders off`, or `reminders.mcp: false`.
- **Database MCP wiring by config.** `setup use-database <server>` chooses the server, and `mcp.database.tools` maps its tool names. `mcp.database.label` and `dbflow.sources_label` set the label text in rendered notes.
- **Config keys:**
  - `jira_worklog.slack.enabled`
  - `jira_worklog.slack.server.{url,client_id,callback_port}`
  - `dashboard.{port,autostart}`
  - `render.example_ticket`
- **Environment variables:**
  - `CHITRAGUPTA_HOME`, `CHITRAGUPTA_INTERNAL` and `CHITRAGUPTA_USER_DIR`. The legacy `WORKLOG_*` names are read as a fallback.
  - `CHITRAGUPTA_CLAUDE_DIR`, `CHITRAGUPTA_DASHBOARD`, `CHITRAGUPTA_DASHBOARD_PORT`, `CHITRAGUPTA_NO_MAINTENANCE` and `CHITRAGUPTA_NO_TASK`.
- **Prompt overrides.** A file in `<home>/.worklog/prompts/` wins over the packaged prompt of the same name.
- **`uninstall`.** It removes the task, runtime, recall skill, CLAUDE.md block and home pointer, and keeps all data.
- **Developer tooling:**
  - `scripts/sync_dev_home.py` (dev data home)
  - `scripts/parity.py` (parity harness)
  - opt-in end-to-end scripts (`CHITRAGUPTA_E2E=1`)
  - a deny-list and secret scan, with a pre-commit hook
  - `scripts/bump_version.py`
  - `scripts/cutover.py`, which moves from a legacy worklog engine with a one-command rollback
  - CI on Windows and Ubuntu with Python 3.10–3.12
- **Docs:** install, configuration, privacy, dashboard, architecture, development and roadmap.

### Changed
- **The config key for the database MCP** is now `mcp.database`. A forward migration with a backup first moves the old key, the health keys and the job names.
- **MCP jobs are off until configured** (`mcp.jira.enabled`, `mcp.database.enabled` + `server`). Earlier they defaulted to on.
- **The guard files** (`.worklog/mcp/allow.json` and `readonly-settings.json`) are written only when an MCP job can run. A job never runs without them.
- **Persisted commands use the stable launcher.** The scheduled task, the data home's pre-commit hook, the MCP guard and `replay.sh` call `~/.chitragupta/runtime/run.py`, not a versioned plugin path.
- **The scheduled task** is now named `Chitragupta`. `agent loop` (the Startup-folder fallback) is single-instance.
- **`CHITRAGUPTA_NO_MCP_JOBS`** is now respected by forced ticks too. The nightly backup no longer depends on it.
- **`migrate` takes the agent lock.** It exits 3 ("busy, retry") instead of racing a running tick.
- **The data home's `.worklog/README.md`** now describes the plugin, its commands, and how it behaves without Slack or Jira.
- **No company-specific values in code.** Examples, labels, hosts and email filters now come from config.

### Fixed
- **Finding `claude` for the scheduled task.** The task now finds `claude` without a shell `PATH`. It checks the native install, the fnm default alias, nvm-windows and npm global. It resolves `fnm_multishells` paths, and setup records a stable `paths.claude`, replacing one that has vanished. Doctor flags a shell-only path.
- **Slack sign-in failing** with "does not support dynamic client registration". `setup add-slack` now always passes Slack's published client id for Claude, with callback port 3118.
- **Lock races** in `agent loop`, in `worklog-show --jira` (which now takes the agent lock) and in `migrate`.
- **Without Slack,** the evening worklog no longer retries and warns four times. It is saved locally, with a "not connected" status.
- **Shared nested defaults.** Config defaults are deep-copied, so changing one config no longer changes the defaults for the whole process.
- **The MCP guard's log** now goes to the data home's `logs/` folder instead of the package folder.
- **CI-only failures:**
  - a time-zone-dependent Jira-facts fixture
  - the pre-commit hook's file mode
  - one-word HTTP/0.9 requests on Python < 3.13
  - dashboard binds on POSIX (`SO_REUSEADDR` plus a 3-second bind retry, including in the test stub)
