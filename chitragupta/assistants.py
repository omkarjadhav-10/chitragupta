"""Opt-in Codex, Gemini CLI and JSON Lines adapters. See docs/assistants.md.

The versioned wire format is deliberately smaller than a raw event. Only the
shared recorder assigns a time, branch, ticket, capture mode and storage path.
"""
import hashlib
import json
import os
import re
import sys

from . import common, plugin

MAX_BYTES = 256 * 1024
MAX_FILES = 32
EVENTS = {
    "codex": {"SessionStart": "session-start", "UserPromptSubmit": "user-prompt",
              "PostToolUse": "post-tool", "Stop": "stop", "SessionEnd": "session-end"},
    "gemini": {"SessionStart": "session-start", "BeforeAgent": "user-prompt",
               "AfterTool": "post-tool", "AfterAgent": "stop", "SessionEnd": "session-end"},
}
TOOLS = {"run_shell_command": "Bash", "exec_command": "Bash", "read_file": "Read",
         "replace": "Edit", "write_file": "Write"}
PATCH_PATH = re.compile(r"^\*\*\* (Add File|Update File|Move to): ([^\r\n]+)", re.M)


def native_event(assistant, data):
    """Translate one native hook into v1. No transcript, history, instructions or permission fields."""
    event = EVENTS[assistant].get(data.get("hook_event_name"))
    if event == "session-start":
        payload = {"source": data.get("source"), "model": data.get("model")}
    elif event == "user-prompt":
        payload = {"prompt": data.get("prompt")}
    elif event == "post-tool":
        tool = data.get("tool_name")
        if assistant == "gemini" and isinstance(tool, str) and tool.startswith("mcp_") and not tool.startswith("mcp__"):
            tool = "mcp__" + tool[4:]
        payload = {"tool": tool, "input": data.get("tool_input"),
                   "response": data.get("tool_response")}
    elif event == "stop":
        key = "prompt_response" if assistant == "gemini" else "last_assistant_message"
        payload = {"message": data.get(key) if data.get(key) is not None else ""}
    elif event == "session-end":
        payload = {"reason": data.get("reason")}
    else:
        return {}
    from .eventproof import metadata
    return {"version": 1, "assistant": assistant, "event": event, "session_id": data.get("session_id"),
            **metadata(data),
            "cwd": data.get("cwd"), "payload": payload}


def _label(value):
    from .redact import redact
    return redact(value) if isinstance(value, str) and re.fullmatch(r"[\w./+-]{1,100}", value) else None


def _capture_mode(path, real, cfg):
    """Both the supplied directory and its destination must allow capture."""
    mode = common.capture_mode(path, cfg)
    if not mode:
        return None
    resolved = common.capture_mode(real, cfg) if real != path else mode
    if not resolved:
        return None
    # Windows realpath expands 8.3 names. Compare the destination with the expanded
    # data home too, even when the client already sent the long path.
    if common.path_within(real, os.path.realpath(common.home())):
        return "time"
    return mode if mode == resolved else None


def _file(tool, path, cwd, cfg):
    if not isinstance(path, str) or not path.strip() or len(path) > 4096 or "\x00" in path:
        return
    path = os.path.abspath(os.path.join(cwd, path))
    # A tool can work in a different folder. Never queue an artifact from an ignored tree.
    root = common.find_repo_root(cwd) or cwd
    try:
        if os.path.commonpath([root, path]) != root:
            return
        real = os.path.realpath(path)
        if real != path:
            base = os.path.realpath(root)
            if os.path.commonpath([base, real]) != base:
                return
        if _capture_mode(os.path.dirname(path), os.path.dirname(real), cfg) != "full":
            return
    except ValueError:  # different drives on Windows
        return
    yield {"tool_name": tool, "tool_input": {"file_path": path}}


def _tools(payload, cwd, cfg):
    """Project just the useful input. Patch bodies and tool output never become messages."""
    tool, args = payload.get("tool"), payload.get("input")
    if not isinstance(tool, str) or not isinstance(args, dict):
        return
    tool = TOOLS.get(tool, tool)
    response = payload.get("response")
    result = response if isinstance(response, dict) else {}
    from .eventproof import outcome
    if outcome(result) != "successful" and tool not in ("Bash", "PowerShell"):
        return
    cmd = args.get("command") or args.get("cmd")
    if tool in ("Bash", "PowerShell"):
        if not isinstance(cmd, str) or not cmd.strip() or len(cmd) > 20000:
            return
        if isinstance(response, str):
            result = {"stdout": response}
        elif "stdout" not in result:
            result = dict(result, stdout=result.get("llmContent") or result.get("output"))
        yield {"tool_name": tool, "tool_input": {"command": cmd}, "tool_response": result}
    elif result.get("exit_code") or result.get("exitCode") or result.get("interrupted"):
        return
    elif tool == "apply_patch" and isinstance(cmd, str):
        # Only successful edits can mark a proposed fix as applied.
        if not (result.get("success") is True or result.get("exit_code") == 0 or
                isinstance(response, str) and response.lstrip().startswith("Success")):
            return
        seen = set()
        for match in PATCH_PATH.finditer(cmd):
            action, path = match.groups()
            if path in seen:
                continue
            seen.add(path)
            yield from _file("Write" if action == "Add File" else "Edit", path, cwd, cfg)
            if len(seen) >= MAX_FILES:
                break
    elif tool in ("Read", "Edit", "Write"):
        yield from _file(tool, args.get("file_path") or args.get("path"), cwd, cfg)
    elif re.fullmatch(r"mcp__[a-zA-Z0-9_.-]{1,120}", tool):
        yield {"tool_name": tool, "tool_input": args}


def _fields(event, payload, cwd, cfg):
    if event == "session-start":
        yield {"source": _label(payload.get("source")), "model": _label(payload.get("model"))}
    elif event == "user-prompt" and isinstance(payload.get("prompt"), str) and payload["prompt"].strip():
        yield {"prompt": payload["prompt"]}
    elif event == "post-tool":
        yield from _tools(payload, cwd, cfg)
    elif event == "stop" and isinstance(payload.get("message"), str):
        yield {"last_assistant_message": payload["message"]}
    elif event == "session-end":
        yield {"reason": _label(payload.get("reason"))}


def capture(data, cfg, record):
    """Accept only v1 activity events, never guard, approval, maintenance or administrative actions."""
    version, assistant, sid = data.get("version"), data.get("assistant"), data.get("session_id")
    cwd, event, payload = data.get("cwd"), data.get("event"), data.get("payload", {})
    if (type(version) is not int or version != 1 or not isinstance(payload, dict)
            or not isinstance(assistant, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", assistant)
            or assistant in ("claude", "claude-code") or not isinstance(sid, str) or not sid.strip() or len(sid) > 512
            or not isinstance(cwd, str) or len(cwd) > 4096 or not os.path.isabs(cwd) or not os.path.isdir(cwd)):
        return ""
    cwd = os.path.abspath(cwd)
    mode = _capture_mode(cwd, os.path.realpath(cwd), cfg)
    if not mode:
        return ""
    # Short references display the first eight characters. Hash the pair before appending the label.
    session = hashlib.sha256((assistant + "\0" + sid).encode()).hexdigest()[:32] + "-cg-" + assistant
    if mode == "time" and event == "post-tool":
        # One time row, even for a multi-file edit. Do not inspect file paths or tool results.
        if isinstance(payload.get("tool"), str) and isinstance(payload.get("input"), dict):
            record(event, {"session_id": session, "cwd": cwd}, cfg, common, mode=mode, external=True)
        return ""
    for inp in _fields(event, payload, cwd, cfg):
        from .eventproof import metadata
        ids = metadata(data)
        # One patch can describe many files. Keep each file distinct.
        if payload.get("tool") == "apply_patch":
            ids.pop("tool_use_id", None)
            ids.pop("source_id", None)
        inp.update(session_id=session, cwd=cwd, agent_type="assistant:" + assistant, **ids)
        ev = record(event, inp, cfg, common, mode=mode, external=True)
        if not ev:
            break
        if ev["ticket"] and (event == "session-start" or ev["ticket_src"] == "prompt"):
            from . import hookrecall
            return hookrecall.context(ev, cfg)
    return ""


def _frames(stream, adapter):
    """Native hooks send a single JSON document. A custom producer can keep stdin open."""
    if adapter != "event":
        yield stream.read(MAX_BYTES + 1)
        return
    while line := stream.readline(MAX_BYTES + 1):
        if len(line) > MAX_BYTES:
            # Discard the rest of this line, never treating its tail as a fresh event.
            while line and not line.endswith(b"\n"):
                line = stream.readline(16384)
            yield b""
        else:
            yield line


def _reply(raw, adapter, cfg, record):
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict):
        return {}
    wire = data if adapter == "event" else native_event(adapter, data)
    context = capture(wire, cfg, record)
    if not context:
        return {}
    if adapter == "event":
        return {"context": context}
    out = {"additionalContext": context}
    if adapter == "codex":
        out["hookEventName"] = data["hook_event_name"]
    return {"hookSpecificOutput": out}


def run(adapter, record):
    """One response per frame. Reuse configuration without retaining previous events."""
    from . import redact
    config_stamp = cfg = None
    for raw in _frames(sys.stdin.buffer, adapter):
        reply = {}
        try:
            if raw and len(raw) <= MAX_BYTES and plugin.is_set_up() and not os.path.exists(common.wl("PAUSED")):
                info = os.stat(common.wl("config.json"))
                stamp = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
                if config_stamp != stamp:
                    cfg = common.load_config(strict=True)
                    redact._cfg_cache.clear()  # long-running streams must pick up new masking patterns
                    config_stamp = stamp
                reply = _reply(raw, adapter, cfg, record)
        except (ValueError, TypeError, RecursionError):
            pass  # malformed input must neither stop a stream nor leak data to logs
        except Exception as exc:  # noqa: BLE001 - fail open per event, even on storage errors
            common.log("hook-errors", "%s hook: %s" % (adapter, type(exc).__name__))
        if adapter == "event":
            common.trim_hook_caches()
        print(json.dumps(reply), flush=True)
