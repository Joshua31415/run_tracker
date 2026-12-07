"""Opening a run's folder, or one of its visualization folders, in the file manager of the desktop the
server runs on ("Open folder" in the dashboard), and showing one visualization selected in its folder
("Show in folder"). The folder is worked out from the run ID, never taken from the request, and
only an existing folder or file is opened. Like "Run policy" the window shows
on the desktop's display, also when the dashboard is viewed from another machine. How it is opened
on which system is `tracker.desktop`."""

from __future__ import annotations

from pathlib import Path

from tracker import desktop
from tracker.config import Settings
from tracker.models import RunRecord
from tracker.visualizations import iteration_dir, visualization_dir


def run_folder(settings: Settings, record: RunRecord) -> Path:
    """The run's folder on this machine: its copy in the mirror (ssh sources) or its folder in the
    training logs (local sources)."""
    return settings.run_dir(settings.source(record.source), record.experiment, record.dir_name)


def visualizations_folder(settings: Settings, run_id: str, iteration: int | None) -> Path:
    """The folder of the run's rendered visualizations of `iteration`, or with None of its own files."""
    return visualization_dir(settings, run_id) if iteration is None else iteration_dir(settings, run_id, iteration)


def open_in_file_manager(path: Path) -> None:
    """Open `path` in the desktop's file manager. FileNotFoundError when it is no folder,
    `desktop.NoDisplay` without a desktop, `desktop.OpenFailed` when no opener works."""
    if not path.is_dir():
        raise FileNotFoundError(f"no such folder: {path}")
    desktop.open_folder(path)


def show_in_file_manager(path: Path) -> None:
    """Open the folder of the file `path` in the desktop's file manager with the file selected
    (see `desktop.show_file`). FileNotFoundError when it is no file, `desktop.NoDisplay` without a
    desktop, `desktop.OpenFailed` when nothing works."""
    if not path.is_file():
        raise FileNotFoundError(f"no such file: {path}")
    desktop.show_file(path)
