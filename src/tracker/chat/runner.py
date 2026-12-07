"""Runs the chats: one detached Claude Code CLI process per request, and the `approve` tool.

`send` starts `claude -p --output-format stream-json` in the lab checkout, with the prompt on stdin
and its output in `<state_dir>/chat/stream-<chat id>.jsonl`. Claude's own permission modes never
apply: the command sets `--permission-mode manual`, reads only the project's settings (and refuses
to start while those hold rules or hooks that would decide a tool call themselves), and sends every
tool call outside `[chat] allow` to the tracker's `approve` tool, which waits for the user's click.
A request's MCP config file passes the chat ID and a random token as headers; `approve` refuses
any call without the current token of a running request, and the token, the file and the "approve
all like this" rules end with the request.

Under the service each request runs in its own systemd scope (`experiment-tracker-chat-<chat
id>-<n>.scope`), so a restart of the service does not end it; a server started by hand starts it
as a detached process group. A thread follows the output file from the stored offset and turns its
lines into log lines (as the ai-tools Claude tab does). After a restart the manager follows a
running request again by its PID, with the token of its MCP config file, so that its later tool
calls can still be approved; one that ended meanwhile is finished from what is left in the file. An
approval that was pending is gone then (Claude's tool call failed with the old server), and so are
the request's "approve all like this" rules.

All chat state, and every save of `chats.json`, is guarded by one lock, held only briefly.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, Request

from tracker import systemd
from tracker.api.auth import access_token
from tracker.chat.approvals import ApprovalWaiter, Decision, allow_answer, deny_answer, like_key, like_label
from tracker.chat.events import parse_event, tool_detail
from tracker.chat.mcp import McpTool, ToolError, register
from tracker.chat.store import Chat, ChatStore, LogKind, LogLine, PendingApproval, Status
from tracker.config import ChatCfg, Settings
from tracker.profiles import Profile

SYSTEM_PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")


def system_prompt(profile: Profile) -> str:
    """The dashboard's instructions for the chat, then the lab's own (`Profile.chat_prompt`)."""
    lab = profile.chat_prompt.strip()
    return SYSTEM_PROMPT if not lab else f"{SYSTEM_PROMPT.rstrip()}\n\n{lab}\n"
POLL_S = 0.3  # how often the follow thread reads new output
JOIN_TIMEOUT_S = 5.0
TITLE_CHARS = 60
ERROR_LINES = 40  # lines of the CLI's own (non-JSON) output kept for the error message
ERROR_CHARS = 2000
MCP_TIMEOUT_EXTRA_MIN = 5  # the MCP call outlives the approval timeout by this
_SECONDS_PER_MINUTE = 60  # tests make the approval timeout short through this
DROPPED_ENV = ("PYTHONPATH", "VIRTUAL_ENV")

BAD_TOKEN = "unknown or expired chat token"
DENIED = "The user denied this in the dashboard"
NO_ANSWER = "No answer in the dashboard within {n} minutes."
STOPPED_ANSWER = "The user stopped this request."
RESTARTED = "The dashboard restarted while this waited for approval; Claude was told it failed."
NO_TOKEN = "Approvals for this request are not possible after the dashboard restarted; stop it and ask again."
ENDED_UNSEEN = "Claude ended while the dashboard was down; its last steps may be missing"

# Project settings that let Claude Code decide a tool call before it reaches `approve`.
UNSAFE_PERMISSIONS = ("allow", "ask", "defaultMode", "additionalDirectories")
SETTINGS_FILES = ("settings.json", "settings.local.json")
UNSAFE_SETTINGS = ("The chat will not start while {file} sets {key}: Claude Code would use those {what} and skip "
                   "the dashboard's approvals. Remove them or move them to your user settings.")
BAD_SETTINGS = "The chat will not start while {file} cannot be read as Claude Code settings: {error}"

log = logging.getLogger(__name__)


class Busy(RuntimeError):
    """A message while the chat works."""


class UnknownChat(KeyError):
    """No chat has this ID."""


@dataclass(eq=False)
class _Request:
    """What the manager knows of a request in progress (until its follow thread ends); not stored."""

    chat: Chat  # the chat it belongs to; a closed chat is replaced by a new object
    token: str | None = None  # None after a stop (or a restart without the MCP file): `approve` refuses then
    like: set[str] = field(default_factory=set)  # "approve all like this" keys
    asked: set[str] = field(default_factory=set)  # tool_use_ids that went through `approve`
    proc: subprocess.Popen | None = None  # None when started by an earlier server
    result_error: bool | None = None  # from the final "result" event
    errors: list[str] = field(default_factory=list)  # the CLI's non-JSON lines
    thread: threading.Thread | None = None


def _alive(pid: int | None) -> bool:
    """Whether the process `pid` runs (a zombie does not)."""
    if not pid:
        return False
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rsplit(")", 1)[-1].split()[0] not in ("Z", "X")


def _settings_refusal(cfg: ChatCfg) -> str | None:
    """Why the chat must not start because of the project's Claude Code settings, or None.

    The CLI reads `.claude/settings.json` and `.claude/settings.local.json` of the project
    (`--setting-sources project`); allow/ask rules, a default mode, extra directories or hooks there
    would decide tool calls without the dashboard. The same files of each `add_dirs` folder count too.
    """
    for folder in [cfg.cwd, *(cfg.cwd / d for d in cfg.add_dirs)]:
        for name in SETTINGS_FILES:
            path = folder / ".claude" / name
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("not a JSON object")
                permissions = data.get("permissions", {})
                if not isinstance(permissions, dict):
                    raise ValueError("permissions is not a JSON object")
            except (FileNotFoundError, NotADirectoryError):
                continue
            except (OSError, ValueError) as e:
                return BAD_SETTINGS.format(file=path, error=e)
            if "hooks" in data:
                return UNSAFE_SETTINGS.format(file=path, key="hooks", what="hooks")
            for key in UNSAFE_PERMISSIONS:
                if key in permissions:
                    return UNSAFE_SETTINGS.format(file=path, key=f"permissions.{key}", what="rules")
    return None


def _new_lines(path: Path, offset: int, final: bool) -> tuple[list[str], int]:
    """The complete lines of `path` after byte `offset` (also an unfinished last one when `final`)
    and the offset after them."""
    try:
        with path.open("rb") as f:
            f.seek(offset)
            data = f.read()
    except FileNotFoundError:
        return [], offset
    if not final:
        data = data[:data.rfind(b"\n") + 1]
    return [x.decode("utf-8", "replace") for x in data.split(b"\n") if x.strip()], offset + len(data)


class ChatManager:
    def __init__(self, settings: Settings, cfg: ChatCfg) -> None:
        self.settings = settings
        self.cfg = cfg
        self.folder = settings.state_dir / "chat"
        self._store = ChatStore(self.folder)
        self._lock = threading.RLock()
        self._closing = threading.Event()
        self._waiter = ApprovalWaiter()
        self._live: dict[str, _Request] = {}  # chat id -> its request in progress
        self._chats: dict[str, Chat] = {c.id: c for c in self._load()}
        if not self._chats:
            self._chats["1"] = Chat(id="1")
        with self._lock:
            for chat in self._chats.values():
                if chat.pending is not None:
                    chat.pending = None
                    self._add(chat, LogKind.APPROVAL, RESTARTED)
                if chat.status is Status.RUNNING:
                    alive = _alive(chat.pid)
                    token = self._read_token(chat.id) if alive else None
                    if alive and token is None:
                        self._add(chat, LogKind.ERROR, NO_TOKEN)
                    self._start_following(chat.id, _Request(chat, token=token))
            self._save()

    def _read_token(self, chat_id: str) -> str | None:
        """The token in the chat's MCP config file (the running request's, after a restart), or None."""
        try:
            headers = json.loads(self._mcp_file(chat_id).read_text())["mcpServers"]["tracker"]["headers"]
            token = headers["X-Tracker-Token"]
            return token if headers["X-Tracker-Chat"] == chat_id and isinstance(token, str) and token else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _load(self) -> list[Chat]:
        try:
            return self._store.load()
        except Exception as e:  # a corrupt file must not stop the service
            aside = self._store.path.with_name(f"{self._store.path.name}.corrupt-{int(time.time())}")
            try:
                os.replace(self._store.path, aside)
            except OSError:
                aside = None
            log.warning("could not read %s (%s); moved it to %s and started without chats",
                        self._store.path, e, aside)
            return []

    # --- the chats ---

    def list(self) -> list[dict]:
        with self._lock:
            return [c.summary() for c in self._chats.values()]

    def get(self, chat_id: str) -> dict:
        with self._lock:
            return self._chat(chat_id).state()

    def create(self) -> dict:
        with self._lock:
            chat = Chat(id=str(max((int(i) for i in self._chats), default=0) + 1))
            self._chats[chat.id] = chat
            self._save()
            return chat.state()

    def close(self, chat_id: str) -> None:
        """Stop the chat and forget it; the last one is cleared instead, so one always remains."""
        self.stop(chat_id)
        with self._lock:
            old = self._chat(chat_id)
            if len(self._chats) == 1:  # keeps counting requests, so scope names do not repeat
                self._chats[chat_id] = Chat(id=chat_id, request=old.request)
            else:
                del self._chats[chat_id]
            self._save()

    def _chat(self, chat_id: str) -> Chat:
        chat = self._chats.get(chat_id)
        if chat is None:
            raise UnknownChat(chat_id)
        return chat

    def _add(self, chat: Chat, kind: LogKind, text: str, context: str = "") -> None:
        chat.add(LogLine(kind, text, context), self.cfg.log_lines)

    def _save(self) -> None:
        """Write all chats; call it holding `_lock`. A failed write is logged; the next one retries."""
        try:
            self._store.save(list(self._chats.values()))
        except OSError:
            log.exception("could not save the chats")

    def _token(self, chat_id: str) -> str | None:
        """For tests: the token of the chat's running request."""
        with self._lock:
            live = self._live.get(chat_id)
            return live.token if live else None

    def _mcp_file(self, chat_id: str) -> Path:
        return self.folder / f"mcp-{chat_id}.json"

    def _stream_file(self, chat_id: str) -> Path:
        return self.folder / f"stream-{chat_id}.jsonl"

    # --- a request ---

    def send(self, chat_id: str, text: str, context: str) -> None:
        """Start a request of the chat. ValueError on an empty text, Busy while one runs."""
        text, context = text.strip(), context.strip()
        if not text:
            raise ValueError("empty message")
        in_scope = False
        if systemd.service_unit() is not None:
            if systemd.scopes_work():
                in_scope = True
            else:
                log.warning("systemd-run --user --scope does not work; the chat runs inside the service,"
                            " so a stop or restart of the service ends it")
        refusal = _settings_refusal(self.cfg)
        with self._lock:
            chat = self._chat(chat_id)
            if chat_id in self._live or chat.status is Status.RUNNING:
                raise Busy("Claude is still working on the last message")
            chat.title = chat.title or text.splitlines()[0][:TITLE_CHARS]
            self._add(chat, LogKind.PROMPT, text, context)
            if refusal is not None:
                self._add(chat, LogKind.ERROR, refusal)
                chat.status = Status.ERROR
                self._save()
                return
            chat.request += 1
            live = _Request(chat, token=secrets.token_urlsafe(24))
            mcp_file = self._mcp_file(chat_id)
            command = self._command(mcp_file, chat.session_id)
            if in_scope:
                command = systemd.scope_command(command, unit=f"experiment-tracker-chat-{chat_id}-{chat.request}")
            env = {k: v for k, v in os.environ.items() if k not in DROPPED_ENV}
            env["PATH"] = os.pathsep.join([*map(str, self.cfg.path), *([env["PATH"]] if env.get("PATH") else [])])
            prompt = f"Dashboard context:\n{context}\n\n{text}" if context else text
            try:
                self._write_mcp_file(mcp_file, chat_id, live.token)
                with tempfile.TemporaryFile("w+", encoding="utf-8") as stdin, \
                        self._stream_file(chat_id).open("wb") as out:
                    stdin.write(prompt)
                    stdin.seek(0)
                    # Its own session, so that Stop reaches everything Claude started.
                    live.proc = subprocess.Popen(command, cwd=self.cfg.cwd, env=env, stdin=stdin, stdout=out,
                                                 stderr=subprocess.STDOUT, start_new_session=True)
            except OSError as e:
                mcp_file.unlink(missing_ok=True)
                self._add(chat, LogKind.ERROR, f"Could not start Claude Code: {e}")
                chat.status = Status.ERROR
                self._save()
                return
            chat.status, chat.pid, chat.offset, chat.started = Status.RUNNING, live.proc.pid, 0, time.time()
            self._save()
            self._start_following(chat_id, live)

    def _command(self, mcp_file: Path, session_id: str | None) -> list[str]:
        cfg = self.cfg
        command = [str(cfg.claude), "-p", "--output-format", "stream-json", "--verbose", "--model", cfg.model,
                   "--permission-mode", "manual", "--setting-sources", "project",
                   "--settings", json.dumps({"permissions": {"allow": list(cfg.allow)}}),
                   "--mcp-config", str(mcp_file), "--strict-mcp-config",
                   "--permission-prompt-tool", "mcp__tracker__approve", "--append-system-prompt", system_prompt(self.settings.profile)]
        for folder in cfg.add_dirs:
            command += ["--add-dir", folder]
        if session_id:
            command += ["--resume", session_id]
        return command

    def _write_mcp_file(self, path: Path, chat_id: str, token: str) -> None:
        headers = {"X-Tracker-Chat": chat_id, "X-Tracker-Token": token}
        if self.settings.require_token:  # `/mcp` needs the access token as `/api` does (see `TokenGuard`)
            headers["Authorization"] = f"Bearer {access_token(self.settings)}"
        server = {"type": "http", "url": f"http://127.0.0.1:{self.settings.port}/mcp", "headers": headers,
                  "timeout": (self.cfg.approval_timeout_minutes + MCP_TIMEOUT_EXTRA_MIN) * 60_000}
        path.unlink(missing_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # it holds the token
        with os.fdopen(fd, "w") as f:
            json.dump({"mcpServers": {"tracker": server}}, f)

    def stop(self, chat_id: str) -> None:
        """End the chat's request and everything it started (SIGTERM to its process group)."""
        with self._lock:
            chat = self._chat(chat_id)
            if chat.status is not Status.RUNNING:
                return
            live = self._live.get(chat_id)
            if live is not None:
                live.token = None
            alive = live.proc.poll() is None if live is not None and live.proc is not None else _alive(chat.pid)
            if alive and chat.pid:
                try:
                    os.killpg(chat.pid, signal.SIGTERM)
                except OSError:
                    pass
            chat.status, chat.pending = Status.STOPPED, None
            self._add(chat, LogKind.ERROR, "stopped")
            self._save()
        self._waiter.cancel_chat(chat_id)

    def shutdown(self) -> None:
        """Stop following (at server shutdown); Claude's processes keep running."""
        self._closing.set()
        with self._lock:
            threads = [live.thread for live in self._live.values() if live.thread is not None]
        for thread in threads:
            thread.join(JOIN_TIMEOUT_S)

    # --- following the output ---

    def _start_following(self, chat_id: str, live: _Request) -> None:
        self._live[chat_id] = live
        live.thread = threading.Thread(target=self._follow, args=(chat_id, live), daemon=True,
                                       name=f"chat-{chat_id}")
        live.thread.start()

    def _follow(self, chat_id: str, live: _Request) -> None:
        try:
            self._read(chat_id, live)
        except Exception:
            log.exception("following chat %s failed", chat_id)
        if self._closing.is_set():
            return
        try:
            self._finish(chat_id, live)
        except Exception:
            log.exception("ending chat %s failed", chat_id)
            with self._lock:
                if self._live.get(chat_id) is live:
                    del self._live[chat_id]

    def _read(self, chat_id: str, live: _Request) -> None:
        with self._lock:
            offset, pid = live.chat.offset, live.chat.pid
        stream = self._stream_file(chat_id)
        while True:
            alive = live.proc.poll() is None if live.proc is not None else _alive(pid)
            lines, offset = _new_lines(stream, offset, final=not alive)
            if lines:
                self._apply(chat_id, live, lines, offset)
            if not alive or self._closing.wait(POLL_S):
                return

    def _apply(self, chat_id: str, live: _Request, lines: list[str], offset: int) -> None:
        with self._lock:
            chat = self._chats.get(chat_id)
            if chat is not live.chat:  # closed meanwhile
                return
            for line in lines:
                try:
                    update = parse_event(line)
                except Exception:  # a malformed event is shown like the CLI's own output
                    update = None
                if update is None or update.not_json is not None:
                    live.errors = [*live.errors, line.rstrip()][-ERROR_LINES:]
                    continue
                if update.session_id:
                    chat.session_id = update.session_id
                for x in update.lines:
                    chat.add(x, self.cfg.log_lines)
                if update.result_error is not None:
                    live.result_error = update.result_error
                for denial in update.denials:
                    if isinstance(denial, dict) and denial.get("tool_use_id") not in live.asked:
                        self._add(chat, LogKind.ERROR, _blocked(denial))
            chat.offset = offset
            self._save()

    def _finish(self, chat_id: str, live: _Request) -> None:
        code = live.proc.wait() if live.proc is not None else None
        with self._lock:
            live.token = None
            live.like.clear()
            chat = self._chats.get(chat_id)
            if chat is live.chat:
                chat.pending = None
                if chat.status is Status.RUNNING:
                    failed = live.result_error if live.result_error is not None else bool(code)
                    if live.result_error is None and code is None:
                        failed = True
                        self._add(chat, LogKind.ERROR, ENDED_UNSEEN)
                    elif failed and code:
                        self._add(chat, LogKind.ERROR,
                                  "\n".join(live.errors)[-ERROR_CHARS:] or f"Claude Code exited with code {code}")
                    chat.status = Status.ERROR if failed else Status.DONE
                self._save()
            self._mcp_file(chat_id).unlink(missing_ok=True)
            self._stream_file(chat_id).unlink(missing_ok=True)
            if self._live.get(chat_id) is live:
                del self._live[chat_id]
        self._waiter.cancel_chat(chat_id)

    # --- approvals ---

    def answer(self, chat_id: str, tool_use_id: str, decision: Decision) -> bool:
        """Answer the chat's pending approval; False when it no longer waits."""
        with self._lock:
            self._chat(chat_id)
        return self._waiter.answer(chat_id, tool_use_id, decision)

    async def approve(self, chat_id: str, token: str, tool_name: str, tool_input: dict, tool_use_id: str) -> str:
        """The `approve` tool: allow or deny one tool call of a running request, as the user says."""
        key = like_key(tool_name, tool_input, self.settings.profile)
        detail = tool_detail(tool_name, tool_input)
        with self._lock:
            live = self._live.get(chat_id)
            chat = self._chats.get(chat_id)
            if (chat is None or live is None or live.token is None
                    or not secrets.compare_digest(live.token.encode(), token.encode())):
                raise ToolError(BAD_TOKEN)
            live.asked.add(tool_use_id)
            if key is not None and key in live.like:
                self._add(chat, LogKind.APPROVAL, f"Approved (like an earlier one): {detail}")
                self._save()
                return allow_answer(tool_input)
            chat.pending = PendingApproval(tool_use_id, tool_name, tool_input, time.time(), key is not None,
                                           like_label(tool_name, tool_input, self.settings.profile) if key is not None else "")
            self._add(chat, LogKind.APPROVAL, f"Asked: {detail}")
            self._save()
        minutes = self.cfg.approval_timeout_minutes
        decision = await self._waiter.wait(chat_id, tool_use_id, minutes * _SECONDS_PER_MINUTE)
        with self._lock:
            if chat.pending is not None and chat.pending.tool_use_id == tool_use_id:
                chat.pending = None
            if decision.kind == "approve_all" and key is not None and live.token is not None:
                live.like.add(key)
                said, answer = "Approved all like this", allow_answer(tool_input)
            elif decision.kind in ("approve", "approve_all"):
                said, answer = "Approved", allow_answer(tool_input)
            elif decision.kind == "deny":
                reason = decision.reason.strip()
                said = f"Denied: {reason}" if reason else "Denied"
                answer = deny_answer(f"{DENIED}: {reason}" if reason else f"{DENIED}.")
            elif decision.kind == "timeout":
                said, answer = f"No answer within {minutes} minutes", deny_answer(NO_ANSWER.format(n=minutes))
            else:
                said, answer = "Stopped", deny_answer(STOPPED_ANSWER)
            if self._chats.get(chat_id) is chat:  # not closed meanwhile
                self._add(chat, LogKind.APPROVAL, said)
                self._save()
        return answer


def _blocked(denial: dict) -> str:
    args = denial.get("tool_input")
    args = args if isinstance(args, dict) else {}
    what = args.get("command") or args.get("file_path") or args.get("notebook_path") or ""
    return f"Blocked: {denial.get('tool_name', 'tool')} {what}".strip()


APPROVE_DESCRIPTION = ("Asks the user in the dashboard to allow a tool call (Claude Code's permission prompt "
                       "tool). Not for calling directly.")
APPROVE_SCHEMA = {"type": "object", "properties": {
    "tool_name": {"type": "string"}, "input": {"type": "object"}, "tool_use_id": {"type": "string"}},
    "required": ["tool_name", "input"]}


def register_approve_tool(manager_of: Callable[[FastAPI], ChatManager | None]) -> None:
    """Register the `approve` MCP tool; it finds the chat by the X-Tracker-Chat/X-Tracker-Token headers."""

    async def handler(request: Request, args: dict) -> str:
        manager = manager_of(request.app)
        chat_id = request.headers.get("x-tracker-chat")
        token = request.headers.get("x-tracker-token")
        if manager is None or not chat_id or not token:
            raise ToolError(BAD_TOKEN)
        tool_name, tool_input = args.get("tool_name"), args.get("input")
        tool_use_id = args.get("tool_use_id") or f"approval-{secrets.token_hex(8)}"
        if not isinstance(tool_name, str) or not isinstance(tool_input, dict) or not isinstance(tool_use_id, str):
            raise ToolError("tool_name must be a string, input an object and tool_use_id a string")
        return await manager.approve(chat_id, token, tool_name, tool_input, tool_use_id)

    register(McpTool("approve", APPROVE_DESCRIPTION, APPROVE_SCHEMA, handler))
