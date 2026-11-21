"""Companion bridge for the optional native mod, using the core JSON-RPC server protocol.

A separate optional server, so the shared core MCP registration stays unchanged. Two tools only:

  companion_read            the companionviews operations (cached, profile-scoped projections); read-only.
  companion_open_workspace  one navigation action: open an exact, re-authorized local dashboard destination in the
                            browser (companionnav). Annotated as an action, not read-only or idempotent; the native mod
                            calls it only from an explicit button press. It never writes a workflow, enqueues a job,
                            calls a model or provider, or accepts a URL, path or command.

No mutation, model tool, job, query or arbitrary tool forwarding. Requests are capped at 8 KiB and every result is a
bounded envelope (≤ 64 KiB).
"""
import json
import sys

from . import companionnav, companionviews, mcpserver

MAX_LINE = 8192
TOOL = {"name": "companion_read",
        "description": "Read cached, profile-scoped Chitragupta Companion projections (snapshot, planner, detail, "
                       "review, plan, changes, verification, jobs, handoff, database) and a ticket's Evidence Graph "
                       "(graph_summary, graph_trace with `requirement`, graph_changes with `since`) and the paged Updates "
                       "list (attention with `status` and an optional `ticket` filter). Read-only.",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                        "openWorldHint": False},
        "inputSchema": {"type": "object", "additionalProperties": False, "required": ["operation"], "properties": {
            "operation": {"type": "string", "enum": list(companionviews.OPERATIONS)},
            "workflow": {"type": "string", "pattern": "^w_[a-f0-9]{64}$"},
            "ticket": {"type": "string", "maxLength": 40}, "plan": {"type": "string", "pattern": "^p_[a-f0-9]{64}$"},
            "base": {"type": "string", "maxLength": 80}, "offset": {"type": "integer", "minimum": 0},
            "cursor": {"type": "string", "maxLength": 1024}, "flow": {"type": "string", "maxLength": 50},
            "investigation": {"type": "string", "maxLength": 50}, "privacy": {"type": "boolean"},
            "pinned": {"type": "array", "maxItems": 10, "items": {"type": "string", "maxLength": 40}},
            "group": {"type": "string", "maxLength": 40},
            "requirement": {"type": "string", "maxLength": 40}, "since": {"type": "integer", "minimum": 0},
            "status": {"type": "string", "enum": ["active", "quiet"]}}}}

NAV = {"name": "companion_open_workspace",
       "description": "Open one exact local Chitragupta dashboard destination (profile, setup, health, a ticket's task "
                      "setup or another repository attempt, a task's Overview / Plan / Review / Evidence / Handoff, "
                      "Updates, delivery, the evidence graph or the database workspace) in the browser at "
                      "http://127.0.0.1:<dashboard port>/. Every ID is re-authorized. Starts the local dashboard when "
                      "it is down; never stops or replaces one. Changes no workflow and starts no job.",
       "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False,
                       "openWorldHint": False},
       "inputSchema": {"type": "object", "additionalProperties": False, "required": ["destination"], "properties": {
           "destination": {"type": "string", "enum": sorted(companionnav.DESTINATIONS)},
           "workflow": {"type": "string", "pattern": "^w_[a-f0-9]{64}$"},
           "ticket": {"type": "string", "maxLength": 40}, "requirement": {"type": "string", "maxLength": 40},
           "flow": {"type": "string", "maxLength": 50}, "investigation": {"type": "string", "maxLength": 50},
           "section": {"type": "string", "maxLength": 40}, "alert": {"type": "string", "maxLength": 220},
           "profile_generation": {"type": "string", "maxLength": 120}}}}
TOOLS = {TOOL["name"]: companionviews.read, NAV["name"]: companionnav.open_workspace}


class Server(mcpserver.Server):
    def handle(self, msg):
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "id" not in msg:
            return super().handle(msg)
        method = msg.get("method")
        if method not in {"tools/list", "tools/call"}:
            return super().handle(msg)
        result = {"tools": [] if self.internal else [TOOL, NAV]}
        if method == "tools/call":
            params = msg.get("params")
            if not isinstance(params, dict) or self.internal or params.get("name") not in TOOLS:
                return mcpserver._error(msg["id"], -32602, "Unknown tool")
            try:
                data = TOOLS[params["name"]](params.get("arguments", {}))
                result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                          "structuredContent": data, "isError": False}
            except (ValueError, PermissionError) as exc:
                result = {"content": [{"type": "text", "text": str(exc)[:300]}], "isError": True}
            except Exception:  # noqa: BLE001 - never leak internals through the bridge
                text = "Companion read unavailable" if params["name"] == TOOL["name"] else "Could not open the browser"
                result = {"content": [{"type": "text", "text": text}], "isError": True}
        return {"jsonrpc": "2.0", "id": msg["id"], "result": result}


def handle_line(server, line):
    """One request line -> reply (None for notifications). Oversized input is refused before parsing."""
    if len(line.encode("utf-8")) > MAX_LINE:
        return mcpserver._error(None, -32600, "Request too large")
    return server.handle_line(line)


def serve():
    server = Server()
    for line in sys.stdin:
        reply = handle_line(server, line)
        if reply is not None:
            print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    serve()
