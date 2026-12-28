"""Chitragupta agent. Run by the hidden scheduled task "Chitragupta" (at logon + every 5 min) through the launcher.

    agent tick [--force]   one pass: ingest -> extract -> sources -> close days -> render -> commit -> push
    agent loop             fallback launcher: tick every 5 minutes forever (single instance via locks/loop.lock)
    agent render [--all]   re-render markdown from data/
    agent rebuild <KEY>... | --all [--dry-run] [--cap-usd N] [--no-brief]
                           rebuild tickets' knowledge from the raw events on disk (chitragupta/rebuild.py)
    agent status           print health.json
    agent db-trace <JOB>   run one queued record-trace job (dbtrace; started by the dashboard or `cli db run`)
    agent db-discover      run the queued metadata discovery requests (dbflows.queue_refresh; describe reads only)
    agent companion-job <JOB>  run one queued Companion plan job (companionjobs; started by Generate/Improve Plan)
"""
import copy
import datetime as _dt
import json
import os
import re
import sys
import time
import traceback

from . import branches  # noqa: E402
from . import common  # noqa: E402
from . import configstore  # noqa: E402
from . import delivery  # noqa: E402
from . import gittrack  # noqa: E402
from . import release  # noqa: E402
from . import extract  # noqa: E402
from . import features as featmod  # noqa: E402
from . import gitsync  # noqa: E402
from . import modelbudget  # noqa: E402
from . import render  # noqa: E402
from . import sources  # noqa: E402
from . import kbnorm  # noqa: E402
from . import offticket  # noqa: E402
from . import sessionproof  # noqa: E402
from . import sqlsent  # noqa: E402
from . import supersede  # noqa: E402
from . import store as storemod  # noqa: E402
from . import timesheet  # noqa: E402
from .redact import redact  # noqa: E402
from .store import Store  # noqa: E402
from .safety import paths  # noqa: E402
from .safety.log import Blocked  # noqa: E402

LOCK_STALE_S = 30 * 60
TICK_BUDGET_S = 15 * 60  # one tick's model work (extraction, day close, MCP jobs) stops starting new work after this;
# the rest waits for the next tick
HARD_LIMIT_S = 20 * 60 - 90  # Task Scheduler and systemd stop a run at 20 minutes: an extraction call starts only when
# its whole timeout still fits before this (hard_limited)
PR_READS_S = 5 * 60  # branch tracking asks for no more branches' PRs one by one this long into a run ...
BRANCH_BUDGET_S = 8 * 60  # ... and starts no more ticket checks after this, so the rest of the run (up to about 10
# minutes with model work) still fits before the scheduler's stop; the tickets left over come first in the next run
BRANCH_SAVE_S = 60  # the ticket checks are saved this often, so a run stopped midway loses a minute's work, not all of it
INBOX_RETRIES = 3  # an inbox line that fails this often is given up (health jira_worklog.invalid_inbox)
LOCK_RETRY_S = (0.01, 0.02, 0.04, 0.08, 0.1)  # waits while Windows refuses a lock file it is still deleting
LOCK_WAIT_S = 300  # how long CLI commands that change state wait for a running tick
LOCK_POLL_S = 10
LOOP_INTERVAL_S = 300
EXTRACT_TRIES = 6  # failures of one part of a session before the rest of it goes on (Agent._extraction_failed)
NOTICE_DAYS = 7  # how long health names a part left out or a damaged file
SUMMARY_BATCH = 50  # missing planner summaries one run writes
REFERENCE_S = 2.0  # one run's time for session references it has to read again (SessionReferences)
BLOCK_GAP_MIN = 20  # the old block model (blocks_minutes), kept for reference
time_params = timesheet.time_params  # (turn tail, idle) minutes of the time model


# --------------------------------------------------------------------------- lock

class LockUnavailable(OSError):
    """A lock can't be taken because its folder or file can't be written, not because another run holds it. Waiting does
    not help, so it is raised at once instead of being reported as busy."""


class Lock:
    def __init__(self, name="agent.lock", stale_s=LOCK_STALE_S):
        self.stale_s = stale_s
        self.path = common.wl("locks", name)
        self.token = None  # ownership is the token in the file, not an open handle

    def acquire(self):
        """True when this run holds the lock now, False when another one does; LockUnavailable when it can't be written.
        On Windows a file that is being deleted while anyone (another run's check, a virus scanner) still has it open
        refuses to be created again for a moment: tried again for LOCK_RETRY_S, then busy if other files can be created
        beside it."""
        try:
            common.ensure_dir(os.path.dirname(self.path))
        except OSError as e:
            raise self._unavailable(e) from e
        refused = None
        for wait in LOCK_RETRY_S + (0,):
            try:
                token = "%d %s %s" % (os.getpid(), common.now_iso(), os.urandom(4).hex())
                # O_EXCL claims the path. Close immediately so Windows can remove a stale lock.
                os.close(paths.create_exclusive(self.path, token.encode()))
                self.token = token
                return True
            except FileExistsError:
                age = self._age()
                if age is None or age <= self.stale_s:
                    return False
                try:
                    paths.delete(self.path)
                    refused = None
                    continue  # the next try takes it
                except FileNotFoundError:
                    continue
                except PermissionError as e:
                    refused = e
            except Blocked:
                raise  # Chitragupta's own path rule, logged there
            except PermissionError as e:
                refused = e
            except OSError as e:
                raise self._unavailable(e) from e
            time.sleep(wait)
        if refused is None:
            return False
        age = self._age()
        if (age is None or age <= self.stale_s) and self._folder_writable():
            return False  # only this file is refused: another run is deleting or holding it
        raise self._unavailable(refused) from refused

    def _age(self):
        """Seconds since the lock file was last touched, or None when there is none (any more)."""
        try:
            return time.time() - os.path.getmtime(self.path)
        except OSError:
            return None

    def _folder_writable(self):
        """Another file can be created beside the lock (and is removed again)."""
        probe = "%s.probe-%s" % (self.path, os.urandom(4).hex())
        try:
            os.close(paths.create_exclusive(probe))
        except OSError:
            return False
        _delete_soon(probe)
        return True

    def _unavailable(self, e):
        return LockUnavailable("the lock file %s can't be written (%s): check its folder's permissions and free space"
                               % (os.path.basename(self.path), e.strerror or e.__class__.__name__))

    def acquire_wait(self, wait_s=None, poll_s=None):
        """acquire(), retrying for up to wait_s seconds (default LOCK_WAIT_S) while a tick holds the lock. A lock that
        can't be written raises LockUnavailable at once: there is nothing to wait for."""
        wait_s = LOCK_WAIT_S if wait_s is None else wait_s
        poll_s = LOCK_POLL_S if poll_s is None else poll_s
        deadline = time.time() + wait_s
        while True:
            if self.acquire():
                return True
            left = deadline - time.time()
            if left <= 0:
                return False
            time.sleep(max(0.01, min(poll_s, left)))

    def held(self):
        """False once another run has taken this lock over (it went stale); True while the file still holds our token."""
        if self.token is None:
            return False
        try:
            return common.read_bytes(self.path) == self.token.encode()
        except OSError:
            return False

    def refresh(self):
        """Keep a long-held lock from looking stale (never another run's lock)."""
        if not self.held():
            return
        try:
            paths.touch(self.path)
        except OSError:
            pass

    def release(self):
        """Remove only the file still owned by this run, including after a stale-lock takeover. On Windows another run
        reading the file at this moment refuses the delete: tried again briefly, or the lock would look held until it
        is stale."""
        try:
            if self.held() and not _delete_soon(self.path, self.held):
                common.log("agent", "%s could not be removed; it is taken over in %d minutes" % (
                    os.path.basename(self.path), self.stale_s // 60))
        finally:
            self.token = None


def _delete_soon(path, still=lambda: True):
    """Delete `path`, again for LOCK_RETRY_S while it is refused and `still()`. -> it is gone (or no longer ours)."""
    for wait in LOCK_RETRY_S + (0,):
        try:
            paths.delete(path)
            return True
        except FileNotFoundError:
            return True
        except Blocked:
            return False
        except OSError:
            time.sleep(wait)
            if not still():
                return True
    return False


class LockLost(RuntimeError):
    """Another run took the agent lock over: this run stops before it writes state.json or the store again."""


def hard_limited():
    """True when the scheduler stops a run at 20 minutes (Windows Task Scheduler, a systemd service); launchd and
    cron runs have no such stop."""
    return os.name == "nt" or bool(os.environ.get("INVOCATION_ID"))


# --------------------------------------------------------------------------- raw reading

def read_lines(path, start, end=None):
    """Complete JSON lines of a raw file between byte offsets, each tagged with its 1-based line number in the file
    ("_ln", the item "ref" an extraction points at). Returns (events, new_offset)."""
    try:
        with open(path, "rb") as f:
            base = f.read(start).count(b"\n") if start else 0
            f.seek(start)
            data = f.read() if end is None else f.read(max(0, end - start))
    except OSError:
        return [], start
    evs, n = parse_lines(data, base)
    return evs, start + n


def parse_lines(data, base=0):
    """The complete JSON lines of a raw file's bytes, tagged as read_lines does (`base`: lines before them).
    -> (events, bytes up to the last complete line)."""
    cut = data.rfind(b"\n")
    if cut < 0:
        return [], 0
    evs = []
    for n, raw in enumerate(data[: cut + 1].split(b"\n")[:-1], base + 1):
        if not raw.strip():
            continue
        try:
            ev = json.loads(raw.decode("utf-8", "replace"))
            if isinstance(ev, dict):
                ev.setdefault("_ln", n)
                evs.append(ev)
        except ValueError:
            continue
    return evs, cut + 1


def raw_files():
    root = common.wl("raw")
    out = []
    try:
        days = sorted(os.listdir(root))
    except OSError:
        return out
    for d in days:
        dp = os.path.join(root, d)
        if not os.path.isdir(dp):
            continue
        for fn in sorted(os.listdir(dp)):
            if fn.endswith(".jsonl"):
                out.append((d, fn[:-6], os.path.join(dp, fn)))
    return out


def raw_key(day, sid):
    """The state key of a raw file (state.sessions.<sid>.files): "<day>/<sid>.jsonl", relative to .worklog/raw, so a
    copied or moved data home keeps its read and extracted offsets."""
    return "%s/%s.jsonl" % (day, sid)


def raw_path(key):
    return common.wl("raw", *key.split("/"))


def raw_day(key):
    return key.split("/")[0]


_ABS_RAW_KEY = re.compile(r"(?:^|[\\/])\.worklog[\\/]raw[\\/](\d{4}-\d{2}-\d{2})[\\/]([^\\/]+\.jsonl)$", re.I)


def migrate_raw_keys(dry_run, notes, backup):
    """Migration "raw-relative-keys": state.sessions.*.files keys written as absolute raw paths (any root, either
    separator) become "<day>/<sid>.jsonl"; two keys for the same file merge by their larger offsets."""
    spath = common.wl("state.json")
    st = common.read_json(spath, {})
    n = 0
    for s in (st.get("sessions") or {}).values() if isinstance(st, dict) else []:
        files = s.get("files") if isinstance(s, dict) else None
        if not isinstance(files, dict):
            continue
        new = {}
        for k, f in files.items():
            m = _ABS_RAW_KEY.search(k)
            nk = "%s/%s" % (m.group(1), m.group(2)) if m else k
            n += nk != k
            if nk in new and isinstance(f, dict):
                merged = dict(new[nk], **{x: max(int(new[nk].get(x) or 0), int(f.get(x) or 0)) for x in ("read", "extracted")})
                new[nk] = merged
            else:
                new[nk] = f
        s["files"] = new
    if not n:
        notes.append("state keys already relative")
        return
    backup([spath])
    notes.append("%d raw file key(s) made relative to .worklog/raw" % n)
    if not dry_run:
        common.write_json(spath, st)


def time_only_sids():
    """Session ids with time-only events (raw/<day>/time/<session>.jsonl)."""
    root = common.wl("raw")
    out = set()
    try:
        days = os.listdir(root)
    except OSError:
        return out
    for d in days:
        try:
            names = os.listdir(os.path.join(root, d, "time"))
        except OSError:
            continue
        out |= {fn[:-6] for fn in names if fn.endswith(".jsonl")}
    return out


CONTINUE_S = 1800  # a follow-up continues the previous turn within 30 minutes of Claude's answer to it


def attribute(events, prefixes, cfg=None, seed=()):
    """One ticket per session turn. Notifications continue the previous turn from any source within 30 minutes;
    short unnamed typed prompts continue only its own-words chain. Otherwise use prompt -> branch -> general carry.
    The 30 minutes run from the previous turn's last answer (its last stop event), else from its start, never from a
    tool event. A /cg: command keeps the previous turn's decision and changes nothing. `seed`: the same sessions'
    earlier events (the previous work day's tail, prev_day_seed), attributed first as context only, so a turn that
    runs past day_starts_at and its follow-ups keep their ticket; the general carry does not cross into `events`.
    Sets _t/_src and returns `events` in original order."""
    cfg = dict(cfg if cfg is not None else common.load_config(), ticket_prefixes=list(prefixes or []))
    turn, carry, own, own_branch, previous, memo, bt_memo = {}, {}, {}, {}, {}, {}, {}
    # For the Jira worklog only (worklogattr): `_own` is the ticket you named in your own words in this turn
    # (common.worklog_intent: a switch or a plain mention), or the turn's ticket when the 30-minute own-words chain
    # continues it from the ticket you last named that way ("carry-recent"; never the general carry or the branch);
    # `_intent` says how ("switch" | "named" | "reference"; a continuation is "named", never a new switch) and `_refs`
    # lists the tickets a comparison named. A ticket seen on a checkout, in a URL or in pasted text is never `_own`,
    # and a comparison never is either. `_ctx` is the session's working context (its worktree). `_t` stays.
    named, explicit, intent = {}, {}, {}
    cg = set()  # sessions whose current turn is a /cg: command
    # For sessionproof only: `_turn` says when and in which repository the turn was asked, and which handoff copy its
    # prompt was; `_lookup` marks a /cg: turn. A background result continues the turn before it. Without a prompt (`asked`
    # False) the first event stands for the turn's start. Decides no ticket.
    began = {}
    norm, ctx = {}, {}  # a folder's comparable form; a session's working context: each worked out once per call

    def same_folder(a, b):
        for p in (a, b):
            if p not in norm:
                norm[p] = common.norm_path(p)
        return norm[a] == norm[b]

    def decide(sid, pt, ps, selected_carry, recent=False):
        key = (pt, ps, own_branch.get(sid), own.get(sid), selected_carry, recent)
        if key not in memo:
            memo[key] = common.ticket_for_turn(cfg, pt, ps, own_branch.get(sid), None, own.get(sid), selected_carry,
                                             carry_recent=recent)
        return memo[key]

    def step(ev):
        sid = ev.get("session_id")
        repo = ev.get("repo_root")
        if repo and sid not in own:
            own[sid] = repo
            ctx[sid] = common.norm_path(repo)
        if ev.get("branch") and (not repo or repo == own[sid] or same_folder(repo, own[sid])):
            own_branch[sid] = ev["branch"]
        kind = ev.get("event")
        prompt = str((ev.get("payload") or {}).get("prompt") or "") if kind == "user-prompt" else ""
        is_cg = kind == "user-prompt" and bool(ev.get("_cg") or common.is_cg_command(prompt))
        if kind == "user-prompt" and sid in seeded:  # the first prompt after the work-day boundary
            seeded.discard(sid)
            prior = previous.get(sid) or {}
            now, at = common.parse_ts(ev.get("ts")), prior.get("answered") or prior.get("at")
            if is_cg and not (now and at and 0 <= (now - at).total_seconds() <= CONTINUE_S):
                for m in (turn, explicit, intent):  # yesterday's last turn is over: a /cg: lookup keeps nothing of it
                    m.pop(sid, None)
        if is_cg:
            cg.add(sid)  # a lookup in the worklog: the previous turn's decision stands, nothing is selected or carried
        elif kind == "user-prompt":
            cg.discard(sid)
            if ev.get("_time"):  # no text is available for time-only capture
                pt, ps = (ev.get("ticket"), ev.get("ticket_src") or "prompt") if ev.get("ticket") else (None, None)
                wi = time_intent(ev)
            else:
                bk = (own_branch.get(sid), own.get(sid))
                if bk not in bt_memo:
                    bt_memo[bk] = common.work_branch_ticket(bk[0], cfg, bk[1])
                pt, ps, wi = prompt_facts(ev, prefixes, cfg, branch_ticket=bt_memo[bk])
            now = common.parse_ts(ev.get("ts"))
            prior = previous.get(sid) or {}
            at = prior.get("answered") or prior.get("at")
            timely = bool(now and at and 0 <= (now - at).total_seconds() <= CONTINUE_S)
            notification = common.is_task_notification(prompt)
            short = (not ev.get("_time") and len(prompt.split()) <= 12 and not common.find_tickets(prompt, prefixes))
            recent = bool(not pt and prior.get("ticket") and timely
                          and (notification or (short and prior.get("own_words"))))
            if pt:
                carry[sid] = pt
            selected_carry = prior["ticket"] if recent else carry.get(sid)
            result = decide(sid, pt, ps, selected_carry, recent)
            turn[sid] = result
            if wi[0] in ("switch", "named"):
                named[sid] = (wi[1], wi[0])
            if wi[0]:
                explicit[sid], intent[sid] = (wi[1], (wi[0], tuple(wi[2])))
            elif (result[1] == "carry-recent" and prior.get("own_words")
                  and result[0] == (named.get(sid) or (None,))[0]):  # the 30-minute chain of your own words
                explicit[sid], intent[sid] = result[0], ("named", ())
            else:
                explicit[sid], intent[sid] = None, (None, ())
            previous[sid] = {"ticket": result[0], "at": now,
                             "own_words": result[1] == "prompt" or (recent and bool(prior.get("own_words")))}
        elif kind == "stop" and sid in previous and sid not in cg:  # Claude's answer: the window runs from here
            previous[sid]["answered"] = common.parse_ts(ev.get("ts")) or previous[sid].get("answered")
        asked = kind == "user-prompt" and not is_cg and not common.is_task_notification(prompt)
        if asked or sid not in began and kind in sessionproof.ACTIVITY:
            copies = set(sessionproof.COPY.findall(prompt)) if asked else ()
            began[sid] = {"at": ev.get("ts"), "root": repo, "copy": copies.pop() if len(copies) == 1 else None,
                          "naive": bool(ev.get("_naive")), "asked": asked}
        ev["_turn"], ev["_lookup"] = began.get(sid), sid in cg
        # Tools/stop events keep the decision made at the turn's start, including after the window expires.
        ev["_t"], ev["_src"] = turn[sid] if sid in turn else decide(sid, None, None, carry.get(sid))
        if sid in cg:  # nothing in a /cg: turn is your own words about your work
            ev["_own"], ev["_intent"], ev["_refs"] = None, None, ()
        else:
            ev["_own"] = explicit.get(sid)
            ev["_intent"], ev["_refs"] = intent.get(sid) or (None, ())
        ev["_ctx"] = ctx.get(sid)

    seeded = set()
    for ev in sorted(seed or (), key=lambda e: e.get("ts") or ""):
        step(ev)
    seeded.update(ev.get("session_id") for ev in seed or ())
    carry.clear()  # the previous work day's general carry stays there
    for ev in sorted(events, key=lambda e: e.get("ts") or ""):
        step(ev)
    return events


def prompt_facts(ev, prefixes, cfg, branch_ticket=None):
    """(ticket, src, intent) of a full prompt row: common.prompt_ticket and common.worklog_intent of its text. When the
    capture shortened the text (common.prompt_cut), a hook row's ticket read from the whole prompt (`ticket` /
    `ticket_src` "prompt" or "jira-title") and its recorded `intent` win, so what you typed after a long paste is never
    lost; rows cut before `intent` was recorded count that ticket as named. A /cg: command names nothing."""
    prompt = str((ev.get("payload") or {}).get("prompt") or "")
    if common.is_cg_command(prompt):
        return None, None, (None, None, [])
    pt, ps = common.prompt_ticket(prompt, prefixes, cfg, branch_ticket=branch_ticket)
    wi = common.worklog_intent(prompt, prefixes, cfg)
    if ev.get("source") != "hook" or not common.prompt_cut(prompt):
        return pt, ps, wi
    t = common.ticket_key(ev.get("ticket"))
    hooked = bool(t and ev.get("ticket_src") in ("prompt", "jira-title") and not common.is_placeholder(t)
                  and t.split("-")[0] in {p.upper() for p in prefixes or []} and not common.is_parent_ticket(t, cfg))
    if hooked:
        pt, ps = t, ev["ticket_src"]
    if "intent" in ev:  # recorded from the whole prompt (None: no ticket in your own words)
        wi = time_intent({"intent": ev["intent"]})
    elif hooked and ps == "prompt" and not wi[0]:
        wi = ("named", t, [])
    return pt, ps, wi


SEED_BLOCK = 256 * 1024
SEED_BYTES_MAX = 4 * 1024 * 1024


def prev_day_seed(day, sid):
    """Attribution context for a session's work-day file (attribute's `seed`): the same session's previous work-day
    file from its first prompt within the file's last bytes (read backwards 256 KB, 1 MB, then at most
    SEED_BYTES_MAX). [] when there is no such file or no prompt in that tail. Context only: never output."""
    try:
        prev = (_dt.date.fromisoformat(day) - _dt.timedelta(days=1)).isoformat()
    except (TypeError, ValueError):
        return []
    path = common.wl("raw", prev, sid + ".jsonl")
    try:
        size = os.path.getsize(path)
    except OSError:
        return []
    return _seed(size, lambda start: _tail_events(path, start, size))


def _seed(size, tail):
    """prev_day_seed's search in a file of `size` bytes; tail(start) -> its events from that byte on."""
    n = 0
    while n < min(size, SEED_BYTES_MAX):
        n = min(size, SEED_BYTES_MAX, n * 4 if n else SEED_BLOCK)
        evs = tail(size - n)
        first = next((i for i, e in enumerate(evs) if e.get("event") == "user-prompt"), None)
        if first is not None:
            return evs[first:]
    return []


def _tail_events(path, start, end):
    """The complete JSON lines of a raw file between two byte offsets, skipping a partial first line."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, start - 1))
            data = f.read(end - max(0, start - 1))
    except OSError:
        return []
    return _tail_lines(data, start)


def _tail_lines(data, start):
    """_tail_events of bytes that begin one before `start` (or at it, when that is the file's first)."""
    if start > 0:  # begin after the first newline at or after start - 1: a line cut in half is never read
        cut = data.find(b"\n")
        data = data[cut + 1:] if cut >= 0 else b""
    out = []
    for raw in data.split(b"\n"):
        if raw.strip():
            try:
                ev = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if isinstance(ev, dict):
                out.append(ev)
    return out


def _seed_of(path):
    """prev_day_seed for a raw file path (.worklog/raw/<day>/<session>.jsonl)."""
    day = os.path.basename(os.path.dirname(path))
    name = os.path.basename(path)
    return prev_day_seed(day, name[:-6]) if name.endswith(".jsonl") else []


def time_intent(row):
    """common.worklog_intent's (kind, ticket, refs) of a time-only prompt row: the hook records it beside the ticket
    (`intent`), since no text is kept. Rows from before that carry their ticket's source only: a ticket from your own
    words counts as a plain mention, any other (pasted, or unknown) as no intent."""
    it = row.get("intent")
    if isinstance(it, (list, tuple)) and len(it) >= 2 and it[0] in ("switch", "named", "reference"):
        refs = [common.ticket_key(x) for x in (it[2] if len(it) > 2 and isinstance(it[2], list) else [])]
        return it[0], common.ticket_key(it[1]) if it[1] else None, [r for r in refs if r]
    if row.get("ticket") and row.get("ticket_src") == "prompt":
        return "named", common.ticket_key(row["ticket"]), []
    return None, None, []


def dedupe_recovered(evs):
    """Drop transcript-recovered copies of events the hooks also captured (the same session, event, prompt text or
    tool call, within two minutes), so a recovered transcript never adds a second turn. Hook copies win."""
    recovered = {e.get("session_id") for e in evs if e.get("source") == "transcript"}
    if not recovered:  # the usual day: nothing was recovered, nothing to compare
        return evs
    hooked = {}
    for e in evs:
        if e.get("source") != "transcript" and e.get("session_id") in recovered:
            hooked.setdefault(_dup_key(e), []).append(common.parse_ts(e.get("ts")))
    if not hooked:
        return evs
    out = []
    for e in evs:
        if e.get("source") == "transcript":
            t = common.parse_ts(e.get("ts"))
            if t and any(h and abs((h - t).total_seconds()) <= 120 for h in hooked.get(_dup_key(e), ())):
                continue
        out.append(e)
    return out


def _dup_key(e):
    p = e.get("payload") if isinstance(e.get("payload"), dict) else {}
    what = p.get("prompt") if e.get("event") == "user-prompt" else json.dumps(
        [p.get("tool"), p.get("input")], sort_keys=True, default=str)
    return (e.get("session_id"), e.get("event"), str(what or "")[:500])


def fallback_keys(dd, sid):
    """The day's "AI summary pending" keys of one session (see Agent.set_fallback), without the parts left out for good."""
    return [k for k, rec in (dd.get("fallback") or {}).items()
            if (k == sid or k.startswith(sid + "|")) and not (rec or {}).get("left_out")]


def _more_todos(have, new):
    """`have` and the TODOs of `new` whose text is not in it."""
    out, seen = list(have or []), {supersede.todo_text(x) for x in have or []}
    for x in new or []:
        if supersede.todo_text(x) not in seen:
            seen.add(supersede.todo_text(x))
            out.append(x)
    return out


def _before_resume(e, rs):
    """An event a day stopped midway already covered (Agent._resume_at): read then, and before the resume point."""
    at, t = common.parse_ts(rs.get("ts")), common.parse_ts(e.get("ts"))
    return bool(e.get("_ln") and e["_ln"] <= int(rs.get("ln") or 0) and at and t and t < at)


def blocks_minutes(stamps):
    """Sum of activity blocks (gaps <= 20 min) in minutes; each block gets +1 min."""
    ts = sorted(set(stamps))
    if not ts:
        return 0
    total, start, prev = 0.0, ts[0], ts[0]
    for t in ts[1:]:
        if (t - prev).total_seconds() > BLOCK_GAP_MIN * 60:
            total += (prev - start).total_seconds() / 60 + 1
            start = t
        prev = t
    total += (prev - start).total_seconds() / 60 + 1
    return int(round(total))


class SessionReferences:
    """Agent.ingest's writer of sessionproof.Index. The rows and the index's own read offsets go to disk together, before
    state.json moves its read offsets on. Whatever fails here is logged and tried again by the next run from the raw
    events: reading them, and everything made from them, never waits for this."""

    def __init__(self, agent, files):
        self.a, self.work = agent, None
        self.files = [f for f in files if sessionproof.DAY.fullmatch(f[0])]
        self._guard(self._open)

    @staticmethod
    def _guard(fn, *args):
        try:
            fn(*args)
        except Exception:
            common.log("agent", "session references failed (read again next run): " + traceback.format_exc())

    def _open(self):
        self.work, self.scope = sessionproof.Index.load(), None
        if self.work is None:  # none yet, or not usable: covered from the oldest raw day on, once finish() has read it
            since = common.day_bounds(self.files[0][0], self.a.cfg)[0] if self.files else common.now()
            self.work = sessionproof.Index(sessionproof.instant(since))
            self.work.dirty = True

    def take(self, day, sid, path, start, end, evs):
        self._guard(self._take, day, sid, path, start, end, evs)

    def _take(self, day, sid, path, start, end, evs):
        if self.work is None or not sessionproof.DAY.fullmatch(day):
            return
        if self.scope is None:
            self.scope = _mod("profile").signature(self.a.cfg)
        if self.work.mixed(day, sid, evs):
            evs, end = self.a._read_turns(path, 0, end, order=sessionproof.by_instant)
            start = 0
        self.work.take(day, sid, start, end, evs, self.scope)

    def finish(self):
        self._guard(self._finish)

    def _finish(self):
        """Read what the index is behind on (a new or lost index, a failed write, an older version that ran in between),
        the newest days first, for REFERENCE_S. Then write it, unless another run took the lock over."""
        if self.work is None:
            return
        sessions, until = self.a.state.get("sessions") or {}, time.monotonic() + REFERENCE_S
        for day, sid, path in sorted(self.files, key=lambda f: f[0], reverse=True):
            read = (((sessions.get(sid) or {}).get("files") or {}).get(raw_key(day, sid)) or {}).get("read") or 0
            have = self.work.offset(day, sid)
            if have < read and time.monotonic() < until:
                self._guard(self._again, day, sid, path, have, read)
        if self.work.dirty and (self.a.lock is None or self.a.lock.held()):
            self.work.save()

    def _again(self, day, sid, path, have, read):
        evs, end = self.a._read_turns(path, have, read)
        self._take(day, sid, path, have, end, evs)


# --------------------------------------------------------------------------- agent

class Agent:
    lock = None  # the agent lock this run holds, checked and refreshed at each step and save (owned)

    def __init__(self, force=False):
        """Raises when config.json, state.json or health.json can't be read: a run that took them for empty would file
        work by the wrong rules, read everything again and write its own start over them. The next run tries again."""
        common.clear_marks()
        self.force = force
        self.cfg = common.load_config(strict=True)
        self.cfg_base = copy.deepcopy(self.cfg)  # what changed since load is all a save writes (see save_config)
        self.state = common.read_json(common.wl("state.json"), strict=True)
        self.health = common.read_json(common.wl("health.json"), strict=True)
        self.store = Store()
        self.store.guard = self.owned
        self.session_ended = False
        self.day_closed = False
        self.extras = []  # commit-message extras
        self.cfg_dirty = False
        self.git_events = []  # post-tool hook events, for branch tracking (git commands, PR links)
        self.git_force = set()  # tickets whose branch picture must be recomputed (manual inbox decisions)
        self.features = featmod.Features(self)
        self.started = time.monotonic()
        self.deadline = self.started + TICK_BUDGET_S  # the tick's time budget (time_up)
        self.hard_deadline = time.monotonic() + HARD_LIMIT_S if hard_limited() else float("inf")  # (no_time_for)
        self.ran_model = False  # this run extracted: a store save that works now clears health.store_failed
        self.save_error = ""
        self.store_failed = False  # the store could not be saved: state.json keeps the offsets it had (save_state)
        from . import jiraworklog
        from . import kbjobs
        self.jwl = jiraworklog.JiraWorklog(self)
        self.jobs = kbjobs.KBJobs(self)

    @property
    def prefixes(self):
        return self.cfg.get("ticket_prefixes") or []

    def owned(self):
        """Stop here (LockLost) when another run took the lock over, as after the computer slept: the data is that run's
        now. Else keep the lock fresh."""
        if self.lock is not None:
            if not self.lock.held():
                raise LockLost("another run took the agent lock over")
            self.lock.refresh()

    def ensure_tslot(self, day, t, repo=None, branch=None):
        storemod.touch_ticket_meta(self.store, t, day, repo, branch)
        dd = self.store.day(day)
        return dd["tickets"].setdefault(t, {"minutes": 0, "item_ids": [], "query_ids": [], "api_keys": [], "table_keys": [],
                                            "integration_keys": [], "files_changed": [], "what_i_did": []})

    # ------------------------------------------------------------------ safety net
    def safety_net(self, paused):
        tstate = self.state.setdefault("transcripts", {})
        recent = sources.list_recent_transcripts(48)
        first_run = not self.state.get("transcripts_baselined")
        hook_sids = {sid for sid, s in self.state.get("sessions", {}).items() if s.get("source") == "hook"}
        hook_sids |= {sid for _, sid, _ in raw_files()}
        hook_sids |= time_only_sids()  # data-home sessions the hooks recorded time-only
        sandbox = common.wl("sandbox")
        modes = {}
        for path, size, mtime in recent:
            key = common.norm_path(path)
            sid = os.path.splitext(os.path.basename(path))[0]
            st = tstate.get(key)
            if first_run or paused:
                tstate[key] = {"offset": size, "sid": sid}
                continue
            if st is None:
                st = tstate[key] = {"offset": 0, "sid": sid}
                known = (self.state.get("sessions") or {}).get(sid) or {}
                if known.get("source") == "transcript":  # recorded from here before, but its read position is gone
                    st.update(captured=True, after=known.get("last_event"))
            if sid in hook_sids and not st.get("captured"):
                st["offset"] = size
                continue
            if size <= st["offset"]:
                continue
            # Give the SessionStart hook a grace period once, even while new messages keep updating mtime.
            if not st.get("captured") and st["offset"] == 0:
                now = time.time()
                first_seen = st.setdefault("first_seen", min(mtime, now))
                if now - first_seen < 180:
                    continue
            events, new_off, meta = sources.transcript_events(path, st["offset"])
            cwd = meta.get("cwd") or st.get("cwd")
            st["cwd"] = cwd
            st["offset"] = new_off
            after = common.parse_ts(st.pop("after", None))
            if after:
                # recorded times have whole seconds
                events = [e for e in events if (common.parse_ts(e.get("ts")) or after).replace(microsecond=0) > after]
            full = timed = 0
            turn, carry, own_repo = (None, None), None, None
            for e in events:
                ecwd = e.get("cwd") or cwd
                k = common.norm_path(ecwd)
                if k not in modes:
                    modes[k] = self._net_mode(ecwd, sandbox)
                mode, repo_root = modes[k]
                if not mode:
                    continue
                ts = common.parse_ts(e.get("ts")) or common.now()
                day = common.workday(ts, self.cfg)
                if mode == "time":  # like the hook: timestamp + the ticket mentioned, never content
                    if e["event"] not in ("user-prompt", "post-tool", "stop"):
                        continue
                    row = {"ts": ts.isoformat(timespec="seconds"), "event": e["event"], "session_id": sid,
                           "source": "time-only", "ticket": None}
                    if e["event"] == "user-prompt":
                        prompt = (e.get("payload") or {}).get("prompt", "")
                        row.update(common.time_row_ticket(prompt, self.prefixes, self.cfg))
                    if common.is_home_folder(ecwd):
                        row["where"] = "home"
                    common.append_line(common.wl("raw", day, "time", sid + ".jsonl"), json.dumps(row))
                    timed += 1
                    continue
                ev = {"ts": ts.isoformat(timespec="seconds"), "event": e["event"], "session_id": sid, "source": "transcript",
                      "transcript_path": path, "cwd": ecwd, "repo_root": repo_root,
                      "branch": e.get("branch") or meta.get("branch"), "ticket": None, "agent_type": None,
                      "payload": e["payload"]}
                if e["event"] == "user-prompt":  # a turn starts: its prompt's ticket (common.ticket_for_turn)
                    turn = common.prompt_ticket((e.get("payload") or {}).get("prompt", ""), self.prefixes, self.cfg)
                    carry = turn[0] or carry
                own_repo = own_repo or repo_root
                ev["ticket"], ev["ticket_src"] = common.ticket_for_turn(self.cfg, turn[0], turn[1], ev["branch"], repo_root,
                                                                        own_repo, carry)
                common.append_line(common.wl("raw", day, sid + ".jsonl"), json.dumps(ev, ensure_ascii=False))
                full += 1
            if full or timed:
                st["captured"] = True
            if full:
                days = self.state.setdefault("safety_net_days", [])
                d = common.workday(common.now(), self.cfg)
                if d not in days:
                    days.append(d)
                    self.state["safety_net_days"] = days[-10:]
        self.state["transcripts_baselined"] = True
        # forget transcripts not touched in 7 days, but never one recorded from here: it may be resumed later
        cutoff = common.now().timestamp() - 7 * 86400
        live = {common.norm_path(p) for p, _, _ in recent}
        for k in list(tstate):
            if k not in live:
                try:
                    if os.path.getmtime(k) < cutoff and not tstate[k].get("captured"):
                        del tstate[k]
                except OSError:
                    del tstate[k]

    def _net_mode(self, cwd, sandbox):
        """(mode, repo root) for a transcript folder: the hook's rules (common.capture_mode), and as a fallback that
        cannot see who started a session, "full" only for work in a git repo or a configured include path."""
        if not cwd or common.path_within(cwd, sandbox):
            return None, None
        mode = common.capture_mode(cwd, self.cfg)
        if mode != "full":
            return mode, None
        repo_root = common.find_repo_root(cwd)
        inc = (self.cfg.get("capture_scope") or {}).get("include_paths") or []
        if not repo_root and not any(common.path_within(cwd, p) for p in inc):
            return None, None  # a plain folder, not a repo: who started the session is unknown
        return "full", repo_root

    # ------------------------------------------------------------------ ingest
    def ingest(self):
        sessions = self.state.setdefault("sessions", {})
        touched_days = set()
        recent = self.state.setdefault("recent_tickets", [])
        files = raw_files()
        refs = SessionReferences(self, files)
        for day, sid, path in files:
            s = sessions.setdefault(sid, {"files": {}, "pending_chars": 0, "first": None, "days": []})
            f = s["files"].setdefault(raw_key(day, sid), {"read": 0, "extracted": 0})
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            if size <= f["read"]:
                continue
            evs, new_off = self._read_turns(path, f["read"])
            refs.take(day, sid, path, f["read"], new_off, evs)
            f["read"] = new_off
            if not evs:
                continue
            touched_days.add(day)
            if day not in s["days"]:
                s["days"].append(day)
            try:
                self.features.on_events(day, sid, s, [dict(e) for e in evs if not e.get("_time")])
            except Exception:
                common.log("agent", "features failed: " + traceback.format_exc())
            for ev in evs:
                s["source"] = s.get("source") or ev.get("source")
                if ev.get("source") == "hook":
                    s["source"] = "hook"
                    self.health["last_hook_event"] = ev.get("ts")
                s["first"] = s.get("first") or ev.get("ts")
                s["last_event"] = ev.get("ts")
                for k in ("repo_root", "branch", "cwd", "transcript_path"):
                    if ev.get(k):
                        s[k] = ev[k]
                if ev.get("event") == "session-end":
                    s["ended"] = True
                    self.session_ended = True
                elif ev.get("event") in ("session-start", "user-prompt"):
                    s["ended"] = False
                s["pending_chars"] = s.get("pending_chars", 0) + extract.event_chars(ev)
                if ev.get("event") == "post-tool" and ev.get("repo_root"):
                    self.git_events.append(ev)
                self._learn(ev)
                t = ev.get("_t")  # the turn's ticket (common.ticket_for_turn)
                if t and not common.is_placeholder(t):  # raw lines written before a key was a placeholder
                    recent.append([ev.get("ts"), t])
            dd = self.store.day(day)
            meta = dd["sessions"].setdefault(sid, {})
            meta.update({"repo": os.path.basename((s.get("repo_root") or "").rstrip("/\\")), "branch": s.get("branch"),
                         "first": meta.get("first") or s.get("first"), "last": s.get("last_event"),
                         "source": s.get("source"), "extracted": meta.get("extracted", False)})
            self._apply_carry(day)
            self.store.touch_day(day)
        refs.finish()  # on disk before save_state moves the read offsets on
        self.state["recent_tickets"] = recent[-400:]
        for d in touched_days:
            self.recompute_minutes(d)
        return touched_days

    def _learn(self, ev):
        """Auto-add new ticket prefixes (from branch names) and repos seen in sessions, only from captured work: an
        event whose folder is outside the capture scope, ignored, under the system temp folder or inside
        Chitragupta's own folders teaches nothing (common.learnable_path)."""
        repo = ev.get("repo_root")
        where = repo or ev.get("cwd")
        if not where or not self._learnable(where):
            return
        p = common.new_branch_prefix(ev.get("branch"), self.prefixes)
        if p:
            self.cfg["ticket_prefixes"] = sorted(set(self.prefixes) | {p})
            self.cfg_dirty = True
            common.log("agent", "learned ticket prefix %s from branch %s" % (p, ev.get("branch")))
        if repo:
            norm = [common.norm_path(r) for r in self.cfg.get("watched_repos") or []]
            if common.norm_path(repo) not in norm and os.path.exists(os.path.join(repo, ".git")):
                self.cfg.setdefault("watched_repos", []).append(repo.replace("\\", "/"))
                self.cfg_dirty = True
                common.log("agent", "watching new repo %s" % repo)

    def _read_turns(self, path, start, end=None, keep_time=True, order=None):
        """Captured events of a raw file between byte offsets, each with its turn's ticket (_t, _src). The file's
        earlier events are read as context, so a turn that began before `start` keeps its prompt's ticket, and so is
        the tail of the same session's previous work-day file (prev_day_seed), for a turn that crossed day_starts_at.
        `order`: applied to both lists of events before they are attributed (sessionproof.by_instant).
        Returns (events, new_offset)."""
        before = self._captured(read_lines(path, 0, start)[0], keep_time) if start else []
        evs, off = read_lines(path, start, end)
        evs = self._captured(evs, keep_time)
        seed, both = self._captured(_seed_of(path), keep_time), before + evs
        if order:
            both, seed = order(both), order(seed)
        return attribute(both, self.prefixes, self.cfg, seed=seed)[len(before):], off

    def _captured(self, evs, keep_time=True):
        """Raw events under today's capture rules (common.capture_mode, memoized per folder for this run): events
        whose folder is now ignored or out of scope are dropped; events from a now time-only folder keep only the
        timestamp and the ticket their prompt named (keep_time=False drops them too, for extraction and fallbacks).
        Rules only ever narrow what was written, so a removed marker simply lets the events back in."""
        out, modes = [], {}  # modes: by folder as written, so a file's thousand events look one folder up once
        for ev in evs:
            where = ev.get("cwd") or ev.get("repo_root")
            if ev.get("_time") or not where:
                if keep_time or not ev.get("_time"):
                    out.append(ev)
                continue
            if where not in modes:
                modes[where] = self.capture_rule(where)
            mode = modes[where]
            if mode == "full":
                out.append(ev)
            elif mode == "time" and keep_time:
                row = {"ts": ev.get("ts"), "event": ev.get("event"), "session_id": ev.get("session_id"),
                       "source": ev.get("source"), "ticket": None, "_time": True}
                if ev.get("event") == "user-prompt":  # what common.time_row_ticket keeps, from the full row
                    t, src, wi = prompt_facts(ev, self.prefixes, self.cfg)
                    row["ticket"] = t
                    if t:
                        row["ticket_src"] = src
                    if wi[0]:
                        row["intent"] = [wi[0], wi[1], list(wi[2])]
                    if common.is_cg_command((ev.get("payload") or {}).get("prompt")):
                        row["_cg"] = True
                out.append(row)
        return out

    def capture_rule(self, where):
        """common.capture_mode of a folder, memoized for this run."""
        memo = self.__dict__.setdefault("_capture_memo", {})
        key = common.norm_path(where)
        if key not in memo:
            memo[key] = common.capture_mode(where, self.cfg)
        return memo[key]

    def _learnable(self, path):
        memo = self.__dict__.setdefault("_learnable_memo", {})
        key = common.norm_path(path)
        if key not in memo:
            memo[key] = common.learnable_path(path, self.cfg)
        return memo[key]

    def _apply_carry(self, day):
        """The TODOs still open when an earlier day closed go on this day's list, beside the ones already there."""
        carry = self.state.get("carry_todos")
        if carry and carry.get("from", "") < day:
            dd = self.store.day(day)
            if dd.get("closed"):
                return
            dd["carried_todos"] = _more_todos(dd.get("carried_todos"), carry.get("todos"))
            self.state.pop("carry_todos", None)

    def day_events(self, day, files=None, note=None):
        """The work day's captured raw events with their turn's ticket. Each session's previous work-day tail
        (prev_day_seed) is attribution context only: a turn that crossed day_starts_at keeps its ticket.
        `files`: their content read already (worklogcache.raw). `note`: called with the raw events, before any rule."""
        evs, seed = [], []
        if files is not None:
            for fn, data in files["day"].items():
                evs += parse_lines(data or b"")[0]
                old = files["before"].get(fn) or b""
                seed += _seed(len(old), lambda start, old=old: _tail_lines(old[max(0, start - 1):], start))
        else:
            dp = common.wl("raw", day)
            try:
                names = os.listdir(dp)
            except OSError:
                return evs
            for fn in names:
                if fn.endswith(".jsonl"):
                    e, _ = read_lines(os.path.join(dp, fn), 0)
                    evs += e
                    seed += prev_day_seed(day, fn[:-6])
        if note:
            note(evs + seed)
        return attribute(self._captured(dedupe_recovered(evs)), self.prefixes, self.cfg,
                         seed=self._captured(dedupe_recovered(seed)))

    def recompute_minutes(self, day):
        """Minutes per ticket (and per no-ticket repo/branch group) of a work day, from its raw events: turn intervals
        with a short tail (timesheet.active_intervals; session-start/end are not activity), unioned across sessions,
        overlapping time split evenly between the tickets active then (timesheet.union_minutes). Ticket and group
        minutes that are no longer there (a group whose time moved to a ticket, events now ignored) go to 0."""
        evs = self.day_events(day)
        if not evs:
            self._zero_minutes(day)
            return
        dd = self.store.day(day)
        per_t, where = {}, {}
        for ev in evs:
            ts = common.parse_ts(ev.get("ts"))
            t = ev.get("_t")
            if ts and t and ev.get("event") not in ("session-start", "session-end"):
                per_t.setdefault(t, []).append(ts)
                where.setdefault(t, set()).add(storemod.group_key(ev.get("repo_root"), ev.get("branch")))

        def key(e):  # a turn without a ticket counts for its repo/branch group (never for time-only rows)
            if e.get("_t") or e.get("_time"):
                return e.get("_t")
            return ("other", storemod.group_key(e.get("repo_root"), e.get("branch")))
        tail, idle = time_params(self.cfg)
        mins = timesheet.union_minutes(timesheet.active_intervals(evs, tail, idle, key=key))
        for t, slot in dd["tickets"].items():  # recomputed from raw: a ticket that lost its turns loses its time
            if t not in per_t and slot.get("minutes"):
                slot["minutes"] = 0
                tl = self.store.ticket(t)["timeline"].get(day)
                if tl:
                    tl["minutes"] = 0
                self.store.touch_ticket(t)
        for t, stamps in per_t.items():
            first = min(stamps)
            repo = next((e.get("repo_root") for e in evs if e.get("_t") == t and e.get("repo_root")), None)
            branch = next((e.get("branch") for e in evs if e.get("_t") == t and e.get("branch")), None)
            slot = self.ensure_tslot(day, t, repo, branch)
            slot["minutes"] = int(round(mins.get(t, 0)))
            slot["where"] = sorted(where.get(t, []))
            slot.setdefault("first_time", first.strftime("%H:%M"))
            tk = self.store.ticket(t)
            tl = tk["timeline"].setdefault(day, {"minutes": 0, "line": ""})
            tl["minutes"] = slot["minutes"]
            if not tl.get("line"):
                tl["line"] = "worked in " + ", ".join(slot["where"])
            self.store.touch_ticket(t)
        for k, m in mins.items():
            if isinstance(k, tuple) and m >= 1:
                slot = dd["other"].setdefault(k[1], {"minutes": 0, "items": {}, "queries": {}, "apis": {}, "tables": {},
                                                     "integrations": {}, "files_changed": [], "what_i_did": []})
                slot["minutes"] = int(round(m))
        for g, slot in (dd.get("other") or {}).items():  # a group that lost its time (it moved to a ticket) has none
            if isinstance(slot, dict) and slot.get("minutes") and mins.get(("other", g), 0) < 1:
                slot["minutes"] = 0
        self.store.touch_day(day)

    def _zero_minutes(self, day):
        """recompute_minutes for a day with no captured events left: every ticket and group row keeps 0 minutes."""
        if day not in self.store.days and not os.path.isfile(storemod.day_path(day)):
            return  # never recorded: nothing to clear, and no empty day is written
        dd = self.store.day(day)
        changed = False
        for t, slot in (dd.get("tickets") or {}).items():
            if isinstance(slot, dict) and slot.get("minutes"):
                slot["minutes"] = 0
                tl = self.store.ticket(t)["timeline"].get(day)
                if tl:
                    tl["minutes"] = 0
                self.store.touch_ticket(t)
                changed = True
        for slot in (dd.get("other") or {}).values():
            if isinstance(slot, dict) and slot.get("minutes"):
                slot["minutes"] = 0
                changed = True
        if changed:
            self.store.touch_day(day)

    # ------------------------------------------------------------------ extraction
    def extraction_due(self, s, now):
        trig = self.cfg.get("extract_triggers") or {}
        if s.get("pending_chars", 0) <= 0:
            return False
        fail = s.get("fail") or {}
        if fail.get("next") and common.parse_ts(fail["next"]) > now and not self.force:
            return False
        if self.force:
            return True
        if s.get("pending_chars", 0) < trig.get("min_new_chars", 1500):
            return False
        last = common.parse_ts(s.get("last_event"))
        idle = (now - last).total_seconds() / 60 if last else 999
        le = common.parse_ts(s.get("last_extract")) or common.parse_ts(s.get("first"))
        since = (now - le).total_seconds() / 60 if le else 999
        return s.get("ended") or idle >= trig.get("idle_minutes", 10) or since >= trig.get("max_interval_minutes", 20)

    def run_extractions(self, only_day=None, any_size=False):
        """Extract the sessions that are due, oldest first, within the tick's time budget (time_up), with a checkpoint
        after each one (store, then state.json and health), so a run stopped later loses at most the session it was
        in. Sessions left when the budget is used wait for the next tick."""
        if self.model_on_hold():  # day close and evening sends also call this outside the main tick's guard
            return
        now = common.now()
        gb = common.parse_ts(self.state.get("global_backoff_until"))
        if gb and gb > now and not self.force:
            return
        for sid, s in sorted(self.state.get("sessions", {}).items(), key=lambda kv: kv[1].get("last_event") or ""):
            due = self.extraction_due(s, now) or (any_size and s.get("pending_chars", 0) > 0 and
                                                   not (s.get("fail", {}).get("next") and common.parse_ts(s["fail"]["next"]) > now))
            if not due:
                continue
            if only_day and only_day not in s.get("days", []):
                continue
            if self.time_up():
                self.deferred("extraction of the remaining sessions")
                break
            ok = self.extract_session(sid, s)
            self.checkpoint()
            if self.store_failed:  # nothing more until the knowledge base can be saved (save_store)
                break
            gb = common.parse_ts(self.state.get("global_backoff_until"))
            if ok is False and gb and gb > common.now():  # a limit just hit, not one that is long over
                break

    def time_up(self):
        """The tick's time budget (TICK_BUDGET_S) is used: start no more model work this run."""
        return time.monotonic() >= getattr(self, "deadline", float("inf"))

    def no_time_for(self, seconds):
        """A call of up to `seconds` would run past the scheduler's hard stop (HARD_LIMIT_S): don't start it."""
        return time.monotonic() + seconds > getattr(self, "hard_deadline", float("inf"))

    def model_on_hold(self):
        """The knowledge base could not be saved lately (health.store_failed): extraction and the other model work wait
        (backing off) so the same events aren't sent to the model again on every tick."""
        if self.store_failed:
            return True
        until = common.parse_ts((self.health.get("store_failed") or {}).get("next"))
        return bool(until and until > common.now() and not self.force)

    def past(self, seconds):
        """This run started more than `seconds` ago."""
        return time.monotonic() - getattr(self, "started", time.monotonic()) >= seconds

    def deferred(self, what):
        common.log("agent", "tick time budget used: %s left for the next run" % what)

    def save_store(self):
        """Write the store. -> False (logged) when it can't be written, or a record this run needed could not be read;
        state.json then keeps the session offsets it has on disk (save_state), so that work is read and extracted again
        rather than lost. Another run's lock raises LockLost, before anything is written."""
        try:
            self.store.save()  # every file changed this run (the dirty sets are kept), so a later save catches up
            self.store_failed = False
            if self.ran_model:
                self.health.pop("store_failed", None)
            return True
        except LockLost:
            raise
        except Exception as e:
            self.store_failed = True
            self.save_error = "%s: %s" % (e.__class__.__name__, str(e)[:160])
            common.log("agent", "store save failed: " + traceback.format_exc())
            sf = self.health.get("store_failed") if isinstance(self.health.get("store_failed"), dict) else {}
            n = int(sf.get("n") or 0) + (0 if getattr(self, "save_fail_counted", False) else 1)  # once per run
            self.save_fail_counted = True
            nxt = common.now() + _dt.timedelta(minutes=min(5 * 2 ** (n - 1), 360))
            self.health["store_failed"] = {"n": n, "at": common.now_iso(),
                                           "next": nxt.isoformat(timespec="seconds")}
            return False

    def checkpoint(self):
        """Store first, then state.json and health.json (with the model spend so far). Keeps the agent lock fresh; a
        run whose lock another run took over stops here (LockLost) and writes nothing more."""
        self.owned()
        self.state["unrendered"] = {k: sorted(self.unrendered(k)) for k in ("tickets", "days")}
        if self.save_store():
            try:
                save_state(self)
            except LockLost:
                raise
            except Exception:
                common.log("agent", "state save failed: " + traceback.format_exc())

    def unrendered(self, kind):
        """The "tickets" or "days" whose pages are out of date: changed by this run, or saved at a checkpoint of an
        earlier run that was stopped before it wrote their pages."""
        now, path = (self.store.dirty_tickets, storemod.ticket_path) if kind == "tickets" else \
            (self.store.dirty_days, storemod.day_path)
        kept = self.state.get("unrendered") if isinstance(self.state.get("unrendered"), dict) else {}
        return set(now) | {x for x in kept.get(kind) or [] if os.path.exists(path(x))}

    def extract_session(self, sid, s):
        """Extract a session's unread events, one work day at a time; each day that succeeds is marked extracted at
        once. -> True (done), False (failed: retried later with backoff) or None (the tick's time budget ran out
        between days or chunks: the rest waits, and a day stopped midway resumes after the chunks it finished)."""
        by_day, keys = {}, {}
        for key, f in sorted(s["files"].items()):
            if f["read"] > f["extracted"]:
                evs, _ = self._read_turns(raw_path(key), f["extracted"], f["read"], keep_time=False)
                for e in evs:
                    if e.get("_ln"):
                        e["_ref"] = "raw/%s:%d" % (key, e["_ln"])
                rs = f.get("resume") if isinstance(f.get("resume"), dict) else None
                if rs and rs.get("from") == f["extracted"]:  # this day stopped midway: its earlier chunks are done
                    evs = [e for e in evs if not _before_resume(e, rs)]
                day = raw_day(key)
                by_day.setdefault(day, []).extend(evs)
                keys.setdefault(day, []).append(key)
        if not by_day:
            s["pending_chars"] = 0
            return True
        failed = False
        for i, (day, evs) in enumerate(sorted(by_day.items())):
            if i and self.time_up():
                self.deferred("extraction of session %s from %s" % (sid[:8], day))
                return None
            evs.sort(key=lambda e: e.get("ts") or "")
            if not any(e.get("event") in ("user-prompt", "stop", "post-tool") for e in evs):
                self._day_extracted(s, keys[day])
                continue
            enrich = extract.enrich_events(s.get("transcript_path"), evs) if s.get("source") == "hook" else []
            all_evs = sorted(evs + enrich, key=lambda e: e.get("ts") or "")
            cands = []
            for e in evs:
                if e.get("_t") and e["_t"] not in cands:
                    cands.append(e["_t"])
            last = evs[-1]
            ctx = {"day": day, "session": sid, "time": common.hhmm(evs[0].get("ts")), "repo": last.get("repo_root"),
                   "branch": last.get("branch"), "candidates": cands}
            ctx["line_times"] = {e["_ln"]: common.hhmm(e.get("ts")) for e in evs if e.get("_ln")}
            ctx["edited"] = kbnorm.edited_files(evs)  # K6a: a file is "changed" only when a tool call wrote it
            ctx["sent"] = sqlsent.sent_statements(evs)  # K6b: a query counts as run only when one of these sent it
            already = storemod.already_recorded(self.store, cands)
            meta = {"session": sid, "day": day, "repo": ctx["repo"], "branch": ctx["branch"],
                    "lines": self.jwl.current_lines(day, cands, common.parse_ts(evs[0].get("ts")))}
            cost, stopped, chunks, n = 0.0, False, [], 0
            timeout = int(self.cfg.get("extract_timeout_s") or 600)
            try:
                chunks = extract.build_digests(all_evs, meta, cands, already)
                for n, chunk in enumerate(chunks):
                    if self.no_time_for(timeout) or (n and self.time_up()):
                        if not n:  # nothing of this day was run: it waits whole
                            self.deferred("extraction of session %s from %s" % (sid[:8], day))
                            return None
                        stopped = True  # the chunks done so far are saved; the rest of the day waits
                        break
                    if n:  # K3: a later chunk sees what the earlier ones recorded
                        chunk = extract.with_already(chunk, storemod.already_recorded(self.store, cands))
                    self.ran_model = True
                    res, c = extract.call_claude("extract", chunk, self.cfg)
                    self.state["extract_ok_at"] = common.now_iso()  # the model answers (_extraction_failed)
                    cost += c
                    cctx = dict(ctx, default=chunk.default, turns=chunk.turns)  # untagged items: their turn's ticket
                    storemod.merge_extraction(self.store, res, cctx, self.prefixes)
                    self.features.after_extraction(res, cctx)
                    self.jwl.merge_extraction(day, res, evs)
                    dd = self.store.day(day)
                    dd["stats"]["cost_usd"] = round((dd["stats"].get("cost_usd") or 0) + c, 4)
                    self._add_cost(day, c)
                    self.store.touch_day(day)
                    if n + 1 < len(chunks):  # a checkpoint after each chunk: a run stopped later starts at the next one
                        self._resume_at(s, keys[day], evs, chunks[n + 1])
                        self.checkpoint()
                        if self.store_failed:
                            return None
                if stopped:
                    self.deferred("extraction of session %s on %s after %d chunk(s)" % (sid[:8], day, n))
                    return None
                dd["sessions"].setdefault(sid, {})["extracted"] = True
                for k in fallback_keys(dd, sid):
                    dd["fallback"].pop(k, None)
                self._day_extracted(s, keys[day])
                common.log("agent", "extracted %s day %s cands=%s cost=$%.4f" % (sid[:8], day, cands, cost))
            except LockLost:
                raise
            except Exception as e:  # never let one session wedge the agent
                if not isinstance(e, extract.ExtractError):
                    common.log("agent", traceback.format_exc())
                then = self._extraction_failed(sid, s, day, evs, ctx, e, chunks, n)
                if then == "later days":
                    failed = True
                elif then != "left out":
                    return False
                elif self._leave_out(sid, s, day, keys[day], evs, ctx, e, chunks, n):
                    return None  # the day's next chunks: the next run
        if failed:
            return False
        for f in s["files"].values():
            f["extracted"] = f["read"]
            f.pop("resume", None)
        s["pending_chars"] = 0
        s["last_extract"] = common.now_iso()
        s.pop("fail", None)
        return True

    @staticmethod
    def _day_extracted(s, keys):
        for key in keys:
            f = s["files"][key]
            f["extracted"] = f["read"]
            f.pop("resume", None)

    @staticmethod
    def _resume_at(s, keys, evs, chunk):
        """Remember where a day stopped midway: the first turn of the chunk not run (its first event's time), for the
        lines read so far, so the next run starts there. Without a turn to start from, the whole day runs again (-> None)."""
        first = (chunk.turns or [None])[0]
        ln = first[3] if first and len(first) > 3 else None
        at = next((e.get("ts") for e in evs if ln and e.get("_ln") == ln), None)
        top = max([e["_ln"] for e in evs if e.get("_ln")] or [0])
        if at and top:
            for key in keys:
                f = s["files"][key]
                f["resume"] = {"from": f["extracted"], "ts": at, "ln": top}
            return {"ts": at, "ln": top}

    def _extraction_failed(self, sid, s, day, evs, ctx, err, chunks, n):
        """Note a failed extraction; the session is tried again after a wait. -> what to do with the rest of it now:
        "wait"; "later days" once this part failed EXTRACT_TRIES times, which also shows whether the model answers at
        all; or "left out" when it did answer since this part's first failure, so the part itself is the cause. A usage
        limit or an unreadable file says nothing about the part and doesn't count; nor does a model that can't be reached
        (signed out, offline) ever leave anything out."""
        limit = getattr(err, "limit", False)
        msg = str(err) if isinstance(err, extract.ExtractError) else "unexpected: %r" % err
        fail = s.setdefault("fail", {"n": 0})
        fail["n"] = fail.get("n", 0) + 1
        delay = min(5 * 2 ** (fail["n"] - 1), 360)
        fail["next"] = (common.now() + _dt.timedelta(minutes=delay)).isoformat(timespec="seconds")
        fail["error"] = msg[:300]
        if limit:
            self.state["global_backoff_until"] = (common.now() + _dt.timedelta(minutes=30)).isoformat(timespec="seconds")
        dd = self.store.day(day)
        dd["stats"]["errors"] = (dd["stats"].get("errors") or 0) + 1
        cost = getattr(err, "cost", 0)
        if cost:
            dd["stats"]["cost_usd"] = round((dd["stats"].get("cost_usd") or 0) + cost, 4)
            self._add_cost(day, cost)
        self.set_fallback(day, sid, evs, ctx, "extraction failed, retry %s" % common.hhmm(fail["next"]))
        self.health["errors_total"] = int(self.health.get("errors_total") or 0) + 1
        self.health["last_error"] = "%s extract %s: %s" % (common.now_iso(), sid[:8], msg[:200])
        common.log("agent", "extraction failed %s: %s" % (sid[:8], msg))
        if limit or isinstance(err, OSError):
            return "wait"
        part = fail.setdefault("parts", {}).setdefault("%s|%s" % (day, _first_line(chunks, n)),
                                                       {"n": 0, "since": common.now_iso()})
        part["n"] += 1
        if part["n"] < EXTRACT_TRIES:
            return "wait"
        answered = common.parse_ts(self.state.get("extract_ok_at"))
        return "left out" if answered and answered >= common.parse_ts(part["since"]) else "later days"

    def _leave_out(self, sid, s, day, keys, evs, ctx, err, chunks, n):
        """Go on without a part that can't be extracted. The day's page keeps saying so, with what a pattern search finds
        in it (files, commands, SQL); health names it; its raw lines are kept as long as any other (raw_retention_days).
        -> True when later chunks of the day are left to run."""
        rest = self._resume_at(s, keys, evs, chunks[n + 1]) if n + 1 < len(chunks) else None
        if not rest:
            self._day_extracted(s, keys)
        s.pop("fail", None)
        dd = self.store.day(day)
        for k in fallback_keys(dd, sid):
            dd["fallback"].pop(k)
        why = " ".join(str(err).split())[:160]
        gone = [e for e in evs if not rest or _before_resume(e, rest)]
        reason = "the model call failed %d times, so it was left out" % EXTRACT_TRIES
        for t, rec in self._fallback_records(sid, gone, ctx, reason, empty=True).items():
            dd["fallback"]["%s|%s|%s" % (sid, t or "-", _first_line(chunks, n))] = dict(rec, left_out=True)
            if t:
                self.ensure_tslot(day, t, ctx.get("repo"), ctx.get("branch"))
        self.store.touch_day(day)
        self.health["left_out"] = (self.health.get("left_out") or [])[-19:] + [
            {"at": common.now_iso(), "day": day, "session": sid[:8], "error": why}]
        common.log("agent", "extraction of session %s on %s left out after %d tries: %s" % (sid[:8], day, EXTRACT_TRIES, why))
        return bool(rest)

    @staticmethod
    def _fallback_records(sid, evs, ctx, reason, empty=False):
        """{turn ticket: entry} of what a pattern search finds in the events; `empty`: also where it finds nothing."""
        groups = {}
        for e in evs:
            groups.setdefault(e.get("_t"), []).append(e)
        recs = {}
        for t, gevs in groups.items():
            fb = extract.fallback_summary(gevs)
            if empty or fb["files"] or fb["commands"] or fb["sql"]:
                recs[t] = dict(fb, session=sid, reason=reason, ticket=t,
                               group=storemod.group_key(ctx.get("repo"), ctx.get("branch")))
        return recs

    def set_fallback(self, day, sid, evs, ctx, reason):
        """The "AI summary pending" entries of a session: one per turn ticket (key <sid>, or <sid>|<ticket> when the
        pending events span several tickets), so each ticket shows only its own turns' files, commands and SQL."""
        recs = self._fallback_records(sid, evs, ctx, reason)
        new = {(sid if len(recs) == 1 else "%s|%s" % (sid, t or "-")): r for t, r in recs.items()}
        dd = self.store.day(day)
        old = {k: dd["fallback"][k] for k in fallback_keys(dd, sid)}
        if old != new:
            for k in old:
                dd["fallback"].pop(k, None)
            dd["fallback"].update(new)
            for t in recs:
                if t:
                    self.ensure_tslot(day, t, ctx.get("repo"), ctx.get("branch"))
            self.store.touch_day(day)

    def refresh_fallbacks(self):
        """Pending (not yet extracted) sessions show deterministic entries meanwhile."""
        for sid, s in self.state.get("sessions", {}).items():
            if s.get("pending_chars", 0) <= 0 or s.get("fail"):
                continue
            for key, f in s["files"].items():
                if f["read"] <= f["extracted"]:
                    continue
                day = raw_day(key)
                evs, _ = self._read_turns(raw_path(key), f["extracted"], f["read"], keep_time=False)
                if not evs:
                    continue
                cands = []
                for e in evs:
                    if e.get("_t") and e["_t"] not in cands:
                        cands.append(e["_t"])
                ctx = {"candidates": cands, "repo": evs[-1].get("repo_root"), "branch": evs[-1].get("branch")}
                fb = extract.fallback_summary(evs)
                if fb["files"] or fb["commands"] or fb["sql"]:
                    self.set_fallback(day, sid, evs, ctx, "waiting for extraction")

    def _add_cost(self, day, cost):
        cb = self.health.setdefault("cost_by_day", {})
        cb[day] = round((cb.get(day) or 0) + cost, 4)
        for k in sorted(cb)[:-30]:
            del cb[k]

    # ------------------------------------------------------------------ sources
    def active_ticket_at(self, ts):
        t0 = common.parse_ts(ts)
        if not t0:
            return None
        best = None
        for iso, t in self.state.get("recent_tickets", []):
            d = common.parse_ts(iso)
            if d and abs((t0 - d).total_seconds()) <= 30 * 60:
                if best is None or abs((t0 - d).total_seconds()) < best[0]:
                    best = (abs((t0 - d).total_seconds()), t)
        return best[1] if best else None

    def active_ticket_within(self, ts, seconds):
        """Most recent ticket active in Claude Code within `seconds` before ts."""
        t0 = common.parse_ts(ts)
        best = None
        for iso, t in self.state.get("recent_tickets", []):
            d = common.parse_ts(iso)
            if d and t0 and 0 <= (t0 - d).total_seconds() <= seconds and (best is None or d > best[0]):
                best = (d, t)
        return best[1] if best else None

    def run_sources(self):
        """Commits, Bruno requests, SQL scripts and inbox.md lines, then branches. Each item is applied on its own
        (_each): one that fails is logged and skipped, and the rest of the tick goes on."""
        cfg, st = self.cfg, self.state
        # commits
        last = common.parse_ts(st.get("last_commit_scan"))
        if last:
            since = last - _dt.timedelta(days=1)
        else:
            since = common.day_bounds(common.workday(common.now(), cfg), cfg)[0]
        commits = self._each("commits", "commit scan", lambda: sources.scan_commits(cfg, st, since), self._commit)
        if commits:
            self.extras.append("+%d commit%s" % (len(commits), "" if len(commits) == 1 else "s"))
        if commits is not None:  # a failed commit is not marked seen: the next scan offers it again
            sources.mark_commits_seen(st, commits)
            st["last_commit_scan"] = common.now_iso()
        self._each("bruno", "Bruno scan", lambda: sources.scan_bruno(cfg, st), self._bruno)
        self._each("sql", "SQL script scan", lambda: sources.scan_sql(cfg, st), self._sql)
        tries = st.setdefault("inbox_retries", {})
        scanned = []

        def scan():
            scanned.extend(sources.scan_inbox(cfg, st, defer=True))
            return scanned
        read = self._each("inbox", "inbox", scan, lambda it: self._inbox_line(it[0]))
        if read is not None:  # a line that failed stays unread and is offered again, up to INBOX_RETRIES times
            sources.mark_inbox_read(st, read)
            done = {h for _l, h, _n in read}
            for h in list(tries):
                if h in done:
                    tries.pop(h, None)
            for it in [it for it in scanned if it[1] not in done]:
                tries[it[1]] = int(tries.get(it[1]) or 0) + 1
                if tries[it[1]] >= INBOX_RETRIES:
                    sources.mark_inbox_read(st, [it])
                    tries.pop(it[1], None)
                    self.jwl._invalid_line(it[0].get("text"), "failed %d times; see agent.log" % INBOX_RETRIES)
        if not tries:
            st.pop("inbox_retries", None)

        # branches, commits and PRs per ticket; after the inbox, so manual links / abandons apply at once
        try:
            self._timed("branches",self.run_branches)
        except LockLost:  # another run owns the data now: this one ends here
            raise
        except Exception:
            common.log("agent", "branch tracking failed: " + traceback.format_exc())

    def _each(self, name, label, scan, fn):
        """fn(item) for each item scan() returns. An item that fails (or the scan itself) is logged and skipped, so
        one bad file or line never stops the rest; the failure shows in health.step_errors[name] until a run where
        everything went through. -> the items that went through, or None when the scan itself failed."""
        errs = self.health.setdefault("step_errors", {})
        bad, done = None, []
        try:
            items = list(scan())
        except Exception:
            items, bad = None, traceback.format_exc()
            common.log("agent", "%s failed: %s" % (label, bad))
        for it in items or []:
            try:
                fn(it)
                done.append(it)
            except LockLost:
                raise
            except Exception:
                bad = traceback.format_exc()
                common.log("agent", "%s: one item failed and was skipped: %s" % (label, bad))
        if bad:
            errs[name] = {"at": common.now_iso(), "label": label, "error": bad.strip().splitlines()[-1][:200]}
        else:
            errs.pop(name, None)
        return None if items is None else done

    def _commit(self, c):
        cfg = self.cfg
        day = common.workday(c["date"], cfg)
        dd = self.store.day(day)
        rec = {k: c[k] for k in ("sha", "short", "repo_name", "date", "ref", "subject", "ticket")}
        if c.get("ae"):
            rec["ae"] = c["ae"]  # the author email the scan matched exactly: lets a later profile change recheck it
        rec["files_count"] = len(c["files"])
        if c["sha"] not in [x["sha"] for x in dd["commits"]]:
            dd["commits"].append(rec)
            self.store.touch_day(day)
        if c["ticket"]:
            slot = self.ensure_tslot(day, c["ticket"], c["repo"], c["ref"])
            tk = self.store.ticket(c["ticket"])
            tk["commits"][c["sha"]] = dict(rec, files=[fl["path"] for fl in c["files"]][:200])
            for fl in c["files"]:
                old = tk["files"].get(fl["path"]) or {}
                tk["files"][fl["path"]] = dict(old, path=fl["path"], role=old.get("role", ""), changed=True, last=day,
                                               verified=True, verified_by="commit", committed=True,
                                               repo=old.get("repo") or c["repo_name"])
                if fl["path"] not in slot["files_changed"]:
                    slot["files_changed"].append(fl["path"])
            storemod.mark_applied_fixes(tk, day)  # a fix naming a committed file is applied
            self.store.touch_ticket(c["ticket"])

    def _bruno(self, b):
        day = common.workday(b["ts"], self.cfg)
        b["ticket"] = b.get("ticket") or self.active_ticket_at(b["ts"])
        dd = self.store.day(day)
        key = b["collection"] + "/" + b["path"]
        if (key, b["ts"]) not in [(x["collection"] + "/" + x["path"], x["ts"]) for x in dd["outside"]["bruno"]]:
            dd["outside"]["bruno"].append(b)
            self.store.touch_day(day)
        if b["ticket"]:
            self.ensure_tslot(day, b["ticket"])
            tk = self.store.ticket(b["ticket"])
            tk["bruno"][key] = {"method": b["method"], "url": b["url"], "name": b["name"], "collection": b["collection"], "last": day}

    def _sql(self, q):
        day = common.workday(q["ts"], self.cfg)
        q["ticket"] = q.get("ticket") or self.active_ticket_at(q["ts"])
        dd = self.store.day(day)
        dd["outside"]["sql"].append(q)
        self.store.touch_day(day)
        if q["ticket"]:
            slot = self.ensure_tslot(day, q["ticket"])
            tk = self.store.ticket(q["ticket"])
            qid = storemod.query_id(q["ticket"], q["text"])
            if qid not in tk["queries"]:
                tk["queries"][qid] = {"id": qid, "date": day, "time": common.hhmm(q["ts"]), "dialect": q["dialect"],
                                      "text": q["text"], "purpose": "SQL script " + q["name"], "tables": [], "kind": "read",
                                      "revealed": "", "sent": None,  # a script you saved: unknown whether it ran
                                      "evidence": [q.get("path") or q["name"]]}
                self.store.bump(q["ticket"], "queries")
            if qid not in slot["query_ids"]:
                slot["query_ids"].append(qid)

    def _inbox_line(self, n):
        if self.handle_branch_directive(n):
            return  # branch-link: / branch-unlink: / branch-abandon: / branch-restore: / strategy: lines
        if self.handle_release_directive(n):
            return  # release-map: / release-unmap: / release-pick: / release-branch: / release-repos: / uat: lines
        if self.jwl.handle_inbox(n):
            return  # time: / untime: / leave: / half-day: / holiday: / workday: / clear: / resend: / active: lines
        rd = offticket.parse_directive(n["text"]) if n.get("ticket") else None
        if rd:  # K8: "<KEY>: keep <id>" / "<KEY>: move <id> <OTHER>" resolve a "Needs review" item
            ok, msg = offticket.apply_directive(self.store, n["ticket"], rd, n.get("ts"), self.prefixes)
            common.log("agent", "inbox review: " + msg)
            if ok:
                return
        day = common.workday(n["ts"], self.cfg)
        dd = self.store.day(day)
        dd["outside"]["inbox"].append(n)
        self.store.touch_day(day)
        if n["ticket"] and n["text"].lower().startswith("pin "):
            from . import replay
            if replay.pin_inbox(self.store, n["ticket"], n["text"], n["ts"], day):
                self.ensure_tslot(day, n["ticket"])
                self.store.ticket(n["ticket"]).setdefault("replay", {})["force"] = True
                self.features.day_note(day, n["ticket"], "requests_changed", "pinned a request from inbox.md")
            return
        if n["ticket"]:
            slot = self.ensure_tslot(day, n["ticket"])
            tk = self.store.ticket(n["ticket"])
            iid = common.stable_id(n["ticket"], "note", n["text"])
            if iid not in tk["items"]:
                tk["items"][iid] = {"id": iid, "kind": "note", "title": common.truncate(n["text"], 90),
                                    "detail": n["text"] if len(n["text"]) > 90 else "", "evidence": ["inbox.md"],
                                    "confidence": "confirmed", "date": day, "time": common.hhmm(n["ts"]),
                                    "session": "inbox", "first_date": day}
                self.store.bump(n["ticket"], "findings")
            if iid not in slot["item_ids"]:
                slot["item_ids"].append(iid)

    def handle_branch_directive(self, n):
        d = gittrack.parse_directive(n.get("text") or "")
        if not d:
            return False
        ok, msg = gittrack.apply_directive(d, self.store, self.cfg, n.get("ts"))
        common.log("agent", "inbox branch directive: %s (%s)" % (msg, "ok" if ok else "ignored"))
        if d.get("ticket"):
            self.git_force.add(d["ticket"])
        self.store.branches_dirty = True
        return True

    def apply_git_directives(self):
        """/cg:check: apply inbox.md's new branch and release lines now, as the tick would. Every other new line stays
        unread for the tick. A config change (release-map …) is saved through the config write path. -> lines applied."""
        def ours(n):
            t = n.get("text") or ""
            return bool(gittrack.parse_directive(t) or release.parse_directive(t))
        lines = sources.scan_inbox(self.cfg, self.state, only=ours)
        for n in lines:
            self.handle_branch_directive(n) or self.handle_release_directive(n)
        self.save_cfg()
        return len(lines)

    def save_cfg(self):
        """Write a config change of this run (a new repo, a release mapping from inbox.md)."""
        if self.cfg_dirty:
            common.save_config(self.cfg, base=self.cfg_base)
            self.cfg_base = copy.deepcopy(self.cfg)
            self.cfg_dirty = False

    def handle_release_directive(self, n):
        from . import release
        d = release.parse_directive(n.get("text") or "")
        if not d:
            return False
        ok, msg, cfg_changed = release.apply_directive(d, self.store, self.cfg, n.get("ts"))
        common.log("agent", "inbox release directive: %s (%s)" % (msg, "ok" if ok else "ignored"))
        if cfg_changed:
            self.cfg_dirty = True  # saved at the end of the tick through the config write path (backup, history)
        if d.get("ticket"):
            self.git_force.add(d["ticket"])  # a mapping change reaches every ticket: each is re-resolved every tick
        return True

    def run_branches(self):
        cfg, st = self.cfg, self.state
        since_map = st.setdefault("branch_activity_since", {})
        baseline = st.setdefault("branch_baseline", {})
        tr = gittrack.Tracker(cfg, st, self.store, active_ticket=lambda ts: self.active_ticket_within(ts, 2 * 3600),
                              health=self.health, late=lambda: self.past(PR_READS_S), alive=self.owned)
        for ev in self.git_events:
            tr.add_session_event(ev)
        self.git_events = []
        before = {n: {b: dict(r) for b, r in gittrack.RepoData(n).branches.items()} for n in gittrack.all_repo_names()}
        rx = tr.refresh()
        self.store.reload_branches()
        self.health["pr_sources"] = gittrack.pr_source_rows(cfg, rx)  # Health / Settings: which PR source, last refresh
        for name, r in rx.items():
            key = common.norm_path(r.path)
            # first sight of a repo: record current branches, but only log activity from the start of today
            if key not in baseline:
                baseline[key] = common.day_bounds(common.workday(common.now(), cfg), cfg)[0].isoformat(timespec="seconds")
            base_ts = common.parse_ts(baseline[key])
            known = before.get(name) or {}
            for b, rec in r.data.branches.items():
                old = known.get(b)
                if old is None and rec.get("local"):
                    ct = common.parse_ts(rec.get("created_at"))
                    if ct and base_ts and ct >= base_ts:
                        self._branch_event(ct, {"kind": "create", "repo_name": name, "branch": b, "from": rec.get("parent"),
                                                "text": "created %s from %s" % (b, rec.get("parent") or "?")})
                elif old and old.get("local") and not rec.get("local"):
                    self._branch_event(common.now(), {"kind": "delete", "repo_name": name, "branch": b,
                                                      "text": "deleted local branch " + b})
                if old != rec:
                    self.store.branches_dirty = True
            since = since_map.get(key) or baseline[key]
            for a in branches.head_activity(cfg, r.path, since):
                self._branch_event(common.parse_ts(a["ts"]), a)
            since_map[key] = common.now_iso()
        # ticket pictures: tickets whose branches changed, recently active ones (targets move), manual decisions
        recent = tr.active_tickets(30)
        linked = {}
        for name, r in rx.items():
            for b, rec in r.data.branches.items():
                if rec.get("ticket"):
                    linked.setdefault(rec["ticket"], set()).add((name, b))
        left = st.get("branches_left") if isinstance(st.get("branches_left"), dict) else {}  # by the last run
        self.git_force |= set(left.get("force") or [])
        waiting = {t: i for i, t in enumerate(left.get("tickets") or [])}
        due = set(linked) & (recent | tr.changed_tickets | tr.delivery_due | self.git_force | set(waiting))
        rel_keys = set()
        if release.enabled(cfg):  # release tracking: resolve each ticket's release branch first, so the check uses it
            rel_keys = release.candidates(self.store, cfg) | due | self.git_force
            due |= release.refresh(self.store, rx, cfg, rel_keys, phase="resolve") & set(linked)
        replaced = gittrack.replaced_names(cfg, rx)  # folder names two checkouts share now: old entries, never updated
        kept = {}
        for t in storemod.Store.all_ticket_ids() if replaced else []:
            g = self.store.ticket(t).get("git")
            names = set((g.get("repos") if isinstance(g, dict) else None) or {})
            if names & replaced:
                kept[t] = names & replaced
                if not names & set(rx) and t in linked:
                    due.add(t)  # nothing under a current name yet: work it out before the old entry is retired
        for t in sorted(set(kept) - due):
            if delivery.retire(self.store, t, kept[t]):
                self._touch_today(t)
        # your own decisions first, then what the last run left (in its order), then the rest: every ticket gets its turn
        todo = sorted(due, key=lambda t: (t not in self.git_force, waiting.get(t, len(waiting)), t))
        saved = time.monotonic()
        for i, t in enumerate(todo):
            if i and self.past(BRANCH_BUDGET_S):
                self.deferred("the branch checks of %d tickets" % (len(todo) - i))
                break
            if time.monotonic() - saved >= BRANCH_SAVE_S:
                self._branches_left(todo[i:])
                tr.save_answers(rx)
                self.save_cfg()  # before the checkpoint marks the inbox line that changed it as read
                self.checkpoint()
                saved = time.monotonic()
            try:
                self._branch_ticket(t, linked[t], rx, kept.get(t) or ())
            except Exception:  # one ticket never holds up the ones after it
                common.log("agent", "branch check of %s failed: %s" % (t, traceback.format_exc()))
        else:
            i = len(todo)
        self._branches_left(todo[i:])
        if rel_keys:
            release.refresh(self.store, rx, cfg, rel_keys, phase="evaluate")
        tr.save_answers(rx)
        self.git_force = set()

    def _branch_ticket(self, t, mine, rx, replaced):
        """One ticket's branches, PRs and delivery, from its (repository, branch) pairs `mine`."""
        tk = self.store.ticket(t)
        for name, b in sorted(mine):
            tk["branches"] = storemod._union(tk.get("branches"), [b])
            tk["repos"] = storemod._union(tk.get("repos"), [name])
        changed = delivery.update_ticket(self.store, t, rx, self.cfg, force=t in self.git_force)
        if changed:
            supersede.close_todos(tk)  # K3: git-action TODOs the new branch/PR data shows done
            self.store.touch_ticket(t)
        if delivery.retire(self.store, t, replaced) or changed:
            self._touch_today(t)

    def _branches_left(self, tickets):
        """state.json's queue of the tickets whose branch check this run has not done yet: the next run begins there."""
        if tickets:
            self.state["branches_left"] = {"tickets": list(tickets), "force": sorted(self.git_force & set(tickets))}
        else:
            self.state.pop("branches_left", None)

    def _touch_today(self, ticket):
        """Render today's file again when the ticket is on it: its "Branches & PRs" line changed."""
        today = common.workday(common.now(), self.cfg)
        if ticket in (self.store.day(today).get("tickets") or {}):
            self.store.touch_day(today)

    def _branch_event(self, ts, rec):
        day = common.workday(ts, self.cfg)
        dd = self.store.day(day)
        rec = dict(rec, ts=ts.isoformat(timespec="seconds"))
        sig = (rec["ts"], rec.get("repo_name"), rec.get("text"))
        if sig not in [(x.get("ts"), x.get("repo_name"), x.get("text")) for x in dd["branch_activity"]]:
            dd["branch_activity"].append(rec)
            self.store.touch_day(day)

    # ------------------------------------------------------------------ day close
    def close_days(self):
        """Close each earlier day not closed yet, oldest first, within the tick's time budget. A day that fails is
        logged and skipped (the others still close); it is tried again next tick. RuntimeError at the end names the
        days that failed, so the step shows as failed in health."""
        today = common.workday(common.now(), self.cfg)
        failed = []
        for day in Store.all_days():
            if day >= today:
                continue
            if self.store.day(day).get("closed"):
                continue
            if self.time_up():
                self.deferred("closing %s and later days" % day)
                break
            try:
                self._close_day(day)
            except LockLost:
                raise
            except Exception:
                failed.append(day)
                common.log("agent", "closing %s failed: %s" % (day, traceback.format_exc()))
        if failed:
            raise RuntimeError("could not close %s (details in agent.log)" % ", ".join(failed))

    def _close_day(self, day):
        dd = self.store.day(day)
        pending = [sid for sid, s in self.state.get("sessions", {}).items()
                   if day in s.get("days", []) and s.get("pending_chars", 0) > 0]
        if pending:
            self.run_extractions(only_day=day, any_size=True)
            pending = [sid for sid in pending if self.state["sessions"][sid].get("pending_chars", 0) > 0]
        end = common.day_bounds(day, self.cfg)[1]
        if pending and (common.now() - end).total_seconds() < 6 * 3600 and not self.force:
            return
        if pending and self.time_up():
            return  # its extraction waits for the next run: close it then
        # run_sources() already ran this tick with a window reaching back past the previous scan,
        # so the day's commits are in before it is consolidated
        self.consolidate(day)
        if dd.get("closed"):
            self.refresh_briefs(dd.get("tickets") or {})

    def refresh_briefs(self, keys):
        """Day close: rewrite the brief of each ticket (plus any left pending by the cap) whose inputs changed since its
        brief (brief.source_hash), within brief.daily_cap and budget.model_daily_usd. Never per tick. What was made and
        what was skipped, and why, goes to health "briefs"; a ticket skipped for the cap waits for the next day close.
        Tickets without a brief go first, then the ones left pending, then the day's, the oldest brief first: a busy
        week with more tickets than the cap still reaches every one."""
        from . import brief

        def written(t):
            known = t in self.store.tickets or os.path.exists(storemod.ticket_path(t))
            b = self.store.ticket(t).get("brief") if known else None
            return str(b.get("generated_at") or "") if isinstance(b, dict) else ""
        todo = list(dict.fromkeys(list(self.state.get("brief_pending") or []) + sorted(keys, key=lambda t: (written(t), t))))
        todo.sort(key=lambda t: written(t) != "")
        made, skipped = [], {}
        for t in todo:
            if common.is_placeholder(t):
                continue
            try:
                res = brief.generate(t, store=self.store, cfg=self.cfg, health=self.health)
            except Exception:
                common.log("agent", "brief %s failed: %s" % (t, traceback.format_exc()))
                res = {"ok": False, "skipped": "error"}
            if res.get("ok") and not res.get("skipped"):
                made.append(t)
            elif res.get("skipped") not in ("unchanged", None) and not res.get("epic"):
                skipped[t] = res["skipped"]
        self.state["brief_pending"] = [t for t in todo if skipped.get(t) in brief.WAITS]
        self.health["briefs"] = {"at": common.now_iso(), "made": made, "skipped": skipped}
        if made:
            self.extras.append("+%d brief%s" % (len(made), "" if len(made) == 1 else "s"))

    def consolidation_input(self, day):
        dd = self.store.day(day)
        tickets = {}
        for t, slot in dd["tickets"].items():
            tk = self.store.ticket(t)
            items = [tk["items"][i] for i in slot.get("item_ids", []) if i in tk["items"]
                     and not tk["items"][i].get("review") and not tk["items"][i].get("archived")]  # K8: not its own
            tickets[t] = {
                "title": tk.get("title") or tk.get("title_hint"), "approx_minutes": slot.get("minutes"), "where": slot.get("where"),
                "activity": [w["time"] + " " + w["text"] for w in sorted(slot.get("what_i_did", []), key=lambda w: w.get("time", ""))],
                "items": [{"kind": i["kind"], "title": i["title"], "detail": i.get("detail"), "confidence": i.get("confidence")} for i in items],
                "queries": [{"purpose": tk["queries"][q].get("purpose"), "tables": tk["queries"][q].get("tables"),
                             "revealed": tk["queries"][q].get("revealed")} for q in slot.get("query_ids", []) if q in tk["queries"]],
                "apis": slot.get("api_keys", []), "files_changed": slot.get("files_changed", [])[:30],
                "commits": [c["subject"] for c in dd["commits"] if c.get("ticket") == t],
                "branches": [{"branch": b["branch"], "parent": b.get("parent"), "status": b.get("status")}
                             for x in delivery.tracked(tk.get("git")).values() for b in x.get("branches", [])],
                "delivery": (tk.get("git") or {}).get("summary"),
                "delivery_stage": (delivery.stage(tk.get("git") or {}) or {}).get("text"),
                "previous_tldr": tk.get("tldr"),
            }
        other = {g: {"activity": [w["text"] for w in s.get("what_i_did", [])],
                     "items": [i["title"] for i in s.get("items", {}).values()]} for g, s in dd["other"].items()}
        data = {"day": day, "tickets": tickets, "other_work": other,
                "outside_claude_code": {"bruno": [b["method"] + " " + b["url"] for b in dd["outside"]["bruno"]][:30],
                                        "sql_scripts": [s["name"] for s in dd["outside"]["sql"]][:20],
                                        "inbox": [n["text"] for n in dd["outside"]["inbox"]][:30]},
                "commits_no_ticket": [c["subject"] for c in dd["commits"] if not c.get("ticket")],
                "previous_open_todos": [supersede.todo_text(x) for x in dd.get("carried_todos") or []
                                        if not (isinstance(x, dict) and x.get("closed_by"))]}
        return redact(json.dumps(data, ensure_ascii=False, indent=1))[:150000]

    def consolidate(self, day):
        dd = self.store.day(day)
        has_content = dd["tickets"] or dd["other"] or dd["commits"] or any(dd["outside"].values())
        fails = int(dd.get("consolidate_fail") or 0)
        nxt = common.parse_ts(dd.get("consolidate_next"))
        if nxt and nxt > common.now() and not self.force:
            return
        res = None
        # K3: day TODOs are {text, ticket, closed_by}; carried git-action TODOs the branch/PR data shows done close here
        carried = [supersede.todo_obj(x, self.prefixes) for x in dd.get("carried_todos") or []]
        if carried:
            dd["carried_todos"] = carried
            supersede.close_day_todos(self.store, carried)
        if has_content and fails < 6:
            try:
                res, cost = extract.call_claude("consolidate", self.consolidation_input(day), self.cfg)
                dd["stats"]["cost_usd"] = round((dd["stats"].get("cost_usd") or 0) + cost, 4)
                self._add_cost(day, cost)
            except extract.ExtractError as e:
                if e.cost:
                    dd["stats"]["cost_usd"] = round((dd["stats"].get("cost_usd") or 0) + e.cost, 4)
                    self._add_cost(day, e.cost)
                dd["consolidate_fail"] = fails + 1
                dd["consolidate_next"] = (common.now() + _dt.timedelta(minutes=min(15 * 2 ** fails, 360))).isoformat(timespec="seconds")
                dd["stats"]["errors"] = (dd["stats"].get("errors") or 0) + 1
                self.store.touch_day(day)
                common.log("agent", "consolidation failed for %s: %s" % (day, e))
                return
        if res:
            dd["summary"] = res.get("day_summary") or dd.get("summary", "")
            dd["summary_final"] = True
            dd["standup"] = res.get("standup") or {}
            prev = {x["text"]: x for x in carried}
            dd["open_todos"] = [dict(prev[s]) if s in prev else supersede.todo_obj(s, self.prefixes, since=day)
                                for s in res.get("open_todos") or [] if isinstance(s, str) and s.strip()]
            for pt in res.get("per_ticket") or []:
                t = storemod.valid_ticket(pt.get("ticket"), None)
                if not t or t not in dd["tickets"]:
                    continue
                dd["consolidated"][t] = {"what_i_did": pt.get("what_i_did") or [], "next_steps": pt.get("next_steps") or [],
                                         "tldr": pt.get("tldr") or "", "status": pt.get("status_inferred") or ""}
                tk = self.store.ticket(t)
                if day >= (tk.get("tldr_date") or ""):
                    if pt.get("tldr"):
                        tk["tldr"], tk["tldr_date"] = pt["tldr"], day
                    if pt.get("status_inferred"):
                        tk["status_inferred"] = pt["status_inferred"]  # never the Jira status (jira.status)
                    if pt.get("problem") and not tk.get("problem"):
                        tk["problem"] = pt["problem"]
                tl = tk["timeline"].setdefault(day, {"minutes": dd["tickets"][t].get("minutes", 0), "line": ""})
                if pt.get("what_i_did"):
                    tl["line"] = common.truncate("; ".join(pt["what_i_did"][:2]), 200)
                self.store.touch_ticket(t)
        else:
            dd["standup"] = render.draft_standup(self.store, dd) if has_content else {}
            dd["open_todos"] = [dict(x) for x in carried]
        supersede.close_day_todos(self.store, dd["open_todos"])
        for t in dd["tickets"]:
            if supersede.close_todos(self.store.ticket(t)):
                self.store.touch_ticket(t)
        try:  # one supersession call per ticket with new items today, within today's model budget
            cost, _ = supersede.run_day(self.store, self.cfg, self.health, day)
            if cost:
                dd["stats"]["cost_usd"] = round((dd["stats"].get("cost_usd") or 0) + cost, 4)
                self._add_cost(day, cost)
        except Exception:
            common.log("agent", "supersession failed: " + traceback.format_exc())
        dd["closed"], dd["closed_at"] = True, common.now_iso()
        dd.pop("consolidate_next", None)
        still = [x for x in dd["open_todos"] if not x.get("closed_by")]  # done ones stay in the day, not carried
        if still:
            waiting = self.state.get("carry_todos") or {}
            self.state["carry_todos"] = {"from": max(day, waiting.get("from") or ""),
                                         "todos": _more_todos(waiting.get("todos"), still)}
            # the next day still open, not today at once: a day that closes in the same run passes them on
            nxt = next((d for d in Store.all_days() if d > day and not self.store.day(d).get("closed")), None)
            if nxt:
                self._apply_carry(nxt)
                self.store.touch_day(nxt)
        self.store.touch_day(day)
        self.day_closed = True
        self.extras.append("closed %s" % day)
        common.log("agent", "closed day %s (llm=%s)" % (day, bool(res)))

    # ------------------------------------------------------------------ health / prune
    def update_health(self):
        h = self.health
        warnings = []
        if h.get("privacy") == "public":
            warnings.append("Worklog recorder status: the GitHub repo is public, so pushes are blocked (commits continue locally).")
        if gitsync.privacy_warning(h):
            warnings.append("Worklog recorder status: " + gitsync.privacy_warning(h) + ".")
        pf = common.parse_ts(h.get("push_failing_since"))
        if pf and (common.now() - pf).total_seconds() > 6 * 3600:
            warnings.append("Worklog recorder status: pushes to GitHub have failed since %s." % pf.strftime("%Y-%m-%d %H:%M"))
        lh = h.get("last_hook_event") or ""
        sn_days = [d for d in self.state.get("safety_net_days", []) if d > lh[:10]]
        if len(sn_days) >= 3:
            warnings.append("Worklog recorder status: Claude Code hooks recorded nothing on %d recent work days; "
                            "capture is running from transcripts only." % len(sn_days))
        if h.get("held_back"):
            warnings.append("Worklog recorder status: not committed because they contain a literal password, token or person "
                            "value: %s. Replace the value with {{process.env.NAME}} (value in bruno/.env)." % ", ".join(h["held_back"][:5]))
        modelbudget.drain(h, self.cfg)
        mb = modelbudget.summary(h, self.cfg)
        if mb["over"]:
            warnings.append("Worklog recorder status: today's model spend $%.2f reached the $%.2f cap "
                            "(budget.model_daily_usd); supersession and briefs wait until tomorrow, extraction "
                            "continues." % (mb["usd"], mb["cap"]))
        sw = h.get("send_warning") or (h.get("jira_worklog") or {}).get("send_warning")  # the sender keeps it there
        if sw:
            warnings.append("Worklog recorder status: " + str(sw))
        for name, e in sorted((h.get("step_errors") or {}).items()):
            if isinstance(e, dict):
                warnings.append("Worklog recorder status: the %s step failed in the last run (%s); details in agent.log."
                                % (e.get("label") or name, e.get("error") or "error"))
        since = (common.now() - _dt.timedelta(days=NOTICE_DAYS)).isoformat(timespec="seconds")
        out = [x for x in h.get("left_out") or [] if (x.get("at") or "") >= since]
        if out:
            warnings.append("Worklog recorder status: %d part(s) of sessions could not be summarised and were left out (%s); "
                            "their raw events are kept for %d days." % (
                                len(out), ", ".join("%s session %s" % (x.get("day"), x.get("session")) for x in out[-3:]),
                                int(self.cfg.get("raw_retention_days") or 30)))
        damaged = damaged_copies(since)
        if damaged:
            warnings.append("Worklog recorder status: %d damaged file(s) had to be started again (%s); copies are in "
                            ".worklog/backups/damaged." % (len(damaged), ", ".join(damaged[-3:])))
        h["warnings"] = warnings
        today = common.workday(common.now(), self.cfg)
        dd = self.store.day(today) if os.path.exists(storemod.day_path(today)) else None
        if dd:
            h["today"] = {"day": today, "sessions": len(dd["sessions"]),
                          "extracted": len([s for s in dd["sessions"].values() if s.get("extracted")]),
                          "cost_usd": dd["stats"].get("cost_usd"), "errors": dd["stats"].get("errors")}

    def prune(self):
        """Raw capture older than raw_retention_days goes once it is fully read and extracted, on every install: raw
        is never pushed, so there is no push to wait for. Raw not yet processed is never pruned."""
        days = int(self.cfg.get("raw_retention_days") or 30)
        cutoff = (common.now() - _dt.timedelta(days=days)).date().isoformat()
        sessions = self.state.get("sessions", {})
        for day, sid, path in raw_files():
            if day >= cutoff:
                continue
            s = sessions.get(sid) or {}
            f = (s.get("files") or {}).get(raw_key(day, sid))
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            if f and f.get("extracted", 0) >= size and f.get("read", 0) >= size:
                paths.delete(path)
                s["files"].pop(raw_key(day, sid), None)
        root = common.wl("raw")
        for d in os.listdir(root) if os.path.isdir(root) else []:
            tdir = os.path.join(root, d, "time")  # time-only events of worklog-folder sessions
            if d < cutoff and os.path.isdir(tdir):
                for fn in os.listdir(tdir):
                    paths.delete(os.path.join(tdir, fn))
                paths.rmdir(tdir)
            dp = os.path.join(root, d)
            if os.path.isdir(dp) and not os.listdir(dp):
                paths.rmdir(dp)
        for sid in list(sessions):
            s = sessions[sid]
            if not s.get("files") and (s.get("last_event") or "") < cutoff:
                del sessions[sid]
        self.prune_tmp()
        from . import jiraworklog
        jiraworklog.prune_condense_cache(common.workday(common.now(), self.cfg))  # condensed lines keep 14 days
        from . import worklogcache
        worklogcache.prune(before=cutoff)  # a stored timeline never outlives its raw events
        sessionproof.prune(cutoff, self.cfg)  # nor does a session reference

    @staticmethod
    def prune_tmp(max_age_s=2 * 86400):
        """<home>/.worklog/tmp (replay request bodies and run folders) keeps two days."""
        root = paths.tmp_dir()
        for name in os.listdir(root) if os.path.isdir(root) else []:
            p = os.path.join(root, name)
            try:
                if time.time() - os.path.getmtime(p) > max_age_s:
                    paths.rmtree(p) if os.path.isdir(p) else paths.delete(p)
            except OSError:
                continue

    # ------------------------------------------------------------------ main
    def _timed(self, name, fn, *args, **kwargs):
        self.owned()  # no step starts on data another run has taken over
        begin = time.monotonic()
        try:
            return fn(*args, **kwargs)
        finally:
            if not hasattr(self,"steps"):
                self.steps = {}
            self.steps[name] = self.steps.get(name,0) + max(0,int((time.monotonic()-begin)*1000))

    def _guarded(self, name, label, fn, *args, **kwargs):
        """A tick step that must not stop the run: a failure is logged and kept in health.step_errors (the dashboard's
        Health page, /cg:doctor, get_alerts and the SessionStart warning show it) until that step next succeeds."""
        errs = self.health.setdefault("step_errors", {})
        try:
            out = self._timed(name, fn, *args, **kwargs)
            errs.pop(name, None)
            return out
        except LockLost:  # another run owns the data now: the run ends here (cmd_tick writes nothing more)
            raise
        except Exception:
            tb = traceback.format_exc()
            common.log("agent", "%s failed: %s" % (label, tb))
            errs[name] = {"at": common.now_iso(), "label": label, "error": tb.strip().splitlines()[-1][:200]}
            return None

    def tick(self):
        self.steps = {}
        h = self.health
        h["last_tick"] = common.now_iso()
        paused = os.path.exists(common.wl("PAUSED"))
        self._timed("ensure_repo",gitsync.ensure_repo,self.cfg)
        self._timed("safety_net",self.safety_net,paused)
        self.checkpoint()  # the transcript offsets of the lines just recovered: a run stopped later won't add them twice
        hold = self.model_on_hold()  # the knowledge base could not be saved lately: no model work until it can
        if hold and not paused:
            self.deferred("model work (the knowledge base could not be saved; retried %s)"
                          % common.hhmm((self.health.get("store_failed") or {}).get("next")))
        if not paused:
            self._timed("ingest",self.ingest)
            if not hold:
                self._timed("extractions",self.run_extractions)
            self._guarded("fallbacks", "pending summaries", self.refresh_fallbacks)
            self._timed("sources",self.run_sources)
            self._guarded("profile", "profile", lambda: _mod("profile").tick(self.store, self.cfg, self.state))  # identity changes, context line
            self._guarded("activity", "activity", lambda: _mod("activity").tick(self.store, self.cfg, self.state))  # your commits and PRs (progress)
            if configstore.on(self.cfg, "artifacts.enabled"):  # off: queued files wait until it's back on
                self._guarded("artifacts", "artifacts", self.features.process_artifacts)
            if self.time_up() or hold:  # model work: the next run does it
                self.deferred("curate and generate")
            else:
                self._guarded("curate", "curate and generate", self.features.curate_and_generate, self.force)
            self._guarded("pathcheck", "pathcheck", lambda: _mod("pathcheck").run(self.store, self.cfg))  # model-mentioned file paths checked against git (read-only)
            self._guarded("close_days", "day close", self.close_days)
            self._guarded("worklog", "jira worklog", self.jwl.tick)  # the evening message never waits for the budget
            if self.time_up() or hold:
                self.deferred("MCP jobs")
            else:
                self._guarded("jobs", "mcp jobs", self.jobs.tick)
        self.save_cfg()
        if not self._timed("save",self.save_store):
            raise RuntimeError("the knowledge base could not be saved (%s)" % self.save_error)
        if not paused:
            # the canonical database-flow records from saved files: no query, no model
            self._guarded("dbingest", "db ingest", lambda: _mod("dbingest").tick(self.cfg, self.state))
            # workflow evidence checkpoints from saved tickets: no model, no git
            self._guarded("companion", "companion checkpoint", lambda: _mod("companionevidence").tick(self.cfg, self.unrendered("tickets")))
            # the planner's stored summaries of tasks saved before an upgrade: about a second for 50, then nothing to do
            self._guarded("planner_summaries", "planner summaries", lambda: _mod("workflowstore").write_summaries(limit=SUMMARY_BATCH))
            # the Evidence Graph index from cached records: no process, network or model
            self._guarded("evidence_graph", "evidence graph", lambda: _graph_tick(self.cfg, self.unrendered("tickets")))
        self._timed("health",self.update_health)
        from . import kb5
        changed = self._timed("render",render.render_all,self.store,self.cfg,h, days=self.unrendered("days"), tickets=self.unrendered("tickets"),
                                    everything=kb5.take_rerender())  # once after a data migration
        self.state.pop("unrendered", None)
        day = common.workday(common.now(), self.cfg)
        msg = gitsync.commit_message(day, self.store.delta, " ".join(self.extras + [self.features.commit_extras()]).strip())
        committed = self._timed("commit",gitsync.commit,self.cfg,msg,h)
        if committed:
            common.log("agent", "committed: " + msg)
        lp = common.parse_ts(h.get("last_push"))
        interval = int(self.cfg.get("push_interval_minutes") or 30) * 60
        due = self.force or self.session_ended or self.day_closed or not lp or (common.now() - lp).total_seconds() >= interval
        if not configstore.on(self.cfg, "push_enabled"):
            pass  # commits stay local until the push is switched back on
        elif due and gitsync.unpushed(self.cfg) > 0:
            if self._timed("push",gitsync.push,self.cfg,h):
                common.log("agent", "pushed")
        else:
            gitsync.check_privacy(self.cfg, h)
        self._timed("health",self.update_health)
        self._timed("prune",self.prune)
        h["last_tick_ok"] = common.now_iso()
        return changed


def _first_line(chunks, n):
    """The raw line chunk `n` starts at, 0 when it names none (or the day could not be cut into chunks)."""
    first = ((chunks[n].turns if n < len(chunks) else None) or [None])[0]
    return first[3] if first and len(first) > 3 and first[3] else 0


def damaged_copies(since):
    """Names of the damaged files copied since then (safety.paths.before_replace)."""
    root = common.wl("backups", "damaged")
    out = []
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        at = common.parse_ts("%s-%s-%sT%s:%s:%s" % (name[:4], name[4:6], name[6:8], name[9:11], name[11:13], name[13:15]))
        if at and at >= common.parse_ts(since):
            out.append(name[16:])
    return out


def _mod(name):
    """A tick step's module, imported inside its guard so an import failure is recorded like any other step failure."""
    import importlib
    return importlib.import_module("." + name, __package__)


def _graph_tick(cfg, touched):
    """The Evidence Graph step; tickets the sync could not index count as a step failure (named in the warning)."""
    report = _mod("graphstore").tick(cfg, touched) or {}
    errors = report.get("errors") or []
    if errors:
        raise RuntimeError("could not index %d ticket(s): %s; details in graphstore.log"
                           % (len(errors), ", ".join(str(k) for k in errors[:5])))
    return report


SCAN_STATE = ("inbox_hashes", "inbox_retries", "commits_seen", "last_commit_scan", "bruno_mtimes", "bruno_baselined",
              "sql_hashes", "sql_mtimes", "sql_baselined")


def save_state(agent):
    """state.json and health.json. When the store could not be saved (agent.store_failed), state.json keeps the
    session offsets and the source-scan marks (SCAN_STATE) it has on disk, so those events, commits, files and inbox
    lines are read again instead of lost. A run whose lock another run took over writes nothing (LockLost)."""
    modelbudget.drain(agent.health, agent.cfg)  # model calls made since the last health update
    lock = getattr(agent, "lock", None)
    if lock is not None and not lock.held():
        raise LockLost("another run took the agent lock over")
    state = agent.state
    if getattr(agent, "store_failed", False):
        disk = common.read_json(common.wl("state.json"), strict=True)
        state = dict(state, sessions=disk.get("sessions") if isinstance(disk.get("sessions"), dict) else {})
        for k in SCAN_STATE:  # what the source scans read: their store changes weren't saved either
            if k in disk:
                state[k] = disk[k]
            else:
                state.pop(k, None)
    common.write_json(common.wl("state.json"), state)
    common.write_json(common.wl("health.json"), agent.health)


def cmd_tick(force=False):
    from . import ticklog
    t0 = time.monotonic()
    if os.path.exists(common.wl("locks", "upgrade.lock")):
        ticklog.record("skipped-upgrade")
        return 0  # an upgrade is in progress; hooks keep capturing, processing resumes afterwards
    lock = Lock()
    try:
        if not lock.acquire():
            ticklog.record("skipped-busy")  # another run holds the lock (and health.json): recorded only here
            return 0
    except LockUnavailable as e:  # nobody holds it: not "busy", which the next run would settle by itself
        ticklog.record("lock-unavailable")
        common.log("agent", "tick not run: %s" % e)
        print("tick not run: %s" % e, file=sys.stderr)
        return 1
    agent = None
    outcome = "error"
    try:
        try:
            from . import migrate
            migrate.run_in_tick()  # forward data migrations of a new version (backed up first), before config is loaded
        except Exception:
            common.log("agent", "migration failed: " + traceback.format_exc())
        agent = Agent(force=force)
        agent.lock = lock  # refreshed at each checkpoint, so a long run never looks stale
        agent.tick()
        outcome = "ok"
        return 0
    except Exception as e:
        lock_lost = isinstance(e, LockLost)  # another run owns the data now: write nothing more
        common.log("agent", "tick failed: " + traceback.format_exc())
        if agent:
            agent.health["last_error"] = common.now_iso() + " tick: " + traceback.format_exc().splitlines()[-1][:200]
            if hasattr(agent, "save_store") and not lock_lost:
                try:
                    agent.save_store()  # what the run did before the failure is kept, before state.json moves past it
                except LockLost:
                    common.log("agent", "not saved: another run took the agent lock over")
        return 1
    finally:
        if agent:
            try:
                save_state(agent)
            except Exception:
                common.log("agent", "state save failed: " + traceback.format_exc())
        ticklog.record(outcome, (time.monotonic() - t0) * 1000, trim=True, steps=getattr(agent,"steps",None))
        lock.release()


def cmd_branch_check(key=None, wait_s=None):
    """/cg:check [KEY]: apply inbox.md's new branch and release lines, fetch, refresh PRs and recompute the delivery
    check now (under the agent lock). -> {"tickets": [...], "repos": [...], "fetched": [repos actually fetched],
    "applied": inbox lines applied} or {"skipped": why}."""
    lock = Lock()
    try:
        if not lock.acquire_wait(LOCK_WAIT_S if wait_s is None else wait_s):
            return {"skipped": "the background agent is busy; try again in a few minutes"}
    except LockUnavailable as e:
        return {"skipped": str(e)}
    agent = None
    try:
        agent = Agent(force=True)
        agent.lock = lock
        unsaved = {"skipped": "the knowledge base could not be saved; try again in a few minutes (details in agent.log)"}
        applied = agent.apply_git_directives()  # a link / abandon / release-map / uat: line counts in this check
        if applied:
            if not agent.save_store():
                return unsaved
            save_state(agent)  # the inbox lines read are recorded with the data they changed
        cfg = agent.cfg
        forced = set(agent.git_force)
        repos = cfg.get("watched_repos") or []
        if key:
            names = set()
            for t in {key} | forced:
                names |= set(agent.store.ticket(t).get("repos") or [])
            repos = [p for p in repos if gittrack.repo_key(p) in names] or repos
        tr = gittrack.Tracker(cfg, agent.state, agent.store, force_fetch=True,
                              only_tickets=sorted({key} | forced) if key else None, health=agent.health)
        started = common.now_iso()
        rx = tr.refresh(repos, fetch=True, force_pr=True)
        agent.store.reload_branches()
        if key:
            tickets = sorted({key} | (forced & set(agent.store.tickets)))
        else:
            recent = tr.active_tickets(14) | tr.delivery_due
            tickets = sorted(({b.get("ticket") for r in rx.values() for b in r.data.branches.values()} & recent
                              | (forced & set(agent.store.tickets))) - {None})
        if release.enabled(cfg):
            release.refresh(agent.store, rx, cfg, tickets, phase="resolve")
        for t in tickets:
            delivery.update_ticket(agent.store, t, rx, cfg, force=True)
        if release.enabled(cfg):
            release.refresh(agent.store, rx, cfg, tickets, phase="evaluate")
        agent.store.branches_dirty = True
        tr.save_answers(rx)
        if not agent.save_store():
            return unsaved
        render.render_all(agent.store, cfg, agent.health, days=set(), tickets=set(t for t in tickets if t in agent.store.tickets))
        errors = {n: (r.data.meta.get("fetch_error") or r.data.meta.get("pr_error")) for n, r in rx.items()
                  if r.data.meta.get("fetch_error") or r.data.meta.get("pr_error")}
        fetched = sorted(n for n, r in rx.items() if (r.data.meta.get("fetched_at") or "") >= started)
        return {"tickets": tickets, "repos": sorted(rx), "fetched": fetched, "errors": errors, "applied": applied}
    except LockLost as e:
        agent = None  # another run owns the data now
        return {"skipped": "%s; try again in a few minutes" % e}
    except common.Unreadable as e:
        agent = None  # nothing of this check is recorded, so inbox.md's lines are offered again
        return {"skipped": "%s; try again in a few minutes" % e}
    finally:
        if agent:
            try:
                save_state(agent)
            except Exception:
                common.log("agent", "state save failed: " + traceback.format_exc())
        lock.release()


def cmd_backfill(llm=True, sids=None):
    """One-off backfill for upgrade 01 (replay requests, DB flow, artifacts) from retained raw logs."""
    lock = Lock()
    if not lock.acquire():
        print("agent busy; try again")
        return 1
    agent = None
    try:
        agent = Agent(force=True)
        agent.lock = lock
        cost = agent.features.backfill(sids=set(sids) if sids else None, llm=llm)
        agent.features.process_artifacts()
        agent.features.curate_and_generate(force=True)
        if not agent.save_store():
            print("the knowledge base could not be saved (%s); run it again" % agent.save_error)
            return 1
        render.render_all(agent.store, agent.cfg, agent.health, days=Store.all_days(), tickets=Store.all_ticket_ids(), everything=True)
        agent._add_cost(common.workday(common.now(), agent.cfg), cost)
        print("backfill cost $%.2f" % cost)
        return 0
    except LockLost as e:
        agent = None  # another run owns the data now
        print("stopped: %s" % e)
        return 1
    finally:
        if agent:
            save_state(agent)
        lock.release()


def cmd_render(everything):
    cfg = common.load_config()
    st = Store()
    health = common.read_json(common.wl("health.json"))
    days = Store.all_days()
    changed = render.render_all(st, cfg, health, days=days, tickets=Store.all_ticket_ids(), everything=everything)
    print("\n".join(changed) or "no changes")


def slack_email(cfg):
    """Email to look up in the Slack workspace: jira_worklog.slack.email, else the last git_author_emails entry
    (the work address; personal addresses come first)."""
    email = ((cfg.get("jira_worklog") or {}).get("slack") or {}).get("email")
    emails = cfg.get("git_author_emails") or []
    return email or (emails[-1] if emails else "")


def cmd_worklog(cmd, args):
    """worklog-show [day] [--jira] [--exact] | worklog-send <day> [--correction] | slack-discover | jira-card KEY... |
    schema-card TABLE... | qa-trace KEY | link-map | mcp-ensure"""
    from . import jiraworklog
    from . import kbjobs
    from . import mcpjobs
    from . import slack
    pos = [a for a in args if not a.startswith("--")]
    if cmd != "worklog-send":
        os.environ["CHITRAGUPTA_MCP_MANUAL"] = os.environ["WORKLOG_MCP_MANUAL"] = "1"
    if cmd == "worklog-show":  # the sender's builder: cached Jira facts and condensed lines, nothing saved or sent
        cfg = common.load_config()
        day = pos[0] if pos else common.workday(common.now(), cfg)
        if "--jira" in args or "--exact" in args:  # the two asked-for calls: under the agent lock, never beside a tick
            r = jiraworklog.refresh_facts(day) if "--jira" in args else {"ok": True}
            if r.get("ok") and "--exact" in args:
                r = jiraworklog.preview_exact(day)
            if r.get("skipped") == "the agent is busy; try again in a minute":
                print("agent busy; try again")
                return 1
            if r.get("skipped"):
                print("(%s)" % r["skipped"])
        pv = jiraworklog.preview(day)
        print(pv["text"] or "(no message for %s: %s)" % (day, pv.get("reason")))
        notes = [pv["facts_as_of"]] if pv.get("facts_as_of") else []
        n = sum(1 for e in pv["entries"] if e.get("pending_condense"))
        if n:
            notes.append("%d description(s) condensed at %s (--exact condenses now)" % (n, pv.get("send_at") or "20:00"))
        if notes:
            print("\n(" + "; ".join(notes) + ")")
        return 0
    lock = Lock()
    if not lock.acquire_wait():
        print("agent busy; try again")
        return 1
    a = None
    try:
        a = Agent(force=True)
        a.lock = lock
        if cmd == "worklog-send":
            sh = a.jwl.run_day(pos[0], "correction" if "--correction" in args else "resend")
            print(json.dumps({k: sh.get(k) for k in ("status", "slack_ts", "last_error", "attempts")}, indent=1))
            print((sh.get("versions") or [{}])[-1].get("text"))
        elif cmd == "slack-discover":
            email = pos[0] if pos else slack_email(a.cfg)
            r = slack.discover(a.cfg, email)
            print(json.dumps(r, indent=1))
            if r.get("self_user_id") and r.get("send_tool"):
                a.cfg.setdefault("jira_worklog", {}).setdefault("slack", {}).update(
                    self_user_id=r["self_user_id"], send_tool=r["send_tool"], mode=r["mode"], tools=r["tools"])
                common.save_config(a.cfg, base=a.cfg_base)
        elif cmd == "jira-card":
            for k in pos:
                rec = mcpjobs.jira_card(k, a.cfg, a.health)
                a.jobs.apply_card(k, rec)
                print(json.dumps({"key": k, "card": rec.get("card"), "error": rec.get("error")}, indent=1))
        elif cmd == "schema-card":
            saved, res = mcpjobs.schema_cards(pos, a.cfg, a.health)
            print("\n".join(saved), "\ntokens in/out: %s/%s" % (res["input_tokens"], res["output_tokens"]))
        elif cmd == "qa-trace":
            print(a.jobs.qa_traces(common.workday(common.now(), a.cfg), tickets=pos, force=True), "trace(s)")
        elif cmd == "link-map":
            print(a.jobs.link_map(common.workday(common.now(), a.cfg)))
        elif cmd == "mcp-ensure":
            mcpjobs.ensure_files(a.cfg)
            slack.ensure_config(a.cfg)
            from . import envmap
            print(json.dumps(envmap.build(a.cfg), indent=1))
        a.store.save()
        render.render_all(a.store, a.cfg, a.health, days=a.store.dirty_days, tickets=a.store.dirty_tickets)
        return 0
    except mcpjobs.JobError as e:
        print("skipped: %s" % e)
        return 3
    except LockLost as e:
        a = None  # another run owns the state now
        print("stopped: %s" % e)
        return 1
    finally:
        if a:
            save_state(a)
        lock.release()


def ensure_dashboard():
    """Start the read-only dashboard if it isn't running (respects dashboard.autostart / CHITRAGUPTA_DASHBOARD=0).
    Verifies the active build outside the tick lock; never raises."""
    try:
        from . import dashboard
        dashboard.ensure()
    except Exception as e:  # noqa: BLE001
        common.log("agent", "dashboard ensure failed: %s" % e)


def cmd_loop(max_ticks=None, interval=None, sleep=time.sleep):
    """Fallback launcher (Startup folder): tick every 5 minutes. Only one loop runs: a second one exits at once."""
    loop = Lock("loop.lock")
    if not loop.acquire():
        print("an agent loop is already running")
        return 0
    interval = LOOP_INTERVAL_S if interval is None else interval
    try:
        n = 0
        while max_ticks is None or n < max_ticks:
            if not loop.held():
                break
            loop.refresh()
            # Wait for exactly one hidden child. The child owns the tick lock and dashboard ensure,
            # reads PAUSED as usual and imports the active generation anew at each boundary.
            from .safety import commands
            cfg = common.load_config()
            argv = common.self_command("agent", "tick", "--from-task", cfg=cfg, windowless=True)
            rc, _, _ = commands.run(argv, "self", timeout=None, cfg=cfg)
            if rc:
                common.log("agent", "loop tick returned %s" % rc)
            n += 1
            if max_ticks is None or n < max_ticks:
                sleep(interval)
        return 0
    finally:
        loop.release()


def main(argv):
    try:
        return _main(argv)
    except (LockUnavailable, LockLost, common.Unreadable) as e:  # a plain reason instead of a traceback
        common.log("agent", "%s not run: %s" % (argv[0] if argv else "tick", e))
        print("not run: %s" % e, file=sys.stderr)
        return 1


def _main(argv):
    cmd = argv[0] if argv else "tick"
    if cmd in ("worklog-show", "worklog-send", "slack-discover", "jira-card", "schema-card", "qa-trace", "link-map",
               "mcp-ensure"):
        return cmd_worklog(cmd, argv[1:])
    if cmd in ("db-trace", "db-discover"):  # explicit database jobs: the record trace runner, queued metadata reads
        from . import dbtrace
        return dbtrace.agent_main(cmd, argv[1:])
    if cmd == "companion-job":  # one explicit Companion plan job; never holds the agent lock across the model call
        from . import companionjobs
        return companionjobs.agent_main(argv[1:])
    if cmd == "tick":
        rc = cmd_tick(force="--force" in argv)
        if "--from-task" in argv:  # the scheduled task (logon + every 5 min) also keeps the dashboard up
            ensure_dashboard()
        return rc
    if cmd == "loop":
        return cmd_loop()
    if cmd == "render":
        cmd_render("--all" in argv)
        return 0
    if cmd == "rebuild":
        from . import rebuild
        return rebuild.main(argv[1:])
    if cmd == "backfill-upgrade01":
        return cmd_backfill("--no-llm" not in argv, [a for a in argv[1:] if not a.startswith("--")])
    if cmd == "status":
        print(json.dumps(common.read_json(common.wl("health.json")), indent=2))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass  # pythonw has no console
    sys.exit(main(sys.argv[1:]))
