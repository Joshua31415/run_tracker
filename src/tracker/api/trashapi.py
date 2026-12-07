"""Routes for deleting runs (see `tracker.trash`): delete, list the deleted runs, restore, and
remove a deleted run's files for good. Run IDs travel in the body."""

from __future__ import annotations

import time
from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from tracker import trash
from tracker.api import deps
from tracker.status import RUNNING

router = APIRouter(prefix="/api/runs")

RESTORE_WAIT_S = 10.0


class RunIds(BaseModel):
    ids: list[str]


def _deleted_json(request: Request) -> list[dict]:
    """Every deleted run, newest first. `purge_after` is when its files are removed for good;
    None once they are (`purged_at`). `local`: a run of a local source, whose folder is in the
    trash (see `tracker.trash`)."""
    settings = deps.settings(request)
    keep_s = settings.trash_keep_days * trash.DAY_S
    return [{**asdict(record), "purge_after": record.deleted_at + keep_s if record.purged_at is None else None,
             "local": trash.is_local(settings, record.run_id)}
            for record in deps.annotations(request).deleted_runs()]


@router.get("/deleted")
def list_deleted(request: Request) -> list[dict]:
    return _deleted_json(request)


@router.post("/delete")
def delete_runs(request: Request, body: RunIds) -> list[dict]:
    """Take the runs out of the dashboard and the sync; the folders of local runs move to the
    trash. Their files stay on disk for `trash.keep_days` days. 400 for an ID that is no run and
    for a local run that is still training, 409 when a local run's folder cannot be moved (then
    no run is deleted). Returns every deleted run."""
    settings = deps.settings(request)
    try:
        for run_id in body.ids:
            trash.check_deletable(settings, run_id)
            record = deps.index(request).get_run(run_id)
            if record is None:  # a well-formed ID alone could name any folder under a local source
                raise ValueError(f"{run_id} is no run in the index")
            if trash.is_local(settings, run_id) and record.status == RUNNING:
                raise ValueError(f"{run_id} is still training on this computer; stop it before deleting the run")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    try:
        trash.move_to_trash(settings, body.ids)
    except OSError as e:
        raise HTTPException(status_code=409, detail=f"could not move the run folder to the trash: {e}") from None
    deps.annotations(request).mark_deleted(body.ids, time.time())
    deps.index(request).remove_runs(body.ids)
    runner = request.app.state.sync_runner
    if runner.is_running():  # a running index build may put a run back; build again after it
        runner.index_soon()
    return _deleted_json(request)


@router.post("/restore")
def restore_runs(request: Request, body: RunIds) -> list[dict]:
    """Undo a deletion; the folders of local runs move back from the trash. The runs show again
    after the index build this starts; an ssh run whose files were already removed comes back with
    the next sync, if its source still has it. 400 for a local run whose files were removed, 409
    when a local run's folder cannot be moved back (then no run is restored)."""
    settings = deps.settings(request)
    try:
        trash.check_restorable(settings, deps.annotations(request), body.ids)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    try:
        trash.move_back(settings, body.ids)
    except OSError as e:
        raise HTTPException(status_code=409, detail=f"could not move the run folder back: {e}") from None
    deps.annotations(request).unmark_deleted(body.ids)
    runner = request.app.state.sync_runner
    runner.index_soon()
    runner.wait(RESTORE_WAIT_S)  # usually done at once, so that the answer's reader finds the runs listed
    return _deleted_json(request)


@router.post("/purge")
def purge_runs(request: Request, body: RunIds) -> list[dict]:
    """Remove the files of deleted runs for good, now. 404 for a run that is not deleted."""
    try:
        trash.purge(deps.settings(request), deps.annotations(request), body.ids)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=e.args[0]) from None
    except (OSError, ValueError) as e:
        raise HTTPException(status_code=500, detail=f"could not remove the files: {e}") from None
    return _deleted_json(request)
