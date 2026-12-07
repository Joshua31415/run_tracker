"""Run description routes: the describer's status, an experiment's summary, and writing an
experiment's descriptions again (see `tracker.describe`)."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from tracker.describe import Describer

router = APIRouter(prefix="/api")


class Regenerate(BaseModel):
    experiment: str


def _describer(request: Request) -> Describer:
    return request.app.state.describer


@router.get("/describe/status")
def describe_status(request: Request) -> dict:
    return _describer(request).status()


@router.get("/experiment_description")
def get_experiment_description(request: Request, experiment: str) -> dict:
    """The experiment's summary row; 404 when it was never described or tried."""
    row = request.app.state.annotations.experiment_description(experiment)
    if row is None:
        raise HTTPException(status_code=404, detail=f"no description for project {experiment!r}")
    return asdict(row)


@router.post("/experiment_description/regenerate", status_code=202)
def regenerate_experiment_description(request: Request, body: Regenerate) -> dict:
    """Start writing the experiment's lines and summary again. 404 when `[describe]` is off or no
    run has that experiment; 409 while descriptions are being written."""
    describer = _describer(request)
    if not describer.enabled:
        raise HTTPException(status_code=404, detail="Descriptions are off: config.toml has no [describe] section.")
    if not any(r.experiment == body.experiment for r in request.app.state.index.list_runs()):
        raise HTTPException(status_code=404, detail=f"unknown project {body.experiment!r}")
    if not describer.regenerate(body.experiment):
        raise HTTPException(status_code=409, detail="Descriptions are being written; try again when done.")
    return {"started": True}
