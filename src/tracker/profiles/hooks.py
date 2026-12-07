"""Task hooks: optional per-task modules in a profile's `tasks/` folders (a lab folder's, then the
built-in profile's; see `Profile.task_dirs`) that say which visualizations (videos, and for a hook
that plays its task itself also images) a run's render produces.

A hook file declares `MATCH` (fnmatch patterns of task names) and `variants(config)` (the names of the
visualizations for a run's flattened config, see `tracker.render.variant_file`), and optionally `IGNORED_CONFIG_KEYS`, `CAMERA`, `REPLAYED_CONFIG_KEYS`
(settings a replay takes from the run's saved config), `EVALUATION_SCRIPT` with
`evaluation_scalars(report)` (the lab's evaluation of a checkpoint, see `tracker.evaluate`) and
`OVERVIEW_SCRIPTS` (lab scripts that each make one more visualization of a checkpoint, see
`tracker.overview`). A hook whose
`variants` returns names also declares `pin_envs(base_env, variants)`, which only the render script
calls. A hook that declares `PLAYS_ITSELF = True` is its task's play script as well: the render runs
the hook file itself in the lab instead of `render_play.py` (see `Profile.play_command`), and "Run
policy" runs it with `--play` instead of the lab's play script (`Profile.run_policy_command`), for
runs that are not policies of an env the lab can build from a task name. Hook files import only the
standard library at module level: the render script loads the same files in another Python
environment that has no `tracker`. So they are loaded here by file path, outside the `tracker`
package, each folder's under module names of its own. A hook is known by its file name, so two hook
files of one profile with the same name are an error.
"""

from __future__ import annotations

import hashlib
import importlib.util
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TaskHook:
    name: str  # the module name, e.g. "modes"
    path: Path
    sha: str  # sha256 hex of the file
    match: tuple[str, ...]
    ignored_config_keys: frozenset[str]
    camera: dict | None
    variants: Callable[[dict], list[str]]
    plays_itself: bool = False  # the hook file is the play script of its task
    # Config keys whose value in the run's saved config is replayed as an override (see `tracker.render`).
    replayed_config_keys: tuple[str, ...] = ()
    # The lab's evaluation script of the task, relative to the lab folder (see `tracker.evaluate`),
    # and the function that picks the numbers of its report to index. Both None, or both set.
    evaluation_script: str | None = None
    evaluation_scalars: Callable[[dict], dict[str, float]] | None = None
    # The overview visualizations of a checkpoint: file name -> the lab script that makes it, relative
    # to the lab folder (see `tracker.overview`, which checks the names).
    overview_scripts: Mapping[str, str] = field(default_factory=dict)

    def matches(self, task: str) -> bool:
        return any(fnmatchcase(task, pattern) for pattern in self.match)


def _load_hook(path: Path) -> TaskHook:
    """Raises ValueError naming the file when it cannot be loaded or declares no usable hook."""
    # Named after its folder's path, so that hooks of two folders with the same name stay apart.
    folder = hashlib.sha256(str(path.parent.absolute()).encode()).hexdigest()[:12]
    spec = importlib.util.spec_from_file_location(f"tracker_task_hooks.{folder}.{path.stem}", path)
    if spec is None or spec.loader is None:
        raise ValueError(f"task hook {path} cannot be loaded")
    module: Any = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as e:  # a syntax error, a failed import, an error in the hook's own code
        raise ValueError(f"task hook {path} cannot be loaded: {type(e).__name__}: {e}") from e
    match = getattr(module, "MATCH", None)
    variants = getattr(module, "variants", None)
    if not match or not callable(variants):
        raise ValueError(f"task hook {path} needs MATCH and variants")
    if not isinstance(match, (list, tuple)) or not all(isinstance(pattern, str) for pattern in match):
        # A string would be taken as a list of one-character patterns.
        raise ValueError(f"task hook {path}: MATCH must be a list of task name patterns, got {match!r}")
    ignored = getattr(module, "IGNORED_CONFIG_KEYS", ())
    if not isinstance(ignored, (list, tuple, set, frozenset)) or not all(isinstance(key, str) for key in ignored):
        # A string would be taken as a set of one-character paths.
        raise ValueError(f"task hook {path}: IGNORED_CONFIG_KEYS must be a collection of dotted paths, got {ignored!r}")
    plays_itself = getattr(module, "PLAYS_ITSELF", False)
    if not isinstance(plays_itself, bool):
        raise ValueError(f"task hook {path}: PLAYS_ITSELF must be True or False, got {plays_itself!r}")
    replayed = getattr(module, "REPLAYED_CONFIG_KEYS", ())
    if not isinstance(replayed, (list, tuple)) or not all(isinstance(key, str) for key in replayed):
        # A string would be taken as a list of one-character keys.
        raise ValueError(f"task hook {path}: REPLAYED_CONFIG_KEYS must be a list of config keys, got {replayed!r}")
    evaluation_script = getattr(module, "EVALUATION_SCRIPT", None)
    evaluation_scalars = getattr(module, "evaluation_scalars", None)
    if evaluation_script is None:
        evaluation_scalars = None
    elif not isinstance(evaluation_script, str) or not evaluation_script or not callable(evaluation_scalars):
        raise ValueError(f"task hook {path}: EVALUATION_SCRIPT must be a path in the lab folder, "
                         f"with an evaluation_scalars function; got {evaluation_script!r}")
    overview_scripts = getattr(module, "OVERVIEW_SCRIPTS", {})
    if not isinstance(overview_scripts, dict) or not all(
            isinstance(item, str) and item for pair in overview_scripts.items() for item in pair):
        raise ValueError(f"task hook {path}: OVERVIEW_SCRIPTS must map file names to paths in the lab folder, "
                         f"got {overview_scripts!r}")
    if overview_scripts and plays_itself:
        raise ValueError(f"task hook {path}: OVERVIEW_SCRIPTS is not for a hook that plays its task itself; "
                         "it writes such a file as one of its variants")
    return TaskHook(name=path.stem, path=path, sha=hashlib.sha256(path.read_bytes()).hexdigest(),
                    match=tuple(match), ignored_config_keys=frozenset(ignored),
                    camera=getattr(module, "CAMERA", None), variants=variants, plays_itself=plays_itself,
                    replayed_config_keys=tuple(replayed),
                    evaluation_script=evaluation_script, evaluation_scalars=evaluation_scalars,
                    overview_scripts=dict(overview_scripts))


def hook_files(task_dirs: Sequence[Path]) -> list[Path]:
    """The hook files of `task_dirs`, folder by folder, each folder's sorted by file name. A folder that
    does not exist has none; files whose name starts with `_` are not hooks. Raises ValueError naming
    both files when two have the same name."""
    found: dict[str, Path] = {}
    for folder in task_dirs:
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.py")):
            if path.name.startswith("_"):
                continue
            if path.stem in found:
                raise ValueError(f"task hooks {found[path.stem]} and {path} have the same name {path.stem!r};"
                                 " rename one")
            found[path.stem] = path
    return list(found.values())


def load_hooks(task_dirs: Sequence[Path]) -> tuple[TaskHook, ...]:
    """Every hook in `task_dirs`, in the order of `hook_files`."""
    return tuple(_load_hook(path) for path in hook_files(task_dirs))
