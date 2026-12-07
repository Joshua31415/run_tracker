"""Adapter for IsaacLab/rsl_rl run folders.

Layout: `<experiment>/<YYYY-MM-DD_HH-MM-SS>[_<run name>]/` with `params/agent.yaml`,
`params/env.yaml`, one or more `events.out.tfevents.*` files, `model_<iteration>.pt` checkpoints and
optionally `git/<repo>.diff`.
"""

import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from tensorboard.backend.event_processing.event_accumulator import EventAccumulator

from tracker.adapters.base import RunFormatAdapter, flatten
from tracker.models import LoggedGitDiff, RewardTerm, ScalarSeries

EVENTS_GLOB = "events.out.tfevents.*"
PARAMS_DIR = "params"
ENV_CONFIG = "env.yaml"
CONFIG_FILES = (("agent", "agent.yaml"), ("env", ENV_CONFIG))
REWARDS_PREFIX = "env.rewards."
# rsl_rl logs some series twice; the `<tag>/time` twin has seconds since start as its step.
TIME_AXIS_SUFFIX = "/time"

# rsl_rl's logger writes `git/<repo>.diff` for the repo that holds rsl_rl and any repo added with
# `add_git_repo_to_log`: the commit, `git status`, then `git diff` against HEAD.
GIT_DIR = "git"
_LOGGED_DIFF = re.compile(r"--- git commit ---\n(?P<commit>\S+)\n.*?\n--- git diff ---\n(?P<diff>.*)\Z", re.DOTALL)

_DIR_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})(?:_(.*))?$")
_CHECKPOINT = re.compile(r"^model_(\d+)\.pt$")


class _PlainLoader(yaml.SafeLoader):
    """SafeLoader that loads `!!python/...` tagged nodes as plain data instead of failing."""


def _construct_python_tag(loader: yaml.SafeLoader, tag_suffix: str, node: yaml.Node) -> Any:
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    return loader.construct_scalar(node)


_PlainLoader.add_multi_constructor("tag:yaml.org,2002:python/", _construct_python_tag)


def _events_files(run_dir: Path) -> list[Path]:
    return sorted(p for p in run_dir.glob(EVENTS_GLOB) if p.is_file())


def _params_files(run_dir: Path) -> list[Path]:
    params = run_dir / PARAMS_DIR
    return sorted(p for p in params.iterdir() if p.is_file()) if params.is_dir() else []


class RslRlAdapter(RunFormatAdapter):
    name = "rslrl"
    checkpoint_glob = "model_*.pt"
    default_diff_ignore_keys = ("env.log_dir", "agent.run_name")
    default_table_columns = ("scalar:Train/mean_reward", "sweep")  # "sweep": the sweep a run was submitted in
    default_pinned_curves = ("Train/mean_reward", "Train/mean_episode_length")

    def is_run_dir(self, path: Path) -> bool:
        return (path / PARAMS_DIR).is_dir() or bool(_events_files(path))

    def parse_dir_name(self, dir_name: str) -> tuple[datetime | None, str]:
        m = _DIR_NAME.match(dir_name)
        if not m:
            return None, dir_name
        try:
            start = datetime.strptime(m.group(1), "%Y-%m-%d_%H-%M-%S")
        except ValueError:  # matches the pattern but is not a real date, e.g. month 13
            return None, dir_name
        return start, m.group(2) or ""

    def load_config(self, run_dir: Path) -> dict[str, Any]:
        config: dict[str, Any] = {}
        for prefix, file_name in CONFIG_FILES:
            path = run_dir / PARAMS_DIR / file_name
            if not path.is_file():
                continue
            with path.open(encoding="utf-8") as f:
                data = yaml.load(f, Loader=_PlainLoader)
            if isinstance(data, dict):
                config.update(flatten(data, prefix))
        return config

    def reward_terms(self, config: dict[str, Any]) -> list[RewardTerm]:
        groups: dict[str, dict[str, Any]] = {}
        for key, value in config.items():
            if not key.startswith(REWARDS_PREFIX):
                continue
            name, _, sub_key = key[len(REWARDS_PREFIX):].partition(".")
            if sub_key:  # a term set to null or {} has no sub-keys and is not a term
                groups.setdefault(name, {})[sub_key] = value
        terms = []
        for name, group in groups.items():
            weight = group.get("weight")
            func = group.get("func")
            # Params keep their dotted keys relative to `params.`; splitting them back into
            # nested dicts is ambiguous when a key itself contains a dot (e.g. a joint regex).
            params = {k[len("params."):]: v for k, v in group.items() if k.startswith("params.")}
            terms.append(RewardTerm(
                name=name,
                weight=float(weight) if _is_number(weight) else None,
                func=func if isinstance(func, str) else None,
                params=params,
            ))
        return terms

    def max_iterations(self, config: dict[str, Any]) -> int | None:
        value = config.get("agent.max_iterations")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def read_scalars(self, run_dir: Path) -> dict[str, ScalarSeries]:
        # One accumulator over the folder merges all event files (resumed training).
        acc = EventAccumulator(str(run_dir), size_guidance={"scalars": 0})
        acc.Reload()
        series = {}
        for tag in acc.Tags()["scalars"]:
            events = acc.Scalars(tag)
            series[tag] = ScalarSeries(
                steps=np.array([e.step for e in events], dtype=np.int64),
                wall_times=np.array([e.wall_time for e in events], dtype=np.float64),
                values=np.array([e.value for e in events], dtype=np.float64),
            )
        return series

    def last_iteration(self, scalars: dict[str, ScalarSeries]) -> int | None:
        steps = [int(s.steps.max()) for tag, s in scalars.items()
                 if len(s.steps) and not tag.endswith(TIME_AXIS_SUFFIX)]
        return max(steps, default=None)

    def checkpoint_iteration(self, file_name: str) -> int | None:
        m = _CHECKPOINT.match(file_name)
        return int(m.group(1)) if m else None

    def fingerprint(self, run_dir: Path) -> str:
        parts = []
        for path in _events_files(run_dir) + _params_files(run_dir):
            st = path.stat()
            parts.append(f"{path.name}:{st.st_size}:{st.st_mtime_ns}")
        return hashlib.sha1("\n".join(parts).encode()).hexdigest()

    def events_mtime(self, run_dir: Path) -> float | None:
        files = _events_files(run_dir)
        return max(p.stat().st_mtime for p in files) if files else None

    def saved_env_config(self, run_dir: Path) -> Path:
        return run_dir / PARAMS_DIR / ENV_CONFIG

    def logged_git_diffs(self, run_dir: Path) -> list[LoggedGitDiff]:
        """rsl_rl's `git/<repo>.diff` files. Raises ValueError for a file without its sections."""
        diffs = []
        for path in sorted((run_dir / GIT_DIR).glob("*.diff")):
            text = path.read_text(encoding="utf-8", errors="replace")
            match = _LOGGED_DIFF.match(text)
            if match is None:
                raise ValueError(f"{path} lacks rsl_rl's git commit, status and diff sections")
            diffs.append(LoggedGitDiff(repo=path.stem, commit=match["commit"], diff=match["diff"]))
        return diffs


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
