# Privacy and data

Chitragupta records your work sessions, so it holds sensitive material by design. This page covers four things: what it keeps, what can leave the machine, how values are masked, and where the protection stops.

## What is captured

[Other assistants](assistants.md) require explicit setup. Their hooks use the same folder rules
and masking, retain no transcript path and store only test facts from tool responses. As with
Claude Code, the background task can file eligible artifacts from recorded edits. Enabling
automatic recall shares cached ticket text with the selected assistant. Any separately configured
MCP server remains available when capture is paused.

The hooks record five Claude Code events into `<home>\.worklog\raw\<work day>\<session>.jsonl`:

| Event | What is kept |
|---|---|
| SessionStart | The session's folder, repo, branch, ticket and model |
| UserPromptSubmit | Your prompt, up to 4,000 characters (a longer one keeps its beginning and its end) |
| PostToolUse | The tool's **input**, not its output. For a shell command: the command and its description. For HTTP commands such as curl or `Invoke-RestMethod`: the HTTP status and the *names* of the response's JSON keys, never the values. For a test runner (pytest, `python -m unittest`, `mvn test`, `gradle test`, `npm test`, `go test`, `dotnet test`, `bru run`…): the status and the pass/fail counts, never the output. For files: the path. For MCP tools: the arguments. |
| Stop | Claude's last message, up to 12,000 characters, plus any `worklog-requests` / `worklog-dbflow` blocks |
| SessionEnd | The fact that the session ended |

The [debugging assistant](debugging.md) also listens for PostToolUseFailure. It reads a limited part of the error in memory and adds no raw event for a failed call. Its summary contains redacted excerpts from matching historical tickets and goes into the active Claude Code conversation. The dashboard's local preview stores references and fingerprints only.

All of it passes through redaction (see [Redaction](#redaction)) before it is written.

The hooks never call a model and never touch the network. Only two hooks are waited for: SessionStart (a 10-second budget) and, when you type a `/cg:` command, a UserPromptExpansion hook that stores only that prompt's ID and the session ID in `<home>\.worklog\cache\cg-active\<session>` for the safety guard ([safety.md](safety.md)); it records no prompt text.

[Engineering insights](dashboard.md#engineering-insights) reads local ticket records within your personal scope.
The dashboard keeps fingerprints, dates and ticket keys in a temporary in-memory index and caches the
displayed results. It shows redacted labels and relative file paths. SQL statements and results stay on
their original tickets. Opening insights creates no files and contacts no provider or model.

[Context budget](dashboard.md#context-budget) keeps local samples under `.worklog/cache/context-budget-v1/`.
Each sample has a time, a fixed operation name and two token counts (one can be missing). It stores no text,
arguments, session or ticket IDs, file paths, workspace names or job identifiers. The session hook observes
retrievals only where full capture is allowed. Background calls use the model ledger independently. Normal
maintenance removes samples older than the 30-day window. Deleting this cache removes the retrieval history
and individual samples. The existing model ledger and spending limits remain intact.

### What is not captured

- **Sessions inside the data home**, such as asking Claude about your own worklog. Only a timestamp and the ticket you mention are recorded, so that the time counts, never the content.
- **Sessions in your home folder itself** (not a repo or folder below it). They are time-only too: a timestamp and the ticket you mention. Their time counts toward the day; without a ticket it is the day's unassigned time.
- **A folder with a `.worklog-ignore` file, and everything below it.** The marker counts in the session's folder, its repo root or any folder above them, up to your home folder (or the drive root outside it). So a repo nested inside an ignored checkout, such as its own `.dev-home`, is ignored too. Nothing is captured there, the background transcript scan skips it too, and no file in it is filed as a ticket artifact, even when a session elsewhere edits it. Events recorded there before you added the marker are dropped when they are next read, so they are never extracted afterwards.
- **Anything while capture is paused**, from `/cg:pause` until `/cg:pause resume`.
- **Folders outside `capture_scope.include_paths`, or inside `capture_scope.exclude_paths`.**
- **The engine's own `claude -p` and git processes.** They carry `CHITRAGUPTA_INTERNAL=1`, and the hooks ignore them.

A **transcript safety net** reads Claude Code's own session transcripts from the last 48 hours. It checks for missing events even in a partially recorded session, and it obeys the same rules, checked for each message's folder: nothing from an excluded or ignored folder or from Chitragupta's own folders, and only time-only lines for a session inside the data home or in your home folder itself. Because it can't see who started a transcript (another tool's background run, for example), it recovers full content only for work inside a git repo or a `capture_scope.include_paths` folder.

[Recovery](session-reliability.md) rechecks directory rules at each message. Pause and resume record
local exclusion times. A pending tool stores a hashed identifier, an invocation address and a checksum.
The optional turn cache holds attribution metadata such as local folders, branch, ticket keys and times.
It contains no prompt text, response bodies or file contents. Treat the entire data home as private.

## What stays local

Everything in the data home stays on your machine except the push allowlist below:

- raw events and the engine state (`.worklog\`)
- ticket notes, `queries.md`, saved requests, `db-flow.md` and artifacts (`tickets\`)
- the knowledge base (`knowledge\`)
- structured data, including Jira and database caches (`data\`)
- the Bruno collection (`bruno\`)
- `inbox.md` and `_drop\`
- your developer profile's derived data: the activity ledgers (`data\activity\`), your reflection notes (`data\reflections\`) and the identity suggestions (`.worklog\cache\profile-*`)

The [task inbox](worklog-planning.md#unassigned-work) keeps the title, source, optional requester, notes and minutes
in `data/work-inbox.json` in your data home. The dashboard masks recognized secrets before saving. Action history
records only success or failure. The inbox does not feed daily files, ticket exports, sharing, Slack or Jira. Local
backups can contain the file. A request entered through `/cg:log` also goes through your normal Claude Code
conversation. Use the dashboard to keep the request out of that conversation.

The same goes for the settings folder `%USERPROFILE%\.chitragupta\`.

## Your developer profile

The profile ([progress.md](progress.md)) holds your name, primary email, confirmed commit emails and provider account ids in `config.json`, and never a token or password (values that look like one are refused). Emails and account ids are masked on the dashboard and in CLI output unless you choose to show them. They are left out of every progress answer, the session-start line, copied weekly wins, ticket exports and shared bundles. The `get_progress` MCP tool shows them only with `include_ids=true`. For other people, Chitragupta keeps only what establishes your own contribution: whether a ticket's assignee was one of your accounts (never who else), PR authors only for the recheck (your progress counts only your own PRs), and no committer emails. Release tracking keeps a little shared metadata as supporting evidence for your own tickets: the PRs on a ticket's tracked branches, such as a shared QA integration PR someone else raised, labelled *shared* and never counted as yours. A ticket record with none of your own work on it is outside your personal scope: it isn't listed, returned by key, searched, exported or shared (see [progress.md](progress.md#the-personal-projection)). Masking is a separate safeguard and isn't what decides whose work something is. Your reflection notes are labelled self-reported and never reach the pushed `daily\` files.

The Companion's task records (`data/workflows/`: requirement baselines, plan versions, approvals, checkpoints, job
states and the spend ledger) stay local too. They hold redacted, bounded text you saved or approved and references to
evidence, never transcripts, repository files, test output or credentials.

The Evidence Graph ([evidence-graph.md](evidence-graph.md)) is local too: its index
(`.worklog\cache\evidence-graph.sqlite`, derived and safe to delete) and its per-ticket history (`data\graph\`).
It stores ids, states, counts, short commit shas, file paths, pull request numbers and short text already kept
elsewhere in the data home (requirement wording from the cached card, commit subjects, PR titles, plan step text; labels
at most 300 characters, requirement wording at most 1,000), redacted when it is stored and made inert again whenever it is shown. It never stores transcripts, file contents, diffs, test output, CI logs, credentials or another
person's identity, and it calls no model, Jira or Git host to build. Every read checks the current profile; tasks in
repositories outside it are left out, and `--privacy` (`privacy=1` on `/api/graph`) hides the text.

## What is pushed

Nothing is pushed unless `github_remote` is set. If it is set:

- **Only these paths** may be committed: `daily/**`, `README.md`, `.gitignore` and `.gitattributes` (`storage.push_paths`). The data home's `.gitignore` ignores everything else. A pre-commit hook in the data home refuses any other path. It also refuses a file that still needs masking under the `public` redaction pass; the engine then masks the file and tries again.
- **Only to a private repository.** Before pushing, and again every 24 hours, Chitragupta sends one unauthenticated request to the GitHub API (`api.github.com/repos/<owner>/<repo>`):
  - **404** (not visible to the public) counts as private, and the push goes ahead.
  - **200** (public) blocks every push.
  - Any other result (a network error, a rate limit, a GitHub outage, a non-GitHub remote) is treated as unknown, which also blocks pushes, even when an earlier check said private. Health, `/cg:doctor` and the daily file's footer then say "repo privacy unknown — pushes paused (last known: private, <date>)"; commits continue locally, and the check repeats on every tick until it gets an answer. `health.json` keeps the latest result in `privacy` and the last definite one in `privacy_last_known` / `privacy_last_known_at`.

  A local folder or `file://` remote counts as private.
- **Only to the configured remote.** If `origin` doesn't match `github_remote`, the push is refused. Pushes fetch and integrate the remote first, and never force.

## Redaction

Masks keep the shape of the value where shape is useful (digits become `X`, letters become `x`, punctuation stays). That way a finding can still say "phones arrive as `(XXX) XXX-XXXX`". Secrets become fixed tokens: `****`, `[JWT]`, `[PRIVATE KEY]`. Redaction runs at capture, before every model call, before rendering and before every commit.

| Mode | Masks | Used for |
|---|---|---|
| `local` (default) | Secrets (tokens, keys, passwords, auth headers, connection strings) and personal data in labelled fields (names, dates of birth, phone numbers, emails, record and member numbers, addresses) | Everything captured or written locally |
| `secrets` | Secrets only | Requests, payloads, responses and query samples from an allowed QA environment, where the values themselves are the point |
| `public` | Everything `local` masks, plus known QA values and ids, QA hosts, long digit runs and UUIDs. SQL text and JSON payload blocks are removed. | Daily notes, the Slack message: anything that leaves the machine |

These references are never masked: `{{var}}`, `${VAR}`, `$VAR`, `$(…)`. You can add your own patterns with `extra_sensitive_patterns`, and exempt known-safe ones with `allow_patterns`.

**Saved requests.** Credentials in saved requests become `{{process.env.NAME}}` references. The values go in `bruno\.env`, which is never read into the worklog and never committed. Personal values in request bodies become ticket-scoped variables with synthetic defaults.

**Replay safety.** Chitragupta writes the replay files; it never runs them. A step that changes data (a `POST`, `PUT`, `PATCH` or `DELETE` that isn't a login or token call) is marked "⚠ changes a shared record" in `requests.md`, with a warning block naming the records. `replay.sh` stops before the first such step on any environment but `local` unless you pass `--yes` (or set `REPLAY_YES=1`), and exits 3 without having changed anything. A restore step (`NN Restore <name>.bru`, engine-owned) is added only when a `GET` of the same record with a captured QA response body came before the change in the same session; it sends back just the fields the change sends, templated like any generated request (personal fields come from `bruno\.env`). Otherwise `requests.md` says "no restore: before-state unknown". A step your `folder.bru` repeats ("1. Login again") gets an engine-owned `NN <name> (again).bru`, so `bru run` and `replay.sh` run the same steps. `payloads\` hold exactly the body of each `.bru`. Hard-coded strings in a changing step's body at name-, code-, email- or institution-like keys are listed in `requests.md` as a warning (keys only, never values); your own `.bru` files are never edited.

## QA data rules

- An environment is QA only when it's listed in `qa_data.allowed_envs` (default `["qa"]`). A host's environment comes from your Bruno environment files and `qa_data.hosts`. **An unknown host counts as production.**
- Values from allowed environments are kept literally, in local files only. Credentials are still turned into references.
- Production values are masked at capture.
- A QA response body is kept only up to 50 KB, as the expected result for replay and, for a `GET` before a change, the before-state a restore step sends back.
- Database samples are capped at `qa_data.max_rows_per_query` rows (default 20).
- Database MCP jobs read only connections listed for an allowed environment, and never a connection whose name contains `prod`.
- QA values never go into anything pushed or sent: the `public` pass masks known QA values and hosts.
- **Record traces** (database investigation: `cli db plan`, the dashboard's *Record journey*) keep only sanitized
  observations: the columns the plan lists as kept, with key columns masked, columns the catalog flags as personal data
  never selected, and at most 256 KiB of values per run, in `data/db/investigations/` (yours only; search indexes only
  an investigation's flow and object names, for you, never a value, key, SQL, objective or note; included in the
  local backup like the rest of `data/`, while `.worklog/cache/db-jobs/` is never backed up, indexed or exported).
  The start key is stored only as a keyed fingerprint
  (an HMAC with this data home's secret: not anonymisation, used only to group runs of the same record); its values
  wait in `.worklog/cache/db-jobs/` until the run takes them (at most an hour) and raw rows stay in memory; the job's
  transient files are deleted when it ends, in every state. There is no option to keep raw rows. The rows still pass
  through the read-only MCP job: the raw tool output is visible to that model call and its provider, and can't be
  removed from there afterwards. A trace job keeps no copy of that stream: its `.worklog/cache/mcp/<job>.last.jsonl`
  holds only the job's summary line. The key never appears in a URL, a log line or the settings history (the
  dashboard sends it only in the request body). Revoking a connection or changing your identity hides these records
  everywhere at once; see [Database investigation](database.md#scope-and-approval).
- `/cg:trace`'s older QA worked example (`agent qa-trace`) stores the rows it sampled in `data/qa-trace/<KEY>.json`
  (secrets masked, kept locally, never pushed).

## What goes to Slack

If Slack is connected, it receives only the evening Jira-worklog message, sent as a direct message to **you**:

- **Plain lines.** Each entry is a ticket key, a start time, a duration and a short description. The descriptions are checked first: a line containing a file path, an extension, SQL, an email or a long digit run is rejected. The whole message then goes through the `public` redaction pass.
- **One send call.** Each send is one `claude -p` call with only the send tool allowed and every other Slack tool disallowed, and with `--strict-mcp-config` plus a config holding only the Slack server, so none of your other MCP servers load. The OAuth sign-in stays in Claude Code's own store: the config names the same definition (URL and client id) and carries no token; a literal credential header would be passed as a `${CHITRAGUPTA_RT_…}` reference with its value only in the call's environment. The text the model actually sent is compared with the intended message.
- **Saved either way.** The message is also saved in the daily note and in `data\timesheets\<day>.json`, whether or not Slack is connected.

## Model calls

Every model call is a headless `claude -p`:

- **Isolated.** It runs in an empty sandbox folder (`.worklog\sandbox`) with no tools (`--tools ""`), nothing pre-approved (`--allowedTools ""`), `--permission-mode dontAsk`, no MCP servers (`--strict-mcp-config`), project settings only, no session persistence, slash commands off, and the fail-closed safety guard on every tool call. The internal-process marker is set. See [safety.md](safety.md).
- **Redacted input.** It sends a digest of the session that has already been redacted, up to about 120,000 characters, along with the packaged prompt.
- **Logged.** It records the cost in `health.json`.
- **Kept out of the hooks.** Hooks never call a model; only the background tick and the commands you run do.

**Companion planning calls** (Generate Plan, Improve Plan) are the same kind of isolated call, made only when you press
the button and a spend ceiling is set. They send a bounded packet: the confirmed requirements, the plan being improved,
your recorded decisions, repository-relative file names from the ticket's evidence and release guidance, marked as
data. **Jev** (TypeSafe's hosted evaluator) is not contacted: the safety policy has no transport for it. If it is ever
enabled, it would receive only redacted criterion wording and plan excerpts, after you acknowledge what is shared; a
payload already sent can't be retracted by deleting local records.

**Gemini Decision 1** is optional. A positive `gemini.call_usd` enables automatic reviews when plans are saved or selected and when a task completes. The runner sends Google the Jira summary, description, configured acceptance-criteria fields and applicable local criteria, plus the selected plan or mapped observation summaries, outcomes and applicability. It checks the payload for secrets, URLs, absolute paths, tool instructions and database row data before sending. Google receives the request under the account associated with your environment key. See [Companion](companion.md#gemini-decision-1).

## MCP jobs

MCP jobs run only in the background tick or when you ask for them, never from a hook. They are limited to `mcp.daily_call_budget` jobs a day (default 10); a job counts only when it made at least one MCP tool call, and jobs that made none (a server down) have their own cap of the same size. While a server is known to be unreachable or signed out (a job found it so, or the last `claude mcp list` check did after the last job that reached it), its background Jira and database jobs wait, apart from one probe job at most every 2 hours; one failed job also stops that server's other jobs in the same run. Each job is one `claude -p --model haiku` call that gets:

- **Only its own server.** `--strict-mcp-config --mcp-config <a file with only that server>`.
- **Only read tools.** `--allowedTools` lists the job's read tools, and `--disallowedTools` lists the server's write tools.
- **A guard hook.** The inline `--settings` install the safety guard as a PreToolUse hook with `"onFailure": "block"` (profile `mcp`; `.worklog\mcp\readonly-settings.json` keeps a copy for inspection). If the guard errors or times out, the call is denied. The guard denies:
  - any tool that isn't on the read allowlist (`.worklog\mcp\allow.json`), and any tool whose name says it writes, whatever the allowlist says
  - any statement that isn't a single read. `SELECT`, `WITH … SELECT`, `EXPLAIN`, `SHOW`, `DESCRIBE`, catalog reads and Mongo `find`/`count`/`aggregate` (without `$out`/`$merge`) are allowed. `SELECT INTO`, `EXPLAIN ANALYZE`, side-effect functions, locking hints, other procedure calls, multiple statements and look-alike Unicode tricks are denied.
  - row reads without a `TOP`/`LIMIT`/`FETCH FIRST` within the row limit
  - connections that aren't allowed

  Every block is logged in `%USERPROFILE%\.chitragupta\logs\security.log` and shown on Health.
- **No credentials in its files.** Literal header values from your Claude Code MCP config, such as an auth header, and literal values of secret-looking environment variables (`…TOKEN`, `…PASSWORD`, `…API_KEY`, …) or `--flag value` arguments are written into the per-job file as `${CHITRAGUPTA_RT_…}` references. The values reach only that job's process environment. If a value is missing, for example because you're signed out, the job is skipped without a model call.

**Server state.** `health.json` keeps, per server, when a job last found it unreachable or signed out (`mcp.offline`, keyed by server) and why (`mcp.server_state`: `unreachable`, `signed-out` or `missing`, the short error text and the time); a job's own failure (missing env, a server down, the `claude` exit code) goes to `mcp.job_errors`. The next job that reaches the server clears its entries. For the Jira server, the record also keeps which definition it was about (`mcp.server_source`, `mcp.skip_source`, `mcp.jobs.<job>.source`: the server's name, scope and a 16-character SHA-256 fingerprint of its definition, never a value from it), so a renamed, re-chosen or changed server isn't held back by an older one's failure.

The guard files are written only when an MCP job can actually run: Jira is enabled, or a database server is chosen and enabled.
Once a day (and before a job whose server has no entry yet) the Jira, database and Git-host entries of `allow.json` are refreshed from the code under the server names in use (the Jira server Chitragupta resolves from your Claude Code config, `mcp.database.server`, `mcp.git_host.*`): their read tools come only from the code (so new read tools reach an existing install and a renamed server isn't blocked), and write names you added to an entry stay on its deny list.

Jira results are cached locally in `data\jira\`. They can include colleagues' names from comments and worklogs. That cache is never pushed.

## The worklog MCP server

The plugin's own MCP server (`chitragupta`, see [mcp.md](mcp.md)) runs inside your Claude Code sessions. It reads the data home and returns what a tool asks for to that session, so that text reaches the model the same way it would if Claude opened the files itself. It writes nothing, opens no connection and is never started by Chitragupta's background calls.

## Network calls, all of them

| Call | When |
|---|---|
| `claude -p` (through Claude Code) | Extraction, consolidation, curation, DB-flow view, worklog condense, Slack send and MCP jobs, all in the background tick |
| `api.github.com/repos/<owner>/<repo>` (unauthenticated GET) | Privacy check before pushing, at most daily, only when a GitHub remote is set |
| `git fetch` / `git push` | Push: to `github_remote` only. Fetch: in watched repos with tickets active in the last 14 days, at most every 30 minutes and before 20:00, base and ticket branches only, into remote-tracking refs, never pruning (branch tracking; `branching.fetch.enabled: false` turns it off) |
| `git ls-remote --heads` | With each fetch, to notice branches deleted on the remote |
| `gh` / `glab` / `az repos` | PR data for active tickets' branches (hourly for open PRs, and before 20:00), with the CLI's own sign-in; never a token stored |
| `gh pr list --author`, `glab mr list --author`, `az repos pr list --creator` | Your own PRs in your profile's repositories, hourly, only for a host where your account is confirmed |
| `gh api --method GET repos/<owner>/<repo>/commits/<head>/check-runs` | The CI check runs of an open GitHub PR you raised, only during that PR's refresh (at most 3 pages, 5 PRs and 60 s per repository); names, states, attempts and times are kept, never logs or output |
| `gh api user`, `glab api user`, `az account show` | Only when you press Find my Git host accounts or run `profile discover --hosts`: which account each CLI is signed in as, as a suggestion |
| Slack, Jira and database MCP servers | Only through the MCP jobs above, and only when you've connected them (the Jira account lookup for your profile runs only when you ask) |

The dashboard makes no external requests. Mermaid is served from the plugin itself, not from a CDN.

## Known limits

- **Names in free text are not reliably masked.** Redaction masks values in labelled fields (`"firstName": …`, `name=…`, SQL columns and similar structured fields), but not a name written into a sentence. A finding such as "the order for Jane Doe failed" can reach a daily note. **Review the daily notes before you push them anywhere shared.** Better free-text name redaction is on the [roadmap](roadmap.md).
- **Local files hold real QA values and Jira people data by design.** Treat the data home like the rest of your work files: keep it out of shared or synced folders you don't control.

## Opting out

- **Pause capture:** `/cg:pause`.
- **Stop capture in one repo or folder tree:** add a `.worklog-ignore` file to it; it covers every folder below it.
- **Stop capture in a folder:** add it to `capture_scope.exclude_paths`.
- **Stop pushing:** clear `github_remote`.
- **Stop Slack:** set `jira_worklog.slack.enabled: false`.
- **Stop the MCP jobs:** set `mcp.jira.enabled` and `mcp.database.enabled` to `false`.
- **Remove everything outside the data home:** run `uninstall` (see the [README](../README.md#uninstall)).
