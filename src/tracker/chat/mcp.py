"""The `/mcp` endpoint: an MCP server (streamable HTTP, JSON responses only) for the Claude CLI.

Hand-written JSON-RPC, so there is no extra dependency and the results are plain text blocks.
Tools are added with `register`; a handler gets the HTTP request (the app and the headers) and
the arguments, and returns the text of the result. The route is `async def` so that a handler may
wait a long time (an approval) without holding a worker thread. The endpoint is 404 unless the
config has a `[chat]` section.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

ALLOW_POST = {"Allow": "POST"}
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602


@dataclass(frozen=True)
class McpTool:
    name: str
    description: str
    input_schema: dict
    handler: Callable[[Request, dict], Awaitable[str]]


class ToolError(Exception):
    """Raised by a handler: the result has `isError` true and the message as its text."""


_tools: dict[str, McpTool] = {}  # in registration order

router = APIRouter()


def register(tool: McpTool) -> None:
    """Add a tool. One with the same name is replaced, and keeps its place in the list."""
    _tools[tool.name] = tool


def _unregister(name: str) -> None:
    """For tests."""
    _tools.pop(name, None)


def _result(id_: Any, result: dict) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": id_, "result": result})


def _error(id_: Any, code: int, message: str) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}})


def _text(text: str, is_error: bool) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


async def _call(request: Request, id_: Any, params: Any) -> JSONResponse:
    if not isinstance(params, dict):
        return _error(id_, INVALID_PARAMS, "params must be an object")
    name = params.get("name")
    if not isinstance(name, str):
        return _error(id_, INVALID_PARAMS, "name must be a string")
    tool = _tools.get(name)
    if tool is None:
        return _error(id_, INVALID_PARAMS, f"Unknown tool: {name}")
    arguments = params.get("arguments") or {}
    if not isinstance(arguments, dict):
        return _error(id_, INVALID_PARAMS, "arguments must be an object")
    try:
        return _result(id_, _text(await tool.handler(request, arguments), False))
    except ToolError as e:
        return _result(id_, _text(str(e), True))


@router.post("/mcp")
async def mcp_post(request: Request) -> Response:
    if request.app.state.settings.chat is None:
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    try:
        message = json.loads(await request.body())
    except ValueError:
        message = None
    if not isinstance(message, dict):
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {
            "code": INVALID_REQUEST, "message": "The body must be one JSON-RPC message"}}, status_code=400)
    if "id" not in message:  # a notification
        return Response(status_code=202)
    id_, method, params = message["id"], message.get("method"), message.get("params")
    if method == "initialize":
        version = params.get("protocolVersion") if isinstance(params, dict) else None
        return _result(id_, {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
                             "serverInfo": {"name": "tracker", "version": "1"}})
    if method == "ping":
        return _result(id_, {})
    if method == "tools/list":
        return _result(id_, {"tools": [{"name": t.name, "description": t.description, "inputSchema": t.input_schema}
                                       for t in _tools.values()]})
    if method == "tools/call":
        return await _call(request, id_, params)
    return _error(id_, METHOD_NOT_FOUND, f"Method not found: {method}")


@router.get("/mcp")
@router.delete("/mcp")
async def mcp_not_allowed() -> Response:
    return Response(status_code=405, headers=ALLOW_POST)
