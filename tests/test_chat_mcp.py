"""The `/mcp` endpoint: JSON-RPC messages, the tool registry and the 404 without a `[chat]` section."""

import json

import pytest
from fastapi.testclient import TestClient

from tracker.api.app import create_app
from tracker.chat import mcp
from tracker.chat.tools import READ_TOOL_NAMES


@pytest.fixture
def client(chat_settings):
    async def echo(request, args):
        return json.dumps(args)

    async def fails(request, args):
        raise mcp.ToolError("nope")

    mcp.register(mcp.McpTool("echo", "Echo the arguments", {"type": "object"}, echo))
    mcp.register(mcp.McpTool("fails", "Always fails", {"type": "object"}, fails))
    try:
        yield TestClient(create_app(chat_settings, start_scheduler=False, allowed_hosts=["testserver"]))
    finally:
        mcp._unregister("echo")
        mcp._unregister("fails")


def other_tools(client):
    """The test tools of the `client` fixture; the read tools and `approve` are in the registry too."""
    tools = rpc(client, "tools/list").json()["result"]["tools"]
    return [t for t in tools if t["name"] not in (*READ_TOOL_NAMES, "approve")]


def rpc(client, method, params=None, id=1):
    body = {"jsonrpc": "2.0", "id": id, "method": method}
    if params is not None:
        body["params"] = params
    return client.post("/mcp", json=body)


def test_initialize_echoes_protocol_version(client):
    r = rpc(client, "initialize", {"protocolVersion": "2025-06-18"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    assert r.json()["result"] == {"protocolVersion": "2025-06-18", "capabilities": {"tools": {"listChanged": False}},
                                  "serverInfo": {"name": "tracker", "version": "1"}}
    assert r.json()["id"] == 1


def test_ping(client):
    assert rpc(client, "ping").json()["result"] == {}


def test_notification_gets_202(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert r.status_code == 202
    assert r.content == b""


def test_tools_list_has_registered_tools(client):
    tools = other_tools(client)
    assert [t["name"] for t in tools] == ["echo", "fails"]
    assert tools[0] == {"name": "echo", "description": "Echo the arguments", "inputSchema": {"type": "object"}}


def test_tools_call_returns_one_text_block(client):
    result = rpc(client, "tools/call", {"name": "echo", "arguments": {"a": 1}}).json()["result"]
    assert result == {"content": [{"type": "text", "text": '{"a": 1}'}], "isError": False}
    assert "structuredContent" not in result


def test_tool_error_is_error_result(client):
    result = rpc(client, "tools/call", {"name": "fails", "arguments": {}}).json()["result"]
    assert result == {"content": [{"type": "text", "text": "nope"}], "isError": True}


def test_unknown_tool_and_method_are_jsonrpc_errors(client):
    assert rpc(client, "tools/call", {"name": "missing"}).json()["error"]["code"] == -32602
    assert rpc(client, "resources/list").json()["error"]["code"] == -32601


def test_batch_rejected(client):
    r = client.post("/mcp", json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}])
    assert r.status_code == 400


def test_get_is_405(client):
    assert client.get("/mcp").status_code == 405
    assert client.delete("/mcp").status_code == 405


def test_mcp_404_without_chat_config(settings):
    client = TestClient(create_app(settings, start_scheduler=False, allowed_hosts=["testserver"]))
    assert rpc(client, "ping").status_code == 404


def test_register_replaces_same_name_in_place(client):
    async def echo2(request, args):
        return "second"

    mcp.register(mcp.McpTool("echo", "New echo", {"type": "object"}, echo2))
    tools = other_tools(client)
    assert [t["name"] for t in tools] == ["echo", "fails"]
    assert tools[0]["description"] == "New echo"
    result = rpc(client, "tools/call", {"name": "echo", "arguments": {}}).json()["result"]
    assert result["content"][0]["text"] == "second"


def test_non_string_tool_name_is_invalid_params(client):
    r = rpc(client, "tools/call", {"name": ["x"]})
    assert r.status_code == 200
    assert r.json()["error"]["code"] == -32602
