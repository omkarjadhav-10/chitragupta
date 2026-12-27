# Your first task

Chitragupta works on one machine with nothing connected. This page is the shortest way from an installed plugin to a task you
can go on with, and what to do when a part is missing.

## Where to look

Open **Setup** in the dashboard (*More → Setup*, or <kbd>g</kbd> <kbd>u</kbd>). It answers one question: what can you do now?

| Part of the page | What it says |
|---|---|
| The panel at the top | **One next step**, why, and one button: go on with your saved task, record a first session, or one repair |
| **On this machine** | Whether reading saved work and recording your sessions work, each on its own, and what the next background run brings |
| **Needs a repair** | Other local parts that don't work, what that means, and the shortest repair. Left out when there are none |
| **Optional connections** (closed) | Repositories, your commits, Jira, plans written by a model, adding worklogs to Jira, and the pane in Claude Code |
| **Installation details** (closed) | Setup, background runs, the installed copy and the pull request rule in effect. The rule is only shown here |
| **All checks on this machine** (closed) | The checks of `/cg:doctor`. They start git, Claude Code and the scheduler, so they run only when you open them |

The rest comes from saved files. Opening the page starts no program and asks no service.

`/cg:doctor` ends with the same reasons, because both use the same code. On the command line:

```
py -3 "$env:USERPROFILE\.chitragupta\runtime\run.py" setup ready            what you can do now
py -3 "$env:USERPROFILE\.chitragupta\runtime\run.py" setup ready --json     the same as data
py -3 "$env:USERPROFILE\.chitragupta\runtime\run.py" setup ready --export   the text for a bug report
```

## Without any optional part

1. Run `/cg:setup` once. Repositories, Jira, Slack and a database are all optional.
2. Open a terminal in a repository you work on, start `claude` and work as usual.
3. After the next background run, normally within five minutes, the session is in your notes. If you named a ticket such as
   `ABC-1001`, or your branch does, the ticket appears too.
4. Setup then offers **Continue ABC-1001**. It opens the ticket's *Plan & verify* page.

Until then nothing is made up: an empty profile shows the three steps above and no ticket.

## The words for a state

| Word | Meaning |
|---|---|
| **Available** | It works, or it worked when it was last used |
| **Not known yet** | It is switched on, and nothing recorded shows whether it works. Being signed in to Jira is no proof that Jira answers |
| **Off** | Switched off or never set up. Nothing is broken |
| **Needs a repair** / **Not working** | Something recorded says that it doesn't work. The first is said of local parts, the second of optional ones |

## When something is missing

| What you see | What still works | Repair |
|---|---|---|
| Jira can't be reached | The saved ticket, with the time it was read. Local work, plans and notes | Wait for the next try, or **Open Connections** |
| Nothing is recorded although you use Claude Code | Everything saved so far | `/plugin`, enable **cg**, start a new session |
| The installed copy is older, or has other files than the plugin | Recording and reading | `/cg:setup` from the plugin you want to use |
| Background runs stopped | Recording. New sessions become notes when a run works again | `/cg:setup`; if runs start and fail, `/cg:doctor` |
| You chose no scheduled task | Recording | `setup apply --home <folder> --task`, or say yes in `/cg:setup` |
| Setup was stopped before it ended | Your records and earlier choices | `/cg:setup` again |
| Recording is paused | Reading | `/cg:pause resume` |
| The pane in Claude Code doesn't load | The same tasks are on the **Companion** page | None needed |
| No ceiling for model calls | You write and review the plan yourself | Settings, *Models & budget*, only if you want it |

After you change your Jira account, tickets read for the old account are gone from the next answer on.

Running setup again keeps your settings, reviewed plans, approvals and receipts, and there is never more than one scheduled
task. If you declined the task, it stays declined until you ask for it.

## A bug report without private data

**Copy diagnostics** on Setup and Health, and `setup ready --export`, give a short text with version numbers, a build id,
known reason codes and UTC times. There is no name, address, ticket, path, error text or setting in it. For example:

```
chitragupta-diagnostic 1
made 2026-11-04T09:00:00Z
package 0.6.0
installed 0.6.0 build 0123456789abcdef
python 3.13 system windows
capture available capture_ok 2026-11-04T08:51:00Z
jira blocked jira_failing 2026-11-03T07:00:00Z
task jira
next task
pr_rule completed_only
```

*Copy this page as text* inside Health's details is another button. That text holds names, paths and error messages, so read it
before you pass it on.
