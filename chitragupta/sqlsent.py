"""K6b: which SQL was actually sent. Pure functions, no I/O.

A query the model reports is matched to the statements of the same session that really ran: the `sql` / `query`
argument of a database MCP call (hook.py keeps an MCP call's arguments as JSON), or a SQL command line (psql,
sqlcmd …) in a Bash / PowerShell call. Both sides are compared as K7's normalised SQL (kbnorm.sql_key); the model's
`:name` and `?` placeholders match any value. An MCP argument the hook cut at its size limit matches by prefix.
"""
import json
import re

from . import common, kbnorm

_PH = re.compile(r"(?<![:\w]):[A-Za-z_]\w*|\?")
_ARG = re.compile(r'"(?:sql|query)"\s*:\s*"((?:[^"\\]|\\.)*)', re.S)
_CUT = " …[truncated]"
_SQLISH = re.compile(r"(?i)\b(select|with|insert|update|delete|merge|exec|explain|show|describe)\b")
_CLIENT = re.compile(r"""(?ix)(?:.*[/\\])?
    (?:psql|sqlcmd|mysql|mariadb|sqlite3|duckdb|clickhouse-client|sqlplus|invoke-sqlcmd)(?:\.exe)?""", re.S)
_ASSIGN = re.compile(r"(?s)(?:\$env:)?[A-Za-z_]\w*\+?=.*")
_SUBSHELL = re.compile(r"""\s*[({!\s]*(?:\$?\w+\s*=\s*)?["']?\$\(""")
_HEREDOC = re.compile(r"""<<-?\s*(["']?)([A-Za-z_]\w*)\1""")
_SHELL = re.compile(r"(?i)(?:.*[/\\])?(?:bash|sh|zsh|dash|pwsh|powershell)(?:\.exe)?")
# Commands that only start another one: the options that take a value, and how many words come before the command.
_RUNNERS = {"sudo": ("-u --user -g --group -h --host -p --prompt -C -D -R -T", 0), "env": ("-u --unset -C --chdir", 0),
            "time": ("-f -o", 0), "nice": ("-n", 0), "timeout": ("-k --kill-after -s --signal", 1), "nohup": ("", 0),
            "command": ("", 0), "exec": ("-a", 0), "winpty": ("", 0)}
_CONTAINER = frozenset("-e --env --env-file -u --user -w --workdir --index --detach-keys -n --namespace -c --container "
                       "--context -f --file -p --project-name -H --host -l --log-level --kubeconfig".split())
MIN_LITERAL = 12  # a pattern needs this much fixed text to match inside a command line


def _walk(obj):
    if isinstance(obj, dict):
        for k in ("sql", "query"):
            if isinstance(obj.get(k), str) and obj[k].strip():
                return obj[k]
        for v in obj.values():
            hit = _walk(v)
            if hit:
                return hit
    return None


def mcp_sql(arguments):
    """(sql, truncated) from a database MCP call's recorded arguments, or (None, False)."""
    s = arguments if isinstance(arguments, str) else json.dumps(arguments or {})
    try:
        hit = _walk(json.loads(s))
        return (hit, False) if hit else (None, False)
    except ValueError:
        pass
    m = _ARG.search(s or "")
    if not m:
        return None, False
    raw = m.group(1)
    closed = s[m.end():m.end() + 1] == '"'
    try:
        txt = json.loads('"' + raw + '"')
    except ValueError:
        txt = raw.replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")
    if txt.endswith(_CUT):
        txt = txt[:-len(_CUT)]
    return (txt, not closed) if txt.strip() else (None, False)


def loose(text):
    """Lower-case, comments and spacing collapsed, quotes kept: for SQL inside a shell command."""
    p = re.sub(r"--[^\n]*|/\*.*?\*/", " ", text or "", flags=re.S).lower()
    p = re.sub(r"\s+", " ", p)
    return re.sub(r"\s*([=<>!(),;])\s*", r"\1", p).strip().rstrip("; ")


def _pipelines(cmd):
    """[[command text, ...], ...]: a command line split outside quotes, comments and here-documents. The commands of one
    pipeline stay together, because `echo "select 1" | psql` sends what the first one prints."""
    groups, cur, start, i, n, quote, doc = [], [], 0, 0, len(cmd), None, None

    def close(end, pipe=False):
        nonlocal cur
        if cmd[start:end].strip():
            cur.append(cmd[start:end])
        if not pipe and cur:
            groups.append(cur)
            cur = []

    while i < n:
        c = cmd[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 1
            elif c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == "\\" and cmd[i + 1:i + 2] in ("\n", '"', "'"):
            i += 1
        elif c == "#" and (not i or cmd[i - 1].isspace()):
            j = cmd.find("\n", i)
            close(i)
            i = start = n if j < 0 else j
            continue
        elif c == "<" and not doc and (m := _HEREDOC.match(cmd, i)):
            doc = m[2]
            i = m.end()
            continue
        elif c == "\n" and doc:  # the document's lines belong to the command that reads them
            m = re.compile(r"(?m)^[ \t]*%s[ \t]*$" % re.escape(doc)).search(cmd, i + 1)
            doc = None
            i = m.end() if m else n
            close(i)
            start = i
            continue
        elif c in ";\n|&" and not (c == "&" and (cmd[i - 1:i] in ("<", ">") or cmd[i + 1:i + 2] == ">")):
            if doc:  # `psql <<EOF | cat`: still one pipeline until its document ends
                i += 1
                continue
            twice = cmd[i + 1:i + 2] == c
            close(i, pipe=c == "|" and not twice)
            i += 2 if twice else 1
            start = i
            continue
        i += 1
    close(n)
    return groups


def _words(text):
    """The words of one command, quotes removed. A backslash stays (Windows paths)."""
    return [re.sub(r"""(["'])(.*?)\1""", r"\2", w, flags=re.S)
            for w in re.findall(r"""(?s)(?:"(?:\\.|[^"\\])*"|'[^']*'|[^\s"']|["'])+""", text)]


def _after_options(words, valued, skip):
    i = 0
    while i < len(words) and words[i].startswith("-"):
        if words[i] == "--":
            i += 1
            break
        i += 2 if words[i] in valued else 1
    return words[i + skip:]


def _runs_client(text, depth=0):
    """True when this one command starts a SQL client, also through sudo, env, a container or `sh -c`."""
    if depth > 4:
        return False
    m = _SUBSHELL.match(text)
    if m:  # rows=$(psql ...)
        return any(_runs_client(c, depth + 1) for g in _pipelines(text[m.end():]) for c in g)
    words = _words(text.lstrip("({! \t\r\n"))
    while words:
        w = words[0]
        name = w.lower()
        if _ASSIGN.fullmatch(w) or name in ("do", "then", "else", "if", "while", "until", "!", "{", "("):
            words = words[1:]
        elif _CLIENT.fullmatch(w):
            return len(words) > 1
        elif name in _RUNNERS:
            valued, skip = _RUNNERS[name]
            words = _after_options(words[1:], valued.split(), skip)
        elif name in ("docker", "podman", "nerdctl", "docker-compose", "kubectl", "oc"):
            if "exec" not in words:
                return False
            # the words after `exec`: options, the container, then the command
            words = _after_options(words[words.index("exec") + 1:], _CONTAINER, 1)
            words = words[1:] if words[:1] == ["--"] else words
        elif _SHELL.fullmatch(w):
            at = next((i for i, x in enumerate(words) if re.fullmatch(r"-[a-z]*c|-Command", x)), None)
            return bool(at and words[at + 1:] and any(_runs_client(c, depth + 1) for g in _pipelines(words[at + 1]) for c in g))
        else:
            return False
    return False


def _no_options(text):
    """`--` in front of a shell option is not a SQL comment. Inside quotes or a here-document it is."""
    head, nl, body = text.partition("\n") if _HEREDOC.search(text) else (text, "", "")
    return re.sub(r"""(?s)("(?:\\.|[^"\\])*"|'[^']*')|(?<!\S)--""", lambda m: m[1] or " ", head) + nl + body


def _cli_sql(cmd):
    """The parts of a command line that sent SQL to a database client. Text another command only prints is left out."""
    return [_no_options("|".join(g)) for g in _pipelines(cmd) if _SQLISH.search("|".join(g)) and any(_runs_client(c) for c in g)]


def _database_call(tool, cfg):
    """A query-shaped argument to a search, draft or approval tool is not execution."""
    if not tool.startswith("mcp__"):
        return False
    server, sep, role = tool[5:].rpartition("__")
    if not sep or not server:
        return False
    if cfg:
        from . import mcpconfig
        if server == mcpconfig.configured_name(cfg, "database") and role == mcpconfig.db_tool(cfg, "query"):
            return True
    return role.lower() in ("query", "run_query", "execute_query", "execute_sql", "run_sql",
                            "sql_query", "query_database", "execute_statement")


def sent_statements(events, cfg=None):
    """[{key, loose, cli, truncated, ref}] for the SQL the events sent (post-tool events only)."""
    from .eventproof import completed
    out = []
    for e in events or []:
        if not completed(e):
            continue
        p = e.get("payload") or {}
        ki = p.get("input") or {}
        tool = p.get("tool") or ""
        if ki.get("arguments") and _database_call(tool, cfg):
            sql, cut = mcp_sql(ki["arguments"])
            if sql:
                out.append({"key": kbnorm.sql_key(sql), "loose": loose(sql), "cli": False, "truncated": cut,
                            "ref": e.get("_ref"), "time": common.hhmm(e.get("ts")), "line": e.get("_ln")})
        elif ki.get("command"):
            for sql in _cli_sql(ki["command"]):
                out.append({"key": "", "loose": loose(sql), "cli": True, "truncated": False, "ref": e.get("_ref"),
                            "time": common.hhmm(e.get("ts")), "line": e.get("_ln")})
    return out


def _pattern(key):
    parts = _PH.split(key)
    return ".+?".join(re.escape(x) for x in parts), parts


def matches(text, s):
    """True when the model's query `text` is the statement `s` (placeholders as wildcards)."""
    key = kbnorm.sql_key(text)
    if not key:
        return False
    if s["cli"]:
        pat, parts = _pattern(loose(key))
        return len("".join(parts)) >= MIN_LITERAL and re.search(pat, s["loose"], re.S) is not None
    pat, parts = _pattern(key)
    if re.fullmatch(pat, s["key"], re.S):
        return True
    if s["truncated"]:  # the hook kept only the start: compare the fixed text before the first placeholder
        head = s["key"][:-20] if len(s["key"]) > 40 else s["key"]
        lead = parts[0]
        if len(parts) == 1:
            return lead.startswith(head)
        return len(lead) >= 40 and (head.startswith(lead) or lead.startswith(head))
    return False


def find(text, sent, variants=(), line=None):
    """The first sent statement the query (or one of its other written forms) matches, else None."""
    candidates = list(sent or ())
    if type(line) is int:
        candidates.sort(key=lambda s: s.get("line") != line)
    for t in [text] + [v for v in variants or () if v]:
        for s in candidates:
            if matches(t, s):
                return s
    return None
