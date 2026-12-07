"""`overview.json`: the overview visualizations of one checkpoint of a run, next to its other
visualizations.

An overview is one more video or image of a checkpoint that a lab script of its own makes (see
`tracker.overview`), in addition to those the render records. One file per iteration folder of a
run's visualization folder (see `tracker.visualizations`):
`{"version": 1, "overviews": {"<file>": entry}, "failed": {"<file>": record}}`, `failed` absent
when there is none.

An entry has the keys `checkpoint` (file name), `seed`, `script` (the lab script, relative to the lab
folder) and `overrides`, which are what the file was made from (`SETUP`: another value of one of
them makes the file stale), and `task`, `dropped_overrides`, `task_hook`, `task_hook_sha`,
`lab_commit`, `lab_dirty` and `rendered_at` (ISO). A changed hook or lab alone does not make it
stale.

`failed` has a record for a file only while the last run of its script for the folder's checkpoint
failed: the keys of `FAILED_SETUP` (what was tried), `error`, `attempts` (consecutive failures of
that same setup) and `failed_at` (ISO). A failed run keeps the file and the entry of an earlier one.

A file that is missing, unreadable or malformed counts as "no overview yet".
"""

from __future__ import annotations

import json
from pathlib import Path

from tracker.files import write_json

OVERVIEW_MANIFEST = "overview.json"
VERSION = 1
# What an overview is made from.
SETUP = ("checkpoint", "seed", "script", "overrides")
# What a failed run of an overview script tried; a failure of another setup starts the count of attempts again.
FAILED_SETUP = (*SETUP, "lab_commit")


def _read(folder: Path, key: str) -> dict[str, dict]:
    """The records under `key` by file name; {} when the manifest is missing, unreadable or malformed."""
    try:
        raw = json.loads((folder / OVERVIEW_MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # ValueError covers JSON and UTF-8 decode errors
        return {}
    records = raw.get(key) if isinstance(raw, dict) else None
    if not isinstance(records, dict):
        return {}
    return {name: record for name, record in records.items() if isinstance(record, dict)}


def read_overviews(folder: Path) -> dict[str, dict]:
    """The entries of the iteration folder's overviews by file name."""
    return _read(folder, "overviews")


def read_failed(folder: Path) -> dict[str, dict]:
    """The failure records of the iteration folder's overviews by file name."""
    return _read(folder, "failed")


def write_overviews(folder: Path, overviews: dict[str, dict], failed: dict[str, dict]) -> None:
    """Replace the manifest atomically, creating the folder if needed."""
    content: dict = {"version": VERSION, "overviews": overviews}
    if failed:
        content["failed"] = failed
    write_json(folder / OVERVIEW_MANIFEST, content, indent=2)
