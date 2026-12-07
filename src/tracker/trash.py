"""Deleting runs from the dashboard.

Deleting marks the run in the annotation store (`deleted_runs`), which takes it out of the index
and out of the sync; the run can be restored. Its files are removed for good `trash_keep_days`
after the deletion, by the daily sync job, or at once on request. The mark stays after that: the
sync must not copy the run again. Nothing on the source host is ever changed, and the job
launcher's files in the mirror (e.g. Slurm logs) are left alone.

- A run of an `ssh` source is a copy: its mirrored run folder stays where it is until the files
  are removed. Files that come back after the removal (a sync or a render that was running then
  writes them again) are removed by the next sync job.
- A run of a `local` source is the only copy, in the training folder. Deleting moves its folder to
  `<runs_path>/.tracker-trash/<experiment>/<run>` (a rename on the same disk, never a copy), so
  that the lab's tools, which look for runs in `<runs_path>/<experiment>/`, no longer find it.
  Restoring moves it back. A run still training cannot be deleted (the API checks its status).
  Once its files are removed it cannot be restored.

The run's visualization folder stays where it is until the files are removed, for both kinds.
A run's annotations (note, tags, favorite, groups) are kept and show again when it is restored.
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from pathlib import Path

from tracker.annotations import AnnotationStore
from tracker.config import Settings, SourceCfg
from tracker.visualizations import visualization_dir

DAY_S = 86400.0
TRASH_DIR = ".tracker-trash"  # in a local source's runs_path; the indexer skips folders starting with "."

log = logging.getLogger(__name__)


class TrashConflict(OSError):
    """A run folder cannot be moved: a folder is in the way."""


def _parse(settings: Settings, run_id: str) -> tuple[SourceCfg, str, str]:
    """(source, experiment, run folder name) of `run_id`; ValueError unless it is
    `<source>/<experiment>/<run>` of a source in config.toml, where `<experiment>` is one folder
    or, in a worktree folder, two (see `tracker.indexer`)."""
    parts = run_id.split("/")
    if len(parts) not in (3, 4) or any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"not a run ID: {run_id!r}")
    try:
        src = settings.source(parts[0])
    except KeyError:
        raise ValueError(f"unknown source {parts[0]!r}") from None
    return src, "/".join(parts[1:-1]), parts[-1]


def check_deletable(settings: Settings, run_id: str) -> None:
    """Raise ValueError unless `run_id` is a run ID of a source in config.toml (see `_parse`)."""
    _parse(settings, run_id)


def is_local(settings: Settings, run_id: str) -> bool:
    """Whether `run_id` is a run of a `local` source (its folder is the only copy); False for a run
    ID that is not valid or whose source is gone from config.toml."""
    try:
        return _parse(settings, run_id)[0].kind == "local"
    except ValueError:
        return False


def _local_folders(settings: Settings, run_id: str) -> tuple[Path, Path]:
    """(the run's folder in the training folder, its folder in the trash) of a local run."""
    src, experiment, run = _parse(settings, run_id)
    return settings.run_dir(src, experiment, run), settings.runs_root(src) / TRASH_DIR / experiment / run


def run_paths(settings: Settings, run_id: str) -> list[Path]:
    """The folders that hold a deleted run's files on this machine: its run folder (the mirrored
    one of an ssh run, the one in the trash of a local run) and its visualizations."""
    src, experiment, run = _parse(settings, run_id)
    run_folder = _local_folders(settings, run_id)[1] if src.kind == "local" else settings.run_dir(src, experiment, run)
    return [run_folder, visualization_dir(settings, run_id)]


def _move(source: Path, target: Path) -> None:
    """Rename `source` to `target`, creating target's parent. Never copies: a target on another
    disk raises OSError (EXDEV). TrashConflict when `target` exists."""
    if target.exists() or target.is_symlink():
        raise TrashConflict(f"{target} is in the way")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.rename(source, target)


def move_to_trash(settings: Settings, run_ids: list[str]) -> None:
    """Move the folders of the local runs among `run_ids` to the trash; ssh runs are left alone.
    All or none: when one cannot be moved (TrashConflict, OSError), those moved already are moved
    back and the error is raised. A local run whose folder is gone already is skipped."""
    moved: list[tuple[Path, Path]] = []
    try:
        for run_id in run_ids:
            if not is_local(settings, run_id):
                continue
            folder, trashed = _local_folders(settings, run_id)
            if not (folder.exists() or folder.is_symlink()):
                continue
            _move(folder, trashed)
            moved.append((folder, trashed))
    except OSError:
        for folder, trashed in reversed(moved):
            try:
                os.rename(trashed, folder)
            except OSError:
                log.exception("could not move %s back to %s", trashed, folder)
        raise
    for folder, trashed in moved:
        log.info("moved the deleted run folder %s to %s", folder, trashed)


def check_restorable(settings: Settings, annotations: AnnotationStore, run_ids: list[str]) -> None:
    """ValueError for a local run whose files are removed already: there is no copy to bring back."""
    purged = {d.run_id for d in annotations.deleted_runs() if d.purged_at is not None}
    for run_id in run_ids:
        if run_id in purged and is_local(settings, run_id):
            raise ValueError(f"{run_id}: its files were removed; a run of a local source has no other copy")


def move_back(settings: Settings, run_ids: list[str]) -> None:
    """Move the folders of the local runs among `run_ids` from the trash back to the training
    folder. All or none, like `move_to_trash`. A run whose folder is not in the trash is skipped."""
    moved: list[tuple[Path, Path]] = []
    try:
        for run_id in run_ids:
            if not is_local(settings, run_id):
                continue
            folder, trashed = _local_folders(settings, run_id)
            if not (trashed.exists() or trashed.is_symlink()):
                continue
            _move(trashed, folder)
            moved.append((folder, trashed))
    except OSError:
        for folder, trashed in reversed(moved):
            try:
                os.rename(folder, trashed)
            except OSError:
                log.exception("could not move %s back to %s", folder, trashed)
        raise
    for folder, trashed in moved:
        _remove_empty_parents(trashed)
        log.info("moved the restored run folder %s back to %s", trashed, folder)


def _remove_empty_parents(trashed: Path) -> None:
    """Remove the trash's experiment folder (and worktree folder), and the trash itself, once
    they are empty."""
    folder = trashed.parent
    while True:
        try:
            folder.rmdir()
        except OSError:  # not empty, or gone
            return
        if folder.name == TRASH_DIR:
            return
        folder = folder.parent


def purge_files(settings: Settings, run_id: str) -> None:
    """Remove the run's files for good. Raises OSError when they cannot be removed, and when the
    data disk is not mounted."""
    if not settings.data_root_available():
        raise OSError(f"data disk is not mounted: {settings.require_mount}")
    paths = run_paths(settings, run_id)
    for path in paths:
        if path.is_symlink():
            path.unlink()
        elif path.exists():
            shutil.rmtree(path)
    if is_local(settings, run_id):
        _remove_empty_parents(paths[0])


def purge(settings: Settings, annotations: AnnotationStore, run_ids: list[str], *, now: float | None = None) -> None:
    """Remove the files of deleted runs for good and note it. KeyError for a run that is not deleted."""
    now = time.time() if now is None else now
    deleted = {d.run_id for d in annotations.deleted_runs()}
    for run_id in run_ids:
        if run_id not in deleted:
            raise KeyError(f"{run_id} is not a deleted run")
    for run_id in run_ids:
        purge_files(settings, run_id)
        annotations.mark_purged([run_id], now)
        log.info("removed the files of the deleted run %s", run_id)


def _has_files(settings: Settings, run_id: str) -> bool:
    """Whether any of the run's folders exists; False for a run whose source is gone from
    config.toml."""
    try:
        paths = run_paths(settings, run_id)
    except ValueError:
        return False
    return any(path.exists() or path.is_symlink() for path in paths)


def purge_expired(settings: Settings, annotations: AnnotationStore, *, now: float | None = None) -> list[str]:
    """Purge every run deleted more than `trash_keep_days` ago, and remove the files that came back
    for runs purged before (their `purged_at` stays). A run that cannot be purged is logged and
    tried again next time. Returns the IDs of the runs whose files were removed."""
    now = time.time() if now is None else now
    if not settings.data_root_available():
        return []
    purged = []
    for record in annotations.deleted_runs():
        if record.purged_at is not None:
            if not _has_files(settings, record.run_id):
                continue
            try:
                purge_files(settings, record.run_id)
            except OSError:
                log.exception("could not remove the files that came back for the deleted run %s", record.run_id)
            else:
                log.info("removed the files that came back for the deleted run %s", record.run_id)
                purged.append(record.run_id)
            continue
        if now - record.deleted_at < settings.trash_keep_days * DAY_S:
            continue
        try:
            purge(settings, annotations, [record.run_id], now=now)
        except (OSError, ValueError):  # ValueError: its source is gone from config.toml
            log.exception("could not remove the files of the deleted run %s", record.run_id)
        else:
            purged.append(record.run_id)
    return purged
