"""Render visualizations (videos and images) of each run's kept checkpoints into the dashboard's
visualization folders.

The kept checkpoints of a run are its latest and those at multiples of `[sync] checkpoint_every`
(`tracker.adapters.kept_checkpoints`). The planner (`plan_renders`) makes one job per run and kept
checkpoint, decides which visualizations are needed and how the run's training setup is rebuilt: the task
and config overrides come from the run's training command as its job launcher knows it (e.g. from
the job's log or job script), else from the experiment's `[render.experiments.<name>]` entry. A run
whose task has a task hook in the lab profile (see `tracker.profiles.hooks`) gets one visualization per
variant the hook names for the run's config: a video `<variant>.mp4` (e.g. `mode_00.mp4` per behavior
mode), or an image under the variant's own name when that ends in an image suffix (`map.png`; only
a hook that plays its task itself can make one, see `variant_file`). Any other run gets `play.mp4`. A
hook that fails, or names unusable variants, skips the run.
A hook's `REPLAYED_CONFIG_KEYS` are added to the overrides with the values of the run's saved config.
A run needs its saved env config, unless its task's hook plays the task itself (`PLAYS_ITSELF`).

The runner (`render_job`, `render_all`) starts one play process per job in the lab's Python
environment (`render_play.py`, or the task's hook file when it plays the task itself), then copies
the finished files into the checkpoint's iteration folder of the run's visualization folder (see
`tracker.visualizations`) under a temporary name, renames them, and records them in that folder's
`render.json`. Files outside that folder are never touched. Rendered
files the new render does not replace (an earlier plan's names, or a variant that diverged before
its first frame) are removed; a file the manifest does not list is never removed or overwritten. A
job that fails keeps the folder's previous files. A failure of the play script is recorded in that
folder's `render.json`; after `max_attempts` failures of the same checkpoint, settings and lab
commit the planner skips it. A failure to place the files (a full disk, a file in the way) is not
recorded, so the next render tries again. A failure never stops the other jobs.
Only one `render_all` runs at a time (`<state_dir>/render.lock`). Holding the lock, it first moves
videos rendered before iteration folders existed into them (`tracker.visualizations.move_flat_videos`); a
run whose move fails is not rendered this time.

Nothing here imports the simulator, and nothing is written into a run folder.
"""

from __future__ import annotations

import fcntl
import functools
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import IO, Any

from tracker.adapters import kept_checkpoints
from tracker.config import RenderCfg, Settings, SourceCfg
from tracker.index import IndexStore
from tracker.indexer import source_run_names
from tracker.key_changes import KeyChanges, added_keys, lab_key_changes, override_key, renamed_overrides
from tracker.launchers import SourceJobs, source_launcher
from tracker.models import RunRecord
from tracker.profiles.base import Profile, split_overrides
from tracker.profiles.hooks import TaskHook
from tracker.render_manifest import (MANIFEST_FILE, failed_attempts, failure_record, has_no_video, is_current,
                                     manifest_unreadable, read_failed, read_manifest, same_failure, write_manifest)
from tracker.render_play import MISMATCH_PREFIX, RESULT_PREFIX
from tracker.render_progress import LOCK_FILE, ProgressWriter, RenderProgress
from tracker.status import RUNNING
from tracker.visualizations import (IMAGE, VIDEO, FlatMove, iteration_dir, iteration_dir_name, kind_of,
                                    move_flat_videos, rendered_iterations)

PLAY_VIDEO = "play.mp4"  # the one video of a run without variants
VIDEO_SUFFIX = ".mp4"  # of the video of a variant (see `variant_file`)
# A variant name is a file name (an image's) or its stem (a video's): no path, no hidden file; "play"
# is the name of the single video.
VARIANT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
PLAY_SCRIPT = Path(__file__).with_name("render_play.py")
# Not a video or image suffix, so the dashboard never lists a file that is still being copied.
PART_SUFFIX = ".part"
SECONDS_PER_MINUTE = 60.0
ERROR_CHARS = 500
# How long a render start waits for the render lock (the dashboard's status probe holds it
# shared for a moment) before it counts as busy, and how often it tries.
LOCK_WAIT_S = 2.0
LOCK_RETRY_S = 0.05
_ABSENT = object()  # a config key the run's saved config does not have


@dataclass(frozen=True)
class RenderJob:
    """All visualizations of one checkpoint of a run; one play process renders them together."""

    run_id: str
    run_dir: Path
    checkpoint: Path
    iteration: int  # the checkpoint's; its visualizations go to that iteration folder
    # The run's saved env config, which the play script checks its setup against; None (or a missing
    # file) only for a task hook that plays its task itself.
    env_config: Path | None
    task: str
    overrides: tuple[str, ...]
    dropped_overrides: tuple[str, ...]  # training-only overrides that are not replayed
    # One env and video `<variant>.mp4` each, or for a hook that plays its task itself one video or
    # image each (see `variant_file`); (): one video `play.mp4`.
    variants: tuple[str, ...]
    task_hook: TaskHook | None  # the task's hook in the lab profile, which names the variants
    visualizations: tuple[str, ...]  # the files to render, each a video or an image: one per variant, or `play.mp4`
    episodes: int
    seed: int
    reason: str  # "new" | "new checkpoint" | "settings changed" | "missing file" | "forced"
    # The keys the lab added since the run that `overrides` set to the value runs from before had (see
    # `tracker.key_changes.added_keys`), as (key, value) pairs; the play script's setup check accepts them.
    added_keys: tuple[tuple[str, Any], ...] = ()


@dataclass(frozen=True)
class Skipped:
    run_id: str
    # per checkpoint: "up to date" | "failed before: <error>";
    # per run: "running" | "no checkpoint" | "no saved config" | "no task known" | why the task hook
    # failed (e.g. "bad mode count") | "bad variants: [...]" | "image variants need ...: [...]"
    reason: str
    checkpoint: str | None = None  # the checkpoint's file name; None when the whole run is skipped
    # The run could not be planned: a file or folder of it could not be read (`reason` says which).
    # `render_all` reports it as failed for this render, without recording a failed attempt.
    error: bool = False


def require_render(settings: Settings) -> RenderCfg:
    if settings.render is None:
        raise RuntimeError("no [render] section in the config")
    return settings.render


@dataclass(frozen=True)
class _SourceFiles:
    """What a source's mirror knows about its jobs."""

    jobs: SourceJobs | None  # None for a source without a job launcher
    run_names: frozenset[str]  # see `source_run_names`


def _task_and_overrides(profile: Profile, render: RenderCfg, record: RunRecord,
                        files: _SourceFiles) -> tuple[str, tuple[str, ...]] | None:
    """From the first training command the run's job launcher knows that can be read, else from the
    experiment's config entry; None if none of them knows."""
    commands: list[str] = []
    if files.jobs is not None:
        started = datetime.fromisoformat(record.started) if record.started is not None else None
        commands = files.jobs.train_commands(record.job_id, record.run_name, started,
                                             run_names=files.run_names)
    for text in commands:
        command = profile.parse_train_command(text)
        if command is not None:
            return command.task, command.overrides
    fallback = render.experiments.get(record.experiment)
    return (fallback.task, fallback.overrides) if fallback is not None else None


def _source_files(settings: Settings, src: SourceCfg, run_ids: Iterable[str], deleted: frozenset[str]) -> _SourceFiles:
    launcher = source_launcher(src)
    return _SourceFiles(jobs=launcher.read_jobs(settings, src) if launcher is not None else None,
                        run_names=source_run_names(src, run_ids, deleted))


def train_setup(settings: Settings, store: IndexStore, record: RunRecord,
                deleted: frozenset[str] = frozenset()) -> tuple[str, tuple[str, ...]] | None:
    """The task and training overrides of one run, found as for a render (see `_task_and_overrides`),
    before `drop_overrides`; None if nothing knows them. `deleted` as in `plan_renders`. Raises
    RuntimeError when rendering is not configured."""
    render = require_render(settings)
    src = settings.source(record.source)
    files = _source_files(settings, src, (r.run_id for r in store.list_runs()), deleted)
    return _task_and_overrides(settings.profile, render, record, files)


def variant_file(variant: str) -> str:
    """The file a variant is rendered to: an image under the variant's own name when that ends in an
    image suffix (`map.png`), else the video `<variant>.mp4`."""
    return variant if kind_of(variant) == IMAGE else variant + VIDEO_SUFFIX


def is_rendered_name(name: str) -> bool:
    """Whether `name` is one the tracker gives a file it renders: a video `<name>.mp4` or an image, its
    name without the video suffix a variant name (so never a path or a hidden file)."""
    if kind_of(name) == IMAGE:
        return VARIANT_NAME.fullmatch(name) is not None
    return name.endswith(VIDEO_SUFFIX) and VARIANT_NAME.fullmatch(name.removesuffix(VIDEO_SUFFIX)) is not None


def task_variants(settings: Settings, store: IndexStore, run_id: str,
                  task: str) -> tuple[TaskHook | None, tuple[str, ...]]:
    """The task's hook in the lab profile and the variants it names for the run's config; (None, ())
    for a task without hook. Raises ValueError, with the reason as its message, when no hook can be
    picked (two match, one cannot be loaded), the hook fails, or it names unusable variants: not a
    list of unique names, a name ending in a video suffix (its video would be `clip.mp4.mp4`), or an
    image variant of a hook that does not play its task itself (the recorder of `render_play.py`
    writes videos only)."""
    hook = settings.profile.task_hook(task)
    if hook is None:
        return None, ()
    config = store.get_config(run_id)  # outside the `try`: an index error is not the hook's
    try:
        names = hook.variants(config)
    except ValueError:
        raise
    except Exception as e:  # a bug in the hook must not stop the plan of the other runs
        raise ValueError(f"task hook {hook.name}: {type(e).__name__}: {e}") from e
    # Every item is a str before `set`: a list or dict item is unhashable.
    usable = (isinstance(names, (list, tuple)) and all(isinstance(v, str) for v in names)
              and len(set(names)) == len(names)
              and all(VARIANT_NAME.fullmatch(v) and v != "play" and kind_of(v) != VIDEO for v in names))
    if not usable:
        raise ValueError(f"bad variants: {names!r}")
    images = [v for v in names if kind_of(v) == IMAGE]
    if images and not hook.plays_itself:
        raise ValueError(f"image variants need a task hook that plays its task itself: {images!r}")
    return hook, tuple(names)


def _stale_reason(folder: Path, visualizations: tuple[str, ...], checkpoint: Path, episodes: int, seed: int,
                  same_start: bool, rendered_elsewhere: bool) -> str | None:
    """Why the files `visualizations` in the iteration folder `folder` have to be rendered; None when
    all of them are up to date. `rendered_elsewhere`: another iteration folder of the run has
    visualizations."""
    entries = {name: read_manifest(folder).get(name) for name in visualizations}
    if not any(entries.values()):
        return "new checkpoint" if rendered_elsewhere else "new"
    reasons = set()
    for name, entry in entries.items():
        if entry is None or not ((folder / name).is_file() or has_no_video(entry)):
            reasons.add("missing file")
        elif entry.get("checkpoint") != checkpoint.name:
            reasons.add("new checkpoint")
        elif not is_current(entry, checkpoint=checkpoint.name, episodes=episodes, seed=seed,
                            same_start=same_start):
            reasons.add("settings changed")
    for reason in ("new checkpoint", "settings changed", "missing file"):
        if reason in reasons:
            return reason
    return None


def _plan_run(settings: Settings, store: IndexStore, src: SourceCfg, record: RunRecord, files: _SourceFiles,
              episodes: int, force: bool, lab_commit: Callable[[], str | None]) -> list[RenderJob | Skipped]:
    """A job or a skip per kept checkpoint of the run, the newest first; one skip when the whole
    run is skipped."""
    render = require_render(settings)
    if record.status == RUNNING and render.skip_running:
        return [Skipped(record.run_id, "running")]
    run_dir = settings.run_dir(src, record.experiment, record.dir_name)
    adapter = src.run_format
    checkpoints = kept_checkpoints(run_dir, adapter, settings.sync_checkpoint_every)
    if not checkpoints:
        return [Skipped(record.run_id, "no checkpoint")]
    env_config = adapter.saved_env_config(run_dir)
    setup = _task_and_overrides(settings.profile, render, record, files)
    # A hook that plays its task itself builds no env, so its runs need no saved env config.
    has_env_config = env_config is not None and env_config.is_file()
    if not has_env_config and not (setup is not None and _plays_itself(settings.profile, setup[0])):
        return [Skipped(record.run_id, "no saved config")]
    if setup is None:
        return [Skipped(record.run_id, "no task known")]
    overrides, dropped = split_overrides(setup[1], render.drop_overrides)
    try:
        hook, variants = task_variants(settings, store, record.run_id, setup[0])
    except ValueError as e:
        return [Skipped(record.run_id, str(e))]
    visualizations = tuple(variant_file(variant) for variant in variants) or (PLAY_VIDEO,)
    overrides, added = _replay(settings, store, record.run_id, hook, overrides)

    rendered = rendered_iterations(settings, record.run_id)
    outcomes: list[RenderJob | Skipped] = []
    for checkpoint in reversed(checkpoints):
        iteration = adapter.checkpoint_iteration(checkpoint.name)
        assert iteration is not None  # a kept checkpoint always has an iteration
        job = RenderJob(run_id=record.run_id, run_dir=run_dir, checkpoint=checkpoint, iteration=iteration,
                        env_config=env_config, task=setup[0], overrides=overrides, dropped_overrides=dropped,
                        variants=variants, task_hook=hook, visualizations=visualizations, episodes=episodes,
                        seed=render.seed,
                        reason="", added_keys=tuple(added.items()))
        outcomes.append(_plan_checkpoint(settings, job, any(i != iteration for i in rendered), force, lab_commit))
    return outcomes


def _override(key: str, value: Any) -> str:
    """The override that sets `key` to `value`: a string as it is, any other value as JSON."""
    return f"{key}={value if isinstance(value, str) else json.dumps(value)}"


def _replayed_overrides(hook: TaskHook, config: dict, overrides: tuple[str, ...]) -> tuple[str, ...]:
    """An override per key of the hook's `REPLAYED_CONFIG_KEYS` with the value the run's saved config
    has for it, so that a default the lab changed since the run does not change its replay. A key
    the training overrides already set, or the saved config lacks, gets none."""
    already = {override_key(override) for override in overrides}
    return tuple(_override(key, value) for key in hook.replayed_config_keys
                 if key not in already and (value := config.get(key, _ABSENT)) is not _ABSENT)


def _replay(settings: Settings, store: IndexStore, run_id: str, hook: TaskHook | None,
            overrides: tuple[str, ...]) -> tuple[tuple[str, ...], dict[str, Any]]:
    """The overrides that replay the run in today's lab code, and the added keys among them (see
    `tracker.key_changes`): the training `overrides` with renamed keys under their new names, then
    those of the hook's `REPLAYED_CONFIG_KEYS`, then one per env key the lab added since the run.
    Only env keys: the play script checks the env config it built against the run's, so a key the
    run's task does not have shows there. Agent keys keep today's defaults, since a section can hold
    another class than the one the key was added to (`mode_reward_model` is a `ModeRepulsion` in some
    tasks, and a key of `ModeClassifier` set there fails when the model is built)."""
    lab = lab_key_changes(settings)
    config = KeyChanges(renames=lab.renames).rename(store.get_config(run_id))
    overrides = renamed_overrides(lab, overrides)
    if hook is not None and hook.replayed_config_keys:
        overrides += _replayed_overrides(hook, config, overrides)
    added = {key: value for key, value in added_keys(lab, config, overrides).items() if key.startswith("env.")}
    return overrides + tuple(_override(key, value) for key, value in added.items()), added


def replayed_overrides(settings: Settings, store: IndexStore, run_id: str, task: str,
                       overrides: tuple[str, ...]) -> tuple[str, ...]:
    """The training `overrides` as a replay of the run in today's lab code gives them (see `_replay`);
    the hook's `REPLAYED_CONFIG_KEYS` are left out when no single hook can be picked."""
    try:
        hook = settings.profile.task_hook(task)
    except ValueError:
        hook = None
    return _replay(settings, store, run_id, hook, overrides)[0]


def _plays_itself(profile: Profile, task: str) -> bool:
    """Whether the task's hook is its play script; False when no single hook can be picked."""
    try:
        hook = profile.task_hook(task)
    except ValueError:
        return False
    return hook is not None and hook.plays_itself


def _hook_record(job: RenderJob) -> dict[str, str | None]:
    """The `task_hook` and `task_hook_sha` of the job's manifest entries and failure record."""
    hook = job.task_hook
    if hook is None:
        return {"task_hook": None, "task_hook_sha": None}
    return {"task_hook": hook.name, "task_hook_sha": hook.sha}


def _plan_checkpoint(settings: Settings, job: RenderJob, rendered_elsewhere: bool, force: bool,
                     lab_commit: Callable[[], str | None]) -> RenderJob | Skipped:
    """`job` with its reason, or why its checkpoint is not rendered."""
    render = require_render(settings)
    folder = iteration_dir(settings, job.run_id, job.iteration)
    checkpoint = job.checkpoint.name
    reason = _stale_reason(folder, job.visualizations, job.checkpoint, job.episodes, render.seed, render.same_start,
                           rendered_elsewhere)
    if force:
        reason = "forced"
    if reason is None:
        return Skipped(job.run_id, "up to date", checkpoint)
    failed = read_failed(folder)
    if not force and failed is not None and failed_attempts(failed) >= render.max_attempts and same_failure(
            failed, checkpoint=checkpoint, episodes=job.episodes, seed=render.seed, same_start=render.same_start,
            lab_commit=lab_commit(), overrides=job.overrides, **_hook_record(job)):
        error = "; ".join(line.strip() for line in str(failed.get("error")).splitlines() if line.strip())
        return Skipped(job.run_id, f"failed before: {error}", checkpoint)
    return replace(job, reason=reason)


def plan_renders(settings: Settings, store: IndexStore, *, run: str | None = None, experiment: str | None = None,
                 episodes: int | None = None, force: bool = False,
                 deleted: frozenset[str] = frozenset()) -> tuple[list[RenderJob], list[Skipped]]:
    """The checkpoints to render (one job per run and kept checkpoint) and those left alone, each
    sorted by run ID, a run's checkpoints the newest first. Reads the index and the mirror; writes
    nothing. `run` is a substring of the run ID, `experiment` an exact name; runs outside these
    filters are not reported. `deleted`: the runs deleted in the dashboard, whose names still own
    their jobs. A run whose files cannot be read (e.g. its visualization folder cannot be listed) gets one
    `Skipped` with `error` set; the other runs are planned. Raises RuntimeError when rendering is
    not configured."""
    render = require_render(settings)
    episodes = render.episodes if episodes is None else episodes
    sources = {src.name: src for src in settings.sources}
    lab_commit = functools.cache(lambda: read_lab_commit(render.lab_dir))  # only asked when a run failed before
    files: dict[str, _SourceFiles] = {}
    jobs: list[RenderJob] = []
    skipped: list[Skipped] = []
    records = store.list_runs()
    for record in sorted(records, key=lambda r: r.run_id):
        src = sources.get(record.source)
        if src is None or (run is not None and run not in record.run_id) \
                or (experiment is not None and record.experiment != experiment):
            continue
        if src.name not in files:
            files[src.name] = _source_files(settings, src, (r.run_id for r in records), deleted)
        try:
            outcomes = _plan_run(settings, store, src, record, files[src.name], episodes, force, lab_commit)
        except OSError as e:
            outcomes = [Skipped(record.run_id, f"could not read its files: {type(e).__name__}: {e}", error=True)]
        for outcome in outcomes:
            (jobs if isinstance(outcome, RenderJob) else skipped).append(outcome)
    return jobs, skipped


@dataclass(frozen=True)
class JobResult:
    run_id: str
    ok: bool
    rendered: tuple[str, ...]  # files placed, videos and images
    diverged: tuple[str, ...]  # the videos among them that were cut short by a non-finite policy action
    error: str | None
    no_frames: tuple[str, ...] = ()  # videos of variants that diverged before their first frame; no file
    # {"only_in_playback": [...], "only_in_run": [...]}: termination terms that differ from training
    termination_differences: dict[str, list[str]] | None = None
    checkpoint: str | None = None  # the job's checkpoint file name; None for a run that was not rendered at all


@dataclass(frozen=True)
class RenderSummary:
    results: tuple[JobResult, ...]  # sorted by run ID, a run's checkpoints the newest first
    skipped: tuple[Skipped, ...]

    @property
    def failed(self) -> int:
        return sum(not result.ok for result in self.results)

    @property
    def rendered(self) -> int:
        """Number of files placed, videos and images."""
        return sum(len(result.rendered) for result in self.results)


class RenderBusy(Exception):
    """Another render holds the lock."""


# The lab scripts that are running now (see `run_lab_script`), so that an interrupted render can stop them.
_running: set[subprocess.Popen] = set()
_running_lock = threading.Lock()
# Set while an interrupted render stops its play processes: their failures are not the runs' failures.
_stopping = threading.Event()


def _kill_group(proc: subprocess.Popen) -> None:
    """Kill a lab script with everything it started (simulator, encoders): SIGKILL to its process group."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _kill_running() -> None:
    _stopping.set()
    with _running_lock:
        for proc in _running:
            _kill_group(proc)


class _RenderFailed(Exception):
    """The play process or its output was not usable; the message goes into `JobResult.error`."""


class FileInTheWay(Exception):
    """The iteration folder holds a file the render must not touch (see `_check_visualization_folder`);
    the run is not rendered."""


def log_tail(log_path: Path) -> str:
    """The last five non-empty lines of a play script's log; "" when it cannot be read."""
    try:
        lines = [line for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
    except OSError:
        return ""
    return "\n".join(lines[-5:])


def run_lab_script(render: RenderCfg, command: list[str], log_path: Path, *, name: str,
                   failed: type[Exception]) -> int:
    """Run a lab script (the play script of a render, the evaluation script of an evaluation) to its
    end and return its exit code; a negative code is the signal that killed it. It runs in the lab
    folder with `[render] env`, its output and errors go to `log_path`. On a timeout (`[render]
    timeout_minutes`) or an interrupt it is killed with everything it started (`_kill_group`), and
    while it runs an interrupted render kills it too (`_kill_running`). Raises `failed` when it
    cannot start ("could not start the <name>: ...") or timed out."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("wb") as log_file:
        try:
            # Its own session, so that a kill reaches the simulator's and the encoders' processes too.
            proc = subprocess.Popen(command, cwd=render.lab_dir, env={**os.environ, **render.env},
                                    stdout=log_file, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as e:
            raise failed(f"could not start the {name}: {e}") from e
        with _running_lock:
            _running.add(proc)
        try:
            code = proc.wait(timeout=render.timeout_minutes * SECONDS_PER_MINUTE)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            if proc.poll() is None:  # timed out, or interrupted
                _kill_group(proc)
                proc.wait()
            with _running_lock:
                _running.discard(proc)
    if code is None:
        raise failed(f"timed out after {render.timeout_minutes} min")
    return code


def _run_play(profile: Profile, render: RenderCfg, job: RenderJob, tmp: Path, log_path: Path) -> None:
    """Run the play script to its end. Raises _RenderFailed on a timeout or a non-zero exit code."""
    code = run_lab_script(render, profile.play_command(render, job, tmp, PLAY_SCRIPT), log_path,
                          name="play script", failed=_RenderFailed)
    if code < 0:
        raise _RenderFailed(f"play script was killed by signal {-code}")
    if code != 0:
        text = log_path.read_text(encoding="utf-8", errors="replace")
        mismatches = [line[len(MISMATCH_PREFIX):] for line in text.splitlines() if line.startswith(MISMATCH_PREFIX)]
        if mismatches:
            raise _RenderFailed("setup does not match the run: " + "; ".join(mismatches))
        if RESULT_PREFIX not in text:  # with a result line, the missing files are named below
            raise _RenderFailed(f"play script exited with code {code}: {log_tail(log_path)}")


@dataclass(frozen=True)
class _PlayResult:
    videos: dict[str, dict]  # the play script's report by video file name; an image has none
    termination_differences: dict[str, list[str]] | None  # None when there are none, or not reported
    sections_not_compared: tuple[str, ...]  # config sections neither side has (a direct-workflow env)


def _diverged_at_once(video: dict) -> bool:
    """A variant that diverged before its first frame: no file, and not a failure."""
    return not video.get("frames") and video.get("diverged") is not None and not video.get("encoder_failed")


def _written(job: RenderJob, result: _PlayResult) -> tuple[str, ...]:
    """The job's visualizations that have a file: all but the videos of variants that diverged before
    their first frame."""
    return tuple(name for name in job.visualizations if not _diverged_at_once(result.videos.get(name, {})))


def _terminations(raw: object) -> dict[str, list[str]] | None:
    if not isinstance(raw, dict):
        return None
    sides = {side: sorted(str(name) for name in raw[side]) if isinstance(raw.get(side), list) else []
             for side in ("only_in_playback", "only_in_run")}
    return sides if any(sides.values()) else None


def _read_result(job: RenderJob, tmp: Path, log_path: Path) -> _PlayResult:
    """The play script's report. Raises _RenderFailed unless every video of the job is reported under
    `videos` and exists with frames, or diverged before its first frame, and every image of the job
    is reported under `images` and exists."""
    videos: dict[str, dict] = {}
    images: set[str] = set()
    terminations = None
    not_compared: tuple[str, ...] = ()
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith(RESULT_PREFIX):
            try:
                result = json.loads(line[len(RESULT_PREFIX):])
                videos = {video["file"]: video for video in result.get("videos", [])}
                images = {image["file"] for image in result.get("images", [])}
                terminations = _terminations(result.get("terminations"))
                raw = result.get("sections_not_compared")
                not_compared = tuple(str(name) for name in raw) if isinstance(raw, list) else ()
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                raise _RenderFailed(f"unreadable result line from the play script: {e}") from e
    if not videos and not images:
        raise _RenderFailed(f"the play script printed no result: {log_tail(log_path)}")
    missing: dict[str, list[str]] = {VIDEO: [], IMAGE: []}
    for name in job.visualizations:
        has_file = (tmp / name).is_file() and (tmp / name).stat().st_size > 0
        video = videos.get(name)
        if kind_of(name) == IMAGE:
            if not (name in images and has_file):
                missing[IMAGE].append(name)
        elif video is None or not (_diverged_at_once(video) or (video.get("frames") and has_file)):
            missing[VIDEO].append(name)
    if missing[VIDEO] or missing[IMAGE]:
        raise _RenderFailed("; ".join(f"no {kind} was written for {', '.join(names)}"
                                      for kind, names in missing.items() if names))
    return _PlayResult(videos=videos, termination_differences=terminations, sections_not_compared=not_compared)


def read_lab_commit(lab_dir: Path) -> str | None:
    """The commit checked out in the lab; None if git cannot tell."""
    try:
        commit = subprocess.run(["git", "-C", str(lab_dir), "rev-parse", "HEAD"], capture_output=True, text=True,
                                timeout=30, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return commit or None


def read_lab_version(lab_dir: Path) -> tuple[str | None, bool]:
    """(commit, has uncommitted changes) of the lab checkout; (None, False) if git cannot tell."""
    commit = read_lab_commit(lab_dir)
    if commit is None:
        return None, False
    try:
        # --no-optional-locks: no `index.lock`, so that git commands run in the lab at the same time do not fail.
        dirty = subprocess.run(["git", "-C", str(lab_dir), "--no-optional-locks", "status", "--porcelain"],
                               capture_output=True, text=True, timeout=30, check=True).stdout.strip() != ""
    except (OSError, subprocess.SubprocessError):
        return None, False
    return commit, dirty


def _check_visualization_folder(job: RenderJob, folder: Path) -> None:
    """Raise FileInTheWay if the manifest cannot be read (rendered files cannot be told from others),
    or if a file the job would write exists but the manifest does not list it: it was put there by
    hand and must not be overwritten."""
    if manifest_unreadable(folder):
        raise FileInTheWay(f"{folder / MANIFEST_FILE} cannot be read, so rendered files cannot be told from "
                            "files put there by hand; repair it, or delete it and the rendered files")
    listed = read_manifest(folder)
    in_the_way = [name for name in job.visualizations if name not in listed and (folder / name).exists()]
    if in_the_way:
        was = "was" if len(in_the_way) == 1 else "were"
        raise FileInTheWay(f"{', '.join(in_the_way)} in {folder} {was} not made by a render and would be "
                            "overwritten; move or delete it")


def place_files(names: tuple[str, ...], tmp: Path, folder: Path) -> None:
    """Copy the files `names` into `folder` without ever showing a partial file: all copies are made
    under a temporary name first, then renamed. On a failure the temporary copies are removed."""
    folder.mkdir(parents=True, exist_ok=True)
    parts = [(folder / f".{name}{PART_SUFFIX}", folder / name) for name in names]
    try:
        for (part, _), name in zip(parts, names):
            shutil.copyfile(tmp / name, part)
        for part, final in parts:
            os.replace(part, final)
    except BaseException:
        for part, _ in parts:
            part.unlink(missing_ok=True)
        raise


def record_failure(settings: Settings, error: str, write: Callable[[], None]) -> str:
    """Record a failed render or evaluation with `write`, which writes the failure record into the
    checkpoint's file. Returns `error`, with a note if it could not be recorded (`write` raised
    OSError). Nothing is written while the data disk is gone."""
    if not settings.data_root_available():
        return error
    try:
        write()
    except OSError as e:
        return f"{error} (the failure could not be recorded: {e})"[-ERROR_CHARS:]
    return error


def _record_failure(settings: Settings, job: RenderJob, folder: Path, error: str) -> str:
    """Record the failure in the run's manifest, keeping its files. Returns `error`, with a note if
    it could not be recorded. Nothing is recorded while the data disk is gone or the render is
    being interrupted."""
    render = require_render(settings)
    if _stopping.is_set():
        return error

    def write() -> None:
        failed = failure_record(read_failed(folder), checkpoint=job.checkpoint.name, episodes=job.episodes,
                                seed=job.seed, same_start=render.same_start, lab_commit=read_lab_commit(render.lab_dir),
                                **_hook_record(job), overrides=job.overrides, error=error,
                                failed_at=datetime.now().isoformat(timespec="seconds"))
        write_manifest(folder, read_manifest(folder), failed=failed)

    return record_failure(settings, error, write)


def _remove_replaced(entries: dict[str, dict], job: RenderJob, placed: tuple[str, ...], folder: Path) -> None:
    """Remove the rendered files this render did not replace: an earlier plan's names, and the
    files of variants that now have none. Only entries a render wrote (they have `rendered_at`) under
    a name a render gives (`<variant>.mp4`, `play.mp4` or an image variant's name, so never a path)
    are touched."""
    rendered = [name for name, entry in entries.items() if "rendered_at" in entry and is_rendered_name(name)]
    for name in [name for name in rendered if name not in placed]:
        (folder / name).unlink(missing_ok=True)
        if name not in job.visualizations:
            del entries[name]


def _failed(job: RenderJob, error: str) -> JobResult:
    return JobResult(run_id=job.run_id, ok=False, rendered=(), diverged=(), error=error,
                     checkpoint=job.checkpoint.name)


def render_job(settings: Settings, job: RenderJob) -> JobResult:
    """Render all visualizations of one checkpoint of a run and place them. Does not raise for a failed
    render."""
    render = require_render(settings)
    # One log per checkpoint: with `parallel_runs` > 1, two checkpoints of a run may render at once.
    log_path = settings.render_logs_dir / job.run_id / f"{iteration_dir_name(job.iteration)}.log"
    folder = iteration_dir(settings, job.run_id, job.iteration)
    settings.render_tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=settings.render_tmp_dir))
    try:
        _check_visualization_folder(job, folder)
        _run_play(settings.profile, render, job, tmp, log_path)
        result = _read_result(job, tmp, log_path)
        if not settings.data_root_available():
            # The disk went away during the render; the bare mount point must not be written to.
            raise _RenderFailed(f"data disk is not mounted: {settings.require_mount}")
        _check_visualization_folder(job, folder)  # a file may have been put there while the play script ran
        placed = _written(job, result)
        # Before placing: between the renames and the manifest write, the new files are not listed.
        commit, dirty = read_lab_version(render.lab_dir)
        now = datetime.now().isoformat(timespec="seconds")
        place_files(placed, tmp, folder)
        entries = read_manifest(folder)
        _remove_replaced(entries, job, placed, folder)
        for name in job.visualizations:
            video = result.videos.get(name)  # None for an image, which has no frames or episodes
            entries[name] = {
                "checkpoint": job.checkpoint.name, "episodes": job.episodes, "seed": job.seed,
                "same_start": render.same_start, "task": job.task,
                "overrides": list(job.overrides), "dropped_overrides": list(job.dropped_overrides),
                **_hook_record(job), "lab_commit": commit, "lab_dirty": dirty, "rendered_at": now,
                **({"episodes_recorded": video.get("episodes_recorded"), "frames": video.get("frames"),
                    "diverged": video.get("diverged")} if video is not None else {}),
                "termination_differences": result.termination_differences,
            }
            if result.sections_not_compared:  # absent: every section was compared
                entries[name]["sections_not_compared"] = list(result.sections_not_compared)
        write_manifest(folder, entries)
    except FileInTheWay as e:  # not recorded as a failure: it is gone once the file is moved
        return _failed(job, str(e)[-ERROR_CHARS:])
    except OSError as e:
        # Not recorded either: a full or failing disk is not the run's fault, and the retried syncs
        # would reach `max_attempts` within minutes and skip the run after the disk is fixed.
        return _failed(job, f"{type(e).__name__}: {e}"[-ERROR_CHARS:])
    except _RenderFailed as e:
        return _failed(job, _record_failure(settings, job, folder, str(e)[-ERROR_CHARS:]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return JobResult(run_id=job.run_id, ok=True, rendered=placed,
                     diverged=tuple(name for name in placed if result.videos.get(name, {}).get("diverged")), error=None,
                     no_frames=tuple(name for name in job.visualizations if name not in placed),
                     termination_differences=result.termination_differences, checkpoint=job.checkpoint.name)


def try_job(settings: Settings, job: RenderJob, out_dir: Path) -> JobResult:
    """Render the visualizations of `job` into `out_dir` and nowhere else: nothing is placed in the
    visualization folders and a failure is not recorded. The play script's log is `out_dir/play.log`. Used to try
    a fix of a failed render (`tracker render-try`, see `tracker.render_fix`). Does not raise for a
    failed render."""
    render = require_render(settings)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "play.log"
    try:
        _run_play(settings.profile, render, job, out_dir, log_path)
        result = _read_result(job, out_dir, log_path)
    except _RenderFailed as e:
        return _failed(job, str(e)[-ERROR_CHARS:])
    placed = _written(job, result)
    return JobResult(run_id=job.run_id, ok=True, rendered=placed,
                     diverged=tuple(name for name in placed if result.videos.get(name, {}).get("diverged")), error=None,
                     no_frames=tuple(name for name in job.visualizations if name not in placed),
                     termination_differences=result.termination_differences, checkpoint=job.checkpoint.name)


def lock_render(lock: IO) -> None:
    """Take the render lock on the open file `lock`, waiting up to `LOCK_WAIT_S`. Raises RenderBusy
    when it stays held."""
    deadline = time.monotonic() + LOCK_WAIT_S
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise RenderBusy("another render is running") from None
        time.sleep(LOCK_RETRY_S)


def move_flat_videos_unless_rendering(settings: Settings) -> FlatMove | None:
    """`tracker.visualizations.move_flat_videos` under the render lock. None, without moving anything, when
    a render holds the lock (after waiting `LOCK_WAIT_S`): that render moves them at its start."""
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    with (settings.state_dir / LOCK_FILE).open("w") as lock:
        try:
            lock_render(lock)
        except RenderBusy:
            return None
        return move_flat_videos(settings)


def render_all(settings: Settings, store: IndexStore, *, run: str | None = None, experiment: str | None = None,
               episodes: int | None = None, force: bool = False, deleted: frozenset[str] = frozenset(),
               on_result: Callable[[JobResult], None] | None = None) -> RenderSummary:
    """Plan and render (`deleted` as in `plan_renders`). `on_result` is called as each job finishes.
    A run whose videos of earlier renders could not be moved into iteration folders, or whose files
    could not be read for the plan, is not rendered: it gets one failed result (without a
    checkpoint), which is not recorded as a failed attempt. Raises RuntimeError when rendering is not configured, the data disk is not mounted or
    the visualization folders cannot be listed for the move, RenderBusy when another render is running
    (after waiting `LOCK_WAIT_S`). An interrupt (KeyboardInterrupt) kills the running play processes
    before it propagates."""
    render = require_render(settings)
    if not settings.data_root_available():
        raise RuntimeError(f"data disk is not mounted: {settings.require_mount}")
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    with (settings.state_dir / LOCK_FILE).open("w") as lock:
        lock_render(lock)
        _stopping.clear()
        # Holding the lock, anything in the temp folder was left by a render that was killed.
        shutil.rmtree(settings.render_tmp_dir, ignore_errors=True)
        try:
            moves = move_flat_videos(settings)
        except OSError as e:  # planned without the move, those videos would be rendered again
            raise RuntimeError(f"could not move the videos into iteration folders: {e}") from e
        jobs, skipped = plan_renders(settings, store, run=run, experiment=experiment, episodes=episodes, force=force,
                                     deleted=deleted)
        # A run whose move failed or that could not be planned is not rendered; it fails for this
        # render only. Runs outside the filters are not reported (the plan does not name them).
        errors = {run_id: f"could not move its videos into iteration folders: {error}"
                  for run_id, error in moves.failed.items()}
        for skip in skipped:
            if skip.error:
                errors.setdefault(skip.run_id, skip.reason)
        unrendered = [JobResult(run_id=run_id, ok=False, rendered=(), diverged=(), error=errors[run_id][-ERROR_CHARS:])
                      for run_id in sorted({outcome.run_id for outcome in (*jobs, *skipped)} & errors.keys())]
        jobs = [job for job in jobs if job.run_id not in errors]
        skipped = [skip for skip in skipped if skip.run_id not in errors]
        if on_result is not None:
            for result in unrendered:
                on_result(result)
        if not jobs and not unrendered:  # the progress file keeps the last render that did something
            return RenderSummary(results=(), skipped=tuple(skipped))
        # For the dashboard's progress bar (see tracker.render_progress).
        progress = ProgressWriter(settings, RenderProgress(
            started_at=time.time(), total=len(jobs),
            visualizations_total=sum(len(job.visualizations) for job in jobs)))

        def run_one(job: RenderJob) -> JobResult:
            progress.start(job.run_id)
            try:
                result = render_job(settings, job)
            except Exception as e:  # one job must never stop the others
                result = _failed(job, f"{type(e).__name__}: {e}"[-ERROR_CHARS:])
            progress.end(job.run_id, ok=result.ok, visualizations=len(result.rendered))
            if on_result is not None:
                on_result(result)
            return result

        pool = ThreadPoolExecutor(max_workers=render.parallel_runs)
        try:
            results = list(pool.map(run_one, jobs))
        except BaseException:  # Ctrl-C or SIGTERM: stop the simulators instead of waiting for them
            pool.shutdown(wait=False, cancel_futures=True)
            _kill_running()
            raise
        finally:
            pool.shutdown(wait=True)
            _stopping.clear()
            progress.finish()
    # Stable: a run's checkpoints keep their order.
    return RenderSummary(results=tuple(sorted((*unrendered, *results), key=lambda result: result.run_id)),
                         skipped=tuple(skipped))
