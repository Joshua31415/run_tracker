"""How far the running render is, shared between processes through a small file.

The render (`tracker render`, started by the server after a sync or by hand) writes
`<state_dir>/render_progress.json` as it goes; the server reads it for the dashboard. The
evaluations that follow the renders (see `tracker.evaluate`) continue the same file: it is
finished once both are. A render with nothing to render and no failure leaves the file as it is,
and so do evaluations with nothing to evaluate, so it keeps the last render that did something. Whether a render runs at all is told by the render lock, not by the file: a killed
render leaves its file behind.
"""

from __future__ import annotations

import fcntl
import json
import threading
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from tracker.config import Settings
from tracker.files import write_json

PROGRESS_FILE = "render_progress.json"
LOCK_FILE = "render.lock"  # held by `tracker.render.render_all` for as long as it runs


@dataclass(frozen=True)
class RenderProgress:
    started_at: float  # unix seconds
    total: int  # jobs to render: one per run and checkpoint (see `tracker.render.RenderJob`)
    done: int = 0  # jobs rendered or failed
    failed: int = 0
    visualizations_total: int = 0
    visualizations_done: int = 0
    current: tuple[str, ...] = ()  # run IDs being rendered now, each once
    finished_at: float | None = None
    evaluations_total: int = 0  # checkpoints to evaluate after the renders
    evaluations_done: int = 0  # checkpoints evaluated or failed
    evaluations_failed: int = 0
    evaluating: tuple[str, ...] = ()  # run IDs being evaluated now


def progress_path(settings: Settings) -> Path:
    return settings.state_dir / PROGRESS_FILE


def read_progress(settings: Settings) -> RenderProgress | None:
    """The last render's progress; None when there is none or the file cannot be read."""
    try:
        raw = json.loads(progress_path(settings).read_text(encoding="utf-8"))
        return RenderProgress(**{**raw, "current": tuple(raw["current"]),
                                 "evaluating": tuple(raw.get("evaluating", ()))})
    except (OSError, ValueError, KeyError, TypeError):
        return None


def is_render_running(settings: Settings) -> bool:
    """True while a render holds the render lock."""
    try:
        with (settings.state_dir / LOCK_FILE).open("r") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False
    except OSError:  # no lock file: no render ever ran
        return False


@dataclass
class ProgressWriter:
    """Keeps the progress file up to date for one render, or for the evaluations that follow one.
    Safe to use from several threads."""

    settings: Settings
    progress: RenderProgress
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _rendering: list[str] = field(default_factory=list)  # a run ID per running job; two jobs of a run: twice

    def __post_init__(self) -> None:
        self._write()

    def start(self, run_id: str) -> None:
        with self._lock:
            self._rendering.append(run_id)
            self.progress = replace(self.progress, current=tuple(dict.fromkeys(self._rendering)))
            self._write()

    def end(self, run_id: str, *, ok: bool, visualizations: int) -> None:
        with self._lock:
            if run_id in self._rendering:
                self._rendering.remove(run_id)
            p = self.progress
            self.progress = replace(p, done=p.done + 1, failed=p.failed + (not ok),
                                    visualizations_done=p.visualizations_done + visualizations,
                                    current=tuple(dict.fromkeys(self._rendering)))
            self._write()

    def start_evaluation(self, run_id: str) -> None:
        with self._lock:
            self.progress = replace(self.progress, evaluating=(run_id,))
            self._write()

    def end_evaluation(self, *, ok: bool) -> None:
        with self._lock:
            p = self.progress
            self.progress = replace(p, evaluations_done=p.evaluations_done + 1,
                                    evaluations_failed=p.evaluations_failed + (not ok), evaluating=())
            self._write()

    def finish(self) -> None:
        with self._lock:
            self._rendering.clear()
            self.progress = replace(self.progress, current=(), evaluating=(), finished_at=time.time())
            self._write()

    def _write(self) -> None:
        """Never raises: the render must not fail because its progress could not be written."""
        try:
            write_json(progress_path(self.settings), asdict(self.progress))
        except OSError:
            pass
