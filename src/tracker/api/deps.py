"""What the route modules share: the server's settings, index and annotation store (kept on the app's
state by `tracker.api.app`), a run looked up by ID, and the `id` query parameter that names a run."""

from __future__ import annotations

from typing import Annotated

from fastapi import HTTPException, Query, Request

from tracker.annotations import AnnotationStore
from tracker.config import Settings
from tracker.index import IndexStore
from tracker.models import RunRecord

# Run IDs contain `/`, so a route takes one as the query parameter `id`, never in the path.
RunId = Annotated[str, Query(alias="id")]


def settings(request: Request) -> Settings:
    return request.app.state.settings


def index(request: Request) -> IndexStore:
    return request.app.state.index


def annotations(request: Request) -> AnnotationStore:
    return request.app.state.annotations


def require_run(request: Request, run_id: str) -> RunRecord:
    """The run's index record. Raises HTTPException 404 for a run the index does not have."""
    record = index(request).get_run(run_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"unknown run {run_id!r}")
    return record
