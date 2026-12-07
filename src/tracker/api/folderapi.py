"""The route that opens a run's folder or visualization folder in the desktop's file manager (see
`tracker.folders`)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from tracker import desktop, folders
from tracker.api import deps
from tracker.visualizations import list_visualizations

router = APIRouter(prefix="/api")


class OpenFolder(BaseModel):
    run_id: str
    what: Literal["run", "visualizations"]  # the run's folder, or a folder of its visualizations
    # visualizations: the checkpoint's; None: the own files
    iteration: int | None = Field(default=None, ge=0, lt=10**12)
    # visualizations: one file of that folder, shown selected in it; only a name the folder lists is taken
    file: str | None = Field(default=None, min_length=1, max_length=255)


@router.post("/open-folder")
def open_folder(request: Request, body: OpenFolder) -> dict:
    """{"path"} of the folder opened, or of the file shown in its folder. 404 for an unknown run,
    a folder that does not exist or a visualization it does not have, 409 without a desktop (no display), 500
    when the file manager cannot be started."""
    record = deps.require_run(request, body.run_id)
    settings = deps.settings(request)
    if body.what == "run":
        if body.file is not None:
            raise HTTPException(status_code=422, detail="A file can only be shown in a visualization folder") from None
        path = folders.run_folder(settings, record)
    else:
        path = folders.visualizations_folder(settings, body.run_id, body.iteration)
        if body.file is not None:
            if body.file not in list_visualizations(settings, body.run_id, body.iteration):
                raise HTTPException(status_code=404, detail=f"No visualization {body.file} in {path}") from None
            path = path / body.file
    try:
        if body.file is None:
            folders.open_in_file_manager(path)
        else:
            folders.show_in_file_manager(path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"The folder does not exist (yet): {path}") from None
    except desktop.NoDisplay as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except desktop.OpenFailed as e:
        raise HTTPException(status_code=500, detail=str(e)) from None
    return {"path": str(path)}
