# Configuration

Chitragupta's settings live in one file, `<data home>\.worklog\config.json`. Setup writes it. After that you can edit it by hand: the background tick and the hooks read it again each time they run.

Any key you leave out takes its default. Setup only merges into the file: it never removes a key you added, lists only grow, and a value changes only when you give a new one. It saves a backup to `.worklog\backups\` each time.

Keep secrets out of this file. Passwords and API keys go in environment variables or `bruno\.env`, never in `config.json`.

A minimal config after setup:

```json
{
  "worklog_home": "C:/Users/you/Chitragupta",
  "ticket_prefixes": ["ABC"],
  "watched_repos": ["C:/src/shop-api"],
  "bruno_collections": ["C:/src/shop-api/bruno"],
  "github_remote": "",
  "paths": {"python": "C:/Python312/python.exe", "pythonw": "C:/Python312/pythonw.exe",
            "claude": "C:/Users/you/.local/bin/claude.exe", "git": "C:/Program Files/Git/cmd/git.exe"}
}
```

## Core

| Key | Type | Default | Meaning / example |
|---|---|---|---|
| `worklog_home` | string | the resolved data home | Absolute path of the data home. Informational; the home itself is resolved as described [below](#data-home-resolution). |
| `github_remote` | string | `""` | The only push target, for example `https://github.com/you/worklog`. Empty means nothing is pushed. A local folder or `file://` remote also works. It must be a **private** GitHub repo; see [privacy.md](privacy.md). |
| `ticket_prefixes` | list of strings | `[]` | Jira project keys, for example `["ABC", "OPS"]`. Grows by itself when a branch names a new UPPERCASE prefix and no configured one, except known look-alikes (`BUG-7`, `ISSUE-42`, `S3-2`, `V2-1`, `OPENAPI3-1`…), and only in captured work: never from a folder outside the capture scope, one with `.worklog-ignore` (here or above), the system temp folder, or Chitragupta's own folders (data home, runtime, plugin). |
| `placeholder_tickets` | list of strings | `[]` | Example ticket keys that are never work, for example `["ABC-0000"]`. Together with `render.example_ticket` and `jira_worklog.example_ticket` they are never detected as tickets (in prompts, branches, the inbox or extraction results), never get time in the evening worklog, never get a ticket hub and never cause a Jira call. The built-in default example `ABC-1234` counts only when listed here. |
| `jira.parent_issue_types` | list of strings | `["Epic","Initiative"]` | Jira issue types that only group work. When a ticket's Jira card (`data\jira\<KEY>.json`) has one of these types, or another named ticket's card lists it as its parent, it never gets time or extracted items: the child named in the same prompt, the branch's ticket or the carried ticket gets them instead. A pasted Jira breadcrumb (`ABC-1000 / ABC-1001`, or the id lines at the top of a pasted card) always counts as its **last** id, and an id typed in your own words beats one inside pasted text. |
| `capture_scope.include_paths` | list of paths | `[]` | If not empty, capture happens only under these folders. Empty means everywhere. |
| `capture_scope.exclude_paths` | list of paths | `[]` | Never capture under these folders. The data home itself is always time-only (see [privacy.md](privacy.md)). |
| `watched_repos` | list of paths | `[]` | Repos scanned for your commits and branch activity. Grows by itself from captured sessions, with the same limits as `ticket_prefixes`. |
| `git_author_emails` | list of strings | `[]` | Your **confirmed** commit emails, for example `["developer@acme.test"]`. A commit is yours only when its author email is exactly one of these (any case; no dot or `+tag` stripping), everywhere: the worklog, tickets, branch tracking, progress. Empty: no commit counts as yours (never everyone's). Bot and service addresses are refused. They also identify you in Jira facts, and the last one is the default Slack lookup email. Edited on the Profile page; see [progress.md](progress.md). |
| `bruno_collections` | list of paths | `[]` | Bruno collections outside the data home. Request edits there show up under "Outside Claude Code". |
| `sql_script_dirs` | list of paths | `[]` | Folders of `.sql` scripts to watch. |
| `sql_script_globs` | list of globs | `[]` | Glob patterns for more SQL script folders, for example `["C:/Users/you/AppData/Roaming/SomeIDE/consoles/db/*"]`. |
| `env_branches` | list of strings | `["qa","uat","staging","master","main","develop"]` | Base branches of watched repos that have no `branching.repos` entry. |
| `branch_fetch` | bool | — | Retired in v0.2.0 (it pruned). Fetching is `branching.fetch`. |
| `day_starts_at` | `"HH:MM"` | `"04:00"` | Work-day boundary. Work before this time counts as the previous day. |
| `push_enabled` | bool | `true` | `false` keeps the daily commits on this machine; they are pushed once it's `true` again. |
| `push_interval_minutes` | int | `30` | Minimum gap between pushes. A push also happens when a session ends or a day closes. |
| `extract_timeout_s` | int | `600` | How long one extraction call (`claude -p`) may take before it fails and is retried later. Other model calls keep 300 s (the evening condense 180 s). |
| `raw_retention_days` | int | `30` | Raw event files older than this are pruned once they have been fully read and extracted, whether or not a GitHub remote is set (raw is never pushed). Unprocessed raw is never pruned. |
| `extract_triggers.min_new_chars` | int | `1500` | Normal minimum new text for the triggers below. An ended or idle session can qualify earlier with a prompt, an answer or completed tool, and at least 40 units in the existing content estimate. See [short exchanges](session-reliability.md#extraction). |
| `extract_triggers.idle_minutes` | int | `10` | Extract after this many idle minutes. |
| `extract_triggers.max_interval_minutes` | int | `20` | Extract at least this often while a session is active. |
| `extra_sensitive_patterns` | list of regexes | `[]` | Extra patterns to mask everywhere, for example `["\\bINTERNAL-[0-9]+\\b"]`. |
| `allow_patterns` | list of regexes | `[]` | Patterns that are never masked, for example a public test host. |

## `branching`

Branch tracking: strategies, per-repo base names, the guard and fetching. Full description in [branch-tracking.md](branch-tracking.md).

| Key | Type | Default | Meaning |
|---|---|---|---|
| `branching.strategies` | object | `release-then-qa`, `release-then-qa-sync`, `qa-only`, `qa-cherry-pick` | `{name: {"targets": [roles], "steps": [{"from", "pr_into", "brings"?}]}}`, merged over the four built-in ones. |
| `branching.repos.<repo>.strategy` | string | none | The repo's default strategy. Repos without an entry are tracked but get no delivery check. |
| `branching.repos.<repo>.bases` | object role → name / pattern / list | `release/*`, `qa`, `uat`, `staging`, `main`/`master` | This repo's branch names for each role, e.g. `{"qa": "develop-qa", "release": ["release/*", "*-hotfix"]}`. |
| `branching.repos.<repo>.rules` | list | `[]` | `[{"jira_parent": "OPS-*", "strategy": "qa-only"}]`: a ticket whose Jira parent matches uses that strategy. |
| `branching.repos.<repo>.suffixes` | object | `-qa`, `-uat`, `-on-uat`, `-staging`, `-stg`, `-on-staging`, `-release` | Branch-name endings that name the target (the guard checks them). |
| `branching.repos.<repo>.remote` | string | `"origin"` | The remote to read and fetch. |
| `branching.repos.<repo>.relations` | list | `[]` | How the bases relate, each `{"from", "rel": "cut_from" \| "merges_into" \| "syncs_from", "to"}`; see [branch-tracking.md](branch-tracking.md#base-relations). |
| `branching.repos.<repo>.pr_source` | string | `"auto"` | `auto`: the host CLI if installed, else the host's MCP server (`mcp.git_host`), else merge commits. `"cli"` or `"mcp"`: only that source, else merge commits. `"git"`: merge commits only. |
| `branching.guard_mode` | `"warn"` \| `"ask"` \| `"off"` | `"warn"` | What the PreToolUse guard does when a branch or PR doesn't fit. |
| `branching.stale_pr_days` | int | `3` | An open PR older than this raises an alert. |
| `branching.ignore_tickets` | list | `[]` | Tickets with no branch tracking at all. |
| `branching.fetch` | object | `{"enabled": true, "every_minutes": 30, "active_days": 14, "before_send_minutes": 20}` | When the tick fetches. |
| `branching.pr_refresh_minutes` | int | `60` | How often open PRs are re-read. |

Built-in strategies also include `release-then-qa-sync`: branch from the release branch and PR into it, then a QA integration branch cut from `qa` merges the release branch and PRs into `qa`. A step's `"of_role": "release"` says the step brings the whole release branch.

## `releases`

Release tracking: the ticket's Jira release, its release branch per repo, release / QA / UAT stages and reminders. Off by default. Full description in [releases.md](releases.md).

| Key | Type | Default | Meaning |
|---|---|---|---|
| `releases.enabled` | bool | `false` | Turn release tracking on. Local computation; the Jira reads below use the daily MCP budget. |
| `releases.stale_hours` | int | `24` | Refs fetched longer ago than this (or a failed fetch) make a "missing" change `unknown`. |
| `releases.repos.<repo>.branches` | object release → branch | `{}` | Which branch ships a Jira release in this repo, keyed by version id or exact name. Usually set with `/cg:branch release-map`. |
| `releases.repos.<repo>.uat` | object | none | `{"branch": "uat", "promotion": {"kind": "pr" \| "sync" \| "unspecified", "from"?, "brings"?, "sync_from"?}}`: the UAT destination and how changes get there. Absent: taken from a strategy step into `uat`, else not configured. |
| `releases.repos.<repo>.naming` | object | see below | Suggested branch names: `dev`, `qa`, `uat`, with `{ticket}`, `{dev}`, `{release_branch}`, `{release_tail}`, `{release_key}`. |
| `releases.naming` | object | `{"dev": "feature/{ticket}", "qa": "{dev}-qa", "uat": "{dev}-uat"}` | The default for every repo. Suggestions only; nothing is created. |
| `releases.jira.uat_field` | string | `""` | Custom field id saying whether UAT is needed. Empty: the requirement stays `unknown` unless set per ticket or by label. |
| `releases.jira.uat_values` | object | `required`: yes, required, true, y · `not_required`: no, not required, false, n, n/a, na, none | Field values (case-insensitive) for each state; anything else is `unknown`. |
| `releases.jira.uat_labels` | object | `{"required": [], "not_required": []}` | Jira labels that settle the requirement. |
| `releases.jira.planned_date_field` | string | `""` | Custom date field used when the fix version has no release date. |
| `releases.jira.uat_deployed_statuses` | list | `[]` | Jira statuses that count as deployed to UAT. Empty: deployment stays unverified. |
| `releases.jira.uat_accepted_statuses` | list | `[]` | Jira statuses that count as UAT accepted. |
| `releases.jira.exclude_statuses` | list | cancelled, canceled, won't do, wont do, rejected, duplicate | Tickets in these statuses are left out of the monthly overview. |
| `releases.jira.scope_jql` | string | `fixVersion is not EMPTY AND updated >= -120d` | The scope search behind the monthly overview. It is always narrowed to `assignee in (<your confirmed Jira ids>)` and `project in (<your Jira projects>)`; an `assignee = currentUser()` in it is replaced, and with no confirmed Jira account the search doesn't run. |
| `releases.jira.scope_refresh_hours` | int | `12` | How often the scope search runs. |
| `releases.jira.scope_limit` | int | `50` | Issues per page of the scope search (at most 100). |
| `releases.jira.scope_max_pages` | int | `4` | Pages read in one scope job (one model call, at most 20). An unfinished pass resumes 15 minutes later; only a complete pass may drop a ticket it no longer returns. |
| `releases.jira.versions_refresh_hours` | int | `24` | How often each project's versions catalog is re-read. |
| `releases.scope` | object | `{"assigned": true, "branches": true, "worked": true}` | What makes a ticket yours for the overview: Jira assignment, a branch named for it with your commits, Claude Code work on it. |

## `profile`

Your developer profile: who you are and which identities and scope are yours. Every key is edited on the dashboard's Profile page (or through `profile confirm` / `/cg:setup`) and goes through the settings write path. See [progress.md](progress.md).

| Key | Type | Default | Meaning |
|---|---|---|---|
| `profile.display_name` | string | `""` | How summaries greet you (at most 80 characters). Never used to match work. |
| `profile.email` | string | `""` | Your primary work email, for example `developer@acme.test`. Shown to you only (masked by default); the Jira account lookup uses it. Not proof of authorship by itself. |
| `profile.accounts` | list | `[]` | Confirmed provider accounts, each `{"provider": "jira" \| "github" \| "gitlab" \| "azure" \| "bitbucket", "instance", "id", "login"}` plus the `source` it was confirmed from. `instance` is lower case: `github.com`, `dev.azure.com/<org>`, a GitLab host, a Jira site. The stable `id` decides when the provider reports one; else the exact `login`. Several accounts may share an instance (each identified by provider, instance and id, else login; the same account twice is refused); bot logins and token-like values are refused. |
| `profile.repos` | list of paths | `[]` | Watched repositories in scope. Empty: every `watched_repos` entry. |
| `profile.jira_projects` | list of strings | `[]` | Jira projects in scope. Empty: `ticket_prefixes`. |
| `profile.focus` | string | `""` | Current projects or responsibilities (at most 400 characters), given to Claude as planning context. |
| `profile.role` | string | `""` | Optional planning context. |
| `profile.technologies` | list of strings | `[]` | Optional planning context: up to eight appear as *Prefers: …* in the profile line Claude sees at session start. |
| `profile.working_style` | string | `""` | Optional guidance for Claude Code on planning, testing or reviewing changes. Up to 160 characters. Omitted from progress reports. |
| `profile.session_context` | bool | `true` | Include the cached profile summary in new Claude Code sessions. Turning it off skips that summary immediately. Ticket recall and activity tracking are independent. |
| `profile.timezone` | string | `""` | Empty: this machine's zone. Or a UTC offset such as `+05:30`, or a zone name this machine has data for (Windows needs the `tzdata` package for names). Progress days and reminders follow it, with `day_starts_at`. |
| `profile.tracking_start` | `YYYY-MM-DD` | `""` | History before this day isn't collected. Empty: the day Chitragupta first ran. |
| `profile.backfill_days` | int | `90` | At most this many days of commits and PRs are imported (1 to 365). |
| `profile.include_tickets` | object key → reason | `{}` | Collaborative tickets assigned to someone else that count as yours, for example `{"ABC-1003": "pairing on the API contract"}`. Only your own activity on them is counted. |
| `profile.bot_patterns` | list of regexes | `[bot]`, `noreply@github.com`, dependabot / renovate / github-actions, `…bot@` | Identities that can never be yours. |
| `profile.celebrations` | bool | `true` | Short factual milestone messages. |
| `profile.animations` | bool | `true` | Motion on the progress page (reduced motion is always respected). |
| `profile.reflection` | bool | `true` | The daily reflection box. |

## `progress`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `progress.exclude_globs` | list of globs | lockfiles (`package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `poetry.lock`, `Cargo.lock`, `go.sum`, …), `vendor/**`, `node_modules/**`, `dist/**`, `build/**`, `out/**`, `target/**`, `*.min.js`, `*.min.css`, `*.map`, `*.generated.*`, `*.g.cs`, `*.designer.cs`, `*_pb2.py`, `*.pb.go` | Paths left out of the committed-changes line counts and shown separately. `dir/**` matches that folder anywhere; a pattern with `/` matches the whole path; others match the file name. |
| `progress.done_statuses` | list of strings | `["done", "closed", "resolved"]` | Jira statuses (any case) whose transition counts as a completed ticket that day. On [My ticket map](dashboard.md#my-ticket-map) they only label a ticket **Done**; every ticket in your worklog is shown whatever its status. |
| `progress.contribution_minutes` | int (1 to 480) | `30` | [My ticket map](dashboard.md#my-ticket-map) labels a ticket that was never assigned to you **your work** (rather than *in your worklog*) when your recorded session time on it, on days up to its completion day for a Done ticket, reaches this many minutes. Your commits on it or time you logged in Jira count whatever this is. |

## `models`

Models passed to `claude -p --model`: an alias (`haiku`, `sonnet`, `opus`) or an explicit model id such as `claude-haiku-4-5`. An alias follows whatever model it currently points at; an id pins the version, so extraction keeps behaving the same when the alias moves. Pinning `models.extract` is recommended.

| Key | Default | Used for |
|---|---|---|
| `models.extract` | `"haiku"` | Session extraction (also the follow-up "delta" extraction) |
| `models.consolidate` | `"sonnet"` | Day summary, standup and per-ticket TL;DR when a day closes |
| `models.curate` | `"sonnet"` | Picking the minimal replayable request set for a ticket |
| `models.dbflow` | `"sonnet"` | The DB-flow view (scenarios, conflicts, unknowns) |
| `models.worklog_condense` | not set, so `"sonnet"` | Condensing the evening-worklog descriptions in one batched call |
| `models.brief` | not set, so `models.consolidate` | Ticket briefs |
| `models.supersede` | not set, so `models.consolidate` | The per-ticket supersession call at day close (which items a newer one replaced) |
| `models.companion_plan` (or `models.companion`) | not set, so `"sonnet"` | The Companion's Generate / Improve plan call |
| `models.dbflow_explain` | not set, so `models.dbflow` | The DB-flow explanation call |

Slack sends and MCP jobs always use `haiku`.

## `budget` and `brief`

Every internal model call (extraction, day summary, curation, DB flow, worklog condensing, MCP jobs, and so on) is recorded with its input and output tokens and its cost in `health.json` under `model_usage.<day>`: totals plus `by_purpose`, kept 30 days next to `cost_by_day`. Health, `/cg:doctor` ("model spend") and the dashboard show today's spend against the cap.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `budget.model_daily_usd` | number | `3.0` | When today's model spend reaches this, supersession and ticket briefs wait until tomorrow (each skip is logged in `agent.log` and counted under `model_usage.<day>.skipped`). Extraction, the day summary and the other purposes are never stopped by it. |
| `brief.daily_cap` | int | `8` | At most this many ticket-brief calls a day, whatever the spend. |
| `brief.verified_statuses` | list of strings | `["QA COMPLETED","QA PASSED","READY FOR RELEASE","DONE","CLOSED","RESOLVED"]` | Jira statuses that mean QA verified the fix. A brief whose ticket has no passing test or replay but whose Jira status is one of these (any case) shows "Verified by QA (Jira: <status>)", cited `jira:<KEY>`. |

A ticket brief (see "The ticket brief" in [architecture.md](architecture.md)) is one call with `models.brief` (unset: `models.consolidate`). Its tokens and cost are recorded on the brief itself (`brief.tokens`, `brief.cost_usd`) and in the ledger under `by_purpose.brief`. A brief skipped for the cap waits for the next day close, `/cg:ticket <KEY> --brief` or the dashboard's Refresh brief.

## `companion` and `jev`

The Companion's paid calls (see [companion.md](companion.md#budgets-and-paid-calls)) are off until a per-call ceiling is set. Each explicit call reserves its ceiling against `budget.model_daily_usd` first, in a ledger every session shares (`data/workflows/.budget.json`); spend already recorded in `health.json` for other purposes counts toward the same cap.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `budget.companion_call_usd` | number | `0` (off) | Spend ceiling reserved for each Generate Plan / Improve Plan call. `0` or unset keeps both off; above the daily cap also keeps them off. Editable in Settings → Models & budget. |
| `companion.timeout_s` | int | `180` | Time limit of one Companion planning call; values above 180 are capped. |
| `companion.max_paid_jobs` | int | `2` | Paid Companion jobs at once across all sessions (never more than 2); one per task. |
| `companion.privacy` | bool | `false` | Companion reads (dashboard, `companion_read`) hide titles and every text that you, Jira or a tool wrote ([privacy mode](companion.md#the-next-step)) when the caller doesn't ask either way; an explicit `privacy` argument, such as the native pane's own `privacy` option, wins. Not on the Settings page: set it in `config.json`. |
| `companion.criteria_fields` | list of strings | `[]` | Jira fields that hold acceptance criteria (`customfield_10042` or a plain field name). They are added to the existing card read; anything else in the list is ignored. |
| `gemini.call_usd` | number | `0` | Positive USD reservation opts in to automatic Gemini Decision 1 plan and completion reviews. Requires the Jira MCP and `GEMINI_API_KEY` in the runner environment. See [Companion](companion.md#gemini-decision-1). |
| `jev.enabled` | bool | `false` | Jev evaluation. Live Jev stays unavailable whatever this says: the current safety policy has no transport for it. |
| `jev.credential_env` | string | `TYPESAFE_API_KEY` | The *name* of the environment variable that would hold the key. A key itself in the config is refused. |
| `jev.call_usd`, `jev.daily_usd`, `jev.task_daily_usd` | number | unset, `0.50`, `0.10` | Jev's per-call ceiling and its subcaps (never above the defaults, always below the remaining daily cap). |

## `rebuild`

`agent rebuild <KEY…> | --all` (see "Rebuilding a ticket from raw" in [architecture.md](architecture.md)) prices itself before it starts and refuses when the estimate is over the cap.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `rebuild.cap_usd` | number | `8` | The most one rebuild may spend. A real run whose estimate is higher changes nothing; one that reaches it mid-run stops cleanly and continues when run again. `--cap-usd N` overrides it for one run. |
| `rebuild.est_usd_per_chunk` | number | `0.02` | The cost per extraction chunk used in the estimate when the spend ledger has no recent `extract` calls (with calls, their average is used). |

## `paths`

Absolute paths to executables. Setup fills in any that are empty and replaces a recorded `claude` path that no longer exists.

| Key | Default | Meaning |
|---|---|---|
| `paths.python` | `""`, which means the Python running setup | Python used by the task, git hook and MCP guard |
| `paths.pythonw` | `""`, which means `pythonw.exe` next to `python` | Windowless Python for the scheduled task |
| `paths.claude` | `""`, which means looked up (see [install.md](install.md#the-claude-path-the-scheduled-task-needs)) | A real `claude.exe` (never a `.cmd` shim) |
| `paths.git` | `""`, which means `git` on `PATH` | Git |
| `paths.gh`, `paths.glab`, `paths.az` | found on `PATH` by setup | The Git host CLIs that branch tracking reads PRs with |

## `render`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `render.example_ticket` | string | `"ABC-1234"` | Ticket key used in examples inside generated text, such as the "unfiled artifacts" hint and the data home's `.worklog\README.md`. A value you set is a placeholder: never treated as a ticket (see `placeholder_tickets`). |

## `artifacts`

Files you produce (Write/Edit output, untracked repo files, published links, plans, `_drop\`) are filed under `tickets\<KEY>\artifacts\`. Files in a folder with `.worklog-ignore` (in it or above it), and Chitragupta's own files (the data home outside `_drop\` and the ticket folders, the runtime and settings folder, the plugin), are never filed.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `artifacts.enabled` | bool | `true` | `false` stops copying files into tickets; files already queued wait until it's `true` again. |
| `requests.enabled` | bool | `true` | `false` stops curating API calls into Bruno requests (no model call, nothing written to the Bruno folder). The DB flow map is not affected. |
| `artifacts.watch_dirs` | list of paths | `[]` | Extra folders whose new files are copied in. Files dropped into `<home>\_drop\` are moved, not copied. |
| `artifacts.push_binary_types` | list of extensions | `[]` | Binary types, for example `["pdf"]`, that are also copied next to the ticket's artifacts. Other binaries stay in `artifacts\local\` with 3 versions. |
| `artifacts.text_max_bytes` | int | `2000000` | Text files above this size are recorded as metadata only. |
| `artifacts.binary_max_bytes` | int | `25000000` | Binary files above this size are recorded as metadata only. |

## `jira_worklog`

The 20:00 message uses measured ticket time and manual entries. Your daily target stays separate.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `jira_worklog.enabled` | bool | `true` | Compose the evening worklog at all. |
| `jira_worklog.send_at` | `"HH:MM"` | `"20:00"` | First tick at or after this time composes (and, with Slack, sends) the day, before its slow steps. [When it goes out](scheduling.md#when-the-evening-message-goes-out) |
| `jira_worklog.day_start` | `"HH:MM"` | `"10:30"` | Fallback display time for an entry without a known start. |
| `jira_worklog.hours_per_day` | number | `8` | Full-day target and configured leave duration. A setting of `7.5` gives a 7h 30m target or 3h 45m on a half day. It never changes measured ticket durations. |
| `jira_worklog.lunch.minutes` | int | `60` | Lunch gap for legacy estimates. Measured entries keep their starts. |
| `jira_worklog.lunch.preferred` | `"HH:MM"` | `"14:00"` | Preferred lunch start for legacy estimates. |
| `jira_worklog.lunch.window` | `["HH:MM","HH:MM"]` | `["12:30","15:00"]` | Allowed lunch starts for legacy estimates. |
| `jira_worklog.step_minutes` | int | `30` | Legacy estimate rounding. Worklog drafts keep whole minutes per ticket. |
| `jira_worklog.max_entries` | int | `6` | Legacy estimate limit. Worklog drafts keep each ticket separate. |
| `jira_worklog.stretch_note_below_minutes` | int | `360` | Legacy estimate setting. The evening worklog no longer stretches entries to a target. |
| `jira_worklog.workdays` | list | `["Mon","Tue","Wed","Thu","Fri"]` | Normal working days. |
| `jira_worklog.unassigned_time` | string | `"distribute"` | Legacy estimate setting. With any value, unassigned activity stays in the [Worklog inbox](worklog-planning.md#unassigned-work) until attributed. |
| `jira_worklog.leave_ticket` | string or null | `null` | On a leave day, book the full day here (`null` means nothing is sent for leave). |
| `jira_worklog.turn_tail_minutes` | int | `5` | Time counted after the last event of a turn (reading the answer, thinking). A turn runs from your prompt to the last event before your next prompt in that session. |
| `jira_worklog.idle_minutes` | int | `15` | A gap longer than this inside a turn is idle and not counted. When unset, `block_gap_minutes` is used if you set it. |
| `jira_worklog.block_gap_minutes` | int | `20` | A ticket's worklog lines and activity less than this far apart belong to one block. Also the fallback for `idle_minutes`. |
| `jira_worklog.point_minutes` | int | `15` | Time credited **before** a single point event: a commit, a Bruno run, one of your Jira comments (the work that led to it). |
| `jira_worklog.late_days` | int | `3` | Unsent days up to this many days back are still sent late, with an age header. Only these days (and today) take a `resend:`, and only their changes send a "Corrected update". |
| `jira_worklog.correction_debounce_minutes` | int | `15` | Wait this long after a change to an already-sent day before sending one "Corrected update". |
| `jira_worklog.example_ticket` | string | `"ABC-1234"` | Ticket key in the "nothing tracked today" nudge. A value you set is a placeholder: it never gets time (see `placeholder_tickets`). |
| `jira_worklog.attribution.enabled` | bool | `true` | [Jira-aware attribution](worklog-planning.md#jira-aware-attribution) uses ticket status, ownership and PRs to allocate measured minutes. With Jira enabled and prerequisites missing, time stays pending. With this switch or Jira off, the observed ticket is an estimate. Durations always come from recorded activity and manual entries. |
| `jira_worklog.attribution.dev_statuses` | list | `["In Development"]` | Your team's In Development status names or ids (case-insensitive names; never a status category). |
| `jira_worklog.attribution.completed_statuses` | list | `["Development Completed"]` | Your team's Development Completed status names or ids. Time on these needs your own PR for the ticket opened that day. |
| `jira_worklog.attribution.pr_policy` | `"authored_same_workday"` \| `"completed_only"` | written by setup | Which automatic Jira time needs your own PR for that ticket, opened the same work day. `authored_same_workday` (strict): time In Development and Development Completed. `completed_only`: only Development Completed. Setup writes the strict value into a new profile; an existing profile gets `completed_only` once, from a backed-up upgrade step, and keeps it until you change it with `setup pr-policy <value>` or on the settings page. Before that step a missing value reads as `completed_only`. Any other value, or a value removed after it, blocks automatic time and says so. A change asks for a new review of open drafts; posted entries stay. See [The pull request rule](worklog-planning.md#the-pull-request-rule). |
| `jira_worklog.attribution.refresh_minutes` | int | `60` | The usual interval for checking new work and unresolved status moves. See [when Jira is read](scheduling.md#when-jira-is-read-for-the-worklog) for retries and exceptions. |
| `jira_worklog.attribution.reads_per_day` | int | `6` | At most this many of those reads a work day (each is one unit of `mcp.daily_call_budget`). Half of that budget outside the evening reserve is kept for them (3 of the default 10), so other jobs can't use it up. The one read right before the evening message (see *Before the message*) and the ones you ask for with *Refresh from Jira* are not counted here. |
| `jira_worklog.attribution.carry_days` | int | `3` | A working context keeps the active ticket it ended an earlier work day with, looking back this many work days (a day with work, or a work day or half day in your calendar; weekends, holidays and leave without work are skipped), never more than 14 calendar days back. |
| `jira_worklog.description_examples` | list | `[]` | Worklog comments in your own words (one or two sentences each, action first: "Checked…", "Traced…", "Raised a PR…"). The condensed descriptions learn wording from these and from comments you edited in drafts of the last 30 days (synthetic examples when there are none); they are wording patterns only and never supply a fact. Keep them free of ticket keys, paths and identifiers. |

### The message and its preview

One builder makes the 20:00 message: blocks of activity (plus your Jira comments of the day), recorded time per ticket, time already logged on that ticket subtracted, condensed descriptions, the closing note, the delivery check and, for a changed day, the "Corrected update" header. The sender and every preview (`/cg:today`, `agent worklog-show`) call it, so a preview made from the same inputs is the message, character for character.

- **How time is counted.** The day's ticket minutes, the hub timeline and the evening worklog use one model: each turn counts from your prompt to its last event plus `turn_tail_minutes`, split at gaps over `idle_minutes`; session start and end are not activity. Turns from all sessions are combined, so time counts once: when sessions on different tickets overlap, those minutes are split evenly between them. Commits, Bruno runs and your Jira comments add the `point_minutes` before them (overlap counted once). Bruno file change times count only for today.
- **Jira data.** At 20:00 the sender reads Jira once (one read-only job). If the Jira server is still connecting (`pending`) when that job starts, the message is sent without the Jira data. The facts alone are then read again on later ticks that evening: up to three attempts in all, at least 10 minutes apart. A hard failure, such as signed out, an error or no budget left, is not retried. When the Slack send fails, it is tried again 5, 15, 60 and 240 minutes after the try before it (five tries, `why: retry` in the day's history); a try reuses that Jira data if it was fetched within the last 30 minutes, instead of reading Jira again. A preview uses the latest copy of that data (`data\jira\_evening\<day>.json`) and says "Jira data as of HH:MM". It never calls Jira by itself; *Refresh from Jira* (`agent worklog-show --jira`) reads it now. With Jira-aware attribution on, it reads the status of your tickets first, so a ticket you just moved to In Development counts at once. These are at most two read-only jobs, counted with the runs you ask for, outside `mcp.daily_call_budget`.
- **Before the message.** With Jira-aware attribution on, when there is newer work or time waiting for a status change, the tick that composes a day's first message runs one more read first, so the afternoon isn't left "waiting for a Jira read". It comes from the evening reserve of `mcp.daily_call_budget` (three jobs are kept for the evening: this read, the 20:00 Jira call and one retry), is not counted against `attribution.reads_per_day`, and runs only while the 20:00 call and its retry still have their units. This read, the 20:00 call and the summaries before them get 7 minutes in all; one that is cut short doesn't count as a failure of the Jira server. When a later read settles time a sent message left pending, that day (within `late_days`) gets one "Corrected update".
- **Nothing stuck.** A message whose send never finished (the run stopped between composing and Slack's answer, for example a shutdown just after 20:00) may or may not have reached you; it is sent again 15 minutes later as a retry (so you may get it twice), at most 4 times; Health says so, and after the last one how to send it once more. An early `resend:` cut off this way still leaves the evening message to go out at `send_at`. A day whose message can't be composed is logged, shown on Health and tried again like a failed send (five tries; a `resend:` or a correction has its own and is dropped after four, so it never holds back the evening message), and never holds back the other days.
- **Condensed descriptions.** Lines that need condensing go to one batched model call, and each result is cached (`.worklog\cache\condense\<day>.json`, kept 14 days, keyed by a hash of that entry's notes and Jira facts). A preview uses the cached lines and marks the others "condensed at 20:00". *Preview exactly* (`agent worklog-show --exact`) condenses them now, within the same budget; the sender then reuses them.

### Inbox lines for the worklog

`active: [YYYY-MM-DD] [HH:MM] <TICKET> [in <folder>]` picks your active In Development ticket for [Jira-aware attribution](worklog-planning.md#jira-aware-attribution) from that time on (default: the start of the work day; a time before `day_starts_at` is after midnight, the same work day), in the worktree `<folder>` only (`/cg:log` adds the folder it runs in; `in session:<id>` names a session outside a repository, as the worklog's note gives it), or in every working context of that day without one (holding on no branch there, so your own ticket's branch still decides); it is kept in `data\calendar.json` under `active` and counts only while the ticket is yours: In Development it is the active ticket; once it is Development Completed its time follows the PR rule, and in another status the time is held on it (never given to another ticket).

`untime: [YYYY-MM-DD] [HH:MM] [<duration>] <TICKET>` removes that day's `time:` entries of the ticket (with that start and duration, when given), the ones you logged and the ones the extraction found; one that matches nothing is reported on Health. `time:` lines take 16h at most. A line `/cg:log` adds without a date gets the work day it was checked against, so a line typed just before `day_starts_at` stays on that day. A line with an impossible date, clock time or duration (`2026-09-31`, `24:00`, `25h`) is refused by `/cg:log`; typed into `inbox.md` directly it is skipped and listed on Health with why, and the lines after it still apply.

Each distinct note is read once. A repeated `time:` line counts once until you remove that entry with a matching `untime:`. You can then add the identical line again, even before the next tick. The agent applies the edits in file order.

`resend:` and the calendar marks (`leave:`, `half-day:`, `holiday:`, `workday:`, `clear:`) are actions: every new copy of the same line counts, in file order, so you can mark a day, clear it and mark it again, and `/cg:log` always adds the line. A day has one mark: the newest line wins. `clear: <day>[..<day>]` removes the leave, half-day, holiday or extra-workday mark of those days; hours you logged with `time:` stay. `resend:` sends the day again; it takes today or one of the last `late_days` days. Before today's message has gone out, `resend:` for today sends the day so far and the message at `send_at` still follows. A change to a day already messaged (within `late_days`) sends one "Corrected update" `correction_debounce_minutes` later; a change to a day that had no message (a weekend or a day with nothing tracked) composes it again, so time logged for it afterwards is sent. Requests that arrive before the next tick go out as one send. Each send, resends included, is kept in the day's history in `data\timesheets\<day>.json` (`versions`: time, why (`first`, `retry` after a failed send, `resend`, `correction`), Slack's answer).

### `jira_worklog.slack`

Setup and `setup slack-user` fill in most of these.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `jira_worklog.slack.enabled` | bool | not set: on when Slack is configured | `false` turns sending off. The message is still saved locally. |
| `jira_worklog.slack.self_user_id` | string | `""` | Your Slack user ID (looked up by `setup slack-user`). |
| `jira_worklog.slack.send_tool` | string | `""` | Full name of the Slack MCP send tool (discovered). |
| `jira_worklog.slack.tools` | list | `[]` | All Slack tools seen at discovery. Every tool except the send tool is disallowed on a send. |
| `jira_worklog.slack.mode` | `"strict"` \| `"local"` | `"strict"` | Where the Slack server definition comes from. `strict` passes `.worklog\mcp\slack.json` to the send call. `local` passes the sender folder's local-scope Slack definition exactly as Claude Code has it (copied to `.worklog\cache\mcp\slack-local.json`, so the sign-in for that definition is found), and runs in the sender folder. Both run with `--strict-mcp-config`, so no other MCP server loads in the send call. Discovery picks the one that works. |
| `jira_worklog.slack.email` | string | `""` | Email to look up in Slack; defaults to the last `git_author_emails` entry. |
| `jira_worklog.slack.server.url` | string | `"https://mcp.slack.com/mcp"` | Slack MCP endpoint. |
| `jira_worklog.slack.server.client_id` | string | Slack's published client id for Claude | OAuth client id. |
| `jira_worklog.slack.server.callback_port` | int | `3118` | OAuth callback port. |

## `mcp`

MCP jobs stay off until you configure them. Each job is a read-only `claude -p` call that runs in the background tick. Hooks never call an MCP.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `mcp.daily_call_budget` | int | `10` | Maximum background MCP jobs per day. Only a job that made at least one MCP tool call counts; jobs that made none (a server down) are counted apart under a cap of the same size. Runs you ask for are counted separately. Three are kept for the evening worklog. With Jira-aware attribution on, half of the rest is kept for reading your tickets' status. With the default 10, that leaves 4 for all other jobs together. Raise it when ticket cards or Home's list fall behind. |
| `mcp.max_output_tokens` | int | `150000` | `MAX_MCP_OUTPUT_TOKENS` for each MCP job's `claude` process (25,000–1,000,000). Jobs keep no session folder, so a result Claude Code moves to a file is gone before it can be read. It does that above this limit, and above about 50,000 characters whatever the limit is. Chitragupta then takes the whole result from the job's own output. If it isn't there either, the job fails with "*tool* result too large … and its saved copy was gone". |
| `mcp.jira.enabled` | bool | `false` | Run the Jira jobs: ticket cards, and the evening facts used by the worklog. |
| `mcp.jira.assignment_refresh_minutes` | int (15 to 1440) | `180` | Minimum scheduled interval for Active tickets. Set in Settings under Jira. Manual requests respect a five-minute freshness window, retry delays and the evening reserve. |
| `mcp.jira.cards` | bool | `true` | With Jira on, read the cards (title, type, status, summary, resolution date) of the tickets worked in the last 7 days whose card is missing or older than their last active day: missing first, then the oldest, at most 2 per tick and never from the calls kept for the worklog. A key Jira recently said doesn't exist is skipped for a week. Tickets whose cached record lacks the assignee (once a Jira account is confirmed) or a Done ticket's resolution date are read in one batched job. It makes one `jira_search` call for up to 50 tickets, adds a `completion` block to each record and leaves the card unchanged. It runs at most twice a work day and asks about each ticket at most once a day. |
| `mcp.jira.evening` | bool | `true` | With Jira on, read what is already logged in Jira before the evening message, so it isn't logged twice. |
| `mcp.jira.worklog_post` | bool | `false` | With Jira connected, enable the typed `/cg:worklog-post <day> <hash>` command. Required for both [posting modes](worklog-planning.md#posting-reviewed-worklogs-to-jira). Set through `/cg:setup jira-worklog-post on` for the command alone, `dashboard` for both or `off` to disable both. |
| `mcp.jira.server` | string | `"mcp-atlassian"` | The Jira MCP server you chose (`setup use-jira`). Used while it exists in Claude Code (and isn't the official Atlassian remote MCP); otherwise, or when unset, the one existing server that runs the `mcp-atlassian` package is used automatically, whatever its name, and several are reported as ambiguous. The read allowlist entry and the server's own read-only mode (`READ_ONLY_MODE`, `ENABLED_TOOLS`) follow the server actually used. |
| `mcp.jira.project` | string | — | The project folder of a server chosen from a project's local scope or approved `.mcp.json` (`setup use-jira <server> --project <folder>`); that project's local > project > user precedence then applies. Absent: user scope only. |
| `mcp.jira.account_id` | string | `""` | Your Atlassian account id (the older setting). Read only when `profile.accounts` has no Jira account; the profile's account wins. It identifies your comments, worklogs and assigned tickets. |
| `mcp.git_host.<provider>` | object | — | `{"server", "enabled"}` for `azure-devops` or `github`: the user-scope MCP server PRs are read through when the host CLI isn't installed. Set by `setup use-git-host <server>`, which allows only that provider's classified PR and branch read tools. |
| `mcp.database.enabled` | bool | `false` | Run the database jobs: schema cards, QA trace and link map. Set by `setup use-database`. |
| `mcp.database.trace` | bool | `true` | With the database MCP on, run the QA trace of a ticket's records. |
| `mcp.database.linkmap` | bool | `true` | With the database MCP on, rebuild the QA link map once a week. |
| `mcp.database.server` | string | `""` | The database MCP server's name in your user scope. Nothing runs while this is empty. |
| `mcp.database.label` | string | `"database MCP"` | How rendered headings name it, for example "Schema facts (database MCP, …)". |
| `mcp.database.connections` | object env → connection | `{}` | Default connection per environment, for example `{"qa": "qa-main"}`. |
| `mcp.database.allowed` | object env → list | `{}` | More connections the guard allows per environment, for example `{"qa": ["qa-main", "qa-audit"]}`. Connections whose name contains `prod` are always dropped. |
| `mcp.database.read_only_login` | bool | `false` | Set to `true` once the database MCP connects with a read-only login. Until then Health and `/cg:doctor` show a standing warning. It changes nothing else: every statement still goes through the query guard. |
| `mcp.database.schema_map` | object schema → connection | `{}` | Which connection holds a schema, for example `{"shop": "qa-main"}`. When this is set, tables in unmapped schemas are skipped instead of guessed. For a schema name that several connections have, such as SQL Server's `dbo`, add `"database/schema"`: `{"billing": "qa-billing", "billing/dbo": "qa-billing"}` approves `dbo` on `qa-billing` only. |
| `mcp.database.types` | object connection → dialect | `{}` | `postgres`, `mssql`, `mongodb` or `elasticsearch`. If a connection isn't listed, the dialect is guessed from its name, falling back to `postgres`. |
| `mcp.database.entity_prefixes` | list | `[]` | Prefixes stripped when an id column names its table, so that with `["shop"]` the column `shopOrderId` points to `orders`. |
| `mcp.database.tools` | object role → tool | see below | Your server's tool names, if they differ from the defaults. |

`mcp.database.tools` defaults:

```json
{"query": "run_query", "describe_table": "describe_table", "list_tables": "list_tables",
 "list_schemas": "list_schemas", "list_connections": "list_connections"}
```

The tool mapped to `query` is SQL-checked by the guard. The guard reads the statement from an argument named `query`, `sql`, `statement`, `text`, `command` or `q`, and the connection from any argument whose name contains `connection` (or is `conn`, `conn_id`, `connid`, `datasource`, `data_source`, `database_id` or `dsn`). Every call to the database server must carry exactly one such argument naming an allowed connection, so the server's own default connection is never used; only the tools on the server's `connectionless` list in `.worklog/mcp/allow.json` (default `["whoami", "list_connections"]`, plus your mapped `list_connections` tool) may leave it out, and a query tool never may. A routing argument under another name (`env`, `server`, `host`, `database`, `instance` …) must also name an allowed connection. A query tool whose statement it can't find is denied: the guard fails closed. A database example:

```json
"mcp": {
  "database": {
    "enabled": true, "server": "shopdb", "label": "database MCP",
    "connections": {"qa": "qa-main"}, "schema_map": {"shop": "qa-main"},
    "types": {"qa-main": "postgres"}, "tools": {"query": "execute_sql"}
  }
}
```

### Database scope

The database investigation workspace ([Database investigation](database.md)) reads only an approved scope. These keys
are validated and changed only through `/cg:setup` or the config file (the dashboard shows them, never edits them).

| Key | Type | Default | Meaning |
|---|---|---|---|
| `mcp.database.scope` | object | absent | `{"connections": {id: {env, engine, databases, schemas, case_sensitive?, aliases?}}, "repos": [path, …]}`. A connection is approved only with an explicit `env` that is in `qa_data.allowed_envs`, no `prod` in its name, and the guard's allowance; `engine` (`postgres` or `mssql`) decides the statement adapter. With a scope set, the guard also checks that every statement and every schema / table argument stays inside the connection's `databases` / `schemas`, and the DB map shows only approved connections. `repos` are the repositories whose code may be cited. Without a scope, connections are derived from `connections` / `allowed`, `types` and `schema_map`. |
| `mcp.database.arguments` | object role → argument | `{"connection": "connectionId", "schema": "schema", "table": "table", "sql": "sql", "limit": "limit", "params": "", "timeout": ""}` | Your server's argument names. The connection key must be one the guard recognises and the SQL key one it reads; otherwise the capability is *unsupported* (nothing is guessed). `params` enables bound parameters; `timeout` lets a trace pass a statement timeout (needed, once observed honoured, for phases that use values observed earlier). |
| `mcp.database.authorization_max_age_days` | int | `7` | After this many days without a successful read, evidence says *access last confirmed <date>*. |
| `mcp.database.trace_limits` | object | absent | Lower a record trace's limits: `rows_per_step` (20), `queries` (10), `concurrent` (2), `statement_timeout_s` (30), `deadline_s` (120), `value_bytes` (262144). Only lower values take effect, as do `qa_data.max_rows_per_query` and the guard's `max_rows`. |
| `mcp.database.lag_signals` | object | absent | `{"connection:schema.table": seconds}`: when a trace doesn't observe that object and more than this many seconds passed since the start record's own timestamp (a source time with a known zone), the investigation gets a signal. It compares a database timestamp with this machine's clock: a hint, never evidence of a failure. |

```json
"mcp": {"database": {"server": "shopdb", "scope": {
  "connections": {"qa-main": {"env": "qa", "engine": "postgres", "databases": ["shop"], "schemas": ["shop"]},
                  "qa-billing": {"env": "qa", "engine": "mssql", "databases": ["billing"], "schemas": ["billing"]}},
  "repos": ["C:/src/acme-shop"]}}}
```

## `qa_data`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `qa_data.allowed_envs` | list | `["qa"]` | Environments whose data may be kept literally, and whose connections MCP jobs may read. Anything unknown is treated as production. |
| `qa_data.hosts` | object host → env | `{}` | Maps a host to an environment, for example `{"api.qa.acme.test": "qa"}`. Bruno environment files are read too; `localhost` counts as `local`. |
| `qa_data.max_rows_per_query` | int | `20` | Row limit the guard enforces on database reads. |

## `storage`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `storage.push_paths` | list | `["daily/","README.md",".gitignore",".gitattributes"]` | What may be committed and pushed. The pre-commit hook refuses everything else. Widening this pushes more of your data, so think twice. |
| `storage.local_backup_dir` | path | `""` | If set, a zip of the data home is written there each night after 21:00 (`worklog-kb-<day>.zip`, last 7 kept). It leaves out Chitragupta's own working folders by their place (`.worklog/raw`, `logs`, `locks`, `sandbox`, `cache/db-jobs` and `backups`, so a ticket folder that happens to be named `logs` is kept), `.env` files and the dashboard's cursor signing key `.worklog/db-view.key`. Only files with that name may be written there. |

## `git`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `git.allow_fetch` | bool | `true` | Branch tracking may `git fetch` remote-tracking refs (`refs/remotes/<remote>/*` only, `--no-tags`, never while a lock exists) in watched repos, for precise merge status. `false` = no writes inside your repos' `.git` folders at all. See [safety.md](safety.md#fetch). |

## `dbflow`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `dbflow.sources_label` | string | `"entities, repositories, SQL, procs, integration channels"` | What a ticket's `db-flow.md` header says the map was built from. |

## `reminders`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `reminders.mcp` | bool | `true` | The weekly SessionStart line when Slack or Jira isn't connected. `setup reminders off` sets this to `false`. |

## `share`

Team sharing: targets, level, author and deny-list. See [sharing.md](sharing.md) for every key.

## `dashboard`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `dashboard.port` | int | `7419` | Port on `127.0.0.1`. `CHITRAGUPTA_DASHBOARD_PORT` overrides it. |
| `dashboard.jira_worklog_post` | bool | `false` | Allow one confirmed worklog at a time from **Worklog → Day**. Also requires Jira and `mcp.jira.worklog_post`. Enable with `/cg:setup jira-worklog-post dashboard`. Both switches are read-only in the dashboard. [Safety checks](safety.md#the-one-jira-write) |
| `dashboard.preview_buttons` | bool | `true` | Show **Refresh from Jira** and **Preview exactly** on the Worklog page. A refresh is at most two read-only Jira jobs outside the daily MCP budget; an exact preview is one call within it. `false` also refuses the `worklog-refresh` / `worklog-exact` actions (403), and turns off Home's Active tickets, including its scheduled and manual checks. |
| `dashboard.autostart` | bool | `true` | Start the dashboard from SessionStart maintenance. `false` (or `CHITRAGUPTA_DASHBOARD=0`) means it starts only through `/cg:dashboard` or `dashboard ensure`. |

## Reserved keys

These keys are accepted but nothing reads them yet:

- `jira_worklog.model`: the condense step uses `models.worklog_condense` instead.
- `jira_worklog.slack.mcp_config`
- `qa_data.max_response_kb`: QA response bodies are capped at a fixed 50 KB.

## Environment variables

Each `CHITRAGUPTA_<NAME>` variable falls back to the legacy `WORKLOG_<NAME>` if it isn't set.

| Variable | Meaning |
|---|---|
| `CHITRAGUPTA_HOME` | Data home; overrides the pointer file. |
| `CHITRAGUPTA_INTERNAL` | Set to `1` on every child process the engine starts (`claude -p`, git). Hooks ignore sessions that carry it, so the engine never records itself. Don't set it yourself. |
| `CHITRAGUPTA_USER_DIR` | Runtime and settings folder (default `%USERPROFILE%\.chitragupta`). |
| `CHITRAGUPTA_CLAUDE_DIR` | Where setup puts the recall skill and the CLAUDE.md block. Default: `CLAUDE_CONFIG_DIR`, else `~/.claude`. |
| `CLAUDE_CONFIG_DIR` | Claude Code's own config folder. It's respected for `.claude.json` (MCP servers), transcripts and the skill/CLAUDE.md location. |
| `CHITRAGUPTA_DASHBOARD_PORT` | Dashboard port. |
| `CHITRAGUPTA_DASHBOARD` | `0` / `off` / `false` / `no` turns dashboard autostart off. |
| `CHITRAGUPTA_NO_MAINTENANCE` | `1` stops SessionStart from spawning maintenance (runtime refresh, dashboard, MCP status). |
| `CHITRAGUPTA_NO_TASK` | `1` makes setup and doctor skip the real Task Scheduler. |
| `CHITRAGUPTA_NO_MCP_JOBS` | `1` skips all MCP jobs, including in forced ticks. The nightly backup still runs. |
| `CHITRAGUPTA_BRUNO_DIR` | The data home's Bruno collection folder (default `<home>\bruno`). |

Development and test only:

| Variable | Meaning |
|---|---|
| `CHITRAGUPTA_DEV` | `1` lets setup accept a data home inside the plugin folder (the git-ignored `.dev-home`). |
| `CHITRAGUPTA_STARTUP_DIR` | Startup folder used for the task fallback. |
| `CHITRAGUPTA_TRANSCRIPTS_DIR` | Folder of Claude Code transcripts for the safety-net scan (default `<claude config>\projects`). |
| `CHITRAGUPTA_LLM_CACHE` | Folder that caches model answers by input, so the same input gets the same answer. |
| `CHITRAGUPTA_MCP_OVERRIDE` | JSON file of stand-in MCP servers for jobs (tests). Every call still goes through the full safety guard; nothing turns the guard off. |
| `CHITRAGUPTA_MCP_MANUAL` | `1` counts MCP jobs as manual runs, outside the daily budget. Set by the CLI. The dashboard's *Refresh from Jira* counts the same way without it. |
| `CHITRAGUPTA_PRIVACY_SIMULATE` | `public` / `private` / `unknown`: skips the GitHub visibility check. |
| `CHITRAGUPTA_SLACK_FAIL` | Forces Slack sends to fail. |
| `CHITRAGUPTA_HOOK_TIMING` | Logs each hook's duration to `logs\hook-timing.log`. |
| `CHITRAGUPTA_E2E`, `CHITRAGUPTA_E2E_CLAUDE` | Opt in to the end-to-end scripts, and the `claude` they use. |
| `CHITRAGUPTA_DENYLIST` | Deny-list file for `scripts/scan.py`. |

## Data home resolution

1. `CHITRAGUPTA_HOME`, if set.
2. Otherwise, the path in the pointer file `%USERPROFILE%\.chitragupta\home` (or `<CHITRAGUPTA_USER_DIR>\home`). Setup writes it.
3. Otherwise, `%USERPROFILE%\Chitragupta`.

Chitragupta counts as set up only when the resolved home has a `.worklog\config.json` and either `CHITRAGUPTA_HOME` is set or the pointer file exists.

## Prompt overrides

The prompts for model calls ship with the plugin (`chitragupta/prompts/*.md`, with JSON schemas in `prompts/schemas/`). To change one, put a file with the same name in `<home>\.worklog\prompts\`, for example `<home>\.worklog\prompts\extract.md` or `<home>\.worklog\prompts\schemas\extract.json`, and it wins over the packaged copy. An override schema written for an older version (one that lacks a field the packaged schema requires, such as the per-item `line` of `extract`) is ignored together with the prompt of the same name, and `agent.log` says so once: copy the packaged files again and re-apply your change. The prompt files are:

- `extract`
- `extract_delta`
- `consolidate`
- `curate`
- `dbflow`
- `mcp_job`
- `slack_send`
- `worklog_condense`
- `brief`
- `supersede`
- `companion_plan`
- `dbflow_explain`

If you change a schema, keep it compatible with the packaged one; the engine reads the same fields.
