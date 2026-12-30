# What a completion says

A finished task should not claim more than was checked. When you close a task in the [Companion](companion.md), Chitragupta looks at
what is recorded and says which of two things is true: the whole ticket is verified, or the part you know is. This page
explains both, what counts as proof, and what happens when something comes in later. Closing a task never posts a worklog and never
changes Jira.

## Two ways to close a task

| | Completed | Known work closed |
| --- | --- | --- |
| It says | Everything the ticket asks is verified | Everything you know of is verified, and the rest is named |
| Requirements | Confirmed as *complete*, and their wording in Jira hasn't changed since | *Partial* or *unavailable* |
| Criteria | At least one, and each has proof that applies now | The same |
| Listed checks | Every mandatory one is settled | The same |
| Pull requests and UAT | No open pull request, no open UAT reminder, and a merged pull request or your reason why none is needed | The same |
| You write | Your decision | Your decision, and why the rest stays unconfirmed |

Example: the ticket's text was cut, so the requirements are partial. You proved the one criterion you know and settled your check. The
task can't be completed as verified. You can close the known work, and the task then shows *Known work closed · 1 known criterion
verified · full scope unconfirmed*.

- A task closed for its known work doesn't count as completed: a ticket with work in several repositories says so.
- Requirements are *unavailable* when no acceptance criteria could be read from the ticket. If you wrote your own criteria, you can close
  the known work. Without any criterion nothing can be closed: nothing says what the task had to do.
- To complete a task whose requirements are partial, confirm the full list first: pause the task, revise the requirements under **Plan**, save
  the plan again for them and prepare the continuation. The proof then has to be recorded again, because it was made for the
  earlier requirements.

## What counts as proof

A test run, a CI run or your own acceptance observation. It proves a criterion only while it matches the recorded state of the code:
repository, folder, commit, clean working tree, configuration and environment. Record that state first, and again when it changes.

Your own observation keeps who made it, when, how, on which commit and what it doesn't cover. All of that stays visible, and a
closure that rests on it says so.

These never prove anything on their own: a coverage score, a statement by Claude, a finished implementation step, a commit, a merged pull
request, a Jira status, or the text of your decision.

Proof stops counting when

- the commit or another part of the recorded state changes,
- the requirements change,
- the run it was copied from no longer says *passed*,
- the same command or CI check fails in a later run on the same commit,
- another result on the same state failed. A passing result doesn't outweigh a failing one: fix it, record the new state and check
  again.

A passing rerun in another checkout or on another commit cannot clear a failure on the commit being checked. The task then says for each criterion what had proved it and why it needs another look. Earlier results stay on record.

## Listed checks

When you ask for verification you list what is still to be checked. Each check is mandatory unless you list it as optional.

| | Mandatory | Optional |
| --- | --- | --- |
| Settled by | A result: a test or CI run, or your acceptance observation | A result, or your reason why it isn't needed |
| While it is open | The task can't be closed | The task can be closed; the closure names it |
| When its result failed | The task can't be closed | The same. A reason doesn't cover a failing result |

- One result can prove a criterion and settle a check at once.
- A settled check holds for the requirements, the plan and the state of the code it was settled for. When one of them changes, the
  check is out of date and says why.
- A check stays listed until the task is closed, also when you ask for verification again. A mandatory check never becomes optional.
- List a check as optional if you may not need it.

## What stays unconfirmed

A closure keeps a list of what it doesn't say, for example: what else the ticket asks, steps that stay in the full plan when you worked on
one [part of it](session-plans.md), criteria the plan leaves open, optional checks, and that proof is your own observation. A part of a plan
or a criterion you deferred doesn't make the ticket smaller.

## After you closed a task

A closed task stays closed until you reopen it. When you open it, it reads the saved records again and shows what has come in since:

| Shown | As |
| --- | --- |
| A failing result you recorded; a run that no longer says passed; a later failure of the command that proved it; changed wording in Jira when the task was completed as verified | *A later result contradicts it* |
| Another failing run on this ticket, an open pull request, a UAT reminder | *Something came in since*. A backport or the next branch is no contradiction |

It offers to reopen the task with that reason. Nothing reopens by itself, and the background run doesn't touch closed tasks.

**What it can't see:** a run that wasn't recorded on this ticket, one that has left the ticket's record (it keeps the 50 newest test runs), CI
of a pull request that is no longer read, and what somebody tells you. A change that was reverted in the target branch shows in the
[branch check](branch-tracking.md), not here. If you learn something elsewhere, record it on the task or reopen it.

## Reopen a task

Say why. The task goes back to verification, to pull request review, or to development (paused). Your earlier decision stays exactly as it was.
Before you can close the task again, look at the reason and choose **Recheck saved evidence** once.

## Tasks completed by an earlier version

Until this version a task could be completed with partial requirements and open checks. Those completions stay as they were saved. They show
as *Completed under the earlier rule*, with what was not confirmed then. To claim more, reopen the task and check it again.

If you go back to an earlier Chitragupta, it shows every closed task as *Completed*, also one closed for its known work. It
keeps the extra information without showing it.

## For developers: the decision

`verificationstatus.decide(rec, ledger, sources)` is pure and never raises. Read it at `companion.resume(wid)["closure"]`; `companion.complete`
asks it again inside the writer lock. `readable(decision)` tells whether you may use it. `trim(decision)` is the copy for a bounded answer: at
most 32 KB (`SIZE`), open entries first, long texts and ID lists shortened. Its `more` says how many entries each list lost: `criteria`, `checks`,
`blockers`, `limits`, `gaps`, `left_out`, `closed_limits`, `contradicted`.

| Field | Content |
| --- | --- |
| `v`, `baseline`, `revision`, `digest` | Format (1), what was judged, SHA-256 of all the rest |
| `label` | One line that never claims more than is known |
| `allowed` | `{"verified", "known_work"}`. Follows from `blockers` alone |
| `needs` | The input fields each closure asks for: `decision`, `rationale`, `pr_not_required` |
| `scope` | `state` (now), `confirmed` (as saved), `label`, `gaps`, `left_out` (`code`, `what`, `ids`, `reason`) |
| `counts` | `applicable`, `verified`, `excluded`, `failing`, `stale`, `partial`, `unverified`, `checks`, `open_checks` |
| `criteria` | `id`, `state` (`verified`, `failing`, `partial`, `stale`, `unverified`, `excluded`), `reason`, `evidence`, `proof`, `was` |
| `checks` | `id`, `text`, `optional`, `state` (`open`, `verified`, `not_needed`, `stale`, `failing`), `by`, `at`, `reason`, `evidence`, `proof`, `was` |
| `proof`, `was` | `evidence`, `kind`, `basis`, `actor`, `at`, `revision`, `method`, `limits`. `was`: what proved a stale entry |
| `blockers` | `code`, `ref`, `detail`, `text`, `repair`, `stops` |
| `limits` | `code`, `text`, `repair`, `refs` |
| `pr` | `state`, `merged`, `open`, `other`, `reason_needed` |
| `reopened` | `at`, `to`, `reason`, `closed_as`, `reviewed`, or null |
| `closed` | `as` (`verified`, `known_work`, `earlier_rule`), `at`, `label`, `decision`, `rationale`, `scope`, `counts`, `pr`, `limits`, `contradicted` (`code`, `ref`, `text`, `contradicts`), `reopen` (`target`, `explanation`), or null |

| Kind | Codes |
| --- | --- |
| Stops both closures | `unreadable`, `archived`, `closed`, `wrong_stage`, `review_again`, `criterion_failing`, `check_failing`, `no_criteria`, `context_unknown`, `criterion_stale`, `criterion_partial`, `criterion_unverified`, `check_stale`, `check_open`, `pr_open`, `uat_open` |
| Stops only *verified* | `requirements_changed`, `scope_partial`, `scope_unavailable` |
| Stops only *known work* | `scope_complete` |
| Limits | `scope_partial`, `scope_unavailable`, `requirements_changed`, `requirements_unclear`, `requirements_unread`, `plan_part`, `self_reported`, `optional_open`, `not_needed`, `run_failed`, `no_pull_request`, `moved_on`, `later_results`, `earlier_rule`, `earlier_checks`, `earlier_unknown` |
| Refused input | `decision_missing`, `closure_unknown`, `rationale_missing`, `rationale_unexpected`, `pr_reason_missing`, `closure_changed`, `check_unknown`, `check_not_proof`, `check_mandatory`, `check_failing`, `check_reason_missing`, `check_closed`, `mapping_mixed`, `checks_missing`, `check_blank`, `check_repeated`, `checks_too_many`, `implementation_unproven`, `explanation_missing`, `target_unknown`, `not_closed` |

The sentences are in `BLOCKERS`, `LIMITS` and `REFUSALS`. The actions and the saved fields are in [the change note](changes/A17.md).
