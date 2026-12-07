"""One line of the CLI's stream-json output, as log lines."""

import json

from tracker.chat.events import parse_event
from tracker.chat.store import LogKind


def assistant(*blocks, session="s1"):
    return json.dumps({"type": "assistant", "message": {"content": list(blocks)}, "session_id": session})


def tool(name, **args):
    return {"type": "tool_use", "id": "toolu_1", "name": name, "input": args}


def test_text_and_tool_lines():
    up = parse_event(assistant({"type": "text", "text": "Looking"}, {"type": "text", "text": ""},
                               tool("Bash", command="ls -l\nmore", description="d")))
    assert [(x.kind, x.text) for x in up.lines] == [(LogKind.TEXT, "Looking"), (LogKind.TOOL, "Bash: ls -l")]
    assert parse_event(assistant(tool("Read", file_path="/a/b/c.py"))).lines[0].text == "Read: c.py"
    assert parse_event(assistant(tool("Grep", pattern="foo"))).lines[0].text == "Grep: foo"
    assert parse_event(assistant(tool("WebFetch"))).lines[0].text == "WebFetch"
    long = parse_event(assistant(tool("Bash", command="x" * 300))).lines[0].text
    assert long == "Bash: " + "x" * 200


def test_tracker_tool_detail():
    assert parse_event(assistant(tool("mcp__tracker__runs", project="gait"))).lines[0].text == "tracker: runs gait"
    assert parse_event(assistant(tool("mcp__tracker__run", run_id="a/b"))).lines[0].text == "tracker: run a/b"
    assert parse_event(assistant(tool("mcp__tracker__compare", run_ids=["r1", "r2"]))).lines[0].text == "tracker: compare r1"
    assert parse_event(assistant(tool("mcp__tracker__scalars", tags=["t1"]))).lines[0].text == "tracker: scalars t1"
    assert parse_event(assistant(tool("mcp__tracker__projects"))).lines[0].text == "tracker: projects"


def test_approve_tool_use_not_logged():
    assert parse_event(assistant(tool("mcp__tracker__approve", tool_use_id="x"))).lines == []


def test_result_error_line_and_denials():
    denial = {"tool_name": "Bash", "tool_use_id": "t", "tool_input": {"command": "rm"}}
    up = parse_event(json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True,
                                 "result": "boom", "permission_denials": [denial], "session_id": "s"}))
    assert up.result_error is True
    assert [(x.kind, x.text) for x in up.lines] == [(LogKind.ERROR, "boom")]
    assert up.denials == [denial]
    up = parse_event(json.dumps({"type": "result", "subtype": "error_x", "is_error": True}))
    assert up.lines[0].text == "error_x"
    ok = parse_event(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done"}))
    assert ok.result_error is False and ok.lines == [] and ok.denials == []


def test_session_id_taken_from_any_event():
    assert parse_event(json.dumps({"type": "system", "subtype": "init", "session_id": "abc"})).session_id == "abc"
    assert parse_event(json.dumps({"type": "user", "message": {"content": []}, "session_id": "u"})).session_id == "u"
    assert parse_event(assistant(tool("Bash", command="x"), session="z")).session_id == "z"


def test_non_json_line():
    up = parse_event("Error: bad flag")
    assert up.not_json == "Error: bad flag" and up.lines == [] and up.session_id is None
    assert parse_event("[1, 2]").not_json == "[1, 2]"
