"""The native Companion's one navigation action: open an exact local dashboard destination in the browser.

`companion_open_workspace` (companion_mcp) calls `open_workspace(args)` only from an explicit button press. It takes a
destination name from a fixed table plus narrowly validated context IDs, re-authorizes every ID against the current
profile and scope, makes sure this data home's dashboard answers on its configured port (starting it when it is down,
never stopping or replacing a running one), and hands exactly `http://127.0.0.1:<port>/#/<route>` to the browser
guard (safety/browser). No URL, path, command, prompt, tool name or free text is ever accepted. Nothing here writes a
workflow, enqueues a job, calls a model or a provider, or reads anything beyond the authorization checks.

The result is sanitized: destination, label, ticket, state, reason and the exact loopback address; never a token or a
private path. `requested` means the OS launcher accepted the address, not that a page painted.
"""
import re
import time

from . import common, profile

SCHEMA = 1
_WID = re.compile(r"^w_[a-f0-9]{64}$")
_KEY = re.compile(r"^[A-Z][A-Z0-9]*-\d+$")
_REQ = re.compile(r"^(?:gr_[0-9a-f]{24}|ac\d{1,4}|R\d{1,6})$")
_DB = {"flow": re.compile(r"^f_[0-9a-f]{8,40}$"), "investigation": re.compile(r"^i_[0-9a-f]{8,40}$")}
_ALERT = re.compile(r"^(alert|release|workflow|job):[A-Za-z0-9_.:@-]{1,200}$")
_GEN = re.compile(r"^[A-Za-z0-9_.:-]{1,120}$")
ARGS = {"destination", "workflow", "ticket", "requirement", "flow", "investigation", "section", "alert",
        "profile_generation"}
COALESCE_SECONDS = 2.0

# destination -> (label, required, optional, sections, needs a confirmed identity)
DESTINATIONS = {
    "profile": ("Profile", (), (), (), False),
    "setup": ("Setup", (), (), (), False),
    "health": ("Health", (), (), (), False),
    "setup_ticket": ("Task setup", ("ticket",), (), (), True),
    "new_attempt": ("Another repository", ("ticket",), (), (), True),
    "task": ("Overview", ("workflow",), ("ticket",), ("recovery", "actions", "context", "continuation", "changes"),
             True),
    "plan": ("Plan", ("workflow",), ("ticket",), ("manual", "steps", "job", "requirements", "versions"), True),
    "review": ("Review", ("workflow",), ("ticket",), ("manual_assessment", "approval", "parts", "candidates"), True),
    "evidence": ("Evidence", ("workflow",), ("ticket",), ("observation", "ledger", "checks", "context", "closure"), True),
    "handoff": ("Handoff", ("workflow",), ("ticket",), ("copy", "drafts", "outcome", "sessions"), True),
    "updates": ("Updates", (), ("ticket", "alert"), (), True),
    "delivery": ("Branches & PRs", ("ticket",), (), (), True),
    "trace": ("Evidence graph", ("ticket",), ("requirement",), (), True),
    "database": ("Database", (), ("flow", "investigation"), ("evidence", "journey"), True),
}
VIEW = {"task": "resume", "plan": "plan", "review": "review", "evidence": "verify", "handoff": "handoff"}
UNAVAILABLE = {
    "disabled": "The dashboard is turned off in your settings",
    "older": "An older Chitragupta dashboard is running; it was left alone. Restart it with /cg:dashboard",
    "other": "Another app, or a dashboard for another data home, holds the dashboard port; it was left alone",
    "failed": "The dashboard could not be started; open Health or run /cg:doctor",
    "unresponsive": "The local dashboard holds its port but is not answering (it may be frozen); it was left alone. "
                    "Restart it, then press Retry: python ~/.chitragupta/runtime/run.py dashboard ensure",
}
_UNRESPONSIVE = ("timed out", "timeout", "reset", "aborted")
_RECENT = {}   # address -> monotonic time of the last accepted launch (duplicate presses coalesce)


def _check(args):
    if not isinstance(args, dict) or set(args) - ARGS:
        raise ValueError("unsupported navigation argument")
    dest = args.get("destination")
    if not isinstance(dest, str) or dest not in DESTINATIONS:
        raise ValueError("unknown destination")
    _, required, optional, sections, _ = DESTINATIONS[dest]
    given = {k for k, v in args.items() if v is not None and k not in ("destination", "profile_generation")}
    allowed = set(required) | set(optional) | ({"section"} if sections else set())
    if dest == "database" and args.get("flow") and args.get("investigation"):
        raise ValueError("name a flow or an investigation, not both")
    if given - allowed or any(not args.get(k) for k in required):
        raise ValueError("invalid arguments for this destination")
    for name, rx in (("workflow", _WID), ("ticket", _KEY), ("requirement", _REQ), ("flow", _DB["flow"]),
                     ("investigation", _DB["investigation"]), ("alert", _ALERT),
                     ("profile_generation", _GEN)):
        v = args.get(name)
        if v is not None and (not isinstance(v, str) or not rx.fullmatch(v)):
            raise ValueError("invalid %s" % name)
    sec = args.get("section")
    if sec is not None and sec not in sections:
        raise ValueError("invalid section")
    return dest


def _authorize(dest, args, cfg):
    """Every ID re-checked against the current profile and scope. -> (ticket shown in the result or None)."""
    from . import companionviews as views
    if args.get("profile_generation") and args["profile_generation"] != profile.signature(cfg):
        raise PermissionError("profile changed; reload before opening the browser")
    if not DESTINATIONS[dest][4]:
        return None
    if not views.generations(cfg)[4]:
        raise PermissionError("confirm your identity in setup first")
    ticket = args.get("ticket")
    if args.get("workflow"):
        flat = {r["id"]: r for recs in views.index(cfg).values() for r in recs}
        rec = flat.get(args["workflow"])
        if rec is None:
            raise PermissionError("this task is unavailable in your profile")
        if ticket and ticket != rec["binding"]["ticket"]:
            raise ValueError("the task and the ticket do not match")
        ticket = rec["binding"]["ticket"]
    elif ticket:
        from .dashboard import api
        if not api.scope_of(ticket, cfg).get("visible"):
            raise PermissionError("this ticket is not available in your saved work")
    if args.get("alert"):
        if args["alert"] not in {i["id"] for i in views.attention_items(cfg)}:
            raise PermissionError("this alert is no longer recorded for your profile")
    if args.get("flow") or args.get("investigation"):
        ctx = views.database_context(cfg, {k: args.get(k) for k in ("flow", "investigation")})
        if not ctx.get("available"):
            raise PermissionError("this database flow or investigation is unavailable in your profile")
        args["_flow"] = ctx.get("flow_id") if isinstance(ctx.get("flow_id"), str) and _DB["flow"].fullmatch(
            ctx["flow_id"]) else None
    return ticket


def route(dest, args):
    """The exact dashboard route (without '#/') for a validated, authorized destination."""
    from .companionviews import delivery_link
    if dest == "profile":
        return "profile?section=identity"
    if dest in ("setup", "health"):
        return dest
    if dest == "setup_ticket":
        return "companion?ticket=" + args["ticket"]
    if dest == "new_attempt":
        return "companion?ticket=%s&new_attempt=1" % args["ticket"]
    if dest in VIEW:
        out = "companion?w=%s&view=%s" % (args["workflow"], VIEW[dest])
        return out + ("&section=" + args["section"] if args.get("section") else "")
    if dest == "updates":
        out = "companion?view=updates"
        if args.get("ticket"):
            out += "&filter_ticket=" + args["ticket"]
        return out + ("&alert=" + args["alert"] if args.get("alert") else "")
    if dest == "delivery":
        return delivery_link(args["ticket"])[2:]
    if dest == "trace":
        return "graph?ticket=%s" % args["ticket"] + ("&req=" + args["requirement"] if args.get("requirement") else "")
    if dest == "database":
        if args.get("flow"):
            return "db?flow=" + args["flow"] + ("&tab=" + args["section"] if args.get("section") else "")
        if args.get("_flow"):   # an investigation opens the flow it belongs to (the page has no investigation route)
            return "db?flow=" + args["_flow"] + ("&tab=" + args["section"] if args.get("section") else "")
        return "db"
    raise ValueError("unknown destination")


def open_workspace(args):
    """Validate, authorize, make sure the dashboard answers, open the address. Raises ValueError / PermissionError
    for a refused request; returns an `unavailable` or `launch_failed` state for everything the person can fix."""
    from . import dashboard
    from .safety import browser
    dest = _check(args)
    args = dict(args)
    cfg = common.load_config()
    ticket = _authorize(dest, args, cfg)
    label = DESTINATIONS[dest][0]
    out = {"schema_version": SCHEMA, "operation": "open_workspace", "destination": dest, "label": label,
           "ticket": ticket, "profile_generation": profile.signature(cfg), "address": None, "reason": None}
    # 2 s, not 0.5: under memory pressure a paged-out dashboard can be slow to answer its first request.
    r = dashboard.ensure(cfg, timeout=2.0, wait=6.0, replace=False)
    if r.get("status") not in ("started", "running"):
        status = r.get("status")
        if status == "other" and any(w in str(r.get("detail") or "").lower() for w in _UNRESPONSIVE):
            status = "unresponsive"   # something holds the port and never answers: not proof of another app
        out.update(state="unavailable", reason=UNAVAILABLE.get(status, UNAVAILABLE["failed"]))
        return out
    p = dashboard.port(cfg)
    address = dashboard.url(p, route(dest, args))
    out["address"] = address
    now = time.monotonic()
    if now - _RECENT.get(address, -1e9) < COALESCE_SECONDS:
        out.update(state="requested", coalesced=True)
        return out
    if browser.open_dashboard(address, p, "companion_open_workspace"):
        _RECENT[address] = now
        if len(_RECENT) > 200:
            _RECENT.clear()
        out.update(state="requested", coalesced=False)
    else:
        out.update(state="launch_failed", reason="Could not open your browser")
    return out
