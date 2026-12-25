"""Which automatic Jira worklog time needs your own pull request: the setting, its safe reading, and the day a PR counts
for. Pure functions over the configuration: no file, no clock, no Jira or Git-host call.

`jira_worklog.attribution.pr_policy`
  authored_same_workday  (strict) time on a ticket In Development or Development Completed goes to Jira only when a PR
                         you opened for exactly that ticket was created on the same work day
  completed_only         only Development Completed time needs that PR (the rule before this setting existed)

effective(cfg), how the setting is read:
  set to one of the two  that value. Setup writes authored_same_workday when it creates a new profile
  no value, no marker    completed_only: an existing profile whose upgrade has not run yet (migrate.MIGRATIONS writes
                         that value and the marker together). It is never read as strict
  no value, the marker   the value was removed by hand after the upgrade: nothing says which rule you want, so automatic
                         time is blocked until you choose
  anything else          blocked, with the reason

The rule is applied by worklogattr.Resolver once per part of the day, after the part's ticket was chosen. It never picks
or changes a ticket."""
from . import common

STRICT, COMPLETED_ONLY = "authored_same_workday", "completed_only"
POLICIES = (STRICT, COMPLETED_ONLY)
KEY = "jira_worklog.attribution.pr_policy"
MIGRATION = "worklog-pr-policy"  # the marker in chitragupta_migrations
LABELS = {STRICT: "your own PR for the ticket, opened the same work day, for In Development and Development Completed",
          COMPLETED_ONLY: "your own PR for the ticket, opened the same work day, for Development Completed only"}
CHOOSE = "choose it with /cg:setup (`setup pr-policy %s|%s`) or on the settings page" % POLICIES


def _raw(cfg):
    a = ((cfg or {}).get("jira_worklog") or {})
    a = a.get("attribution") if isinstance(a, dict) else None
    return a.get("pr_policy") if isinstance(a, dict) else None


def effective(cfg):
    """{"value": one of POLICIES or None, "source": set | existing | removed | unknown, "why": None, or the reason automatic
    time is blocked}."""
    raw = _raw(cfg)
    if isinstance(raw, str) and raw in POLICIES:
        return {"value": raw, "source": "set", "why": None}
    if raw is None:
        if MIGRATION not in ((cfg or {}).get("chitragupta_migrations") or []):
            return {"value": COMPLETED_ONLY, "source": "existing", "why": None}
        return {"value": None, "source": "removed",
                "why": "the pull request rule (%s) was removed from the configuration: %s" % (KEY, CHOOSE)}
    return {"value": None, "source": "unknown",
            "why": "the pull request rule %s has an unknown value: %s" % (KEY, CHOOSE)}


def needs_pr(value, kind):
    """Whether time on a ticket that was in a status of `kind` (dev | completed) needs your PR. An unknown rule asks for
    it always."""
    return kind != "dev" or value != COMPLETED_ONLY


def estimates_held(cfg):
    """Whether the evening estimate (attribution switched off) may not become a Jira entry: always, unless the rule is
    completed_only. Your own `time:` lines and leave are no estimate."""
    return effective(cfg)["value"] != COMPLETED_ONLY


def describe(cfg):
    """One line for setup: the rule in effect, and where it comes from."""
    e = effective(cfg)
    if e["why"]:
        return "blocked: " + e["why"]
    return "%s (%s)%s" % (e["value"], LABELS[e["value"]],
                          "; not saved yet, the next upgrade step saves it" if e["source"] == "existing" else "")


def day_match(moment, day, cfg):
    """Whether `moment` lies on the work day `day`: "same", "other", or "unclear" when this machine's clock (which files
    the captured work under a day) and the profile's time zone put it on different work days and `day` is one of them."""
    from . import profile
    days = {common.workday(moment, cfg or {}), profile.day_of(moment, cfg or {})}
    return "other" if day not in days else "same" if len(days) == 1 else "unclear"


def day_edges(day, cfg):
    """The two instants where `day` begins and ends in the profile's own time zone (a 23 or 25 hour day included), or
    None when the profile follows this machine's: both clocks then agree by definition."""
    from . import profile
    tz = profile.tzinfo(cfg or {})
    return profile.day_bounds(day, cfg or {}, tz=tz) if tz is not None else None


def day_end(day, cfg):
    """The instant after which nothing can still happen on `day`, on this machine's clock and in the profile's zone."""
    from . import profile
    end, own = profile.day_bounds(day, cfg or {}, tz=None)[1], day_edges(day, cfg)
    return max(end, own[1]) if own else end
