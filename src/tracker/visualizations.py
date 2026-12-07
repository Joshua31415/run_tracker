"""Where a run's visualizations (its videos and images) are, and the one-time move into that layout.

A run's visualization folder is `<data_root>/videos/<run id>/`. The renderer writes the
visualizations of the checkpoint of iteration N into its sub-folder `iter_<N, 6 digits>/`, with their
own `render.json` (see `tracker.render_manifest`). Files directly in the run's visualization folder
are the user's own; the dashboard lists them as "Other visualizations" and nothing here changes them.
A file is a video or an image by its suffix (`kind_of`); other files are not listed.

Before this layout, videos were rendered into the run's visualization folder itself (there were no
images then). `move_flat_videos` moves every video file such a `render.json` lists into the
iteration folder of the checkpoint its entry names, so nothing is rendered again. Each file is renamed once, so it is always in exactly
one place, and its entry is written in the new folder before it is dropped from the old one; a move
that stops in the middle goes on at the next call. A run whose move fails does not stop the others.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from tracker.adapters import RunFormatAdapter, kept_checkpoints
from tracker.config import Settings
from tracker.overview_manifest import read_overviews
from tracker.render_manifest import MANIFEST_FILE, manifest_unreadable, read_failed, read_manifest, write_manifest

# The video and image formats browsers show, with the content type the API serves them as.
VIDEO_TYPES = {".mp4": "video/mp4", ".webm": "video/webm"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
MEDIA_TYPES = {**VIDEO_TYPES, **IMAGE_TYPES}
VIDEO_SUFFIXES = tuple(VIDEO_TYPES)
VIDEO = "video"
IMAGE = "image"

ITERATION_DIR = "iter_{:06d}"
_ITERATION_DIR = re.compile(r"iter_(\d{6,})")
WARNING = "The lab's current code differs from this run's training: {differences}."
DIFFERENCE_WORDS = (("only_in_playback", "terminations only in playback"),
                    ("only_in_run", "terminations only in the run"))

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Visualization:
    """A video or image file of a run."""

    name: str  # the file's name
    kind: str  # VIDEO or IMAGE


@dataclass(frozen=True)
class VisualizationGroup:
    """The visualizations of one rendered checkpoint, or (`iteration` None) the user's own files."""

    iteration: int | None
    checkpoint: str | None  # the checkpoint file named in the folder's manifest; None when unknown
    # The group of the run's newest checkpoint; no group has it while that one has no visualizations.
    latest: bool
    dir: Path
    # Sorted by name; in a rendered group the overviews come first (see `tracker.overview_manifest`).
    visualizations: list[Visualization]
    note: str | None  # `difference_warning` of the group's render, if it recorded a difference


def kind_of(name: str) -> str | None:
    """Whether the file `name` is a video (VIDEO) or an image (IMAGE), by its suffix; None for any
    other file."""
    suffix = Path(name).suffix.lower()
    if suffix in VIDEO_TYPES:
        return VIDEO
    return IMAGE if suffix in IMAGE_TYPES else None


def visualization_dir(settings: Settings, run_id: str) -> Path:
    """The run's visualization folder: its iteration folders and the user's own files."""
    return settings.visualizations_root / run_id


def iteration_dir_name(iteration: int) -> str:
    return ITERATION_DIR.format(iteration)


def folder_iteration(name: str) -> int | None:
    """The iteration of an iteration folder's name; None for any other name."""
    match = _ITERATION_DIR.fullmatch(name)
    if match is None or iteration_dir_name(int(match[1])) != name:
        return None
    return int(match[1])


def iteration_dir(settings: Settings, run_id: str, iteration: int) -> Path:
    """Where the visualizations of the run's checkpoint of `iteration` are rendered to."""
    return visualization_dir(settings, run_id) / iteration_dir_name(iteration)


def _visualizations(folder: Path) -> list[Visualization]:
    """The video and image files in `folder`, sorted by name; [] without the folder."""
    if not folder.is_dir():
        return []
    found = [Visualization(name=p.name, kind=kind) for p in folder.iterdir()
             if (kind := kind_of(p.name)) is not None and p.is_file()]
    return sorted(found, key=lambda visualization: visualization.name)


def list_visualizations(settings: Settings, run_id: str, iteration: int | None = None) -> list[str]:
    """The names of the visualizations of the run's checkpoint of `iteration`, or (None) of the run's
    own files."""
    folder = visualization_dir(settings, run_id) if iteration is None else iteration_dir(settings, run_id, iteration)
    return [visualization.name for visualization in _visualizations(folder)]


def difference_warning(differences: dict | None) -> str | None:
    """A render's `termination_differences` (see `tracker.render_manifest`) as one sentence; None
    when there are none."""
    parts = []
    for side, words in DIFFERENCE_WORDS:
        names = (differences or {}).get(side)
        if isinstance(names, list) and names:
            parts.append(f"{words}: {', '.join(str(name) for name in names)}")
    return WARNING.format(differences="; ".join(parts)) if parts else None


def _run_adapter(settings: Settings, run_id: str) -> tuple[RunFormatAdapter, Path] | None:
    """The adapter of the run's source and its run folder; None when the source is not configured."""
    source, _, rest = run_id.partition("/")
    experiment, _, dir_name = rest.rpartition("/")
    try:
        src = settings.source(source)
    except KeyError:
        return None
    return src.run_format, settings.run_dir(src, experiment, dir_name)


def checkpoint_dir(settings: Settings, run_id: str, checkpoint: str) -> Path | None:
    """The iteration folder of the run's checkpoint file `checkpoint`; None when its iteration
    cannot be read."""
    found = _run_adapter(settings, run_id)
    iteration = found[0].checkpoint_iteration(checkpoint) if found is not None else None
    return iteration_dir(settings, run_id, iteration) if iteration is not None else None


def _newest_iteration(settings: Settings, run_id: str) -> int | None:
    found = _run_adapter(settings, run_id)
    if found is None:
        return None
    adapter, run_dir = found
    kept = kept_checkpoints(run_dir, adapter, 0)  # 0: the latest only
    return adapter.checkpoint_iteration(kept[-1].name) if kept else None


def rendered_iterations(settings: Settings, run_id: str) -> list[int]:
    """The iterations whose folders in the run's visualization folder have visualizations, newest
    first. Raises OSError when a folder cannot be listed."""
    folder = visualization_dir(settings, run_id)
    if not folder.is_dir():
        return []
    return sorted((iteration for sub in folder.iterdir()
                   if (iteration := folder_iteration(sub.name)) is not None and _visualizations(sub)), reverse=True)


def _rendered_group(folder: Path, iteration: int, visualizations: list[Visualization]) -> VisualizationGroup:
    overviews = read_overviews(folder)
    visualizations = sorted(visualizations, key=lambda visualization: (visualization.name not in overviews,
                                                                       visualization.name))
    entries = [*read_manifest(folder).values(), *overviews.values()]
    checkpoint = next((e["checkpoint"] for e in entries if isinstance(e.get("checkpoint"), str)), None)
    notes = (difference_warning(e.get("termination_differences")) for e in entries
             if isinstance(e.get("termination_differences"), dict))
    return VisualizationGroup(iteration=iteration, checkpoint=checkpoint, latest=False, dir=folder,
                              visualizations=visualizations,
                              note=next((note for note in notes if note is not None), None))


def visualization_groups(settings: Settings, run_id: str) -> list[VisualizationGroup]:
    """The run's visualizations as they are on disk now: one group per iteration folder that has
    some, newest first, then the user's own files if there are any. `latest` is set only on the group
    of the run's newest checkpoint: when that checkpoint has no visualizations (or the run folder has
    no checkpoint), no group has it."""
    folder = visualization_dir(settings, run_id)
    rendered = []
    if folder.is_dir():
        for sub in folder.iterdir():
            iteration = folder_iteration(sub.name)
            if iteration is not None and sub.is_dir() and (visualizations := _visualizations(sub)):
                rendered.append(_rendered_group(sub, iteration, visualizations))
    rendered.sort(key=lambda group: group.iteration, reverse=True)
    if rendered:
        newest = _newest_iteration(settings, run_id)
        rendered = [replace(g, latest=True) if g.iteration == newest else g for g in rendered]
    own = _visualizations(folder)
    if own:
        rendered.append(VisualizationGroup(iteration=None, checkpoint=None, latest=False, dir=folder,
                                           visualizations=own, note=None))
    return rendered


def visualization_count(groups: list[VisualizationGroup]) -> int:
    """The number of visualizations of the first group (see `visualization_groups`): of the newest
    rendered checkpoint, or of the user's own files when no checkpoint was rendered."""
    return len(groups[0].visualizations) if groups else 0


@dataclass(frozen=True)
class FlatMove:
    """What `move_flat_videos` did."""

    moved: int = 0  # files moved
    failed: dict[str, str] = field(default_factory=dict)  # run ID -> error, for runs whose move stopped


def move_flat_videos(settings: Settings) -> FlatMove:
    """Move the videos rendered into run visualization folders themselves into their iteration folders
    (see the module's docstring), for every run visualization folder of a configured source. A folder whose
    `render.json` cannot be read is left as it is, and so are entries that are not video files or
    whose checkpoint has no iteration the source's adapter can read. An OSError in one run's folder
    stops the move of that run only; the run is named in the result. Nothing is done while the data
    disk is not mounted. Raises OSError when a source's or experiment's visualization folder cannot be
    listed. The caller holds the render lock."""
    if not settings.data_root_available():
        return FlatMove()
    moved = 0
    failed: dict[str, str] = {}
    for src in settings.sources:
        adapter = src.run_format
        root = settings.visualizations_root / src.name
        experiments = sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
        for experiment in experiments:
            for folder in sorted(p for p in experiment.iterdir() if p.is_dir()):
                try:
                    if (folder / MANIFEST_FILE).is_file():
                        moved += _move_run(folder, adapter)
                except OSError as e:
                    failed[f"{src.name}/{experiment.name}/{folder.name}"] = f"{type(e).__name__}: {e}"
    return FlatMove(moved=moved, failed=failed)


def _move_run(folder: Path, adapter: RunFormatAdapter) -> int:
    """Move the files listed in `folder`'s manifest; see `move_flat_videos`."""
    if manifest_unreadable(folder):
        log.warning("%s cannot be read; its videos are not moved into iteration folders", folder / MANIFEST_FILE)
        return 0
    entries = read_manifest(folder)
    failed = read_failed(folder)
    by_iteration: dict[int, dict[str, dict]] = {}
    for name, entry in entries.items():
        checkpoint = entry.get("checkpoint")
        iteration = adapter.checkpoint_iteration(checkpoint) if isinstance(checkpoint, str) else None
        if iteration is not None:
            by_iteration.setdefault(iteration, {})[name] = entry
    failed_checkpoint = failed.get("checkpoint") if failed is not None else None
    failed_iteration = adapter.checkpoint_iteration(failed_checkpoint) if isinstance(failed_checkpoint, str) else None

    moved = 0
    for iteration in sorted(by_iteration.keys() | ({failed_iteration} - {None})):
        target = folder / iteration_dir_name(iteration)
        if manifest_unreadable(target):
            log.warning("%s cannot be read; videos of %s stay where they are", target / MANIFEST_FILE, folder)
            continue
        target_entries = read_manifest(target)
        target_failed = read_failed(target)
        # The entries to move: not in the way of a file or an entry the iteration folder has already.
        taking = {}
        for name, entry in by_iteration.get(iteration, {}).items():
            listed = target_entries.get(name)
            if name != Path(name).name or name in ("", ".", "..") or Path(name).suffix.lower() not in VIDEO_SUFFIXES:
                continue  # not a video file name: the renderer never wrote it
            if (folder / name).is_dir():
                continue  # a folder of that name: not a video the renderer wrote
            if listed is not None and listed != entry:
                continue  # a later render of that name; both stay
            if (folder / name).exists() and (target / name).exists():
                continue  # the move never makes two files; one of them was put there by hand
            taking[name] = entry
        take_failed = failed_iteration == iteration
        if not taking and not take_failed:
            continue
        # First the new folder's manifest, then the files, then the old manifest: a crash in
        # between leaves an entry listed twice, never missing.
        write_manifest(target, {**target_entries, **taking},
                       failed=target_failed if target_failed is not None or not take_failed else failed)
        for name in taking:
            if (folder / name).exists():
                os.replace(folder / name, target / name)
                moved += 1
        entries = {name: entry for name, entry in entries.items() if name not in taking}
        failed = None if take_failed else failed
        _rewrite_flat(folder, entries, failed)
    return moved


def _rewrite_flat(folder: Path, entries: dict[str, dict], failed: dict | None) -> None:
    """Write what the flat manifest still lists; remove it when that is nothing."""
    if entries or failed is not None:
        write_manifest(folder, entries, failed=failed)
    else:
        (folder / MANIFEST_FILE).unlink(missing_ok=True)
