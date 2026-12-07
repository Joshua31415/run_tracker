"""What a lab profile is: the lab's command line conventions (what a training command says about a
run, how to render that run, how to play it on the desktop), its job launchers and run formats.

The base class is stock IsaacLab; a profile that differs in its command line subclasses it. A
profile's own folder (`Profile.root`) holds its bridge and task hooks; a lab folder (`[lab] path`)
laid over a built-in profile adds its own (`Profile.with_lab_folder`).
"""

from __future__ import annotations

import copy
import json
import shlex
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from tracker.profiles.hooks import TaskHook, load_hooks

if TYPE_CHECKING:
    from tracker.adapters import RunFormatAdapter
    from tracker.chat.approvals import BashApproval
    from tracker.config import RenderCfg
    from tracker.launchers import Launcher
    from tracker.render import RenderJob

OVERRIDE_PREFIXES = ("env.", "agent.")


@dataclass(frozen=True)
class TrainCommand:
    task: str
    overrides: tuple[str, ...]  # "env.<key>=<value>", "agent.<key>=<value>" and preset selector tokens, in order


def split_overrides(overrides: Sequence[str],
                    drop_prefixes: Sequence[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(kept, dropped): an override is dropped when its key starts with one of `drop_prefixes`."""
    kept: list[str] = []
    dropped: list[str] = []
    for override in overrides:
        key = override.partition("=")[0]
        (dropped if key.startswith(tuple(drop_prefixes)) else kept).append(override)
    return tuple(kept), tuple(dropped)


class Profile:
    name: str = "isaaclab"
    # What "Run policy" plays in, as the dashboard names it ("Playing <run> in Isaac Lab").
    display_name: str = "Isaac Lab"
    # Flags of the train command that take no value; any other `--flag` consumes the next token,
    # unless that token is an override or another `--flag`. The list cannot be complete; the token a
    # missing flag takes is one that is not read anyway. These are the boolean flags of stock IsaacLab 3.0.
    flags_without_value: frozenset[str] = frozenset({
        "--headless", "--video", "--distributed", "--deterministic", "--disable_fabric",
        "--export_io_descriptors", "--real-time", "--train_env_cfg", "--disable_graph_visualization",
        "--keep_all_info", "--resume_optimizer_state", "--use_last_checkpoint", "--only_eval", "--list_tasks",
    })
    # Hydra preset selectors of the train command, `<name>=<value>` tokens kept as overrides besides
    # `env.*` and `agent.*`: those of stock IsaacLab 3.0 (`isaaclab_tasks.utils.hydra.PresetTarget`)
    # that change the env, so not `visualizer` (an on-screen viewer).
    preset_selectors: frozenset[str] = frozenset({"presets", "physics", "renderer"})
    # Lines the chat panel's Claude gets after the dashboard's own instructions, e.g. which skill of the
    # lab checkout describes how to submit jobs; "" adds none.
    chat_prompt: str = ""

    def __init__(self, root: Path) -> None:
        self.root = root  # the profile's own folder
        self.bridge = root / "bridge.py"  # the simulator side of the render script (see `tracker.render_play`)
        self.task_dirs: tuple[Path, ...] = (root / "tasks",)  # the folders of its task hooks
        self._task_hooks: tuple[TaskHook, ...] | None = None

    def with_lab_folder(self, folder: Path) -> Profile:
        """A copy of this profile with the lab folder `folder` laid over it: the folder's `bridge.py`
        if it has one, and the task hooks of its `tasks/` before this profile's."""
        laid_over = copy.copy(self)
        if (folder / "bridge.py").exists():
            laid_over.bridge = folder / "bridge.py"
        laid_over.task_dirs = (folder / "tasks", *self.task_dirs)
        laid_over._task_hooks = None
        return laid_over

    def task_hooks(self) -> tuple[TaskHook, ...]:
        """The hooks of `task_dirs`, read the first time they are asked for (see `tracker.profiles.hooks`)."""
        if self._task_hooks is None:
            self._task_hooks = load_hooks(self.task_dirs)
        return self._task_hooks

    def task_hook(self, task: str) -> TaskHook | None:
        """The hook whose `MATCH` fits `task`; None if there is none, ValueError if there are two."""
        matching = sorted((hook for hook in self.task_hooks() if hook.matches(task)), key=lambda hook: hook.name)
        if len(matching) > 1:
            raise ValueError(f"task {task}: matched by task hooks {matching[0].name} and {matching[1].name}")
        return matching[0] if matching else None

    def launchers(self) -> dict[str, Launcher]:
        """The profile's job launchers by name (see `tracker.launchers`). Those of every built-in
        profile are known whichever profile is active; those of a lab folder's profile while it is."""
        return {}

    def adapters(self) -> dict[str, RunFormatAdapter]:
        """The profile's run-format adapters by name (see `tracker.adapters`), known besides the core
        ones while the profile is active."""
        return {}

    def approve_all_bash(self, command: str) -> BashApproval | None:
        """What one "approve all like this" in the chat covers for the Bash `command`, or None when the
        command must be asked about each time (the default for every command). The chat asks only for
        commands without chaining, redirects, expansions or escapes, made of a small set of safe
        characters (see `tracker.chat.approvals.like_key`). A lab offers it for a command whose later
        variants are as safe as the one approved, such as its job submission tool with the same
        options."""
        return None

    def is_override(self, token: str) -> bool:
        """Whether `token` is a config override: `env.<key>=<value>`, `agent.<key>=<value>` or
        `<selector>=<value>` for one of `preset_selectors`."""
        key, sep, _ = token.partition("=")
        return bool(sep) and (key.startswith(OVERRIDE_PREFIXES) or key in self.preset_selectors)

    def parse_train_command(self, command: str) -> TrainCommand | None:
        """The task and config overrides of a training command line; None if it cannot be read or
        names no task. A `--flag` not in `flags_without_value` takes the next token as its value,
        unless that token is an override or another `--flag`."""
        try:
            tokens = shlex.split(command)
        except ValueError:  # e.g. an unbalanced quote
            return None
        task: str | None = None
        overrides: list[str] = []
        i = 0
        while i < len(tokens):
            token = tokens[i]
            i += 1
            if token.startswith("--"):
                name, sep, value = token.partition("=")
                takes_value = not sep and name not in self.flags_without_value
                if takes_value and i < len(tokens) and not (tokens[i].startswith("--") or self.is_override(tokens[i])):
                    value = tokens[i]
                    i += 1
                if name == "--task":
                    task = value or None
            elif self.is_override(token):
                overrides.append(token)
        return TrainCommand(task=task, overrides=tuple(overrides)) if task else None

    def play_command(self, render: RenderCfg, job: RenderJob, output_dir: Path, script: Path) -> list[str]:
        """The command that renders all visualizations of `job` into `output_dir`: one env per variant of the
        job's task hook, else one env. Options before `--` are the play script's own; everything after
        it goes to the lab's play argument parser. A hook that plays its task itself is run instead of
        `script`, with the checkpoint, the seed, the episodes and the variants."""
        if job.task_hook is not None and job.task_hook.plays_itself:
            command = [str(render.python), str(job.task_hook.path), "--output-dir", str(output_dir),
                       "--checkpoint", str(job.checkpoint), "--episodes", str(job.episodes),
                       "--seed", str(job.seed)]
            return command + (["--variants", *job.variants] if job.variants else [])
        camera = render.camera
        command = [
            str(render.python), str(script), "--output-dir", str(output_dir), "--episodes", str(job.episodes),
            "--expect-env-yaml", str(job.env_config),
            "--camera-eye", *(str(v) for v in camera.eye), "--camera-lookat", *(str(v) for v in camera.lookat),
            "--width", str(camera.width), "--height", str(camera.height),
            "--bridge", str(self.bridge),
        ]
        if job.task_hook is not None:
            command += ["--task-hook", str(job.task_hook.path)]
        if job.variants:
            command += ["--variants", *job.variants]
        if render.same_start:
            command.append("--same-start")
        for key, value in job.added_keys:  # the setup check compares the env config, without `env.`
            if key.startswith("env."):
                command += ["--added-key", f"{key.removeprefix('env.')}={json.dumps(value)}"]
        command += ["--", "--task", job.task, "--checkpoint", str(job.checkpoint),
                    "--num_envs", str(len(job.variants) or 1), "--seed", str(job.seed), *job.overrides]
        return command

    def run_policy_command(self, python: Path, script: Path, task: str, checkpoint: Path, num_envs: int,
                           args: Sequence[str], overrides: Sequence[str]) -> list[str]:
        """The command that plays `checkpoint` with the lab's own play script `script` ("Run policy"):
        `args` are the script's extra arguments, `overrides` the run's training overrides to replay.
        A task whose hook plays it itself is started through that hook instead: the hook file with
        `--play`, the checkpoint and the env count; `script`, `args` and `overrides` are the lab
        play script's and do not apply."""
        try:
            hook = self.task_hook(task)
        except ValueError:  # two hooks match: neither is picked
            hook = None
        if hook is not None and hook.plays_itself:
            return [str(python), str(hook.path), "--play", "--checkpoint", str(checkpoint),
                    "--num-envs", str(num_envs)]
        return [str(python), str(script), "--task", task, "--checkpoint", str(checkpoint),
                "--num_envs", str(num_envs), *args, *overrides]
