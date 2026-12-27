# What a copied handoff contains, and when it is refused

**Prepare coding handoff** approves one saved plan version for one session. The copy you paste into Claude is exactly the
text that approval covers, or nothing. Copying never starts anything, records nothing and sends nothing.

## What the text holds

| Part | Content |
| --- | --- |
| Head | Ticket, attempt, plan digest, time of approval, SHA-256 of the approved text |
| Rules | Quoted lines are data; work only on the steps in scope; keep normal permissions; when to stop |
| 1. Intended result | Repository name and host identity, a code for the checkout, plan and baseline IDs, every criterion in its own words, the approach, the plan text |
| 2. Already done | For a continuation: finished steps with their evidence, what remains, what must be checked again, what is still owed |
| 3. Authorized steps | Every step of the approved version with its text, criteria, dependencies and why a supporting step is needed; components; database. For a saved part: the steps before and after it, named as outside this session |
| 4. Checks | Which steps deliver and check each criterion, the testing and verification sections, proposed tests |
| 5. Open questions | Assumptions, risks, open gaps by criterion with your decision about them, missing information |
| 6. Limits | When to stop, and what was left out or replaced |

Lines that start with `| ` are quoted: plan text, criteria and evidence. A line in there that looks like a rule, another ticket or the
end of the handoff stays a quoted line, whatever line break it uses.

A path inside the repository is written as `<repository>/…`. Other private local paths (a drive, a home folder, a network
share) become `[private path]`. The last section counts them and names where they were.

Read the exact text before you approve: **Review → Read the exact text this approval covers**. The approval is refused if the
text differs from the one the page showed.

## When there is no approval, or no copy

Nothing is shortened silently. The answer has a `code` and a sentence that says what to do.

| Code | Meaning | What helps |
| --- | --- | --- |
| `plan_blocked` | The plan check found an error, such as a step without text | Edit the steps, save, review |
| `review_required` | The plan check can't judge this version, failed or is missing | Review the plan; saving a version runs the check again |
| `missing_content` | A section, criterion, step or the saved progress of a continuation is empty | Fill it in where the message says |
| `sensitive_content` | Something looks like a secret or personal data. It can be ordinary wording, such as a value after `city =` | Change it where the message says |
| `too_large` | More than 1,000,000 bytes | Save a version with fewer steps for this session |
| `legacy_approval` | Approved by a version of Chitragupta that did not bind the text | Review and approve once more |
| `expired` | More than five minutes since the approval | Review and approve again |
| `plan_changed`, `baseline_changed`, `context_changed`, `profile_changed`, `packet_changed` | Something the approval covered is different now | Review again |
| `repository_unavailable` | The approved folder is not there | Resolve its location |
| `handoff_cancelled`, `handoff_rejected`, `handoff_started`, `handoff_dispatching`, `handoff_unknown`, `no_approval` | No open approval | Review, or record what happened to the last copy |

**After an update.** An approval saved by an earlier version is kept, unchanged and readable, but it can't be copied. Review the
plan and approve it once more. The same applies to a plan whose check fails today: work in progress stays as it is, and
the next approval or continuation asks for a corrected version.

**Finding a refused text.** The message names the step, criterion or section and shows its line with the value masked, never the value. A
step, a section, the plan text or a plan assumption is changed in the plan editor. A criterion or an assumption of the
requirements is changed under **Revise requirements**, and the plan then needs a version for the new requirements. Neither needs a
model call. New texts of this kind are already refused when you save them, so this concerns records of an earlier version.

`recovery` in the same answer names the way back: `review_plan`, `review_continuation` or `record_outcome`, with its label, task
view and section. While a handoff can't be copied, the task's next action is **Review handoff** or **Record handoff outcome**,
never **Copy approved handoff**. After you recorded a copy it is **Check last handoff**.

## Copying

Both clients, the dashboard page and the optional native pane, do the same on every press:

1. Read the handoff again from its first page. A text shown or read earlier is never used.
2. Check that every page belongs to the same task, revision, attempt, expiry, plan, baseline, profile and scope, and that
   each page starts where the last one ended.
3. Check the length and the SHA-256 of the whole text.
4. Ask for the first page once more. If the approval is still the same and has time left, write to the clipboard at once.

| What happens | What you see |
| --- | --- |
| The approval expired or changed | *Nothing was copied*, the reason, and the way to a new review |
| A page is missing, repeated, cut off or of another attempt | *Nothing was copied. Press Copy to read it again* |
| You press twice | One copy |
| You press **Stop copying**, open another task or close the page or pane | No copy. In the pane, the next opening says so |
| The profile or account changes | No copy, and the task is cleared from view |
| The browser refuses the clipboard | *Nothing was copied*, and **Copy now**. The second press checks the approval once more |
| The clipboard doesn't answer for ten seconds | You are asked to look at what it holds before you paste |
| Reading takes longer than 30 seconds | *Nothing was copied* |

The dashboard reads at most 40 pages, which holds the largest approved text. The native pane reads at most four (about 256 KB)
and otherwise refuses and offers the browser. What is on your clipboard already can't be taken back when an approval ends.

**Record as copied** is a separate button. A copy alone is not evidence that work started.

## For developers

- `chitragupta/handoffpacket.py` is pure: `represent` builds the text, `bind` gives an approval its `packet` (`v`, `digest`, `length`,
  `unit`, `quality`, `open_gaps`), `rebuild` makes it again and compares, `page` cuts a page.
- `companion.new_intent` binds, so a first approval and a continuation are covered alike. `companion.approved_text` is the
  one decision whether an approval still holds; `intent_problem` returns its reason, a string with a `code`.
- **One unit.** `length`, `offset` and `next` count Unicode code points (`length_unit: "code_points"`). Python's `len` counts them.
  JavaScript's `length` doesn't: use `codePoints` in the page's or the pane's module.
- **Pages are cut by bytes.** A page is the longest slice whose whole envelope, as sent, stays within 65,536 bytes. A character is
  never split. The envelope holds its `snapshot_id` from the start, so the final size is the measured one.
- `packet_digest` is the SHA-256 of the complete copy in UTF-8. The digest in the approval covers the text without the head, which
  the approval itself creates.
- A cursor belongs to the task, revision, scope, profile and text. `companion_read` with `operation: handoff` and `plan` is the
  preview (state `preview`); no client copies it.
- Raise `handoffpacket.VERSION` when the text's format changes. Approvals open at that moment then need a new review.
- Tests: `tests/test_a15_approved_handoff.py` (both clients in Node against the engine), `companion/tests/companion.test.ts`, and the page
  in a browser with `python scripts/ui/companion.py`.
