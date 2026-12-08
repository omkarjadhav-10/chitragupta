"""Jira-aware worklog attribution: which Jira ticket, if any, receives each measured interval of a work day.

The knowledge attribution of a turn (`_t`, agent.attribute: the ticket a finding, request or line belongs to) is the
ticket *observed*. It stays as it is. This module decides separately which ticket's Jira worklog gets the minutes.
It is deterministic, reads cached records only and writes nothing: no Jira, Git-host or model call, so the 20:00
message, every preview and the reviewed draft decide the same way from the same records.

Inputs
  intervals  JiraWorklog.intervals(day): measured pieces of Claude Code turns (with the ticket observed, the ticket you
             named in your own words, the working context and the branch) and the lead-up windows of commits, Bruno
             runs and Jira comments.
  Jira       data/jira/_worklog/tickets.json, written by the background `jira-worklog-tickets` job
             (mcpjobs.jira_worklog_tickets): the tickets assigned to your confirmed Jira accounts in the configured
             statuses, plus the tickets observed in your work, each with its status and assignee at read time and
             their dated changelogs. Only the record bound to the Jira accounts confirmed now counts.
  Git host   data/activity/<repo>.json (activity.collect_prs): PRs authored by your confirmed provider account,
             rechecked when collected, with their creation time and the ticket their source branch or title names.
  picks      data/calendar.json "active" (an `active:` inbox line through /cg:log): your choice of the active ticket.

Rules (docs/worklog-planning.md, "Jira-aware attribution")
  1  Eligible: assigned to one of your confirmed Jira accounts, in a configured status (jira_worklog.attribution
     dev_statuses / completed_statuses: names or ids, never a status category), at the time of the work.
  2  Each working context (a worktree, else a session) keeps one active In Development ticket. It is selected when it
     is the only eligible one, by your pick, by an earlier selection (remembered across checkouts and restarts), or by
     your own working branch; otherwise the interval stays pending until you pick. A ticket you name in your own words
     switches it; a ticket seen on a checkout or in pasted text never does. Work with no allocation of its own
     (a colleague's branch, a release branch, detached HEAD) goes to the active ticket.
  3  Work you name on your Development Completed ticket counts only with a PR of yours for that exact ticket opened the
     same workday; until the Git host's list shows one it is pending, and once the day is over and a later read still
     shows none it is held.
  4  Status and assignment are taken at the time of the work, from dated history; work after the last Jira read, or
     without history, is pending with a short reason and settled on a later refresh.
  5  Each interval is allocated, held or pending; only allocated minutes reach a Jira entry.
"""
import datetime as _dt
import os

from . import common

RULES_V = 1
DEFAULTS = {"enabled": True, "dev_statuses": ["In Development"], "completed_statuses": ["Development Completed"],
            "refresh_minutes": 60, "reads_per_day": 6, "carry_days": 3}
INSPECTED_LINE = "Investigated a related implementation on another branch for this ticket."


# --------------------------------------------------------------------------- settings

def settings(cfg):
    raw = (((cfg or {}).get("jira_worklog") or {}).get("attribution"))
    raw = raw if isinstance(raw, dict) else {}
    s = dict(DEFAULTS)
    for k, v in raw.items():
        if k in s:
            s[k] = v
    s["enabled"] = s["enabled"] is not False
    for k in ("dev_statuses", "completed_statuses"):
        vals = s[k] if isinstance(s[k], list) else [s[k]]
        s[k] = [str(x).strip().lower() for x in vals if str(x or "").strip()]
    for k in ("refresh_minutes", "reads_per_day", "carry_days"):
        try:
            s[k] = max(0, int(s[k]))
        except (TypeError, ValueError):
            s[k] = DEFAULTS[k]
    return s


def state(cfg):
    """(on, why): attribution runs when it is enabled, the Jira MCP is on, a Jira account is confirmed in your profile
    and at least one development status is configured. Off, the worklog keeps its earlier per-turn behaviour."""
    from . import mcpjobs, profile
    s = settings(cfg)
    if not s["enabled"]:
        return False, "jira_worklog.attribution.enabled is false"
    if not mcpjobs.enabled(cfg or {}, "jira"):
        return False, "the Jira MCP is off"
    if not profile.Policy(cfg or {}).jira_ids():
        return False, "no Jira account is confirmed in your profile"
    if not s["dev_statuses"]:
        return False, "no development status is configured (jira_worklog.attribution.dev_statuses)"
    return True, ""


def active(cfg):
    return state(cfg)[0]


def status_kind(name, sid, s):
    n, i = str(name or "").strip().lower(), str(sid or "").strip().lower()
    if n in s["dev_statuses"] or (i and i in s["dev_statuses"]):
        return "dev"
    if n in s["completed_statuses"] or (i and i in s["completed_statuses"]):
        return "completed"
    return "other"


# --------------------------------------------------------------------------- Jira evidence

def tickets_path():
    return common.hp("data", "jira", "_worklog", "tickets.json")


def _at(x):
    return common.parse_ts(x) if isinstance(x, str) else None


def _hhmm(t):
    return t.astimezone().strftime("%H:%M") if t else "?"


class Evidence:
    """The latest good read of your tickets (tickets_path), bound to the Jira accounts confirmed now."""

    def __init__(self, cfg, rec=None):
        from . import profile
        self.s = settings(cfg)
        pol = profile.Policy(cfg or {})
        self.ids = pol.jira_ids()
        rec = rec if rec is not None else (common.read_json(tickets_path(), {}) or {})
        rec = rec if isinstance(rec, dict) else {}
        bound = bool(self.ids) and rec.get("binding") == pol.jira_binding()
        self.read_at = _at(rec.get("read_at")) if bound else None
        self.issues = rec.get("issues") if bound and isinstance(rec.get("issues"), dict) else {}
        if not rec:
            self.missing = "Jira has not been read for your tickets yet"
        elif not bound:
            self.missing = "the Jira read was for other accounts than the ones confirmed now"
        elif not self.read_at:
            self.missing = "the Jira read failed (%s)" % common.truncate(str(rec.get("error") or "no result"), 80)
        else:
            self.missing = ""

    def covers(self, t1):
        if self.read_at is None:
            return False, self.missing
        if t1 > self.read_at:
            return False, "waiting for a Jira read after %s (last read %s)" % (_hhmm(t1), _hhmm(self.read_at))
        return True, ""

    @staticmethod
    def _history(rows):
        out = [(_at(r.get("at")), r) for r in rows or [] if isinstance(r, dict) and _at(r.get("at"))]
        return sorted(out, key=lambda p: p[0])

    def _mine_at(self, r, t):
        hist = self._history(r.get("assignee_history"))
        if hist:
            before = [h for at, h in hist if at <= t]
            holder = before[-1].get("to_id") if before else hist[0][1].get("from_id")
            return bool(holder) and str(holder) in self.ids
        mine = r.get("assignee_me")
        return mine if isinstance(mine, bool) else None

    def _status_at(self, r, t):
        if not r.get("history"):
            return None, None
        hist = self._history(r.get("status_history"))
        if hist:
            before = [h for at, h in hist if at <= t]
            if before:
                return before[-1].get("to"), before[-1].get("to_id")
            return hist[0][1].get("from"), hist[0][1].get("from_id")
        return r.get("status"), r.get("status_id")

    def state(self, key, t0, t1):
        """(kind, detail) of ticket `key` for work from t0 to t1. kind: dev | completed | other (yours, another status)
        | not-mine | outside (not in the read: not yours in a development status) | None (unknown: detail says why)."""
        ok, why = self.covers(t1)
        if not ok:
            return None, why
        r = self.issues.get(key)
        seen = _at((r or {}).get("seen_at")) if isinstance(r, dict) else None
        if not isinstance(r, dict) or (seen and seen < self.read_at and t1 > seen):
            # not in the read at all, or not in the latest one and the work is after it was last seen
            return "outside", "%s is not assigned to you in a development status" % key
        mine = self._mine_at(r, t0)
        if mine is None:
            return None, "no assignee history for %s yet" % key
        if not mine:
            return "not-mine", "%s is not assigned to you" % key
        st, sid = self._status_at(r, t0)
        if st is None and sid is None:
            return None, "waiting for the status history of %s" % key
        return status_kind(st, sid, self.s), str(st or sid)

    def dev_tickets(self, t0, t1):
        """([keys] In Development and yours at t0, why) or (None, why) when that can't be known yet."""
        ok, why = self.covers(t1)
        if not ok:
            return None, why
        out = []
        for k in sorted(self.issues):
            kind, detail = self.state(k, t0, t1)
            if kind is None:
                return None, detail
            if kind == "dev":
                out.append(k)
        return out, ""


# --------------------------------------------------------------------------- Git-host evidence (authored PRs)

def ledgers():
    d = common.hp("data", "activity")
    out = []
    for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if fn.endswith(".json"):
            led = common.read_json(os.path.join(d, fn), None)
            if isinstance(led, dict) and led.get("v") == 1:
                out.append(led)
    return out


def pr_proof(cfg, key, day, leds=None):
    """("verified" | "missing" | "waiting", reason, pr) for work on your Development Completed ticket `key` on `day`.
    verified: a PR in a ledger kept under the profile signature now, authored by a confirmed account (`by`, rechecked
    by activity.collect_prs), linked to exactly this ticket by its source branch or title (never the target branch),
    created on the same configured workday; any target branch counts. missing: the day is over and a later read of
    your PRs shows none. waiting: anything else (offline, not read since, or the day still running)."""
    from . import profile
    sig = profile.signature(cfg or {})
    prefixes = (cfg or {}).get("ticket_prefixes") or []
    end = common.day_bounds(day, cfg or {})[1]
    found, after = [], False
    for led in leds if leds is not None else ledgers():
        if led.get("profile_sig") != sig:
            continue
        prs = led.get("prs") if isinstance(led.get("prs"), dict) else {}
        read = _at(prs.get("last_ok_at") or prs.get("fetched_at"))
        if prs.get("status") in ("ok", "partial") and read and read >= end:
            after = True
        for it in (prs.get("items") or {}).values():
            if not isinstance(it, dict) or not it.get("by"):
                continue
            linked = str(it.get("ticket") or "").upper() == key or \
                common.ticket_from_branch(str(it.get("branch") or ""), prefixes) == key
            c = _at(it.get("created_at"))
            if linked and c and common.workday(c, cfg or {}) == day:
                found.append((c, it, (led.get("repo") or {}).get("name") or ""))
    if found:
        c, it, repo = min(found, key=lambda f: f[0])
        return "verified", "your PR #%s for %s (%s) was opened at %s" % (it.get("number"), key, repo, _hhmm(c)), it
    if after:
        return "missing", "no PR of yours for %s was opened that day" % key, None
    return "waiting", "waiting for authored PR evidence for %s" % key, None


# --------------------------------------------------------------------------- picks

def picks(cal, day):
    """Your `active:` picks of `day`: [{"ticket", "at"}] oldest first."""
    out = []
    for p in ((cal or {}).get("active") or {}).get(day) or []:
        if not isinstance(p, dict) or not common.ticket_key(p.get("ticket")):
            continue
        st = p.get("start") or "00:00"
        try:
            hh, mm = map(int, st.split(":"))
            at = _dt.datetime.combine(_dt.date.fromisoformat(day), _dt.time(hh, mm)).astimezone()
        except (ValueError, TypeError):
            continue
        out.append({"ticket": common.ticket_key(p["ticket"]), "at": at})
    return sorted(out, key=lambda p: p["at"])


# --------------------------------------------------------------------------- the resolver

def _row(iv, ticket, state, reason):
    return dict(iv, ticket=ticket, state=state, reason=reason)


class Resolver:
    def __init__(self, cfg, day, ev=None, leds=None, cal=None, carried=None):
        self.cfg = cfg or {}
        self.day = day
        self.ev = ev or Evidence(self.cfg)
        self.leds = leds
        self.picks = picks(cal, day)
        self.carried = carried  # {ctx: {"ticket", "since", "source"}} | callable(ctx) -> that | None

    def _carried(self, ctx):
        if callable(self.carried):
            return self.carried(ctx)
        return (self.carried or {}).get(ctx)

    def _branch_ticket(self, iv):
        return common.work_branch_ticket(iv.get("branch") or None, self.cfg, iv.get("repo") or None)

    def _active(self, iv, sel, why_prefix=""):
        """The active ticket of the interval's session: (row, sel)."""
        t0, t1 = iv["start"], iv["end"]
        if sel:
            kind, detail = self.ev.state(sel["ticket"], t0, t1)
            if kind is None:
                return _row(iv, None, "pending", why_prefix + detail), sel
            if kind == "dev":
                return self._allocate_active(iv, sel), sel
            sel = None  # it left development (or you): choose again
        dev, why = self.ev.dev_tickets(t0, t1)
        if dev is None:
            return _row(iv, None, "pending", why_prefix + why), None
        bt = self._branch_ticket(iv)
        if len(dev) == 1:
            sel = {"ticket": dev[0], "since": t0.isoformat(timespec="seconds"), "source": "only"}
        elif bt in dev:
            sel = {"ticket": bt, "since": t0.isoformat(timespec="seconds"), "source": "branch"}
        elif not dev:
            return _row(iv, None, "held", why_prefix + "no ticket assigned to you is In Development"), None
        else:
            return _row(iv, None, "pending", why_prefix + "choose the active ticket: %s (an `active:` line in "
                                                         "/cg:log)" % common.truncate(", ".join(dev), 120)), None
        return self._allocate_active(iv, sel), sel

    def _allocate_active(self, iv, sel):
        t = sel["ticket"]
        obs = iv.get("observed")
        bt = self._branch_ticket(iv)
        br = str(iv.get("branch") or "")
        elsewhere = bool((obs and obs != t) or (iv.get("kind") == "turn" and bt is None and
                                                (br.startswith("detached@") or br.split("/")[0].lower() == "release")))
        if obs and obs != t:
            why = "%s was active while %s was inspected" % (t, obs)
        elif elsewhere:
            why = "%s was active while another branch was inspected" % t
        elif obs == t:
            why = "worked on %s" % t
        else:
            why = "%s was the active ticket (%s)" % (t, {"only": "your only In Development ticket", "branch":
                                                         "your working branch", "confirmed": "your pick",
                                                         "switch": "you switched to it", "carried":
                                                         "your earlier selection"}.get(sel.get("source"), "selected"))
        return dict(_row(iv, t, "allocated", why), inspected=elsewhere)

    def decide(self, iv, sel):
        t0, t1 = iv["start"], iv["end"]
        x = iv.get("explicit")
        if x:
            kind, detail = self.ev.state(x, t0, t1)
            if kind is None:
                return _row(iv, None, "pending", detail), sel
            if kind == "dev":
                if not sel or sel["ticket"] != x:
                    sel = {"ticket": x, "since": t0.isoformat(timespec="seconds"), "source": "switch"}
                return dict(_row(iv, x, "allocated", "worked on %s" % x), inspected=False), sel
            if kind == "completed":
                st, why, _ = pr_proof(self.cfg, x, self.day, self.leds)
                if st == "verified":
                    return dict(_row(iv, x, "allocated", why), inspected=False), sel
                return _row(iv, x, "held" if st == "missing" else "pending", why), sel
            if kind == "other":
                return _row(iv, x, "held", "%s was %s, not In Development or Development Completed" % (x, detail)), sel
            if iv.get("kind") != "turn":  # a commit, run or comment on someone else's ticket: no context to fall to
                return _row(iv, None, "held", detail), sel
        return self._active(iv, sel)

    def resolve(self, intervals):
        """-> {"intervals": [row], "final": {ctx: sel}}; each row is the interval plus ticket, state
        (allocated | held | pending) and reason."""
        by = {}
        for iv in intervals:
            by.setdefault(iv.get("ctx"), []).append(iv)
        rows, final = [], {}
        for ctx in sorted(by, key=lambda c: c or ""):
            ivs = sorted(by[ctx], key=lambda i: (i["start"], i.get("id") or ""))
            if ctx is None:  # lead-up windows outside any session: their own ticket or nothing
                for iv in ivs:
                    rows.append(self.decide(iv, None)[0])
                continue
            ctx_sel = self._carried(ctx)
            if ctx_sel:
                ctx_sel = dict(ctx_sel, source="carried")
            sess, applied = {}, set()
            for iv in ivs:
                sid = iv.get("session") or ""
                if sid not in sess:
                    sess[sid] = ctx_sel  # a new session (a restart) starts from the context's selection
                sel = sess[sid]
                for k, p in enumerate(self.picks):
                    if p["at"] <= iv["start"] and (sid, k) not in applied:
                        applied.add((sid, k))
                        sel = {"ticket": p["ticket"], "since": p["at"].isoformat(timespec="seconds"),
                               "source": "confirmed"}
                row, sel = self.decide(iv, sel)
                rows.append(row)
                sess[sid] = sel
                if sel and (not ctx_sel or ctx_sel["ticket"] != sel["ticket"]):
                    ctx_sel = sel
            if ctx_sel:
                final[ctx] = ctx_sel
        rows.sort(key=lambda r: (r["start"], r.get("id") or ""))
        return {"intervals": rows, "final": final}


# --------------------------------------------------------------------------- minutes

def summarize(rows, idle_minutes):
    """Minutes per row (overlaps split evenly, each minute once: timesheet.union_minutes over every row, allocated or
    not) and the allocated blocks. -> (blocks, not_in_jira [{"state", "ticket", "minutes", "reason"}])."""
    from . import timesheet as T
    keyed = []
    for r in rows:
        k = r["ticket"] if r["state"] == "allocated" else "~%s~%s" % (r["state"], r.get("id"))
        keyed.append((r["start"], r["end"], k))
    mins = T.union_minutes(keyed)
    blocks = [b for b in T.interval_blocks(keyed, idle_minutes) if not str(b["ticket"]).startswith("~")]
    for r in rows:
        if r["state"] == "allocated" and r.get("inspected"):
            for b in blocks:
                if b["ticket"] == r["ticket"] and b["start"] <= r["start"] <= b["end"]:
                    b["inspected"] = True
                    break
    held = {}
    for r in rows:
        if r["state"] == "allocated":
            continue
        m = mins.get("~%s~%s" % (r["state"], r.get("id")), 0.0)
        k = (r["state"], r.get("ticket") or "", r["reason"])
        held[k] = held.get(k, 0.0) + m
    out = [{"state": s, "ticket": t or None, "minutes": int(m + 1e-6), "reason": why}
           for (s, t, why), m in sorted(held.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])) if m >= 1]
    return blocks, out


def note_text(held):
    """The closing-note sentence for time kept out of Jira (local: the DM to yourself, the preview, the draft table)."""
    from . import timesheet as T
    parts = []
    for h in held or []:
        who = "on %s " % h["ticket"] if h.get("ticket") else ""
        parts.append("%s %s(%s: %s)" % (T.jira_dur(h["minutes"]), who, h["state"], h["reason"]))
    return ("Not in the Jira entries: %s." % "; ".join(parts)) if parts else ""
