# Chitragupta Companion (optional native mod)

An optional Claude Code mod that shows Chitragupta's cached, profile-scoped projections in one native pane and opens
exact dashboard pages when you press a browser button. Planning, approval, handoff, acknowledging alerts and every
other change stay protected actions in the dashboard's Companion page; the pane never makes them. The core `cg`
plugin works the same without it.

## What it adds

| Command | What it does |
|---|---|
| `/cg-panel [TICKET \| close]` | Opens or focuses the **Chitragupta** pane on **Task**. With a ticket, the ticket is looked up in your saved work and selected for viewing once the lookup succeeds. `close` closes the pane. |
| `/cg-plan [TICKET]` | Opens **Tasks**; a ticket is typed into **Ticket key** for you to **Find**. Nothing is selected or started by the command. |
| `/cg-resume [TICKET]` | Selects a saved task for viewing (or opens **Tasks** without a ticket). It reads only; capture is unaffected and `/cg:pause resume` stays the global capture control. |

The pane has four destinations, each a replacement body (never stacked above another):

- **Task**: the selected ticket and repository, its stage, **Where you left off** (the saved summary and its recorded
  time, or *No saved checkpoint yet.*), **Next step** with its reason and exactly one primary button, why it comes first when
  something else waits, what else there is to settle, an optional note, and **Evidence**. The step is the one
  the dashboard and `/cg:resume` show; the pane works out none of its own. An approval says until when it can be copied. Without a selection it shows one labelled suggestion (*Pick up saved work?*, or *Choose work to view /
  Suggested from saved activity / No Companion plan saved.* for recorded activity without a plan) with **Use TICKET**,
  or *Choose your first task*. Selecting changes only what you view: nothing is created, approved, executed or
  acknowledged.
- **Tasks**: **Ticket key** (Enter = **Find**; it looks the ticket up in saved, authorized data and never fetches
  Jira), **Filter tasks** (All open, Needs a plan, Plan review, In development, Paused, Testing, PR review, Closed),
  **Filter loaded tasks** (filters only the cards already read), each card with its next step, five cards a page with **Showing X–Y of N** and
  Previous / Next, and **Use TICKET** on each card. A ticket with several repository attempts opens **Choose a
  repository attempt**; nothing is chosen for you.
- **Updates**: **Alerts across your tasks** with the profile-wide count of active recorded alerts (the badge on
  **Updates (N)** means exactly that), ten a page through the complete set, **All tasks / This task**, **Active /
  Acknowledged & snoozed**, **View issue** details and **Source status** below, counted apart from the alerts.
  Acknowledging and snoozing stay in the browser (**Manage alert (browser)**).
- **More**: Plan details, Drafts (browser), Task actions (browser), Database, Source status, Appearance and Advanced
  help. Entries that need a selected task say so instead of looking actionable.

**Evidence** keeps three things apart: this repository attempt's three measures (*Plan coverage (advisory)*,
*Implementation steps*, *Functional verification (weighted)*; an unavailable evaluation reads *Evaluation unavailable*,
never 0 of N), what closing the task may claim and what stays unconfirmed, its criteria five a page, and the **Ticket-wide trace · All repository attempts** from one cached
Evidence Graph summary. The trace selects a requirement by its stable ID (a refresh or a reordering keeps your place),
labels *Linked* as a recorded relationship and a declared *Covered* as not evaluated, and says *Evidence may be out of
date* with the build time when the graph is behind its inputs.

**Refresh saved data** rereads the cached projections only (*Saved data reloaded. External sources were not
checked.*). On a failure the earlier view stays, labelled *Showing an earlier saved view. Could not reload.*, with
Retry. One notice area holds one message; errors stay until resolved or **Hide message**.

## Selection, conversations and restarts

- A new selection is committed only after its read succeeds in the current profile; on failure the previous task and
  the typed key stay (*Could not open ABC-1002. Still viewing ABC-1001.* with Retry) and a late reply is dropped.
- A committed switch closes the compatibility panes and clears a database view chosen under **More → Database** (its
  saved record stays).
- `/clear` and `/resume` keep a valid selection (*New conversation. Still viewing ABC-1001.*) and revalidate it.
  Execution ownership is never moved to the new conversation.
- Closing and reopening the pane in the same host session keeps the selection and the screen. A full restart keeps no
  UI selection: the pane suggests saved work and asks you to **Use** it.

## Browser buttons

A button that says **(browser)** (or has *Opens in browser* above it on a narrow pane) calls the plugin's
`companion_open_workspace` action, only on your press. It sends a destination name and validated IDs; the server
re-authorizes them, makes sure this data home's dashboard answers on its configured port (it starts it when it is
down, and never stops or replaces a running one), and opens exactly `http://127.0.0.1:<port>/#/<route>`:

| Destination | Route |
|---|---|
| Profile, Setup, Health | `#/profile?section=identity`, `#/setup`, `#/health` |
| Task setup / Another repository | `#/companion?ticket=KEY` / `…&new_attempt=1` |
| Overview, Plan, Review, Evidence, Handoff | `#/companion?w=<id>&view=resume|plan|review|verify|handoff[&section=…]` |
| Updates | `#/companion?view=updates[&filter_ticket=KEY][&alert=<id>]` |
| Delivery | `#/tickets/KEY?tab=branches` |
| Evidence graph | `#/graph?ticket=KEY&req=<requirement>` |
| Database | `#/db?flow=<f_…>[&tab=evidence|journey]` or `#/db` |

The pane says *Opening Plan in your browser…*, then *Browser requested for ABC-1001 · Plan.* (the OS accepted the
address; whether a page painted is not claimed). A launch failure shows *Could not open your browser.*, the exact
address, **Copy address** and **Retry**; an older, foreign or other-home dashboard is explained and left alone, and a dashboard that holds its port but never answers is reported as not answering (with the command that restarts it), not as another app. A
remote or mobile surface cannot reach this machine's loopback address: copy it into a browser on this machine.

## Layout and keyboard

- The first explicit open asks for 40 body columns and 24 rows; the host's actual size and your resizing win.
- At 28 columns buttons stack; at 20 every action stays reachable through wrapping and the host's scrolling. Long
  ticket keys get their own line and are never shortened. When a label cannot fit, a deliberate short label is used
  (Refresh with *Saved data* beside it, Copy handoff, Choose task, Use task), never an ellipsis.
- One control per screen has `autoFocus`: the primary action on Task, **Ticket key** on Tasks. Explicit handlers move
  the ring after a redraw (after **Use**, to the task's primary; **Back** returns to the control it came from); a
  read, a redraw or a poll never moves it, and once you move the ring yourself the initial read leaves it there.
- Tab / Shift+Tab and the host's arrows move between controls; Enter activates the focused one; Escape returns the
  keyboard to the host. Detail screens have **Back**; **Close** is always there.

## Activation and minimum version

- Tested with Claude Code **2.1.302** (`claude --version`). The offline kit also passes under **2.1.306**. Earlier
  versions are not tested.
- In a local Claude Desktop **Code** session, install the core `cg` plugin and run `/cg:setup`. Run `/plugin install cg-companion --marketplace omkarjadhav-10/chitragupta`, reload plugins, then enter `/cg-panel`. Run `/status` in that session to check its Claude Code version. For the browser view, use `/cg:dashboard companion`.
- The marketplace copy loads the stable runtime installed by setup. A development checkout uses its adjacent engine.
- To try it for one session, run `claude --plugin-dir <checkout>/companion`.
- To load it in sessions you cannot pass a flag to, name the same folder in `CLAUDE_CODE_PLUGIN_DIRS`.
- Nothing opens at startup. Every option defaults to off, and the companion never edits your Claude settings.

## Options (`/config`, under cg-companion)

| Option | Default | Effect |
|---|---|---|
| `auto_open` | off | Opens the Chitragupta pane when a session starts, without taking focus or selecting anything. |
| `prompt_band` | off | One line above the prompt: the selected task and its true next action, from the last cached read. |
| `privacy` | off | Hides titles and every text you, Jira or a tool wrote in the pane and the band; steps, IDs, states and counts stay. It does not redact your transcript. |
| `density`, `accent` | compact, suggestion | Spacing and the heading accent. The accent follows your Claude Code theme. |
| `mark` | `CG` | A custom mark (at most 12 plain characters) leads the pane's header; anything else falls back to `CG`. |

**More → Appearance** switches **Hide titles for this session** and Compact / Comfortable; **Reset spacing** resets
density only. The mark never replaces Claude Code's own logo.

## Disabling only the companion

Disable `cg-companion` in `/plugin`, or stop passing its `--plugin-dir`. Capture hooks, the scheduled tick, the
dashboard and the `/cg:` commands are not affected, and no records are removed.

## Safety boundaries

- **Two tools on its own server.** `companion_read` (read-only: the ten Companion projections, `graph_summary` and the
  paged `attention` list, allowlisted arguments) and `companion_open_workspace` (an action: a destination name plus
  validated IDs; never a URL, path, command or tool). Requests are capped at 8 KiB and replies at 64 KiB.
- **Pure drawing.** Drawing reads the session-local cache only; no read, focus move or browser launch happens there.
- **Bounded reads.** Reads run only while a Chitragupta pane is open, at most once every 15 s unless you act. Closing
  the last pane stops polling. Startup, reads, rendering and polling never open the browser or start a job.
- **Never:** submitting prompts or editing your prompt input; running commands; permission or tool-check hooks; model
  calls, processes, network access, file writes or settings writes from the mod itself.
- **Copy, not submit.** **Copy approved handoff** reads the prepared text again, checks that it is whole and still
  approved, and copies it or nothing. **Stop copying** ends it while it reads. It says *Prepared; not submitted*. You paste it into a separate ordinary turn
  yourself; nothing is recorded as copied. A handoff over about 256 KB is refused here; copy it in the browser.

## Tests

From the checkout, run:

```
claude plugin validate companion
claude plugin test companion
```

The kit tests the hooks and the trees they return on each surface. It cannot prove that a pane is actually painted
on screen, and it does not route a plugin's `$.ui.focus` to test hooks, so focus moves are asserted against the
coordinator directly (`tests/focus.test.ts`).

### Task search and details

In Tasks, filter the loaded page by ticket key, title or repository. Matching counts refer to that loaded page. Use Clear search to restore the list. Task details expands the rationale, criteria and blockers while Use task remains available. Escape retains its host keyboard behavior.

The portable renderer interaction check runs with `node --test companion/tests/task-search.test.mjs` from the checkout root. It covers search, clearing and detail toggles at 20, 28 and 40 columns.
