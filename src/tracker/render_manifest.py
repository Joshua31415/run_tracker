"""`render.json`: which visualizations (videos and images) of a run were rendered, from which
checkpoint and with which settings.

One file per iteration folder of a run's visualization folder (see `tracker.visualizations`; before
those folders existed, one in the run's visualization folder itself):
`{"version": 1, "videos": {"<file>": entry}, "failed": {...}}`. `videos` holds the entry of every
rendered file, images included (see `ENTRIES_KEY`). An entry
has the keys `checkpoint` (file name), `episodes`, `seed`, `same_start` (absent in older entries:
false), `task`, `overrides`, `dropped_overrides`, `task_hook` (module name of the task's hook, null
without one) and `task_hook_sha` (sha256 hex of the hook file, null without one; both absent in
older entries), `lab_commit`, `lab_dirty`, `rendered_at` (ISO), for a video also `episodes_recorded`,
`frames` and `diverged` (null, or `{"step": int, "episode": int}` when the video was cut short by a
non-finite policy action; an image's entry has none of the three), `termination_differences` (absent in older entries; null, or
`{"only_in_playback": [names], "only_in_run": [names]}` when the playback ended episodes through
other termination terms than training did) and `sections_not_compared` (present only when the
config check left out sections the env does not have, a direct-workflow env's `commands`, `actions`
and `observations`; absent: every section was compared). An entry with `frames` 0 and `diverged`
set has no file: that variant diverged before its first frame. A changed hook alone does not make a
visualization stale, and neither do the last two keys.

`failed` is present only while the last recorded render of the folder's checkpoint failed (see
`tracker.render` for which failures are recorded): `checkpoint`, `episodes`, `seed`, `same_start`,
`lab_commit`, `task_hook`, `task_hook_sha` (what was tried; the last two absent in older records),
`error`, `attempts` (consecutive failures of that same setup) and `failed_at` (ISO).

A missing manifest counts as "nothing rendered yet". One that cannot be read refuses the render
into its folder (`manifest_unreadable`): nobody can tell which of its files were rendered.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path

from tracker.files import write_json

MANIFEST_FILE = "render.json"
VERSION = 1
# The key of the entries of all rendered files, images included. It has the name it had when only
# videos were rendered, so that the manifests written then are read as they are.
ENTRIES_KEY = "videos"


# What a failed render tried; a failure of another setup starts the count of attempts again.
# `overrides` (a list) is absent from older records, which count as another setup: a failure then
# is tried again, since the overrides may have changed (see `tracker.key_changes`).
FAILED_SETUP = ("checkpoint", "episodes", "seed", "same_start", "lab_commit", "task_hook", "task_hook_sha",
                "overrides")
HOOK_SETUP = ("task_hook", "task_hook_sha")  # absent from older records, which count as the same hook


def _read(folder: Path) -> dict | None:
    """The manifest's content; {} when there is none; None when it exists but is unreadable or malformed."""
    try:
        raw = json.loads((folder / MANIFEST_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):  # ValueError covers JSON and UTF-8 decode errors
        return None
    return raw if isinstance(raw, dict) and isinstance(raw.get(ENTRIES_KEY), dict) else None


def manifest_unreadable(folder: Path) -> bool:
    """Whether the folder has a manifest that cannot be read: then nobody can tell which of its
    files were rendered."""
    return _read(folder) is None


def read_manifest(folder: Path) -> dict[str, dict]:
    """The entries by file name; {} when the file is missing, unreadable or malformed."""
    entries = (_read(folder) or {}).get(ENTRIES_KEY, {})
    return {name: entry for name, entry in entries.items() if isinstance(entry, dict)}


def read_failed(folder: Path) -> dict | None:
    """The record of the run's last render if it failed; None after a success or when unreadable."""
    failed = (_read(folder) or {}).get("failed")
    return failed if isinstance(failed, dict) else None


def write_manifest(folder: Path, entries: dict[str, dict], failed: dict | None = None) -> None:
    """Replace the manifest atomically, creating the folder if needed. Without `failed`, a failure
    recorded before is gone."""
    content: dict = {"version": VERSION, ENTRIES_KEY: entries}
    if failed is not None:
        content["failed"] = failed
    write_json(folder / MANIFEST_FILE, content, indent=2)


def is_current(entry: dict | None, *, checkpoint: str, episodes: int, seed: int, same_start: bool = False) -> bool:
    """Whether `entry` describes a visualization of this checkpoint rendered with these settings.
    A video that diverged is current too: the same seed would give the same result."""
    return (entry is not None and entry.get("checkpoint") == checkpoint
            and entry.get("episodes") == episodes and entry.get("seed") == seed
            and bool(entry.get("same_start", False)) == same_start)


def has_no_video(entry: dict) -> bool:
    """Whether the entry is of a mode that diverged before its first frame, so it has no file."""
    return entry.get("frames") == 0 and entry.get("diverged") is not None


def failed_attempts(failed: dict | None) -> int:
    """How often the setup recorded in `failed` has failed in a row; 0 without a readable count."""
    attempts = failed.get("attempts") if failed is not None else None
    return attempts if isinstance(attempts, int) and not isinstance(attempts, bool) else 0


def same_setup(failed: dict | None, setup: dict, keys: tuple[str, ...], optional: tuple[str, ...] = ()) -> bool:
    """Whether the failure record `failed` (of a render or an evaluation) is of `setup`: it has the
    same value under each of `keys`. A key of `optional` that `failed` does not have counts as the
    same (records written before that key existed)."""
    return failed is not None and all(failed.get(key) == setup[key] for key in keys
                                      if key in failed or key not in optional)


def next_failure(previous: dict | None, setup: dict, keys: tuple[str, ...], *, error: str, failed_at: str,
                 optional: tuple[str, ...] = (),
                 attempts: Callable[[dict | None], int] = failed_attempts) -> dict:
    """The failure record after a failed render or evaluation of `setup`: `setup`'s `keys` in that
    order, `error`, `attempts` and `failed_at`. The count goes on from `previous`, the record before,
    when that is of the same setup (`same_setup` with `optional`); `attempts` reads its count."""
    before = attempts(previous) if same_setup(previous, setup, keys, optional) else 0
    return {**{key: setup[key] for key in keys}, "error": error, "attempts": before + 1, "failed_at": failed_at}


def same_failure(failed: dict | None, *, checkpoint: str, episodes: int, seed: int, same_start: bool,
                 lab_commit: str | None, task_hook: str | None, task_hook_sha: str | None,
                 overrides: Sequence[str]) -> bool:
    """Whether `failed` records a render of this checkpoint with these settings, lab commit, task
    hook and play overrides. A record written before the task hook keys existed counts as the same
    hook."""
    setup = {"checkpoint": checkpoint, "episodes": episodes, "seed": seed, "same_start": same_start,
             "lab_commit": lab_commit, "task_hook": task_hook, "task_hook_sha": task_hook_sha,
             "overrides": list(overrides)}
    return same_setup(failed, setup, FAILED_SETUP, HOOK_SETUP)


def failure_record(previous: dict | None, *, checkpoint: str, episodes: int, seed: int, same_start: bool,
                   lab_commit: str | None, task_hook: str | None, task_hook_sha: str | None,
                   overrides: Sequence[str], error: str, failed_at: str) -> dict:
    """The `failed` record after a failed render; `previous` is the record before it, if any."""
    setup = {"checkpoint": checkpoint, "episodes": episodes, "seed": seed, "same_start": same_start,
             "lab_commit": lab_commit, "task_hook": task_hook, "task_hook_sha": task_hook_sha,
             "overrides": list(overrides)}
    return next_failure(previous, setup, FAILED_SETUP, error=error, failed_at=failed_at, optional=HOOK_SETUP)
