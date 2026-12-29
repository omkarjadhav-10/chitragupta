"""From when your time on a ticket counts on a work day although its Jira status came later.

A ticket's status is taken at the time of the work. But you start on a ticket, branch and commit, and move it to In
Development hours later: the work before the move would stay out of Jira although the day shows that it was development.
For one work day this module says, per ticket, from when that time counts and what proves it. worklogattr.Resolver asks
it wherever a ticket of yours was in another status. Whether the ticket was yours then stays that module's question.

Pure functions over rows already read: no file, no clock, no Jira, Git-host or model call, so the evening message, every
preview and the reviewed draft of a day get the same answer from the same records.

A start (starts): {"since", "proofs", "open"}
  since    your first recorded work on the ticket that work day: a measured turn about it or on its branch, a commit, a
           Bruno run, or your own words naming it. A checkout alone, a comparison and a Jira comment are none. Never
           before the ticket was created.
  proofs   [(until, text)]: work from `since` to `until` was development, shown by
             a move   into a development status later the same work day, also of a ticket that had left it
             yours    a commit or PR of yours for it that work day, while it had not reached development (or a completed
                      status) yet. A ticket past development, in testing say, needs the move back: your commit alone
                      doesn't say that it was in development again
  open     nothing proves it yet but something still can: until when. None once the ticket's history was read past the
           end of the work day: the time stays out
"""
from . import worklogpolicy as P


def _hhmm(t):
    return t.astimezone().strftime("%H:%M")


def about(row, branch_ticket):
    """The tickets a measured row is work on: its branch's, the one it is about and the one you named. In a comparison
    you asked for only the branch's: the other ones were looked at."""
    keys = [branch_ticket(row)] if row.get("branch") else []
    if row.get("intent") != "reference":
        keys += [row.get("observed"), row.get("explicit")]
    return {k for k in keys if k}


def first_work(rows, controls, branch_ticket):
    """({KEY: your first recorded work on it}, {KEY: times of your commits for it}) of one work day."""
    first, commits = {}, {}

    def seen(into, key, at):
        if key not in into or at < into[key]:
            into[key] = at
    for r in rows:
        if r.get("kind") == "comment":  # known to some builds of the day only (the evening read brings them)
            continue
        for key in about(r, branch_ticket):
            seen(first, key, r["start"])
        if r.get("kind") == "commit" and r.get("observed"):
            commits.setdefault(r["observed"], []).append(r["end"])
    for c in controls:
        if c.get("kind") == "prompt" and c.get("ticket"):
            seen(first, c["ticket"], c["at"])
    return first, commits


def starts(day, cfg, rows, controls, branch_ticket, moves, prs):
    """{KEY: start} of the tickets worked on that day. rows, controls: JiraWorklog.intervals() and controls() of the
    whole work day, every folder. branch_ticket(row): the ticket of its branch, or None. moves(KEY): Evidence.moves.
    prs(KEY): your PRs for exactly that ticket (PRIndex.by_ticket), asked for only when they can decide."""
    first, commits = first_work(rows, controls, branch_ticket)
    end, out = P.day_end(day, cfg), {}
    for key, at in sorted(first.items()):
        m = moves(key)
        if not m:
            continue
        since = max(at, m["floor"])
        proofs = [(t, "it moved to %s at %s" % (name, _hhmm(t))) for t, name in m["into"]
                  if t > since and P.day_match(t, day, cfg) == "same"]
        until, waits = min(m["reached"] or end, end), None
        if since < until:  # not in development yet: your own commit or PR of the day shows the work as well
            shown = _yours(key, day, cfg, commits, prs, m["floor"], until)
            if shown:
                proofs.append((until, shown))
            elif not proofs and m["through"] < end:
                waits = until
        if proofs or waits:
            out[key] = {"since": since, "proofs": sorted(proofs), "open": waits}
    return out


def _yours(key, day, cfg, commits, prs, floor, until):
    """First commit or PR on this work day while the ticket existed and had yet to reach development."""
    def qualifies(at):
        return floor <= at < until and P.day_match(at, day, cfg) == "same"

    first = min((at for at in commits.get(key, ()) if qualifies(at)), default=None)
    if first:
        return "you committed to it at %s" % _hhmm(first)
    for created, row, repo in sorted(prs(key) or [], key=lambda f: f[0]):
        if qualifies(created):
            return "you opened PR #%s for it at %s (%s)" % (row.get("number"), _hhmm(created), repo)
    return None


def proof(start, t0, t1):
    """What shows that work from t0 to t1 on the ticket was development, or None."""
    if not start or t0 < start["since"]:
        return None
    return next((text for until, text in start["proofs"] if t1 <= until), None)


def waits(start, t0, t1):
    """Nothing shows it yet for work from t0 to t1, and the ticket's move that day still can."""
    return bool(start and start["open"] and start["since"] <= t0 and t1 <= start["open"])
