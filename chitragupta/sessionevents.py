"""Read and attribute raw session events. The tick owns checkpoints, retries and durable state."""
import io
import json
import os
import re

from . import common, sessionproof, supersede


BLOCK_GAP_MIN = 20  # the old block model (blocks_minutes), kept for reference


# --------------------------------------------------------------------------- raw reading

def read_lines(path, start, end=None, *, base=None, stats=None):
    """Complete JSON lines of a raw file between byte offsets, each tagged with its 1-based line number in the file
    ("_ln", the item "ref" an extraction points at). Returns (events, new_offset)."""
    try:
        with open(path, "rb") as f:
            # Line references keep their original numbering, without reading the
            # already-checkpointed prefix into one large object.
            if base is not None:
                f.seek(start)
                return _read_stream(f, start, end, base, stats)
            remaining, base = start, 0
            while remaining > 0:
                buf = f.read(min(65536, remaining))
                if not buf:
                    return [], start
                remaining -= len(buf)
                base += buf.count(b"\n")
            return _read_stream(f, start, end, base, stats)
    except OSError:
        if stats is not None:
            stats["unreadable"] = True
        return [], start


def parse_lines(data, base=0):
    """Parse a snapshot with the same complete-line and offset rules as a file."""
    return _read_stream(io.BytesIO(data), 0, None, base)


def _read_stream(stream, offset, end, number, stats=None):
    events = []
    while end is None or offset < end:
        raw = stream.readline(-1 if end is None else end - offset)
        if not raw.endswith(b"\n"):
            break
        offset += len(raw)
        number += 1
        if not raw.strip():
            continue
        try:
            event = json.loads(raw.decode("utf-8", "replace"))
        except (ValueError, RecursionError):
            event = None
        if valid_row(event):
            event["_ln"] = number
            events.append(event)
        elif stats is not None:
            stats["malformed"] = stats.get("malformed", 0) + 1
    if stats is not None:
        stats["lines"] = number
    return events, offset


def valid_row(row):
    if not isinstance(row, dict) or not isinstance(row.get("payload", {}), dict):
        return False
    if type(row.get("compared_through", 0)) is not int:
        return False
    if not all(row.get(k) is None or isinstance(row.get(k), str) for k in
               ("event", "ts", "cwd", "repo_root", "branch", "session_id", "event_id", "tool_use_id", "prompt_id")):
        return False
    payload = row.get("payload", {})
    args = payload.get("input", {})
    return (isinstance(args, dict) and all(isinstance(args.get(k, ""), str)
            for k in ("file_path", "content", "command")) and isinstance(payload.get("outcome", {}), dict)
            and all(isinstance(payload.get(k, ""), str) for k in ("tool", "prompt", "message")))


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


def attribute(events, prefixes, cfg=None, seed=(), *, context=None):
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

    def instant(e):
        # ISO text sorts by wall time, which reverses turns at an offset transition.
        at = common.parse_ts(e.get("ts")) if isinstance(e.get("ts"), str) else None
        return (at is not None, at)

    seeded = set()
    # Save step's state without message text. The caller checks the raw prefix,
    # scope, Jira parents, configuration and temporal order before reuse.
    state = {"turn": turn, "carry": carry, "own": own, "branch": own_branch,
             "previous": previous, "named": named, "explicit": explicit, "intent": intent,
             "began": began, "ctx": ctx}
    if context:
        for name, mapping in state.items():
            mapping.update(context[name])
        for sid, prior in list(previous.items()):
            previous[sid] = {k: common.parse_ts(v) if k in ("at", "answered") else v for k, v in prior.items()}
        for sid, (kind, refs) in list(intent.items()):
            intent[sid] = (kind, tuple(refs))
        cg.update(context["cg"])
        seeded.update(context["seeded"])
    for ev in sorted(seed or (), key=instant):
        step(ev)
    seeded.update(ev.get("session_id") for ev in seed or ())
    if not context:
        carry.clear()  # the previous work day's general carry stays there
    for ev in sorted(events, key=instant):
        step(ev)
    if context is not None:
        context.update(state, cg=sorted(cg), seeded=sorted(seeded))
        context["previous"] = {sid: {k: v.isoformat() if k in ("at", "answered") and v else v
                                     for k, v in prior.items()} for sid, prior in previous.items()}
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


def captured(evs, cfg, rule, keep_time=True):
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
            modes[where] = rule(where)
        mode = modes[where]
        if mode == "full":
            out.append(ev)
        elif mode == "time" and keep_time:
            row = {"ts": ev.get("ts"), "event": ev.get("event"), "session_id": ev.get("session_id"),
                   "source": ev.get("source"), "ticket": None, "_time": True}
            if "_ln" in ev:
                row["_ln"] = ev["_ln"]
            if ev.get("event") == "user-prompt":  # what common.time_row_ticket keeps, from the full row
                t, src, wi = prompt_facts(ev, cfg.get("ticket_prefixes") or [], cfg)
                row["ticket"] = t
                if t:
                    row["ticket_src"] = src
                if wi[0]:
                    row["intent"] = [wi[0], wi[1], list(wi[2])]
                if common.is_cg_command((ev.get("payload") or {}).get("prompt")):
                    row["_cg"] = True
            out.append(row)
    return out

def dedupe_recovered(evs):
    from .eventproof import distinct
    return distinct(evs)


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
    return bool(e.get("_ln") and e["_ln"] <= int(rs.get("ln") or 0) and at and t and
                (t < at or t == at and e["_ln"] < int(rs.get("first_line") or 0)))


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
