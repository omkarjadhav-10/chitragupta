"""Session hooks: append one redacted JSON line per event to .worklog/raw/<work-day>/<session_id>.jsonl.

Usage through the plugin launcher in hooks/hooks.json:
    bin/cg-hook hook session-start      (sync; may print SessionStart context)
    bin/cg-hook hook codex|gemini|event (opt-in coding assistant adapters)
    bin/cg-hook hook cg-expand          (sync UserPromptExpansion for /cg: commands; prints nothing)
    bin/cg-hook hook user-prompt|post-tool|tool-failure|stop|session-end   (async)

Rules: never call claude, only print hook responses, always exit 0.
Until setup has run (plugin.is_set_up), SessionStart prints one "not set up" line and every other event exits
without writing anything. Once set up, SessionStart also starts the detached maintenance process (plugin.py).
"""
import json
import os
import re
import sys
import time

_T0 = time.perf_counter()

LIMITS = {"prompt": 4000, "message": 12000, "command": 2000, "http_command": 20000, "mcp": 4000}


_STDIN = []


def _read_stdin():
    """The hook input (read once; later calls get the same dict)."""
    if _STDIN:
        return _STDIN[0]
    stream = sys.stdin
    data = {}
    if stream is not None:
        try:
            raw = stream.buffer.read() if hasattr(stream, "buffer") else stream.read().encode("utf-8")
            data = json.loads(raw.decode("utf-8-sig") or "{}")
        except Exception:
            data = {}
    _STDIN.append(data if isinstance(data, dict) else {})
    return _STDIN[0]


def _cg_mark(event):
    """Safety: `cg-expand` (synchronous UserPromptExpansion, matched to the /cg: command names) records which prompt is
    a /cg: command; Stop tidies that prompt's mark. Independent of pause and capture scope; the in-session guard
    (chitragupta.safety.hook) reads it."""
    try:
        from .safety import hook as safety_hook
        inp = _read_stdin()
        if event == "cg-expand":
            safety_hook.expand(inp)
        elif event == "stop":
            safety_hook.clear(inp.get("session_id"), inp.get("prompt_id"))
    except Exception:  # noqa: BLE001 — a hook must never fail
        pass


def _key_input(tool, ti, common, redact, repo_root=None):
    """The part of a tool call that says what was done. Tool output is never stored; for HTTP commands only
    the status codes and a key-only skeleton of the response are kept (see _outcome)."""
    ti = ti if isinstance(ti, dict) else {}
    t = common.truncate
    if tool in ("Bash", "PowerShell"):
        cmd = str(ti.get("command", ""))
        lim = LIMITS["http_command"] if _is_http(cmd) else LIMITS["command"]
        return {"command": redact(t(cmd, lim)),
                "description": redact(t(str(ti.get("description", "") or ""), 200))}
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit", "Read"):
        out = {"file_path": ti.get("file_path") or ti.get("notebook_path") or ""}
        if tool == "Read" and ti.get("offset"):
            out["offset"] = ti.get("offset")
        if tool in ("Write", "Edit", "MultiEdit"):
            from . import capture
            if capture.want_content(out["file_path"], repo_root):
                c = capture.file_content(tool, ti, redact, t)
                if c:
                    out["content"] = c
                    out["content_mode"] = "full" if tool == "Write" else "edit"
        return out
    if tool == "WebFetch":
        return {"url": redact(str(ti.get("url", "")))}
    if tool == "Artifact":
        return {"file_path": ti.get("file_path") or "", "url": ti.get("url") or "", "title": redact(str(ti.get("title") or "")),
                "action": ti.get("action") or "publish"}
    if tool.startswith("mcp__"):
        try:
            s = json.dumps(ti, ensure_ascii=False)
        except (TypeError, ValueError):
            s = str(ti)
        return {"arguments": redact(t(s, LIMITS["mcp"]))}
    return {}


def _time_only(event, inp, cfg, common, cwd=None):
    """Sessions inside the worklog folder or in the home folder itself: time only (timestamp + ticket mentioned),
    never content. Home-folder rows carry where="home": their untagged time still counts toward the day."""
    if event not in ("user-prompt", "post-tool", "stop"):
        return
    sid = str(inp.get("session_id") or "unknown").replace("/", "_").replace("\\", "_")
    ev = {"ts": common.now_iso(), "event": event, "session_id": sid, "source": "time-only", "ticket": None}
    if event == "user-prompt":  # the ticket, its source and the worklog intent, never the text
        ev.update(common.time_row_ticket(str(inp.get("user_prompt") or inp.get("prompt") or ""),
                                  cfg.get("ticket_prefixes") or [], cfg))
    if common.is_home_folder(cwd):
        ev["where"] = "home"
    common.append_line(common.wl("raw", common.workday(common.now(), cfg), "time", sid + ".jsonl"), json.dumps(ev))


def _qa_env(tool, ti, cfg, common):
    """'qa' (or another allowed env) when this call only touches allowed-environment hosts or the worklog bruno/ folder."""
    ti = ti if isinstance(ti, dict) else {}
    from . import envmap
    if tool in ("Bash", "PowerShell"):
        cmd = str(ti.get("command", ""))
        env = envmap.env_of_text(cmd) if _is_http(cmd) else None
    elif tool in ("Write", "Edit", "MultiEdit"):
        fp = str(ti.get("file_path") or "")
        if fp and common.path_within(fp, common.hp("bruno")) and not fp.replace("\\", "/").lower().endswith("/.env"):
            return "qa"
        env = envmap.env_of_text(str(ti.get("content") or ti.get("new_string") or "")[:20000])
    else:
        return None
    return env if env and envmap.allowed(env, cfg) else None


def _is_http(cmd):
    if not cmd or not any(w in cmd for w in ("curl", "Invoke-", "irm ", "iwr ", "wget", "http ", "https ")):
        return False
    from . import apicalls
    return apicalls.is_http_command(cmd)


def _observed_head(cmd, repo_root):
    """The HEAD commit seen after a simple test command returned (file reads only), or None. Never raises."""
    try:
        from . import common, testruns
        return common.read_head(repo_root) if repo_root and testruns.simple_command(cmd) else None
    except Exception:  # noqa: BLE001  (fail open: the test outcome is kept without it)
        return None


def _outcome(tool, ti, resp, cwd, redact, repo_root=None, *, tests_only=False):
    """Outcome facts kept from tool_response: HTTP status + response key skeleton, artifact share links, a test run's
    status and pass/fail counts (numbers only) and, for a simple test command, the HEAD observed after it."""
    ti = ti if isinstance(ti, dict) else {}
    from . import capture
    if not tests_only and tool in ("Bash", "PowerShell") and _is_http(str(ti.get("command", ""))):
        return {"http": capture.http_capture(str(ti.get("command", "")), resp, cwd, redact,
                                             keep_body=getattr(redact, "keywords", {}).get("mode") == "secrets")}
    if tool == "Artifact":
        links = capture.artifact_links(resp)
        return {"artifact_links": links} if links else {}
    if tool in ("Bash", "PowerShell"):
        from . import testruns
        if testruns.is_test_command(str(ti.get("command", ""))):
            out = testruns.outcome(resp)
            head = _observed_head(str(ti.get("command", "")), repo_root)
            if head:
                out["head"] = head
            return {"test": out}
    if not tests_only and tool in ("Bash", "PowerShell") and _PR_CREATE.search(str(ti.get("command", ""))):
        from . import gittrack  # PR link only: nothing else from the output is kept
        r = resp if isinstance(resp, dict) else {"stdout": str(resp or "")}
        urls = gittrack.pr_urls("%s\n%s" % (r.get("stdout") or "", r.get("stderr") or ""))
        return {"pr_urls": urls[:3]} if urls else {}
    return {}


_PR_CREATE = re.compile(r"\b(?:gh\s+pr\s+create|glab\s+mr\s+create|az\s+repos\s+pr\s+create)\b")


def _session_start_output(cfg, common, ev, inp):
    parts = []
    health = common.read_json(common.wl("health.json"))
    warn = _health_warning(health, common)
    ticket = ev.get("ticket")
    ctx = ""
    if ticket:
        cpath = common.wl("cache", "context", ticket + ".md")
        ctx = common.read_text(cpath).strip()
        if ctx:
            try:
                age = int(max(0, time.time() - os.path.getmtime(cpath)) // 60)
                ctx += "\n(Cached worklog context, written %s ago by the background tick; /cg:check %s refreshes it.)" % (
                    "%d min" % age if age < 120 else "%d h" % (age // 60), ticket)
            except OSError:
                pass
            parts.append(ctx)
    try:  # the developer profile line: written by the tick (profile.context_text), only read here
        # Honour an opt-out even before the next tick clears the old cached line.
        enabled = (cfg.get("profile") or {}).get("session_context", True)
        prof = common.read_text(common.wl("cache", "profile-context.md")).strip() if enabled else ""
    except Exception:
        prof = ""
    if prof:
        parts.append(prof[:800])
    if warn:
        parts.append(warn)
    try:
        from . import plugin
        reminder = plugin.mcp_reminder()
    except Exception:
        reminder = ""
    if reminder:
        parts.append(reminder)
    out = {"hookEventName": "SessionStart"}
    if parts:
        out["additionalContext"] = common.truncate("\n\n".join(parts), 9500)
    if ticket and not inp.get("session_title"):
        repo = os.path.basename(ev.get("repo_root") or "") or os.path.basename(ev.get("cwd") or "")
        out["sessionTitle"] = "%s · %s" % (ticket, repo) if repo else ticket
    if len(out) > 1:
        sys.stdout.write(json.dumps({"hookSpecificOutput": out}, ensure_ascii=True))
        sys.stdout.flush()
        if parts:
            from . import contextbudget
            contextbudget.hint(cfg, "session_start", out["additionalContext"], [ticket] if ctx else [])


def _health_warning(health, common):
    """One factual line, only when something is wrong."""
    msgs = list(health.get("warnings") or [])
    try:
        from . import ticklog
        stale = ticklog.stale_warning(health)  # events in the last hour, no good run for 30 min
    except Exception:  # noqa: BLE001 - a warning must never break SessionStart
        stale = ""
    last_ok = common.parse_ts(health.get("last_tick_ok"))
    if stale:
        msgs.append(stale)
    elif last_ok and (common.now() - last_ok).total_seconds() > 2 * 3600:
        msgs.append("Worklog recorder status: no successful background run since %s."
                    % last_ok.strftime("%Y-%m-%d %H:%M"))
    return " ".join(msgs[:3])


def main():
    from . import common
    if common.internal():
        return
    event = sys.argv[1] if len(sys.argv) > 1 else "unknown"
    from . import plugin
    if not plugin.is_set_up():
        if event == "session-start":
            plugin.write_not_set_up()
        return
    if event in ("codex", "gemini", "event"):
        # A separate ingress. Only Claude Code may mark commands, clear the guard or start maintenance.
        from . import assistants
        assistants.run(event, _record)
        return
    if event == "pre-tool":  # the branch guard: never records anything
        from . import guard
        guard.main(_read_stdin())
        if common.env("HOOK_TIMING"):
            common.log("hook-timing", "%s %.1fms" % (event, (time.perf_counter() - _T0) * 1000))
        return
    if event == "cg-expand":  # the /cg: prompt mark: never records anything else, prints nothing
        _cg_mark(event)
        return
    if event == "stop":
        _cg_mark(event)
    try:
        _capture(event, common)
    finally:
        if event == "session-start":
            plugin.after_session_start()


def _debug(event, inp, payload, cfg, current, repo):
    """Debugging is optional. Never log diagnostic text or interfere with capture."""
    try:
        from . import debugging
        response = debugging.suggest(event, inp, payload, cfg, current, repo)
        if response and sys.stdout:
            sys.stdout.write(json.dumps(response, ensure_ascii=True) + "\n")
            sys.stdout.flush()
    except Exception:  # noqa: BLE001 - fail open even if history is damaged
        pass


def _capture(event, common):
    if os.path.exists(common.wl("PAUSED")):
        return
    inp = _read_stdin()
    cfg = common.load_config()
    ev = _record(event, inp, cfg, common)
    if not ev:
        return
    payload = ev["payload"]
    if event == "session-start":
        _session_start_output(cfg, common, ev, inp)
    elif event == "post-tool":
        command = payload["input"].get("command", "")
        if payload["tool"].startswith("mcp__plugin_cg_chitragupta__") or "cg-hook" in command or "run.py" in command:
            from . import contextbudget
            contextbudget.post_tool(cfg, inp)
    if event == "user-prompt" or (event == "post-tool" and payload["tool"] in ("Bash", "PowerShell")):
        _debug(event, inp, payload, cfg, ev["ticket"], ev["repo_root"])
    if common.env("HOOK_TIMING"):
        common.log("hook-timing", "%s %.1fms" % (event, (time.perf_counter() - _T0) * 1000))


def _record(event, inp, cfg, common, *, mode=None, external=False):
    """Apply the shared scope, redaction and attribution rules. Only full capture may drive recall."""
    cwd = inp.get("cwd") or os.getcwd()
    mode = mode or common.capture_mode(cwd, cfg)  # the same rules the transcript safety net applies
    if mode == "time":
        _time_only(event, inp, cfg, common, cwd)
        return
    if mode != "full":
        return
    repo_root = common.find_repo_root(cwd)
    from .redact import redact

    sid = str(inp.get("session_id") or "unknown").replace("/", "_").replace("\\", "_")
    branch = common.read_branch(repo_root)
    prefixes = cfg.get("ticket_prefixes") or []
    pt = ps = None  # the prompt's ticket; the hook keeps no turn memory (the engine recomputes each turn)
    extra = {}

    if event == "tool-failure":
        # Never append a raw event for a failed tool. Its input may describe an
        # edit that didn't happen, and its error may include sensitive output.
        _debug(event, inp, {}, cfg, common.work_branch_ticket(branch, cfg, repo_root), repo_root)
        return

    payload = {}
    if event == "session-start":
        payload = {"source": inp.get("source"), "model": inp.get("model"),
                   "session_title": inp.get("session_title")}
    elif event == "user-prompt":
        prompt = str(inp.get("user_prompt") or inp.get("prompt") or "")
        kept = common.truncate_prompt(prompt, LIMITS["prompt"])  # head and tail: the words after a paste survive
        payload = {"prompt": redact(kept)}
        if not common.is_cg_command(prompt):  # a /cg: command is a lookup, never a ticket selection
            pt, ps = common.prompt_ticket(prompt, prefixes, cfg,
                                          branch_ticket=common.work_branch_ticket(branch, cfg, repo_root))
            if kept != prompt:  # what the stored text lost, read from the whole prompt (agent.prompt_facts)
                wi = common.worklog_intent(prompt, prefixes, cfg)
                extra["intent"] = [wi[0], wi[1], list(wi[2])] if wi[0] else None
    elif event == "post-tool":
        tool = str(inp.get("tool_name") or "")
        env = None if external else _qa_env(tool, inp.get("tool_input"), cfg, common)
        if env:  # QA data may stay literal locally: secrets-only masking for this call
            import functools
            redact = functools.partial(redact, mode="secrets")
        payload = {"tool": tool, "input": _key_input(tool, inp.get("tool_input"), common, redact, repo_root)}
        if env:
            payload["env"] = env
        try:
            # External tool results contribute only test counts. Never follow request body files from their input.
            oc = _outcome(tool, inp.get("tool_input"), inp.get("tool_response"), cwd, redact, repo_root,
                          tests_only=external)
        except Exception:
            oc = {}
        if oc:
            payload["outcome"] = oc
    elif event == "stop":
        msg = inp.get("last_assistant_message") or ""
        if isinstance(msg, (list, dict)):
            msg = json.dumps(msg, ensure_ascii=False)
        msg = str(msg)
        payload = {"message": redact(common.truncate(msg, LIMITS["message"]))}
        if "worklog-" in msg:
            from . import blocks
            found, total = [], 0
            for kind, raw, _ in blocks.find(msg):
                if total + len(raw) <= blocks.MAX_BLOCKS_CHARS:
                    found.append({"kind": kind, "text": redact(raw)})
                    total += len(raw)
            if found:  # complete blocks survive even when the message itself is truncated
                payload["blocks"] = found
    elif event == "session-end":
        payload = {"reason": inp.get("reason")}

    ticket, src = common.ticket_for_turn(cfg, pt, ps, branch, repo_root)
    ts = common.now_iso()
    ev = {
        "ts": ts, "event": event, "session_id": sid, "source": "hook",
        "transcript_path": inp.get("transcript_path"), "cwd": cwd, "repo_root": repo_root,
        "branch": branch, "ticket": ticket, "ticket_src": src, "agent_type": inp.get("agent_type"),
        "payload": payload,
    }
    from . import eventproof
    ev.update(extra, processing_version=1, captured_at=ts, capture_mode="full")
    ev.update(eventproof.metadata(inp))
    if event == "post-tool":
        ev["execution"] = eventproof.outcome(inp, inp.get("tool_response"))
        if ev["execution"] != "successful":
            # A failed runner is useful evidence. Never persist a rejected edit or a failed query.
            test = (payload.get("outcome") or {}).get("test")
            # A wrapper error with a successful runner is ambiguous. Preserve the
            # existing diagnostic check and do not turn it into a failed test.
            if not test or test.get("status") == "passed":
                if not external and payload["tool"] in ("Bash", "PowerShell"):
                    _debug(event, inp, payload, cfg, ticket, repo_root)
                return
            test["status"] = "interrupted" if ev["execution"] == "cancelled" else "failed"
    key = eventproof.identity(ev)
    if key:
        ev["event_id"] = key
    day = common.workday(common.now(), cfg)
    common.append_line(common.wl("raw", day, sid + ".jsonl"), json.dumps(ev, ensure_ascii=False))
    return ev


if __name__ == "__main__":
    try:
        main()
    except BaseException as e:  # noqa: never break the session
        try:
            import traceback
            from . import common as _common
            from . import plugin as _plugin
            if not _plugin.is_set_up():
                raise SystemExit  # nothing is written before setup
            from .safety import paths as _paths
            _paths.append_text(_common.wl("logs", "hook-errors.log"), "%s %s %s\n" % (
                time.strftime("%Y-%m-%dT%H:%M:%S"), sys.argv[1:], traceback.format_exc().replace("\n", " | ")))
        except BaseException:
            pass
    os._exit(0)
