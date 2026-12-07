"""`eval.json`: the evaluation of one checkpoint of a run, next to that checkpoint's visualizations.

One file per iteration folder of a run's visualization folder (see `tracker.visualizations`):
`{"version": 1, "evaluation": entry, "failed": record}`, either key absent when there is none.

The entry has the keys `checkpoint` (file name), `task`, `overrides`, `dropped_overrides`,
`task_hook` and `task_hook_sha` (the hook that named the evaluation script), `script`, `lab_commit`,
`lab_dirty`, `evaluated_at` (ISO), `scalars` (`{name: number}`: what the hook picked for the index)
and `report` (the script's whole report). A changed hook or lab alone does not make it stale.

`failed` is present only while the last evaluation of the folder's checkpoint failed: `checkpoint`,
`lab_commit`, `task_hook_sha` (what was tried), `error`, `attempts` (consecutive failures of that
same setup) and `failed_at` (ISO). A failed evaluation keeps the entry of an earlier one.

The index reads the scalars of every evaluated checkpoint of a run as curves named `Eval/<name>`,
with the checkpoint's iteration as the step (see `run_scalars`).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np

from tracker.config import Settings
from tracker.files import write_json
from tracker.models import ScalarSeries
from tracker.render_manifest import next_failure, same_setup
from tracker.visualizations import folder_iteration, visualization_dir

EVAL_FILE = "eval.json"
VERSION = 1
SCALAR_PREFIX = "Eval/"
# What a failed evaluation tried; a failure of another setup starts the count of attempts again.
FAILED_SETUP = ("checkpoint", "lab_commit", "task_hook_sha", "overrides")  # older records lack `overrides`


def _read(folder: Path) -> dict:
    """The file's content; {} when it is missing, unreadable or malformed."""
    try:
        raw = json.loads((folder / EVAL_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # ValueError covers JSON and UTF-8 decode errors
        return {}
    return raw if isinstance(raw, dict) else {}


def read_evaluation(folder: Path) -> dict | None:
    """The evaluation entry of the iteration folder; None when there is none or it cannot be read."""
    entry = _read(folder).get("evaluation")
    return entry if isinstance(entry, dict) and isinstance(entry.get("scalars"), dict) else None


def read_failed(folder: Path) -> dict | None:
    """The record of the folder's last evaluation if it failed; None after a success or when unreadable."""
    failed = _read(folder).get("failed")
    return failed if isinstance(failed, dict) else None


def write_evaluation(folder: Path, evaluation: dict | None, failed: dict | None = None) -> None:
    """Replace the file atomically, creating the folder if needed."""
    content: dict = {"version": VERSION}
    if evaluation is not None:
        content["evaluation"] = evaluation
    if failed is not None:
        content["failed"] = failed
    write_json(folder / EVAL_FILE, content, indent=2)


def same_failure(failed: dict | None, **setup: str | list[str] | None) -> bool:
    """Whether `failed` records a failure of this setup (the keys of `FAILED_SETUP`)."""
    return same_setup(failed, setup, FAILED_SETUP)


def _attempts(failed: dict | None) -> int:
    """The count of `failed`. Unlike `failed_attempts`, which the planner reads it with, a count of
    `true` reads as 1, as it always has here."""
    attempts = failed.get("attempts") if failed is not None else None
    return attempts if isinstance(attempts, int) else 0


def failure_record(previous: dict | None, *, error: str, failed_at: str, **setup: str | list[str] | None) -> dict:
    """The record of a failure of `setup`; it counts on from `previous` when that was the same setup."""
    return next_failure(previous, setup, FAILED_SETUP, error=error, failed_at=failed_at, attempts=_attempts)


def _evaluated_folders(settings: Settings, run_id: str) -> list[tuple[int, Path]]:
    """(iteration, folder) of the run's iteration folders with an evaluation file, by iteration."""
    folder = visualization_dir(settings, run_id)
    if not folder.is_dir():
        return []
    return sorted((iteration, sub) for sub in folder.iterdir()
                  if (iteration := folder_iteration(sub.name)) is not None and (sub / EVAL_FILE).is_file())


def fingerprint(settings: Settings, run_id: str) -> str:
    """Changes whenever an evaluation of the run is written; "" for a run without one."""
    return ",".join(f"{iteration}:{(folder / EVAL_FILE).stat().st_mtime_ns}"
                    for iteration, folder in _evaluated_folders(settings, run_id))


def run_scalars(settings: Settings, run_id: str) -> dict[str, ScalarSeries]:
    """The scalars of the run's evaluated checkpoints as curves `Eval/<name>`: one point per
    checkpoint, at its iteration and the time it was evaluated."""
    points: dict[str, list[tuple[int, float, float]]] = {}
    for iteration, folder in _evaluated_folders(settings, run_id):
        entry = read_evaluation(folder)
        if entry is None:
            continue
        try:
            evaluated_at = datetime.fromisoformat(str(entry.get("evaluated_at"))).timestamp()
        except ValueError:
            evaluated_at = (folder / EVAL_FILE).stat().st_mtime
        for name, value in entry["scalars"].items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                points.setdefault(f"{SCALAR_PREFIX}{name}", []).append((iteration, evaluated_at, float(value)))
    return {tag: ScalarSeries(steps=np.array([p[0] for p in series], dtype=np.int64),
                              wall_times=np.array([p[1] for p in series], dtype=np.float64),
                              values=np.array([p[2] for p in series], dtype=np.float64))
            for tag, series in points.items()}
