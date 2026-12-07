"""Chat routes: the Claude chats of the dashboard (see `tracker.chat.runner`). All answer 404
when `[chat]` is off."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from tracker.chat.approvals import Decision
from tracker.chat.runner import Busy, ChatManager, UnknownChat

router = APIRouter(prefix="/api/chat")


class Message(BaseModel):
    text: str
    context: str = ""


class Approval(BaseModel):
    tool_use_id: str
    decision: Literal["approve", "approve_all", "deny"]
    reason: str = ""


def _manager(request: Request) -> ChatManager:
    manager = request.app.state.chat
    if manager is None:
        raise HTTPException(status_code=404, detail="the chat is off ([chat] is not in the config)")
    return manager


def _known(manager: ChatManager, chat_id: str) -> None:
    try:
        manager.get(chat_id)
    except UnknownChat:
        raise HTTPException(status_code=404, detail=f"no chat {chat_id!r}") from None


@router.get("")
def list_chats(request: Request) -> dict:
    return {"chats": _manager(request).list()}


@router.post("")
def create_chat(request: Request) -> dict:
    return _manager(request).create()


@router.get("/{chat_id}")
def get_chat(request: Request, chat_id: str) -> dict:
    manager = _manager(request)
    _known(manager, chat_id)
    return manager.get(chat_id)


@router.delete("/{chat_id}")
def close_chat(request: Request, chat_id: str) -> dict:
    manager = _manager(request)
    _known(manager, chat_id)
    manager.close(chat_id)
    return {"chats": manager.list()}


@router.post("/{chat_id}/message")
def send_message(request: Request, chat_id: str, body: Message) -> dict:
    manager = _manager(request)
    _known(manager, chat_id)
    try:
        manager.send(chat_id, body.text, body.context)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except Busy as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    return manager.get(chat_id)


@router.post("/{chat_id}/stop")
def stop_chat(request: Request, chat_id: str) -> dict:
    manager = _manager(request)
    _known(manager, chat_id)
    manager.stop(chat_id)
    return manager.get(chat_id)


@router.post("/{chat_id}/approval")
def answer_approval(request: Request, chat_id: str, body: Approval) -> dict:
    manager = _manager(request)
    _known(manager, chat_id)
    if not manager.answer(chat_id, body.tool_use_id, Decision(body.decision, body.reason)):
        raise HTTPException(status_code=409, detail="nothing waits for this approval")
    return manager.get(chat_id)
