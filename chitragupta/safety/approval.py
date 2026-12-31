"""Two independent approvals for adding a Jira worklog (safety rule 6). The dashboard has an opt-in, single-entry
confirmation kept in memory. The CLI always requires a typed `/cg:worklog-post <day> <hash>` (or range) command.

Three steps, in three processes, each keyed on something only Claude Code supplies:

  1. typed   UserPromptExpansion (synchronous, `hook cg-expand`; Claude Code runs it only for a command you type)
             records the prompt's `prompt_id` in the session's /cg: mark (safety.hook.expand), with the command name
             and, for worklog-post, the arguments you typed.
  2. arm     the session guard (PreToolUse, `safety session`) sees the `prompt_id` of the turn each tool call belongs
             to. A helper call `run.py cli worklog post …` passes only in the turn of that recorded worklog-post
             prompt and only with exactly the typed arguments; it then writes a one-use go ticket
             (.worklog/cache/jira-post/go-<session>.json). In any other turn the guard doesn't act, so no ticket.
  3. consume the post itself (jirapost.post, from `cli worklog post`) needs a fresh go ticket (GO_TTL_S) with the same
             arguments whose prompt is still the session's current worklog-post mark, and claims that prompt once
             (an exclusive used-<prompt> marker): one typed command, one post run.

A model that is told "ok, post it" in chat is in a turn you didn't start with the post command: no go ticket, no post.
The draft hash in the typed arguments ties the approval to the exact draft you reviewed (jirapost checks it again).
Every refusal is logged to security.log (layer `approval`).
"""
import json
import os
import re
import secrets
import threading
import time

from .. import common

POST_COMMAND = "worklog-post"
GO_TTL_S = 120  # the go ticket is written right before the helper call runs
MARK_TTL_S = 30 * 60  # a typed post command older than this no longer approves anything
USED_KEEP_S = 7 * 24 * 3600
DAY = re.compile(r"^(?:\d{4}-\d{2}-\d{2}|today|yesterday)$")
HASH = re.compile(r"^[0-9a-f]{12}$")
SESSION_ENV = "CLAUDE_CODE_SESSION_ID"  # set by Claude Code in the Bash tool's environment


# Dashboard confirmations never arm a CLI command. Only identifiers and digests live here, no draft text.
REVIEW_TTL_S = 300
_reviews = {}
_review_lock = threading.Lock()


def issue_review(day, draft_hash, entry, revision):
    """Called after the local editor validates and reads back the saved entry for the confirmation screen."""
    token = secrets.token_urlsafe(32)
    with _review_lock:
        now = time.monotonic()
        while _reviews and (len(_reviews) >= 64 or next(iter(_reviews.values()))[0] <= now):
            _reviews.pop(next(iter(_reviews)))
        _reviews[token] = (now + REVIEW_TTL_S, common.home(), day, draft_hash, entry, revision)
    return token


def take_review(token):
    """Claim once, under the agent lock. A restart, expiry or a changed data home needs another review."""
    with _review_lock:
        row = _reviews.pop(token, None)
    if row and row[0] > time.monotonic() and row[1] == common.home():
        return row[2:]
    return None


def _dir():
    return common.wl("cache", "jira-post")


def _sid(s):
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(s or ""))[:80]


def go_path(session_id):
    sid = _sid(session_id)
    return os.path.join(_dir(), "go-%s.json" % sid) if sid else None


def used_path(prompt_id):
    pid = _sid(prompt_id)
    return os.path.join(_dir(), "used-%s" % pid) if pid else None


def command_of(data):
    """The /cg: command name of a UserPromptExpansion input, without the `cg:` prefix ("worklog-post")."""
    name = str(data.get("command_name") or "").strip().lstrip("/")
    if not name:
        m = re.match(r"^\s*/(cg:[A-Za-z0-9_-]+)", str(data.get("prompt") or ""))
        name = m.group(1) if m else ""
    return name[3:] if name.startswith("cg:") else name


def typed_args(data):
    """The arguments typed after the command, as tokens (command_args, else the rest of the prompt)."""
    raw = data.get("command_args")
    if not isinstance(raw, str) or not raw.strip():
        m = re.match(r"^\s*/cg:[A-Za-z0-9_-]+(.*)$", str(data.get("prompt") or ""), re.S)
        raw = m.group(1) if m else ""
    return raw.split()[:12]


def mark_fields(data):
    """Extra fields for the /cg: mark (safety.hook.expand): the command, and for worklog-post the typed arguments
    and whether Claude Code reported a typed slash command of a plugin (absent fields are not held against it)."""
    cmd = command_of(data)
    out = {"command": cmd}
    if cmd == POST_COMMAND:
        out["args"] = typed_args(data)
        out["typed"] = data.get("expansion_type") in (None, "slash_command") and \
            data.get("command_source") in (None, "plugin")
    return out


def parse_post_args(tokens):
    """`<day> <hash>` or `--from <day> --to <day> <hash>` (flags in any order; a day is YYYY-MM-DD, today or
    yesterday; the hash is the 12 hex characters the draft shows) -> {"from", "to", "hash"}, else None."""
    toks = [str(t).strip() for t in (tokens or []) if str(t).strip()]
    frm = to = None
    pos = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in ("--from", "--to"):
            if i + 1 >= len(toks):
                return None
            if t == "--from":
                if frm is not None:
                    return None
                frm = toks[i + 1]
            else:
                if to is not None:
                    return None
                to = toks[i + 1]
            i += 2
            continue
        if t.startswith("-"):
            return None
        pos.append(t)
        i += 1
    if frm is None and to is None:
        if len(pos) != 2:
            return None
        frm = to = pos[0]
        h = pos[1]
    else:
        if frm is None or to is None or len(pos) != 1:
            return None
        h = pos[0]
    frm, to, h = frm.lower(), to.lower(), h.lower()
    if not (DAY.match(frm) and DAY.match(to) and HASH.match(h)):
        return None
    return {"from": frm, "to": to, "hash": h}


def is_post(helper_tokens):
    """True for a helper call that posts: `cli worklog post …`."""
    t = [str(x).lower() for x in (helper_tokens or [])[:3]]
    return t == ["cli", "worklog", "post"]


def _block(why, what):
    from . import log
    log.record("approval", why, what, "jira-worklog-post", "safety.approval")
    return why


NOT_TYPED = "in the CLI, a Jira worklog is posted only by the /cg:worklog-post command you type yourself"


def arm(data, helper_tokens, now=None):
    """The session guard, in a turn it already confirmed as the recorded /cg: prompt (safety.hook.cg_active): None
    when this helper post call is the typed worklog-post command's own call (then the go ticket is written), else
    the reason. Never raises."""
    try:
        from . import hook, paths
        mark = hook._read_mark(hook.mark_path(data.get("session_id")))
        if mark.get("command") != POST_COMMAND or mark.get("typed") is not True:
            return NOT_TYPED
        want = parse_post_args(mark.get("args"))
        if not want:
            return "the typed /cg:worklog-post command has no valid day and draft hash"
        got = parse_post_args(list(helper_tokens or [])[3:])
        if got != want:
            return "the post's arguments differ from the ones you typed"
        up = used_path(mark.get("prompt_id"))
        if up and os.path.exists(up):
            return "this /cg:worklog-post command already ran its post; type it again to post again"
        p = go_path(data.get("session_id"))
        if not p:
            return NOT_TYPED
        paths.write_text(p, json.dumps({"prompt_id": str(mark.get("prompt_id")), "session_id": str(data.get("session_id")),
                                        "args": want, "epoch": time.time() if now is None else now,
                                        "at": common.now_iso()}) + "\n", caller="safety.approval")
        return None
    except Exception as e:  # noqa: BLE001 — fail closed
        return "approval error (%s)" % type(e).__name__


def consume(args, session_id="", now=None):
    """The post run: (None, the go ticket) when a fresh go ticket for exactly `args` ({"from","to","hash"}) belongs to
    the session's current, typed worklog-post prompt; the prompt is claimed once and the ticket removed. Else
    (reason, None), logged. `session_id`: the caller's CLAUDE_CODE_SESSION_ID (then only that session's ticket
    counts); without it every session's ticket is looked at."""
    from . import hook, paths
    now = time.time() if now is None else now
    sid = session_id or ""
    what = "cli worklog post %s" % json.dumps(args, sort_keys=True)
    d = _dir()
    cands = [go_path(sid)] if sid else \
        [os.path.join(d, f) for f in (os.listdir(d) if os.path.isdir(d) else []) if re.match(r"^go-.+\.json$", f)]
    why = NOT_TYPED
    for p in cands:
        if not (p and os.path.exists(p)):
            continue
        go = common.read_json(p, {}) or {}
        epoch = go.get("epoch")
        if isinstance(epoch, bool) or not isinstance(epoch, (int, float)) or not (0 <= now - epoch <= GO_TTL_S):
            why = "the approval of the typed /cg:worklog-post command expired; type it again"
            continue
        if go.get("args") != args:
            why = "the post's arguments differ from the ones you typed"
            continue
        mark = hook._read_mark(hook.mark_path(go.get("session_id")))
        if mark.get("prompt_id") != go.get("prompt_id") or mark.get("command") != POST_COMMAND or \
                mark.get("typed") is not True or parse_post_args(mark.get("args")) != args:
            why = NOT_TYPED
            continue
        at = common.parse_ts(mark.get("at"))
        if at is None or (common.now() - at).total_seconds() > MARK_TTL_S:
            why = "the typed /cg:worklog-post command is too old; type it again"
            continue
        up = used_path(go.get("prompt_id"))
        try:
            common.ensure_dir(d)
            os.close(paths.create_exclusive(up, caller="safety.approval"))
        except FileExistsError:
            why = "this /cg:worklog-post command already ran its post; type it again to post again"
            continue
        try:
            paths.delete(p, caller="safety.approval")
        except OSError:
            pass
        _prune(d, now)
        return None, go
    return _block(why, what), None


def _prune(d, now):
    for f in os.listdir(d) if os.path.isdir(d) else []:
        p = os.path.join(d, f)
        try:
            if f.startswith("used-") and now - os.path.getmtime(p) > USED_KEEP_S:
                from . import paths
                paths.delete(p, caller="safety.approval")
        except OSError:
            pass
