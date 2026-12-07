"""The sync pipeline, the same for the server's sync job (`tracker.scheduler`) and `tracker sync`:
remove the files of runs deleted long enough ago (see `tracker.trash`), move videos rendered
before iteration folders existed into them (see `tracker.visualizations`; skipped while a render runs,
which moves them itself), sync all sources, update the index, then back up the annotations if they
changed. Starting a render afterwards is left to the caller, and so is holding the job lock
while it runs (see `tracker.locks`).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from tracker.annotations import AnnotationStore
from tracker.config import Settings
from tracker.index import IndexStore
from tracker.indexer import build_index
from tracker.render import move_flat_videos_unless_rendering
from tracker.sync import SyncState, sync_all
from tracker.trash import purge_expired

log = logging.getLogger(__name__)


def move_videos(settings: Settings) -> None:
    """Move videos rendered before iteration folders existed into them, unless a render runs (see
    `tracker.render.move_flat_videos_unless_rendering`). A failure, also of a single run, is logged,
    not raised."""
    try:
        result = move_flat_videos_unless_rendering(settings)
    except Exception:
        log.exception("moving videos into iteration folders failed")
        return
    if result is None:
        return
    if result.moved:
        log.info("moved %d videos into iteration folders", result.moved)
    for run_id, error in result.failed.items():
        log.error("could not move the videos of %s into iteration folders: %s", run_id, error)


def sync_and_index(settings: Settings, index: IndexStore, annotations: AnnotationStore, *,
                   on_index: Callable[[dict], None] | None = None) -> list[SyncState]:
    """Run the pipeline and return each source's sync state. A failed purge or video move is logged
    and the rest still runs; a failing sync or index build raises, after the backup. `on_index`
    gets the index build's result (see `build_index`)."""
    try:
        try:
            purge_expired(settings, annotations)
        except Exception:
            log.exception("removing the files of deleted runs failed")
        move_videos(settings)
        states = sync_all(settings, exclude=annotations.deleted_run_ids())
        stats = build_index(settings, index, deleted=annotations.deleted_run_ids())
    finally:
        annotations.backup_if_changed()
    if on_index is not None:
        on_index(stats)
    return states
