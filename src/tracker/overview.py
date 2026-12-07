"""Overview visualizations: one more video or image per checkpoint, made by a lab script of its own.

A task hook may name `OVERVIEW_SCRIPTS`, file name -> script in the lab folder (see
`tracker.profiles.hooks`), for what the render's recorder cannot make: it records one video per env,
so a video of all variants next to each other needs another script. Every kept checkpoint of a run
of such a task that has variants gets each of these files once. The checkpoints are the ones a
render is planned for, with the same task and training overrides (see `tracker.render`), so a run
that is still training or cannot be played gets none. The script runs in the lab folder with the
lab's Python and the `[render] env` variables:

    <lab python> <script> --task <task> --checkpoint <file> --output <file> --seed <seed> <training overrides>

It must write the video or image to `--output`, a file of the overview's name in a temporary
folder, and exit with code 0; what it prints goes to a log. The file is then placed in the
checkpoint's iteration folder, next to the visualizations of the render, and recorded in that
folder's `overview.json` (see `tracker.overview_manifest`). The render's own files and its
`render.json` are never touched, and a file `overview.json` does not list is never overwritten.

An overview is made again when its file is missing or the checkpoint, the seed, the script or the
overrides it was made from changed. A failed run of the script is recorded; after `[render]
max_attempts` failures of the same setup and lab commit the planner skips it. A failure to place
the file is not recorded. A failure never stops the other overviews. While the lab has no file at
a script's path, the run's overviews are skipped and nothing is recorded. The scripts run one at a
time under the render lock, so never next to a render or an evaluation.
"""

from __future__ import annotations

import functools
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import groupby
from pathlib import Path

from tracker.config import Settings
from tracker.index import IndexStore
from tracker.overview_manifest import FAILED_SETUP, SETUP, read_failed, read_overviews, write_overviews
from tracker.render import (PLAY_VIDEO, FileInTheWay, RenderJob, Skipped, is_rendered_name, lock_render, log_tail,
                            place_files, plan_renders, read_lab_commit, read_lab_version, record_failure,
                            require_render, run_lab_script)
from tracker.render_manifest import failed_attempts, next_failure, same_setup
from tracker.render_progress import LOCK_FILE, ProgressWriter, RenderProgress, read_progress
from tracker.visualizations import iteration_dir, iteration_dir_name

ERROR_CHARS = 500


@dataclass(frozen=True)
class OverviewJob:
    """One overview file of one checkpoint of a run."""

    render: RenderJob  # the render job of the checkpoint: the run, the checkpoint, the task, the overrides and the hook
    file: str  # the file to make, in the checkpoint's iteration folder
    script: str  # the lab script that makes it, relative to the lab folder
    reason: str  # "new" | "new checkpoint" | "settings changed" | "missing file" | "forced"


@dataclass(frozen=True)
class OverviewResult:
    run_id: str
    checkpoint: str
    file: str
    ok: bool
    error: str | None


@dataclass(frozen=True)
class OverviewSummary:
    results: tuple[OverviewResult, ...]  # in the plan's order
    # Per checkpoint: "up to date" | "failed before: <file>: <error>"; per run: "bad overview files: [...]" |
    # "no overview script <path>".
    skipped: tuple[Skipped, ...]

    @property
    def failed(self) -> int:
        return sum(not result.ok for result in self.results)


class _OverviewFailed(Exception):
    """The overview script or its file was not usable; the message goes into `OverviewResult.error`."""


def _setup(job: RenderJob, script: str) -> dict:
    """What an overview of the checkpoint is made from (see `tracker.overview_manifest.SETUP`)."""
    return {"checkpoint": job.checkpoint.name, "seed": job.seed, "script": script, "overrides": list(job.overrides)}


def _stale_reason(folder: Path, file: str, setup: dict) -> str | None:
    """Why the overview `file` of the iteration folder has to be made; None when it is up to date."""
    entry = read_overviews(folder).get(file)
    if entry is None:
        return "new"
    if not (folder / file).is_file():
        return "missing file"
    if entry.get("checkpoint") != setup["checkpoint"]:
        return "new checkpoint"
    return "settings changed" if any(entry.get(key) != setup[key] for key in SETUP) else None


def plan_overviews(settings: Settings, store: IndexStore, *, run: str | None = None, experiment: str | None = None,
                   force: bool = False, deleted: frozenset[str] = frozenset()
                   ) -> tuple[list[OverviewJob], list[Skipped]]:
    """The overviews to make and those left alone, in the order of the render plan. Only runs that
    can be rendered, have variants and whose task's hook names overview scripts are reported. A run
    whose hook names an unusable file (not `<name>.mp4` or an image's name, `play.mp4`, or one of the
    run's variant files) gets one skip and no overview; a script the lab does not have gets one skip
    per run. `run`, `experiment` and `deleted` as in `tracker.render.plan_renders`; `force` makes
    again what is up to date or failed before. Raises RuntimeError when rendering is not configured."""
    render = require_render(settings)
    # A forced render plan names every kept checkpoint of every run that can be played.
    candidates, _ = plan_renders(settings, store, run=run, experiment=experiment, force=True, deleted=deleted)
    lab_commit = functools.cache(lambda: read_lab_commit(render.lab_dir))  # only asked when one failed before
    jobs: list[OverviewJob] = []
    skipped: list[Skipped] = []
    for run_id, checkpoints in groupby(candidates, key=lambda job: job.run_id):
        checkpoint_jobs = list(checkpoints)
        hook, variant_files = checkpoint_jobs[0].task_hook, checkpoint_jobs[0].visualizations
        if hook is None or not hook.overview_scripts or not checkpoint_jobs[0].variants:
            continue
        bad = [file for file in hook.overview_scripts
               if not is_rendered_name(file) or file == PLAY_VIDEO or file in variant_files]
        if bad:
            skipped.append(Skipped(run_id, f"bad overview files: {bad!r}"))
            continue
        scripts = {}
        for file, script in hook.overview_scripts.items():
            if (render.lab_dir / script).is_file():
                scripts[file] = script
            else:
                skipped.append(Skipped(run_id, f"no overview script {script}"))
        for job in checkpoint_jobs:
            folder = iteration_dir(settings, job.run_id, job.iteration)
            for file, script in scripts.items():
                setup = _setup(job, script)
                reason = "forced" if force else _stale_reason(folder, file, setup)
                failed = read_failed(folder).get(file)
                if reason is None:
                    skipped.append(Skipped(run_id, "up to date", job.checkpoint.name))
                elif (not force and failed is not None and failed_attempts(failed) >= render.max_attempts
                      and same_setup(failed, {**setup, "lab_commit": lab_commit()}, FAILED_SETUP)):
                    error = "; ".join(line.strip() for line in str(failed.get("error")).splitlines() if line.strip())
                    skipped.append(Skipped(run_id, f"failed before: {file}: {error}", job.checkpoint.name))
                else:
                    jobs.append(OverviewJob(render=job, file=file, script=script, reason=reason))
    return jobs, skipped


def _check_folder(job: OverviewJob, folder: Path) -> None:
    """Raise FileInTheWay if the folder has a file of the overview's name that `overview.json` does
    not list: it was put there by hand, or by a render, and must not be overwritten."""
    if (folder / job.file).exists() and job.file not in read_overviews(folder):
        raise FileInTheWay(f"{job.file} in {folder} was not made by an overview script and would be overwritten; "
                           "move or delete it")


def _run_script(settings: Settings, job: OverviewJob, output: Path, log_path: Path) -> None:
    """Run the overview script to its end. Raises _OverviewFailed when it cannot start, times out,
    exits with another code than 0 or leaves no file with content at `output`."""
    render = require_render(settings)
    command = [str(render.python), str(render.lab_dir / job.script), "--task", job.render.task,
               "--checkpoint", str(job.render.checkpoint), "--output", str(output), "--seed", str(job.render.seed),
               *job.render.overrides]
    code = run_lab_script(render, command, log_path, name="overview script", failed=_OverviewFailed)
    if code != 0:  # also when killed by a signal (a negative code)
        raise _OverviewFailed(f"overview script exited with code {code}: {log_tail(log_path)}")
    if not output.is_file() or output.stat().st_size == 0:
        raise _OverviewFailed(f"the overview script wrote no {job.file}: {log_tail(log_path)}")


def _record_failure(settings: Settings, job: OverviewJob, folder: Path, error: str) -> str:
    """Record the failure next to the folder's overviews, which are kept. Returns `error`, with a
    note if it could not be recorded. Nothing is recorded while the data disk is gone."""
    def write() -> None:
        failed = read_failed(folder)
        setup = {**_setup(job.render, job.script), "lab_commit": read_lab_commit(require_render(settings).lab_dir)}
        failed[job.file] = next_failure(failed.get(job.file), setup, FAILED_SETUP, error=error,
                                        failed_at=datetime.now().isoformat(timespec="seconds"))
        write_overviews(folder, read_overviews(folder), failed)

    return record_failure(settings, error, write)


def overview_job(settings: Settings, job: OverviewJob) -> OverviewResult:
    """Make one overview file of a checkpoint and place it. Does not raise for a failed script."""
    render = require_render(settings)
    hook = job.render.task_hook
    assert hook is not None
    log_path = (settings.render_logs_dir / job.render.run_id
                / f"{iteration_dir_name(job.render.iteration)}.{job.file}.log")
    folder = iteration_dir(settings, job.render.run_id, job.render.iteration)
    settings.render_tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=settings.render_tmp_dir))

    def failed(error: str) -> OverviewResult:
        return OverviewResult(job.render.run_id, job.render.checkpoint.name, job.file, ok=False, error=error)

    try:
        _check_folder(job, folder)  # before the script runs: it may take minutes
        _run_script(settings, job, tmp / job.file, log_path)
        if not settings.data_root_available():
            # The disk went away while the script ran; the bare mount point must not be written to.
            raise _OverviewFailed(f"data disk is not mounted: {settings.require_mount}")
        _check_folder(job, folder)  # a file may have been put there while the script ran
        # Before placing: between the rename and the manifest write, the new file is not listed.
        commit, dirty = read_lab_version(render.lab_dir)
        entry = {**_setup(job.render, job.script), "task": job.render.task,
                 "dropped_overrides": list(job.render.dropped_overrides), "task_hook": hook.name,
                 "task_hook_sha": hook.sha, "lab_commit": commit, "lab_dirty": dirty,
                 "rendered_at": datetime.now().isoformat(timespec="seconds")}
        place_files((job.file,), tmp, folder)
        still_failed = {file: record for file, record in read_failed(folder).items() if file != job.file}
        write_overviews(folder, {**read_overviews(folder), job.file: entry}, still_failed)
    except FileInTheWay as e:  # not recorded as a failure: it is gone once the file is moved
        return failed(str(e)[-ERROR_CHARS:])
    except OSError as e:  # not recorded: a full or failing disk is not the run's fault
        return failed(f"{type(e).__name__}: {e}"[-ERROR_CHARS:])
    except _OverviewFailed as e:
        return failed(_record_failure(settings, job, folder, str(e)[-ERROR_CHARS:]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return OverviewResult(job.render.run_id, job.render.checkpoint.name, job.file, ok=True, error=None)


def _progress(settings: Settings, jobs: int, render_started: float | None) -> ProgressWriter:
    """The progress file with `jobs` more jobs to render, a visualization each: the one of the render
    that began at or after `render_started`, continued; a new one when that render wrote none (it had
    nothing to render)."""
    previous = read_progress(settings)
    continued = render_started is not None and previous is not None and previous.started_at >= render_started
    base = previous if continued else RenderProgress(started_at=time.time(), total=0)
    return ProgressWriter(settings, replace(base, finished_at=None, total=base.total + jobs,
                                            visualizations_total=base.visualizations_total + jobs))


def overview_all(settings: Settings, store: IndexStore, *, run: str | None = None, experiment: str | None = None,
                 force: bool = False, deleted: frozenset[str] = frozenset(), render_started: float | None = None,
                 on_result: Callable[[OverviewResult], None] | None = None) -> OverviewSummary:
    """Plan and make the overviews, one at a time; `on_result` is called as each one finishes.
    `render_started`: when the render these overviews follow was started, so that they continue its
    progress as more jobs to render (see `tracker.render_progress`); None for overviews on their
    own. Raises RuntimeError when rendering is not configured or the data disk is not mounted,
    RenderBusy when a render or an evaluation holds the render lock. An interrupt
    (KeyboardInterrupt) kills the running overview script before it propagates."""
    require_render(settings)
    if not settings.data_root_available():
        raise RuntimeError(f"data disk is not mounted: {settings.require_mount}")
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    with (settings.state_dir / LOCK_FILE).open("w") as lock:
        lock_render(lock)
        jobs, skipped = plan_overviews(settings, store, run=run, experiment=experiment, force=force, deleted=deleted)
        if not jobs:  # the progress file keeps the last render that did something
            return OverviewSummary(results=(), skipped=tuple(skipped))
        progress = _progress(settings, len(jobs), render_started)
        results = []
        try:
            for job in jobs:
                progress.start(job.render.run_id)
                try:
                    result = overview_job(settings, job)
                except Exception as e:  # one overview must never stop the others
                    result = OverviewResult(job.render.run_id, job.render.checkpoint.name, job.file, ok=False,
                                            error=f"{type(e).__name__}: {e}"[-ERROR_CHARS:])
                progress.end(job.render.run_id, ok=result.ok, visualizations=int(result.ok))
                results.append(result)
                if on_result is not None:
                    on_result(result)
        finally:
            progress.finish()
    return OverviewSummary(results=tuple(results), skipped=tuple(skipped))
