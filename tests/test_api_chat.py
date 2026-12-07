"""The `/api/chat` routes over the fake Claude CLI (`tests/fake_claude.py`, see `chat_settings`)."""

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from tracker.api.app import create_app

TEST_HOSTS = ["testserver"]
RESULT_OK = {"type": "result", "session_id": "s1", "is_error": False, "result": "ok"}


def text_event(text):
    return {"type": "assistant", "session_id": "s1", "message": {"content": [{"type": "text", "text": text}]}}


def wait_until(predicate, timeout=5.0):
    end = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


@pytest.fixture
def script(tmp_path, monkeypatch):
    path = tmp_path / "script.txt"
    monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(path))
    monkeypatch.setenv("FAKE_CLAUDE_DELAY", "0")

    def write(lines):
        path.write_text("".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lines))
    return write


@pytest.fixture
def client(chat_settings):
    app = create_app(chat_settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        yield c


def status_of(client, chat_id="1"):
    return client.get(f"/api/chat/{chat_id}").json()["status"]


def test_chat_routes_404_when_off(settings):
    app = create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        assert c.get("/api/chat").status_code == 404
        assert c.post("/api/chat").status_code == 404
        assert c.get("/api/chat/1").status_code == 404
        assert c.delete("/api/chat/1").status_code == 404
        assert c.post("/api/chat/1/message", json={"text": "hi"}).status_code == 404
        assert c.post("/api/chat/1/stop").status_code == 404
        assert c.post("/api/chat/1/approval", json={"tool_use_id": "t", "decision": "approve"}).status_code == 404


def test_create_list_get_close(client):
    assert client.get("/api/chat").json() == {"chats": [{"id": "1", "title": "", "status": "idle", "waiting": False}]}
    created = client.post("/api/chat").json()
    assert created["id"] == "2" and created["log"] == []
    assert [c["id"] for c in client.get("/api/chat").json()["chats"]] == ["1", "2"]
    assert client.get("/api/chat/2").json()["id"] == "2"
    assert client.get("/api/chat/9").status_code == 404
    assert [c["id"] for c in client.delete("/api/chat/2").json()["chats"]] == ["1"]
    assert client.delete("/api/chat/9").status_code == 404


def test_message_runs_fake_claude(client, script):
    script([text_event("The answer."), RESULT_OK])
    state = client.post("/api/chat/1/message", json={"text": "hello", "context": "Project: p"}).json()
    assert state["id"] == "1"
    wait_until(lambda: status_of(client) == "done")
    log = client.get("/api/chat/1").json()["log"]
    assert {"kind": "prompt", "text": "hello", "context": "Project: p"} in log
    assert any(x["kind"] == "text" and x["text"] == "The answer." for x in log)


def test_message_409_while_running(client, script):
    script([text_event("working"), "SLEEP"])
    assert client.post("/api/chat/1/message", json={"text": "one"}).status_code == 200
    assert client.post("/api/chat/1/message", json={"text": "two"}).status_code == 409
    state = client.post("/api/chat/1/stop").json()
    assert state["id"] == "1"
    wait_until(lambda: status_of(client) != "running")
    assert client.post("/api/chat/9/stop").status_code == 404


def test_empty_message_400(client):
    assert client.post("/api/chat/1/message", json={"text": "  "}).status_code == 400
    assert client.post("/api/chat/9/message", json={"text": "hi"}).status_code == 404


def test_approval_409_when_not_pending(client):
    body = {"tool_use_id": "t1", "decision": "approve"}
    assert client.post("/api/chat/1/approval", json=body).status_code == 409
    assert client.post("/api/chat/9/approval", json=body).status_code == 404
    assert client.post("/api/chat/1/approval", json={**body, "decision": "maybe"}).status_code == 422


def test_cross_site_post_refused(client):
    r = client.post("/api/chat", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert len(client.get("/api/chat").json()["chats"]) == 1


SUBMIT = "submit --task Walk --name a --group g1 --gpus 4"


def ask_through_mcp(client, chat_settings, script, tool_name, tool_input, answer):
    """A request of chat 1 that sleeps; its `approve` call goes to `/mcp` with the headers of the request's
    MCP config file (as the Claude CLI sends it) while `answer` goes to `/api/chat/1/approval`.
    Returns (the `approve` result, the chat's state while it waited, the chat's state after)."""
    script(["SLEEP"])
    assert client.post("/api/chat/1/message", json={"text": "submit it"}).status_code == 200
    config = json.loads((chat_settings.state_dir / "chat" / "mcp-1.json").read_text())
    headers = config["mcpServers"]["tracker"]["headers"]
    body = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "approve", "arguments": {
        "tool_name": tool_name, "input": tool_input, "tool_use_id": "toolu_1"}}}
    got = {}
    call = threading.Thread(target=lambda: got.update(client.post("/mcp", json=body, headers=headers).json()))
    call.start()
    try:
        wait_until(lambda: client.get("/api/chat/1").json()["pending"] is not None)
        waiting = client.get("/api/chat/1").json()
        assert client.get("/api/chat").json()["chats"][0]["waiting"] is True  # the header button's mark
        assert client.post("/api/chat/1/approval", json={"tool_use_id": "toolu_1", **answer}).status_code == 200
        call.join(5)
        assert not call.is_alive()
        after = client.get("/api/chat/1").json()
    finally:
        client.post("/api/chat/1/stop")
        call.join(5)
    assert got["id"] == 7 and got["result"]["isError"] is False
    return got["result"]["content"][0]["text"], waiting, after


def test_approval_across_the_seam_allow(client, chat_settings, script):
    tool_input = {"command": SUBMIT, "description": "Submit the sweep"}
    text, waiting, after = ask_through_mcp(client, chat_settings, script, "Bash", tool_input,
                                           {"decision": "approve"})
    assert waiting["status"] == "running" and waiting["waiting"] is True
    assert waiting["pending"]["tool_use_id"] == "toolu_1"
    assert waiting["pending"]["tool_name"] == "Bash"
    assert waiting["pending"]["input"] == tool_input
    assert waiting["pending"]["like"] is True
    assert waiting["pending"]["like_label"] ==  "submit with exactly these options; only --name may differ"
    assert json.loads(text) == {"behavior": "allow", "updatedInput": tool_input}
    assert after["pending"] is None and after["waiting"] is False
    assert [x["text"] for x in after["log"] if x["kind"] == "approval"] == [f"Asked: Bash: {SUBMIT}", "Approved"]


def test_approval_across_the_seam_deny(client, chat_settings, script):
    tool_input = {"command": "touch x"}
    text, waiting, after = ask_through_mcp(client, chat_settings, script, "Bash", tool_input,
                                           {"decision": "deny", "reason": "too many runs"})
    assert waiting["pending"]["like"] is False and waiting["pending"]["like_label"] == ""
    assert text == json.dumps({"behavior": "deny", "message": "The user denied this in the dashboard: too many runs"})
    assert [x["text"] for x in after["log"] if x["kind"] == "approval"] == [
        "Asked: Bash: touch x", "Denied: too many runs"]
