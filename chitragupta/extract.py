"""Headless Claude extraction / consolidation, plus the deterministic fallback.

The claude call runs in an empty sandbox folder with hooks disabled, no tools, no MCP,
no user settings, no session persistence, and the internal-process marker set (recursion guard).
"""
import contextlib
import contextvars
import glob
import json
import math
import os
import re
import shutil
import time

from . import common
from .redact import redact

DIGEST_CAP = 120_000
PER_EVENT = {"prompt": 4000, "message": 6000, "command": 600, "http": 3000, "content": 2500, "mcp": 2000}

# --------------------------------------------------------------------------- one end time for several calls

SHORTEST_S = 60  # with less time left than this, a call is not started
_end = contextvars.ContextVar("claude_calls_end", default=None)


@contextlib.contextmanager
def until(end):
    """Every Claude call made in this block is over by `end` (a time.monotonic() value), or by the end of a block around
    it when that comes first: a call that hangs can't hold up what follows (the evening message, jiraworklog)."""
    outer = _end.get()
    token = _end.set(end if outer is None else min(end, outer))
    try:
        yield
    finally:
        _end.reset(token)


def seconds_left():
    """Until the running block (`until`) ends; infinite outside one."""
    end = _end.get()
    return float("inf") if end is None else end - time.monotonic()


def room():
    """There is time left to start a call."""
    return seconds_left() >= SHORTEST_S


def over():
    """The running block's time is used: a call that failed just now was cut short, which says nothing about its input
    or its server."""
    return seconds_left() <= 0


def cap(timeout):
    """A call's timeout, cut to the time left in the running block."""
    left = seconds_left()
    return timeout if left >= timeout else max(1, math.ceil(left))


# --------------------------------------------------------------------------- claude executable


_CC_BIN = ("node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe")


def claude_candidates():
    """Places a claude.exe lives that don't depend on the current shell (the scheduled task has no
    per-session PATH): the native install, then Node version managers' stable links, then npm global."""
    appdata = os.environ.get("APPDATA", "")
    cands = [os.path.join(os.path.expanduser("~"), ".local", "bin", "claude.exe"),
             os.path.join(appdata, "fnm", "aliases", "default", *_CC_BIN)]  # fnm default alias
    if os.environ.get("FNM_DIR"):
        cands.append(os.path.join(os.environ["FNM_DIR"], "aliases", "default", *_CC_BIN))
    if os.environ.get("NVM_SYMLINK"):  # nvm-windows' active-version link
        cands.append(os.path.join(os.environ["NVM_SYMLINK"], *_CC_BIN))
    cands.append(os.path.join(appdata, "npm", *_CC_BIN))
    return cands


def stable_path(p):
    """fnm puts a per-shell folder on PATH (fnm_multishells\\<pid>_…) that is gone once the shell exits;
    resolve it to the real Node version folder, which outlives the shell."""
    if "fnm_multishells" in p.replace("/", "\\").lower():
        real = os.path.realpath(p)
        if os.path.isfile(real) and "fnm_multishells" not in real.lower():
            return real
    return p


def unstable(p):
    """True for a path that only exists inside one shell session."""
    return bool(p) and "fnm_multishells" in p.replace("/", "\\").lower()


def resolve_claude(cfg=None):
    """Find Claude Code for setup and background jobs, preferring a configured executable."""
    cfg = cfg or common.load_config()
    p = (cfg.get("paths") or {}).get("claude")
    if p and os.path.isfile(p) and not p.lower().endswith((".cmd", ".bat")):
        return [p]
    if os.name != "nt":
        # Save a path that still works from the scheduler's working directory. Keep the
        # launcher symlink intact so a native update can change the version it points to.
        dirs = [d for d in os.get_exec_path() if os.path.isabs(d)]
        dirs.append(os.path.expanduser("~/.local/bin"))
        exe = shutil.which("claude", path=os.pathsep.join(dirs))
        if exe:
            return [exe]
    for c in claude_candidates():
        if os.path.isfile(c):
            return [c]
    which = shutil.which("claude.exe")
    if which:
        return [stable_path(which)]
    # npm install without native binary: node + cli script
    node = shutil.which("node.exe")
    for js in glob.glob(os.path.join(os.environ.get("APPDATA", ""), "npm", "node_modules", "@anthropic-ai", "claude-code", "cli*.js")):
        if node:
            return [node, js]
    return None


# --------------------------------------------------------------------------- digest

def _outcome_text(p):
    oc = (p.get("outcome") or {}).get("http")
    if not oc:
        links = (p.get("outcome") or {}).get("artifact_links")
        return ("  → published " + ", ".join(links)) if links else ""
    bits = []
    if oc.get("statuses"):
        bits.append("HTTP " + ", ".join(str(x) for x in oc["statuses"]))
    elif oc.get("transport_error"):
        bits.append("connection failed")
    if oc.get("response_keys") is not None:
        bits.append("response keys " + json.dumps(oc["response_keys"], ensure_ascii=False)[:600])
    if oc.get("token_path"):
        bits.append("token at " + oc["token_path"])
    return ("  → " + " · ".join(bits)) if bits else ""


CONTENT_IN_DIGEST = (".bru", ".http", ".rest", ".json", ".sql", ".mmd", ".puml")


def _line(ev):
    t = common.hhmm(ev.get("ts")) or "--:--"
    if ev.get("_ln"):
        t += " L%d" % ev["_ln"]  # the raw line, so an item can point at where it came from (item "ref")
    p = ev.get("payload") or {}
    e = ev.get("event")
    if e == "user-prompt":
        return "[%s] PROMPT: %s" % (t, common.truncate(p.get("prompt", ""), PER_EVENT["prompt"]))
    if e == "stop":
        from . import blocks
        speaker = common.session_assistant(ev.get("session_id")).upper()
        line = "[%s] %s: %s" % (t, speaker, common.truncate(blocks.strip(p.get("message", "")), PER_EVENT["message"]))
        for b in p.get("blocks") or []:
            marker = "[worklog-%s block: ingested separately]" % b.get("kind")
            if marker not in line:
                line += "\n" + marker
        return line
    if e == "post-tool":
        tool, ki = p.get("tool", ""), p.get("input") or {}
        if "command" in ki:
            lim = PER_EVENT["http"] if (p.get("outcome") or {}).get("http") else PER_EVENT["command"]
            return "[%s] TOOL %s: %s%s" % (t, tool, common.truncate(ki["command"], lim), _outcome_text(p))
        if "file_path" in ki:
            line = "[%s] TOOL %s: %s%s" % (t, tool, ki["file_path"], _outcome_text(p))
            if ki.get("content") and ki["file_path"].lower().endswith(CONTENT_IN_DIGEST):
                line += "\n    content (%s): %s" % (ki.get("content_mode", "full"), common.truncate(ki["content"], PER_EVENT["content"]))
            elif ki.get("content"):
                line += "  (%d chars written)" % len(ki["content"])
            return line
        if "url" in ki:
            return "[%s] TOOL %s: %s" % (t, tool, ki["url"])
        if "arguments" in ki:
            return "[%s] TOOL %s: %s" % (t, tool, common.truncate(ki["arguments"], PER_EVENT["mcp"]))
        return "[%s] TOOL %s" % (t, tool)
    if e == "session-start":
        return "[%s] SESSION START (%s) branch=%s" % (t, p.get("source") or "", ev.get("branch") or "-")
    if e == "session-end":
        return "[%s] SESSION END (%s)" % (t, p.get("reason") or "")
    if e == "enrich":
        return "[%s] CLAUDE (intermediate): %s" % (t, common.truncate(p.get("message", ""), 3000))
    return ""


def event_chars(ev):
    p = ev.get("payload") or {}
    ki = p.get("input") or {}
    n = len(p.get("prompt", "")) + len(p.get("message", ""))
    if ki.get("content"):
        ki = dict(ki, content=ki["content"][:PER_EVENT["content"]])
    return n + (len(json.dumps(ki, ensure_ascii=False)) if ki else 0) + (300 if p.get("outcome") else 0)


class Digest(str):
    """One extraction chunk: the digest text, plus `turns` [(HH:MM, ticket, src, raw line of the turn's first event)] of
    the turns it holds and `default`,
    the ticket of its dominant turn (an item without a ticket falls back to its turn's ticket, then to this)."""
    turns = ()
    default = None


def _turn_marker(ev):
    return "=== TURN ticket=%s (%s) at %s ===" % (ev.get("_t") or "none", ev.get("_src") or "none",
                                                  common.hhmm(ev.get("ts")) or "--:--")


def build_digests(events, meta, candidates, already):
    """Chronological digest(s) of one session's pending events, chunked at ~DIGEST_CAP chars. Events attributed per
    turn (agent.attribute: _t, _src) get a `=== TURN … ticket=<KEY> (<src>) ===` line where each turn starts; chunks
    split at turn boundaries (inside a turn only when the turn alone exceeds the cap, repeating its TURN line).
    Returns [Digest]."""
    header = [
        "SESSION: %s   WORK DAY: %s" % (meta.get("session", "")[:8], meta.get("day", "")),
        "REPO: %s   BRANCH (fallback only): %s" % (os.path.basename((meta.get("repo") or "").rstrip("/\\")) or "-",
                                                  meta.get("branch") or "-"),
        "CANDIDATE TICKETS: %s" % (", ".join(candidates) if candidates else "(none detected)"),
        "ALREADY_RECORDED: " + json.dumps(already, ensure_ascii=False)[:20000],
        "CURRENT_WORKLOG_LINES: " + json.dumps(meta.get("lines") or {}, ensure_ascii=False),
        "",
        "=== ACTIVITY (chronological; tool outputs are never recorded) ===",
    ]
    head = redact("\n".join(header)) + "\n"
    turns, cur_key = [], None  # [(marker, (hhmm, ticket, src), [lines])]
    for e in events:
        if "_src" in e and (e.get("event") == "user-prompt" or (e.get("_t"), e.get("_src")) != cur_key or not turns):
            cur_key = (e.get("_t"), e.get("_src"))
            turns.append((redact(_turn_marker(e)), (common.hhmm(e.get("ts")), e.get("_t"), e.get("_src"), e.get("_ln")), []))
        elif not turns:
            turns.append(("", None, []))
        l = _line(e)
        if l:
            turns[-1][2].append(redact(l))
    chunks = []
    cur = {"text": head, "turns": [], "weights": {}}

    def close():
        if cur["text"] != head and cur["text"] != head + "(continued)\n":
            d = Digest(cur["text"])
            d.turns = [t for t in cur["turns"] if t]
            w = cur["weights"]
            d.default = max(w, key=lambda k: (w[k], k)) if w else None
            chunks.append(d)
        cur.update(text=head + "(continued)\n", turns=[], weights={})
    for marker, info, lines in turns:
        if not lines:
            continue
        size = len(marker) + 1 + sum(len(l) + 1 for l in lines)
        if len(cur["text"]) + size > DIGEST_CAP and cur["turns"]:
            close()  # the next turn starts a new chunk
        if marker:
            cur["text"] += marker + "\n"
        cur["turns"].append(info)
        for l in lines:
            if len(cur["text"]) + len(l) + 1 > DIGEST_CAP and cur["text"] not in (head, head + "(continued)\n"):
                close()  # one turn larger than a chunk: split inside it, the TURN line repeated
                if marker:
                    cur["text"] += marker + "\n"
                cur["turns"].append(info)
            cur["text"] += l + "\n"
            if info and info[1]:
                cur["weights"][info[1]] = cur["weights"].get(info[1], 0) + len(l)
    close()
    return chunks


def with_already(chunk, already):
    """The chunk with its ALREADY_RECORDED header line recomputed (a later chunk sees what earlier chunks added)."""
    line = redact("ALREADY_RECORDED: " + json.dumps(already, ensure_ascii=False)[:20000])
    head, sep, rest = chunk.partition("\nALREADY_RECORDED: ")
    if not sep:
        return chunk
    d = Digest(head + "\n" + line + "\n" + rest.split("\n", 1)[1] if "\n" in rest else head + "\n" + line)
    d.turns, d.default = chunk.turns, chunk.default
    return d


def enrich_events(transcript_path, events, max_chars=20000):
    """Intermediate assistant text from the transcript between the first and last pending event.
    Best effort: any failure returns []."""
    try:
        if not transcript_path or not os.path.isfile(transcript_path) or os.path.getsize(transcript_path) > 25_000_000:
            return []
        from . import sources
        tev, _, _ = sources.transcript_events(transcript_path, 0)
        ts = [common.parse_ts(e.get("ts")) for e in events if e.get("ts")]
        ts = [t for t in ts if t]
        if not ts:
            return []
        lo, hi = min(ts), max(ts)
        known = {(e.get("payload") or {}).get("message", "")[:200] for e in events if e.get("event") == "stop"}
        out, total = [], 0
        for e in tev:
            if e["event"] != "stop":
                continue
            t = common.parse_ts(e.get("ts"))
            msg = e["payload"].get("message", "")
            if not t or t < lo or t > hi or msg[:200] in known or len(msg) < 80:
                continue
            total += len(msg)
            if total > max_chars:
                break
            out.append({"ts": t.isoformat(timespec="seconds"), "event": "enrich", "payload": {"message": msg}})
        return out
    except Exception:
        return []


# --------------------------------------------------------------------------- schema validation (subset)

def validate(obj, schema, path="$"):
    """Minimal JSON Schema check for the subset our schemas use. Returns list of errors."""
    errs = []
    if "anyOf" in schema:
        branches = [validate(obj, b, path) for b in schema["anyOf"]]
        return [] if any(not b for b in branches) else branches[0]
    t = schema.get("type")
    types = t if isinstance(t, list) else [t] if t else []
    pymap = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": (int, float), "null": type(None)}
    if types and not any(isinstance(obj, pymap[x]) and not (x in ("integer", "number") and isinstance(obj, bool)) for x in types):
        return ["%s: expected %s" % (path, types)]
    if "enum" in schema and obj not in schema["enum"]:
        errs.append("%s: %r not in enum" % (path, obj))
    if isinstance(obj, dict):
        for r in schema.get("required", []):
            if r not in obj:
                errs.append("%s: missing %s" % (path, r))
        for k, v in obj.items():
            if k in schema.get("properties", {}):
                errs += validate(v, schema["properties"][k], path + "." + k)
    if isinstance(obj, list) and "items" in schema:
        for i, v in enumerate(obj):
            errs += validate(v, schema["items"], "%s[%d]" % (path, i))
    return errs


def coerce(obj, schema):
    """Repair small deviations (missing keys, nulls for arrays) so partially valid output is usable."""
    if "anyOf" in schema:
        if obj is None and any(b.get("type") == "null" for b in schema["anyOf"]):
            return None
        return coerce(obj, next((b for b in schema["anyOf"] if b.get("type") == "object"), schema["anyOf"][0]))
    t = schema.get("type")
    if t == "object":
        obj = obj if isinstance(obj, dict) else {}
        out = {}
        for k, sub in schema.get("properties", {}).items():
            st = sub.get("type")
            if k in obj:
                out[k] = coerce(obj[k], sub)
            elif st == "array":
                out[k] = []
            elif (isinstance(st, list) and "null" in st) or "anyOf" in sub:
                out[k] = None
            elif st == "string":
                out[k] = ""
            elif st == "boolean":
                out[k] = False
            elif st == "object":
                out[k] = coerce({}, sub)
        return out
    if t == "array":
        if not isinstance(obj, list):
            return []
        return [coerce(x, schema["items"]) for x in obj if (schema["items"].get("type") != "object" or isinstance(x, dict))]
    if t == "string":
        if "enum" in schema and obj not in schema["enum"]:
            return schema["enum"][0]
        return obj if isinstance(obj, str) else ("" if obj is None else str(obj))
    return obj


# --------------------------------------------------------------------------- the call

class ExtractError(Exception):
    def __init__(self, msg, limit=False, cost=0.0):
        super().__init__(msg)
        self.limit = limit
        self.cost = cost  # what the failed call cost all the same, USD


# A purpose with no model of its own uses this one's (models.brief unset: the day-summary model).
MODEL_FALLBACK = {"brief": "consolidate", "supersede": "consolidate"}


def model_for(kind, cfg):
    """The --model for a call: models.<kind>, then models.<kind's first word> ("extract_delta" -> extract), then the
    fallback purpose's, then haiku for extraction and sonnet otherwise. A value may be an alias (haiku, sonnet, opus)
    or an explicit model id, which pins the version."""
    models = (cfg or {}).get("models") or {}
    base = kind.split("_")[0]
    fb = MODEL_FALLBACK.get(kind) or MODEL_FALLBACK.get(base)
    return models.get(kind) or models.get(base) or (models.get(fb) if fb else None) or         ("haiku" if kind.startswith("extract") else "sonnet")


EXTRACT_KINDS = ("extract", "extract_delta")


# "You've hit your 5-hour limit", "… individual spend limit", usage_limit_reached, "Claude AI usage limit reached|…",
# rate limits, 429 and 529. Not every "limit" or number: a failed run also lists its own turn limits and token counts.
_LIMIT_RX = re.compile(r"(?:usage|rate)[ _-]limit|limit[ _]reached|\b(?:hit|reached) your\b.{0,60}\blimit\b|quota|"
                       r"overloaded|too many requests|(?:error|status|code|http)\W{0,4}(?:429|529)\b", re.I)


def limit_error(text):
    """Does a failed call's output say Claude refused it for a usage or rate limit (so other calls would fail too)?"""
    return bool(_LIMIT_RX.search(text or ""))


def call_claude(kind, stdin_text, cfg, timeout=None):
    """kind: 'extract' | 'extract_delta' | 'consolidate' | 'curate' | …. Returns (structured_output, cost_usd).
    Every call that ran is noted in the model-spend ledger (modelbudget), tokens and cost, whether it succeeded or not.
    Timeout: the caller's, else extract_timeout_s (600) for an extraction chunk, else 300 s; less when the running
    block (`until`) ends sooner."""
    if timeout is None:
        timeout = int((cfg or {}).get("extract_timeout_s") or 600) if kind in EXTRACT_KINDS else 300
    exe = resolve_claude(cfg)
    if not exe:
        raise ExtractError("claude executable not found")
    schema_path = common.prompt_path("schemas/%s.json" % kind)
    prompt_path = common.prompt_path(kind + ".md")
    with open(schema_path, encoding="utf-8") as f:
        schema = json.load(f)
    schema_arg = json.dumps({k: v for k, v in schema.items() if k != "$schema"}, separators=(",", ":"))
    model = model_for(kind, cfg)
    cache_dir = common.env("LLM_CACHE")  # optional (backfill preview -> real run): same input, same answer
    cache_file = None
    if cache_dir:
        import hashlib
        key = hashlib.sha1("\0".join([kind, model, common.read_text(prompt_path), schema_arg, stdin_text]).encode("utf-8")).hexdigest()
        cache_file = os.path.join(cache_dir, key + ".json")
        cached = common.read_json(cache_file, None)
        if cached:
            return cached["out"], 0.0
    sandbox = common.wl("sandbox")
    common.ensure_dir(sandbox)
    from .safety import claude as builder, commands
    args = builder.build(exe, "Process the worklog input provided on stdin and return the structured result.", "none",
                         model, system_prompt_file=prompt_path, json_schema=schema_arg, output="json", cfg=cfg)
    rc, so, se = commands.run(args, "claude", cwd=sandbox, input_text=stdin_text, timeout=cap(timeout), cfg=cfg,
                              env_extra=dict(common.INTERNAL_ENV, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1"))
    data = None
    try:
        data = json.loads(so.strip().splitlines()[-1]) if so.strip() else None
    except (ValueError, IndexError):
        try:
            data = json.loads(so)
        except ValueError:
            data = None
    limit = limit_error(so + " " + se)
    answered = isinstance(data, dict)
    cost = float(data.get("total_cost_usd") or 0) if answered else 0.0
    if answered and (rc == 0 or cost or data.get("usage")):  # a refused request can cost money too
        from . import modelbudget
        modelbudget.note(kind, *modelbudget.usage_tokens(data), usd=cost, cfg=cfg,
                         priced=data.get("total_cost_usd") is not None)
    if rc != 0 or not answered:
        said = data.get("result") if answered and isinstance(data.get("result"), str) else ""
        raise ExtractError("claude rc=%s: %s" % (rc, (said or se or so).strip()[:400]), limit=limit, cost=cost)
    if data.get("is_error") or data.get("subtype") not in (None, "success"):
        raise ExtractError("claude error %s: %s" % (data.get("subtype"), str(data.get("result"))[:300]), limit=limit, cost=cost)
    out = data.get("structured_output")
    if out is None and isinstance(data.get("result"), str):
        try:
            out = json.loads(data["result"])
        except ValueError:
            out = None
    if not isinstance(out, dict):
        raise ExtractError("no structured_output", cost=cost)
    errs = validate(out, schema)
    if errs:
        out = coerce(out, schema)
        if validate(out, schema):
            raise ExtractError("invalid output: " + "; ".join(errs[:5]), cost=cost)
    if cache_file:
        common.write_json(cache_file, {"kind": kind, "out": out, "cost": cost})
    return out, cost


# --------------------------------------------------------------------------- deterministic fallback

_SQL_RX = re.compile(r"(?is)\b(select\s+.{3,}?\bfrom\b.+?|update\s+\S+\s+set\b.+?|insert\s+into\b.+?|delete\s+from\b.+?|"
                     r"alter\s+table\b.+?|create\s+(?:table|index|view)\b.+?)(?:;|\n\n|```|$)")


def fallback_summary(events):
    """Commands, files changed and SQL found by regex - rendered with 'AI summary pending'."""
    cmds, files, sql = [], [], []
    for e in events:
        p = e.get("payload") or {}
        if e.get("event") == "post-tool":
            ki = p.get("input") or {}
            if p.get("tool") in ("Edit", "Write", "MultiEdit", "NotebookEdit") and ki.get("file_path"):
                if ki["file_path"] not in files:
                    files.append(ki["file_path"])
            elif ki.get("command"):
                c = ki["command"].strip().splitlines()[0][:160]
                if c and c not in cmds:
                    cmds.append(c)
            text = ki.get("command", "") + "\n" + ki.get("arguments", "")
        else:
            text = p.get("prompt", "") + "\n" + p.get("message", "")
        for m in _SQL_RX.finditer(text or ""):
            q = re.sub(r"\s+", " ", m.group(1)).strip()[:400]
            if len(q) > 15 and q not in sql:
                sql.append(q)
    return {"commands": cmds[-15:], "files": files[:30], "sql": [redact(s) for s in sql[:10]]}
