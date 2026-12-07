"""The job launcher interface. Only launchers know how a source's jobs were submitted: the names
and contents of the jobs' logs and job scripts, and how to ask the scheduler how a job ended and
whether one runs now.

A source picks its launcher with `scheduler = "<name>"`; a source without one has none (no job
logs, job states or job scripts). The names it may use are those of `known_launchers`. The keys of
a `[[sources]]` block that the core does not read are the launcher's own (`Launcher.option_keys`,
e.g. the folder of its logs); it checks them (`Launcher.check_options`) and finds them in the
source's `launcher_options`.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from tracker.models import RunJob

if TYPE_CHECKING:
    from tracker.config import Settings, SourceCfg
    from tracker.profiles import Profile


@dataclass(frozen=True)
class Mirror:
    """A sync step: copy a folder of the source into the mirror with rsync. Files gone from the
    source stay in the mirror."""

    name: str  # names the step in the sync's `last_warning`
    remote_path: str
    dest: Path
    include: str | None = None  # copy only the files directly in the folder whose names match this glob
    # Copy only the folders `<remote_path>/<any folder>/<subfolder>/`, each to
    # `<dest>/<any folder>/<subfolder>/` (with `include` applied to their files).
    subfolder: str | None = None


@dataclass(frozen=True)
class Query:
    """A sync step: run a read-only command on the source's host and hand its output to `save`."""

    name: str  # names the step in the sync's `last_warning`
    command: tuple[str, ...]
    save: Callable[[str], None]


@dataclass(frozen=True)
class RunningCheck:
    """A read-only command run on the source's host whose output tells whether a job of the user
    runs there now. Asked between syncs (see `tracker.scheduler`); its output is not saved."""

    command: tuple[str, ...]
    any_running: Callable[[str], bool]  # the command's output -> whether a job runs


@dataclass(frozen=True)
class QueueJob:
    """One of the user's jobs in the scheduler's queue (the Cluster page)."""

    job_id: str  # "22045218_[0-24]" for a pending job array
    name: str
    state: str  # PENDING, RUNNING, ...
    time_used: str  # as the scheduler prints it, e.g. "3:12:05"
    time_limit: str  # e.g. "1-00:00:00"
    partition: str
    cpus: int | None
    memory: str | None  # e.g. "32G"
    gpus: str | None  # "1× nvidia_geforce_rtx_4090"; "1× gpu" without a model; None without GPUs
    reason: str | None  # why it waits (or ended); None when the scheduler gives none
    start: str | None  # ISO time; estimated for a pending job; None when unknown
    submitted: str | None


@dataclass(frozen=True)
class GpuModel:
    """The GPUs of one model on the cluster's nodes that take jobs."""

    model: str
    free: int
    total: int


@dataclass(frozen=True)
class Fairshare:
    account: str
    fairshare: float


@dataclass(frozen=True)
class ClusterStatus:
    jobs: list[QueueJob]
    gpus: list[GpuModel]
    fairshare: list[Fairshare]
    warnings: list[str]  # "<part>: <error>" for each part that failed or gave no output


@dataclass(frozen=True)
class ClusterQuery:
    """Read-only commands run on the source's host for the Cluster page."""

    command: tuple[str, ...]  # its output goes to `parse`
    parse: Callable[[str], ClusterStatus]
    share_command: tuple[str, ...] | None  # slow and rarely changing; its output is shown as text


class SourceJobs(Protocol):
    """The job files of one source as the mirror holds them. `run_names` are the run names of the
    source (see `tracker.indexer.source_run_names`): of two run names a job name ends in, the
    longer one owns the job."""

    def find_job(self, run_name: str, run_start: datetime | None, *, window_min: int,
                 run_names: Collection[str]) -> RunJob | None:
        """The job that ran the run named `run_name` whose folder was created at `run_start`: one
        that started at most `window_min` minutes before. None for an unnamed run or no start."""
        ...

    def train_commands(self, job_id: str | None, run_name: str, run_start: datetime | None, *,
                       run_names: Collection[str]) -> list[str]:
        """The training command lines of the run (`job_id` is the job found by `find_job`), the
        most trusted first; [] when none is known."""
        ...

    def sweep(self, job_id: str | None, run_name: str, run_start: datetime | None, *,
              run_names: Collection[str]) -> str | None:
        """The sweep the run was submitted in (`job_id` is the job found by `find_job`); None when
        the run has none or the launcher knows no sweeps."""
        ...

    def sweep_description(self, job_id: str | None, run_name: str, run_start: datetime | None, *,
                          run_names: Collection[str]) -> str | None:
        """What the run's sweep tests, as given when the sweep was submitted; None when the run
        has none or the launcher knows none."""
        ...

    def log_tail(self, job_id: str, lines: int) -> str | None:
        """The last `lines` lines of the job's log; None when the job has no log (any more)."""
        ...


class Launcher(Protocol):
    """A job launcher. It needs `name`, `sync_steps`, `read_jobs` and `running_check` (the config
    refuses a lab's launcher without them). `option_keys` and `check_options` may be left out: then
    the launcher reads no keys of a source's `[[sources]]` block. `cluster_query` may be left out:
    then its sources have no Cluster page (`tracker.cluster`). `label`, `job_logs` and
    `sweeps_from_jobs` only change what the dashboard shows and says (`GET /api/server/info`); they
    may be left out too, so the server reads them with `launcher_label`, `shows_job_logs` and
    `reads_sweeps`."""

    name: str
    # The keys of a `[[sources]]` block this launcher reads; the config refuses them for a source
    # with another scheduler or none.
    option_keys: tuple[str, ...] = ()
    label: str | None = None  # how the dashboard names the job system ("Slurm log"); None or left out: `name`
    job_logs: bool = True  # `SourceJobs.log_tail` can find a job's log (the run page's job log panel)
    sweeps_from_jobs: bool = False  # `SourceJobs.sweep` reads the sweep a run was submitted in from its job

    def check_options(self, source_name: str, kind: str, options: Mapping[str, object]) -> Mapping[str, object] | None:
        """Check the launcher's keys of the source `source_name` of `kind` ("ssh" | "local") when the
        config loads: `options` holds those of `option_keys` the block gives. Raise ValueError with
        a one-line message that starts with `source '<name>': ` and names the key; return the
        options to keep (e.g. with values made uniform), or None to keep them as given."""
        return None

    def sync_steps(self, settings: Settings, src: SourceCfg) -> tuple[Mirror | Query, ...]:
        """What the sync of an ssh source fetches after the runs, in this order."""
        ...

    def read_jobs(self, settings: Settings, src: SourceCfg) -> SourceJobs:
        """The source's job files in the mirror. Files are read when first needed."""
        ...

    def running_check(self) -> RunningCheck:
        """How to ask the host whether a job runs now."""
        ...

    def cluster_query(self) -> ClusterQuery | None:
        """How to ask the host for the queue and the cluster's state; None, or left out, when the
        launcher cannot tell (then the source has no Cluster page)."""
        ...


def launcher_label(launcher: Launcher) -> str:
    """How the dashboard names the launcher's job system: its `label`, else its `name`."""
    return getattr(launcher, "label", None) or launcher.name


def shows_job_logs(launcher: Launcher) -> bool:
    """Whether the launcher can show a run's job log: its `job_logs`, true when left out."""
    return bool(getattr(launcher, "job_logs", True))


def reads_sweeps(launcher: Launcher) -> bool:
    """Whether the launcher reads sweeps from job files: its `sweeps_from_jobs`, false when left out."""
    return bool(getattr(launcher, "sweeps_from_jobs", False))


def _launchers() -> dict[str, Launcher]:
    """The built-in launchers by name: the core ones (none yet; register them here) and those of every
    built-in lab profile (`Profile.launchers`), whichever profile is active."""
    from tracker.profiles import get_profile, profile_names

    launchers: dict[str, Launcher] = {}
    for name in profile_names():
        launchers.update(get_profile(name).launchers())
    return launchers


def get_launcher(name: str) -> Launcher:
    """The built-in launcher registered under `name`. Raises KeyError if unknown."""
    return _launchers()[name]


def known_launchers(profile: Profile) -> dict[str, Launcher]:
    """The launchers a source may name while `profile` is active: the built-in ones and the profile's
    own (which win when both have a name)."""
    return {**_launchers(), **profile.launchers()}


def source_launcher(src: SourceCfg) -> Launcher | None:
    """The launcher named by the source's `scheduler`, as the config resolved it; None when it has none."""
    return src.launcher
