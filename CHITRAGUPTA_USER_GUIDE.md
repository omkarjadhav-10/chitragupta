# Chitragupta user guide (for the developer who built it and still gets surprised)

This guide describes the Chitragupta in this workspace, as it behaves today. It is written for a developer who knows
Claude Code and Git but has never *used* Chitragupta deliberately. After reading it you should be able to start it, use
every feature that is actually reachable, predict what an action will do, and work out what happened when it does
something else.

Start with **[My first 10 minutes](#1-my-first-10-minutes)**, then read
**[I asked for X, but Chitragupta did Y](#5-i-asked-for-x-but-chitragupta-did-y)**. The rest is reference.

---

## 0. What this guide documents, and how much to trust each claim

### 0.1 Version

| Item | Value |
|---|---|
| Branch | `feature/evidence-graph` |
| Commit | `2a82adf` ("Dashboard: fix the freeze on graph reads; graph page for tickets without requirements") |
| Plugin `cg` | 0.6.0 (`.claude-plugin/plugin.json`) |
| Optional mod `cg-companion` | 0.3.0 (`companion/.claude-plugin/plugin.json`) |
| Uncommitted changes | `chitragupta/companionnav.py` (a frozen dashboard is now reported as *not answering* instead of *another app holds the port*; the browser-button health check waits 2 s instead of 0.5 s), its test, and doc edits in `README.md`, `CHANGELOG.md`, `companion/README.md`, `docs/evidence-graph.md`, `docs/privacy.md`. This guide includes the uncommitted behaviour. |
| Claude Code on the machine inspected | 2.1.326 (`claude --version`). The companion README says it was tested on 2.1.302/2.1.306. |

### 0.2 Three copies of the code may be running at once (verified)

This is the first thing to know when behaviour seems inconsistent.

| Piece | Code it runs | How it was verified |
|---|---|---|
| Hooks, `/cg:` commands, the `chitragupta` MCP server | **The plugin folder.** On this machine `claude plugin list` says `cg@chitragupta … Read from: <your checkout>`, so it is your working tree, *including uncommitted edits*. `hooks/run.py:package_root()` prefers the package next to it. | `claude plugin list`; `cli where` prints `Package: <checkout>\chitragupta` |
| The scheduled background tick | **The stable runtime copy** `%USERPROFILE%\.chitragupta\runtime\<version in "current">\chitragupta` (the task runs `pythonw.exe …\runtime\run.py agent tick --from-task`). | `Get-ScheduledTask Chitragupta`; `runtime\current` = `0.6.0`; `companionnav.py` in that copy **differs** from the working tree |
| The dashboard server | Whichever launcher started it first (the tick starts it with `--from-task`; `/cg:dashboard` starts it from the plugin). It keeps running old code until it is stopped. | `dashboard status` prints version and pid only, not which copy |
| The native pane's MCP server (`cg-companion`) | `companion/server.py` imports the package **next to it**, i.e. the working tree. | `companion/server.py:5-6` |

Consequence: a change you make in the checkout is live in hooks and `/cg:` commands immediately, but **not** in the
background tick until setup re-copies the runtime (`/cg:setup`, or `run.py runtime install`), and **not** in a running
dashboard until it is restarted. Version numbers are the same (0.6.0) in all three, so the version will not tell you.

### 0.3 Evidence labels used below

- **[Reproduced]** I ran it, in an isolated temporary data home with synthetic data, or with a read-only command on
  the real install. Nothing was written to the real data home.
- **[Code]** Traced through the registered entry point and handler; file:line given. Not executed.
- **[Docs]** Stated only in the docs; I could not confirm it in code.
- **[Unverified]** Needs a live service, a real Claude Code UI session, or credentials I did not use.

I did not create Jira tickets, post comments, push, open PRs, run the tick, start paid model calls, or press any
dashboard write button. Examples use the synthetic ticket `ABC-1001` and the repo `shop-api` (the repository rule is
synthetic data only).

### 0.4 What is in this repository and what is not

In this repo: the `cg` plugin (hooks, 19 `/cg:` skills, a read-only MCP server), the engine (`chitragupta/`), the local
dashboard (`chitragupta/dashboard/`), the recall skill source (`user-skill/chitragupta/`), and the optional native mod
(`companion/`, plugin `cg-companion`).

Not in this repo, so not inspected:

- **Claude Code itself** (how it decides which skill to invoke, prompt IDs, whether `/resume` keeps a session ID).
- **Your Jira MCP server** (`mcp-atlassian`), **your database MCP server**, **Slack's MCP server**, and the Git host
  CLIs (`gh`, `glab`, `az`). Chitragupta only calls their read tools.
- **Jev**, an external plan evaluator: only a blocked client exists here (see [Jev](#424-jev)).
- `docs/prd-implementation-report.md`, which `README.md:112` and `CHANGELOG.md:39` link to, **does not exist** in the
  repo (a stale copy lives in git-ignored `notes/`). `notes/NEW_PLUGIN_PRD.md` is a template for a different plugin,
  not Chitragupta's roadmap.

---

## 1. My first 10 minutes

Goal: confirm Chitragupta is running, do one piece of work on a ticket, and see it recorded. Slack, Jira, the database
MCP, release tracking and the native pane are **all optional** for this.

Set one PowerShell variable first so commands stay short (it is the stable launcher every install has):

```powershell
$cg = "$env:USERPROFILE\.chitragupta\runtime\run.py"
```

### Step 1. Is the plugin installed? (PowerShell)

```powershell
claude plugin list
```

You should see `cg@chitragupta` with `Status: ✔ enabled`. If it is missing:
`claude plugin install cg --marketplace omkarjadhav-10/chitragupta` (or, for a checkout you develop in,
`claude plugin marketplace add <checkout>` then `claude plugin install cg@chitragupta`).

### Step 2. Is it set up and not paused? (PowerShell)

```powershell
py -3 $cg cli where
py -3 $cg cli status
```

Worked if `where` prints `Set up:    yes` and a `Data home:` path, and `status` prints `Running (not paused).` with a
`Last tick:` within roughly the last 5–10 minutes.

- `Set up: no` → open Claude Code and type `/cg:setup` (step 2a below).
- `Paused since …` → type `/cg:pause resume` in Claude Code, or `py -3 $cg cli resume`.
- `Last tick` is old → check the scheduled task:
  `Get-ScheduledTaskInfo -TaskName Chitragupta | Format-List LastRunTime,LastTaskResult,NextRunTime`
  (`LastTaskResult : 0` is success). If it is missing, re-run `/cg:setup`.

**Step 2a (only if not set up). In Claude Code:** type `/cg:setup`. It shows what it detected, asks in one message for
the data home (default `%USERPROFILE%\Chitragupta`), ticket prefixes (e.g. `ABC`), repos to watch, Bruno collections, an
optional private GitHub remote and whether to install the `Chitragupta` scheduled task, then applies it and runs doctor.
Slack, Jira, database and Git-host MCP steps are each optional; say no for now. Afterwards **start a new Claude Code
session** so the recall skill and the CLAUDE.md block load.

> Ticket prefixes matter: with none configured, no ticket key is ever detected in a prompt
> (`common.prompt_ticket`, `chitragupta/common.py:461-467`). [Reproduced]

### Step 3. Is it healthy? (Claude Code)

Type `/cg:doctor`. Claude reports "all checks passed" or the failing rows with one fix each. Slack/Jira/database "not
connected" is a choice, not a failure. `doctor` never repairs anything; re-running `/cg:setup` does.

### Step 4. Do some work on a ticket (Claude Code, in a work repo)

Open Claude Code in a repo that setup is watching (any folder under your capture scope works). Ideally be on a branch
named after the ticket, e.g. `feature/ABC-1001-order-total`. Then type a normal prompt that names the ticket **in
uppercase**:

```
ABC-1001: find where the order total is calculated and explain it
```

What happens, automatically:

1. The `UserPromptSubmit` hook appends one redacted line to
   `<data home>\.worklog\raw\<workday>\<session id>.jsonl` with the ticket it detected (`ABC-1001`, source
   `prompt`). Nothing is printed. [Code: `chitragupta/hook.py:283-330`]
2. Claude may also invoke the **recall skill** because you mentioned a ticket ID (Claude decides; see §5). That only
   reads the worklog.
3. Every tool Claude runs is recorded by the async `PostToolUse` hook (commands, file paths; never tool output except
   HTTP status, test counts and PR URLs).

### Step 5. Wait for the background tick, or check when it last ran (PowerShell)

The tick runs every 5 minutes. On the machine inspected each run took about 100 seconds (most of it branch tracking),
so allow up to ~7 minutes. Check:

```powershell
py -3 $cg cli status
Get-Content "$((py -3 $cg cli where --json | ConvertFrom-Json).home)\.worklog\logs\ticks.jsonl" -Tail 1
```

The last `ticks.jsonl` line should have `"outcome": "ok"` and a recent `"at"`. If you need it now, you may run one
tick yourself (this does the same writes the scheduled task does): `py -3 $cg agent tick` (`tick` alone is not a
command; it prints usage).

### Step 6. See it recorded (Claude Code)

```
/cg:today
```

You should see a time table with an `ABC-1001` row (approximate time from Claude Code activity) and a preview of
tonight's Jira-worklog message ("nothing is sent"). Then:

```
/cg:ticket ABC-1001
```

shows what is recorded for the ticket: summary, findings, time, file paths. Findings appear only after the extraction
step of a tick has processed the turn.

### Step 7. Open the dashboard (Claude Code)

```
/cg:dashboard ticket ABC-1001
```

Claude prints `http://127.0.0.1:7419/#/tickets/ABC-1001` (port from config; default 7419) and the browser opens.
`py -3 $cg dashboard status` in PowerShell prints `Running: http://127.0.0.1:7419/ (version …, pid …, home …)`.

You have completed one useful task: a ticket's work captured, attributed and visible. Everything else builds on this.

---

## 2. The mental model: four ways anything happens

Chitragupta never "understands" a chat message. Every effect comes from exactly one of these:

| # | Trigger | Who decides | Can it write? | Examples |
|---|---|---|---|---|
| 1 | **Hooks** on Claude Code events | Fixed code (`hooks/hooks.json` → `hooks/run.py` → `chitragupta/hook.py`) | Only to Chitragupta's raw capture files and a `/cg:` marker | capture prompts/tools, SessionStart context, branch/PR-creation warning |
| 2 | **The background tick** every 5 min | Fixed code (`agent.py:Agent.tick`) | Yes, the data home (notes, JSON, indexes), Slack DM at 20:00, push of daily notes if configured | ticket notes, timesheet, branch/PR refresh, Companion evidence, Evidence Graph |
| 3 | **Commands you type**: `/cg:…` (plugin) and `/cg-…` (native pane) and **buttons** on the dashboard / pane | You, then for `/cg:` skills **Claude** maps your arguments to exactly one `run.py cli …` command | `/cg:` commands are read-only except a few inbox/pause/reflect writes; dashboard buttons write only through allowlisted routes | `/cg:today`, `/cg:log`, Companion **Prepare coding handoff** |
| 4 | **The recall skill `chitragupta`**, which **Claude invokes on its own** | Claude Code's skill selection, based on the skill description ("use whenever they mention a ticket ID…") | Only when you explicitly ask: append one line to `inbox.md`, or create a file in `_drop\`; read-only Jira/database MCP calls | "what did I find on ABC-1001?", "I was on leave Friday" |

Also: the `CLAUDE.md` block that setup writes tells Claude to end important replies with a `Worklog note: …` line, and
the tick turns those into findings.

All 19 `/cg:` skills have `disable-model-invocation: true` (`skills/*/SKILL.md:4`): Claude can never start one by
itself. **Typing a `/cg:` command is the only way to run one.** [Code]

### 2.1 Glossary (meanings in this implementation)

| Term | Meaning here |
|---|---|
| **Data home** | The folder holding the worklog (`CHITRAGUPTA_HOME`, else the pointer file `%USERPROFILE%\.chitragupta\home`, else `%USERPROFILE%\Chitragupta`; `common.py:17-39`). |
| **Runtime** | `%USERPROFILE%\.chitragupta\runtime\` — a stable copy of the package the scheduled tick uses. |
| **Tick** | One background run (`agent tick`), every 5 minutes and at logon. |
| **Capture** | What hooks record. Paused globally by `/cg:pause`. |
| **Ticket attribution** | Which ticket a turn's time and findings belong to (prompt key → short follow-up → branch → carry). See §5.2. |
| **Profile** | Your confirmed identities (commit emails, host accounts, Jira account). Decides what is "yours"; tickets outside it are hidden everywhere. |
| **Companion** | The planning/resume/verification feature: dashboard page **Companion**, `/cg:plan`, `/cg:resume`, and the optional native pane. |
| **Task / workflow / attempt** | One Companion record `w_<hash>` for one ticket **in one repository** (`data/workflows/<w_…>/`). One ticket can have several attempts (one per repo). |
| **Requirement baseline / criterion** | The acceptance criteria you confirmed for a task (`ac1`, `ac2`…), proposed from the cached Jira card; Jira is never edited. |
| **Stage** | The task's state in the STATE-01 machine (`workflowmodel.py`): new → planning → planned → review_incomplete → plan_reviewed → approved → execution_ready → in_development → awaiting_verification ("Testing") → pr_review → completed (shown as **Completed** or **Known work closed**), plus paused. |
| **Handoff / copy packet** | Text Chitragupta prepares from an approved plan for **you** to paste into an ordinary Claude turn. Labelled *Prepared; not submitted*. Chitragupta never runs it. |
| **Execution owner / Associate session** | Linking a captured Claude session to an approval. The only action that moves a task into development. |
| **Checkpoint** | An immutable, hash-checked snapshot of a task (`checkpoints/<sha256>.json` + `head.json`). |
| **Evidence Graph** | A derived index linking each Jira requirement to plan steps, code changes, commits, test runs, PRs and release evidence, with three separate statuses: plan coverage, implementation, verification. Built by the tick; read by `/cg:graph`, the dashboard, the pane. |
| **Jev** | An external hosted *plan evaluator* that would classify each criterion as Covered/Partial/Missing/Unverified. In this build it is **blocked by safety policy**: no request is ever sent (`jev.py:19,52-54`). The **Review** tab (formerly "Jev Review") falls back to your manual assessment. |
| **Mod** | A Claude Code UI extension (panes, prompt band, slash commands, via `$.ui` hooks). Chitragupta's mod is the separate plugin **`cg-companion`** in `companion/`: one pane titled **Chitragupta**. "Mod panels" are that pane plus legacy compatibility panes (`cg-planner`, `cg-review`, `cg-database`, `cg-pr`) that only show **Back to Task** / **Close**. |
| **Recall skill** | `~/.claude/skills/chitragupta/SKILL.md`, installed by setup from `user-skill/chitragupta/`; model-invoked. |
| **Inbox** | `<data home>\inbox.md`: one directive per line (`time:`, `leave:`, `branch-link:`, `ABC-1001: note`…), applied by the next tick. |

---

## 3. Index: what do you want to do?

| I want to… | Use | Section |
|---|---|---|
| Check Chitragupta is running | `cli where`, `cli status`, `/cg:doctor` | [4.1](#41-setup-doctor-uninstall) |
| See today's time / tonight's Jira entries | `/cg:today` | [4.6](#46-daily-notes-and-cgtoday) |
| Add a meeting, leave, holiday; resend tonight's message | `/cg:log …` | [4.7](#47-evening-jira-worklog-and-cglog) |
| Review a day's Jira worklog draft, then add it to Jira | `/cg:worklog [day]`, then type `/cg:worklog-post <day> <hash>` (off until enabled in `/cg:setup`) | [4.7](#47-evening-jira-worklog-and-cglog) |
| See hours for a week / month | `/cg:timesheet` | [4.8](#48-timesheet) |
| See everything about a ticket | `/cg:ticket KEY`, dashboard Tickets | [4.9](#49-ticket-notes-brief-export) |
| Search the worklog | `/cg:search words` | [4.10](#410-search) |
| Ask in plain words | just ask; recall skill + MCP tools | [4.11](#411-recall-skill-mcp-tools-worklog-notes) |
| Branches, PRs, did it reach QA/release | `/cg:branches KEY`, `/cg:check KEY`, `/cg:branch …` | [4.12](#412-branch-and-pr-tracking) |
| Release plan, UAT | `/cg:branches`, `/cg:branch release-…` (opt-in) | [4.13](#413-release-tracking-opt-in) |
| My commits/PRs/progress | `/cg:progress` | [4.14](#414-my-progress) |
| DB flow of a ticket, table passport, impact | `/cg:trace KEY`, `/cg:db …` | [4.15](#415-database-flow-and-investigation) |
| Share a ticket with the team | `/cg:share KEY` | [4.16](#416-sharing) |
| Stop recording for a while | `/cg:pause`, `/cg:pause resume` | [4.17](#417-pause-capture) |
| Open the dashboard | `/cg:dashboard [page]` | [4.18](#418-dashboard) |
| See my tasks by stage | `/cg:plan`, dashboard **Companion**, pane `/cg-plan` | [4.19](#419-companion-daily-planner) |
| Start a planned task for a ticket | dashboard **Set up task** → **Confirm baseline** | [4.20](#420-companion-set-up-a-task-requirement-baseline) |
| Write / generate a plan | Plan tab: **Write a plan manually** / **Generate with Claude** | [4.21](#421-companion-plan-versions) |
| Review and approve a plan, then code | Review tab → **Prepare coding handoff** → Handoff tab → paste | [4.22](#422-companion-review-approve-hand-off-start) |
| Pause / resume a *task* | Overview: **Pause task (capture keeps running)** / **Prepare continuation**; `/cg:resume KEY` | [4.23](#423-companion-track-pause-resume-verify-complete) |
| Verify requirements | Evidence tab: **Recheck saved evidence**; `/cg:graph KEY` | [4.23](#423-companion-track-pause-resume-verify-complete), [4.26](#426-evidence-graph) |
| Alerts across tasks | Companion **Updates**, pane **Updates** | [4.25](#425-companion-updates-drafts) |
| Task view inside Claude Code | `/cg-panel`, `/cg-plan`, `/cg-resume` (needs `cg-companion`) | [4.27](#427-native-pane-the-chitragupta-mod) |
| Understand a surprise | §5 table and capture template | [5](#5-i-asked-for-x-but-chitragupta-did-y) |

---

## 4. Feature reference

Each feature answers: **Problem · Trigger · Prerequisites · What happens · What changes · Example & verify · If it
goes wrong.** `$cg` is the launcher from §1. Inside Claude Code the skills call the same commands through the plugin
copy (`py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/run.py" cli …`).

### 4.1 Setup, doctor, uninstall

- **Problem:** install the runtime, scheduled task, recall skill and CLAUDE.md block; diagnose problems.
- **Trigger:** `/cg:setup [--home <folder>]`, `/cg:doctor`. PowerShell: `py -3 $cg setup check --json`,
  `py -3 $cg doctor`, `py -3 $cg setup scheduler --repair`, `py -3 $cg uninstall`.
- **Prerequisites:** Python 3.10+ via `py -3`, Git, Windows (macOS/Linux schedulers exist; hooks still use `py -3`).
- **What happens (setup):** `setup check` → asks once → `setup apply --home … --prefixes … --repos … --bruno …
  [--github-remote …] [--no-task | --task]` → optional `setup add-slack` / `slack-user` / `slack-test`, `setup use-jira <server>`,
  `setup use-database <server>`, `setup use-git-host <server>` (each only after you agree) → optional profile
  confirmation (`cli profile discover --hosts`, `cli profile confirm <id>`) → `doctor`. (`skills/setup/SKILL.md`)
- **What changes:** the data home and `.worklog\config.json`; `%USERPROFILE%\.chitragupta\` (runtime copy, home
  pointer); the `Chitragupta` scheduled task; `~/.claude/skills/chitragupta/`; the `chitragupta` block in
  `~/.claude/CLAUDE.md` (backed up). It never edits Claude Code settings: for Slack it prints a
  `claude mcp add --scope local …` command **you** run.
- **Verify:** `py -3 $cg cli where` shows `Set up: yes`; `/cg:doctor` passes.
- **If it goes wrong:** doctor exits 1 when any check fails (expected); read the rows. Doctor never repairs; re-run
  `/cg:setup`. `scheduler.py:15` mentions `doctor --repair` — that flag does not exist; use
  `setup scheduler --repair`. Uninstall keeps all data.

### 4.2 Automatic capture (hooks)

- **Problem:** record what you do in Claude Code without you writing anything.
- **Trigger:** automatic, on every Claude Code event (`hooks/hooks.json`).
- **Prerequisites:** set up; not paused; the folder is inside your capture scope and has no `.worklog-ignore`.
- **What happens:** each event appends one redacted JSON line to `.worklog\raw\<workday>\<session_id>.jsonl` with
  time, event, cwd, repo, **branch read from `.git/HEAD` at that moment**, detected ticket and a payload:
  prompt (≤4000 chars), tool name + key input (commands ≤2000 chars; file paths; Write/Edit content only for some file
  types), last assistant message at Stop (≤12000 chars) and any `worklog-requests` / `worklog-dbflow` blocks.
  In the data home itself or your user folder only time is recorded (`raw\<day>\time\…`).
  (`hook.py:259-335`, `common.py:839-852`) [Code]
- **Async:** `UserPromptSubmit`, `PostToolUse`, `Stop`, `SessionEnd` run with `pyw` and `async: true` — they cannot
  print anything or block. Every hook fails open (exit 0) and logs errors to `.worklog\logs\hook-errors.log`.
- **What changes:** raw files only. Nothing is interpreted until the tick.
- **Verify:** the newest file in `.worklog\raw\<today>\` grows as you work.
- **If nothing is recorded:** `cli status` (paused?), `cli where` (set up?), `hook-errors.log`, and whether the folder
  is in scope. Paused time is never captured later (the transcript safety net only skips ahead while paused).

### 4.3 SessionStart context

- **Problem:** give Claude the ticket's recorded facts when a session starts.
- **Trigger:** session `startup|resume|clear|compact|fork` (synchronous, 10 s budget).
- **What happens:** since there is no prompt yet, the ticket comes **from the current branch only**. It injects (as
  context for Claude, mostly invisible to you) the cached `.worklog\cache\context\<ticket>.md` (status, delivery,
  release lines, brief, TODOs, saved requests, DB flow, branches/PRs, findings; ≤4000 chars), your profile line, health
  warnings only when something is wrong, the weekly "connect Slack/Jira" reminder, and sets the session title to
  `<ticket> · <repo>` if the session has none. It also spawns a detached maintenance run (which may start the
  dashboard). (`hook.py:172-256`) [Code]
- **Not included:** any Companion plan, stage or selection.
- **Before setup:** prints only *Chitragupta isn't set up yet — run /cg:setup to finish.*
- **Verify:** the session title shows `ABC-1001 · shop-api` when you start on `feature/ABC-1001-…`.
- **If wrong:** the title/context follow the branch, not your last conversation. On `main` or `release/…` there is no
  ticket.

### 4.4 Branch and PR creation guard

- **Problem:** warn when a new branch or PR does not fit the repo's branching strategy.
- **Trigger:** Claude running `git checkout -b/-B`, `git switch -c/-C`, `git branch X`, `git -C …`, `gh pr create`,
  `glab mr create`, `az repos pr create` via Bash or PowerShell.
- **Prerequisites:** the repo has a configured branching strategy; `branching.guard_mode` is `warn` (default), `ask` or
  `off`.
- **What happens:** `warn` adds context telling Claude to tell you; `ask` makes Claude Code ask you; it never allows or
  blocks on its own. A plain switch to an existing branch gets no message. Runs even while paused.
  (`guard.py:5-10,46-55,140-151`) [Code]
- **If you see no warning:** no strategy configured for that repo, or the command was a plain switch.

### 4.5 Background tick

- **Problem:** turn raw events into notes, timesheets, branch status, Companion evidence and the Evidence Graph.
- **Trigger:** scheduled task `Chitragupta` every 5 min and at logon (`install.py:72-79`); manually
  `py -3 $cg agent tick [--force]`.
- **Order (one run, `agent.py:1259-1346`):** `ensure_repo` → `safety_net` → (if not paused) `ingest` → `extractions`
  (`claude -p` calls with no tools) → `fallbacks` → `sources` (commits, Bruno, SQL scripts, `inbox.md`, then the nested
  `branches` step incl. release tracking) → `profile` → `activity` → `artifacts` → `curate` → `pathcheck` →
  `close_days` → `worklog` (20:00 message) → `jobs` (nightly backup if configured; Jira/database MCP jobs) → `save` →
  (if not paused) `dbingest` → `companion` → `evidence_graph` → `health` → `render` → `commit` → `push` (if due) →
  `prune`. When a worklog message is due (20:00 has passed, a `resend:`, a correction), it goes first: `ingest` →
  commits and `inbox.md` → `worklog`, then the rest. A run already going sends it when its current step ends
  ([details](docs/scheduling.md#when-the-evening-message-goes-out)).
- **Too much for one run:** repositories, ticket checks and the activity ledger stop 5, 8 and 10 minutes into a run. The
  next run goes on with what is left over
  ([details](docs/scheduling.md#when-there-is-more-to-do-than-one-run-can-finish)).
- **Skips:** `skipped-busy` if another run holds the lock (e.g. `/cg:check`), `skipped-upgrade` during an upgrade.
- **What changes:** the whole data home; the data-home Git repo is committed; daily notes pushed every 30 min if
  `github_remote` is set and the repo is private.
- **Verify:** `.worklog\logs\ticks.jsonl` (last 50 runs: `at`, `outcome`, `ms`, per-step ms), `.worklog\health.json`
  (`py -3 $cg agent status`), errors in `.worklog\logs\agent.log`.
- **If wrong:** a tick over 60 s is flagged slow; no good run for 30 min while events arrive is flagged stale (shown at
  SessionStart and on Health). [Reproduced, read-only] On the inspected machine the last runs took ~104 s, about 60 s
  of it in `branches`.

### 4.6 Daily notes and `/cg:today`

- **Problem:** what did I do today, and what will tonight's Jira-worklog message say.
- **Trigger:** `/cg:today [YYYY-MM-DD]`; PowerShell `py -3 $cg cli today [--date D]`; dashboard **Today**.
- **What happens:** reads cached records; no Jira call, no model. The preview uses recorded lines, not the condensed
  20:00 ones.
- **What changes:** nothing.
- **Files:** `daily\YYYY\MM\YYYY-MM-DD.md` (summary, per-ticket sections with ≈ time, commits, standup draft). A work
  day starts at `day_starts_at` (default 04:00).
- **If a ticket is missing:** the tick hasn't processed it yet, or the turn was attributed to another ticket (§5.2).

### 4.7 Evening Jira worklog and `/cg:log`

- **Problem:** fill in Jira time entries without doing it by hand.
- **Trigger:** automatic at the first tick at or after 20:00 (`jira_worklog.send_at`), before that tick's slow steps;
  change it with `/cg:log <what>` or by asking in plain words (recall skill).
- **Prerequisites:** none to compose it; Slack connected (`setup add-slack`, `setup slack-user`) to receive the DM; Jira
  MCP (`mcp.jira.enabled`) to subtract time already logged in Jira.
- **What happens:** `/cg:log` asks Claude to turn your words into **one** directive (`time: 2026-11-20 18:30 1h
  ABC-1001 Synced with the team.`, `untime: …` to remove a wrong `time:` entry, `leave: …`, `half-day: …`,
  `holiday: …`, `workday: …`, `clear: …`, `resend: …`), runs `cli log <directive>`, which validates and appends it to
  `inbox.md` (with the day written in when you gave none). The next tick applies it. A line for a day already messaged
  (up to 3 days back) produces one "Corrected update" DM ~15 min later; a line for a recent day that had no message
  (a weekend, a day with nothing tracked) sends one. `resend:` takes today or the last 3 days; before 20:00 it sends
  today so far and the 20:00 message still follows.
- **What changes:** `inbox.md` immediately; `data\timesheets\<day>.json` and the daily note later; one Slack DM to you.
  To add a worklog, use `/cg:setup jira-worklog-post dashboard`, then **Worklog → Day → Review for Jira**.
  Choose a ticket, edit its description or request a rewrite, and enter the start time and actual duration.
  Choose **Save and review**, check the values, then **Post to Jira**. You can still copy entries or review
  a draft with `/cg:worklog <day>` and type `/cg:worklog-post <day> <hash>` yourself
  ([docs/worklog-planning.md](docs/worklog-planning.md#posting-reviewed-worklogs-to-jira)).
- **Verify:** `cli log` prints the added line; after a tick `/cg:today` shows it.
- **If wrong:** "Not added" means the line failed the grammar; ambiguous requests should make Claude ask. Relative
  dates are resolved by Claude against `cli log --today`.
- **If no message comes:** nothing is sent while the computer sleeps; the first tick after it wakes sends it. A failed
  send is tried again after 5, 15, 60 and 240 minutes, and Health warns from the third failure on. `resend: <day>`
  sends it without waiting.

### 4.8 Timesheet

- `/cg:timesheet [week|month] [date] [csv]`; `py -3 $cg cli hours --week|--month [--date D] [--csv]`; dashboard
  **Timesheet**. Read-only. Hours are approximate: each turn is prompt → last event + 5 min, split at gaps > 15 min;
  overlapping sessions count once and are split between tickets (`timesheet.py:102-177`). Manual `time:` lines are
  listed under the table, not added into it.

### 4.9 Ticket notes, brief, export

- **Trigger:** `/cg:ticket KEY [--brief] [--export [--mode full|team|shareable]]`; dashboard `#/tickets/KEY`.
- **What happens:** `cli ticket KEY` prints the summary and file list; Claude reads the ticket `README.md` and cites
  files. `--brief` makes **at most one model call** (none if nothing changed, or the daily cap is hit) and writes the
  ticket's brief. `--export` writes one HTML file.
- **Files:** `tickets\KEY\README.md`, `queries.md`, `requests.md`, `replay.sh`, `db-flow.md`, `artifacts\INDEX.md`;
  canonical JSON `data\tickets\KEY.json`.
- **If an item looks wrong:** items attributed by branch/carry/model that share nothing with the ticket are flagged
  *Needs review*. Fix with an inbox line `ABC-1001: keep <id>` or `ABC-1001: move <id> ABC-1002` (never deletes).

### 4.10 Search

`/cg:search <words> [--type …] [--ticket KEY] [--repo NAME] [--from] [--to] [--rebuild]`. Reads
`.worklog\cache\search.sqlite`, refreshed after each render. Workflows (`data\workflows`) are **not** indexed.

### 4.11 Recall skill, MCP tools, Worklog notes

- **Problem:** ask the worklog in plain words.
- **Trigger:** none you control directly — Claude invokes the `chitragupta` skill when your message matches its
  description (mentions a ticket ID, "what did I…", standup, leave, branches, DB flow…). The plugin's read-only MCP
  server offers 14 tools: `search`, `get_ticket`, `get_day`, `get_timesheet`, `get_branch_status`, `get_db_table`,
  `get_db_flow`, `get_db_investigation`, `get_db_impact`, `get_db_comparison`, `list_tickets`, `get_alerts`,
  `get_progress`, `get_graph` (`mcpserver.py:55-114`).
- **What it may do:** read the worklog; read-only Jira MCP tools (`jira_get_issue`, `jira_search`, …); one `SELECT` on
  a QA database connection (≤20 rows). **Only when you explicitly ask:** append one line to `inbox.md` (or run
  `cli log`), create `_drop\ABC-1001_<name>.md`, or end its reply with a `worklog-requests` / `worklog-dbflow` block
  that the tick files.
- **Not covered by the `/cg:` guard:** the skill's `allowed-tools` only pre-approve; any write still goes through your
  normal Claude Code permission prompt. Its limits are text rules, not enforced code.
- **Notable rule:** the skill tells Claude that when you *start or resume work on a ticket* it should read the ticket's
  release plan first (`user-skill/chitragupta/SKILL.md`, "Releases, branching plan, UAT"). See §5.
- **Worklog notes:** the CLAUDE.md block asks Claude to end important replies with `Worklog note: …`; the tick turns
  those (and lines you start with `note:`) into findings.

### 4.12 Branch and PR tracking

- **Trigger:** automatic in every tick (`sources` → `branches`); `/cg:branches KEY` (read), `/cg:check [KEY]` (fetch now),
  `/cg:branch link|unlink|abandon|restore|strategy …` (corrections).
- **What happens:** read-only Git (`git fetch` into remote-tracking refs only, never pruning) and host CLIs (`gh`,
  `glab`, `az`) list PRs; a delivery matrix checks every commit against every required target (qa, release, uat…).
  CI checks: GitHub only, your own open PRs, `gh api` GET.
- **What changes:** `data\tickets\KEY.json` → `git`, `data\git\<repo>\`; `/cg:branch` only appends an inbox line
  (`/cg:check` applies it at once). Your work repos' branches and working trees are never touched.
- **If wrong:** `/cg:check` says "Not checked: the background agent is busy" while a tick runs — retry. Lines starting
  with `!` are fetch or CLI sign-in failures (`gh auth login`, …).

### 4.13 Release tracking (opt-in)

Off unless `releases.enabled` is true (unset on the inspected machine). Adds the Jira release per ticket, release branch
per repo with confidence, release/QA/UAT stages and a monthly overview (`/cg:branches` with no key or `YYYY-MM`).
Decisions are recorded with `/cg:branch release-map|release-pick|release-branch|release-repos|uat|uat-deployed|uat-accepted`.
Bases and targets are certain only when the plan says `confirmed` or `linked`.

### 4.14 My progress

`/cg:progress [today|week|month|records|wins] [date]` and `/cg:progress reflect "note"` (writes a self-reported note).
Counts only commits/PRs by your **confirmed** identities; "unknown" is kept apart from zero. Dashboard **My progress**.

### 4.15 Database flow and investigation

- `/cg:trace KEY`: the ticket's DB flow and saved QA example. If `database_mcp: configured`, Claude may offer
  `agent qa-trace KEY` (read-only SELECTs on QA); it runs only after you say yes.
- `/cg:db table|flow|impact|compare|investigation|plan …`: reads cached evidence only. A live record trace is a separate
  step: `cli db plan …` (review) then `cli db run <p_…> --fingerprint <F> --wait` only when you explicitly ask.
- "No recorded impact links" never means "safe to change".

### 4.16 Sharing

`/cg:share KEY [sections] [--level team|public]`: always previews first (nothing written), shows what was removed, then
writes only after you say yes (`--yes`). Needs `share.targets` configured. `/cg:share --notes` lists the team's notes.
Never posts to Slack.

### 4.17 Pause capture

- **Trigger:** `/cg:pause` (on), `/cg:pause resume` (off), `/cg:pause status`; dashboard actions
  `capture-pause`/`capture-resume`.
- **What happens:** creates/deletes `.worklog\PAUSED`. While present: hooks record nothing and SessionStart prints no
  context; the tick skips everything but housekeeping (no ingest, extraction, inbox, 20:00 message, MCP jobs, Companion
  evidence, Evidence Graph). The branch-creation guard still runs.
- **It is global**, for every session and repo. It is **not** the Companion's task pause (§4.23).
- **Verify:** `cli status` → `Paused since …` / `Running (not paused).`

### 4.18 Dashboard

- **Trigger:** `/cg:dashboard [day YYYY-MM-DD|today|yesterday|-N | ticket KEY | timesheet|knowledge|search|health|setup|settings]`;
  `py -3 $cg dashboard open|status|stop|ensure|url`; Start-menu shortcut **Chitragupta**.
- **Address:** `http://127.0.0.1:<port>/` (port: `CHITRAGUPTA_DASHBOARD_PORT` → `dashboard.port` → 7419). Loopback only.
- **Pages** (`app/lib/shell.js`; keys after `g`): Today `t`, Tickets `k`, Releases `r`, History `y`, Profile `i`,
  Health `h`; under **More**: My progress `p`, Timesheet `s`, Knowledge `n`, Database `b`, Companion `c`,
  Evidence graph `v`, Search `f`, Team notes `m`, Setup `u`, Settings `e`. `#/day/<date>` exists without a nav entry.
  <kbd>Ctrl</kbd>+<kbd>K</kbd> palette, <kbd>?</kbd> shortcuts.
- **Writes:** only allowlisted routes (`writes.py`): `PATCH /api/settings`, `POST /api/settings/undo`,
  `POST /api/actions/<name>` (capture pause/resume, MCP check, relations detect, worklog refresh/exact/resend,
  calendar marks, brief refresh, search rebuild, scheduler repair, profile discover, reflection save, share, the `db-*`
  actions, and `companion`). Each checks Host, Origin, a per-start token, JSON, size and 30 writes/min, and is recorded
  in settings history.
- **If it won't open:** `dashboard status`. "older" → `py -3 $cg dashboard stop` then `/cg:dashboard`. A frozen
  dashboard (holds the port, never answers) is now reported as *not answering* by the pane. If `dashboard.autostart` is
  `false` (or `CHITRAGUPTA_DASHBOARD=0`), `ensure`/`open` return `disabled` — the code does not match
  `docs/configuration.md:375`, which says `/cg:dashboard` still starts it. Use `py -3 $cg dashboard serve` in that case.
  Server log: `.worklog\logs\dashboard.log`.

### 4.19 Companion: Daily Planner

- **Problem:** which of my tickets should I work on, and at what stage is each?
- **Trigger:** `/cg:plan` (text), dashboard **Companion** (`g c`), pane `/cg-plan`.
- **What happens:** cards for tickets visible in your confirmed profile, grouped by stage, ordered: pinned → resumable
  with blockers → resumable → Jira priority → due date → recent activity → key (`companionplanning.py:481-502`). Each
  card has a **Why** line and a next action. Read-only.
- **Important:** a ticket with commits, branches, PRs or changed files **but no Companion task** is a *legacy* card
  shown under **In development** with the next step **Set up task** and *Earlier development without a workflow*
  (`companionplanning.py:394-430`). [Reproduced, read-only] On the inspected install `/cg:plan` listed 51 cards
  (10 New, 41 In development) while `data\workflows` held **no** tasks — every "In development" card was legacy.
- **Selecting a card changes only what you view.** It never creates, starts or assigns anything.

### 4.20 Companion: set up a task (requirement baseline)

- **Trigger:** dashboard Companion → a card → **Set up task**, or `#/companion?ticket=ABC-1001`; from the pane
  **Set up task (browser)**.
- **Prerequisites:** a confirmed profile; ideally the Jira card cached (Jira MCP on); a repository.
- **Controls:** criteria checkboxes (proposed from `companion.criteria_fields`, then bullets under an *Acceptance
  criteria* heading), **Jira instance**, **Add local clarifications**, **Repository**, **Confirm baseline** (disabled
  while busy, without a repo, or with nothing chosen and no clarification).
- **What happens:** action `create` makes `data\workflows\w_<hash>\` at stage `new`, adds a reference to the ticket
  JSON (backed up first), and opens the Plan tab. Jira is never changed.
- **If the card has no criteria:** coverage is *unavailable*, never 100%; Jira text beyond 3,000 characters is a gap
  (*Requirements incomplete*). Add clarifications instead. If you read the whole ticket yourself, tick *I have read the
  ticket, and these are all of its requirements.* Only complete requirements can later be completed as verified.

### 4.21 Companion: plan versions

- **Write a plan manually** (free) → editor → **Save new plan version**. A plan with no steps is saved with two
  auto-steps (implementation, verification) mapped to all criteria.
- **Generate with Claude** / **Improve with Claude**: a paid `claude -p` call with no tools, 180 s limit, output
  validated, saved as a new version (Improve gives a *candidate* you must **Select candidate**). **Off until you set
  `budget.companion_call_usd` > 0** (Settings → Models & budget; default 0). It reserves that amount against
  `budget.model_daily_usd` (default $3); at most 2 jobs at a time; never retried automatically (**Retry** needs an
  acknowledgement that it may cost twice). Generate only works at stage `new` with no plans. On the inspected
  install the ceiling is unset, so the button shows *Generate with Claude unavailable: …*. [Reproduced: config read]
- Every save is immutable; **View version N**, **Select for review**, **Edit a new version**. The editor lists the steps.
- A step without text, with a wrong dependency or an unknown criterion is refused when you save; the message names the step.
  A step linked to no criterion can be saved, but the plan can't be approved until you link it, mark it as supporting with a
  reason, or remove it. See [Plans for one session](docs/session-plans.md).
- The planner, the page and `/cg:plan` name the same next step for a ticket ([the next step](docs/companion.md#the-next-step)).

### 4.22 Companion: review, approve, hand off, start

1. **Review tab.** Shows each criterion's coverage. Because Jev is blocked, it says *Automated evaluation unavailable*
   and offers **Record assessment** (your manual classification; does not change the stage). **Request evaluation**
   never appears.
2. Tick *"I reviewed this exact version and accept the unresolved risks, the unavailable Jev evaluation and the
   unknown working-tree state."* then press **Prepare coding handoff** (`approve`). It checks the exact plan version,
   the plan's steps, an unchanged context digest and requirements, an available repo, and that no other task owns the same
   worktree;
   moves to `approved`; saves an approval that **expires after 5 minutes** (`companion.py:16`).
3. **Handoff tab** → **Copy approved handoff**: checks the approval again and copies the complete text you approved, or
   nothing. It begins *CHITRAGUPTA HANDOFF* and names the ticket and the attempt; read it before you approve under
   **Review → Read the exact text this approval covers**. After 5 minutes nothing is copied (*approval expired…*) — press
   **Review and approve again**. See [handoff integrity](docs/handoff-integrity.md).
4. **You** paste it into an ordinary Claude Code turn. That turn runs under your normal permissions. Chitragupta does
   not submit it, and direct dispatch is disabled (`companionviews.py:371-372`).
5. Record the outcome: **Record as copied** (→ `execution_ready`), **Not submitted**, **Not sure**, **Cancel handoff**.
6. After a tick has captured that session, press **Associate session XXXXXXXX**. It needs work on ABC-1001 in that worktree
   from a turn you began after the approval; the pasted copy counts by itself. A session that doesn't fit says why
   ([linking a session](docs/session-recovery.md)). **This is the only action that moves the task to `in_development`.**
   Until then it stays *Handoff ready; not submitted*, after **Record as copied** *Handoff copied; not confirmed* (next step
   **Check last handoff**), and once the five minutes are over *Approval ran out; not submitted* (next step **Review handoff**).

### 4.23 Companion: track, pause, resume, verify, complete

- **Track (automatic):** the tick's `companion` step checkpoints new evidence (commits, files, tests, PRs) for open
  tasks without marking it reviewed; refreshes the execution owner (which lapses after 30 min without evidence); moves
  `in_development`/`awaiting_verification` → `pr_review` **automatically** when it sees an open PR; sets *stale* when
  the Jira requirements drift and *blocked* when the repo folder is missing. Skipped while paused.
- **Overview tab:** **Mark changes reviewed** (the only thing that acknowledges changes; reading never does),
  **Pause task (capture keeps running)** (active stages), **Request verification** (in development; each check you list is
  mandatory unless you tick *May not be needed* → Testing), **Reopen task** (with a reason; **Recheck saved evidence** once
  before the next closure), **Record current context** (you type commit, branch, working tree, configuration and
  environment; "Chitragupta inspects nothing"; no result counts until all of them are recorded),
  **Cancel operation**, and when paused **Prepare continuation** (after ticking *I reviewed the continuation…*;
  paused → `execution_ready`, then copy, paste, associate again).
- **`/cg:resume KEY`** (text): `cli companion resume KEY` — stage, approved plan, evidenced completed/pending/uncertain
  steps, changes since your last review, *Evidence graph since your checkpoint*, and one next action. Reads only; never
  starts coding; never marks changes reviewed. Several attempts → it lists them and asks.
- **Evidence tab:** **Recheck saved evidence** (recomputes the requirement ledger; runs no tests), **Record result**
  (your own observation, saved as self-reported, or a captured run; one result can prove criteria and settle listed
  checks), link to the Evidence Graph. Captured test runs don't record the working tree, the configuration or the
  environment, so they show *Applicability unknown* and can't verify a criterion alone.
- **Closing a task (Evidence tab, in Testing or PR review):** **Complete as verified** needs complete requirements, current
  proof for every criterion, every mandatory check settled, no open pull request or UAT reminder, and a merged pull request or
  your reason why none is needed. When the requirements are partial or unavailable, **Close the known work** needs the same and
  your reason why the rest stays unconfirmed; the task then shows *Known work closed*. A refusal names each gap. A closed task
  shows what came in later and offers to reopen; it never reopens by itself. See
  [What a completion says](docs/verification-scope.md).
- Three measures are never merged: plan coverage (advisory), implementation steps, functional verification.

### 4.24 Jev

Blocked. `jev.enabled` defaults to false, and even when true the transport refuses (`jev.py:277-289`); the capability
is hard-coded unavailable (`companionviews.py:370`). Every planner card lists *Jev unavailable by current safety policy*.
Use **Record assessment** instead.

### 4.25 Companion: Updates, drafts

- **Updates** (`#/companion?view=updates`): every recorded alert, ten per page, All tasks / This ticket,
  Active / Acknowledged & snoozed. **Acknowledge**, **Snooze…** (1 h, 1 day, 1 week), **Show again**. These only hide
  items in `data\workflows\.attention.json`; delivery and completion gates are unchanged.
- **Handoff → Drafts:** **PR reviewer**, **QA tester**, **Next developer session** templates built from evidence, no
  model. **Generate draft**, **Edit draft**, **Save new version**, **Copy draft**. Text: `cli companion draft <w_…>
  --audience pr|qa|session`.

### 4.26 Evidence Graph

- **Problem:** for each Jira requirement, what plan steps, code, tests, runs, PRs and release evidence support it.
- **Trigger:** `/cg:graph KEY [requirement]` (`cli graph summary KEY`, `cli graph trace KEY --requirement ac2`,
  `cli graph changes KEY`, `cli graph status`); dashboard **Evidence graph** `#/graph?ticket=KEY`; MCP `get_graph`;
  pane Evidence → **Ticket-wide trace**.
- **Built by:** the tick's `evidence_graph` step — dirty tickets first, at most 25 tickets or ~2 s per run. No model,
  Jira or Git call. Index `.worklog\cache\evidence-graph.sqlite` (derived, deletable); history `data\graph\KEY.json`
  (not recreatable).
- **Links are labelled** observed / declared / inferred / unknown. Requirement-level links exist only where you mapped
  evidence in the Companion; otherwise *Unverified association*. "Unverified" is not "Failed".
- **No requirements?** The summary gives a `Source:` reason (`not_cached`, `not_found`, `read_failed`, `empty`,
  `truncated`, `partial`), `Gap:` lines, Jira server/job lines and a `Next:` action. Don't assume the next tick fixes it.
- **Rebuild:** `cli graph rebuild` (only when you want it; skipped while a tick runs).
- [Reproduced, read-only] `cli graph status` on the inspected install: 51 tickets, 2 requirement rows, built the
  previous evening, *Behind on 32 visible ticket(s)*. Cause not established; possibly the 25-ticket/2-second budget per
  tick.

### 4.27 Native pane: the Chitragupta mod

- **Prerequisites:** load `cg-companion`: one session `claude --plugin-dir <checkout>\companion`, or always via
  `CLAUDE_CODE_PLUGIN_DIRS=<checkout>\companion` (that is how it is loaded on the inspected machine). Not in the
  marketplace. Must stay inside the checkout. Terminal, Desktop or VS Code surface.
- **Commands** (hyphen, not colon; `companion/hooks/register.js:81-118`):

  | Command | Effect |
  |---|---|
  | `/cg-panel` | Open or focus the pane (first time on **Task**) |
  | `/cg-panel ABC-1001` | Open on Task and select ABC-1001 for viewing **if** the lookup succeeds |
  | `/cg-panel close` | Close |
  | `/cg-plan` | Open **Tasks** |
  | `/cg-plan ABC-1001` | Open Tasks with `ABC-1001` typed in **Ticket key**. Nothing selected until you press **Find** |
  | `/cg-resume` | Open Tasks |
  | `/cg-resume ABC-1001` | Same as `/cg-panel ABC-1001` |

- **Frame:** header `CG · Chitragupta · <screen>`; one notice area (**Copy address**, **Retry**, **Hide message**);
  navigation **Task**, **Tasks**, **Updates (N)** (N = active alerts, hidden when 0), **More**,
  **Refresh saved data**, **Close**.
- **Task screen:** with no selection: *Pick up saved work?* + **Use ABC-1001**, or *Choose work to view* (legacy) +
  **Use …**, or *Choose your first task* + **Choose a task**. With a selection: *Selected task*, **Where you left off**,
  **Next step** with its reason and exactly one primary button (§5.4), why it comes first and what else there is to settle,
  **Evidence**.
- **Tasks:** **Ticket key** (Enter = **Find**; never searches Jira), **Filter tasks** (All open, Needs a plan,
  Plan review, In development, Paused, Testing, PR review, Closed), **Filter loaded tasks**, five cards a page,
  **Use ABC-1001**. Several repo attempts → **Choose a repository attempt** (**Use this attempt**,
  **Set up another repository (browser)**).
- **Updates:** *Alerts across your tasks*, **All tasks / This task**, **Active / Acknowledged & snoozed**,
  **View issue**, **Manage alerts (browser)**. Acknowledging happens only in the browser.
- **More:** **Plan details** (needs a plan), **Drafts (browser)** and **Task actions (browser)** (need a task),
  **Database**, **Source status**, **Appearance**, **Advanced help**.
- **Other screens:** Next step (**Prepare continuation (browser)**), PR status (**Open delivery (browser)**), Evidence
  (three measures, criteria, **Recheck saved evidence (browser)**, **Previous requirement / Next requirement**,
  **Open full trace (browser)**), Changes (**Mark changes reviewed (browser)**), Database (**Browse flows (browser)**,
  **Use saved ID (advanced)**).
- **Every "(browser)" button** calls `companion_open_workspace`, which re-authorizes the IDs, starts the dashboard if it
  is down (never replaces one), and opens exactly `http://127.0.0.1:<port>/#/<route>`. Pane messages: *Opening Plan in
  your browser…* → *Browser requested for ABC-1001 · Plan.* (the OS accepted; painting not claimed).
- **The pane never writes**, never calls a model, never submits a prompt. **Copy approved handoff** copies text only.
- **Options** (`/config` → cg-companion): `auto_open`, `prompt_band`, `privacy`, `density`, `accent`, `mark`; all off
  / defaults.
- **Verified only** with Claude Code's offline mod test kit (`claude plugin test companion`). [Unverified] painting,
  focus and browser launch in a live session.

---

## 5. "I asked for X, but Chitragupta did Y"

### 5.1 Who decides what, for one message

```
You type text in Claude Code
 │
 ├─ starts with /cg:NAME ? ──► UserPromptExpansion hook records "this prompt is a /cg: command" (cg-active marker)
 │                             Claude Code expands the skill; Claude maps your arguments to ONE `run.py cli …` command
 │                             For THIS prompt only, the guard denies every non-read tool (Edit, Write, git, …)
 │
 ├─ starts with /cg-NAME ? ──► cg-companion mod handles it (pane only; no Claude turn work, no writes)
 │
 └─ ordinary words ─────────► UserPromptSubmit hook (async): records the prompt + the ticket KEY found by regex
                              Claude decides what to do — possibly invoking the recall skill (reads; writes only
                              inbox/_drop when you explicitly ask)
                              Nothing in Chitragupta changes a Companion task, plan or stage from chat text.

Every 5 min the tick: re-attributes turns to tickets, writes notes, applies inbox lines, refreshes branches/PRs,
checkpoints Companion evidence, may move a task to PR review, builds the Evidence Graph.
```

| Decision | Made by | Inputs |
|---|---|---|
| Which ticket a turn belongs to | Engine (`common.ticket_for_turn`, `agent.attribute`) at tick time | Uppercase key in your prompt with a configured prefix; previous turn; branch from `.git/HEAD`; session ID |
| Which `/cg:` command runs | You, by typing it | — |
| Which `cli` call a `/cg:` command makes | Claude, following the skill's table | Your argument text |
| Whether the recall skill runs | Claude Code skill selection | Skill description vs your message |
| Which Companion task is *viewed* | You: dashboard URL `#/companion?w=…`, pane **Use**/**Find**, `/cg:resume KEY` | Explicit selection only; branch and chat never count (`companionviews.py:506-508`) |
| Which Companion task is *suggested* | Server (`companionviews.py:656-677`) | The one active execution owner, else the top unfinished planner card; never auto-selected |
| Companion stage changes | Your dashboard buttons; plus the tick's PR rule | `companion.action()` allowlist |

### 5.2 Ticket attribution rules (reproduced)

`common.ticket_for_turn` (`chitragupta/common.py:551-566`), in order:

1. A ticket **named in the prompt** (`src: prompt`; pasted Jira breadcrumbs give `src: jira-title`, using the last key).
2. **Short follow-up** (`carry-recent`): the prompt names no key, ≤12 words, within 30 minutes of the previous prompt,
   and the previous turn's ticket came from your own words — or the prompt is a task-notification
   (`agent.py:243-250`).
3. The session's **own work branch** (`src: branch`; only the session's first repo; `release/…`, `main`, `qa` etc. name
   no ticket).
4. The **last named ticket** in this session (`carry`).
5. Otherwise none.

Results from running the real functions with prefix `ABC` in an isolated temp home: [Reproduced]

| Input | Result |
|---|---|
| `start working on ABC-1001` | `ABC-1001`, prompt |
| `start working on abc-1001` | **none** (prompts need uppercase) |
| `start working on this ticket` | none → falls to rules 2–4 |
| `compare ABC-1001 with ABC-1002` | `ABC-1001` (first key) — but `ABC-1002` if you are on ABC-1002's branch |
| `Shop / ABC-1000 / ABC-1001` (breadcrumb) | `ABC-1001`, jira-title |
| `<task-notification>ABC-1003 done…` | none (never a selection) |
| any key, no prefixes configured | none |
| no key, branch `feature/ABC-1002-x`, carry ABC-1001 | `ABC-1002`, branch |
| same, but a short follow-up (carry_recent) | `ABC-1001`, carry-recent |
| no key, branch `main`, carry ABC-1001 | `ABC-1001`, carry |
| no key, branch `release/1.4`, no carry | none |
| branch in a *different repo* than the session's first | ignored → carry |

Branch names are matched case-insensitively for configured prefixes (and any UPPERCASE prefix, which the tick then
adds to config).

### 5.3 The specific questions

**"Start working on this ticket" — what receives those words? Does that select the ticket?**
Claude receives them; the async prompt hook records them. With no key in the text, no ticket is detected from the
words; the turn goes to a short follow-up's ticket, the branch's ticket, or the last named ticket. [Reproduced] Nothing
selects a Companion task; there is no "active task" anywhere in Chitragupta (`companion.py:833-834`:
"Selection, pinning and focus are UI-local and never durable actions"). [Code] Claude may also invoke the recall skill,
whose text tells it to read the ticket's **release plan** when you start work on a ticket — so a reply about release
branches and PR targets instead of starting the work is expected behaviour of the skill. [Code: skill text; whether
Claude invokes it is Claude's decision, Unverified for your case]

*How to confirm which ticket a turn went to:* after the next tick, `/cg:today` (time row) or the latest raw line:

```powershell
$h = (py -3 $cg cli where --json | ConvertFrom-Json).home
$f = Get-ChildItem "$h\.worklog\raw\*\*.jsonl" | Sort-Object LastWriteTime | Select-Object -Last 1
Get-Content $f -Tail 3 | ConvertFrom-Json | Select-Object ts,event,branch,ticket,ticket_src
```

(The hook's `ticket` is informational; the tick recomputes with carry. The `Needs review` list shows doubtful items.)

*How to confirm which Companion task is "active":* there isn't one. What you are **viewing** is in the dashboard URL
(`w=` / `ticket=`) or the pane's *Selected task*. What is **executing** is the task whose session you associated
(within 30 min of evidence). `/cg:resume KEY` shows its stage.

**"Make a plan" — does it create a plan, open one, or start execution?**
- Typed in chat: Claude writes a plan in the conversation. Nothing is saved to the Companion. [Code: no path from
  prompts to `companion.action`]
- `/cg:plan`: prints the Daily Planner. `/cg:plan ABC-1001`: prints `cli companion resume ABC-1001` (the task's plan
  state) or *has no task workflow yet*. Never creates or approves a plan (`skills/plan/SKILL.md`). [Code]
- `/cg-plan ABC-1001` (pane): opens Tasks with the key typed; nothing selected. [Code]
- Dashboard **Write a plan manually** / **Generate with Claude** create plan *versions*. Only **Prepare coding handoff**
  approves, and even that only prepares text. **Execution is authorized only by you pasting the handoff into an
  ordinary turn**, under your normal permissions; the task enters development only when you press **Associate
  session**. [Code]

**"I switched branches / opened another terminal / restarted Claude Code — which task and session?"**
- *Branch switch:* each hook event re-reads `.git/HEAD`. The current turn keeps its ticket; the next unnamed prompt
  goes to the new branch's ticket unless it is a short follow-up of a turn you named. A switch in another repo is
  ignored. [Reproduced rules; Code for HEAD read] SessionStart context and title use the branch at start only.
- *Another terminal:* a new session ID, its own raw file and no carry; first unnamed prompt → its branch ticket.
  Overlapping time across sessions is split, not doubled. [Code]
- *Restart:* attribution carry lives in the same session's raw file for the same work day. A new session ID starts
  without carry. Whether Claude Code's `/resume` keeps the session ID is decided by Claude Code [Unverified]. The
  native pane keeps its selection across `/clear` and `/resume` (*New conversation. Still viewing ABC-1001.*) but **a
  full restart clears it**; it then suggests saved work and waits for **Use**. The dashboard keeps whatever is in its
  URL. Companion task records on disk are unaffected by any of this. [Code]

**"The Companion shows one thing and the terminal another."** They show different state from different sources:

| Surface | Shows | Comes from | Refreshes |
|---|---|---|---|
| Session title / SessionStart context | Branch ticket's cached facts | `.worklog\cache\context\<KEY>.md` written by the last tick | At session start only |
| `/cg:today`, `/cg:ticket` | Time and findings per ticket | Data home, last tick | Each tick (5 min + run time) |
| `/cg:plan`, `/cg:resume` | Planner / one task | `data\workflows` + cached ticket/Jira records via the **plugin copy** of the code | When you run it |
| Dashboard Companion | Task in the URL | Same projections, via the **dashboard process's** code | Polls every 15 s while visible; **Refresh saved data** |
| Native pane | Selected task (in memory) | `companion_read` via the **working-tree** code | Every ≥15 s while open; **Refresh saved data** |
| Background results | — | **Runtime copy** of the code | Every tick |

So check (1) *what is selected* in each surface (the pane's *Selected task*, the dashboard URL), (2) *how old* the
data is (last tick in `cli status`; the pane's *Last read*), and (3) *which code* (§0.2). A dashboard started before
you edited code keeps serving the old code.

### 5.4 What the pane's one primary button means

The same next step as in the planner, on the page and in `/cg:resume`, decided in `chitragupta/nextaction.py` ([every state with its
step](docs/changes/A18.md#every-state-with-its-step)). First match wins:

| Situation | Button |
|---|---|
| Ticket selected, no task | **Set up task (browser)** |
| Several attempts of the ticket | **Choose an attempt** |
| Repository or branch unclear | **Resolve repository location (browser)**, **Confirm intended branch (browser)**, … |
| Another task holds the working tree | **Review other task (browser)** |
| Handoff recorded as copied | **Check last handoff (browser)** |
| Matching session captured | **Associate session (browser)** |
| Handoff outcome unknown, or copied and run out | **Record handoff outcome (browser)** |
| Requirements changed | **Review changed requirements (browser)** |
| Plan written for earlier requirements | **Revise plan (browser)** |
| Approval ran out or no longer fits | **Review handoff (browser)** |
| Proof out of date, or a reopened task | **Recheck evidence** |
| News that speaks against a closed task | **Reopen task (browser)** |
| Plan job running or being cancelled | **View plan progress (browser)** |
| Nobody knows how a plan job ended | **Check plan job (browser)** |
| Release mapping unresolved | **Resolve release mapping (browser)** |
| Unread changes | **Review changes** |
| No plan / plan with an error / plan saved / plan reviewed | **Create plan**, **Repair plan**, **Review plan**, **Prepare coding handoff** (all browser) |
| Approved, copy available | **Copy approved handoff** |
| In development or paused | **Review next step**; when every step has evidence **Request verification (browser)** |
| Testing | **Record current context (browser)**, **Review checks** |
| PR review with an open PR | **Review PR status** |
| Everything / only the known part proven | **Complete as verified (browser)** / **Close the known work (browser)** |
| Closed | **View evidence** |

### 5.5 Troubleshooting table

Label: **R** = reproduced, **C** = traced from code, **P** = possible explanation needing evidence.

| My action or wording | What I might expect | What the implementation does | Why | Reliable way to get or verify the intended result |
|---|---|---|---|---|
| "start working on ABC-1001" (chat) | Chitragupta selects/starts the task | Attributes this turn's time to ABC-1001. Companion unchanged. Claude may run the recall skill and report the release plan. | No code path from chat to Companion state; skill text says read the release plan when you start work (**C**, attribution **R**) | Dashboard Companion → card → **Set up task** / task; or pane `/cg-panel ABC-1001`. Check attribution in `/cg:today` after a tick. |
| "start working on this ticket" | Uses the ticket I'm looking at | Uses carry/branch, not the pane or dashboard selection | Attribution never reads Companion selection (**R**) | Name the key in uppercase in the prompt |
| `abc-1001` in lowercase | Detected | Not detected in prompts | Prompt regex is uppercase-only (**R**) | Write `ABC-1001` |
| Two keys in one prompt | Both / the second | First key in your own words, unless one is the branch ticket | `prompt_ticket` (**R**) | One key per prompt; put the intended one first |
| Pasted a Jira page | The ticket I was talking about | The last key of the breadcrumb, source `jira-title`; your own typed key still wins | (**R**) | Type the key yourself above the paste |
| Short follow-up after switching branch ("ok do that") | New branch's ticket | Previous turn's ticket (carry-recent) if ≤12 words within 30 min | Narrow-continuation rule (**C**/**R**) | Name the key, or write a longer prompt |
| Working on `main` / `release/x` | No ticket | Last named ticket in the session (carry) | Base branches name no ticket (**R**) | Name the key; or use a ticket branch |
| Second terminal, same ticket | Same ticket continues | New session, no carry; branch ticket or none | Carry is per session (**C**) | Name the key in the first prompt |
| `/cg:plan ABC-1001` | A plan is created | Shows the task's resume brief or *no task workflow yet* | Skill is read-only (**C**) | Dashboard Companion → **Write a plan manually** / **Generate with Claude** |
| `/cg:plan ABC-1001 then implement it` | Plan, then coding | Edits, Bash and git are **denied for that whole prompt** | `/cg:` session guard keyed on prompt_id (**R**) | Send `/cg:` commands alone; do the work in the next prompt |
| "make a plan for ABC-1001" (chat) | Saved in Companion | A plan in the chat only | (**C**) | Paste it into **Write a plan manually** and save |
| **Generate with Claude** disabled | Generates | *Generate with Claude unavailable: …* | `budget.companion_call_usd` defaults to 0 (**C**; unset on inspected install) | Settings → Models & budget → set a per-call ceiling; or write manually |
| **Prepare coding handoff** | Claude starts coding | Saves approval, prepares text | Direct dispatch disabled by design (**C**) | Handoff → **Copy approved handoff** → paste into a new turn |
| Copy handoff later fails | Copy works | *Nothing was copied: approval expired…* | Approval TTL 5 min (**C**) | **Review handoff**, approve again, then copy within 5 min |
| Coded after pasting, task still "Handoff ready" or "Handoff copied" | In development | Stays `approved`/`execution_ready` | Only **Associate session** starts development (**C**) | After a tick, Handoff → **Associate session …** |
| Task jumped to PR review | I didn't do that | Tick saw an open PR | `observed_pr` is automatic (**C**) | Expected; check `/cg:branches KEY` |
| `/cg:resume` | Capture resumes | Read-only task brief | Different commands (**C**) | `/cg:pause resume` for capture |
| `/cg:pause` | Pause this task | Pauses **all** capture; work done meanwhile is never recorded | Global flag `.worklog\PAUSED` (**C**) | Companion Overview → **Pause task (capture keeps running)** |
| `/cg-resume ABC-1001` vs `/cg:resume ABC-1001` | Same | Pane selection for viewing vs text brief in chat | Two plugins (**C**) | Use the one matching where you want to look |
| `/cg-plan ABC-1001` | Selects ABC-1001 | Only types it into **Ticket key** | By design (**C**) | Press **Find**, then **Use** |
| Pane lost my task after restart | Keeps it | Suggests saved work | Selection is in memory (**C**) | **Use ABC-1001** or `/cg-panel ABC-1001` |
| Planner says "In development" for a ticket I never planned | Not started | Legacy card from commits/branches/PRs | `_legacy` rule (**R** on inspected install) | **Set up task** to create a real task |
| Did work, `/cg:today` doesn't show it | Immediate | Appears after the next successful tick | Tick every 5 min; ~100 s runs (**R**, read-only) | `cli status`; `ticks.jsonl`; `agent tick` |
| I edited Chitragupta's code, background behaviour unchanged | Live | Tick uses the runtime copy; dashboard keeps old process | Three code copies (**R**) | `/cg:setup` (re-copies runtime); `dashboard stop` then `/cg:dashboard` |
| Mentioned a ticket ID, Claude ran Jira/worklog tools | Just answer | Recall skill invoked | Skill description triggers on ticket IDs (**C**) | Say "don't check the worklog" or ask directly |
| "I'm on leave Friday" | Just chat | Claude may append `leave: …` to `inbox.md` (permission prompt) → evening/corrected DM | Recall skill rule (**C**) | Check `inbox.md`; remove with `clear: <date>` via `/cg:log` |
| `/cg:graph KEY` says not built / behind | Current | Graph built in budgeted slices | 25 tickets / ~2 s per tick (**C**); 32 tickets behind observed (**R**); cause (**P**) | Wait for ticks or explicitly `cli graph rebuild` |
| Graph has no requirements | Requirements | Source reason (e.g. `not_cached`) | Jira card not cached / no criteria (**C**) | Follow the `Next:` line it prints |
| `git checkout -b` warned / didn't | Consistent | Warns only with a configured strategy, only on creation | Guard rules (**C**) | `/cg:branch strategy <repo> <name>` |
| No 20:00 Slack message | DM | Saved locally as not connected | Slack not set up (**C**) | `setup add-slack`, `setup slack-user`, `setup slack-test` |
| Browser button: *not answering* | Page opens | Dashboard frozen on its port | New uncommitted handling (**C**) | `py -3 $cg dashboard stop`, then `py -3 $cg dashboard ensure`, **Retry** |

### 5.6 Template to capture a real case

Copy this into a note (or a file in `_drop\` starting with the ticket ID) the next time it happens:

```markdown
## Chitragupta surprise — <date time>
- Exact input (copy-paste):
- Where entered: [Claude Code prompt | /cg: command | /cg- pane command | dashboard button (page/tab/label) | pane button (screen/label) | PowerShell]
- Session: new / resumed / /clear; other terminals open? 
- Repo + branch at the time (`git rev-parse --abbrev-ref HEAD`):
- What the dashboard URL / pane "Selected task" showed:
- What I expected:
- What happened (copy the reply or message):
- `py -3 $cg cli status` output:
- Last line of `<home>\.worklog\logs\ticks.jsonl`:
- Last 3 raw lines (ts, event, branch, ticket, ticket_src) — see §5.3:
- `py -3 $cg cli companion resume <KEY>` first lines (stage, next action):
- Recent lines of `%USERPROFILE%\.chitragupta\logs\security.log` (if something was blocked):
- `<home>\.worklog\logs\hook-errors.log` / `agent.log` (if any):
```

---

## 6. A realistic session, end to end (fictional ticket ABC-1001)

Setting: ticket **ABC-1001 "Order total ignores discount"**, repo `shop-api`, Jira MCP connected so the card is
cached, `budget.companion_call_usd` left at 0. **You** = your action; **Auto** = Chitragupta without you.

1. **Morning, open the planner.** **You:** Claude Code `/cg:plan`, or dashboard → **Companion**. You see ABC-1001
   under *New* with a Why line. Selecting it changes nothing on disk.
2. **Set up the task.** **You:** dashboard → card → **Set up task**; tick the proposed criteria (`ac1` discount
   applied before tax, `ac2` total never negative), pick **Repository** `shop-api`, **Confirm baseline**.
   **Auto:** `data\workflows\w_…\` created at stage `new`; Plan tab opens.
3. **Make a plan.** **You:** **Write a plan manually** → steps, files, tests → **Save new plan version** (stage
   `planned`). *Where it stops:* **Generate with Claude** is unavailable until you set a per-call ceiling; that is
   intentional.
4. **Review.** **You:** Review tab → classify each criterion → **Record assessment** (Jev is unavailable; there is no
   automated score) → tick the acknowledgement → **Prepare coding handoff**. **Auto:** stage `approved`; a 5-minute
   approval.
5. **Start work.** **You:** Handoff → **Copy approved handoff** → in Claude Code, a **new ordinary prompt** (not with a
   `/cg:` command): paste it as it is; it names the ticket and the attempt. Create the branch
   `feature/ABC-1001-discount` (the guard may warn if a strategy is configured). Back in the dashboard:
   **Record as copied** (stage `execution_ready`). **Auto:** hooks capture the turn; the next tick attributes it to
   ABC-1001.
6. **Associate.** **You (after ~5–7 min):** Handoff → **Associate session XXXXXXXX** → stage `in_development`.
   **Auto, every tick:** checkpoints commits, files, test runs as evidence (not reviewed).
7. **Pause for lunch / end of day.** **You:** Overview → **Pause task (capture keeps running)**. Don't use
   `/cg:pause` unless you want nothing recorded at all.
8. **Next morning, fresh session.** **You:** start Claude Code on `feature/ABC-1001-discount`. **Auto:** session title
   `ABC-1001 · shop-api`, cached ticket facts in Claude's context. **You:** `/cg:resume ABC-1001` → stage *paused*,
   completed/pending/uncertain steps, *Since your last checkpoint*, *Evidence graph since your checkpoint*, one next
   action. Or, with the mod: `/cg-panel ABC-1001` → **Where you left off** and the primary button.
   *Verify what resumed:* the stage in the brief, the dashboard URL `#/companion?w=w_…`, and `/cg:today` the next tick.
9. **Continue.** **You:** dashboard Overview → **Mark changes reviewed** (optional) → tick *I reviewed the
   continuation…* → **Prepare continuation** → Handoff → copy → paste in an ordinary turn → **Associate session**.
10. **Testing.** **You:** **Request verification** (stage *Testing*). Run your tests in Claude Code as usual.
    **Auto:** test runs are recorded but show *Applicability unknown*. **You:** Evidence → **Record current context** (commit,
    clean working tree, configuration, environment), then **Record result** for `ac1`, `ac2` and each check you listed.
11. **PR.** **You:** create the PR yourself (Chitragupta never does). **Auto:** the next tick sees it, moves the task to
    *PR review*, reads GitHub CI checks on your own PR. **You:** `/cg:branches ABC-1001` for delivery, `/cg:graph
    ABC-1001` for requirement-level evidence.
12. **Complete.** **You:** Evidence → write a decision → **Complete as verified**. While something is missing the page says what:
    a criterion without current proof, a mandatory check without a result, an open pull request, a UAT reminder, or
    requirements that are not complete. In that last case **Close the known work** and say why the rest stays unconfirmed.
13. **Evening.** **Auto:** at 20:00 the day is laid out as Jira entries and DMed if Slack is connected. **You:** copy
    them into Jira yourself; correct with `/cg:log`.

---

## 7. Where state lives, and read-only checks

| What | Where | Read with |
|---|---|---|
| Set up / home / runtime / paused | `%USERPROFILE%\.chitragupta\home`, `<home>\.worklog\PAUSED` | `py -3 $cg cli where`, `cli status` |
| Raw capture | `<home>\.worklog\raw\<day>\<session>.jsonl` | §5.3 snippet |
| Engine per-session state (carry inputs) | `<home>\.worklog\state.json` → `sessions` | open read-only |
| Tick history / health | `.worklog\logs\ticks.jsonl`, `.worklog\health.json` | `py -3 $cg agent status` |
| Errors | `.worklog\logs\agent.log`, `hook-errors.log`, `dashboard.log`; `%USERPROFILE%\.chitragupta\logs\security.log` (blocked actions) | Health page, `/cg:doctor` |
| Config | `<home>\.worklog\config.json` | Settings page (edits only allowlisted keys) |
| Tickets | `tickets\<KEY>\`, `data\tickets\<KEY>.json` | `/cg:ticket` |
| Companion tasks | `data\workflows\<w_…>\head.json`, `checkpoints\`, `jobs\`; `.budget.json`, `.attention.json` | `cli companion planner|resume|review|verification|handoff|changes` |
| Evidence Graph | `.worklog\cache\evidence-graph.sqlite`, `data\graph\<KEY>.json` | `cli graph status|summary|trace|changes` |
| `/cg:` command marker | `.worklog\cache\cg-active\<session>` | exists only during a `/cg:` prompt |
| Inbox | `<home>\inbox.md` | open read-only |

Other read-only commands: `py -3 $cg doctor [--fast]`, `py -3 $cg plugin status`, `py -3 $cg runtime status`,
`py -3 $cg setup mcp-status --cached`, `py -3 $cg dashboard status`, `py -3 $cg safety selftest`.
`python -m chitragupta.companion recover <w_…>` is a **write** (moves broken files to `quarantine/`); use it only when a
task says *recovery required*.

---

## 8. Mismatches between docs and code found while writing this

| Where | Docs say | Code does |
|---|---|---|
| `README.md:112`, `CHANGELOG.md:39` | link `docs/prd-implementation-report.md` | file does not exist |
| `docs/scheduling.md:12` | launcher `~/.chitragupta/current/hooks/run.py` | `~/.chitragupta/runtime/run.py` (`scheduler.py:128-129`; verified on the scheduled task) |
| `scheduler.py:15` | `doctor --repair` | doctor never repairs; use `setup scheduler --repair` |
| `docs/configuration.md:375` | with autostart off, `/cg:dashboard` / `dashboard ensure` still start it | `ensure()` returns `disabled` (`dashboard/__init__.py:184-200`); only `dashboard serve` ignores it |
| `companion/README.md` (Updates) | **Manage alert (browser)** | Updates screen says **Manage alerts (browser)**; the Alert screen says **Manage alert** |
| `docs/companion.md` (Jev section) | **Improve Plan**, **Execute Plan** | dashboard buttons **Improve with Claude**, **Prepare coding handoff** |
| `dashboard/server.py:1`, `dashboard/__init__.py:1` | "read-only / GET/HEAD only" | allowlisted write routes exist |
| `hooks/hooks.json` UserPromptExpansion matcher | also matches bare `plan`, `resume`… | harmless: `is_cg_command` only marks names starting `cg:` [Reproduced] |

Unreachable from any UI (server actions exist): `review` (the only path to stage `plan_reviewed`), `checkpoint`,
`archive`, `accept_requirement`, `dismiss_handoff`, `begin_dispatch`; GET `planning_prompt` / `improvement_prompt`.
Planned/absent: `/cg:attention`, `/cg:evidence`, `/cg:handoff`; live Jev; CI for GitLab/Azure DevOps; hooks without
`py -3` on macOS/Linux.

## 9. Not verified

- Anything that needs a live Claude Code UI: which skill Claude picks for a given sentence, pane painting/focus, the
  browser launch, whether `/resume` keeps the session ID.
- Live Jira, Slack, database, Git host or CI calls; Generate/Improve with Claude.
- Dashboard buttons were traced in code, not pressed.
- The cause of the Evidence Graph being behind on 32 tickets.

---

## 10. Cheat sheet

| I want to… | Do this | Verify here |
|---|---|---|
| Know it's running | `py -3 $cg cli where`; `py -3 $cg cli status` | `Set up: yes`, `Running (not paused)`, recent `Last tick` |
| Diagnose | `/cg:doctor` | failing rows + fix |
| Repair install / reload runtime | `/cg:setup` | `cli where` Runtime version; `/cg:doctor` |
| Attribute work to a ticket | Put `ABC-1001` (uppercase) in the prompt, or work on `feature/ABC-1001-…` | `/cg:today` after a tick; raw line `ticket_src` |
| See today | `/cg:today` | time table + 20:00 preview |
| Add time / leave / holiday | `/cg:log 1h on ABC-1001 at 18:30: sync` | printed line; `inbox.md`; `/cg:today` after a tick |
| Hours | `/cg:timesheet [month] [csv]` | table |
| Everything on a ticket | `/cg:ticket ABC-1001` | cited files |
| Search | `/cg:search order total --ticket ABC-1001` | `file:` paths |
| Branch/PR status | `/cg:branches ABC-1001`; refresh `/cg:check ABC-1001` | alerts, delivery per target |
| Fix a branch link | `/cg:branch link shop-api feature/x ABC-1001` | `/cg:check ABC-1001` |
| DB flow | `/cg:trace ABC-1001`; `/cg:db table shop.orders` | flow / passport |
| Stop recording | `/cg:pause` … `/cg:pause resume` | `cli status` |
| Open dashboard | `/cg:dashboard [ticket ABC-1001]` | `py -3 $cg dashboard status` |
| See tasks by stage | `/cg:plan` or dashboard **Companion** | planner groups (legacy = *Earlier work*) |
| Create a task | Companion → **Set up task** → **Confirm baseline** | `/cg:resume ABC-1001` shows stage new |
| Save a plan | Plan → **Write a plan manually** → **Save new plan version** | Plan versions list |
| Use Claude to draft a plan | Settings: `budget.companion_call_usd` > 0 → **Generate with Claude** | job status; new version |
| Approve and code | Review → acknowledge → **Prepare coding handoff** → Handoff → **Copy approved handoff** → paste in a new ordinary prompt within 5 min | *Prepared; not submitted*; then **Record as copied** |
| Mark task started | Handoff → **Associate session …** (after a tick) | stage *In development* |
| Pause a task only | Overview → **Pause task (capture keeps running)** | stage *Paused* |
| Resume a task | `/cg:resume ABC-1001` → Overview → **Prepare continuation** → copy → paste → associate | stage, *Since your last checkpoint* |
| Check requirements | Evidence → **Recheck saved evidence**; `/cg:graph ABC-1001` | three separate measures |
| Clear an alert from view | Companion **Updates** → **Acknowledge** / **Snooze…** | Acknowledged & snoozed filter |
| Task view in Claude Code | load `cg-companion`; `/cg-panel ABC-1001` | *Selected task* in pane |
| Understand a surprise | §5.5 table; fill §5.6 template | raw lines, `ticks.jsonl`, `security.log` |

---

### Appendix: cross-check against registrations

- **Hooks** (`hooks/hooks.json`): SessionStart ✔ 4.3 · PreToolUse (git/PR creation) ✔ 4.4 · UserPromptSubmit ✔ 4.2 ·
  UserPromptExpansion `cg-expand` ✔ 5.1 · PostToolUse ✔ 4.2 · Stop ✔ 4.2 · SessionEnd ✔ 4.2 · per-skill
  `safety session` ✔ 5.1/5.5.
- **`/cg:` skills (21):** branch ✔ branches ✔ check ✔ (4.12) · dashboard ✔ 4.18 · db ✔ trace ✔ 4.15 · doctor ✔ setup ✔
  4.1 · graph ✔ 4.26 · log ✔ worklog ✔ worklog-post ✔ 4.7 · pause ✔ 4.17 · plan ✔ 4.19 · progress ✔ 4.14 · resume ✔
  4.23 · search ✔ 4.10 · share ✔ 4.16 · ticket ✔ 4.9 · timesheet ✔ 4.8 · today ✔ 4.6.
- **Mod commands:** `/cg-panel`, `/cg-plan`, `/cg-resume` ✔ 4.27.
- **MCP:** `chitragupta` 14 tools ✔ 4.11 · `companion` `companion_read`, `companion_open_workspace` ✔ 4.27.
- **Dashboard pages** ✔ 4.18 · **write routes** ✔ 4.18, Companion actions ✔ 4.20–4.25.
- **Background:** scheduled task `Chitragupta` → `agent tick --from-task` ✔ 4.5 · SessionStart maintenance ✔ 4.3 ·
  Companion plan jobs `agent companion-job` ✔ 4.21.
- **Recall skill** + CLAUDE.md block ✔ 4.11.
