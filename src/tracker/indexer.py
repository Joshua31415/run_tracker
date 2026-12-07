"""Build the index: walk every source's run folders through its adapter and fill the IndexStore.

Run folders are `<runs_root>/<experiment>/<run>`, where `<experiment>` is not in the source's
`skip` list and does not start with "." (such as the trash of deleted local runs, see
`tracker.trash`), and the adapter accepts `<run>` as a run folder. A top-level folder's subfolders
that are not runs are read the same way, as the experiments of a group folder:
`<runs_root>/<group>/<experiment>/<run>` (e.g. the runs of jobs submitted from a git worktree, one
group folder per branch). Such an experiment is named `<group>/<experiment>`, so the run ID stays
`<source>/<experiment>/<run>`. A run whose files did not change (same adapter fingerprint) keeps
its stored config and scalars; status, job match and visualization count (the videos and images of
the run's newest rendered checkpoint, see `tracker.visualizations.visualization_count`) are recomputed on every build.

Status is judged against the source's last successful sync for `ssh` sources (the mirror is only
as fresh as that), and against `now` for `local` sources. Runs gone from a source's folder are
removed from the index, but only for sources (and experiment folders) that could be listed in
this build. Without the data disk the index is not touched at all. Runs deleted in the dashboard
(`deleted`, see `tracker.trash`) are not indexed, also while their files are still on disk.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from tracker import eval_manifest
from tracker.adapters import RunFormatAdapter
from tracker.config import Settings, SourceCfg
from tracker.index import IndexStore, RunContents
from tracker.launchers import SourceJobs, source_launcher
from tracker.models import RunRecord
from tracker.status import UNKNOWN, derive_status
from tracker.sync import load_sync_states
from tracker.visualizations import visualization_count, visualization_groups

log = logging.getLogger(__name__)


def source_run_names(src: SourceCfg, run_ids: Iterable[str], deleted: Iterable[str]) -> frozenset[str]:
    """The run names of `src` among `run_ids` and the runs `deleted` in the dashboard (IDs of all
    sources may be passed), for matching jobs to runs (see `tracker.launchers.SourceJobs`). A deleted
    run's name still counts, also after its files were removed: its jobs stay its own and do not
    pass to a run whose name is shorter."""
    adapter = src.run_format
    prefix = f"{src.name}/"
    return frozenset(adapter.parse_dir_name(run_id.rpartition("/")[2])[1]
                     for run_id in (*run_ids, *deleted) if run_id.startswith(prefix))


def build_index(settings: Settings, store: IndexStore, *, now: float | None = None,
                deleted: frozenset[str] = frozenset()) -> dict:
    """Index all sources. Returns {"indexed", "skipped", "errors", "unavailable"}: runs read from
    their files, runs left unchanged, runs with an `error`, and whether the data disk was missing."""
    stats: dict[str, Any] = {"indexed": 0, "skipped": 0, "errors": 0, "unavailable": False}
    if not settings.data_root_available():
        # Without the disk every ssh run would look deleted; keep the index as it is.
        return {**stats, "unavailable": True}
    now = time.time() if now is None else now
    sync_states = {state.source: state for state in load_sync_states(settings)}

    found: set[str] = set()
    scanned: set[str] = set()  # sources whose runs folder could be listed
    unreadable: set[tuple[str, str]] = set()  # (source, experiment) folders that could not be listed
    for src in settings.sources:
        adapter = src.run_format
        run_dirs = _discover(settings.runs_root(src), src, adapter, unreadable)
        if run_dirs is None:
            continue
        scanned.add(src.name)
        reference_time = sync_states[src.name].last_success if src.kind == "ssh" else now
        launcher = source_launcher(src)
        jobs = launcher.read_jobs(settings, src) if launcher is not None else None
        run_names = source_run_names(src, (f"{src.name}/{experiment}/{run_dir.name}"
                                           for experiment, run_dir in run_dirs), deleted)
        for experiment, run_dir in run_dirs:
            run_id = f"{src.name}/{experiment}/{run_dir.name}"
            if run_id in deleted:
                continue
            found.add(run_id)
            try:
                outcome, record = _index_run(settings, store, adapter, src.name, experiment, run_dir,
                                             jobs, run_names, reference_time)
            except Exception:  # the index itself could not be written; the stored run is kept
                log.exception("could not index %s", run_id)
                stats["errors"] += 1
                continue
            stats[outcome] += 1
            if record.error is not None:
                stats["errors"] += 1

    keep = found | {r.run_id for r in store.list_runs()
                    if r.source not in scanned or _in_unreadable(r.source, r.experiment, unreadable)}
    store.remove_missing(keep)
    return stats


def _in_unreadable(source: str, experiment: str, unreadable: set[tuple[str, str]]) -> bool:
    """Whether the experiment's folder, or the group folder it is in, could not be listed."""
    return any(source == u_source and (experiment == u_exp or experiment.startswith(f"{u_exp}/"))
               for u_source, u_exp in unreadable)


def _subfolders(folder: Path, src: SourceCfg) -> list[Path]:
    """The folders in `folder` that may be experiments; raises OSError when it cannot be listed."""
    return sorted(p for p in folder.iterdir()
                  if p.is_dir() and p.name not in src.skip and not p.name.startswith("."))


def _discover(root: Path, src: SourceCfg, adapter: RunFormatAdapter,
              unreadable: set[tuple[str, str]]) -> list[tuple[str, Path]] | None:
    """(experiment, run folder) pairs; None when the source's folder is missing or unreadable.
    Experiment and group folders that cannot be listed are added to `unreadable`."""
    if not root.is_dir():
        return None
    try:
        top = _subfolders(root, src)
    except OSError:
        return None
    found = []
    for exp in top:
        try:
            folders = sorted(d for d in exp.iterdir() if d.is_dir())
            runs = [d for d in folders if adapter.is_run_dir(d)]
        except OSError:
            unreadable.add((src.name, exp.name))
            continue
        found += [(exp.name, d) for d in runs]
        # The folders that are not runs: experiments when `exp` is a group folder.
        for nested in (d for d in folders if d not in runs and d.name not in src.skip and not d.name.startswith(".")):
            experiment = f"{exp.name}/{nested.name}"
            try:
                found += [(experiment, d) for d in sorted(nested.iterdir()) if d.is_dir() and adapter.is_run_dir(d)]
            except OSError:
                unreadable.add((src.name, experiment))
    return found


def _fingerprint(settings: Settings, adapter: RunFormatAdapter, run_dir: Path, run_id: str) -> str:
    """The adapter's fingerprint of the run folder, followed by that of the run's evaluations (see
    `tracker.eval_manifest`) when it has any: both feed the stored scalars."""
    evaluations = eval_manifest.fingerprint(settings, run_id)
    return adapter.fingerprint(run_dir) + (f"|eval:{evaluations}" if evaluations else "")


def _index_run(settings: Settings, store: IndexStore, adapter: RunFormatAdapter, source: str,
               experiment: str, run_dir: Path, jobs: SourceJobs | None, run_names: frozenset[str],
               reference_time: float | None) -> tuple[str, RunRecord]:
    """Index one run and return ("indexed" | "skipped", record). A part that cannot be read is
    left empty and noted in `record.error`; the rest of the run is still indexed."""
    run_id = f"{source}/{experiment}/{run_dir.name}"
    errors: list[str] = []

    def attempt(fn: Callable[..., Any], *args: Any, default: Any = None) -> Any:
        try:
            return fn(*args)
        except Exception as e:
            errors.append(f"{type(e).__name__}: {e}")
            return default

    fingerprint = attempt(_fingerprint, settings, adapter, run_dir, run_id)
    stored = store.get_run(run_id) if fingerprint is not None and fingerprint == store.get_fingerprint(run_id) else None
    if stored is not None:
        outcome, contents = "skipped", None
        last_iteration, max_iterations, scalar_tags = stored.last_iteration, stored.max_iterations, stored.scalar_tags
    else:
        outcome = "indexed"
        config = attempt(adapter.load_config, run_dir, default={})
        scalars = {**attempt(adapter.read_scalars, run_dir, default={}),
                   **attempt(eval_manifest.run_scalars, settings, run_id, default={})}
        contents = RunContents(config=config, reward_terms=attempt(adapter.reward_terms, config, default=[]),
                               scalars=scalars)
        max_iterations = adapter.max_iterations(config)
        last_iteration = attempt(adapter.last_iteration, scalars)
        scalar_tags = tuple(sorted(scalars))

    started, run_name = adapter.parse_dir_name(run_dir.name)
    job = jobs.find_job(run_name, started, window_min=settings.job_match_window_min,
                        run_names=run_names) if jobs is not None else None
    events_mtime = attempt(adapter.events_mtime, run_dir)
    if reference_time is None:  # an ssh source that never synced
        status = UNKNOWN
    else:
        status = derive_status(job=job, reached_end=adapter.reached_end(last_iteration, max_iterations),
                               events_mtime=events_mtime, reference_time=reference_time,
                               running_window_min=settings.running_window_min)
    record = RunRecord(
        run_id=run_id, source=source, experiment=experiment, dir_name=run_dir.name,
        run_name=run_name, display_name=run_name or run_dir.name,
        started=started.isoformat() if started is not None else None,
        status=status, status_as_of=reference_time,
        last_iteration=last_iteration, max_iterations=max_iterations, scalar_tags=scalar_tags,
        visualization_count=visualization_count(attempt(visualization_groups, settings, run_id, default=[])),
        job_id=job.job_id if job is not None else None,
        error="; ".join(errors) or None,
        sweep=jobs.sweep(job.job_id if job is not None else None, run_name, started,
                         run_names=run_names) if jobs is not None else None,
        sweep_description=jobs.sweep_description(job.job_id if job is not None else None, run_name,
                                                 started, run_names=run_names)
        if jobs is not None else None,
    )
    # A run with an error gets no fingerprint, so the next build reads it again.
    store.upsert_run(record, fingerprint=None if errors else fingerprint, contents=contents)
    return outcome, record
