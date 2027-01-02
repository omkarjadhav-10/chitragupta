"""Read eligible Claude records in bounded pages. Cursor publication belongs to the agent."""
import collections
import copy
import hashlib
import json
import os
import time

from . import common, eventproof, sources
from .redact import redact

MAX_LINE = 4 * 1024 * 1024
PAGE = 8 * 1024 * 1024
PENDING = 128
MAX_RECORDS = 2000
GRACE = 180


class DamagedPauses(common.Unreadable):
    """The pause marker was read, but its times make no sense."""


def _pauses():
    """Old single timestamps mean 'exclude everything up to here'."""
    periods = []
    for line in common.read_text(common.wl("capture-resumed"), strict=True).splitlines():
        parts = line.split()
        values = [common.parse_ts(v) for v in parts]
        if len(parts) not in (1, 2) or not all(values) or values[0] > values[-1]:
            raise DamagedPauses("capture resume time is damaged")
        periods.append((values[0] if len(values) == 2 else None, values[-1]))
    return periods


def _known_pauses():
    """The pause intervals. When the marker is damaged nothing says which earlier work was private, so everything up to
    now is excluded and recovery goes on from here. A marker that can't be read now is left alone (Unreadable)."""
    try:
        return _pauses()
    except DamagedPauses:
        common.log("agent", "capture-resumed was damaged: recovery excludes everything before now")
        end = common.now()
        common.write_text(common.wl("capture-resumed"), end.isoformat() + "\n")
        return [(None, end)]


def resume():
    """Publish the exclusion before releasing PAUSED, including pauses between ticks."""
    periods = _known_pauses()
    start = common.parse_ts(common.read_text(common.wl("PAUSED"), strict=True).strip())
    end = common.now()
    periods.append((start if start and start <= end else None, end))
    if len(periods) > 64:
        periods = [(None, max(b for _, b in periods[:-63]))] + periods[-63:]
    common.write_text(common.wl("capture-resumed"), "".join(
        (a.isoformat() + " " if a else "") + b.isoformat() + "\n" for a, b in periods))


def permitted(at, pauses):
    return bool(at and not any((not a or a <= at) and at <= b for a, b in pauses))


def _boundary(stream, offset):
    stream.seek(max(0, offset - 256))
    return hashlib.sha256(stream.read(min(offset, 256))).hexdigest()


def _lines(stream, start, size, stats):
    stream.seek(start)
    for _ in range(MAX_RECORDS):
        pos = stream.tell()
        if pos >= size or pos - start >= PAGE:
            return
        raw = stream.readline(min(size - pos, MAX_LINE + 1))
        if len(raw) > MAX_LINE:
            while not raw.endswith(b"\n") and stream.tell() < size:
                raw = stream.readline(min(size - stream.tell(), 65536))
            if raw.endswith(b"\n"):
                stats["oversize"] += 1
                yield pos, stream.tell(), None, None
            continue
        if not raw.endswith(b"\n"):
            return
        try:
            rec = json.loads(raw)
            if not isinstance(rec, dict):
                raise ValueError()
        except (ValueError, RecursionError):
            stats["malformed"] += 1
            rec = None
        yield pos, stream.tell(), rec, raw


def _blocks(rec):
    msg = rec.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    return content if isinstance(content, list) else [{"type": "text", "text": content}]


def _base(rec, sid, pos, i):
    out = eventproof.metadata(rec)
    out.update(ts=rec["timestamp"], cwd=rec.get("cwd"), session_id=sid, block=i,
               branch=rec.get("gitBranch") if isinstance(rec.get("gitBranch"), str) else None,
               source="transcript", transcript_offset=pos, processing_version=1, capture_mode="full")
    return out


def _finish(ev):
    ev["event_id"] = eventproof.identity(ev) or eventproof.digest(
        [ev["session_id"], ev["transcript_offset"], ev["block"], ev["ts"], ev["event"], ev["payload"]])
    return ev


def _result(stream, ref, sid, block, rec, allowed, stats):
    """Re-read just the invocation. State holds a byte address and hash, never input or output."""
    pos, i, fingerprint = ref
    here = stream.tell()
    try:
        stream.seek(pos)
        raw = stream.readline(MAX_LINE + 1)
    finally:
        stream.seek(here)
    if hashlib.sha256(raw).hexdigest() != fingerprint:
        stats["unmatched"] += 1
        return
    use = json.loads(raw)
    b = _blocks(use)[i]
    if not allowed(use) or use.get("cwd") != rec.get("cwd") or b.get("id") != block.get("tool_use_id"):
        stats["excluded"] += 1
        return
    tool, ti = b.get("name"), b.get("input")
    if not isinstance(tool, str) or not isinstance(ti, dict):
        stats["malformed"] += 1
        return
    details = rec.get("toolUseResult")
    status = eventproof.result_status(block, details, tool)
    stats[status] += 1
    ki = sources._tool_key_input(tool, ti)
    if ki is None:
        return
    fp = ki.get("file_path")
    if fp is not None:
        if not isinstance(fp, str) or not fp or "\0" in fp:
            stats["malformed"] += 1
            return
        folder = os.path.dirname(os.path.abspath(os.path.join(use["cwd"], fp)))
        if not allowed(dict(use, cwd=folder)):
            stats["excluded"] += 1
            return
    ev = _base(use, sid, pos, i)
    ev.update(event="post-tool", execution=status, tool_use_id=b["id"], result_at=rec["timestamp"],
              payload={"tool": tool, "input": ki})
    rid = eventproof.identifier(rec.get("uuid"))
    if rid:
        ev["result_id"] = rid
    if tool in ("Bash", "PowerShell"):
        from . import hook, testruns
        cmd = ki["command"]
        text = sources._text_of(block.get("content"))[:64000]
        if testruns.is_test_command(cmd):
            response = dict(details) if isinstance(details, dict) else {}
            response.setdefault("stdout", text)
            test = testruns.outcome(response)
            if status != "successful":
                test["status"] = {"failed": "failed", "cancelled": "interrupted"}.get(status, "unknown")
            ev["payload"]["outcome"] = {"test": test}
        elif status == "successful" and hook._is_http(cmd):
            from . import apicalls
            # Do not re-open request body files or retain the response.
            ev["payload"]["outcome"] = {"http": {"statuses": apicalls.statuses(text)[:10]}}
        elif status == "successful" and hook._PR_CREATE.search(cmd):
            ev["payload"]["outcome"] = hook._outcome(tool, ti, text, use["cwd"], redact)
    # An inconclusive call is still activity. Its "unknown" execution keeps it from proving anything.
    if status in ("successful", "unknown") or ev["payload"].get("outcome", {}).get("test"):
        return _finish(ev)


def page(path, st, size, allowed, stats):
    sid = st["sid"]
    pending = st.setdefault("pending", {})
    out = []
    with open(path, "rb") as f:
        start = st["offset"]
        if size < start or st.get("anchor") and _boundary(f, start) != st["anchor"]:
            stats["replaced"] += 1
            pending.clear()
            start = st["offset"] = 0
            st.pop("used", None)
            st.pop("paired", None)
            # Do not promote a previously excluded or time-only prefix on rotation.
            if st.get("restricted"):
                st["floor"] = max(st.get("floor", ""), st["restricted"])
        for pos, end, rec, raw in _lines(f, start, size, stats):
            st["offset"] = end
            if not rec or rec.get("type") not in ("user", "assistant"):
                continue
            if (rec.get("isMeta") or rec.get("isSidechain") or rec.get("isInternal")
                    or rec.get("sessionId") not in (None, sid) or not allowed(rec)):
                stats["excluded"] += 1
                stamp = rec.get("timestamp")
                at = common.parse_ts(stamp) if isinstance(stamp, str) else None
                if at:
                    st["restricted"] = max(st.get("restricted", ""), at.isoformat())
                continue
            blocks = _blocks(rec)
            if rec["type"] == "user":
                results = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_result"]
                if results:
                    for b in results:
                        ref = pending.pop(eventproof.digest(eventproof.identifier(b.get("tool_use_id"))), None)
                        if ref is None:
                            stats["unmatched"] += 1
                            continue
                        ev = _result(f, ref, sid, b, rec, allowed, stats)
                        if ev:
                            out.append(ev)
                txt = sources._text_of(blocks).strip()
                if txt and not txt.startswith(("<local-command", "<command-", "Caveat:", "<system-reminder")):
                    ev = _base(rec, sid, pos, 0)
                    ev.update(event="user-prompt", payload={"prompt": redact(common.truncate_prompt(txt, 4000))})
                    out.append(_finish(ev))
            else:
                for i, b in enumerate(blocks):
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_use":
                        key = eventproof.identifier(b.get("id"))
                        if not key:
                            stats["unmatched"] += 1
                            continue
                        if len(pending) >= PENDING:
                            pending.pop(next(iter(pending)))
                            stats["unmatched"] += 1
                        pending[eventproof.digest(key)] = [pos, i, hashlib.sha256(raw).hexdigest()]
                    elif b.get("type") == "text" and isinstance(b.get("text"), str) and b["text"].strip():
                        ev = _base(rec, sid, pos, i)
                        ev.update(event="stop", payload={"message": redact(common.truncate(b["text"], 12000))})
                        out.append(_finish(ev))
        st["anchor"] = _boundary(f, st["offset"])
    return out


def _seen(path, used, keys, signatures):
    from .sessionevents import valid_row
    matcher = eventproof.Matches(used)
    try:
        f = open(path, "rb")
    except FileNotFoundError:
        return matcher
    with f:
        for i, raw in enumerate(f, 1):
            try:
                r = json.loads(raw)
            except (ValueError, RecursionError):
                continue
            if not valid_row(r):
                continue
            r["_ln"] = i
            key = eventproof.identity(r)
            if r.get("source") == "transcript":
                if key in keys:
                    matcher.seen.add(key)
            else:
                matcher.hook_end = i
                if key in keys or eventproof.signature(r) in signatures:
                    matcher.hook(r)
    return matcher


def _folder(a, cwd):
    """(mode, repo root) for a transcript folder. The folder a link leads to must allow the same capture. A link or a
    short Windows name is another name for one folder, so real paths are compared with real paths."""
    mode, repo = a._net_mode(cwd, common.wl("sandbox"))
    real, sandbox = os.path.realpath(cwd), os.path.realpath(common.wl("sandbox"))
    if not mode or common.path_within(real, sandbox):
        return None, None
    user_home = os.path.realpath(os.path.expanduser("~"))
    if (common.path_within(real, os.path.realpath(common.home()))
            or mode == "time" and common.norm_path(real) == common.norm_path(user_home)):
        return "time", None
    scope = a.cfg.get("capture_scope") or {}
    named = {k: [n for p in scope.get(k) or [] for n in (p, os.path.realpath(p))] for k in ("include_paths", "exclude_paths")}
    if a._net_mode(real, sandbox, dict(a.cfg, capture_scope=dict(scope, **named)))[0] != mode:
        return None, None
    return mode, repo


def _recover(a, path, size, st, cutoff, timed, stats, pauses):
    modes = {}
    sid = st["sid"]

    def allowed(rec):
        cwd, stamp = rec.get("cwd"), rec.get("timestamp")
        if not isinstance(cwd, str) or not os.path.isabs(cwd) or "\0" in cwd or not isinstance(stamp, str):
            return False
        at = common.parse_ts(stamp)
        if (not permitted(at, pauses) or cutoff and at <= cutoff
                or st.get("floor") and at <= common.parse_ts(st["floor"])):
            return False
        if cwd not in modes:
            modes[cwd] = _folder(a, cwd)
        if modes[cwd][0] == "time":
            st["restricted"] = max(st.get("restricted", ""), at.isoformat())
        return bool(modes[cwd][0])

    events = page(path, st, size, allowed, stats)
    keys = {eventproof.identity(e) for e in events}
    signatures = {eventproof.signature(e) for e in events}
    turn, carry, own = (None, None), None, None
    matches = {}
    for ev in events:
        mode, repo = modes[ev["cwd"]]
        stamp = common.parse_ts(ev["ts"])
        day = common.workday(stamp, a.cfg)
        ev["ts"] = stamp.isoformat(timespec="seconds")
        prompt = ev["payload"].get("prompt", "")
        if sid in timed and not st.get("timed"):
            # Old time-only rows carry no path or identity to prove an upgrade safe.
            stats["excluded"] += 1
            continue
        if mode == "time":
            row = {"ts": ev["ts"], "event": ev["event"], "session_id": sid, "source": "time-only", "ticket": None}
            if prompt:
                row.update(common.time_row_ticket(prompt, a.prefixes, a.cfg))
            if common.is_home_folder(ev["cwd"]):
                row["where"] = "home"
            dest = common.wl("raw", day, "time", sid + ".jsonl")
            st["timed"] = True
        else:
            dest = common.wl("raw", day, sid + ".jsonl")
            if day not in matches:
                matches[day] = _seen(dest, st.get("used", {}).get(day, []), keys, signatures)
            if prompt and not common.is_cg_command(prompt):
                turn = common.prompt_ticket(prompt, a.prefixes, a.cfg)
                carry = turn[0] or carry
            own = own or repo
            key = eventproof.identity(ev)
            if key in st.get("paired", {}):
                stats["duplicates"] += 1
                continue
            if not matches[day].recovered(ev):
                if matches[day].paired:
                    paired = st.setdefault("paired", {})
                    paired[key] = matches[day].paired
                    if len(paired) > 512:
                        paired.pop(next(iter(paired)))
                stats["matched"] += 1
                continue
            if matches[day].hook_end:
                ev["compared_through"] = matches[day].hook_end
            ev.update(transcript_path=path, repo_root=repo, agent_type=None, captured_at=common.now_iso())
            ev["ticket"], ev["ticket_src"] = common.ticket_for_turn(a.cfg, *turn, ev["branch"], repo, own, carry)
            row = ev
        a.owned()
        if os.path.exists(common.wl("PAUSED")):
            raise OSError("paused during recovery")
        common.append_line(dest, json.dumps(row, ensure_ascii=False))
        stats["recovered"] += 1
        st["captured"] = True
    used = st.get("used", {})
    used.update({day: sorted(m.used)[-512:] for day, m in matches.items() if m.used})
    if used:
        st["used"] = {k: used[k] for k in sorted(used)[-2:]}


def scan(a, paused):
    if common.internal():
        return
    states = a.state.setdefault("transcripts", {})
    recent = sources.list_recent_transcripts(48)
    first = not a.state.get("transcripts_baselined")
    if first:
        a.state["transcript_since"] = common.now().isoformat()
    pauses = _known_pauses()
    floor = common.parse_ts(a.state.get("transcript_since"))
    if a.state.get("transcript_since") and not floor:
        raise common.Unreadable("transcript baseline is damaged")
    stats = collections.Counter()
    timed = None
    for path, size, mtime in recent:
        key = common.norm_path(path)
        sid = os.path.splitext(os.path.basename(path))[0]
        if common.session_assistant(sid) != "claude" or os.path.islink(path):
            continue
        old = states.get(key) or {"sid": sid, "offset": 0}
        if paused and not first and os.path.exists(common.wl("PAUSED")):
            continue  # resume() publishes the interval, preserving unread pre-pause work
        if first or paused:
            states[key] = {"offset": size, "sid": sid, "mtime": mtime, "floor": common.now().isoformat()}
            continue
        if size == old.get("offset") and old.get("mtime", mtime) == mtime:
            continue
        now = time.time()
        if not old.get("offset") and not old.get("captured"):
            if now - old.setdefault("first_seen", min(mtime, now)) < GRACE:
                states[key] = old
                continue
        if not a.force and old.get("retry_at", 0) > now:
            stats["waiting"] += 1
            continue
        if timed is None:
            from .sessionevents import time_only_sids
            timed = time_only_sids()
        st = copy.deepcopy(old)
        known = (a.state.get("sessions") or {}).get(sid) or {}
        if key not in states and known.get("source") == "transcript":
            st["floor"] = known.get("last_event")
        cutoff = max((d for d in (floor, common.parse_ts(st.get("floor") or st.get("after"))) if d), default=None)
        try:
            _recover(a, path, size, st, cutoff, timed, stats, pauses)
        except (OSError, ValueError, RecursionError, OverflowError) as exc:
            old["attempts"] = min(8, old.get("attempts", 0) + 1)
            old["retry_at"] = now + min(21600, 150 * 2 ** old["attempts"])
            states[key] = old
            stats["failed_files"] += 1
            common.log("agent", "transcript recovery deferred (%s)" % type(exc).__name__)
            continue
        st.pop("attempts", None)
        st.pop("retry_at", None)
        st["mtime"] = mtime
        states[key] = st
        if a.time_up():
            break
    a.state["transcripts_baselined"] = True
    if stats["recovered"]:
        days = a.state.setdefault("safety_net_days", [])
        day = common.workday(common.now(), a.cfg)
        if day not in days:
            a.state["safety_net_days"] = (days + [day])[-10:]
    live = {common.norm_path(p) for p, _, _ in recent}
    for key in list(states):
        if key in live:
            continue
        try:
            age = time.time() - os.path.getmtime(key)
        except FileNotFoundError:
            del states[key]
            continue
        except OSError:
            continue
        if age > 7 * 86400:
            # Retain the byte cursor for resumes. Matching windows have expired.
            states[key].pop("paired", None)
            states[key].pop("used", None)
        if age > 30 * 86400:
            stats["unmatched"] += len(states[key].pop("pending", {}))
    stats["pending_tools"] = sum(len(s.get("pending") or {}) for s in states.values())
    a.health["reconciliation"] = dict(stats)
