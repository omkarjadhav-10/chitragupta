"""Event identity and outcome rules. No I/O or model dependencies on the hook path."""
import hashlib
import json
import re


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r"[\w.:+-]{1,160}", value) else None


def metadata(data):
    out = {}
    for key, names in (("source_id", ("uuid", "event_id", "source_id")), ("prompt_id", ("prompt_id", "promptId")),
                       ("turn_id", ("turn_id", "turnId")), ("tool_use_id", ("tool_use_id",)),
                       ("parent_session_id", ("parent_session_id", "parentSessionId")),
                       ("agent_id", ("agent_id", "agentId"))):
        for name in names:
            value = identifier(data.get(name))
            if value:
                out[key] = value
                break
    return out


def outcome(*records):
    """Explicit negative results win even when a wrapper itself returned successfully."""
    failed = False
    for r in records:
        if isinstance(r, str) and _ERROR.match(r[:256].lstrip()):
            failed = True
        if not isinstance(r, dict):
            continue
        status = str(r.get("status") or "").lower()
        if (r.get("interrupted") or r.get("cancelled") or r.get("canceled") or r.get("is_interrupt")
                or status in ("cancelled", "interrupted", "canceled")):
            return "cancelled"
        text = r.get("content")
        if isinstance(text, str) and _ERROR.match(text[:256].lstrip()):
            failed = True
        if (r.get("is_error") or r.get("isError") or r.get("error") or r.get("success") is False
                or status in ("failed", "error", "denied", "rejected", "timeout", "failure")
                or any(r.get(k) not in (None, 0, "0") for k in
                       ("exit_code", "exitCode", "returncode", "return_code", "returnCode"))):
            failed = True
    return "failed" if failed else "successful"


_ERROR = re.compile(r"^(?:<tool_use_error>|error(?:\s*:|\s+executing)|permission denied|"
                    r"(?:command )?exit code\s*[:=]?\s*[1-9]|(?:the )?user (?:denied|rejected)|"
                    r"(?:operation|request) (?:cancelled|canceled|denied)|access denied)", re.I)


def result_status(block, details):
    """Absence of failure in an opaque result body is insufficient evidence."""
    content = block.get("content")
    parts = content if isinstance(content, list) else [content]
    status = outcome(block, details, *parts)
    if status != "successful":
        return status
    for part in parts:
        text = part.get("text") if isinstance(part, dict) else part
        if isinstance(text, str) and _ERROR.match(text[:256].lstrip()):
            return "failed"
    for value in (block, details, *parts):
        if isinstance(value, dict) and (value.get("is_error") is False or value.get("isError") is False
                or value.get("success") is True or value.get("status") in ("success", "completed")
                or any(value.get(k) in (0, "0") for k in ("exitCode", "exit_code", "returncode"))):
            return "successful"
    return "unknown"


def completed(e):
    """Legacy post-tool hooks indicate completion. Old transcript invocations have no result proof."""
    if e.get("event") != "post-tool":
        return False
    if "execution" in e:
        return e["execution"] == "successful"
    return e.get("source") != "transcript"


def native(e):
    kind = e.get("event")
    if kind == "post-tool":
        return e.get("tool_use_id")
    if kind == "user-prompt":
        return e.get("prompt_id") or e.get("turn_id")
    if kind == "stop" and e.get("prompt_id") and not e.get("source_id"):
        return (e["prompt_id"], digest((e.get("payload") or {}).get("message")))
    return None


def identity(e):
    """Only stable source evidence can deduplicate two deliveries from the same producer."""
    key = native(e)
    if key:
        return digest([e.get("session_id"), e.get("event"), key])
    if e.get("event_id"):
        return e["event_id"]
    if e.get("source_id"):
        return digest([e.get("session_id"), e.get("event"), e["source_id"], e.get("block", 0)])


def signature(e):
    from . import common
    p = e.get("payload") or {}
    if e.get("event") == "user-prompt":
        text = str(p.get("prompt") or "").strip()
        value = text[:500] if common.prompt_cut(text) else text
    elif e.get("event") == "stop":
        value = str(p.get("message") or "").strip()
    else:
        args = p.get("input") or {}
        value = [p.get("tool"), {k: v for k, v in args.items() if k not in ("description", "content", "content_mode")}]
    return digest([e.get("session_id"), e.get("event"), common.norm_path(e.get("cwd") or e.get("repo_root")), value])


class Matches:
    """One-to-one cross-source matches, exact native identities first. Retain only digests and times."""
    def __init__(self, used=()):
        self.seen, self.available, self.used = set(), {}, set(used)
        self.hook_end = 0
        self.paired = None
        self.native_lines = {}

    def hook(self, row):
        from . import common
        key = identity(row)
        if key:
            if key in self.seen:
                return False
            self.seen.add(key)
        ln = row.get("_ln")
        if ln:
            self.hook_end = max(self.hook_end, ln)
            if key:
                self.native_lines[key] = ln
        if ln is None or ln not in self.used:
            self.available.setdefault(signature(row), []).append((common.parse_ts(row.get("ts")), native(row), ln, key))
        return True

    def recovered(self, row):
        from . import common
        self.paired = None
        key, source = identity(row), native(row)
        if key and key in self.seen:
            if key in self.native_lines:
                self.used.add(self.native_lines[key])
            return False
        if key:
            self.seen.add(key)
        ts = common.parse_ts(row.get("ts"))
        through = row.get("compared_through", 0)
        candidates = self.available.get(signature(row))
        if candidates and ts:
            best = min(((abs((at - ts).total_seconds()), i) for i, (at, other, ln, _) in enumerate(candidates)
                        if at and not (other and source) and (not ln or ln > through and ln not in self.used)), default=None)
            if best and best[0] <= 120:
                _, _, ln, _ = candidates.pop(best[1])
                self.paired = ln
                if ln is not None:
                    self.used.add(ln)
                return False
        return True


def distinct(rows):
    """First native delivery owns the citation. Pair otherwise unidentifiable copies one-to-one."""
    seen, kept, groups = set(), [], {}
    for row in rows:
        key = identity(row)
        if key:
            if key in seen:
                continue
            seen.add(key)
        kept.append(row)
        if row.get("source") == "transcript":
            groups.setdefault(row.get("session_id"), Matches())
    if not groups:
        return kept
    # Line numbers are local to a session file. A recovered event already compared
    # against older hooks can only be matched by a subsequently appended hook.
    hooks, drop = {}, set()
    for i, row in enumerate(kept):
        sid = row.get("session_id")
        if sid in groups and row.get("source") != "transcript":
            groups[sid].hook(row)
            hooks[sid, row.get("_ln")] = i
    for i, row in enumerate(kept):
        if row.get("source") == "transcript":
            sid = row.get("session_id")
            m = groups[sid]
            if not m.recovered(row):
                other = hooks.get((sid, m.paired))
                drop.add(other if row.get("event_id") and other is not None and other > i else i)
    return [row for i, row in enumerate(kept) if i not in drop]
