"""The Cluster page's data: the user's jobs and the cluster's state, asked live from the host of
each ssh source whose job launcher can tell (`Launcher.cluster_query`).

Nothing runs until a page asks. The queue is fetched at most once per `QUEUE_MAX_AGE_S` and the
share (slow, rarely changing) once per `SHARE_MAX_AGE_S`, per source; a failed attempt is kept for
`FAILED_MAX_AGE_S`, so a dropped connection does not make every poll wait for ssh again. Ages count
from when an attempt ended. One fetch per source and kind runs at a time: other callers wait for it
and get its answer. After a failure the answer keeps the last good data with its time, plus the
error. A `fresh` request (the page's Refresh button) refetches an answer older than `FRESH_MIN_AGE_S`.

ssh shares one connection between calls, also with the sync (see `tracker.remote`), so polling
does not pay for a login each time.
"""

from __future__ import annotations

import logging
import shlex
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Generic, TypeVar

from tracker.config import Settings, SourceCfg
from tracker.launchers import ClusterQuery, ClusterStatus, source_launcher
from tracker.remote import CommandFailed, error_text, run_command, ssh_base

QUEUE_MAX_AGE_S = 30
SHARE_MAX_AGE_S = 24 * 3600
FAILED_MAX_AGE_S = 30
FRESH_MIN_AGE_S = 5
FETCH_TIMEOUT_S = 60

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Fetched:
    source: str
    fetched_at: float | None  # unix seconds of the data (the last good answer); None if never
    error: str | None  # the last attempt failed; None when it worked


@dataclass(frozen=True)
class QueueAnswer(Fetched):
    status: ClusterStatus | None


@dataclass(frozen=True)
class ShareAnswer(Fetched):
    text: str | None


def _query(src: SourceCfg) -> ClusterQuery | None:
    """What the source's launcher asks the host for the Cluster page; None without a launcher, or
    when its `cluster_query` is left out, None, or returns None."""
    cluster_query = getattr(source_launcher(src), "cluster_query", None)
    return cluster_query() if callable(cluster_query) else None


def cluster_sources(settings: Settings) -> list[SourceCfg]:
    """The ssh sources whose launcher can report the queue, in config order."""
    return [src for src in settings.sources if src.kind == "ssh" and src.host and _query(src) is not None]


def ssh_command(settings: Settings, src: SourceCfg, command: tuple[str, ...]) -> list[str]:
    """`command` run on the source's host over a shared ssh connection."""
    return ssh_base(settings) + [src.host, shlex.join(command)]


def _run_command(cmd: list[str]) -> str:
    return run_command(cmd, timeout_s=FETCH_TIMEOUT_S).stdout


A = TypeVar("A", bound=Fetched)


class _Slot(Generic[A]):
    """The answer of one source and kind, with the lock that lets one fetch run at a time."""

    def __init__(self, empty: A) -> None:
        self.lock = threading.Lock()
        self.answer = empty
        self.attempted_at: float | None = None  # when the last attempt ended
        self.failed = False


class ClusterCache:
    """`run` takes the full command (see `ssh_command`) and returns its stdout, raising when it
    fails; `clock` gives unix seconds (both for tests)."""

    def __init__(self, settings: Settings, run: Callable[[list[str]], str] | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self._settings = settings
        self._run = run or _run_command
        self._clock = clock
        self._slots: dict[tuple[str, str], _Slot] = {}
        self._slots_lock = threading.Lock()

    def _slot(self, key: tuple[str, str], empty: Fetched) -> _Slot:
        with self._slots_lock:
            return self._slots.setdefault(key, _Slot(empty))

    def _get(self, src: SourceCfg, kind: str, empty: A, max_age_s: float, fresh: bool,
             fetch: Callable[[float], A]) -> A:
        """The slot's answer, fetched first (`fetch(now)`) when its last attempt is too old: older
        than `max_age_s` (`FAILED_MAX_AGE_S` after a failure; `FRESH_MIN_AGE_S` when `fresh`)."""
        slot = self._slot((src.name, kind), empty)
        with slot.lock:
            now = self._clock()
            max_age = FAILED_MAX_AGE_S if slot.failed else max_age_s
            if fresh:
                max_age = min(max_age, FRESH_MIN_AGE_S)
            if slot.attempted_at is not None and now - slot.attempted_at < max_age:
                return slot.answer
            try:
                slot.answer, slot.failed = fetch(now), False
            except Exception as e:  # any failure (also a parser bug) is shown on the page
                error = error_text(e)
                log.warning("cluster %s of %s failed: %s", kind, src.name, error,
                            exc_info=not isinstance(e, CommandFailed))
                slot.answer, slot.failed = replace(slot.answer, error=error), True
            # From the end: callers that waited for a slow attempt take its answer.
            slot.attempted_at = self._clock()
            return slot.answer

    def queue(self, src: SourceCfg, *, fresh: bool = False) -> QueueAnswer:
        query = _query(src)

        def fetch(now: float) -> QueueAnswer:
            if query is None:
                raise ValueError(f"source {src.name!r} has no cluster query")
            status = query.parse(self._run(ssh_command(self._settings, src, query.command)))
            return QueueAnswer(source=src.name, fetched_at=now, error=None, status=status)

        empty = QueueAnswer(source=src.name, fetched_at=None, error=None, status=None)
        return self._get(src, "queue", empty, QUEUE_MAX_AGE_S, fresh, fetch)

    def share(self, src: SourceCfg) -> ShareAnswer:
        query = _query(src)

        def fetch(now: float) -> ShareAnswer:
            if query is None or query.share_command is None:
                return ShareAnswer(source=src.name, fetched_at=None, error=None, text=None)
            text = self._run(ssh_command(self._settings, src, query.share_command)).strip()
            return ShareAnswer(source=src.name, fetched_at=now, error=None, text=text)

        empty = ShareAnswer(source=src.name, fetched_at=None, error=None, text=None)
        return self._get(src, "share", empty, SHARE_MAX_AGE_S, False, fetch)
