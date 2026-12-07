"""The chat state and its atomic JSON file."""

import json
import os
from pathlib import Path
from unittest import mock

import pytest

from tracker.chat.store import Chat, ChatStore, LogKind, LogLine, PendingApproval, Status


def test_load_missing_is_empty(tmp_path):
    assert ChatStore(tmp_path / "chat").load() == []


def test_round_trip(tmp_path):
    chat = Chat(id="c1", title="t", status=Status.RUNNING, pid=12, session_id="s", started=1.5, offset=40, request=2)
    chat.add(LogLine(LogKind.PROMPT, "hi", context="run x"), keep=10)
    chat.add(LogLine(LogKind.TEXT, "hello"), keep=10)
    chat.add(LogLine(LogKind.TOOL, "Bash: ls"), keep=10)
    chat.pending = PendingApproval("toolu_1", "Bash", {"command": "ls"}, 3.0, like=True, like_label="Bash of x")
    store = ChatStore(tmp_path / "chat")
    store.save([chat, Chat(id="c2")])
    assert store.load() == [chat, Chat(id="c2")]


def test_save_is_atomic(tmp_path):
    store = ChatStore(tmp_path / "chat")
    store.save([Chat(id="old")])
    with mock.patch("os.replace", side_effect=OSError("crash")):
        with pytest.raises(OSError):
            store.save([Chat(id="new")])
    assert [c.id for c in store.load()] == ["old"]
    assert not list(Path(tmp_path / "chat").glob("*.tmp"))


def test_add_keeps_last_n():
    chat = Chat(id="c")
    for i in range(5):
        chat.add(LogLine(LogKind.TEXT, str(i)), keep=3)
    assert [line.text for line in chat.log] == ["2", "3", "4"]


def test_summary_and_state_are_json():
    chat = Chat(id="c", title="t", status=Status.DONE)
    chat.add(LogLine(LogKind.APPROVAL, "ok"), keep=5)
    assert chat.summary() == {"id": "c", "title": "t", "status": "done", "waiting": False}
    chat.pending = PendingApproval("u", "Bash", {"a": 1}, 1.0, like=False)
    state = chat.state()
    assert state["waiting"] is True
    assert state["log"] == [{"kind": "approval", "text": "ok", "context": ""}]
    assert state["pending"]["tool_use_id"] == "u"
    json.dumps(state)


def test_pending_of_an_older_file_has_an_empty_like_label(tmp_path):
    store = ChatStore(tmp_path / "chat")
    store.path.write_text(json.dumps([{"id": "c", "pending": {
        "tool_use_id": "u", "tool_name": "Bash", "input": {}, "asked_at": 1.0, "like": True}}]))
    [chat] = store.load()
    assert chat.pending == PendingApproval("u", "Bash", {}, 1.0, True, "")
    assert chat.state()["pending"]["like_label"] == ""
