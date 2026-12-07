"""Locks between `tracker` processes on the same state folder, so that code updated on disk cannot
damage a running install.

- `job.lock` (`JOB_LOCK`): held for the length of a sync or index job, by the server's runner (see
  `tracker.scheduler`) and by `tracker sync` and `tracker index` alike, so only one runs at a time.
  The render after a sync does not take it (it has its own lock, see `tracker.render`).
- `server.lock` (`SERVER_LOCK`): held by `tracker serve` for its lifetime, so only one server runs
  per state folder.

They are `fcntl.flock` locks: a lock belongs to the open file and ends when that file is closed or
its process exits, also when the process is killed. Files opened by Python are not inherited by
child processes (`subprocess` closes them too), so a render started by the server does not keep a
lock held after the server ended.
"""

from __future__ import annotations

import fcntl
from pathlib import Path
from time import monotonic, sleep
from typing import IO

from tracker.config import Settings

JOB_LOCK = "job.lock"
SERVER_LOCK = "server.lock"
RETRY_S = 0.05  # between tries of `try_lock` with `wait_s`


def job_lock_path(settings: Settings) -> Path:
    return settings.state_dir / JOB_LOCK


def server_lock_path(settings: Settings) -> Path:
    return settings.state_dir / SERVER_LOCK


def try_lock(path: Path, *, wait_s: float = 0.0) -> IO | None:
    """Take an exclusive lock on `path`, creating the file if needed, trying again every `RETRY_S`
    for up to `wait_s` seconds. The lock holds until the returned file is closed. None when another
    open file still holds it (another process, or another open of the same file in this process).
    A short wait lets through a lock held only for a moment, such as by `is_locked`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = monotonic() + wait_s
    while True:
        lock = _lock_once(path)
        if lock is not None or monotonic() >= deadline:
            return lock
        sleep(RETRY_S)


def _lock_once(path: Path) -> IO | None:
    lock = path.open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return None
    except BaseException:
        lock.close()
        raise
    return lock


def is_locked(path: Path) -> bool:
    """True while some open file holds the lock on `path` (see `try_lock`). It takes a shared lock
    for a moment to find out, so a `try_lock` without a wait at that moment fails."""
    try:
        with path.open("r") as probe:
            try:
                fcntl.flock(probe, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False
    except FileNotFoundError:  # never taken
        return False
