"""Transport-independent request handling, so tests can call it without a socket."""
from __future__ import annotations

from . import auth
from .data import Store
from .errors import INVALID_REQUEST, NOT_FOUND, ToolError
from .tools import TOOLS


def ok(data) -> dict:
    return {"ok": True, "data": data}


def err(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}


def list_tools() -> list[dict]:
    return [
        # `parameters` is the same schema under the name OpenAI-style clients expect.
        {"name": t.name, "description": t.description, "input_schema": t.schema, "parameters": t.schema}
        for t in TOOLS.values()
    ]


def call_tool(store: Store, name: str, body) -> tuple[int, dict]:
    """Returns (http_status, json_body). Tool-level refusals are HTTP 200 with ok=false."""
    tool = TOOLS.get(name)
    if tool is None:
        return 404, err(NOT_FOUND, f"Unknown tool '{name}'. See GET /tools.")
    if not isinstance(body, dict):
        return 400, err(INVALID_REQUEST, "Request body must be a JSON object.")
    args = body.get("args", {})
    if args is None:
        args = {}
    try:
        if not isinstance(args, dict):
            raise ToolError(INVALID_REQUEST, "args must be a JSON object.")
        with store.lock:
            caller = auth.identify(store, body.get("caller_id"), body.get("role"))
            return 200, ok(tool.handler(store, caller, args))
    except ToolError as e:
        return 200, err(e.code, e.message)
    except Exception:  # never leak a stack trace or partial data to the caller
        return 500, err(INVALID_REQUEST, "Internal error while running the tool; nothing was changed.")
