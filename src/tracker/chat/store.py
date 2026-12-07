"""The chats and their JSON file.

A `Chat` is one conversation with the Claude Code CLI: its status, the log lines the page shows,
and the approval it waits for. `ChatStore` keeps all chats in `chats.json`, written through a
temp file and `os.replace` so a crash never leaves a half-written file.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path


class Status(StrEnum):
    IDLE = "idle"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    STOPPED = "stopped"


class LogKind(StrEnum):
    PROMPT = "prompt"
    TEXT = "text"
    TOOL = "tool"
    APPROVAL = "approval"
    ERROR = "error"


@dataclass
class LogLine:
    kind: LogKind
    text: str
    context: str = ""  # only on PROMPT lines


@dataclass
class PendingApproval:
    tool_use_id: str
    tool_name: str
    input: dict
    asked_at: float
    like: bool  # "Approve all like this" is offered
    like_label: str = ""  # what it would cover (older state files have none)


@dataclass
class Chat:
    id: str
    title: str = ""
    status: Status = Status.IDLE
    pid: int | None = None
    session_id: str | None = None
    started: float = 0.0
    offset: int = 0  # bytes of the CLI's output file already read
    request: int = 0  # counts requests; names the scope
    log: list[LogLine] = field(default_factory=list)
    pending: PendingApproval | None = None

    def add(self, line: LogLine, keep: int) -> None:
        """Append a line and keep the last `keep` lines."""
        self.log.append(line)
        if len(self.log) > keep:
            del self.log[:len(self.log) - keep]

    def summary(self) -> dict:
        return {"id": self.id, "title": self.title, "status": str(self.status),
                "waiting": self.pending is not None}

    def state(self) -> dict:
        return {**self.summary(),
                "log": [{"kind": str(x.kind), "text": x.text, "context": x.context} for x in self.log],
                "pending": asdict(self.pending) if self.pending else None}


def chat_from_dict(d: dict) -> Chat:
    pending = d.get("pending")
    return Chat(
        id=d["id"], title=d.get("title", ""), status=Status(d.get("status", "idle")), pid=d.get("pid"),
        session_id=d.get("session_id"), started=d.get("started", 0.0), offset=d.get("offset", 0),
        request=d.get("request", 0),
        log=[LogLine(LogKind(x["kind"]), x["text"], x.get("context", "")) for x in d.get("log", [])],
        pending=PendingApproval(**pending) if pending else None,
    )


class ChatStore:
    def __init__(self, folder: Path):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "chats.json"

    def load(self) -> list[Chat]:
        if not self.path.exists():
            return []
        return [chat_from_dict(d) for d in json.loads(self.path.read_text())]

    def save(self, chats: list[Chat]) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        try:
            tmp.write_text(json.dumps([{**asdict(c), "status": str(c.status),
                                        "log": [{**asdict(x), "kind": str(x.kind)} for x in c.log]}
                                       for c in chats]))
            os.replace(tmp, self.path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
