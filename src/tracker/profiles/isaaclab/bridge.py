"""The stock IsaacLab bridge for the render script (`tracker/render_play.py`): sets up the simulator
like `isaaclab_rl/entrypoints/backends/play_rsl_rl.py` of an IsaacLab `develop` checkout
(commit 81954d1e6), with IsaacLab's default camera renderer. Like that file, it builds
`OnPolicyRunner` or `DistillationRunner` directly, from `to_dict(agent_cfg)`.

Upstream IsaacLab releases (for example v3.0.0) add rsl_rl version handling to that file: a version
check, migration of deprecated agent-config fields and a runner factory. This bridge does none of
that. Compare it with `play_rsl_rl.py` of your own IsaacLab and adapt it.

The render script loads this file by path in the lab's Python environment, which has no `tracker`:
module-level imports are the standard library only; the simulator is imported inside the functions.

Interface (the same for every profile's bridge):

- `configure(play_argv, camera, output_dir)`: a context manager; the simulation is open inside it.
  `play_argv` are the arguments of the lab's play command, `camera` is
  `{"pos": (x, y, z), "rot": (qx, qy, qz, qw), "width": w, "height": h}` ("world" convention), and
  `output_dir` is the env's log folder. It gives a `Configured` with `dump_env_config(path)` (the
  env config as built for playback, written the way training writes it) and `seed`. The env does
  not exist yet, so that a run whose setup no longer matches the lab is refused before its
  checkpoint is loaded.
- `create(configured)`: creates the env and loads the checkpoint; gives a `Built` with `env` (the
  rsl_rl-wrapped env), `base` (the unwrapped env, with the camera sensor `render_cam`) and `policy`.

This bridge has not been run against a simulator yet: it was written from `play_rsl_rl.run` and
`entrypoints/common.py` of that checkout. Unlike that backend it takes `--checkpoint` as a file
path only (no run folders, selectors, W&B or "pretrained"), plays with the play-mode env config
(`--train_env_cfg` is not honored), and records no video of its own and exports no policy.
"""

import contextlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Camera optics: a 60 degree horizontal field of view.
FOCAL_LENGTH = 18.0
HORIZONTAL_APERTURE = 20.955
CLIPPING_RANGE = (0.05, 100.0)


@dataclass
class Configured:
    args_cli: Any
    env_cfg: Any
    agent_cfg: Any
    checkpoint: str

    @property
    def seed(self) -> int:
        return int(self.env_cfg.seed or 0)

    def dump_env_config(self, path: Path) -> None:
        from isaaclab.utils.io import dump_yaml

        dump_yaml(str(path), self.env_cfg)


@dataclass
class Built:
    env: Any
    base: Any
    policy: Any


@contextlib.contextmanager
def configure(play_argv: list[str], camera: dict, output_dir: Path) -> Iterator[Configured]:
    # play_rsl_rl registers the tasks (isaaclab_tasks) when it is imported.
    from isaaclab_rl.entrypoints.backends import cli_args_rsl_rl
    from isaaclab_rl.entrypoints.backends.play_rsl_rl import _parse_args
    from isaaclab_rl.entrypoints.common import apply_env_overrides
    from isaaclab_tasks.utils import resolve_task_config

    import isaaclab.sim as sim_utils
    from isaaclab.app import launch_simulation
    from isaaclab.sensors import CameraCfg
    from isaaclab.utils.assets import retrieve_file_path

    args_cli = _parse_args(play_argv)
    args_cli.enable_cameras = True  # the stock parser enables cameras only for `capture_env_sensors`
    env_cfg, agent_cfg = resolve_task_config(args_cli.task, args_cli.agent, play_mode=True)
    env_cfg.scene.render_cam = CameraCfg(
        prim_path="{ENV_REGEX_NS}/RenderCam",
        offset=CameraCfg.OffsetCfg(pos=tuple(camera["pos"]), rot=tuple(camera["rot"]), convention="world"),
        data_types=["rgb"], width=camera["width"], height=camera["height"],
        spawn=sim_utils.PinholeCameraCfg(focal_length=FOCAL_LENGTH, horizontal_aperture=HORIZONTAL_APERTURE,
                                         clipping_range=CLIPPING_RANGE),
    )

    with launch_simulation(env_cfg, args_cli):
        agent_cfg = cli_args_rsl_rl.update_rsl_rl_cfg(agent_cfg, args_cli)
        apply_env_overrides(args_cli, env_cfg)
        # certain randomizations occur in the environment initialization, so the seed is set here
        env_cfg.seed = agent_cfg.seed
        checkpoint = retrieve_file_path(args_cli.checkpoint)
        env_cfg.log_dir = str(output_dir)  # never the checkpoint's folder
        yield Configured(args_cli=args_cli, env_cfg=env_cfg, agent_cfg=agent_cfg, checkpoint=checkpoint)


def create(configured: Configured) -> Built:
    from isaaclab_rl.entrypoints.common import create_isaaclab_env
    from isaaclab_rl.rsl_rl import RslRlVecEnvWrapper
    from rsl_rl.runners import DistillationRunner, OnPolicyRunner

    from isaaclab.envs import DirectMARLEnvCfg
    from isaaclab.utils import to_dict
    from isaaclab.utils.seed import configure_seed

    args_cli, env_cfg, agent_cfg, checkpoint = (configured.args_cli, configured.env_cfg, configured.agent_cfg,
                                                configured.checkpoint)
    env = create_isaaclab_env(args_cli.task, env_cfg, args_cli,
                              convert_marl_to_single_agent=isinstance(env_cfg, DirectMARLEnvCfg))
    env = RslRlVecEnvWrapper(env, clip_actions=agent_cfg.clip_actions)
    runner_class = {"OnPolicyRunner": OnPolicyRunner, "DistillationRunner": DistillationRunner}
    if agent_cfg.class_name not in runner_class:
        raise ValueError(f"Unsupported runner class: {agent_cfg.class_name}")
    runner = runner_class[agent_cfg.class_name](env, to_dict(agent_cfg), log_dir=None, device=agent_cfg.device)
    # after the runner is made, so that torch determinism does not disturb its initialization (as in play_rsl_rl)
    if getattr(args_cli, "deterministic", False):
        configure_seed(env_cfg.seed, torch_deterministic=True)
    runner.load(checkpoint)
    policy = runner.get_inference_policy(device=env.unwrapped.device)
    return Built(env=env, base=env.unwrapped, policy=policy)
