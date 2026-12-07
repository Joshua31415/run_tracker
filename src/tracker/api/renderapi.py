"""Render routes: whether a render runs and how far it is (see `tracker.render_progress`), and
Claude's fixes of failed renders (see `tracker.render_fix`)."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Request

from tracker.api import deps
from tracker.render_fix import read_records
from tracker.render_progress import is_render_running, read_progress

router = APIRouter(prefix="/api/render")


def render_status(request: Request) -> dict:
    """`progress` is the running render's, or the last one's when none runs (None if there never
    was one). `enabled` is False without a `[render]` section in config.toml."""
    settings = deps.settings(request)
    progress = read_progress(settings)
    return {
        "enabled": settings.render is not None,
        "running": is_render_running(settings),
        "progress": asdict(progress) if progress is not None else None,
    }


router.add_api_route("/status", render_status, methods=["GET"])


FIX_FIELDS = ("id", "status", "error", "lab_commit", "checkpoints", "model", "started_at", "finished_at", "summary",
              "diagnosis", "cause", "fixed", "verified", "verification", "follow_up", "branches", "cost_usd", "failure")


def render_fixes(request: Request) -> dict:
    """The fixer's state (`enabled` False without `[render.fix]`) and every investigation's record,
    the newest first."""
    fixer = request.app.state.render_fixer
    return {**fixer.status(),
            "fixes": [{key: record.get(key) for key in FIX_FIELDS} for record in read_records(deps.settings(request))]}


router.add_api_route("/fixes", render_fixes, methods=["GET"])
