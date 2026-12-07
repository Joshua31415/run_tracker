"""Run policy routes: play a run's checkpoint in the lab on the desktop, and stop it (see
`tracker.play`). Run IDs travel in the query (`id`) or the body."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from tracker.api.deps import RunId
from tracker.play import Player, PlayRefused, UnknownRun

router = APIRouter(prefix="/api/play")


class Start(BaseModel):
    run_id: str
    checkpoint: str | None = None  # a checkpoint file name of the run; None: the newest


class Stop(BaseModel):
    """Empty; a JSON body is required, so that a plain cross-site form post cannot stop."""


def _player(request: Request) -> Player:
    return request.app.state.player


@router.get("/status")
def play_status(request: Request) -> dict:
    return _player(request).status()


@router.get("/check")
def play_check(request: Request, run_id: RunId, checkpoint: str | None = None) -> dict:
    try:
        return _player(request).check(run_id, checkpoint)
    except UnknownRun:
        raise HTTPException(status_code=404, detail=f"unknown run {run_id!r}") from None


@router.post("/start", status_code=202)
def play_start(request: Request, body: Start) -> dict:
    """409 with the reason when it cannot start; 404 for a run that is not in the index."""
    try:
        return _player(request).start(body.run_id, body.checkpoint)
    except UnknownRun:
        raise HTTPException(status_code=404, detail=f"unknown run {body.run_id!r}") from None
    except PlayRefused as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@router.post("/stop", status_code=202)
def play_stop(request: Request, body: Stop) -> dict:
    return _player(request).stop()
