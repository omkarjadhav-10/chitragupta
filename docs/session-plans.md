# Plans for one session

A plan is useful when the next session can act on it: every step says what to do, every requirement has a step that
delivers it and one that checks it, and the work fits one sitting. Chitragupta checks this from the saved plan itself,
without a model. This page says what it checks, what stops an approval and how to repair a plan for free. The plan's life
around it is in [Companion](companion.md).

## What a plan must have

| Rule | When it is broken |
| --- | --- |
| Each step has words: at least one letter or digit | The plan is not saved; the message names the step |
| Each step has its own ID and depends only on earlier steps of the plan | Not saved |
| Each linked criterion is one of the confirmed requirements | Not saved |
| A step marked *supporting* has a reason, and a step linked to a criterion depends on it | Not saved |
| Each step is linked to a criterion, or marked *supporting* | Saved as a draft, but it can't be approved |

The same rules hold for a plan you write and for one Claude drafts. A refused save changes nothing: your earlier version
and your text stay. A task without any confirmed criterion can still have a plan. Its report then says that nothing tells
what the plan must deliver.

**A supporting step** is work no requirement asks for but a later step needs, such as moving a query into one place first.
Its reason is the text of its `supporting` field.

**A drafted plan** often leaves such a step without a link. Chitragupta then looks only at the draft itself. If the draft's own
criterion mapping names the step, the step gets that link. If a linked step depends on it, it is marked supporting, and the reason
says that it was *derived from the plan's dependencies*. Anything else stays unlinked, and the task names the step to
repair, so you don't have to pay for the plan again.

## What stops an approval and what doesn't

| | Meaning | Effect |
| --- | --- | --- |
| **Error** | Nobody could act on the plan as it is | It can't be approved until a new version repairs it |
| **Gap** | Something is left open, named by its criterion or step | It is shown. You decide |
| **Review required** | The version can't be judged, for example because it belongs to other requirements | It can't be approved |

A criterion without an implementation or a verification step is a gap. A coverage score never hides it, however high: the
report doesn't read scores. You can record why a plan leaves a criterion open (`accepted`, `deferred` to a later part, or done
`earlier`). The reason is shown beside the gap and the gap stays. Incomplete requirements are always labelled: such a plan can
cover only what is confirmed so far.

## Repair a plan without a model call

1. Open the plan and choose **Edit a new version**.
2. Go to the step the message names. Write what to do in it, link its criterion, mark it supporting with a reason, or remove
   it.
3. Save. The new version is checked again, and the earlier one stays as it was.

**Plans saved by an earlier Chitragupta** are never checked again on their own, never changed and stay readable, also when one of
their steps is blank or has no criterion. Such a plan can't be approved. Repair it as above.

## Large plans

A plan with at most 12 steps and 48 KiB of steps, sections and linked criteria is offered whole. A larger one gets a
suggestion: groups of steps that fit one session.

- Every step is in exactly one group, and no group comes before one it needs. The steps of one criterion stay together
  where they fit, and a check of several criteria comes with the last of them.
- A later group names the earlier steps it needs. It doesn't repeat them.
- The same plan always gives the same groups. Nothing is shortened to make a group fit.

**A group is only a suggestion.** Approving the full plan approves all of its steps. To hand over one group, save it as a version of its
own. That version names the full plan, the steps before and after it, and what each open criterion waits for. An improvement of it
keeps these. The full plan stays saved. For the next group, pause the task, save that group as the next version and prepare the continuation. No group
marks a requirement as done: completing the task still needs every criterion verified.

A plan that is too large for one handoff can't be approved as a whole. Save one of its groups instead.

## Asking Claude to improve a plan

Before the call, the task shows what is reserved and what is left today. The real price is known only after the call.
The packet holds the confirmed requirements first, then your decisions, the earlier plan and its open gaps, then recorded evidence. Only
recorded evidence and the earlier plan's prose are cut to fit, and every cut is counted. If the rest alone doesn't fit, nothing is sent
or reserved. A failed approach says where it was recorded, so one from another repository isn't taken as a rule here.

The result is a candidate next to your selected plan. It lists the steps, checks and tests it adds and removes, the risks it
introduces, and the gaps it closes, leaves or opens.

| Result | What happens |
| --- | --- |
| It changes nothing | It is kept, but it can't be selected as a candidate, and no evaluation follows |
| It closes none of the open gaps | You can still select it. Another paid improvement is not suggested |
| It removes a check or a test | It says so before you select it |
| It arrives after you cancelled, or after you selected another plan | It never replaces your selection |

After an unhelpful improvement, edit the plan yourself or clarify the requirement. You can always select an older version again.

**Money.** One accepted job has one reservation. A call that timed out keeps it as *unknown*, also when you cancelled the job
meanwhile, and so does an answer that names no price. A failed call that reported a price counts with that price.

## For developers: the report

`planquality.report(version, baseline, *, plans=None, select=None, max_bytes=262144)` is pure and never raises. `plans` are
the task's versions by ID. `select` is a group's ID or a list of steps. `usable(report)` tells whether an approval may go on.

| Field | Content |
| --- | --- |
| `v`, `plan`, `baseline`, `parent` | Format (1) and the IDs judged |
| `state` | `ready`, `gaps`, `blocked` or `review_required` |
| `errors`, `gaps` | `code`, `step`, `criterion`, `text`, `repair`; a criterion gap adds `disposition` and `reason` |
| `criteria` | `id`, `text`, `status`, `implementation`, `verification` (step IDs), `disposition`, `reason` |
| `supporting` | `step`, `reason`, `leads_to` |
| `assumptions` | `text` and `source`: `plan`, `requirements`, `missing information` or `derived` |
| `omitted` | `what`, `count`, `reason` |
| `requirements` | `completeness`, `label`, `confirmed`, `excluded`, `missing` |
| `part`, `parts` | `id`, `number`, `of`, `whole`, `steps`, `references`, `criteria`, `checks`, `files`, `bytes` |
| `deferred` | Steps not in `part`, then those a saved group leaves in its full plan |
| `split` | For a saved group: `of`, `before`, `remaining`, `needs`; otherwise null |
| `limits` | `bytes`, `max_bytes`, `unit`, `steps`, `part_steps`, `part_bytes`, `one_session` |
| `digest` | SHA-256 of all of the above |

| Kind | Codes |
| --- | --- |
| Errors | `no_steps`, `blank_step`, `duplicate_step`, `unknown_dependency`, `later_dependency`, `dependency_cycle`, `unknown_criterion`, `unlinked_step`, `supporting_no_reason`, `supporting_no_path`, `too_large` |
| Review required | `unreadable_plan`, `unreadable_requirements`, `newer_format`, `other_requirements`, `missing_source`, `unknown_selection` |
| Gaps | `not_covered`, `no_implementation`, `no_verification`, `no_criteria`, `partial_requirements`, `requirements_unavailable`, `excluded_only`, `unstated_section`, `unrecorded_file`, `unaccounted_step`, `more_than_one_session` |

`part_body(version, baseline, select)` returns the body of a new version for one group; the developer reviews and saves it.
`changes(old, new, old_baseline, new_baseline=None)` compares two versions. `companionjobs.improve_advice(record)` tells whether
another paid improvement may be suggested, and `modelbudget.estimate(cfg, purpose)` what it would reserve. None of them writes.

A saved plan has these optional fields. A plan without them keeps the ID it always had.

| Field | Content |
| --- | --- |
| `steps[].supporting` | Why the plan needs a step without a criterion |
| `dispositions` | `{criterion: {"state": "deferred", "earlier" or "accepted", "reason"}}` |
| `part` | `{"of": plan ID, "before": [...], "remaining": [...], "needs": {step: [earlier steps]}}` |
| `details.derived`, `details.context` | Of a drafted plan: what was derived; the packet's size and what was left out |
