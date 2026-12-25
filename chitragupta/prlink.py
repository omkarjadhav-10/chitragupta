"""Which ticket one of your pull requests is for, and what its last observation still proves. Pure functions over
values the caller already read: no file, no host call, no clock of their own.

  resolve      source ref + title -> one ticket, or why none (ambiguous, unlinked, unknown). Every surface that ties a
               PR to a ticket asks it, so a PR with two keys is never credited to one of them on one page and to none
               on another. The target branch is never an input: it says where work goes, not whose ticket it is.
  of_item      the same answer for a PR stored in an activity ledger, older rows included.
  coverage     how the PR list of a ledger was last read: the attempt, the last good list and the last complete one,
               kept apart.
  standing     whether a stored PR was seen by the latest list (current) or is history (unseen, stale, failed,
               unobserved). A PR a read left out is never inferred closed.
  approval     whether a recorded approval was seen on the head the PR has now.
  revision     a digest of the facts that decide whether the PR counts for a ticket on a day. Fetch times, review,
               head and draft / merged state are not in it, so the same evidence read again gives the same revision.

Whose PR it is (provider, instance, account, repository) is a separate check: activity.pr_owned."""
import datetime as _dt
import hashlib
import json
import re

from . import common
from .redact import SECRET

V = 1            # the rules below; part of every revision and link basis
TITLE_MAX = 200  # what a ledger keeps of a title: keys are read from the whole title before this cut
CLOCK_SLACK_S = 300

UNIQUE, AMBIGUOUS, UNLINKED, UNKNOWN = "unique", "ambiguous", "unlinked", "unknown"

REASONS = {  # code -> the fixed sentence: no title, branch or account ever enters a decision
    "both": "The source branch and the title name the same ticket.",
    "source": "Only the source branch names a ticket.",
    "title": "Only the title names a ticket.",
    "source_many": "The source branch names more than one ticket.",
    "title_many": "The title names more than one ticket.",
    "disagree": "The source branch and the title name different tickets.",
    "no_key": "Neither the source branch nor the title names a ticket of your projects.",
    "excluded": "You unlinked this ticket from the PR's branch.",
    "no_prefix": "No ticket prefix is configured, so no ticket can be recognised.",
    "no_source": "The source branch isn't recorded, so the title alone can't be confirmed.",
    "title_cut": "Only part of the title is recorded, so it may name another ticket.",
}


def source_ref(ref):
    """A source branch as its bare name: refs/heads/x, refs/remotes/<remote>/x and origin/x are all x."""
    s = ref.strip() if isinstance(ref, str) else ""
    s = re.sub(r"^refs/(?:heads|remotes/[^/]+)/", "", s)
    return s[len("origin/"):] if s.startswith("origin/") else s


def _prefixes(prefixes):
    return {p.strip().upper() for p in prefixes or () if isinstance(p, str) and p.strip()}


def keys_in(text, prefixes):
    """Every distinct ticket key of a configured prefix in `text`, in any letter case (branch names are often lower
    case), in canonical form. Configured example keys and look-alike words are never tickets."""
    allowed = _prefixes(prefixes)
    out = set()
    for m in common._TICKET_ANY_I.finditer(text if isinstance(text, str) else ""):
        p = m.group(1).upper()
        key = "%s-%d" % (p, int(m.group(2)))
        if p in allowed and p not in common.TICKET_DENY and not common.is_placeholder(key):
            out.add(key)
    return out


def _decision(state, code, candidates, ticket=None):
    return {"state": state, "ticket": ticket, "candidates": sorted(candidates), "code": code, "reason": REASONS[code]}


def resolve(source, title, prefixes, exclude=(), title_complete=True, known=()):
    """The ticket of a PR from its source ref and its whole title.
    -> {"state": unique | ambiguous | unlinked | unknown, "ticket": key or None, "candidates": [sorted keys],
        "code", "reason"}

    unique      the source and the title together name exactly one ticket (`ticket` is set only here)
    ambiguous   they name two or more, in one of them or by disagreeing: nothing is chosen
    unlinked    they name none, or you unlinked the one they name
    unknown     the evidence is incomplete (no source ref, a cut title, no configured prefix)

    exclude         keys you unlinked from the branch. They can only take a link away: with two keys named, unlinking
                    one doesn't confirm the other.
    title_complete  False when `title` is only what was kept of a longer or masked one
    known           keys found earlier in the whole title"""
    if not _prefixes(prefixes):
        return _decision(UNKNOWN, "no_prefix", ())
    src = keys_in(source_ref(source), prefixes)
    ttl = keys_in(title, prefixes) | {k for x in known or () for k in keys_in(x, prefixes)}
    named = src | ttl
    if len(named) > 1:
        return _decision(AMBIGUOUS, "source_many" if len(src) > 1 else "title_many" if len(ttl) > 1 else "disagree", named)
    if not source_ref(source):
        return _decision(UNKNOWN, "no_source", named)
    if not title_complete:
        return _decision(UNKNOWN, "title_cut", named)
    if not named:
        return _decision(UNLINKED, "no_key", ())
    key = next(iter(named))
    if key in {common.ticket_key(x) for x in exclude or ()}:
        return _decision(UNLINKED, "excluded", named)
    return _decision(UNIQUE, "both" if src and ttl else "source" if src else "title", named, key)


def basis(prefixes):
    """What the candidates of a stored link were read under: a cut title can't be read again under other prefixes."""
    return _digest([V, sorted(_prefixes(prefixes)), sorted(common._PLACEHOLDERS)])


def stored_link(source, title, kept, prefixes):
    """The link a ledger row keeps: the decision over the whole title, whether the row holds that title whole
    (`kept` is what it stores), and the basis its candidates were read under."""
    raw = title if isinstance(title, str) else ""
    return dict(resolve(source, raw, prefixes), title_complete=kept == raw, basis=basis(prefixes))


def of_item(item, prefixes, exclude=()):
    """resolve() for a stored PR row, under the prefixes and unlinks of now. A row whose title was cut or masked is
    decided with the candidates read from the whole title, when they were read under the same prefixes; an older
    row that may be cut and has no such record is unknown, never guessed."""
    link = item.get("link") if isinstance(item.get("link"), dict) else {}
    title = item.get("title") if isinstance(item.get("title"), str) else ""
    known, whole = (), link.get("title_complete") is True
    if link and not whole:
        found = link.get("candidates")
        known = [k for k in (found if isinstance(found, list) else []) if isinstance(k, str)]
        whole = link.get("basis") == basis(prefixes)
    elif not link:
        whole = len(title) < TITLE_MAX and SECRET not in title
    return resolve(item.get("branch"), title, prefixes, exclude, title_complete=whole, known=known)


# --------------------------------------------------------------------------- what was observed, and when

def coverage(prs):
    """-> {"state": complete | partial | failed | unconfigured | unavailable, "attempted_at", "last_ok_at",
    "last_complete_at", "generation", "reason"} of a ledger's PR section. A failed attempt keeps the times and the
    generation of the last good list."""
    prs = prs if isinstance(prs, dict) else {}
    st = prs.get("status") or "unconfigured"
    return {"state": {"ok": "complete", "error": "failed"}.get(st, st), "attempted_at": prs.get("attempted_at") or "",
            "last_ok_at": prs.get("last_ok_at") or "", "last_complete_at": prs.get("last_complete_at") or "",
            "generation": prs.get("generation") or 0, "reason": prs.get("why") or ""}


STANDING = {
    "current": "seen by the latest PR read",
    "failed": "the latest PR read failed",
    "unobserved": "recorded before read times were kept, so verification is pending",
    "unseen": "the latest PR read didn't return it, so verification is pending",
    "stale": "it hasn't been read recently, so verification is pending",
}


def standing(item, prs, now, max_age_s, omitted_at=None):
    """How current a stored PR's state and review are. -> {"code", "current", "reason", "seen_at"}. `omitted_at`: a good
    list of the same repository, read at or after that sighting from another of its folders, that left this PR out."""
    prs = prs if isinstance(prs, dict) else {}
    seen = common.parse_ts(item.get("last_seen_at"))
    code = "current"
    if prs.get("status") not in ("ok", "partial"):
        code = "failed"
    elif seen is None:
        code = "unobserved"
    elif not item.get("observed_generation") or item["observed_generation"] != prs.get("generation") or \
            (omitted_at is not None and omitted_at >= seen):
        code = "unseen"
    elif not -CLOCK_SLACK_S <= (now - seen).total_seconds() <= max_age_s:
        code = "stale"
    return {"code": code, "current": code == "current", "reason": STANDING[code], "seen_at": item.get("last_seen_at") or ""}


def approved_head(old, state, review, head):
    """The head an approval was first seen on, "" when there is none. An approval that stays while the head moves keeps
    the head it was seen on: the host's list doesn't say which commit was reviewed."""
    if review != "approved" or state not in ("open", "draft"):
        return ""
    old = old if isinstance(old, dict) else {}
    if old.get("review") == "approved" and old.get("state") in ("open", "draft"):
        return old.get("approved_head") or old.get("head") or head
    return head


def approval(item):
    """(ok, why not) of a recorded approval: ok only when it was read from the host itself on the PR's present head."""
    if item.get("state") != "open" or item.get("draft") or item.get("review") != "approved":
        return False, ""
    if item.get("review_observed") is not True:
        return False, "its review comes from a cached read"
    if not item.get("head") or not item.get("approved_head"):
        return False, "its latest commit isn't known"
    if item["head"] != item["approved_head"]:
        return False, "the approval was first seen on an earlier commit"
    return True, ""


# --------------------------------------------------------------------------- revisions

def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def instant(ts):
    """A time as one UTC text, so the same moment written with another offset is the same fact."""
    t = common.parse_ts(ts)
    return t.astimezone(_dt.timezone.utc).isoformat(timespec="seconds") if t else ""


def revision(repo, item, link):
    """The revision of one PR's eligibility facts: the repository's identity, its number, the account it is attributed
    to, when it was opened, its source branch and the link decision. Opaque: it holds none of them in readable form."""
    repo = repo or {}
    return _digest([V, repo.get("provider") or "", repo.get("instance") or "", repo.get("id") or "",
                    str(item.get("number")), [str(x) for x in item.get("by") or []], instant(item.get("created_at")),
                    source_ref(item.get("branch")), link["state"], link["ticket"], link["candidates"]])


def revision_of(revisions):
    """One revision over several PRs, whatever order (or how many clones) they were read in."""
    return _digest([V, sorted(set(revisions))])
