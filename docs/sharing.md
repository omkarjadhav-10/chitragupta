# Sharing a ticket with your team

`/cg:share <KEY>` turns the sections of a ticket you pick into a redacted bundle your team can read: a Markdown `README.md` and the ticket page as one `ticket.html`. You always see a preview first (what each section loses, what is never included), and nothing is written until you say yes. Sharing never posts to Slack.

## Quick start

1. Open **More → Team notes** (or press **g**, then **m**). Enter your display name and choose an existing synced folder or a dedicated private Git repository. Use the same destination as your teammates. For Git, paste the clone URL without credentials and check the branch. **Save and sync** loads existing notes without publishing anything.
2. Open a ticket and choose **Actions → Share**. Choose **Bug fix and PR** or **Database investigation**, adjust the sections, and check **Preview**. Confirm **Share** after reviewing the removals and README.
3. In **Team notes**, search for a ticket key, author, error, or question such as `Why are webhook notifications arriving twice?`. Use **Shared by me** or choose a destination to narrow the results. Open a match to check its source.
4. Open **Settings → Team sharing** to edit destinations, change the default level, enable debugging hints or set a budget for Claude. Local search works without a model.

![Team notes search with synthetic tickets](images/dashboard-team-notes.png)

A folder must already exist. Your sync client handles delivery between machines. For Git, use a private notes repository where the team can read the chosen branch and publishers can push. The dashboard never changes permissions. If the clone is offline or divergent, the last available notes remain readable. Check your Git access and branch, then use **Sync now**. Use a new destination name when changing a repository or branch.

## Set up a target

Add one or more targets to `share.targets` in `<home>\.worklog\config.json`:

```json
"share": {
  "author": "your name as the team should see it",
  "default_level": "team",
  "targets": [
    {"name": "team-folder", "kind": "folder", "path": "D:/Synced/Team/notes"},
    {"name": "team-repo", "kind": "git", "url": "https://example.test/team/notes.git", "branch": "main"}
  ]
}
```

| Key | Meaning |
|---|---|
| `share.targets[].kind` | `folder`: an existing folder (for example one your team syncs); bundles go under `<path>/shares/` only. `git`: a team Git repo; Chitragupta clones it to `<home>/share/<name>` on first use. |
| `share.targets[].name` | Letters, digits, `-` and `_`. The first target is the default; `--target NAME` picks another. |
| `share.targets[].branch` | Git targets: the branch to commit to (default `main`). |
| `share.targets[].default_level` | Optional: this target's level. |
| `share.default_level` | `team` (default) or `public`. |
| `share.auto_sync` | Refresh one due Git destination per background run, at most once per destination every 15 minutes. The first-run Git form offers this by default. Existing configurations remain manual until enabled. |
| `share.debug_hints` | Enable recent shared diagnostic matches in Claude Code and Today. Off by default. |
| `share.call_usd` | Amount to reserve against the daily model budget for each confirmed dashboard answer. Zero disables paid answers. Actual cost depends on usage. |
| `share.author` | Shown as "by" on your bundles, and how Team notes recognises yours. |
| `share.denylist` | The deny-list file the scan uses (default `<home>/.worklog/denylist.txt`). One name or `re:<regex>` per line; a line starting `internal:` is a name your team may see but the public may not. |

## Levels

| | team (default) | public |
|---|---|---|
| Secrets, patient data | removed | removed |
| QA values and rows (QA trace, worked example, query result samples, request setup, headers and bodies) | removed | removed |
| Local file paths, the local file list | removed | removed |
| Your "My notes" | removed | removed |
| SQL text, hosts, internal service names, branch names, PR links | kept | removed (`internal:` names become `<internal>`) |
| Needs a deny-list | no | yes |

Never included at any level: raw captures, `.env` files, the local file list, Jira fields and "My notes".

## The scan

Before anything is written, the README and the ticket data inside `ticket.html` are scanned with the deny-list and the secret rules. Any hit blocks the share: nothing is written, and the preview lists each hit (section, line, rule). Leave that section out, or change the text in the ticket's notes, and try again. At the `team` level, `internal:` names are allowed.

## Where bundles go

`shares/<KEY>/<YYYYMMDD-HHMM>-<level>/README.md` and `ticket.html`. For a git target, Chitragupta then commits only those files, brings in the team's new commits with a plain merge (never a rebase), and pushes; it never force-pushes and never rewrites history. A push that fails leaves the commit in the clone, and the next share pushes it.

## Team notes

`/cg:share --notes` (and `cli share --notes`) lists every bundle in your targets, yours and your teammates', newest first. It only reads: a git target is read as its clone is now.

### Search and ask

Local search reads the first MiB of each shared Markdown note and ranks passages by exact phrases, words and related developer terms. For example, a search for duplicate webhooks can find a callback investigation mentioning idempotency. The dashboard shows up to 50 matches. Open the note to read the full text.

For a model-assisted answer, set a positive **Ask Claude reservation** in Team sharing. Search first, then choose **Ask Claude** and check the exact question and up to four redacted source excerpts. **Send to Claude** starts one tool-free call with your configured Claude Code installation. If the sources or reservation change, search again before sending. Each displayed claim links back to a source. Verify the advice against the current code. From an existing Claude Code session, use `/cg:share --search "duplicate webhooks"` or MCP search with `type=team` to retrieve excerpts without a separate model call.

### Debugging and review

With debugging hints enabled, the background run or a manual refresh builds a local cache of hashed diagnostic terms and note references for the newest 200 bundles. The failure hook reads only the local cache for team matches. It can mention up to two matching team ticket keys in Claude Code. **Today → Similar bugs** reopens the source for its recorded cause and fix. Shared notes can be incomplete or outdated. Treat them as evidence and verify the fix.

**My progress** and **PBC review** use local publication receipts from successful folder writes and confirmed Git pushes. Revisions count once per ticket per review period, within your profile scope. Earlier shares and failed pushes have no receipts. A share does not prove someone used it. Choose **Add outcome** to record feedback or a measured result as self-reported collaboration.

## Commands

```
cli share ABC-1001                                   # preview: nothing written
cli share ABC-1001 --sections summary,findings.root_cause,branches --yes
cli share ABC-1001 --level public --target team-folder --yes
cli share --notes [--target NAME] [--json]
cli share --sync [--target NAME]
cli share --search "duplicate webhooks" [--target NAME] [--json]
cli ticket ABC-1001 --export --mode team              # the team-level page as one HTML file, kept locally
```
