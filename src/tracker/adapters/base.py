"""The run-format adapter interface. Only adapters know the file layout of a run folder. A source
picks its adapter with `adapter = "<name>"`, one of `known_adapters`.

The core fixes where run folders are: `<runs_path>/<experiment>/<run>/`, or one level deeper,
`<runs_path>/<group>/<experiment>/<run>/` (see `tracker.indexer`). An adapter says which of those
folders are runs and how to read them.
"""

from __future__ import annotations

import hashlib
import os
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from tracker.models import LoggedGitDiff, RewardTerm, ScalarSeries

if TYPE_CHECKING:
    from tracker.profiles import Profile


class RunFormatAdapter(ABC):
    """A run format. A subclass sets `name` and implements `is_run_dir`, `load_config` and
    `read_scalars`; every other method has a default that means "this format has none"."""

    name: str  # unique among the known adapters; a source names it with `adapter = "<name>"`
    # The checkpoint files, as a path pattern relative to the run folder; it may name a subfolder
    # ("checkpoints/agent_*.pt"). Each part is matched on its own: `*` does not cross a "/".
    # "" or None: the format has no checkpoints (nothing is rendered or played). With a pattern,
    # `checkpoint_iteration` reads the iteration of each file.
    checkpoint_glob: str | None = None
    # What one step of the scalars is called; the dashboard uses it for the source's runs ("Iteration" column).
    step_name = "iteration"
    # The values of `[defaults]` keys the config file does not set (see `tracker.config`).
    default_diff_ignore_keys: tuple[str, ...] = ()
    default_table_columns: tuple[str, ...] = ()
    default_pinned_curves: tuple[str, ...] = ()

    @abstractmethod
    def is_run_dir(self, path: Path) -> bool:
        """Whether the folder `path` is a run of this format."""

    @abstractmethod
    def load_config(self, run_dir: Path) -> dict[str, Any]:
        """Flattened config with dotted keys; {} if the run has none."""

    @abstractmethod
    def read_scalars(self, run_dir: Path) -> dict[str, ScalarSeries]:
        """The run's logged series by tag."""

    def parse_dir_name(self, dir_name: str) -> tuple[datetime | None, str]:
        """(naive start time, run name); (None, dir_name) if the name has no timestamp."""
        return None, dir_name

    def reward_terms(self, config: dict[str, Any]) -> list[RewardTerm]:
        """The reward terms the run was trained with, read from its config."""
        return []

    def max_iterations(self, config: dict[str, Any]) -> int | None:
        """The iterations training was set to run, read from its config; None when unknown."""
        return None

    def reached_end(self, last_iteration: int | None, max_iterations: int | None) -> bool | None:
        """Whether training got to its last iteration; None when either count is unknown. Iterations
        count from 0, so the last one is `max_iterations - 1`."""
        if last_iteration is None or max_iterations is None:
            return None
        return last_iteration >= max_iterations - 1

    def last_iteration(self, scalars: dict[str, ScalarSeries]) -> int | None:
        """The highest training iteration in `scalars`: the highest step of any series."""
        return max((int(s.steps.max()) for s in scalars.values() if len(s.steps)), default=None)

    def checkpoint_iteration(self, file_name: str) -> int | None:
        """The iteration of the checkpoint file named `file_name`; None when it is no checkpoint."""
        return None

    def fingerprint(self, run_dir: Path) -> str:
        """Changes when the files the run is read from change: here, any file of the run folder."""
        parts = []
        for path in _files(run_dir):
            st = path.stat()
            parts.append(f"{path.relative_to(run_dir).as_posix()}:{st.st_size}:{st.st_mtime_ns}")
        return hashlib.sha1("\n".join(parts).encode()).hexdigest()

    def events_mtime(self, run_dir: Path) -> float | None:
        """When training last wrote to the run (unix seconds): here, the newest file of the run
        folder; None without files."""
        return max((path.stat().st_mtime for path in _files(run_dir)), default=None)

    def saved_env_config(self, run_dir: Path) -> Path | None:
        """The file holding the env config the run was trained with (it may be missing); None when the
        format saves none. The play script checks its setup against it."""
        return None

    def logged_git_diffs(self, run_dir: Path) -> list[LoggedGitDiff]:
        """The git diffs the training library wrote into the run folder; [] when it wrote none.
        Read only for runs without a code snapshot (see `tracker.code_state`)."""
        return []


def _files(run_dir: Path) -> list[Path]:
    """The files in `run_dir` and its subfolders, sorted; links to folders are not followed."""
    found = []
    for folder, _, names in os.walk(run_dir):
        found += [path for path in (Path(folder) / name for name in names) if path.is_file()]
    return sorted(found)


def _adapters() -> dict[str, RunFormatAdapter]:
    """The core adapters by name. Register new adapters here."""
    from tracker.adapters.rslrl import RslRlAdapter

    return {RslRlAdapter.name: RslRlAdapter()}


def get_adapter(name: str) -> RunFormatAdapter:
    """The core adapter registered under `name`. Raises KeyError if unknown."""
    return _adapters()[name]


def known_adapters(profile: Profile) -> dict[str, RunFormatAdapter]:
    """The adapters a source may name while `profile` is active: the core ones and the profile's own
    (which win when both have a name)."""
    return {**_adapters(), **profile.adapters()}


def _kept_iterations(iterations: set[int], every: int) -> set[int]:
    """The rule for which checkpoints of a run count: the latest, plus those at positive multiples
    of `every` (0: the latest only)."""
    if not iterations:
        return set()
    kept = {max(iterations)}
    if every > 0:
        kept |= {i for i in iterations if i > 0 and i % every == 0}
    return kept


def checkpoint_run(path: PurePosixPath, adapter: RunFormatAdapter) -> PurePosixPath | None:
    """The run folder of the checkpoint file `path`: `path` without as many trailing parts as the
    adapter's `checkpoint_glob` has. None when `path` does not match that pattern, its name has no
    iteration, or the format has no checkpoints."""
    pattern = adapter.checkpoint_glob
    if not pattern or adapter.checkpoint_iteration(path.name) is None or not path.match(pattern):
        return None
    return PurePosixPath(*path.parts[:-len(PurePosixPath(pattern).parts)])


def checkpoint_files(run_dir: Path, adapter: RunFormatAdapter) -> dict[Path, int]:
    """Every checkpoint file of `run_dir`, with its iteration; {} when the format has no checkpoints."""
    if not adapter.checkpoint_glob:
        return {}
    found = {}
    for path in run_dir.glob(adapter.checkpoint_glob):
        iteration = adapter.checkpoint_iteration(path.name)
        if iteration is not None and path.is_file():
            found[path] = iteration
    return found


def pick_checkpoints(rel_paths: list[str], adapter: RunFormatAdapter, every: int) -> list[str]:
    """The checkpoints that count of each run folder in `rel_paths` (see `kept_checkpoints`), sorted
    by run folder and iteration. Lines that are not checkpoints are ignored."""
    by_run: dict[PurePosixPath, dict[str, int]] = {}
    for rel in rel_paths:
        path = PurePosixPath(rel)
        run = checkpoint_run(path, adapter)
        if run is not None:
            by_run.setdefault(run, {})[rel] = adapter.checkpoint_iteration(path.name)
    picked = []
    for run in sorted(by_run):
        found = by_run[run]
        kept = _kept_iterations(set(found.values()), every)
        picked += sorted((rel for rel, iteration in found.items() if iteration in kept),
                         key=lambda rel: (found[rel], rel))
    return picked


def kept_checkpoints(run_dir: Path, adapter: RunFormatAdapter, every: int) -> list[Path]:
    """The checkpoint files of `run_dir` that count: the latest, plus those whose iteration is a
    positive multiple of `every` (0: the latest only). Sorted by iteration, the latest last."""
    found = checkpoint_files(run_dir, adapter)
    kept = _kept_iterations(set(found.values()), every)
    return sorted((path for path, iteration in found.items() if iteration in kept),
                  key=lambda path: (found[path], path.name))


def flatten(d: dict, prefix: str) -> dict[str, Any]:
    """Nested dicts become dotted keys under `prefix`; lists, tuples and empty dicts stay values."""
    out: dict[str, Any] = {}
    for key, value in d.items():
        full = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict) and value:
            out.update(flatten(value, full))
        else:
            out[full] = value
    return out
