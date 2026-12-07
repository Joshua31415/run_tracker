"""Rules and waiting for the user's answer to a tool-permission request."""

from __future__ import annotations

import asyncio
import json
import string
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from tracker.profiles import Profile

CHAIN_MARKS = (";", "&", "|", "$", "`", "\\", "\n", ">", "<")


# Allow-list, not a deny-list: bash expands braces, globs, "~", "#" comments and more that
# shlex does not model, so any character outside this set means no "approve all" key.
LIKE_SAFE_CHARS = frozenset(string.ascii_letters + string.digits + " _-=./,:+@%'\"")
# Tools that change a file, and the input key that names it.
FILE_KEYS = {"Edit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}


def is_chained(command: str) -> bool:
    """True if the command has any chaining, redirect, expansion or escape mark.

    Quotes are not parsed (conservative). "$" covers every expansion including
    $'\\x3b' (which hides a ";") and "\\" covers escapes.
    """
    return any(m in command for m in CHAIN_MARKS)


@dataclass(frozen=True)
class BashApproval:
    """What one "approve all like this" of a Bash command covers (see `Profile.approve_all_bash`)."""

    key: str  # two commands with the same key are approved alike
    label: str  # what it covers, for the approval card


def like_key(tool_name: str, tool_input: dict, profile: Profile) -> str | None:
    """Key for "approve all like this"; None when the call can never be approved that way.

    An edit's key is the tool and the file, so approval covers that file only (an approved edit of
    a lab tool must not let later edits there change what that tool does). A Bash command qualifies
    only when it has no chaining, redirect, expansion or escape mark (`is_chained`), is made only of
    LIKE_SAFE_CHARS (so shlex splits it the way bash does) and the lab profile gives it a key
    (`Profile.approve_all_bash`); anything else would let a broader command run unseen after one
    click. No other tool qualifies.
    """
    if tool_name in FILE_KEYS:
        path = tool_input.get(FILE_KEYS[tool_name])
        return f"{tool_name}:{path}" if isinstance(path, str) and path else None
    approval = _bash_approval(tool_name, tool_input, profile)
    return None if approval is None else "Bash:" + approval.key


def like_label(tool_name: str, tool_input: dict, profile: Profile) -> str:
    """What "approve all like this" covers, for the card; "" when it is not offered."""
    if like_key(tool_name, tool_input, profile) is None:
        return ""
    if tool_name in FILE_KEYS:
        return f"{tool_name} of {tool_input[FILE_KEYS[tool_name]]}"
    approval = _bash_approval(tool_name, tool_input, profile)
    return approval.label if approval is not None else ""


def _bash_approval(tool_name: str, tool_input: dict, profile: Profile) -> BashApproval | None:
    if tool_name != "Bash":
        return None
    command = str(tool_input.get("command", ""))
    if is_chained(command) or not set(command) <= LIKE_SAFE_CHARS:
        return None
    return profile.approve_all_bash(command)


def allow_answer(tool_input: dict) -> str:
    return json.dumps({"behavior": "allow", "updatedInput": tool_input})


def deny_answer(message: str) -> str:
    return json.dumps({"behavior": "deny", "message": message})


@dataclass(frozen=True)
class Decision:
    kind: Literal["approve", "approve_all", "deny", "timeout", "stopped"]
    reason: str = ""


class ApprovalWaiter:
    """One future per (chat_id, tool_use_id). `wait` runs on the event loop; `answer` may be called from any thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[tuple[str, str], tuple[asyncio.AbstractEventLoop, asyncio.Future]] = {}

    async def wait(self, chat_id: str, tool_use_id: str, timeout_s: float) -> Decision:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        key = (chat_id, tool_use_id)
        with self._lock:
            self._pending[key] = (loop, fut)
        try:
            return await asyncio.wait_for(fut, timeout_s)
        except asyncio.TimeoutError:
            return Decision("timeout")
        finally:
            with self._lock:
                if self._pending.get(key, (None, None))[1] is fut:
                    del self._pending[key]

    @staticmethod
    def _resolve(fut: asyncio.Future, decision: Decision) -> None:
        if not fut.done():
            fut.set_result(decision)

    def _send(self, loop: asyncio.AbstractEventLoop, fut: asyncio.Future, decision: Decision) -> bool:
        try:
            loop.call_soon_threadsafe(self._resolve, fut, decision)
        except RuntimeError:  # loop already closed
            return False
        return True

    def answer(self, chat_id: str, tool_use_id: str, decision: Decision) -> bool:
        with self._lock:
            entry = self._pending.pop((chat_id, tool_use_id), None)
        if entry is None:
            return False
        loop, fut = entry
        if fut.done():
            return False
        return self._send(loop, fut, decision)

    def cancel_chat(self, chat_id: str) -> None:
        with self._lock:
            keys = [k for k in self._pending if k[0] == chat_id]
            entries = [self._pending.pop(k) for k in keys]
        for loop, fut in entries:
            self._send(loop, fut, Decision("stopped"))
