"""Shared dataclasses passed between adapters, launchers, the indexer and the API."""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True, eq=False)
class ScalarSeries:
    """Compared by identity (`eq=False`): a generated `==` would raise on the numpy fields."""

    steps: np.ndarray  # int64
    wall_times: np.ndarray  # float64, unix seconds
    values: np.ndarray  # float64, may contain nan/inf


@dataclass(frozen=True)
class RewardTerm:
    name: str
    weight: float | None
    func: str | None
    params: dict


@dataclass(frozen=True)
class LoggedGitDiff:
    """A git diff the training library wrote into the run folder: the tracked changes of one repo
    against its HEAD. Untracked files and other repos are missing."""

    repo: str  # the repo's folder name
    commit: str
    diff: str


@dataclass(frozen=True)
class RunJob:
    """The job that ran a run, as its job launcher's files tell (see `tracker.launchers`)."""

    job_id: str
    has_log: bool  # the job's log was found
    exit_code: int | None  # from the job's log once the job ended; None while it runs or without a log
    ended_as: str | None  # the status the scheduler's records give a job that ended (see `tracker.status`); else None


@dataclass(frozen=True)
class RunRecord:
    """One run as listed in the index."""

    run_id: str  # "<source>/<experiment>/<dir_name>"
    source: str
    experiment: str
    dir_name: str
    run_name: str  # from the dir name; "" when absent
    display_name: str  # run_name or dir_name
    started: str | None  # ISO, naive
    status: str
    status_as_of: float | None  # the reference time the status was derived for
    last_iteration: int | None
    max_iterations: int | None
    scalar_tags: tuple[str, ...]
    visualization_count: int
    job_id: str | None  # the job that ran the run, as its job launcher found it (`SourceJobs.find_job`)
    error: str | None  # set when part of the run could not be read
    sweep: str | None = None  # the sweep the run was submitted in (`SourceJobs.sweep`); None when none
    sweep_description: str | None = None  # what the sweep tests (`SourceJobs.sweep_description`)
