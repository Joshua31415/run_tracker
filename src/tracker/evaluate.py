"""Evaluate checkpoints with the lab's own evaluation script of their task.

A task hook may name an `EVALUATION_SCRIPT` in the lab folder (see `tracker.profiles.hooks`). Every
kept checkpoint of a run of such a task is evaluated once: the checkpoints are the ones a render is
planned for, with the same task and training overrides (see `tracker.render`). The script runs in
the lab folder with the lab's Python and the `[render] env` variables:

    <lab python> <script> --task <task> --checkpoint <file> --output <file> <training overrides>

It must write its report, a JSON object, to `--output` and exit with code 0. The hook's
`evaluation_scalars(report)` picks the numbers that go into the index. Report and scalars are kept
in the checkpoint's iteration folder (see `tracker.eval_manifest`).

A failed evaluation is recorded there too; after `[render] max_attempts` failures of the same
checkpoint, hook and lab commit the planner skips it. A failure to write the file is not recorded.
A failure never stops the other evaluations. Evaluations run one at a time under the render lock,
so never next to a render.
"""

from __future__ import annotations

import functools
import json
import math
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from tracker.config import RenderCfg, Settings
from tracker.eval_manifest import failure_record, read_evaluation, read_failed, same_failure, write_evaluation
from tracker.index import IndexStore
from tracker.render import (RenderJob, Skipped, lock_render, log_tail, plan_renders, read_lab_commit,
                            read_lab_version, record_failure, require_render, run_lab_script)
from tracker.render_manifest import failed_attempts
from tracker.render_progress import LOCK_FILE, ProgressWriter, RenderProgress, read_progress
from tracker.visualizations import iteration_dir, iteration_dir_name

SCALAR_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
ERROR_CHARS = 500
REPORT_FILE = "report.json"


@dataclass(frozen=True)
class EvalResult:
    run_id: str
    checkpoint: str
    ok: bool
    scalars: tuple[str, ...]  # names of the scalars the evaluation gave
    error: str | None


@dataclass(frozen=True)
class EvalSummary:
    results: tuple[EvalResult, ...]  # in the plan's order
    skipped: tuple[Skipped, ...]  # checkpoints left alone: "up to date" | "failed before: <error>"

    @property
    def failed(self) -> int:
        return sum(not result.ok for result in self.results)


class _EvalFailed(Exception):
    """The evaluation script or its report was not usable; the message goes into `EvalResult.error`."""


def _setup(job: RenderJob, lab_commit: str | None) -> dict[str, str | list[str] | None]:
    """What a failure record names (see `tracker.eval_manifest.FAILED_SETUP`)."""
    assert job.task_hook is not None
    return {"checkpoint": job.checkpoint.name, "lab_commit": lab_commit, "task_hook_sha": job.task_hook.sha,
            "overrides": list(job.overrides)}


def plan_evaluations(settings: Settings, store: IndexStore, *, run: str | None = None, experiment: str | None = None,
                     force: bool = False, deleted: frozenset[str] = frozenset()
                     ) -> tuple[list[RenderJob], list[Skipped]]:
    """The checkpoints to evaluate and those left alone, in the order of the render plan. A job is
    the render job of its checkpoint: it names the run, the checkpoint, the task, the overrides and
    the hook. Runs that cannot be rendered, and tasks whose hook names no evaluation script, are
    not reported. `run`, `experiment` and `deleted` as in `tracker.render.plan_renders`; `force`
    evaluates again what is up to date or failed before. Raises RuntimeError when rendering is not
    configured."""
    render = require_render(settings)
    # A forced render plan names every kept checkpoint of every run that can be played.
    candidates, _ = plan_renders(settings, store, run=run, experiment=experiment, force=True, deleted=deleted)
    lab_commit = functools.cache(lambda: read_lab_commit(render.lab_dir))  # only asked when one failed before
    jobs: list[RenderJob] = []
    skipped: list[Skipped] = []
    for job in candidates:
        if job.task_hook is None or job.task_hook.evaluation_script is None:
            continue
        folder = iteration_dir(settings, job.run_id, job.iteration)
        evaluation, failed = read_evaluation(folder), read_failed(folder)
        if not force and evaluation is not None and evaluation.get("checkpoint") == job.checkpoint.name:
            skipped.append(Skipped(job.run_id, "up to date", job.checkpoint.name))
        elif (not force and failed is not None and failed_attempts(failed) >= render.max_attempts
              and same_failure(failed, **_setup(job, lab_commit()))):
            error = "; ".join(line.strip() for line in str(failed.get("error")).splitlines() if line.strip())
            skipped.append(Skipped(job.run_id, f"failed before: {error}", job.checkpoint.name))
        else:
            jobs.append(job)
    return jobs, skipped


def _run_script(render: RenderCfg, job: RenderJob, report_path: Path, log_path: Path) -> dict:
    """Run the hook's evaluation script to its end and return its report. Raises _EvalFailed when it
    cannot start, times out, exits with another code than 0 or leaves no usable report."""
    assert job.task_hook is not None and job.task_hook.evaluation_script is not None
    command = [str(render.python), str(render.lab_dir / job.task_hook.evaluation_script), "--task", job.task,
               "--checkpoint", str(job.checkpoint), "--output", str(report_path), *job.overrides]
    code = run_lab_script(render, command, log_path, name="evaluation script", failed=_EvalFailed)
    if code != 0:  # also when killed by a signal (a negative code)
        raise _EvalFailed(f"evaluation script exited with code {code}: {log_tail(log_path)}")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise _EvalFailed(f"the evaluation script left no readable report: {e}") from e
    if not isinstance(report, dict):
        raise _EvalFailed("the evaluation script's report is not a JSON object")
    return report


def _scalars(job: RenderJob, report: dict) -> dict[str, float]:
    """The numbers the hook picks from the report. Raises _EvalFailed when the hook fails or gives
    anything but finite numbers under usable names."""
    assert job.task_hook is not None and job.task_hook.evaluation_scalars is not None
    try:
        scalars = job.task_hook.evaluation_scalars(report)
    except Exception as e:  # a bug in the hook, or a report it does not expect
        raise _EvalFailed(f"task hook {job.task_hook.name}: evaluation_scalars: {type(e).__name__}: {e}") from e
    usable = isinstance(scalars, dict) and all(
        isinstance(name, str) and SCALAR_NAME.fullmatch(name) and isinstance(value, (int, float))
        and not isinstance(value, bool) and math.isfinite(value) for name, value in scalars.items())
    if not usable:
        raise _EvalFailed(f"task hook {job.task_hook.name}: bad scalars: {scalars!r}")
    return {name: float(value) for name, value in scalars.items()}


def _record_failure(settings: Settings, job: RenderJob, folder: Path, error: str) -> str:
    """Record the failure next to an earlier evaluation, which is kept. Returns `error`, with a note
    if it could not be recorded. Nothing is recorded while the data disk is gone."""
    def write() -> None:
        failed = failure_record(read_failed(folder), error=error,
                                failed_at=datetime.now().isoformat(timespec="seconds"),
                                **_setup(job, read_lab_commit(require_render(settings).lab_dir)))
        write_evaluation(folder, read_evaluation(folder), failed=failed)

    return record_failure(settings, error, write)


def evaluate_job(settings: Settings, job: RenderJob) -> EvalResult:
    """Evaluate one checkpoint of a run and store the result. Does not raise for a failed evaluation."""
    render = require_render(settings)
    assert job.task_hook is not None
    log_path = settings.render_logs_dir / job.run_id / f"{iteration_dir_name(job.iteration)}.eval.log"
    folder = iteration_dir(settings, job.run_id, job.iteration)
    settings.render_tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=settings.render_tmp_dir))
    try:
        report = _run_script(render, job, tmp / REPORT_FILE, log_path)
        scalars = _scalars(job, report)
        if not settings.data_root_available():
            # The disk went away during the evaluation; the bare mount point must not be written to.
            raise _EvalFailed(f"data disk is not mounted: {settings.require_mount}")
        commit, dirty = read_lab_version(render.lab_dir)
        write_evaluation(folder, {
            "checkpoint": job.checkpoint.name, "task": job.task, "overrides": list(job.overrides),
            "dropped_overrides": list(job.dropped_overrides), "task_hook": job.task_hook.name,
            "task_hook_sha": job.task_hook.sha, "script": job.task_hook.evaluation_script,
            "lab_commit": commit, "lab_dirty": dirty,
            "evaluated_at": datetime.now().isoformat(timespec="seconds"), "scalars": scalars, "report": report,
        })
    except OSError as e:  # not recorded: a full or failing disk is not the run's fault
        return EvalResult(job.run_id, job.checkpoint.name, ok=False, scalars=(),
                          error=f"{type(e).__name__}: {e}"[-ERROR_CHARS:])
    except _EvalFailed as e:
        error = _record_failure(settings, job, folder, str(e)[-ERROR_CHARS:])
        return EvalResult(job.run_id, job.checkpoint.name, ok=False, scalars=(), error=error)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return EvalResult(job.run_id, job.checkpoint.name, ok=True, scalars=tuple(sorted(scalars)), error=None)


def _progress(settings: Settings, jobs: int, render_started: float | None) -> ProgressWriter:
    """The progress file for `jobs` evaluations: the one of the render that began at or after
    `render_started`, continued; a new one when that render wrote none (it had nothing to render)."""
    previous = read_progress(settings)
    continued = render_started is not None and previous is not None and previous.started_at >= render_started
    base = previous if continued else RenderProgress(started_at=time.time(), total=0)
    return ProgressWriter(settings, replace(base, finished_at=None, evaluations_total=jobs, evaluations_done=0,
                                            evaluations_failed=0, evaluating=()))


def evaluate_all(settings: Settings, store: IndexStore, *, run: str | None = None, experiment: str | None = None,
                 force: bool = False, deleted: frozenset[str] = frozenset(), render_started: float | None = None,
                 on_result: Callable[[EvalResult], None] | None = None) -> EvalSummary:
    """Plan and evaluate, one checkpoint at a time; `on_result` is called as each one finishes.
    `render_started`: when the render these evaluations follow was started, so that they continue
    its progress (see `tracker.render_progress`); None for evaluations on their own. Raises
    RuntimeError when rendering is not configured or the data disk is not mounted, RenderBusy when
    a render or another evaluation holds the render lock. An interrupt (KeyboardInterrupt) kills
    the running evaluation script before it propagates."""
    require_render(settings)
    if not settings.data_root_available():
        raise RuntimeError(f"data disk is not mounted: {settings.require_mount}")
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    with (settings.state_dir / LOCK_FILE).open("w") as lock:
        lock_render(lock)
        jobs, skipped = plan_evaluations(settings, store, run=run, experiment=experiment, force=force, deleted=deleted)
        if not jobs:  # the progress file keeps the last render that did something
            return EvalSummary(results=(), skipped=tuple(skipped))
        progress = _progress(settings, len(jobs), render_started)
        results = []
        try:
            for job in jobs:
                progress.start_evaluation(job.run_id)
                try:
                    result = evaluate_job(settings, job)
                except Exception as e:  # one evaluation must never stop the others
                    result = EvalResult(job.run_id, job.checkpoint.name, ok=False, scalars=(),
                                        error=f"{type(e).__name__}: {e}"[-ERROR_CHARS:])
                progress.end_evaluation(ok=result.ok)
                results.append(result)
                if on_result is not None:
                    on_result(result)
        finally:
            progress.finish()
    return EvalSummary(results=tuple(results), skipped=tuple(skipped))
