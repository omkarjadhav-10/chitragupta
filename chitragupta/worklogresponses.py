"""Decode Jira worklogs and receipts. Only a proven complete read can establish absence."""
import re

from . import common, mcpjobs


TIME_SPENT = re.compile(r"^(?:(\d{1,2})h)?\s*(?:(\d{1,3})m)?$")
JIRA_SPENT = re.compile(r"(?:(\d{1,3})w)?\s*(?:(\d{1,2})d)?\s*(?:(\d{1,2})h)?\s*(?:(\d{1,3})m)?")
DAY_H, WEEK_D = 8, 5  # Jira's own default time tracking: "1d" is 8 hours, "1w" 5 days


def parse_minutes(s):
    """Jira time-spent text ("1h 30m", "2h", "45m") -> minutes, else None."""
    m = TIME_SPENT.match(str(s or "").strip())
    if not m or not (m.group(1) or m.group(2)):
        return None
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0)


def _length_agrees(row, key, seconds):
    """Does Jira's text in row[key] say `seconds`? Jira writes 8 hours as "1d" and 5 such days as "1w", but a site can
    set other lengths: a text with days or weeks counts only beside Jira's own seconds, and only when they agree."""
    minutes = parse_minutes(row[key])
    if minutes is not None:
        return minutes * 60 == seconds
    m = JIRA_SPENT.fullmatch(str(row[key] or "").strip())
    if not m or not any(m.groups()) or not any(k in row for k in ("time_spent_seconds", "timeSpentSeconds")):
        return False
    w, d, h, mins = (int(x or 0) for x in m.groups())
    return (((w * WEEK_D + d) * DAY_H + h) * 60 + mins) * 60 == seconds


def _receipt_id(value):
    if type(value) not in (int, str) or not re.fullmatch(r"[0-9]{1,32}", str(value)):
        return ""
    return str(int(value)) if int(value) > 0 else ""


# What one jira_get_worklog answer proves about an issue's worklogs. Only COMPLETE can establish that an entry is
# not in Jira yet; PARTIAL and UNREADABLE both hold the entry, because absence is never inferred from a page that
# is not provably whole.
COMPLETE, PARTIAL, UNREADABLE = "complete", "partial", "unreadable"
MAX_REASON = 160  # a held entry's reason is a short fixed phrase: nothing from the answer is ever repeated
# The installed jira_get_worklog contract takes issue_key and nothing else (no offset, limit or cursor), so a page
# that is not provably whole cannot be followed up: there is no second call to make, and none is invented.
PAGEABLE = False
_ZONED_START = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?[+-]\d{2}:[0-5]\d")
_ERROR_KEYS = ("error", "errors", "errormessage", "errormessages", "iserror", "failure", "fault", "exception")
_NEXT_KEYS = ("nextpage", "nextpagetoken", "nextcursor", "nexturl", "next", "cursor", "continuationtoken",
              "continuation", "pagetoken", "hasmore", "hasnext", "hasnextpage")
_LAST_KEYS = ("islast", "last")
_CUT_KEYS = ("truncated", "istruncated", "partial", "incomplete")  # mcp-atlassian marks a cut-short list itself
_OK_KEYS = ("success", "ok")


def _norm_key(k):
    return re.sub(r"[^a-z]", "", str(k).lower())


def _count(val):
    """A real whole number (never a bool, never a digit string), else None."""
    return val if isinstance(val, int) and not isinstance(val, bool) else None


def _row(w, pol):
    """Decode a row for evening facts or preflight. Only preflight requires strict validation."""
    secs = w.get("time_spent_seconds", w.get("timeSpentSeconds"))
    if _count(secs) is None:
        m = parse_minutes(w.get("time_spent") or w.get("timeSpent"))
        secs = m * 60 if m is not None else None
    author = w.get("author") if isinstance(w.get("author"), dict) else None
    return {"id": str(w.get("id") or ""), "started": common.parse_ts(w.get("started")), "seconds": secs,
            "mine": pol.person_mine(author) if author else None}


def _row_problem(w, row):
    """Validate each supplied duration, including aliases the lenient decoder did not select."""
    for key in ("time_spent_seconds", "timeSpentSeconds"):
        if key in w and (_count(w[key]) is None or w[key] != row["seconds"]):
            return "a worklog has invalid or conflicting seconds"
    for key in ("time_spent", "timeSpent"):
        if key in w and not _length_agrees(w, key, row["seconds"]):
            return "a worklog has invalid or conflicting durations"
    if row["seconds"] is None:
        return "a worklog has no time that can be read"
    if row["seconds"] <= 0:
        return "a worklog's time is not a positive length"
    st = w.get("started")
    if not isinstance(st, str) or not st.strip():
        return "a worklog has no start time"
    if row["started"] is None:
        return "a worklog's start time could not be read"
    if not _ZONED_START.fullmatch(common.iso_text(st)):
        return "a worklog's start time has no time zone"
    return None


def parse_existing(val, cfg=None):
    """jira_get_worklog's answer -> [{"id", "started" (aware datetime), "seconds", "mine"}]; mine: True / False /
    None (no author to compare with your confirmed Jira accounts). Lenient by design: it decodes the rows it is
    handed and says nothing about whether they are all of them. Whether a read may authorize a post is
    read_outcome()'s decision, never this one's."""
    from . import profile
    pol = profile.Policy(cfg if cfg is not None else common.load_config())
    val = mcpjobs.unwrap(val)
    rows = val.get("worklogs") if isinstance(val, dict) else val
    return [_row(w, pol) for w in (rows if isinstance(rows, list) else []) if isinstance(w, dict)]


def _wrong_issue(val, expected):
    return expected is not None and any(common.ticket_key(val[k]) != expected
                                        for k in ("issue_key", "issueKey", "key") if k in val)


def _rows_outcome(raw_rows, pol, expected):
    """A worklog list -> (the rows that can be compared, the first problem with the list as a whole or None)."""
    rows, problem, seen = [], None, set()
    for w in raw_rows:
        if not isinstance(w, dict):
            problem = problem or "a worklog is not a record"
            continue
        if _wrong_issue(w, expected):
            problem = problem or "a worklog names another issue"
            continue
        wid = w.get("id")
        # Jira IDs may be integers or decimal strings. Never render arbitrary response fields as IDs.
        if wid not in (None, "") and not _receipt_id(wid):
            problem = problem or "a worklog has an invalid id"
            continue
        row = _row(w, pol)
        row["id"] = _receipt_id(wid)
        bad = _row_problem(w, row)
        if bad:
            problem = problem or bad
            continue
        if row["id"]:
            if row["id"] in seen:
                problem = problem or "the answer repeats a worklog id"
            seen.add(row["id"])
        rows.append(row)
    return rows, problem


def _envelope(val, n_rows):
    """The page information on a jira_get_worklog envelope -> (coverage, reason). `n_rows` counts the rows the
    answer carried, before any was dropped: completeness is proved by the envelope and never counted from the rows
    that happened to parse. The request names no offset, so a missing `startAt` is the first page and nothing else."""
    counts = {}
    for name, aliases in (("startAt", ("startAt", "start_at", "startIndex")),
                          ("total", ("total",)), ("maxResults", ("maxResults", "max_results"))):
        for key in aliases:
            if key not in val:
                continue
            v = _count(val[key])
            if v is None or v < 0 or counts.get(name, v) != v:
                return UNREADABLE, "the answer has an invalid or conflicting %s" % name
            counts[name] = v
    start, total, limit = counts.get("startAt", 0), counts.get("total"), counts.get("maxResults")
    if limit is not None and n_rows > limit:
        return UNREADABLE, "the answer exceeds its page capacity"
    last = None
    for k, v in val.items():
        nk = _norm_key(k)
        if nk in _CUT_KEYS and v:
            return PARTIAL, "the answer says the issue's worklogs were cut short"
        if nk in _LAST_KEYS and v is not None:
            if not isinstance(v, bool):
                return UNREADABLE, "the answer does not say plainly whether it is the last page"
            last = v if last is None else (last and v)
        elif nk in _NEXT_KEYS and v:
            return PARTIAL, "the answer points at a further page"
    links = val.get("_links") if isinstance(val.get("_links"), dict) else {}
    if any(_norm_key(k) in _NEXT_KEYS and v for k, v in links.items()):
        return PARTIAL, "the answer points at a further page"
    if start > 0:
        return PARTIAL, "the answer starts after the issue's first worklog"
    if total is not None and total < n_rows:
        return UNREADABLE, "the answer carries more worklogs than its own total"
    if last is False:
        return PARTIAL, "the answer says it is not the last page"
    if total is not None and total > n_rows:
        return PARTIAL, "the issue has more worklogs than the answer carries"
    if n_rows == limit and total is None and last is not True:
        return PARTIAL, "the answer filled its page limit"
    return COMPLETE, ""


def read_outcome(raw, cfg=None, pol=None, *, expected=None):
    """One jira_get_worklog answer -> {"coverage": complete | partial | unreadable, "rows", "reason"}.

    complete    the issue's whole list came back and every row can be compared (a valid empty list too): only this
                can establish that an entry is not in Jira yet.
    partial     a readable list that is, or may be, not all of it: an offset, a larger total, a filled page limit,
                a continuation, a flag saying it is not the last page, or a row that cannot be compared.
    unreadable  not a worklog list at all: text, an error envelope (even one that also carries a list), a missing
                or mistyped list, or counts that contradict each other.
    `rows` holds the rows that can be compared whatever the coverage, so a duplicate visible on a page that is not
    whole still suppresses the post. `reason` is a short fixed phrase and repeats nothing from the answer."""
    from . import profile
    pol = pol if pol is not None else profile.Policy(cfg if cfg is not None else common.load_config())
    try:
        val = mcpjobs.unwrap(raw, worklog_check=True)
        return _validate_answer(val, pol, expected)
    except (OverflowError, OSError, ValueError, RecursionError):
        # E.g. a timestamp outside the local timezone's range. Other issues can still be checked.
        return _unread("the answer could not be decoded")


def _validate_answer(val, pol, expected):
    if isinstance(val, list):
        val = {"worklogs": val}
    if not isinstance(val, dict):
        return _unread("the answer was not a worklog list")
    if _wrong_issue(val, expected):
        return _unread("the answer names another issue")
    for k, v in val.items():
        nk = _norm_key(k)
        if nk in ("statuscode", "status"):
            if _count(v) != 200 and str(v).strip().lower() not in ("200", "ok", "success"):
                return _unread("the answer has an unsuccessful status")
        elif nk == "type" and str(v).strip().lower() in ("error", "failed", "failure"):
            return _unread("the answer reports an error")
        elif (nk in _ERROR_KEYS and v) or (nk in _OK_KEYS and v is not True):
            return _unread("the answer was an error, not a worklog list")
    if "worklogs" not in val:
        return _unread("the answer carries no worklog list")
    wl = val.get("worklogs")
    if not isinstance(wl, list):
        return _unread("the answer's worklog list is not a list")
    rows, problem = _rows_outcome(wl, pol, expected)
    coverage, reason = _envelope(val, len(wl))
    if coverage == COMPLETE and problem:
        coverage, reason = PARTIAL, problem
    return {"coverage": coverage, "rows": rows, "reason": reason}


def duplicate_of(e, existing):
    """The id of an existing worklog of yours (or of an unknown author: a duplicate is never risked) with the same
    start (to the minute) and the same time spent, else None. A colleague's worklog is never your duplicate."""
    at = common.parse_ts(e["started"])
    for w in existing or []:
        if w.get("mine") is False:
            continue
        if w["started"] and at and abs((w["started"] - at).total_seconds()) < 60 and w["seconds"] == e["minutes"] * 60:
            return w["id"] or "?"
    return None


def _unread(reason):
    return {"coverage": UNREADABLE, "rows": [], "reason": reason}


def receipt_outcome(raw, args):
    """Validate only the configured add's body; never infer success from arbitrary IDs."""
    val = mcpjobs.unwrap(raw, worklog_check=True)
    unknown = ("unknown", "", "Jira did not return a verifiable worklog receipt; it may be in Jira")
    if not isinstance(val, dict):
        return unknown
    nested = val.get("worklog")
    wl = nested if isinstance(nested, dict) else val
    for obj in (val, wl):
        for k, v in obj.items():
            nk = _norm_key(k)
            if nk in ("status", "statuscode"):
                if type(v) in (str, int) and str(v) in ("400", "401", "403", "404", "422"):
                    return "failed", "", "Jira explicitly rejected the request"
                if str(v).lower() not in ("200", "201", "ok", "success", "created"):
                    return unknown
            if nk == "type" and str(v).lower() in ("error", "failed", "failure"):
                return unknown
            if (nk in _ERROR_KEYS and v) or (nk in _OK_KEYS and v is not True):
                return unknown
        if _wrong_issue(obj, args["issue_key"]):
            return unknown
        if "issue" in obj:
            issue = obj["issue"]
            if not isinstance(issue, dict) or _wrong_issue(issue, args["issue_key"]):
                return unknown
        if "started" in obj:
            try:
                if not isinstance(obj["started"], str) or not _ZONED_START.fullmatch(common.iso_text(obj["started"])) or (
                        common.parse_ts(obj["started"]) != common.parse_ts(args["started"])):
                    return unknown
            except (ValueError, OverflowError, TypeError):
                return unknown
        seconds = parse_minutes(args["time_spent"]) * 60
        for key in ("timeSpentSeconds", "time_spent_seconds"):
            if key in obj and (_count(obj[key]) != seconds):
                return unknown
        for key in ("timeSpent", "time_spent"):
            if key in obj and not _length_agrees(obj, key, seconds):
                return unknown
    if not isinstance(nested, dict):
        # A direct Jira worklog must identify itself by its matching start and duration.
        if "worklog" in val or "started" not in wl or not any(k in wl for k in (
                "timeSpentSeconds", "time_spent_seconds", "timeSpent", "time_spent")):
            return unknown
    if any(k in wl for k in ("attachment", "attachments", "accountId", "displayName", "fields")):
        return unknown
    if "type" in wl and str(wl["type"]).lower() != "worklog":
        return unknown
    wid = _receipt_id(wl.get("id"))
    if not wid or (wl is not val and "id" in val and _receipt_id(val["id"]) != wid):
        return unknown
    if "self" in wl:
        link = wl["self"]
        if not isinstance(link, str) or not re.search(r"/worklog/" + re.escape(wid) + r"/?$", link):
            return unknown
    return "posted", wid, ""
