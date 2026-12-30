# Development

Read [CLAUDE.md](../CLAUDE.md) first. It is the contributor contract: fixed names, the fail-open rule for hooks, the standard-library rule, and **no company or personal data anywhere in the repo**.

## Setup after cloning

```
python scripts/install_git_hooks.py     # pre-commit: deny-list + secret scan on staged files
```

The deny-list lives at `notes/denylist.txt`. `notes/` is git-ignored, so each contributor writes their own. Put one term per line, or use `re:<regex>`; lines starting with `#` are comments. List your employer, clients, internal hosts and tool names, real ticket prefixes and colleagues' names. `scan.py` refuses to pass without a deny-list, except with `--secrets-only`.

## Dev loop

Never point a dev session at a real data home. Develop against a copy.

1. **Make a dev home** (git-ignored, inside the repo):

   ```
   python scripts/sync_dev_home.py --source <a data home to copy> [--dest .dev-home] [--force]
   ```

   The copy's git remote is removed and `branch_fetch` is turned off. Slack, the Jira and database MCP jobs, and the nightly backup are switched off too, so nothing reaches outside the machine. The source is only read. The script prints the environment for the session. You can also start from an empty folder and run setup against it.

2. **Set the dev environment.** In PowerShell, from the repo root:

   ```
   $env:CHITRAGUPTA_HOME       = "$PWD\.dev-home"       # data home
   $env:CHITRAGUPTA_USER_DIR   = "$PWD\.dev-user"       # runtime + pointer, not ~/.chitragupta
   $env:CHITRAGUPTA_CLAUDE_DIR = "$PWD\.dev-claude"     # recall skill + CLAUDE.md block, not ~/.claude
   $env:CHITRAGUPTA_NO_TASK    = "1"                    # never touch the real Task Scheduler
   $env:CHITRAGUPTA_DEV        = "1"                    # lets setup accept a home inside the repo
   $env:WORKLOG_HOME           = "$PWD\.dev-throwaway"  # only if a legacy worklog engine's hooks are installed
   ```

   `CHITRAGUPTA_DASHBOARD_PORT` moves the dev dashboard off the default port. Use it if an installed copy is already running on 7419.

3. **Make a scratch repo** to work in, for example `.dev-scratch` with a branch like `feature/ABC-1001-demo`.

   **Always create `.worklog-ignore` in a scratch repo before its first session if another worklog is running on this machine.** That could be an installed Chitragupta or a legacy engine. Environment variables only redirect the hooks of the session you start, but the other worklog's background transcript scan reads Claude Code's transcripts directly. Without the file, that scan files your dev session into your **real** data home.

   The file also stops the dev copy from capturing that repo. To test capture end to end, run the dev session under its own Claude Code config folder (`$env:CLAUDE_CONFIG_DIR = "$PWD\.dev-config"`, which needs its own `/login`). Then no other worklog sees the transcripts at all.

4. **Load the plugin from the checkout:**

   ```
   claude --plugin-dir <path to this repo>
   ```

   Use `/reload-plugins` after changing skills or hooks. Check two things: events land in `.dev-home\.worklog\raw\`, and nothing lands in your real data home.

5. **Run engine commands** straight from the checkout, with the same environment:

   ```
   py -3 -m chitragupta agent tick --force
   py -3 -m chitragupta doctor
   py -3 -m chitragupta dashboard ensure
   py -3 hooks/run.py cli today
   ```

`.dev-home/`, `.dev-user/`, `.dev-claude/`, `.dev-scratch/` and `.dev-throwaway/` are git-ignored.

## Tests

```
python -m unittest discover -s tests -t .
```

The tests are standard-library `unittest`. Each test runs in its own temp `CHITRAGUPTA_HOME` and `CHITRAGUPTA_USER_DIR`, with maintenance, dashboard autostart and the real Task Scheduler all switched off (`tests/support.py`). `Isolated.isolate()` registers the restore as the test's first cleanup, so it runs last, after `tearDown()` and every cleanup the test adds; `restore()` is kept for old `tearDown()`s and does nothing itself. The restore fails the test when a temp folder can't be removed (usually a file left open). Importing `tests/support.py` also points `CHITRAGUPTA_HOME`, `CHITRAGUPTA_USER_DIR` and `CHITRAGUPTA_CLAUDE_DIR` at one temp folder for the whole run when they aren't set, so nothing that runs between tests can reach your real folders. Every model, Slack and MCP call is stubbed, and tripwires fail a test that tries a real one. The data is synthetic: `ABC-1001…1004`, `acme.test`, a `shop` schema. The golden Jira-worklog layouts are compared byte for byte.

CI (`.github/workflows/test.yml`) runs on Windows and Ubuntu with Python 3.10, 3.11 and 3.12. It runs the version check, the secret scan (`--secrets-only`, since the deny-list is local) and the unit suite.

The dashboard job installs the locked Playwright client and matching Chromium Headless Shell on Ubuntu. It runs `scripts/ui/run.py` and `scripts/ui/companion.py` against isolated fixtures. A macOS job checks the launcher and the command skills with Python 3.12. The Windows and Ubuntu unit suites include the same launcher tests.

### UI checks

Browser checks for the dashboard, on the same synthetic home the unit tests use (never a real one):

```
cd scripts/ui; npm ci; cd ../..                  # once: playwright-core, which drives your installed Chrome or Edge
python scripts/ui/run.py [--shots <folder>]      # every page, explicit light/dark themes, 1440/1280/900 px
```

It fails on a serious or critical axe violation (WCAG 2.2 AA; axe-core is vendored in `scripts/ui/vendor/`, dev only), a console error, any request leaving `127.0.0.1`, a first view slower than 1 s, horizontal scrolling at every tested width, or a keyboard check: skip link first, focus visible and targets of at least 24 px on every stop, the palette, tabs, `?` and `g` shortcuts, and the live event stream. `--shots` saves a screenshot of every page.

The same run merges the database scenario of `tests/dbfixture.py` into that home (`scripts/ui/dbhome.py`: two qa
connections, a second permitted environment, a blocked one, a denied one, a delayed refund, a saved flow and
investigation) and `scripts/ui/dbcheck.js` first runs the eight database walkthroughs (browse Knowledge → Database, discover one table, explain one
operation, trace a record across two databases, inspect a missing downstream observation, analyze a column change,
compare two permitted environments, revoke a connection and a profile) at 390, 768, 900, 1280 and 1440 px in light and
dark, then a keyboard-only pass of Explain flow and Record journey. The trace runs in the server process through the
fake database MCP: `mcpjobs.run` is a tripwire, so no model, provider or real database is ever reached. Besides the
checks above it fails on any transport, model or process call while rendering (counted in `<home>/ui-db-calls.json`),
a request URL carrying the record key, a lost input after an error or a refresh, and revoked data that is still
reachable (views, search, detail by ID, the database library).

```
python scripts/ui/run.py --db-only --shots notes/local-tests/db-review-assets/dashboard   # only the database walkthroughs
python scripts/ui/run.py --no-db                                                         # the rest, without the scenario
```

`--shots` also copies one screenshot per walkthrough at 1440 px light and 390 px dark into the folder's parent. For
iterating, `CG_UI_DB_QUICK=light:1440` runs one theme and width, `CG_UI_DB_WALKS=discover,trace` some walkthroughs and
`CG_UI_DB_VERBOSE=1` adds page text to failures.

The page is plain ES modules with no build step: `chitragupta/dashboard/app/` (`main.js`, `lib/`, `pages/`, `app.css`) and the vendored Preact in `third_party/preact/`. Components use a small tagged-template helper (`lib/html.js`) instead of JSX.

Set `CG_UI_FOCUS=profile` for the profile walkthrough. It checks masking, tag editing, working preferences,
review and copy, a settings save and undo, drafts, repository filtering and all four profile sections on
320–1440 px screens. Use `--shots notes/local-tests/profile-ui` for the synthetic profile screenshots.

Set `CG_UI_FOCUS=insights` for the Engineering insights walkthrough, including keyboard access, date filters,
file and folder views, links to evidence, narrow screens and recovery after a profile access change.

### Engineering insights benchmark

[Engineering insights](dashboard.md#engineering-insights) loads on demand through `dashboard/insights.py`.
It checks personal scope and projects one fingerprint per ticket and pattern into an in-memory SQLite index.
The primary key supports grouped counts and latest ticket examples. The four report windows share this
index. A refresh checks file metadata and updates changed sources. Only selected tickets supply display
labels. Test with `tests.test_insights`, the `insights` browser case and `scripts/benchmark_insights.py`.

Run `python scripts/benchmark_insights.py` for 1,000 and 10,000 synthetic tickets. Each has an error, a question,
a sent query and two changed files, including one unique path. The script checks the counts and reports the first
backend read, median of ten repeat reads, SQLite page allocation and compact JSON size. The index size excludes
Python file metadata, cached reports, temporary objects and browser memory. The first read builds the index.
Repeat reads still check file metadata so edits, removals and profile changes take effect.

### Debugging lookup benchmark

Run `python scripts/benchmark_debugging.py` for 1,000 and 10,000 synthetic tickets. It reports the initial search index build time separately, then times diagnostic parsing, a fresh read-only SQLite connection, candidate selection, personal scope checks, ranking and redaction. Each case checks the answer and reports the first lookup, median and p95 over 100 subsequent runs. Process startup, hook capture and browser rendering are outside the measurement.

The hook probes up to 15 terms with 48 indexed entries per term and reads at most 12 ticket records, 2 MiB per record and 4 MiB total. It returns up to three matches. `tests.test_debugging` checks the query plan and forbids full ticket or scope scans on this path. Ordinary search keeps its own result counts and pagination. Only changed ticket sources refresh their debugging terms.

### Ticket response benchmark

Run `python scripts/benchmark_dashboard.py` from the repository root. It creates disposable homes with 1,000 and 10,000 synthetic tickets and a confirmed profile. It measures requests over loopback through receipt of the complete uncompressed JSON body. Each request is checked for HTTP 200 and the expected ticket count outside the timed interval. The full list is the unpaged endpoint in the same build.

The first sample for each request includes opening a connection. Requests run in the order below on one server per data size, so later requests can reuse earlier reads. The median and 95th percentile use 20 more requests on that connection. Adjust with `--runs N`. These timings exclude rendering and vary with filesystem and CPU load.

| Tickets | Request | First (ms) | Median (ms) | p95 (ms) | Bytes |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1,000 | Quick find | 35.49 | 3.61 | 4.79 | 228 |
| 1,000 | Key search | 5.20 | 4.07 | 4.60 | 56 |
| 1,000 | First page | 62.03 | 13.29 | 16.39 | 59,144 |
| 1,000 | Filtered | 12.49 | 12.47 | 14.65 | 58,685 |
| 1,000 | Full list | 58.65 | 25.38 | 40.00 | 935,871 |
| 10,000 | Quick find | 249.29 | 37.15 | 42.14 | 233 |
| 10,000 | Key search | 50.70 | 44.62 | 64.08 | 56 |
| 10,000 | First page | 500.63 | 113.59 | 235.66 | 59,271 |
| 10,000 | Filtered | 218.58 | 105.04 | 189.71 | 58,799 |
| 10,000 | Full list | 1444.54 | 1100.56 | 1355.45 | 9,370,274 |

Example run on Linux with Python 3.12.16. Quick find returns five recent keys and titles. Key search looks up `ABC-1999`. The first page contains 50 rows. The filtered request selects page two for completed tickets in `shop-api`, sorted by time. Page sizes bound response bodies, but each request still checks file metadata across the home and a table request filters and sorts in memory.

### End-to-end (opt-in, real model calls)

These scripts make real `claude -p` calls. That costs money and needs a signed-in Claude Code. They do nothing unless `CHITRAGUPTA_E2E=1`. Each runs in a throwaway home with synthetic data and never reaches Slack or Jira. `CHITRAGUPTA_E2E_CLAUDE` picks the `claude` executable.

```
$env:CHITRAGUPTA_E2E = "1"
py -3 scripts/e2e/e2e_selftest.py --simulated   # hook launcher fed directly, then a real tick
py -3 scripts/e2e/e2e_selftest.py --live        # a real claude -p session with only Chitragupta's hooks
py -3 scripts/e2e/e2e_upgrade01.py              # saved requests + DB flow with real models
py -3 scripts/e2e/e2e_upgrade02.py guard        # read-only guard against the stub database MCP
py -3 scripts/e2e/e2e_upgrade02.py jobs         # schema card, QA trace, link map against the stub
```

Add `--keep` (or `KEEP=1` for `e2e_upgrade01`) to keep the temp folder.

### Parity harness

`scripts/parity.py` runs the legacy worklog engine and this package side by side on two copies of one data home. Both copies get a frozen clock, recorded model answers, MCP and Slack off, and a simulated private repo. The harness then compares the trees and outputs byte for byte:

```
python scripts/parity.py --old-engine <legacy .worklog/engine> --source <data home> --work <empty dir>
```

It writes `<work>/parity-report.md` and nothing outside `<work>`. Use it whenever you touch rendering, merging or the Jira-worklog layout.

### Companion

`tests/test_companion*.py` and `tests/test_jev.py` cover the workflow core, planning, jobs, the Jev adapter (stub
transports only) and the projections, including a two-process save race and a 1,000-task scale test that prints p50 /
p95 timings. `python scripts/ui/companion.py notes/local-tests/companion-review-assets` walks the Companion page at
390–1440 px in both themes against a synthetic home, with the plan job driven by a stub caller. The optional native
mod has its own offline tests: `claude plugin test companion` and `claude plugin validate companion`. They run the
mod's handlers in Claude Code's test kit; they are not a walkthrough of a painted pane. The kit does not route a
plugin's `$.ui.focus` to test hooks and runs one act at a time, so `companion/tests/focus.test.ts` drives the
coordinator directly with a stand-in host for focus moves and late replies. `tests/test_companion_navigation.py`
covers the selection-scoped next action, the suggestion, the paged `attention` read, the browser guard
(`safety/browser.py`) and `companion_open_workspace` with the dashboard lifecycle and the launcher stubbed. The
browser check (`python scripts/ui/companion.py notes/local-tests/companion-redesign`) also lands every `view` and
`section` deep link and pages a 50-alert Updates fixture. The ticket's embedded Plan & verify tab, the three ticket tabs, the earlier `?tab=` addresses, the Actions menu, the list's Back behaviour and Today's task rows are walked by the `workspace` and `todayTask` cases of `scripts/ui/regressions.js` (`CG_UI_FOCUS=workspace python scripts/ui/run.py --no-db` runs one case alone). Search's browse links and Back, Ctrl+K and Cmd+K, the Settings sections and the repairs beside failing connections, bookmarks and every <kbd>g</kbd> shortcut, cold first-view request counts, 320 / 390 / 768 / 1440 px and 200% zoom, and reduced motion are walked by the `discovery` case. The `quickFind` case delivers the ticket lookups by hand: a late answer for the empty box, Enter before the answer, and typing on after it. The Worklog's Day, Week and Month views are walked by the `worklogViews` case: the entry columns, copies that match the selected date (button, <kbd>c</kbd> and the palette), tracked time against the draft and *Compare activity and entries*, stale Jira, a failed send, a missing timeline, a day with zero entries, a day whose ticket has to be moved, the switcher's position, the week's and month's own CSV, the review marks, History's links, the lazy per-ticket fold and 320 / 390 / 768 / 1440 px widths.

### Evidence Graph

`tests/test_graph_*.py` and `tests/test_observed_head.py` cover the model and its status rules, the builder from
cached records, the index and history files (publish order, recovery, the lock, rebuild), the three views (bounds,
paging, scope and privacy, no write, no process or connection on a read), Resume and the dashboard route and page.
`tests/test_graph_scale.py` builds two synthetic homes (200 tickets, and one ticket at every cap) and asserts only
the guards; set `CG_SCALE_REPORT=1` to print the timings, peak memory and file sizes recorded in
[evidence-graph.md](evidence-graph.md#performance-measured). It takes a few minutes. `python scripts/ui/run.py`
builds the graph of the synthetic tickets (`scripts/ui/graphhome.py`) and walks the `#/graph` page with the other
browser checks.

Set `CG_UI_FOCUS=graphReview` for recent-ticket search, focus return, a synthetic two-repository trace,
ledger links and a failing mapped check at 320–1440 px in both themes. Pass `--shots notes/local-tests/graph-review`
to capture desktop and phone examples. The separate `graphVisibility` case covers selection, the long ticket
picker and Knowledge connections. The [implementation plan](evidence-graph-plan.md) describes each phase.

Use `CG_UI_FOCUS=graphPhases` for search, deep links, diagrams, review, impact and revocation.
Run `python scripts/ui/graph_flow.py` separately for a built two-repository graph and a single confirmed
Companion mapping in an isolated temporary home. Set `CG_GRAPH_SHOTS` to an absolute output directory
to save the relationship screenshot. Run `python -m unittest tests.test_graph_explorer` for reader parity,
visibility, history, candidate validation and traversal tests.

## Scans

```
python scripts/scan.py --all          # every tracked + untracked-not-ignored file
python scripts/scan.py --staged       # what the pre-commit hook runs
python scripts/scan.py --history      # every commit: patches, messages, author/committer — before any push to a new remote
python scripts/scan.py --all --secrets-only   # what CI runs
```

`CHITRAGUPTA_DENYLIST` points the scans at another deny-list file. Never bypass the pre-commit hook with `--no-verify`.

## Versioning

The version lives in three places: `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json` and `chitragupta/__init__.py`. They must agree, so change them only with the script:

```
python scripts/bump_version.py 0.2.0
python scripts/bump_version.py --check    # exit 1 if they disagree (CI runs this)
```

The project uses Semantic Versioning, and `CHANGELOG.md` follows Keep a Changelog. Every user-visible change updates `docs/` and `CHANGELOG.md` in the same commit.

The data home's formats are shared with existing installs. Any format change needs a forward-only migration in `chitragupta/migrate.py` that backs up first.

## Release

1. Move the `[Unreleased]` entries in `CHANGELOG.md` under the new version, with today's date.
2. Run `python scripts/bump_version.py X.Y.Z`.
3. Run `python -m unittest discover -s tests -t .` and check it is green.
4. Run `python scripts/scan.py --all` and `python scripts/scan.py --history`, and check both are clean.
5. Run `claude plugin validate .`. It passes with one expected warning: the root `CLAUDE.md` is a contributor doc.
6. Check a fresh install. Use a temporary `CLAUDE_CONFIG_DIR` plus `CHITRAGUPTA_USER_DIR`, and set `CHITRAGUPTA_NO_TASK=1`. Install from the marketplace, confirm the "isn't set up yet" line, run `/cg:setup`, then check capture, a tick, the daily note and the dashboard.
7. Commit, tag `vX.Y.Z` and push. Check that CI is green.

Users get the update through Claude Code's plugin update. The first eligible detached maintenance run from that plugin
[refreshes the stable runtime](install.md#refreshing-a-local-plugin) and reconciles the dashboard, including same-version edits.

## Moving from a legacy worklog engine

`scripts/cutover.py apply --home <data home>` retires a standalone install of the legacy worklog engine. It backs everything up first into `~/.chitragupta/backups/cutover-<timestamp>/`, with a zip of the data home and a manifest. Then it:

- disables the old scheduled task
- removes its hook entries, skill and CLAUDE.md block

`--dry-run` shows the plan without changing anything. `scripts/cutover.py rollback` restores everything from the manifest. Data is never deleted.

Dashboard unit and browser fixtures freeze their clock at local noon. This keeps their activity samples nonempty even when checks start in the first minute after midnight.

For isolated browser runs, `CG_UI_BROWSER` can select an explicit installed browser or a disposable Playwright headless-shell executable. `CG_UI_FOCUS=alerts` runs the delivery-alert regression alone; it is also included in a full browser run. Keep browser profiles and caches in disposable folders; short paths avoid Windows cache path limits.
