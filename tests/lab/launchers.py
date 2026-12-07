"""The test lab's job launcher `jobs`. A source's jobs leave three kinds of files on its host:

- a log per job in `logs_path`, `<job name>_<job id>.log`, with the lines `started: <ISO time>`,
  `command: <training command>` and, once it ended, `finished: <ISO time> (exit <code>)`;
- a job script per submission in `scripts_path`, `<job name>_<YYYYmmdd_HHMMSS>.job`, with the lines
  `command: <training command>`, `sweep: <name>` and `sweep-description: <text>` (each optional);
- the scheduler's records, printed by `job-states` on the host as `<id>|<name>|<state>|<start>|<end>`.

The sync mirrors the logs and scripts and saves the records; a run is matched to the job whose name
ends in `_<run name>` and that started at most the match window before the run.
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from tracker.launchers import (
    ClusterQuery,
    ClusterStatus,
    Fairshare,
    GpuModel,
    Mirror,
    Query,
    QueueJob,
    RunningCheck,
)
from tracker.models import RunJob
from tracker.status import CANCELLED, FAILED, FINISHED, TIMEOUT

if TYPE_CHECKING:
    from tracker.config import Settings, SourceCfg

OPTION_KEYS = ("logs_path", "scripts_path")
STATES_COMMAND = ("job-states",)
CLUSTER_COMMAND = ("cluster-status",)
SHARE_COMMAND = ("cluster-share",)
ENDED_STATES = {"COMPLETED": FINISHED, "TIMEOUT": TIMEOUT, "CANCELLED": CANCELLED, "FAILED": FAILED}
_LOG_NAME = re.compile(r"^(.+)_(\d+)\.log$")
_SCRIPT_NAME = re.compile(r"^(.+)_(\d{8}_\d{6})\.job$")


def _time(text: str) -> datetime | None:
    """A time as the host's wall clock, the same as run folder names."""
    try:
        return datetime.fromisoformat(text.strip()).replace(tzinfo=None)
    except ValueError:
        return None


def _field(lines: list[str], name: str) -> str | None:
    """The value of the first `<name>: <value>` line."""
    return next((line.split(": ", 1)[1].strip() or None for line in lines if line.startswith(f"{name}: ")), None)


@dataclass(frozen=True)
class JobLog:
    path: Path
    job_name: str
    job_id: str
    started: datetime | None
    exit_code: int | None
    command: str | None


@dataclass(frozen=True)
class JobRecord:
    job_id: str
    name: str
    state: str
    started: datetime | None


@dataclass(frozen=True)
class JobScript:
    job_name: str
    submitted: datetime
    command: str | None
    sweep: str | None
    sweep_description: str | None


def read_log(path: Path) -> JobLog | None:
    m = _LOG_NAME.match(path.name)
    if not m:
        return None
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    finished = re.search(r"\(exit (-?\d+)\)", _field(lines, "finished") or "")
    return JobLog(path=path, job_name=m[1], job_id=m[2], started=_time(_field(lines, "started") or ""),
                  exit_code=int(finished[1]) if finished else None, command=_field(lines, "command"))


def read_script(path: Path) -> JobScript | None:
    m = _SCRIPT_NAME.match(path.name)
    if not m:
        return None
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return JobScript(job_name=m[1], submitted=datetime.strptime(m[2], "%Y%m%d_%H%M%S"),
                     command=_field(lines, "command"), sweep=_field(lines, "sweep"),
                     sweep_description=_field(lines, "sweep-description"))


def parse_states(text: str) -> list[JobRecord]:
    """The records in the output of `job-states`; other lines are ignored."""
    records = []
    for line in text.splitlines():
        fields = line.strip().split("|")
        if len(fields) == 5 and fields[0].isdigit() and fields[2]:
            records.append(JobRecord(job_id=fields[0], name=fields[1], state=fields[2], started=_time(fields[3])))
    return records


def save_states(path: Path, records: list[JobRecord]) -> None:
    """Add `records` to the saved ones; a job seen again replaces its saved state."""
    merged = {r.job_id: r for r in [*load_states(path), *records]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([{"job_id": r.job_id, "name": r.name, "state": r.state,
                                 "started": r.started.isoformat() if r.started else None}
                                for r in merged.values()]))


def load_states(path: Path) -> list[JobRecord]:
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    return [JobRecord(job_id=r["job_id"], name=r["name"], state=r["state"], started=_time(r["started"] or ""))
            for r in raw]


def belongs_to(job_name: str, run_name: str, run_names: Collection[str]) -> bool:
    """The job name ends in `_<run name>` and not in `_<a longer run name>` of the same source."""
    if not run_name or not job_name.endswith(f"_{run_name}"):
        return False
    return not any(len(other) > len(run_name) and job_name.endswith(f"_{other}") for other in run_names)


def _closest(items, started, name, run_name: str, run_start: datetime | None, window_min: int,
             run_names: Collection[str]):
    """The item that belongs to the run and started last at or before `run_start`, within the window."""
    if not run_name or run_start is None:
        return None
    window = timedelta(minutes=window_min)
    candidates = [item for item in items if started(item) is not None
                  and timedelta(0) <= run_start - started(item) <= window and belongs_to(name(item), run_name, run_names)]
    return max(candidates, key=started, default=None)


def logs_root(settings: Settings, src: SourceCfg) -> Path | None:
    """The mirror of the source's job logs; None without `logs_path`."""
    return settings.data_root / "job_logs" / src.name if src.launcher_options.get("logs_path") else None


def scripts_root(settings: Settings, src: SourceCfg) -> Path | None:
    """The mirror of the source's job scripts; None without `scripts_path`."""
    return settings.data_root / "job_scripts" / src.name if src.launcher_options.get("scripts_path") else None


def states_file(settings: Settings, src: SourceCfg) -> Path:
    return settings.data_root / "job_states" / f"{src.name}.json"


class Jobs:
    def __init__(self, logs_dir: Path | None, states: Path, scripts_dir: Path | None) -> None:
        self._logs_dir, self._states, self._scripts_dir = logs_dir, states, scripts_dir

    @functools.cached_property
    def logs(self) -> list[JobLog]:
        paths = sorted(self._logs_dir.glob("*.log")) if self._logs_dir is not None and self._logs_dir.is_dir() else []
        return [log for path in paths if (log := read_log(path)) is not None]

    @functools.cached_property
    def records(self) -> list[JobRecord]:
        return load_states(self._states)

    @functools.cached_property
    def scripts(self) -> list[JobScript]:
        folder = self._scripts_dir
        paths = sorted(folder.glob("*.job")) if folder is not None and folder.is_dir() else []
        return [script for path in paths if (script := read_script(path)) is not None]

    def find_job(self, run_name: str, run_start: datetime | None, *, window_min: int,
                 run_names: Collection[str]) -> RunJob | None:
        log = _closest(self.logs, lambda x: x.started, lambda x: x.job_name, run_name, run_start, window_min, run_names)
        record = _closest(self.records, lambda x: x.started, lambda x: x.name, run_name, run_start, window_min,
                          run_names)
        if log is None and record is None:
            return None
        return RunJob(job_id=log.job_id if log is not None else record.job_id, has_log=log is not None,
                      exit_code=log.exit_code if log is not None else None,
                      ended_as=ENDED_STATES.get(record.state) if record is not None else None)

    def _script(self, run_name: str, run_start: datetime | None, run_names: Collection[str]) -> JobScript | None:
        if not run_name or run_start is None:
            return None
        candidates = [s for s in self.scripts if s.submitted <= run_start.replace(tzinfo=None)
                      and belongs_to(s.job_name, run_name, run_names)]
        return max(candidates, key=lambda s: s.submitted, default=None)

    def train_commands(self, job_id: str | None, run_name: str, run_start: datetime | None, *,
                       run_names: Collection[str]) -> list[str]:
        """The `command:` line of the job's log, then that of its job script."""
        commands = [log.command for log in self.logs if job_id is not None and log.job_id == job_id]
        script = self._script(run_name, run_start, run_names)
        commands.append(script.command if script is not None else None)
        return [command for command in commands if command is not None]

    def sweep(self, job_id: str | None, run_name: str, run_start: datetime | None, *,
              run_names: Collection[str]) -> str | None:
        script = self._script(run_name, run_start, run_names)
        return script.sweep if script is not None else None

    def sweep_description(self, job_id: str | None, run_name: str, run_start: datetime | None, *,
                          run_names: Collection[str]) -> str | None:
        script = self._script(run_name, run_start, run_names)
        return script.sweep_description if script is not None else None

    def log_tail(self, job_id: str, lines: int) -> str | None:
        log = next((log for log in self.logs if log.job_id == job_id), None)
        try:
            text = log.path.read_text(encoding="utf-8", errors="replace") if log is not None else None
        except FileNotFoundError:
            return None
        return None if text is None else "".join(text.splitlines(keepends=True)[-lines:])


def parse_cluster(text: str) -> ClusterStatus:
    """The JSON `cluster-status` prints: {"jobs": [QueueJob fields], "gpus": [[model, free, total]],
    "fairshare": [[account, value]], "warnings": [...]}."""
    raw = json.loads(text)
    return ClusterStatus(jobs=[QueueJob(**job) for job in raw.get("jobs", [])],
                         gpus=[GpuModel(*gpu) for gpu in raw.get("gpus", [])],
                         fairshare=[Fairshare(*row) for row in raw.get("fairshare", [])],
                         warnings=list(raw.get("warnings", [])))


class JobsLauncher:
    name = "jobs"
    option_keys = OPTION_KEYS
    label = "Job"
    job_logs = True
    sweeps_from_jobs = True

    def check_options(self, source_name: str, kind: str, options: Mapping[str, object]) -> dict[str, object]:
        for key, value in options.items():
            if key not in OPTION_KEYS:
                raise ValueError(f"source {source_name!r}: {key}: not a setting of scheduler {self.name!r}"
                                 f" (its settings: {', '.join(OPTION_KEYS)})")
            if not isinstance(value, str) or not value.startswith("/"):
                raise ValueError(f"source {source_name!r}: {key}: expected an absolute path, got {value!r}")
        return dict(options)

    def sync_steps(self, settings: Settings, src: SourceCfg) -> tuple[Mirror | Query, ...]:
        steps: list[Mirror | Query] = []
        options = src.launcher_options
        if (logs := logs_root(settings, src)) is not None:
            steps.append(Mirror("job logs", str(options["logs_path"]), logs))
        if (scripts := scripts_root(settings, src)) is not None:
            steps.append(Mirror("job scripts", str(options["scripts_path"]), scripts, include="*.job"))
        states = states_file(settings, src)
        steps.append(Query("job states", STATES_COMMAND, lambda output: save_states(states, parse_states(output))))
        return tuple(steps)

    def read_jobs(self, settings: Settings, src: SourceCfg) -> Jobs:
        return Jobs(logs_root(settings, src), states_file(settings, src), scripts_root(settings, src))

    def running_check(self) -> RunningCheck:
        return RunningCheck(STATES_COMMAND, lambda output: any(r.state == "RUNNING" for r in parse_states(output)))

    def cluster_query(self) -> ClusterQuery:
        return ClusterQuery(CLUSTER_COMMAND, parse_cluster, SHARE_COMMAND)
