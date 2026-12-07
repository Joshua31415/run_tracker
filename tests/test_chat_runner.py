"""`ChatManager`: the Claude CLI's command line and environment, following its output, stop,
restart, and the `approve` tool. The CLI is `tests/fake_claude.py` (see `chat_settings`)."""

import asyncio
import json
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tracker.chat import mcp, runner
from tracker.chat.approvals import Decision
from tracker.chat.mcp import ToolError
from tracker.chat.runner import Busy, ChatManager, UnknownChat
from tracker.chat.store import Chat, ChatStore, LogKind, LogLine, PendingApproval

SUBMIT = "submit --task Walk --name {} --group g1"


def wait_until(predicate, timeout=5.0):
    end = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


def event(kind="assistant", text=None, session="s1", **extra):
    if kind == "assistant":
        return {"type": "assistant", "session_id": session,
                "message": {"content": [{"type": "text", "text": text}]}}
    return {"type": kind, "session_id": session, **extra}


RESULT_OK = event("result", is_error=False, result="ok")


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Sets the fake CLI's script (`fake(lines, delay=..., exit=...)`); returns the args/stdin files."""
    files = {"args": tmp_path / "args.json", "stdin": tmp_path / "stdin.txt", "script": tmp_path / "script.txt"}
    monkeypatch.setenv("FAKE_CLAUDE_ARGS", str(files["args"]))
    monkeypatch.setenv("FAKE_CLAUDE_STDIN", str(files["stdin"]))
    monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(files["script"]))

    def script(lines, delay=0.0, exit=0):
        files["script"].write_text("".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lines))
        monkeypatch.setenv("FAKE_CLAUDE_DELAY", str(delay))
        monkeypatch.setenv("FAKE_CLAUDE_EXIT", str(exit))
        files["args"].unlink(missing_ok=True)
        files["stdin"].unlink(missing_ok=True)

    script.files = files
    return script


def end(manager: ChatManager) -> None:
    """Stop every request of `manager`, wait for its follow threads and shut it down."""
    if manager._closing.is_set():  # shut down by the test (a restart); its requests ended there
        for live in manager._live.values():
            if live.proc is not None:
                live.proc.wait(timeout=5)  # reaped, as the ended service process would not need to
        return
    for chat in manager.list():
        if chat["status"] == "running":
            manager.stop(chat["id"])
    wait_until(lambda: not manager._live)
    manager.shutdown()


@pytest.fixture
def make(chat_settings):
    made = []

    def build():
        manager = ChatManager(chat_settings, chat_settings.chat)
        made.append(manager)
        return manager

    yield build
    for manager in made:
        end(manager)


@pytest.fixture
def m(make):
    return make()


def finished(manager, chat_id="1"):
    wait_until(lambda: chat_id not in manager._live)
    return manager.get(chat_id)


def texts(state, kind=None):
    return [x["text"] for x in state["log"] if kind is None or x["kind"] == kind]


def args_of(fake):
    wait_until(fake.files["args"].exists)
    wait_until(lambda: fake.files["args"].read_text().endswith("}"))
    return json.loads(fake.files["args"].read_text())


def test_command_line(m, fake, chat_settings):
    fake([event("system", subtype="init"), event(text="hi"), RESULT_OK])
    m.send("1", "hello", "")
    argv = " ".join(args_of(fake)["argv"])
    assert finished(m)["status"] == "done"
    for part in ("-p --output-format stream-json --verbose", "--model opus", "--permission-mode manual",
                 "--setting-sources project", "--strict-mcp-config",
                 "--permission-prompt-tool mcp__tracker__approve", "--add-dir lab"):
        assert part in argv
    assert "--resume" not in argv
    assert "project,local" not in argv
    assert f"--mcp-config {chat_settings.state_dir / 'chat' / 'mcp-1.json'}" in argv
    argv_list = args_of(fake)["argv"]
    assert json.loads(argv_list[argv_list.index("--settings") + 1]) == {"permissions": {"allow": []}}
    assert argv_list[argv_list.index("--append-system-prompt") + 1] == runner.SYSTEM_PROMPT.rstrip() + "\n\nThe `jobs` skill describes how to submit.\n"  # the test lab's line

    fake([event(text="again"), RESULT_OK])
    m.send("1", "more", "")
    argv = args_of(fake)["argv"]
    assert finished(m)["status"] == "done"
    assert argv[argv.index("--resume") + 1] == "s1"


def test_mcp_config_file(m, fake, chat_settings):
    fake([event("system"), "SLEEP"])
    m.send("1", "hello", "")
    path = chat_settings.state_dir / "chat" / "mcp-1.json"
    wait_until(path.exists)
    server = json.loads(path.read_text())["mcpServers"]["tracker"]
    assert server["type"] == "http"
    assert server["url"] == f"http://127.0.0.1:{chat_settings.port}/mcp"
    assert server["headers"] == {"X-Tracker-Chat": "1", "X-Tracker-Token": m._token("1")}
    assert len(m._token("1")) >= 24
    assert server["timeout"] == 65 * 60_000
    m.stop("1")
    finished(m)
    assert not path.exists()
    assert not (chat_settings.state_dir / "chat" / "stream-1.jsonl").exists()
    assert m._token("1") is None


def test_mcp_config_file_carries_the_access_token(fake, chat_settings):
    from dataclasses import replace

    from tracker.api.auth import access_token
    settings = replace(chat_settings, require_token=True)
    manager = ChatManager(settings, settings.chat)
    try:
        fake([event("system"), "SLEEP"])
        manager.send("1", "hello", "")
        path = settings.state_dir / "chat" / "mcp-1.json"
        wait_until(path.exists)
        headers = json.loads(path.read_text())["mcpServers"]["tracker"]["headers"]
        assert headers["Authorization"] == f"Bearer {access_token(settings)}"
        assert path.stat().st_mode & 0o777 == 0o600
        manager.stop("1")
        finished(manager)
    finally:
        manager.shutdown()


def test_prompt_has_context_block(m, fake):
    fake([RESULT_OK])
    m.send("1", "how did it go?", "Project: gait")
    finished(m)
    assert fake.files["stdin"].read_text() == "Dashboard context:\nProject: gait\n\nhow did it go?"
    fake([RESULT_OK])
    m.send("1", "and now?", "")
    finished(m)
    assert fake.files["stdin"].read_text() == "and now?"
    prompts = [x for x in m.get("1")["log"] if x["kind"] == "prompt"]
    assert prompts[0] == {"kind": "prompt", "text": "how did it go?", "context": "Project: gait"}


def test_path_and_cwd(m, fake, chat_settings, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/somewhere")
    monkeypatch.setenv("VIRTUAL_ENV", "/venv")
    fake([RESULT_OK])
    m.send("1", "hello", "")
    args = args_of(fake)
    finished(m)
    assert args["path"].startswith(f"{tmp_path / 'bin'}:")
    assert Path(args["cwd"]) == chat_settings.chat.cwd
    assert args["pythonpath"] is None and args["virtual_env"] is None


def test_log_and_status_done(m, fake):
    fake([event("system"), event(text="Looking."),
          {"type": "assistant", "session_id": "s1", "message": {"content": [
              {"type": "tool_use", "name": "Bash", "input": {"command": "ls runs"}}]}},
          "", event(text="Done."), RESULT_OK])
    m.send("1", "first line\nsecond line", "")
    state = finished(m)
    assert state["status"] == "done"
    assert state["title"] == "first line"
    assert texts(state) == ["first line\nsecond line", "Looking.", "Bash: ls runs", "Done."]
    assert m.list() == [{"id": "1", "title": "first line", "status": "done", "waiting": False}]


def test_title_cut(m, fake):
    fake([RESULT_OK])
    m.send("1", "x" * 100, "")
    assert finished(m)["title"] == "x" * 60


def test_exit_code_error(m, fake):
    fake([event("system"), "Error: not logged in"], exit=1)
    m.send("1", "hello", "")
    state = finished(m)
    assert state["status"] == "error"
    assert "Error: not logged in" in texts(state, "error")[-1]


def test_bad_event_does_not_stop_following(m, fake):
    fake([{"type": "assistant", "message": "not a dict"}, "[1, 2]", event(text="still here"), RESULT_OK])
    m.send("1", "hello", "")
    state = finished(m)
    assert state["status"] == "done"
    assert "still here" in texts(state)


def test_denials_blocked(m, fake):
    fake([event("result", is_error=False, result="ok", permission_denials=[
        {"tool_name": "Bash", "tool_use_id": "t9", "tool_input": {"command": "rm -rf x"}},
        {"tool_name": "Write", "tool_use_id": "t8", "tool_input": {"file_path": "/lab/a.py"}}])])
    m.send("1", "hello", "")
    state = finished(m)
    assert texts(state, "error") == ["Blocked: Bash rm -rf x", "Blocked: Write /lab/a.py"]


REFUSED = ("The chat will not start while {file} sets {key}: Claude Code would use those {what} and skip the "
           "dashboard's approvals. Remove them or move them to your user settings.")


@pytest.mark.parametrize("where", [".claude/settings.json", ".claude/settings.local.json",
                                   "lab/.claude/settings.json", "lab/.claude/settings.local.json"])
@pytest.mark.parametrize(("content", "key", "what"), [
    ({"permissions": {"allow": ["Bash(*)"]}}, "permissions.allow", "rules"),
    ({"permissions": {"ask": []}}, "permissions.ask", "rules"),
    ({"permissions": {"defaultMode": "bypassPermissions"}}, "permissions.defaultMode", "rules"),
    ({"permissions": {"additionalDirectories": ["/"]}}, "permissions.additionalDirectories", "rules"),
    ({"hooks": {"PreToolUse": []}}, "hooks", "hooks"),
])
def test_project_settings_that_skip_approvals_refuse_to_start(m, fake, chat_settings, where, content, key, what):
    """Claude Code reads the project's settings (`--setting-sources project`); rules or hooks there would
    decide tool calls before the `approve` tool sees them."""
    path = chat_settings.chat.cwd / where
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content))
    fake([RESULT_OK])
    m.send("1", "hello", "")
    state = m.get("1")
    assert state["status"] == "error"
    assert texts(state, "error") == [REFUSED.format(file=path, key=key, what=what)]
    assert texts(state, "prompt") == ["hello"]
    assert "1" not in m._live and m._chats["1"].pid is None
    assert not fake.files["args"].exists()  # no process
    assert not (chat_settings.state_dir / "chat" / "mcp-1.json").exists()


@pytest.mark.parametrize("text", ["{not json", "[1, 2]", '{"permissions": ["allow"]}'])
def test_unreadable_project_settings_refuse_to_start(m, fake, chat_settings, text):
    path = chat_settings.chat.cwd / ".claude" / "settings.json"
    path.parent.mkdir(parents=True)
    path.write_text(text)
    fake([RESULT_OK])
    m.send("1", "hello", "")
    state = m.get("1")
    assert state["status"] == "error"
    [error] = texts(state, "error")
    assert error.startswith(f"The chat will not start while {path} cannot be read as Claude Code settings: ")
    assert not fake.files["args"].exists()


def test_project_settings_that_cannot_be_opened_refuse_to_start(m, fake, chat_settings):
    path = chat_settings.chat.cwd / ".claude" / "settings.local.json"
    path.mkdir(parents=True)  # a folder where the file should be
    fake([RESULT_OK])
    m.send("1", "hello", "")
    [error] = texts(m.get("1"), "error")
    assert error.startswith(f"The chat will not start while {path} cannot be read as Claude Code settings: ")
    assert not fake.files["args"].exists()


def test_safe_project_settings_start(m, fake, chat_settings):
    claude = chat_settings.chat.cwd / ".claude"
    claude.mkdir()
    (claude / "settings.json").write_text(json.dumps({"env": {}}))
    (claude / "settings.local.json").write_text(json.dumps({"permissions": {"deny": ["Bash(rm *)"]}}))
    (chat_settings.chat.cwd / "lab" / ".claude").mkdir(parents=True)
    (chat_settings.chat.cwd / "lab" / ".claude" / "settings.json").write_text("{}")
    fake([RESULT_OK])
    m.send("1", "hello", "")
    assert finished(m)["status"] == "done"
    assert fake.files["args"].exists()


def test_empty_message_and_unknown_chat(m):
    with pytest.raises(ValueError):
        m.send("1", "  \n", "")
    with pytest.raises(UnknownChat):
        m.send("9", "hello", "")
    with pytest.raises(UnknownChat):
        m.get("9")


def test_busy_while_running(m, fake):
    fake(["SLEEP"])
    m.send("1", "hello", "")
    with pytest.raises(Busy):
        m.send("1", "again", "")
    assert m.get("1")["status"] == "running"


def test_stop_kills_and_marks_stopped(m, fake):
    fake([event("system"), "SLEEP"])
    m.send("1", "hello", "")
    args_of(fake)
    pid = m._chats["1"].pid
    m.stop("1")
    assert m.get("1")["status"] == "stopped"
    state = finished(m)
    assert state["status"] == "stopped"
    assert texts(state, "error") == ["stopped"]
    assert not Path(f"/proc/{pid}").exists()


def test_create_and_list(m):
    assert [c["id"] for c in m.list()] == ["1"]
    assert m.create()["id"] == "2"
    assert m.create()["id"] == "3"
    assert [c["id"] for c in m.list()] == ["1", "2", "3"]
    m.close("2")
    assert [c["id"] for c in m.list()] == ["1", "3"]
    assert m.create()["id"] == "4"


def test_close_last_chat_clears_it(m, fake):
    fake([RESULT_OK])
    m.send("1", "hello", "")
    finished(m)
    m.close("1")
    assert m.list() == [{"id": "1", "title": "", "status": "idle", "waiting": False}]
    assert m.get("1")["log"] == []


def test_close_last_running_chat_leaves_nothing_of_it(m, fake, monkeypatch):
    """The cleared chat gets nothing of the stopped request, which keeps writing for a moment."""
    monkeypatch.setattr(runner, "POLL_S", 2.0)  # the follow thread reads the rest only after the close
    fake([event("system", session="OLD"), "SLEEP"])
    m.send("1", "hello", "")
    args_of(fake)
    live = m._live["1"]
    m.close("1")
    # The old request's process is gone; lines it wrote and the follow thread did not read yet:
    stream = m.folder / "stream-1.jsonl"
    with stream.open("a") as f:
        f.write(json.dumps(event(text="late", session="OLD")) + "\n")
    wait_until(lambda: not m._live)
    assert live.thread is not None and not live.thread.is_alive()
    state = m.get("1")
    assert (state["status"], state["log"], state["title"]) == ("idle", [], "")
    assert m._chats["1"].session_id is None and m._chats["1"].offset == 0
    fake([RESULT_OK])
    m.send("1", "new", "")
    argv = args_of(fake)["argv"]
    finished(m)
    assert "--resume" not in argv


def test_close_running_chat_stops_it(m, fake):
    fake(["SLEEP"])
    m.create()
    m.send("2", "hello", "")
    m.close("2")
    assert [c["id"] for c in m.list()] == ["1"]
    wait_until(lambda: not m._live)


def test_state_survives_a_new_manager(make, fake):
    first = make()
    fake([event(text="kept"), RESULT_OK])
    first.send("1", "hello", "")
    finished(first)
    first.shutdown()
    second = make()
    assert texts(second.get("1")) == ["hello", "kept"]


def test_restart_resumes_following(make, fake):
    first = make()
    fake([event("system")] + [event(text=f"line {i}") for i in range(5)] + [RESULT_OK], delay=0.3)
    first.send("1", "hello", "")
    wait_until(lambda: "line 0" in texts(first.get("1")))
    first.shutdown()  # what a restart of the service does
    second = make()
    state = finished(second)
    assert state["status"] == "done"
    assert texts(state) == ["hello"] + [f"line {i}" for i in range(5)]


def test_restart_after_claude_ended(make, fake, chat_settings):
    first = make()
    fake([event("system"), "SLEEP"])
    first.send("1", "hello", "")
    wait_until(lambda: first._chats["1"].session_id == "s1")
    first.shutdown()
    first._live["1"].proc.kill()  # Claude ends while no dashboard runs
    first._live["1"].proc.wait()
    second = make()
    state = finished(second)
    assert state["status"] == "error"
    assert texts(state, "error") == ["Claude ended while the dashboard was down; its last steps may be missing"]


def test_restart_keeps_the_token_of_a_running_request(make, fake):
    """Claude keeps calling `approve` with the token of its MCP config file after a restart."""
    first = make()
    fake([event("system"), "SLEEP"])
    first.send("1", "hello", "")
    wait_until(lambda: first._chats["1"].session_id == "s1")
    token = first._token("1")
    first.shutdown()
    second = make()
    assert second._token("1") == token
    answer, _ = approve_with(second, "1", "Bash", {"command": "touch x"}, "t1", Decision("approve"))
    assert answer == {"behavior": "allow", "updatedInput": {"command": "touch x"}}
    second.stop("1")
    finished(second)


@pytest.mark.parametrize("damage", ["missing", "{not json", '{"mcpServers": {}}'])
def test_restart_without_the_token_says_so(make, fake, damage):
    first = make()
    fake([event("system"), "SLEEP"])
    first.send("1", "hello", "")
    wait_until(lambda: first._chats["1"].session_id == "s1")
    first.shutdown()
    mcp_file = first.folder / "mcp-1.json"
    if damage == "missing":
        mcp_file.unlink()
    else:
        mcp_file.write_text(damage)
    second = make()
    assert second._token("1") is None
    assert texts(second.get("1"), "error") == [
        "Approvals for this request are not possible after the dashboard restarted; stop it and ask again."]
    with pytest.raises(ToolError):
        asyncio.run(second.approve("1", "", "Bash", {"command": "ls"}, "t1"))
    second.stop("1")
    finished(second)


def test_restart_clears_pending(chat_settings, make):
    store = ChatStore(chat_settings.state_dir / "chat")
    store.save([Chat(id="1", title="t", log=[LogLine(LogKind.PROMPT, "hello")],
                     pending=PendingApproval("t1", "Bash", {"command": "ls"}, 1.0, False))])
    m = make()
    state = m.get("1")
    assert state["pending"] is None
    assert texts(state)[-1] == "The dashboard restarted while this waited for approval; Claude was told it failed."
    assert ChatStore(chat_settings.state_dir / "chat").load()[0].pending is None


def test_corrupt_state_file_moved_aside(chat_settings, make):
    folder = chat_settings.state_dir / "chat"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "chats.json").write_text("{not json")
    m = make()
    assert [c["id"] for c in m.list()] == ["1"]
    aside = list(folder.glob("chats.json.corrupt-*"))
    assert len(aside) == 1 and aside[0].read_text() == "{not json"


def approve_with(manager, chat_id, tool_name, tool_input, tool_use_id, decision, token=None):
    """Run `approve` on an event loop; answer `decision` from another thread once it waits.
    Returns (answer JSON, the pending approval seen while it waited)."""
    async def main():
        task = asyncio.create_task(manager.approve(chat_id, token or manager._token(chat_id),
                                                   tool_name, tool_input, tool_use_id))
        while manager.get(chat_id)["pending"] is None:
            assert not task.done(), task.result()
            await asyncio.sleep(0.01)
        seen = manager.get(chat_id)["pending"]
        if decision is not None:
            assert await asyncio.to_thread(manager.answer, chat_id, tool_use_id, decision)
        return json.loads(await task), seen

    return asyncio.run(main())


def approve_now(manager, chat_id, tool_name, tool_input, tool_use_id):
    return json.loads(asyncio.run(manager.approve(chat_id, manager._token(chat_id), tool_name, tool_input,
                                                  tool_use_id)))


def test_like_label_of_an_edit(m, fake):
    fake(["SLEEP"])
    m.send("1", "edit", "")
    _, seen = approve_with(m, "1", "Edit", {"file_path": "/lab/a.py", "old_string": "a", "new_string": "b"},
                           "t1", Decision("approve"))
    assert (seen["like"], seen["like_label"]) == (True, "Edit of /lab/a.py")


def test_approve_flow(m, fake):
    fake(["SLEEP"])
    m.send("1", "hello", "")
    tool_input = {"command": "touch x", "description": "make x"}
    answer, seen = approve_with(m, "1", "Bash", tool_input, "t1", Decision("approve"))
    assert answer == {"behavior": "allow", "updatedInput": tool_input}
    assert seen["tool_use_id"] == "t1" and seen["tool_name"] == "Bash" and seen["input"] == tool_input
    assert seen["like"] is False and seen["like_label"] == ""
    state = m.get("1")
    assert state["pending"] is None and not state["waiting"]
    assert texts(state, "approval") == ["Asked: Bash: touch x", "Approved"]


def test_approve_all_like_this_skips_second_click(m, fake):
    fake(["SLEEP"])
    m.send("1", "submit", "")
    first = {"command": SUBMIT.format("a")}
    answer, seen = approve_with(m, "1", "Bash", first, "t1", Decision("approve_all"))
    assert seen["like"] is True
    assert seen["like_label"] == "submit with exactly these options; only --name may differ"
    assert answer["behavior"] == "allow"
    second = {"command": SUBMIT.format("b")}
    dry_run = {"command": SUBMIT.format("c") + " --dry-run yes"}
    _, seen = approve_with(m, "1", "Bash", dry_run, "t1b", Decision("approve"))  # another option: asked again
    assert seen["tool_use_id"] == "t1b"
    assert approve_now(m, "1", "Bash", second, "t2") == {"behavior": "allow", "updatedInput": second}
    assert texts(m.get("1"), "approval")[-4:] == [
        "Approved all like this", f"Asked: Bash: {dry_run['command']}", "Approved",
        f"Approved (like an earlier one): Bash: {SUBMIT.format('b')}"]
    m.stop("1")
    finished(m)

    fake(["SLEEP"])
    m.send("1", "again", "")
    answer, seen = approve_with(m, "1", "Bash", second, "t3", Decision("deny"))
    assert seen["tool_use_id"] == "t3"
    assert answer["behavior"] == "deny"


def test_approve_bad_token_refused(m, fake):
    m.create()
    fake(["SLEEP"])
    m.send("1", "hello", "")
    fake(["SLEEP"])
    m.send("2", "hello", "")
    with pytest.raises(ToolError, match="unknown or expired chat token"):
        asyncio.run(m.approve("1", m._token("2"), "Bash", {"command": "ls"}, "t1"))
    with pytest.raises(ToolError):
        asyncio.run(m.approve("9", m._token("2"), "Bash", {"command": "ls"}, "t1"))
    token = m._token("1")
    m.stop("1")
    with pytest.raises(ToolError):  # a stopped request's token
        asyncio.run(m.approve("1", token, "Bash", {"command": "ls"}, "t1"))
    assert m.get("1")["pending"] is None


def test_approve_timeout_denies(m, fake, monkeypatch):
    monkeypatch.setattr(runner, "_SECONDS_PER_MINUTE", 0.005)
    fake(["SLEEP"])
    m.send("1", "hello", "")
    answer, _ = approve_with(m, "1", "Bash", {"command": "touch x"}, "t1", None)
    assert answer == {"behavior": "deny", "message": "No answer in the dashboard within 60 minutes."}
    assert texts(m.get("1"), "approval")[-1] == "No answer within 60 minutes"
    assert m.get("1")["pending"] is None


def test_deny_reason_in_message(m, fake):
    fake(["SLEEP"])
    m.send("1", "hello", "")
    answer, _ = approve_with(m, "1", "Bash", {"command": "touch x"}, "t1", Decision("deny", "too many runs"))
    assert answer == {"behavior": "deny", "message": "The user denied this in the dashboard: too many runs"}
    assert texts(m.get("1"), "approval")[-1] == "Denied: too many runs"
    answer, _ = approve_with(m, "1", "Bash", {"command": "touch y"}, "t2", Decision("deny"))
    assert answer == {"behavior": "deny", "message": "The user denied this in the dashboard."}


def test_stop_answers_pending_approval(m, fake):
    fake(["SLEEP"])
    m.send("1", "hello", "")

    async def main():
        task = asyncio.create_task(m.approve("1", m._token("1"), "Bash", {"command": "touch x"}, "t1"))
        while m.get("1")["pending"] is None:
            await asyncio.sleep(0.01)
        await asyncio.to_thread(m.stop, "1")
        return json.loads(await task)

    assert asyncio.run(main()) == {"behavior": "deny", "message": "The user stopped this request."}
    assert texts(finished(m), "approval")[-1] == "Stopped"


def test_answer_when_not_pending(m):
    assert m.answer("1", "t1", Decision("approve")) is False


def test_denial_of_an_asked_tool_not_repeated(m, fake):
    denial = {"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {"command": "touch x"}}
    fake([event("system"), event(text="waiting"),
          event("result", is_error=False, result="ok", permission_denials=[denial])], delay=1.0)
    m.send("1", "hello", "")
    approve_with(m, "1", "Bash", {"command": "touch x"}, "t1", Decision("deny"))
    state = finished(m)
    assert texts(state, "error") == []
    assert texts(state, "approval") == ["Asked: Bash: touch x", "Denied"]


def test_approve_tool_reads_headers(m, fake, chat_settings):
    app = FastAPI()
    app.include_router(mcp.router)
    app.state.settings = chat_settings
    app.state.chat = m
    runner.register_approve_tool(lambda a: a.state.chat)
    try:
        client = TestClient(app)
        fake(["SLEEP"])
        m.send("1", "hello", "")
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "approve", "arguments": {"tool_name": "Read", "input": {"file_path": "/x"}, "tool_use_id": "t1"}}}
        result = client.post("/mcp", json=body, headers={"X-Tracker-Chat": "1", "X-Tracker-Token": "wrong"}).json()
        assert result["result"]["isError"] is True
        assert result["result"]["content"][0]["text"] == "unknown or expired chat token"
        result = client.post("/mcp", json=body).json()
        assert result["result"]["isError"] is True
    finally:
        mcp._unregister("approve")


def test_the_lab_profile_adds_its_own_lines_to_the_chat_prompt(tmp_path):
    from tracker.chat.runner import SYSTEM_PROMPT, system_prompt
    from tracker.profiles import Profile

    class Lab(Profile):
        chat_prompt = "The `jobs` skill describes how to submit.\n"

    assert system_prompt(Profile(tmp_path)) == SYSTEM_PROMPT
    assert system_prompt(Lab(tmp_path)) == SYSTEM_PROMPT.rstrip() + "\n\nThe `jobs` skill describes how to submit.\n"
    assert "hpc" not in SYSTEM_PROMPT
