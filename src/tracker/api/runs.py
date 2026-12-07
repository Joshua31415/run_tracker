"""Read-only routes: the run list, one run, configs, scalars, visualizations, code and job logs.

Run IDs contain `/`, so they are passed as the query parameter `id` (`ids` for several), never in
the path. Every value that can hold a float goes through `finite_or_none`, because JSON has no
nan or infinity (a diverged run must not break the response).
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse

from code_snapshot import SnapshotError

from tracker.api import deps
from tracker.api.deps import RunId
from tracker.code_state import read_run_code
from tracker.key_changes import config_view
from tracker.indexer import source_run_names
from tracker.launchers import source_launcher
from tracker.models import RunRecord
from tracker.reference import effective_baseline
from tracker.status import RUNNING
from tracker.visualizations import (MEDIA_TYPES, iteration_dir, list_visualizations, visualization_count,
                                    visualization_dir, visualization_groups)

router = APIRouter(prefix="/api")

CONFIG_COLUMN = "config:"
# Column kind -> the `ScalarStats` field it shows.
SCALAR_COLUMNS = {"scalar:": "last", "scalar_max:": "max", "scalar_min:": "min", "scalar_mean:": "mean_last"}

ITERATION = re.compile(r"[0-9]{1,12}")  # longer ones would only make a file name too long


def finite_or_none(value: Any) -> Any:
    """`value` with every nan or infinite float (also inside lists and dicts) replaced by None."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: finite_or_none(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [finite_or_none(v) for v in value]
    return value


def _runs_json(request: Request, records: list[RunRecord]) -> list[dict[str, Any]]:
    """Every RunRecord field plus `annotations`, `local` (a run of a local source: its folder is the
    only copy), `deletable` (every run but a local one still training; see `tracker.trash`) and
    `description` (Claude's line about the run; None when it has none or describing is off),
    `sweep` (the job's sweep, else the one set by hand) and `sweep_by_hand` (the run has no job sweep
    but a hand-set one)."""
    notes = deps.annotations(request).get_many([r.run_id for r in records])
    describing = deps.settings(request).describe is not None  # stored lines stay hidden while it is off
    lines = deps.annotations(request).run_descriptions([r.run_id for r in records]) if describing else {}
    hand = deps.annotations(request).hand_sweeps([r.run_id for r in records])
    local = {src.name for src in deps.settings(request).sources if src.kind == "local"}
    return [{**asdict(r), "sweep": r.sweep or hand.get(r.run_id), "sweep_by_hand": r.sweep is None and r.run_id in hand,
             "annotations": asdict(notes[r.run_id]), "local": r.source in local,
             "deletable": r.source not in local or r.status != RUNNING,
             "description": lines.get(r.run_id) or None}
            for r in records]


@router.get("/runs")
def list_runs(request: Request, columns: Annotated[list[str], Query()] = []) -> dict:
    """All runs, each with `columns`: the value per requested column, None where the run has none.
    Columns are `config:<key>`, `scalar:<tag>` (the latest value), `scalar_max:<tag>`,
    `scalar_min:<tag>` and `scalar_mean:<tag>` (the mean of the last 100 points; see
    `ScalarStats`). Other column names get None."""
    records = deps.index(request).list_runs()
    ids = [r.run_id for r in records]
    columns = list(dict.fromkeys(columns))
    keys = [c.removeprefix(CONFIG_COLUMN) for c in columns if c.startswith(CONFIG_COLUMN)]
    scalar_columns = {c: parsed for c in columns if (parsed := _scalar_column(c)) is not None}
    tags = list(dict.fromkeys(tag for _, tag in scalar_columns.values()))
    config = config_view(deps.index(request), deps.annotations(request), deps.settings(request)).values(ids, keys)
    stats = deps.index(request).get_scalar_stats(ids, tags)
    runs = _runs_json(request, records)
    for run in runs:
        rid = run["run_id"]
        values = {}
        for column in columns:
            if column.startswith(CONFIG_COLUMN):
                values[column] = config[rid][column.removeprefix(CONFIG_COLUMN)]
            elif column in scalar_columns:
                field, tag = scalar_columns[column]
                values[column] = getattr(stats[rid][tag], field)
            else:
                values[column] = None
        run["columns"] = finite_or_none(values)
    return {"runs": runs}


def _scalar_column(column: str) -> tuple[str, str] | None:
    """(`ScalarStats` field, tag) of a scalar column; None for other columns."""
    for kind, field in SCALAR_COLUMNS.items():
        if column.startswith(kind):
            return field, column.removeprefix(kind)
    return None


@router.get("/keys")
def list_keys(request: Request) -> dict:
    """The config keys found in any run (renamed keys under their new names, keys with a default
    included, see `tracker.key_changes`) and the scalar tags found in any run."""
    view = config_view(deps.index(request), deps.annotations(request), deps.settings(request))
    return {"config_keys": view.all_keys(),
            "scalar_tags": deps.index(request).all_scalar_tags()}


@router.get("/run")
def get_run(request: Request, run_id: RunId) -> dict:
    """One run with its reward terms, its visualizations as they are on disk now, and its baseline.
    `visualization_groups`: see `tracker.visualizations.visualization_groups`; `dir` is the group's
    folder, and each of its `visualizations` is `{"name", "kind"}` with the kind "video" or "image"."""
    record = deps.require_run(request, run_id)
    [run] = _runs_json(request, [record])
    groups = visualization_groups(deps.settings(request), run_id)
    run.update(
        visualization_count=visualization_count(groups),  # the index's count can be older than the folder
        reward_terms=finite_or_none([asdict(t) for t in deps.index(request).get_reward_terms(run_id)]),
        visualization_groups=[{**asdict(group), "dir": str(group.dir)} for group in groups],
        visualization_dir=str(visualization_dir(deps.settings(request), run_id)),
        effective_baseline=effective_baseline(deps.index(request), deps.annotations(request), record),
    )
    return run


@router.get("/run/config")
def get_run_config(request: Request, run_id: RunId, changed: bool = False) -> dict:
    """The run's config as it was read; with `changed`, as compared: renamed keys under their new
    names, added keys with their defaults (see `tracker.key_changes`)."""
    deps.require_run(request, run_id)
    if changed:
        config = config_view(deps.index(request), deps.annotations(request), deps.settings(request)).get(run_id)
    else:
        config = deps.index(request).get_config(run_id)
    return {"config": finite_or_none(config)}


@router.get("/scalars")
def get_scalars(request: Request, ids: Annotated[list[str], Query()] = [],
                tags: Annotated[list[str], Query()] = [],
                max_points: Annotated[int, Query(ge=1)] = 2000) -> JSONResponse:
    """{run_id: {tag: {"steps", "wall_times", "values"}}}. Tags a run lacks are left out; an
    unknown run gets {}."""
    out = {}
    for run_id in dict.fromkeys(ids):
        series = deps.index(request).get_scalars(run_id, tags, max_points)
        out[run_id] = {tag: {"steps": s.steps.tolist(), "wall_times": finite_or_none(s.wall_times.tolist()),
                             "values": finite_or_none(s.values.tolist())} for tag, s in series.items()}
    # Already plain JSON types; skip FastAPI's per-element encoding of these long lists.
    return JSONResponse(out)


@router.get("/visualization")
def get_visualization(request: Request, run_id: RunId, name: str, iteration: str | None = None) -> FileResponse:
    """A video or image file of the run, with HTTP range support: of the checkpoint of `iteration`, or
    without it of the run's own files. Only names found by listing that folder are served, so a
    name cannot point anywhere else."""
    deps.require_run(request, run_id)
    settings = deps.settings(request)
    if iteration is not None and not ITERATION.fullmatch(iteration):
        raise HTTPException(status_code=404, detail=f"no iteration {iteration!r}")
    number = int(iteration) if iteration is not None else None
    if name not in list_visualizations(settings, run_id, number):
        raise HTTPException(status_code=404, detail=f"no visualization {name!r}")
    folder = visualization_dir(settings, run_id) if number is None else iteration_dir(settings, run_id, number)
    path = folder / name
    try:
        stat = os.stat(path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"no visualization {name!r}") from None
    return FileResponse(path, media_type=MEDIA_TYPES[path.suffix.lower()], stat_result=stat)


@router.get("/run/code")
def get_run_code(request: Request, run_id: RunId) -> dict:
    """{"code": the run's code (see `tracker.code_state.RunCode`), or None when it recorded none}.
    A snapshot or logged diff that cannot be read is a 500 with the reason."""
    record = deps.require_run(request, run_id)
    settings = deps.settings(request)
    try:
        src = settings.source(record.source)
    except KeyError:  # the source was removed from config.toml; its runs stay until a rebuild
        return {"code": None}
    run_dir = settings.run_dir(src, record.experiment, record.dir_name)
    try:
        code = read_run_code(run_dir, src.run_format)
    except (SnapshotError, ValueError) as err:
        raise HTTPException(status_code=500, detail=f"could not read the run's code: {err}") from None
    return {"code": None if code is None else asdict(code)}


@router.get("/run/job_log")
def get_job_log(request: Request, run_id: RunId, lines: Annotated[int, Query(ge=1)] = 200) -> dict:
    """The last `lines` lines of the run's job log: the log of the job found at indexing, else
    the log matched as the indexer matches it. {"job_id": None, "text": ""} when there is no log
    or it is gone."""
    record = deps.require_run(request, run_id)
    settings = deps.settings(request)
    none = {"job_id": None, "text": ""}
    try:
        src = settings.source(record.source)
    except KeyError:  # the source was removed from config.toml; its runs stay until a rebuild
        return none
    launcher = source_launcher(src)
    if launcher is None:
        return none
    jobs = launcher.read_jobs(settings, src)
    job_id = record.job_id
    if job_id is None:
        started = datetime.fromisoformat(record.started) if record.started is not None else None
        run_names = source_run_names(src, (r.run_id for r in deps.index(request).list_runs()),
                                     deps.annotations(request).deleted_run_ids())
        job = jobs.find_job(record.run_name, started, window_min=settings.job_match_window_min,
                            run_names=run_names)
        job_id = job.job_id if job is not None and job.has_log else None
    text = jobs.log_tail(job_id, lines) if job_id is not None else None
    return none if text is None else {"job_id": job_id, "text": text}
