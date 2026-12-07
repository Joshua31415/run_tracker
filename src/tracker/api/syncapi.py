"""Sync routes: the state of every source and the scheduled time, and "Sync now"."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request

from tracker.api import deps
from tracker.scheduler import SyncRunner, next_run_time
from tracker.sync import load_sync_states

router = APIRouter(prefix="/api/sync")


def _runner(request: Request) -> SyncRunner:
    return request.app.state.sync_runner


@router.get("/status")
def sync_status(request: Request) -> dict:
    """`next_run` is local time with its UTC offset, e.g. `2026-11-19T07:00:00+01:00`. Each source
    has `last_error` (the sync failed) and `last_warning` (the sync worked, but a step of its job
    launcher did not, e.g. copying the Slurm logs); each is null when there is none."""
    settings = deps.settings(request)
    return {
        "running": _runner(request).is_running(),
        "next_run": next_run_time(settings.sync_cron, datetime.now()).astimezone().isoformat(),
        "sources": [asdict(state) for state in load_sync_states(settings)],
    }


@router.post("/run", status_code=202)
def run_sync(request: Request) -> dict:
    if not _runner(request).trigger():
        raise HTTPException(status_code=409, detail="a sync is already running")
    return {"started": True}
