"""One line of the CLI's `--output-format stream-json --verbose` output, as log lines.

`parse_event` is pure: it returns what the line adds (session id, log lines, the final result)
and the runner decides what to do with it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from tracker.chat.store import LogKind, LogLine

BASH_CHARS = 200
TRACKER_PREFIX = "mcp__tracker__"


@dataclass
class EventUpdate:
    session_id: str | None = None
    lines: list[LogLine] = field(default_factory=list)
    result_error: bool | None = None  # set by the final "result" event
    denials: list[dict] = field(default_factory=list)  # result.permission_denials, as given
    not_json: str | None = None  # a line that is not JSON (the CLI's own error output)


def tool_detail(name: str, args: dict) -> str:
    """A short description of a tool call for the log."""
    if name == "Bash":
        first = str(args.get("command", "")).split("\n", 1)[0]
        return f"Bash: {first[:BASH_CHARS]}"
    if name in ("Read", "Edit", "Write"):
        path = str(args.get("file_path", ""))
        return f"{name}: {path.rsplit('/', 1)[-1]}" if path else name
    if name in ("Glob", "Grep"):
        pattern = args.get("pattern")
        return f"{name}: {pattern}" if pattern else name
    if name.startswith(TRACKER_PREFIX):
        text = f"tracker: {name[len(TRACKER_PREFIX):]}"
        extra = args.get("run_id") or args.get("project")
        for key in ("run_ids", "tags"):
            items = args.get(key)
            if not extra and isinstance(items, list) and items:
                extra = items[0]
        return f"{text} {extra}" if extra else text
    return name


def parse_event(line: str) -> EventUpdate:
    try:
        event = json.loads(line)
    except ValueError:
        return EventUpdate(not_json=line)
    if not isinstance(event, dict):
        return EventUpdate(not_json=line)
    update = EventUpdate(session_id=event.get("session_id"))
    kind = event.get("type")
    if kind == "assistant":
        content = (event.get("message") or {}).get("content") or []
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and str(block.get("text", "")).strip():
                update.lines.append(LogLine(LogKind.TEXT, block["text"]))
            elif block.get("type") == "tool_use":
                name = block.get("name", "")
                if name == f"{TRACKER_PREFIX}approve":
                    continue
                update.lines.append(LogLine(LogKind.TOOL, tool_detail(name, block.get("input") or {})))
    elif kind == "result":
        update.result_error = bool(event.get("is_error"))
        update.denials = list(event.get("permission_denials") or [])
        if update.result_error:
            update.lines.append(LogLine(LogKind.ERROR, str(event.get("result") or event.get("subtype") or "error")))
    return update
