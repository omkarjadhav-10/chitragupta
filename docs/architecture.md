# Architecture

Chitragupta has five parts:

1. **Hooks** record events while you work. They are fast, never call a model and never touch the network.
2. **The tick** is a background job that turns those events into notes. It runs from the OS's scheduler (`chitragupta/scheduler.py`: Task Scheduler, launchd, a systemd user timer or cron; see [scheduling.md](scheduling.md)) and uses a stable copy of the engine.
3. **The data home** holds what the tick writes: plain Markdown and JSON.
4. **The dashboard** is a local server over the data home. It reads with GET, and writes only through a short allowlist of protected routes (settings and a few actions).
5. **The MCP server** (`chitragupta/mcpserver.py`) lets Claude Code sessions query the data home through 14 read-only tools. Claude Code starts it over stdio from `bin/cg-mcp`. See [mcp.md](mcp.md).

Everything is Python standard library code in one package, `chitragupta`. A few modules every part shares:

| Module | Does |
|---|---|
| `safety/` | the only code that starts a process, changes a file or opens a connection ([safety.md](safety.md)) |
| `configstore.py` | the one way `config.json` changes (setup, the engine, the dashboard): lock, backup, history, undo |
| `settings.py` | the schema and validation of every setting the dashboard may change |
| `searchidx.py` | the persistent search index (`.worklog/cache/search.sqlite`) for the dashboard, `/cg:search` and the MCP server ([search.md](search.md)) |
| `gitfacts.py` | git answers that never change (is one commit in another, a commit's patch-id), kept in `.worklog/cache/git-facts.json` for every clone and run |
| `relations.py` | how a repo's base branches relate, and their read-only detection |
| `hostmcp.py` | PR data through a Git host's read-only MCP server |
| `share.py`, `scanlib.py` | team sharing and the deny-list / secret scan it gates on ([sharing.md](sharing.md)) |
| `graphmodel.py`, `graphbuild.py`, `graphstore.py`, `graphviews.py` | the Evidence Graph: its vocabulary and status rules, the builder from cached records, the index and history files, the three read views ([evidence-graph.md](evidence-graph.md)) |

## Data flow

```mermaid
flowchart LR
  subgraph CC["Claude Code session"]
    H["Plugin hooks<br/>SessionStart · PreToolUse branch guard · /cg: UserPromptExpansion (sync) · UserPromptSubmit · PostToolUse · PostToolUseFailure · Stop · SessionEnd (async)"]
  end
  H -->|"redacted JSON lines"| RAW["raw events<br/>.worklog/raw/DAY/SESSION.jsonl"]
  H -.->|"SessionStart: spawn"| MAINT["maintenance<br/>runtime refresh · dashboard ensure · MCP status"]

  TASK["Scheduled task 'Chitragupta'<br/>logon + every 5 min"] --> RUN["stable runtime<br/>~/.chitragupta/runtime/run.py"]
  RUN --> TICK["agent tick"]

  RAW --> TICK
  SRC["transcript safety net · commits · branches<br/>Bruno · SQL scripts · inbox.md · _drop/"] --> TICK

  TICK --> EX["extract<br/>claude -p, hooks off, no tools"]
  EX --> MERGE["merge<br/>data/*.json (stable ids)"]
  MERGE --> REN["render"]
  REN --> OUT["daily/ · tickets/ · knowledge/"]

  OUT --> GIT["git commit + push<br/>daily/** only, private repo only"]
  TICK --> JWL["20:00 Jira worklog<br/>compose, then send"]
  JWL --> SLACK["Slack DM<br/>(if connected)"]
  TICK --> MCP["read-only MCP jobs<br/>Jira · database MCP, behind the guard"]
  MCP --> MERGE

  OUT --> DASH["dashboard<br/>127.0.0.1, reads + allowlisted writes"]
  MERGE --> DASH
```

### 1. Capture (hooks)

`hooks/hooks.json` registers eight events and points them at `hooks/run.py` inside the plugin. The PreToolUse entry is the branch guard: it starts only for branch and PR creation commands (the hooks' `if` filter), reads a few small files, records nothing and finishes in well under 200 ms (see [branch-tracking.md](branch-tracking.md#the-guard)). The UserPromptExpansion entry (`hook cg-expand`) starts only for the `/cg:` command names: it records that prompt's `prompt_id` in `.worklog/cache/cg-active/<session>` for the session guard, records nothing else, prints nothing and finishes in under 100 ms (see [safety.md](safety.md#how-it-is-enforced)). Three rules apply to the others:

- **SessionStart runs synchronously.** It uses `py -3` with a 10 s budget; the measured p95 is well under 100 ms. It registers the session and prints context for the active ticket: a short summary from `cache/context/<KEY>.md` (at most 4000 characters: the delivery stage, then the brief's root cause, fixes made and possible cons with their evidence ids, open TODOs and questions, the TL;DR, saved requests, DB flow, artifacts and branches; the newest current findings fill what is left, whole lines only), a warning line if something is broken, and at most a weekly reminder. Then it spawns a detached maintenance process.
- **The other five events run asynchronously.** UserPromptSubmit, PostToolUse and PostToolUseFailure can return [matching bug history](debugging.md) through `additionalContext`. PostToolUseFailure is lookup-only and writes no raw event. On Windows, Stop and SessionEnd can use windowless `pyw -3`.
- **Every hook fails open.** Any error is logged and the hook exits 0, so a hook can never break a session.

Each captured worklog event is redacted and appended to `.worklog/raw/<work day>/<session>.jsonl`, in one write at the end of the file, so hooks of parallel tool calls never overwrite each other. The ticket is decided per **turn** (a prompt and everything until the next prompt) by one rule, `common.ticket_for_turn`, used for time and for knowledge alike: the ticket the prompt names (`common.prompt_ticket`: your own words before pasted text, the last id of a pasted Jira breadcrumb, never a parent issue type) → the branch's ticket, only for the session's own repo and only for a work branch (never `release/…`, an environment or a base branch) → the last ticket named earlier in the session. The hook writes that as `ticket` and `ticket_src` (`prompt`, `jira-title`, `branch`, `carry`); the engine recomputes it per turn (`agent.attribute`, `_t` / `_src`), because the hook keeps no memory between events. A prompt is stored up to 4,000 characters; a longer one keeps its beginning and its end (`common.truncate_prompt`, marked `…[truncated]…`), so what you type after a long paste survives, in the hooks and the transcript safety net alike. For a shortened prompt the hook also records the worklog `intent` it read from the whole text (additive, `null` when there is none), and the engine keeps the hook's `ticket` when it came from the prompt (`prompt`, `jira-title`) rather than recomputing it from the shortened text (`agent.prompt_facts`; this also repairs lines written before). A `/cg:` command names no ticket (`common.is_cg_command`). During a rebase or a bisect, when HEAD is detached, the branch is the one being rebased or bisected (`rebase-merge/head-name`, `rebase-apply/head-name`, `BISECT_START`; small bounded reads). Sessions inside the data home, and sessions in the home folder itself (`where: "home"`), only get time-only events in `raw/<work day>/time/`; untagged home-folder time counts as the day's unassigned time. The hooks and the safety net share one rule set, `common.capture_mode`. A session is skipped when `.worklog-ignore` sits in its folder or any folder above it, up to the home folder (`common.path_ignored`), so a repo nested in an ignored checkout is skipped too.

### 2. The tick

The `Chitragupta` scheduled task runs `agent tick --from-task` through the stable launcher at logon and then every 5 minutes; `--from-task` also starts the dashboard if it is not running. It runs hidden, never overlaps itself and has a 20-minute limit. One lock makes the tick the single writer: each checkpoint keeps it fresh, a run removes or refreshes the lock only while it is still its own, and a run whose lock another run took over (it went stale) stops at its next step or save without writing `state.json` or the knowledge base again. A tick starts no new model work (extraction, day close, curation, MCP jobs) after 15 minutes; the rest waits for the next run. A worklog message that is due (the evening one, a `resend:`, a correction, the next try of a failed send) goes before the slow steps: `Agent.message_first` runs between them and after each extracted session, reads the new commits and inbox lines, saves, and sends it, with time limits of its own. A run too close to the scheduler's stop leaves it, and its remaining slow steps, to the next run ([when the evening message goes out](scheduling.md#when-the-evening-message-goes-out)). Branch tracking and the activity step have limits of their own, so the steps after them always get their turn. 5 minutes into a run no further repository is read (the one being read stops between two branches), after 8 minutes no more tickets are checked (one per run at least), and after 10 minutes the activity ledger takes no further repository. What is left over waits in `state.json` (`repos_left`, `branches_left`, `activity_left`) and comes first in the next run ([when there is more to do than one run can finish](scheduling.md#when-there-is-more-to-do-than-one-run-can-finish)). Where the scheduler stops a run at 20 minutes (Task Scheduler, systemd), an extraction call starts only when its whole timeout (`extract_timeout_s`) still fits before that stop. A scheduled run counts all these minutes from the start of its process, sleep included, because the scheduler's limit can go on while the computer sleeps. The knowledge base is saved before `state.json` records how far the raw files were read and extracted, at a checkpoint after the safety net, after each extraction chunk (with the chunk the next run starts at), after each extracted session and every minute of branch tracking's ticket checks, so a run killed midway loses at most the chunk or the minute it was in; the next run writes the pages of what it had saved (`state.json` `unrendered`). When the knowledge base can't be saved, or a record the run needed can't be read ([files that can't be read](scheduling.md#files-that-cant-be-read)), `state.json` keeps its earlier offsets and source-scan marks (inbox lines, commits, Bruno and SQL files), so those are read again, and model work waits, backing off from 5 minutes up to 6 hours (`health.json` `store_failed`), until a run saves it again; a manual `/cg:tick` doesn't wait. Each commit, Bruno request, SQL script and `inbox.md` line is applied on its own: one that fails is logged, kept in `step_errors` and offered again next run (an inbox line at most three times, then it is listed with the worklog's unusable inbox lines), and the rest of the run goes on. Each tick:

1. **Ingests** new raw events, plus the transcript safety net: missing events from eligible Claude Code transcripts modified in the last 48 hours, including gaps in a session that has some hooks. See [reconciliation, tool verification and the disposable turn cache](session-reliability.md). A new transcript gets a three-minute grace period for its hook to arrive. Further messages keep their place for the next tick without restarting that wait. A session once recorded from its transcript stays followed for as long as the transcript exists, so it can be resumed weeks later. It applies the hooks' rules (`common.capture_mode`: time-only in the data home and the home folder itself, nothing outside the scope, in an ignored folder or in Chitragupta's folders) to each message's folder, and recovers full content only inside a git repo or an include path. The same rules are checked again whenever raw events are read (ingest, minutes, extraction, fallbacks, backfill; `Agent._captured`, once per folder per run): events from a folder that has since become ignored or out of scope are dropped, and events from a now time-only folder keep only their time and the ticket named.
2. **Reads extra sources:** your commits in watched repos, Bruno request edits, SQL scripts, `inbox.md` lines and files in `_drop/`; then **branch tracking** (read-only git and the host CLI, no model): events, branches, parents, PRs and each active ticket's delivery check (see [branch-tracking.md](branch-tracking.md)). With release tracking on, `release.py` runs around that check: before it, each ticket's Jira release and per-repo release branch are resolved and pinned; right after each ticket's check, its stages, flags, next steps and reminders are evaluated (see [releases.md](releases.md)). Then the **developer profile** step (`profile.py`) refreshes local identity suggestions daily, reconciles records after an identity or scope change (backed up first) and caches the session-start profile line, and the **activity** step (`activity.py`) updates your per-repository ledger of authored commits and PRs (see [progress.md](progress.md)).
3. **Extracts.** A session with enough new text is eligible when idle, ended or 20 minutes old. A shorter prompt and answer can qualify on idle or end. Each eligible session makes one `claude -p` call per chunk. Each call gets a redacted digest, with a `=== TURN ticket=<KEY> (<src>) ===` line where each turn starts; chunks split at turn boundaries, and an item the model leaves without a ticket goes to its turn's ticket (items keep `src`). It returns structured JSON: findings, queries, APIs, tables, request calls, DB-flow steps and worklog lines. If the call fails, it backs off and writes a deterministic fallback summary. When the same chunk has failed 6 times (`EXTRACT_TRIES`), the session's later days are tried too; once the model has answered for anything since the chunk's first failure, the chunk itself is the cause and is left out: the day's page keeps a "No AI summary" entry, Health names it for 7 days, and the rest of the session goes on. A model that can't be reached, or a usage limit, never leaves anything out. Its raw events stay until the normal pruning, and `agent rebuild` can extract them again. When Claude refuses it for a usage or rate limit ("You've hit your 5-hour limit", a spend limit, 429), all extraction pauses for 30 minutes.
4. **Merges** the results into `data/` with stable hash ids, so re-running never duplicates an item (a `Worklog note:` time entry the model words differently on a re-run can still be added twice). After the save, three steps derive records from what was saved, with no model, Git or provider call: `dbingest` (the database graph), `companion` (task evidence checkpoints) and `evidence_graph` (the [Evidence Graph](evidence-graph.md) index; at most 25 tickets or about 2 seconds a run).
5. **Renders** the changed Markdown. Your `My notes` sections survive every re-render.
6. **Runs per-ticket features.** It curates the replayable request set (a request whose URL can't be parsed is left out with that reason, a failed or crashed curation waits 15 minutes, then longer; Bruno files, `requests.md`, `replay.sh`; steps that change a shared record are flagged and gated behind `--yes`, see [privacy.md](privacy.md#redaction)) and builds the DB-flow view and artifacts. After 3 failed curations while the model answers, the latest working calls are picked without it. A usage limit or a model that can't be reached (offline, signed out) doesn't count: the ticket is tried again once the model answers something.
7. **Closes days** after `day_starts_at`. Closing consolidates the summary, the standup and the TODOs (the open ones go to the next day that is still open, beside those it has), closes TODOs the branch and PR data shows done, and makes one supersession call per ticket that got new items that day (see [Current items](#current-items)).
8. **Composes the evening Jira worklog** at `jira_worklog.send_at`, and sends it on Slack if connected. When it is due, this comes before the slow parts of the steps above.
9. **Runs MCP jobs**, within the daily budget, if configured.
10. **Commits and pushes** the allowlisted files.
11. **Housekeeping:** updates `health.json`, prunes raw files older than `raw_retention_days` (30) once they are fully read and extracted (on every install, with or without a GitHub remote: raw is never pushed; raw not yet processed is never pruned, and a rebuild from raw reaches back only that far), rotates logs, and writes the nightly backup zip if configured.

### 3. Model and MCP calls

- **Model calls** run as `claude -p` from `.worklog/sandbox`, built by one function (`safety/claude.py`): no tools, nothing pre-approved, `--permission-mode dontAsk`, no MCP servers, this plugin switched off (`enabledPlugins`), a fail-closed PreToolUse guard, no session persistence, and `CHITRAGUPTA_INTERNAL=1` set. The internal marker stops the hooks from recording the engine itself. Prompts ship in `chitragupta/prompts/`; a copy in `<home>/.worklog/prompts/` overrides one.
- **MCP jobs** each get one server, its read tools only, its write tools disallowed, and the fail-closed safety guard (profile `mcp`) that allows only single read statements on allowed connections. See [privacy.md](privacy.md#mcp-jobs) and [safety.md](safety.md).
- **Schema cards** (`data/db-schema/<connection>/<schema.table>.json`) come from one database job per batch of up to 10 tables: `describe_table` for each, one triggers query per schema and one writers query per table, each a single catalog `SELECT` of at most 20 rows with an `ORDER BY`, so the same database gives the same card. The writers query looks for a write verb on the schema-qualified name (or the bare name inside a routine of the same schema); a routine counts as a writer only when its source writes the table, and one that only names it is listed under `references`. Replies are matched by the exact statement that was sent. Query rows may come as JSON or CSV, and descriptions as rows or text lines; an answer with a shortened cell counts as missing. Each card records `sources.{describe,triggers,writers}.fetched_at`: a call that failed, is missing or was changed keeps the previous data, and a known writer missing from a good run stays, marked `missing_since`.
- **Slack** sends run from `.worklog/slack-sender/`, where the Slack server is registered in local scope only, with `--strict-mcp-config` and only that server in `--mcp-config`; the guard (profile `slack-send`) lets only the send tool reach your own user ID.
- **Every side effect** (processes, file writes, network) goes through `chitragupta/safety/`, which checks it against an allowlist and logs every block to `%USERPROFILE%\.chitragupta\logs\security.log`. See [safety.md](safety.md).

### 4. Dashboard

`chitragupta/dashboard/` is a threaded `http.server` on `127.0.0.1`. It reads `data/`, the rendered files and `health.json`. Its only writes are the allowlisted routes in `dashboard/writes.py` (Origin and a per-start token checked, JSON only, size and rate limits): settings through `configstore`, and the actions in `dashboard/actions.py`. `dashboard/dbmap.py` builds the DB map. See [dashboard.md](dashboard.md).

### 5. Database investigation

One backend under `data/db/` serves the dashboard, the CLI, the MCP tools, search and recall
([database.md](database.md)): `dbmodel` (opaque identities, evidence and claims, basis rules), `dbaccess` (approved
scope, principal, generations, `decide()` on every record, revocation, quarantine), `dbconnector` (capabilities,
argument mapping, `postgres` / `mssql` adapters, typed literals, constrained statement builders), `dbstore` (atomic
JSON records under a lock), `dbingest` (schema cards, tickets' DB flows, the link map and your mappings into the
graph), `dbflows` (passports, bounded discovery, flows and their stages), `dbtrace` (plans, jobs in phases, sanitized
observations, investigations, handoff drafts, `database_context`), `dbimpact` (impact, comparison, snapshots, drift and
reconciliation), `dbviews` (bounded projections: one envelope, HMAC-bound cursors, at most 64 KiB) and `dbunits`
(search units). Reads only project cached records; the tick ingests and reconciles; record traces run as
`agent db-trace <job>` through the read-only MCP job with a plan pin the guard enforces. The dashboard's workspace is
`app/pages/db.js` with `app/lib/dbx.js`, its routes `dashboard/dbmap.py` and its protected actions
`dashboard/dbactions.py`.

### 6. Companion

The Companion ([companion.md](companion.md)) keeps one durable record per task attempt in `data/workflows/<w_…>/`,
keyed by profile, Jira binding, canonical repository and clone location; it indexes evidence and decisions and never
copies transcripts, repository files or credentials. `workflowmodel` is pure (requirement baselines, immutable plan
versions, the STATE-01 transition table with separate overlays, the approval dispatch states, coverage scoring,
evidence applicability, reconciliation and the verification ledger); `verificationstatus` holds the one pure decision what
closing a task may claim ([verification-scope.md](verification-scope.md)); `workflowstore` publishes content-addressed
checkpoints and then an atomic head under `safety/workflowio.py`'s OS lock with an expected revision, and recovers by
quarantining incomplete files. `companion` and `companionexecution` hold the explicit actions (save, select, review,
approve, pause, verify, complete, associate a captured session, record a dispatch outcome); `companionevidence` builds
evidence from canonical ticket records with stable IDs, keeps the ingest watermark apart from the acknowledged
cursor, pins cited evidence and runs the tick step `companion` (bounded, after `save`; no model, Git or provider
call). `companionplanning` proposes requirement baselines from cached Jira cards, orders the Daily Planner and
validates plans; `companionjobs` queues the explicit paid jobs (reservation in `modelbudget`, one per task, runner
`agent companion-job <job>`); `jev` is the evaluation adapter whose production transport is blocked. `companiondrafts` (deterministic audience drafts and the decision view), `companionimpact` (impact from recorded links and cached database impact) and `companionattention` (per-profile acknowledge / snooze, presentation only) feed the same projections. CI check runs of your open GitHub PRs are read by `hosts.ci_refresh` inside `gittrack`'s PR refresh and kept per head in the ticket's `git.repos.<repo>.ci`. `companionviews`
is the one bounded projection service for the dashboard (`/api/companion`, `app/pages/companion.js`,
`dashboard/companion_api.py`), the CLI (`cli companion`, `/cg:plan`, `/cg:resume`) and the optional native mod's
MCP bridge (`companion_mcp`, packaged in `companion/`: the read-only `companion_read` plus one navigation action,
`companion_open_workspace`, served by `companionnav` and opened through `safety/browser.py`).

### 7. Evidence Graph

The [Evidence Graph](evidence-graph.md) traces each requirement on a ticket's cached Jira card to plan steps, code
changes, commits, test runs, pull requests and release evidence, every link labelled observed, declared, inferred or
unknown. `graphmodel` is pure (node and edge types, stable ids, the three status rules and the next action);
`graphbuild` reads canonical records only (`load_inputs`: the ticket record, the cached card, Companion workflow
records, branch, PR and CI records, activity ledgers) and assembles one ticket's graph without side effects
(`ticket_graph`); `graphstore` keeps the derived SQLite index (`.worklog/cache/evidence-graph.sqlite`) and the
per-ticket history file (`data/graph/<KEY>.json`, the one part a rebuild cannot recreate), publishes the history
first and the index second, recovers an interrupted publish before anything else, stages full rebuilds for atomic
activation, and runs the tick step
`evidence_graph` under its own lock. `graphviews` answers `summary`, `trace` and `changes` (bounded, paged, scope
checked against the current profile, statuses recombined from the visible workflows at read time) for `cli graph`,
`/cg:graph`, the MCP tool `get_graph`, `/api/graph` and the dashboard's `#/graph` page, the Companion bridge
(`graph_summary`, `graph_trace`, `graph_changes`) and Resume. Reads never write, start a process or open a
connection; verification is always the Companion's ledger, never more.

## Runtime layout

The plugin folder moves on every plugin update. Anything that must keep working between sessions therefore calls a **stable runtime** instead. That covers the scheduled task, the data home's git pre-commit hook, the MCP guard and the generated `replay.sh`.

```
%USERPROFILE%\.chitragupta\          (CHITRAGUPTA_USER_DIR)
  home                               pointer: path of the data home
  runtime\
    run.py                           the launcher (copied from <plugin>\hooks\run.py)
    current                          version only, e.g. 0.6.0
    install.lock                     OS-held writer lock, released on process exit
    pending.json                     present during a publication
    0.6.0\
      build.json                     active generation, digests and private source fingerprint
      chitragupta\                   first generation, also the legacy package path
      user-skill\                    recall-skill template
      third_party\                   shipped assets
      g-<id>\                        later generation with the same three trees
        in-use                       held open by a stable launcher using this generation
  dashboard\<port>.token             shutdown token for the running dashboard
  maintenance.lock                   token owned by the detached maintenance worker
```

The plugin launcher imports the package beside its hooks. The stable launcher reads `current` and the selected version's
`build.json`. An installation without that descriptor uses the original version directory. The first generation stays in
place for an older launcher during transition. A reader pins its generation through the command, including lazy imports.
Retirement skips open generations using a nonblocking file lock on POSIX and Windows file sharing rules on Windows.

SessionStart checks setup, elapsed time, version and file presence only. A detached worker compares SHA-256 digests
of sorted relative paths and file bytes across the package, prompt and dashboard files, shipped extras and launcher.
The source fingerprint identifies the selected checkout independently of its contents. Installation and doctor scan
the actual files. See [install and recovery](install.md#refreshing-a-local-plugin) for timing and selecting another checkout.

Setup, explicit installation and maintenance share an OS writer lock. A changed payload is staged under the runtime,
with unchanged trees linked from installed files where supported. The worker verifies the staged build and rechecks the
source, deferring activation when a tick is busy. It publishes a complete directory without moving the serving tree.
It writes the launcher only if changed, switches the version's descriptor atomically, and switches `current` last on a
version change. A failed switch restores the previous launcher and descriptor. An interrupted update leaves a pending
record for reconciliation. The next plugin worker checks the actual files again and removes abandoned staging.
Cleanup retains the current version and the newest other version, deferring removal of busy generations.

The dashboard captures the serving build once at startup. Ensure compares it to the verified active runtime, including
after an explicit install. The Windows Startup loop waits for a fresh stable-launcher child on each iteration.
A scheduled task uses the installed code and cannot discover a separate plugin checkout.

Run any engine module through the launcher with `py -3 "%USERPROFILE%\.chitragupta\runtime\run.py" <module> [args]`. The modules are `agent`, `setup`, `doctor`, `cli`, `dashboard`, `redact`, `install`, `uninstall`, `runtime`, `plugin`, `migrate` and others.

## Data home layout

The default data home is `%USERPROFILE%\Chitragupta`. The file formats are stable, and changes come only with a forward migration that backs up first.

`state.json` keeps each raw file's read and extracted offsets under `sessions.<id>.files`, keyed `<day>/<session>.jsonl` relative to `.worklog\raw`, so a copied or moved data home picks up where it was and never re-extracts. The `raw-relative-keys` migration (0.5.0) rewrites the absolute keys of older versions after backing up `state.json`.

```
<home>\
  README.md  .gitignore  .gitattributes      pushed (with daily/)
  daily\YYYY\MM\YYYY-MM-DD.md                daily note (pushed)
  inbox.md                                   one line per note / directive (worklog, branch, review keep / move)
  _drop\                                     files dropped here are filed into tickets
  tickets\INDEX.md
  tickets\<KEY>\README.md                    ticket hub: status, the brief, scenarios, findings, timeline, My notes
  tickets\<KEY>\queries.md  requests.md  replay.sh  db-flow.md  payloads\  artifacts\
  knowledge\apis.md  db-tables.md  db-map.md  integrations.md  branches.md
  bruno\                                     one Bruno collection, a folder per ticket; .env never read
  data\meta.json  catalog.json  generated.json  calendar.json  (branches.json: pre-0.2.0, kept as it was)
  data\git\<repo>\events.jsonl  branches.json  prs.json  patch-ids.json  repo.json   branch tracking
  data\activity\<repo>.json                 your authored commits (numstat, state) and PRs for progress (local only)
  data\reflections\YYYY-MM.json             your daily reflection notes, self-reported (local only, never pushed)
  data\days\YYYY\YYYY-MM-DD.json             per-day structured record
  data\tickets\<KEY>.json                    per-ticket structured record
  data\timesheets\YYYY-MM-DD.json            the evening worklog as composed / sent
  data\jira\  data\db-schema\  data\qa-trace\   MCP job caches (local only)
  data\db\                                   database investigation: graph, flows, plans, jobs, your investigations,
                                             impact / comparison results, snapshots (local only; see database.md)
  data\workflows\<w_…>\                     Companion tasks: checkpoints\<sha256>.json, head.json, jobs\, quarantine\
                                             (local only; see companion.md); .budget.json the paid-call ledger,
                                             .attention.json acknowledged / snoozed attention items
  data\graph\<KEY>.json                      Evidence Graph: requirement wording over time and the change journal
                                             (local only; see evidence-graph.md)
  .worklog\
    config.json  state.json  health.json  README.md
    raw\<day>\<session>.jsonl  raw\<day>\time\<session>.jsonl
    cache\  logs\  locks\  backups\  sandbox\  prompts\ (optional overrides)
    cache\profile-candidates.json  cache\profile-context.md   identity suggestions; the session-start profile line
    cache\evidence-graph.sqlite              the Evidence Graph index (derived; rebuilt by `cli graph rebuild`)
    logs\ticks.jsonl                         the last 50 background runs: ok, error, skipped-busy, skipped-upgrade
    cache\condense\YYYY-MM-DD.json           condensed worklog lines (14 days), shared by the sender and the preview
    cache\worklog-days\YYYY-MM-DD.jsonl      a day's measured turns (derived, at most 45 days, safe to delete)
    cache\setup-state.json                  how far the last setup came, and whether you wanted the scheduled task
    cache\session-work.jsonl                which turn worked on which ticket and where (references only, derived, safe to delete)
    cache\jira-active.json                   Home's assigned tickets as last checked (default every three hours)
    cache\jira-active-request.json           latest scope-bound manual request (no ticket contents)
    cache\planner-add\<KEY>.json             tickets you asked to add to the planner, until the next run
    resend_requests.json                     ids of recent Resend requests (2-minute double-click window)
    mcp\allow.json  mcp\readonly-settings.json (for inspection)  mcp\slack.json  tmp\ (replay request bodies, 2 days)
    slack-sender\                            Slack's local-scope folder
    PAUSED                                   present while capture is paused
```

### One record per thing

A ticket's APIs, tables, queries and files, `catalog.json` and the day slots are keyed by pure normalisers (`chitragupta/kbnorm.py`), so a variant never becomes a second record:

| Record | Key |
|---|---|
| API | method + path template: ids, `:id`, `{id}` and `{{var}}` fold to `*`, `-` and `_` are one, the host is not part (every host seen is kept in `hosts`) |
| Table | lower-case, schema-qualified; a bare name joins the one qualified name the ticket (or else the catalog) knows for it |
| Query | the SQL with spacing and case collapsed outside literals, leading session `SET …;` statements and the trailing `;` removed |
| File | the repo-relative posix path; a bare file name joins the one known full path with that name |

Merged records keep every source's lists and days; the keys they replaced stay on the record as `aliases`, so an old `queries.md#q-<id>` link still lands on its query. The hub lists files once, in the Code map, with a Changed column. The 0.5.0 migration `kb5-dedupe-keys` re-keys existing data this way after backing up `data/tickets`, `data/catalog.json` and `data/days`; the next tick then re-renders every view once (`.worklog/cache/rerender-all`).

### Verified file paths

A file counts as changed only when a session's Edit/Write tool call wrote it or a commit has it; a path the model only named is kept with `verified: null`. The `pathcheck` tick step checks each pending path with the read-only `git rev-parse --verify -q <sha>:<path>` (through the work-repo guard; no new git command) against the ticket's branch heads in the record's repo, or that repo's HEAD when no branch is tracked, and records `verified: true` or `false`. Answers are cached per (repo, sha, path) in `.worklog/cache/pathcheck.json`, and at most 40 git calls run per tick. The hub's Code map lists verified files; the rest sit under a collapsed "Unverified paths (n)". Its Changed column reads "yes" for a file a commit of the ticket changed and "edited, not committed" for one only a session's Edit/Write call changed (an attempt that was dropped before a commit, for example). Commits record their file lists when the commit scan finds them (`commits.<sha>.files`); for older commits the same tick step reads them with the read-only `git log --no-walk --name-only` (cached per repo and sha) and sets `committed: true|false` on edit-only files. The 0.5.0 migration `kb5-paths-verified` (backs up the ticket files first) marks existing records pending, because older data can't tell a model's claim from an edit; the check then confirms them.

### Queries that were sent

`queries.md` lists only SQL that was actually sent. Raw events are read with their line number, so each event has a reference `raw/<day>/<session>.jsonl:<line>`. When an extraction is merged, every query the model reports is matched (`chitragupta/sqlsent.py`) against the statements the same session sent: the `sql` / `query` argument of a database MCP call, or a SQL command line in a Bash or PowerShell call. Both sides are compared as the normalised SQL above; the model's `:name` and `?` placeholders match any value, and an MCP argument the hook cut at its size limit matches by its start. A match records `sent: true` and `ref` (the raw line); no match records `sent: false`: the query stays in the data and on the dashboard under a collapsed "Not run (n)", but not in `queries.md`, the hub's count or the day file. SQL scripts you saved keep `sent: null` with their file as `evidence`. The extraction prompt asks for SQL copied verbatim from a tool call, with placeholders only for values that identify a person. The 0.5.0 migration `kb5-queries-sent` (backs up the ticket files first) matches existing queries against the raw files still on disk; a query whose raw is gone keeps `sent: null` and stays listed.

### Current items

A ticket keeps every item it ever recorded; what changes is which ones are current.

- **The extractor sees each candidate ticket.** `ALREADY_RECORDED` (at most 20,000 characters) is split evenly between the session's candidate tickets, each filled with its newest items first (superseded and archived ones left out), and it is recomputed before every chunk, so a later chunk sees what the earlier ones recorded.
- **TODOs close from git.** A TODO item, or a day's open TODO, about a git action (rebase, push, open or raise a PR, merge, cherry-pick to a target) gets `status: "done"` and `closed_by` (`pr:<n>` or `branch:<name>`) once the ticket's branch and PR data shows it happened: a PR from the ticket's branch (to the named target, after the TODO was written) covers opening it, pushing and rebasing; a merged PR covers a merge; a branch on the remote with nothing left to push covers a push. It runs whenever the ticket's branch picture changes and when a day closes. A day's `open_todos` and `carried_todos` are objects `{text, ticket, closed_by}`; closed ones stay in the day and are not carried. The 0.5.0 migration `kb5-todo-objects` (backs up `data/days` and `state.json`) turns the older strings into objects; nothing is dropped.
- **Supersession at day close.** For each ticket that got new items that day, a `claude -p` call (purpose `supersede`, `models.supersede`, else `models.consolidate`; prompt `prompts/supersede.md`) gets the ticket's root causes, findings, decisions, fixes, how-it-works items, TODOs and your notes (id, kind, title, 300 characters of detail, day, status; newest first, at most 160 items / 60,000 characters per call) and returns `{id, subject, status, superseded_by}` per item. A ticket with more candidates gets more calls in the same run: each batch holds all its root causes, decisions, fixes and notes plus the next slice of the rest, newest first, until every current candidate was sent once; the budget is checked before each call. The prompt treats a later item, correction or note that says an earlier claim was wrong, retracted or reverted, and an item saying work was abandoned or reverted, as superseding the earlier claim or the work. Only ids that exist are applied, only `subject`, `status` (`current`, `superseded`, `hypothesis`, `confirmed`, `done`) and `superseded_by` change, never the text; your own notes (inbox lines) are never superseded by a model item. The call is recorded in the model-spend ledger and waits for tomorrow once `budget.model_daily_usd` is reached (logged in `agent.log`).
- **Views.** The hub and the dashboard show only current items in each section; done TODOs sit under a collapsed "Done (n)" with what closed them, and replaced items under a collapsed "Superseded (n)", each linked to the item that replaced it. The SessionStart context lists current items only.

### Items that may belong elsewhere

When an extraction is merged, a new item is checked against its ticket (`chitragupta/offticket.py`) and flagged with `review: {why, suggest, at}`, never moved or deleted, when (a) it names another ticket key and not its own and shares no file, table, endpoint or title word with this ticket, unless the prompt of its turn (or a pasted Jira title) named this ticket (`suggest` is that other key; an item that says how the two relate, such as "ABC-1002's commit is the fix", shares a word and stays); (b) its ticket came from the branch, an earlier turn or the model, and it shares no file, table, endpoint or title word (four letters or more, common words left out) with the ticket's current items or its Jira title; or (c) it is about the worklog tool itself (`.worklog`, `/cg:`, Chitragupta) while the ticket is work. Flagged items stay out of the hub's sections, the day-close input and the dashboard's kind groups, and sit under a collapsed "Needs review (n)" with their reason and the two inbox lines that resolve them:

| `inbox.md` line | Effect |
|---|---|
| `ABC-1001: keep <id>` | Clears the flag (`review: null`, `review_kept`); the item is current again and is not flagged again when updated |
| `ABC-1001: move <id> ABC-1002` | Copies the item to ABC-1002 (`src: "user"`, `moved_from`) and archives the original (`archived: {at, reason: "moved to ABC-1002"}`); nothing is deleted |

The migration `kb5-review-recheck` (backs up the ticket files first) re-checks items flagged before rule (a) looked for shared words: one that would no longer be flagged gets `review: null` and `review_cleared: {at, reason}`. Items you kept or moved are never touched.

### Title and status

A ticket's `title` comes only from its Jira card or from you (`title_source` `jira` or `user`). A guess from the model or the branch name is kept as `title_hint` and only ever shown small, labelled "hint"; until a card arrives the key stands alone. The status is two fields: `jira.status` from the card and `status_inferred` from day close; neither overwrites the other, and the hub shows both ("Jira: QA COMPLETED · Inferred: in_progress"). `status` is still written, computed (the Jira status when a card exists, else the inferred one), for older readers. The 0.5.0 migration `kb5-title-status` moves existing guessed titles to `title_hint` and splits the status, after backing up the ticket files it changes.

### What the brief draws on

Extraction digests start each activity line with its raw line number (`[10:02 L57]`), and an item the model ties to a line keeps it as `ref: "raw/<day>/<session>.jsonl:<line>"`. An item the model gives no line gets the line of the turn it happened in (the turn's prompt, found by the item's time); an item without a time gets none. An item's time is stored as `HH:MM` even when the model wrote a date with it. An update (`updates: <id>`) from a session older than the item's current version (by day and time, as when a failed session is retried after later days) never replaces its title, detail or confidence: it joins the item's `history` and adds its evidence; a newer one replaces the text as before. How-it-works items carry `phase` (`before` the ticket's fix, `after` it, or `both`); the item kind `risk` holds a regression, side effect or open concern the session showed. Fix items have `state`: `proposed` until a file they name (its repo path, or its file name as a whole word) is changed by an Edit/Write tool call or a commit, then `applied` (with `applied_by` edit or commit, `applied_file`, `applied_at`); nothing turns it back. All of these are optional fields: older items simply have none (a fix without `state` reads as proposed).

A shell call that runs a test runner (pytest, `python -m unittest`, `mvn test`, `gradle test`, `npm test`, `go test`, `dotnet test`, `bru run`, …) becomes a `tests` record on the turn's ticket: `{id, at, day, session, command (redacted, ≤ 200 chars), status passed|failed|interrupted|unknown, exit?, counts?, ref, context?, head_basis?}`. The hook keeps only the status, exit code and counts from the tool's output (`chitragupta/testruns.py`); no model is involved, and the newest 50 per ticket are kept. The optional `context: {head, location, repo_id?}` with `head_basis: "observed after run"` is the commit HEAD named when the command returned: `common.read_head` reads it from the repository's `.git` files (no process; bounded reads; a linked worktree's own HEAD with the shared refs; unknown for anything malformed, oversized or moving), and only for a command that neither changes directory (`cd`, `pushd`, `Set-Location`, `-C <dir>`, `--git-dir`, `--work-tree`) nor can move HEAD (`git checkout|switch|reset|rebase|merge|pull|commit|cherry-pick|revert|stash|worktree|bisect|am`). `repo_id` comes only from an activity ledger already kept for that location. It states what was checked out after the run, not what the test ran against; working tree, configuration and environment stay unknown, so such a run can be historical or unknown for a task, never current on its own. Records written before this have no `context`. A failing call that Claude Code reports as a tool error never reaches the PostToolUse hook, so a missing run is not proof that none failed.

The Jira card (`data/jira/<KEY>.json` → `card`) keeps the issue's description (≤ 3000 chars) and its last 10 comments (`{id, at, text}`, ≤ 500 chars each, no author), both redacted, taken from the `jira_get_issue` result without a model. They stay local, like the rest of `data/`, and the brief uses them as Recorded sources (`jira:<KEY>`).

### The ticket brief

`tk["brief"]` (`chitragupta/brief.py`) is what a colleague needs to understand a ticket in one minute, in seven sections: Root cause (≤ 60 words, with confidence confirmed / likely / hypothesis, or "Not found yet" plus the leading hypothesis; a Story or Task calls it "Why this change"), Helpful findings (3–7, ≤ 25 words each, at most one "Ruled out:"), How it works today (3–6 steps, ≤ 80 words), Proposed fix (≤ 60 words plus the rejected alternative), Fixes made, How it works after the fix (the same steps, plus "Verified: …" or "Not verified yet" and how to verify), and Possible cons (≤ 5, ≤ 20 words each, labelled Recorded or Suggested, at most 2 Suggested). The whole brief stays near 400 words.

- **Input.** One model call (`models.brief`, else `models.consolidate`; prompt `prompts/brief.md`, JSON schema `prompts/schemas/brief.json`) over the ticket's *current* items (not archived, not superseded, not flagged for review; files not proven false; queries not proven unsent), each with its id, plus deterministic facts with ids of their own: `commit:<sha7>`, `pr:<n>`, `jira:<KEY>` (title, type, status, description, last comments), `query:<id>`, `table:<schema.name>`, `replay:<step>`, `test:<id>`, the delivery stage and the verified files. Never raw events; capped at about 25k tokens, newest and best-evidenced items first. The prompt treats the Fixes made list, the delivery stage and the Jira status as facts no sentence may contradict, and asks for the root cause as one statement that leads with the original cause, then the layer that undid a fix, if any.
- **Epics.** A ticket whose Jira type is in `jira.parent_issue_types` gets no brief and no model call. `brief.view` returns its children instead: tickets whose Jira card names it as parent, or that a pasted breadcrumb put under it (`Shop / ABC-1000 / ABC-1001` records `crumb_parents: ["ABC-1000"]` on ABC-1001), each with its key, title, status and one line (your root-cause note, else its brief's root cause, else its current root cause, else the first sentence of its problem). An Epic's hub README is only that summary, its timeline, a collapsed "Archived (n)" with the items recorded under it earlier and your notes: no TL;DR, problem, tables, APIs, integrations, code map, queries or DB flow (its `queries.md` says it is an Epic). The dashboard API and the export give an Epic `epic: true` and empty DB flow, requests, queries and files, and those tabs say "This is an Epic: its work is under its child tickets."
- **Validation.** Every claim must cite at least one of those ids. A claim that cites nothing, cites an unknown, superseded or other-ticket id, or names a path, table, endpoint or class the ticket's records don't contain (a path the path check proved false never passes) is dropped and listed in `brief.dropped` with the reason, and the count is logged. Limits are kept by dropping whole claims, never by cutting a sentence. A Suggested con must cite a fix item. The root cause's confidence is never higher than its cited items'. "Verified" needs a cited passing `test:` record or a replay step; without one, a Jira status listed in `brief.verified_statuses` (QA COMPLETED, QA PASSED, READY FOR RELEASE, DONE, CLOSED, RESOLVED by default) shows "Verified by QA (Jira: <status>)", cited `jira:<KEY>`, whatever the brief was written with; otherwise it is "Not verified yet".
- **From the data, never the model.** The "Fixes made" list (commits, PRs, the delivery stage reached) is computed when the brief is shown (`brief.fixes_made`) and never stored; the model adds one sentence, dropped when there are no commits or PRs ("Not started"). Statuses come from the Jira card and day close.
- **Your corrections win.** An inbox note `ABC-1001: root cause: …` (also `fix: …`, `cons: …`) replaces the model's wording for that section, cites the note, is recorded in `brief.overrides` and is applied again on every regeneration and every view.
- **Shape.** `{v, kind (bug | story), generated_at, model, tokens {in, out}, cost_usd, source_hash, sections {root_cause {confidence, claims}, findings {claims}, before {steps}, proposed {claims, rejected}, fixes_made {summary}, after {steps, verified {state, text, cites}}, cons {claims}}, overrides, dropped}`; each claim is `{text, cites[], label?}`. An empty section shows "Not recorded yet". Surfaces render only `brief.view(tk)`, which adds the header (title, Jira type and status, inferred status, delivery stage, repos, branches, PRs), the Fixes made list, the staleness marker and, before the first brief, a fallback (the current root cause, the stage and the TL;DR).
- **Staleness.** `source_hash` covers the current items and the facts. When it no longer matches, the brief is shown with "New findings since <time>" (`brief.stale`) until it is regenerated.
- **When it is written.** Never per tick. When a day closes, for that day's tickets whose `source_hash` changed (and any ticket a cap skipped earlier, kept in `state.json` `brief_pending`). Tickets without a brief go first, then the ones that waited, then the oldest brief, so every active ticket gets its turn however many there are. Health records what was made and what was skipped and why (`briefs`: `budget` for the spend, `daily cap` for the count). On demand with `/cg:ticket <KEY> --brief` or the dashboard's Refresh brief (action `brief-refresh`), both under the agent lock and re-rendering the ticket's hub. Every call stays within `brief.daily_cap` and `budget.model_daily_usd`; unchanged inputs never make a call. A rebuild calls `brief.generate(key)` after re-extracting.

### The brief in the hub

The hub `README.md` starts with `## Brief`, rendered from `brief.view(tk)` like every other surface: the root cause with its confidence, helpful findings, how it works today and after the fix, the proposed fix, fixes made (from git and PRs) and possible cons (*Recorded* or *Suggested*). Each claim's evidence is a Markdown footnote (`[^1]`) that links to the item's anchor further down the same file (every item line starts with `<a id="i-<id>"></a>`, plus one per alias), to `queries.md#q-<id>` or to `requests.md`; commits, PRs and tables are named in the footnote. Until a ticket has a brief, the section says so and shows the current root cause. Everything after it is unchanged.

### Rebuilding a ticket from raw

When a hub holds items from before an attribution or extractor fix, `agent rebuild` re-derives it from the raw events still on disk (raw is kept `raw_retention_days`, so a rebuild reaches back only that far). It runs from the CLI, not as a `/cg:` command:

```
py -3 <plugin>/hooks/run.py agent rebuild ABC-1001 ABC-1002 --dry-run
py -3 <plugin>/hooks/run.py agent rebuild ABC-1001 ABC-1002 [--cap-usd 4] [--no-brief]
py -3 <plugin>/hooks/run.py agent rebuild --all --dry-run
```

- **Scope.** Every raw session-day whose turns, under today's attribution (prompt → own repo's work branch → carry; parent issues never) and today's capture rules, touch a selected ticket (`--all`: every session-day), plus the session-days that produced the selected tickets' existing items. A session-day is extracted once, whatever number of selected tickets it touches.
- **Dry run.** Writes nothing and prints `{tickets, parents, sessions, days, chunks, est_usd, model, cap_usd, over_cap}`. The estimate is the number of chunks times the average cost of an `extract` call over the spend ledger's most recent 7 days with such calls (`health.json` `model_usage`), else `rebuild.est_usd_per_chunk`; plus, per selected ticket that is not a parent issue, one supersession and one brief call at the ledger's averages (else $0.06 and $0.10; no brief cost with `--no-brief`).
- **Refusal.** A real run whose estimate is over the cap (`--cap-usd`, else `rebuild.cap_usd`, 8) changes nothing and exits 1.
- **Lock and backup.** A real run takes the agent lock (waits up to 5 minutes for a tick, else reports `skipped`), then copies the selected tickets' `data/tickets/<KEY>.json` and `tickets/<KEY>/`, the affected `data/days` files, `data/catalog.json` and `.worklog/state.json` to `.worklog/backups/chitragupta-rebuild-<timestamp>/`, keeping their paths relative to the home.
- **Nothing is deleted.** Every extracted item of a selected ticket gets `archived: {at, reason: "rebuild <timestamp>"}`: kept in the record, out of every current view, listed under the collapsed "Archived". Items you wrote stay current: inbox notes, copies you moved with `move <id>`, items whose review you resolved with `keep <id>`. A parent issue (its Jira type is in `jira.parent_issue_types`) has its items archived with the reason "parent issue: work belongs to its child tickets", gets no new ones (re-extraction files that work under the child its turns name) and its hub becomes the Epic summary of its children; the breadcrumbs in the scope's prompts are recorded as `crumb_parents` on the way.
- **Re-extraction.** Chunk by chunk through the normal extraction (purpose `extract`, the same prompt, `TURN` markers and per-chunk default ticket, `ALREADY_RECORDED` recomputed between chunks; `CHITRAGUPTA_LLM_CACHE` answers are reused). Results merge only into the selected tickets (`--all`: every ticket); those for other tickets or for no ticket are counted in `ignored` and logged. An item extracted again with the id of one the run archived comes back current (its older first day, evidence and history kept); a retitled item gets a new id beside its archived original. The day's activity lines and its Jira-worklog lines are not re-derived. Requests and replay, artifacts, test runs, Bruno files, git data, the Jira card, titles, queries, tables, APIs and "My notes" are not reset (new ones merge in as usual).
- **Spend cap mid-run.** Before each model call the run's spend is checked against the cap; when it is reached the run stops cleanly, keeps what was merged and records its progress in `state.json` `rebuild_progress.<scope>` (the session-days done). Running the same command again continues: nothing is archived twice and only the remaining session-days are extracted.
- **Minutes.** Each affected day is recomputed with the current time model, the whole day as a tick would (so other tickets' rows that day can change too); every day/ticket row keeps its earlier value once as `minutes_before_rebuild`.
- **Then** supersession (one call per selected ticket with at least two candidate items) and, unless `--no-brief`, `brief.generate` for each selected ticket that is not a parent issue, both within `budget.model_daily_usd` and the run's cap. The hubs and the INDEX are re-rendered through the normal render; daily files are not touched (already-pushed days keep their text until something else re-renders them).
- **Record.** The run prints `{…, backup, archived, restored, calls, usd, new_items, ignored, failed, stopped, minutes {day: {ticket: {before, after}}}}`, appends `{at, started, scope, sessions, chunks, calls, usd, archived, new_items, backup, stopped}` to `health.json` `rebuilds` (last 10) and logs a line to `agent.log`; its model calls are in the spend ledger like any other.

## Outside the data home

| Path | Written by |
|---|---|
| `~/.claude/skills/chitragupta/SKILL.md` | setup: the model-invoked recall skill |
| `~/.claude/CLAUDE.md` (block between `<!-- chitragupta:start -->` and `<!-- chitragupta:end -->`) | setup |
| Task Scheduler `\Chitragupta`, or the Startup-folder `Chitragupta.vbs` fallback (Windows); `~/Library/LaunchAgents/dev.chitragupta.tick.plist` (macOS); `~/.config/systemd/user/chitragupta.service` + `.timer`, or one crontab line marked `# chitragupta` (Linux) | setup |
| `<path>/shares/` of a folder share target; `<home>/share/<name>` clone of a team Git repo (commits and pushes of `shares/` only) | `/cg:share`, the dashboard's Share |
| `<home>\.git\hooks\pre-commit` | the tick: allowlist and redaction check |
| Start menu `Programs\Chitragupta.url` (and `Desktop\Chitragupta.url` when you ask for it) | setup: the dashboard shortcut |
| `<storage.local_backup_dir>\worklog-kb-<day>.zip` (the last 7 kept) | the tick: the nightly backup, only when `storage.local_backup_dir` is set |

`uninstall` removes the recall skill, the CLAUDE.md block (backup first), the scheduled job, the dashboard shortcuts and the data home's pre-commit hook when it calls the runtime, plus the runtime and the pointer. It keeps the share targets' `shares/` folders and the share clones (shared work, like the data home itself) and the backup zips in `storage.local_backup_dir`.


## Item merges and history

Owner wording is authoritative only for inbox or explicit user provenance; extractor note kinds remain updateable. Identical retries do not count as updates, and evidence is capped at ten entries. A stable-id re-mention keeps the richer detail and advances provenance without raising confidence. Explicit `updates` corrections can replace shorter text and confidence; older retries cannot replace newer text.

History snapshots omit evidence and deduplicate title, detail and confidence. Inline history keeps the first version plus the newest four in date/time order, so the last entry is the previous version. Overflow is appended to `data/history/<KEY>.jsonl` through the safety layer. Existing archive content is read once to skip repeated item/content keys; archive files are never rewritten or truncated. Rebuild restoration unions old and re-extracted history before applying the cap.

The forward-only `kb51-history-compact` migration backs up canonical tickets and existing archives before changing them. Previously lost text cannot be reconstructed.

## Brief evidence and verification

Case and whitespace changes do not invalidate brief inputs; substantive text, confidence, status and deterministic facts still do. A model citation `item:<id>` resolves only when that exact id is current on this ticket. Unknown, historical and differently prefixed ids fail validation.

Brief views read passing tests and replay directly rather than building generation context. Older passing-test citations survive beyond the fifteen-test generation window. Jira-only verification is recomputed from the current status and `brief.verified_statuses`; reopening a ticket or removing a matching status revokes it unless current passing evidence independently supports it.

## Supersession budgets

The final supersession batch adds already-seen current comparison context when it fits. Every call needs at least two candidate ids after context selection, including the final batch; a context-free singleton waits rather than spending a model call.


## Per-record turn provenance

Queries, tables, APIs and files follow their own turn when no explicit ticket is given. A trusted raw-line time takes precedence over model time; a sent SQL event supplies its actual time and raw reference. Agent extraction and rebuild pass the same raw-line time map. The model returns a raw line reference rather than a redundant time field for these records; code stores the derived time and attribution source. Older cached outputs with time remain supported. The backed-up `kb51-record-provenance` migration marks unknown older sources as `legacy` and leaves unknown times empty; it never moves historical records.


## Turn routing

Within the highest-priority prompt source (own words before pasted Jira text), a multi-ticket prompt prefers the work branch's ticket when named. Otherwise own words retain the first named ticket; breadcrumbs keep their last child. Configured base patterns, including ticket-bearing shared hotfix targets, do not provide a work-branch ticket. Explicit release and detached branches stay excluded.

A follow-up continues the immediately previous session turn within thirty minutes of Claude's answer to it (that turn's last stop event), or of its start when it has no answer yet. System task notifications can inherit its ticket from any source, including earlier notifications. A typed prompt of at most twelve words naming no ticket inherits only if the previous ticket came from own words (`prompt`), or a `carry-recent` chain rooted in own words. Notifications preserve that origin flag; a notification rooted in pasted or branch evidence does not start an own-words chain.

All other unnamed prompts use branch, then general carry. A longer question decided by the branch ends a recent-carry chain. Each new eligible turn starts a new thirty-minute window; tool events do not renew it, and every event keeps the turn's original ticket.

Only that own-words chain makes a turn your own words for the Jira worklog (`_own`): a ticket reached through the general carry or the branch never is, however recently you named it. A continuation counts as a plain mention (`_intent` `named`), never as a new switch, so an `active:` pick made since then still decides.

A `/cg:` command (`/cg:ticket ABC-1002`, `/cg:log active: …`) is a lookup in the worklog, not a ticket selection: its turn keeps the previous turn's ticket, changes neither the carry nor the window, and is never your own words.

The work day is cut at `day_starts_at`, so one turn can span two raw files. Each session's file is read with the tail of the same session's previous work-day file as context only (`agent.prev_day_seed`: from its first prompt within the last 256 KB, 1 MB or at most 4 MB). A turn that runs past the boundary keeps its prompt's ticket, and a short follow-up within thirty minutes still continues it; the general carry does not cross the boundary. A `/cg:` command that is the session's first prompt of the new day keeps yesterday's turn only within those thirty minutes; later it gets the branch's ticket, as a first prompt does. The engine derives these decisions from raw events; capture hooks stay stateless.

A configured prefix anywhere in a branch name wins over another uppercase key in it. Without one, an unconfigured key counts (and its prefix is learned) only when it is not a known look-alike (`common.not_prefix`: branch words such as `BUG`, `ISSUE`, `WORKTREE`, and tool or version names such as `S3`, `V2`, `OPENAPI3`); `/cg:setup` uses the same list and also never suggests `DEV`, `QA`, `UAT`, `TASK`, `STORY` or `CI`, which a branch's key still counts as (`common.PROJECT_LIKE`). The knowledge pipeline (test runs, requests, artifacts, `worklog-*` blocks, the untracked-files sweep) files work under the turn's ticket (`_t`), never under a ticket of its own; a minutes recompute sets a repo/branch group to 0 when its time moved to a ticket, and a day whose events all dropped out keeps no minutes.

## Record routing review

K8 checks query SQL, table and endpoint names, and their purposes at merge time, using the same ticket overlap rules as findings. Suspect records carry a review flag and remain stored in place. A record cannot establish its own overlap; flagged and explicitly other-ticket records do not establish overlap for one another. Owner-kept records remain kept. The forward-only `kb51-record-review` migration backs up tickets before adding these flags to existing records.

Record review rows appear alongside findings in Needs review. Inbox keep/move accepts the exact query id, qualified table key or API key (including its method). Keep records the owner decision; move copies content to the destination with user provenance and archives the source. Query ids are recomputed for their new owner. Repeated moves do not duplicate records.

Review commands accept one token or an HTTP method followed by a slash-prefixed path. An unresolved command is logged and preserved as a normal inbox note; it never consumes owner text.

## Record relevance

Queries, tables, APIs and files carry additive `relevance` (core/supporting/noise), `hidden_reason` and `variant_of` fields. DB-flow scenarios have the same tags, shared by raw and consolidated entries. The backed `kb51-relevance` migration preserves every record. Unresolved review and archived records never enter core lists. SQL metadata/catalog, shell wrappers, unrecorded results and test-data hunting are noise; current brief citations protect useful results. Literal-only variants point to the newest query of each absent/present outcome; distinct projections remain distinct evidence. Until the brief selects core records, eligible candidates remain recorded and reachable rather than being lost to a word-overlap ranker. Brief picks validate ids, query roles and caps before changing relevance.

Core picks travel in the existing brief generation call, with at most five identified query/role pairs, six table keys, five API keys and scenario relevance. Unknown, archived, reviewed or deterministic-noise picks are rejected and logged in the brief record. Relevance output is excluded from the input freshness hash. Flow consolidation receives the Jira problem and current root cause/fix records and filters the default flow by scenario relevance; original raw flow stays recorded.

## Focused ticket surfaces

After relevance migration, the hub and dashboard lead with the brief and up to five queries, six tables, five APIs, twelve flow steps and committed changed files. Before brief choices exist, lists say Recorded (not yet ranked). Ordering uses selected cause/fix-design/verify roles, then citations, sent status and recency; ids only break ties. Full findings, files, tables, APIs, raw/consolidated flow and queries remain reachable through collapsed All recorded sections and generated `all-recorded.md` / `queries-recorded.md` companions. This keeps the main hub and query guide small without shortening the stored evidence.

The initial ticket API skips archived bodies, hub text and heavy tab content. A validated `section` query loads findings, queries, tables, APIs, files, notes, requests, DB flow, artifacts or branches when opened. Exports and default MCP/SessionStart context carry core lists; SessionStart remains bounded to 4,000 characters. Global catalogs and DB maps project eligible core/supporting owning-ticket records without rewriting canonical evidence, including schema/link-map filtering. Legacy unmigrated files keep their former view until classification runs.

Focused views retain labelled title hints when Jira has not supplied a title. Core scenario effects and query links connect the flow to verification; query companions explicitly show sent status and raw references, including SQL without a recorded result. My-notes blocks remain preserved in the hub and recorded companion.

## Logical changes in ticket summaries

Change facts use delivery patch-id groups, with cherry-picked SHA citations retained as aliases of the same logical change. Commits without group evidence remain separate. Commit capture excludes `refs/stash` and stash snapshot subjects; old snapshots stay stored but do not appear as delivered changes.

## Six-question summary

`brief.summary` (v1) retains six named sections (`problem`, `root_cause`, `changed`, `verified`, `unknowns`, `next_action`) plus an explicit `next_action` claim. The original seven-section `brief.sections` remains intact. The `kb51-summary` migration backs up tickets before deriving a summary from existing evidence; it makes no model calls.

The existing brief call also returns cited unknowns and a concrete next action. Jira supplies the problem, validated current evidence and owner notes supply the cause, delivery patch groups supply changes, and recorded tests, replay outcomes, verify-query results and QA status supply verification. A saved replay plan or expected response alone proves nothing. Current ids are rechecked on every read without rebuilding the generation corpus. Only inbox/user provenance gives a note priority over other evidence. All generation facts participate in freshness; relevance output does not feed back into its own hash. Empty questions say Not recorded yet, and absent execution evidence says Nothing verified yet.

All default summary surfaces consume the same six-question view. Markdown keeps Full brief collapsed; the dashboard and export use an accessible disclosure and test-evidence anchors. SessionStart stays within 4,000 characters, and Epic children get six compact answers on one row. Synthetic golden artifacts cover the README, embedded export summary and normalized SessionStart text.

Summary changes show the newest three logical groups, preferring further reached delivery targets on date ties, and count earlier changes without adding evidence ids. Grounded model unknowns lead, followed by current delivery gaps and fallback blockers, questions, then risks, newest within each kind. Archived, superseded and review items stay excluded.

K8 record checks prepare one good-record word profile per ticket per extraction merge or backed migration. Per-record word counts exclude the record itself while retaining independent overlap from other accepted records.

Host CLI PR refreshes list a repository once and filter due source branches locally. A moving tip with an already open PR waits for the normal refresh interval. Capped repository lists retain previous checks and report an error rather than claiming complete results.

Background branch refreshes attempt fetches for at most two due repositories per tick, rotating from a saved cursor even after a network failure. Explicit `/cg:check` retains its immediate fetch of the selected repositories.

Path verification shares its git-call budget across pending tickets and rotates the starting ticket. Recorded/cached commit file lists settle edit-only committed flags first. Branch checks prefer the remote tip, use per-SHA path answers, and mark missing local folders `unknown-repo` once rather than leaving them pending.

For many pending paths, one guarded read-only `git ls-tree` reads a commit tree and caches membership answers for those paths; it never stores file contents or a full tree. Missing commit objects cannot poison an entire file-list batch.

Each background run records monotonic total and per-step milliseconds in `ticks.jsonl`, including failed steps. The sources duration includes its separately reported branches duration, and a message sent between two sessions or before the branch step counts in the extractions or sources duration as well as in the worklog's. Health warns when the latest completed run within an hour exceeded 60 seconds and lists its slowest steps.

Branch commit-fact caches treat an empty own-commit list as a valid answer. Their signature includes local, remote and parent tips, so unchanged empty branches do not force repeated ticket rewrites while remote movement still invalidates delivery facts.

Default query selection uses up to five key queries (cause, fix-design, verify) and three context queries. The hub headline keeps five key queries; query companions, dashboard, MCP and exports show Key queries then Also used. Unranked query views show at most eight with an honest unranked heading. The existing brief call receives each eligible non-noise query with date, sent status and the first 160 whitespace-collapsed SQL characters; canonical SQL and projection distinctions stay intact. Runtime validation enforces both category caps and current eligible ids.

Dashboard query citations open All recorded when their target is outside the default list, then focus the evidence after lazy loading (up to five seconds).

Epic guards also apply to focused query companions, SessionStart and API core projections. Canonical child records stay retained and available in the recorded companion; the Epic default shows the children roll-up.

## Time projections and assignment refresh

```mermaid
flowchart TD
    Events[Session events] --> Engine[Turn intervals and shared sweep]
    Engine --> Day[Saved day and ticket slots]
    Day --> History[Today, history, progress and daily notes]
    Day --> Combined[Adjusted day totals]
    Engine --> Combined
    Manual[Calendar adjustments] --> Combined
    Combined --> Reports[Week, month, CSV, CLI and MCP]
    Engine --> Evidence[Local and Jira attribution]
    Points[Commits, requests and Jira comments] --> Evidence
    Evidence --> Draft[Measured entries and Jira deductions]
    Manual --> Draft
    Draft --> Review[Receipt checks and explicit review]
    Combined --> Details[On-demand time breakdown]
    Draft --> Details
```

See [time and assignment changes](time-and-sync.md) for interval rules and the independent assignment queue.
