"""Play one checkpoint in the lab's simulator and write one MP4 per variant of the task, or one MP4.

This file runs under the lab's Python environment, not the tracker's, with the lab checkout as
working directory:

    <lab python> render_play.py --output-dir D --episodes N --expect-env-yaml SAVED_ENV_CONFIG
        --bridge BRIDGE [--task-hook HOOK [--variants NAME ...]] [--same-start] [camera options]
        [--added-key PATH=JSON ...] -- <arguments of the lab's play command>

It must not import `tracker`; module-level imports are the standard library and numpy only, and
the simulator is imported inside functions. The same holds for the files it loads by path:

- BRIDGE, the lab profile's `bridge.py`, sets the lab's simulator up in two steps, so that the
  config check runs before the env is created and the checkpoint loaded:
  `configure(play_argv, camera, output_dir)` is a context manager (the simulation is open inside
  it) giving an object with `dump_env_config(path)` and `seed`; `create(configured)` gives an
  object with `env` (the rsl_rl-wrapped env), `base` (the unwrapped env) and `policy`. `camera` is
  `{"pos": (x, y, z), "rot": (qx, qy, qz, qw), "width": w, "height": h}`, in the "world" convention.
  Two functions are optional and called after every env step: `camera_views(base)` gives the world
  eye and look-at points, each (num_envs, 3), that the cameras move to, or None to leave them;
  `arrows(base)` gives `(start, end, (r, g, b))` triples, with world points (num_envs, 3) and color
  values in [0, 1], drawn as arrows onto each env's frame.
- HOOK, the task hook of the run's task, may declare `IGNORED_CONFIG_KEYS` (dotted paths left out
  of the config check) and `CAMERA` (keys `eye`, `lookat`, `width`, `height` replacing the camera
  options). With `--variants`, it declares `pin_envs(base_env, variants)`: env `i` plays variant
  `i` for every episode.
- `--added-key PATH=JSON`: a key of the env config the lab added after the run trained, which the
  play command's overrides set to the value runs from before had (JSON). The config check accepts it
  missing from the run's saved config when the built config has exactly that value.

What it does: one env per variant, or one env without variants; one camera sensor per env, one
`ffmpeg` encoder per video (`<variant>.mp4`, or `play.mp4`), one frame per env step. Each env is
recorded until its N-th episode ends. If the policy's action for an env is not finite, that env's
video ends there and is reported as `diverged`; finite actions are never changed. A video that
diverged before its first frame is not written and is reported with zero frames. Before the env is
created the built env config is checked against the run's saved one, and a mismatch stops the
script with exit code 2. A direct-workflow env has no `commands`, `actions` or `observations`
sections; those are not compared, and reported. The termination terms are only compared and
reported: the env plays with the lab's current terminations, which may end episodes differently
than in training.

With `--same-start`, every env starts its k-th episode from the same state (robot pose and
joints, object placement): the random numbers of the reset events depend only on the seed and on
k, not on the env. Videos of different variants, and of different runs rendered with the same seed
and the same reset settings, then start alike and can be compared side by side. An env without an
event manager (a direct-workflow env without `events`) cannot be reset this way: the script stops.

The last line printed is `RENDER_RESULT <json>`: `{"videos": [one entry per video], "terminations":
{"only_in_playback": [names], "only_in_run": [names]}, "sections_not_compared": [names]}`; a video's
`"mode"` is its variant's index, or null without variants. Exit code 0: every video has at least one
frame or diverged before its first one. 1: some other video has no frames. 2: the setup does not
match the run.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np

RESULT_PREFIX = "RENDER_RESULT "
MISMATCH_PREFIX = "CONFIG MISMATCH: "
EXIT_NO_FRAMES = 1
EXIT_MISMATCH = 2
PLAY_VIDEO = "play.mp4"
CAMERA_KEYS = ("eye", "lookat", "width", "height")
MANAGER_SECTIONS = ("commands", "actions", "observations")  # the config sections of a manager-based env
ARROW_WIDTH_PX = 4  # line width of an arrow drawn onto the frames
ARROW_HEAD_SHARE = 0.25  # an arrow head's length as a share of the arrow's
ARROW_HEAD_MAX_PX = 24


def look_at_quat(eye: Sequence[float], lookat: Sequence[float]) -> tuple[float, float, float, float]:
    """(qx, qy, qz, qw) of a camera at `eye` facing `lookat`, for the "world" camera convention
    (+X forward, +Z up), without roll. Raises ValueError for a view straight up or down."""
    forward = np.subtract(lookat, eye).astype(float)
    norm = np.linalg.norm(forward)
    if norm < 1e-9:
        raise ValueError("camera eye and lookat are the same point")
    forward /= norm
    left = np.cross((0.0, 0.0, 1.0), forward)
    if np.linalg.norm(left) < 1e-6:
        raise ValueError("camera looks straight up or down; its roll is undefined")
    left /= np.linalg.norm(left)
    up = np.cross(forward, left)
    m = np.column_stack((forward, left, up))  # rotation matrix: camera axes in world coordinates
    trace = m[0, 0] + m[1, 1] + m[2, 2]
    if trace > 0:
        s = 2.0 * math.sqrt(trace + 1.0)
        q = ((m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s, 0.25 * s)
    else:
        i = int(np.argmax(np.diag(m)))
        j, k = (i + 1) % 3, (i + 2) % 3
        s = 2.0 * math.sqrt(1.0 + m[i, i] - m[j, j] - m[k, k])
        q = [0.0, 0.0, 0.0, (m[k, j] - m[j, k]) / s]
        q[i], q[j], q[k] = 0.25 * s, (m[j, i] + m[i, j]) / s, (m[k, i] + m[i, k]) / s
    return (float(q[0]), float(q[1]), float(q[2]), float(q[3]))


def project_points(points_w: np.ndarray, camera_pos: Sequence[float], camera_quat: Sequence[float],
                   intrinsics: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Pixel coordinates (x, y), shape (M, 2), of world points (M, 3) in the image of a pinhole camera at
    `camera_pos` with orientation `camera_quat` (qx, qy, qz, qw) in the "world" convention (+X forward, +Z
    up) and the 3 x 3 `intrinsics`; and which points lie in front of the camera, shape (M,)."""
    x, y, z, w = (float(v) for v in camera_quat)
    axes = np.array([  # rotation matrix: the camera's forward, left and up axes as columns
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])
    forward, left, up = ((np.asarray(points_w, dtype=float) - np.asarray(camera_pos, dtype=float)) @ axes).T
    in_front = forward > 1e-6
    depth = np.where(in_front, forward, 1.0)
    pixels = np.stack((intrinsics[0, 2] - intrinsics[0, 0] * left / depth,
                       intrinsics[1, 2] - intrinsics[1, 1] * up / depth), axis=1)
    return pixels, in_front


def _draw_line(frame: np.ndarray, start: np.ndarray, end: np.ndarray, rgb: Sequence[int], width: float) -> None:
    """Color the pixels of `frame` (H, W, 3) within `width` / 2 of the segment from `start` to `end` (x, y)."""
    height, frame_width = frame.shape[:2]
    margin = width / 2 + 1
    x0, x1 = int(max(min(start[0], end[0]) - margin, 0)), int(min(max(start[0], end[0]) + margin, frame_width - 1))
    y0, y1 = int(max(min(start[1], end[1]) - margin, 0)), int(min(max(start[1], end[1]) + margin, height - 1))
    if x0 > x1 or y0 > y1:
        return
    ys, xs = np.mgrid[y0:y1 + 1, x0:x1 + 1].astype(float)
    direction = end - start
    along = np.clip(((xs - start[0]) * direction[0] + (ys - start[1]) * direction[1]) / (direction @ direction),
                    0.0, 1.0)
    distance = np.hypot(xs - start[0] - along * direction[0], ys - start[1] - along * direction[1])
    frame[y0:y1 + 1, x0:x1 + 1][distance <= width / 2] = rgb


def draw_arrow(frame: np.ndarray, start: Sequence[float], end: Sequence[float], rgb: Sequence[int],
               width: float = ARROW_WIDTH_PX) -> None:
    """Draw an arrow from `start` to `end` (pixel x, y) onto `frame` (H, W, 3), in place; a shorter arrow than
    half a pixel draws nothing."""
    start, end = np.asarray(start, dtype=float), np.asarray(end, dtype=float)
    length = float(np.linalg.norm(end - start))
    if length < 0.5:
        return
    direction = (end - start) / length
    head = min(ARROW_HEAD_SHARE * length, ARROW_HEAD_MAX_PX)
    back = end - head * direction
    side = 0.5 * head * np.array([-direction[1], direction[0]])
    for a, b in ((start, end), (end, back + side), (end, back - side)):
        _draw_line(frame, a, b, rgb, width)


def draw_arrows(frames: np.ndarray, recording: Sequence[bool], segments: Sequence[tuple[Any, Any, Sequence[float]]],
                camera: Any) -> None:
    """Draw each world segment `(start, end, (r, g, b))`, points (num_envs, 3) and colors in [0, 1], as an arrow
    onto the frame (num_envs, H, W, 3) of every recorded env, seen through that env's `camera`."""
    import torch

    if not segments:
        return
    data = camera.data
    positions, rotations, intrinsics = (torch.as_tensor(value).cpu().numpy()
                                        for value in (data.pos_w, data.quat_w_world, data.intrinsic_matrices))
    for start, end, color in segments:
        points = np.stack((torch.as_tensor(start).cpu().numpy(), torch.as_tensor(end).cpu().numpy()), axis=1)
        rgb = tuple(int(round(255 * channel)) for channel in color)
        for i in (i for i, recorded in enumerate(recording) if recorded):
            pixels, in_front = project_points(points[i], positions[i], rotations[i], intrinsics[i])
            if in_front.all():
                draw_arrow(frames[i], pixels[0], pixels[1], rgb)


class EpisodeTracker:
    """Which envs are still being recorded, and what was recorded for each.

    An env is recorded until its `episodes`-th episode ends or it diverges. Everything stops after
    `max_steps` env steps; an episode still open then is not counted.
    """

    def __init__(self, num_envs: int, episodes: int, max_steps: int) -> None:
        self._episodes = episodes
        self._max_steps = max_steps
        self._steps = 0
        self._recording = [True] * num_envs
        self._frames = [0] * num_envs
        self._open_steps = [0] * num_envs  # steps of the episode in progress
        self._episode_steps: list[list[int]] = [[] for _ in range(num_envs)]
        self._diverged: list[dict | None] = [None] * num_envs

    def recording(self) -> list[bool]:
        """Per env: whether the frame of the coming step is written."""
        return list(self._recording)

    def step(self, dones: Sequence[bool]) -> None:
        """Account for one env step whose frames were written for the recording envs."""
        self._steps += 1
        for env, done in enumerate(dones):
            if not self._recording[env]:
                continue
            self._frames[env] += 1
            self._open_steps[env] += 1
            if done:
                self._episode_steps[env].append(self._open_steps[env])
                self._open_steps[env] = 0
                if len(self._episode_steps[env]) >= self._episodes:
                    self._recording[env] = False

    def diverge(self, env: int) -> None:
        """End the env's video at the frames written so far, before the coming step."""
        if self._diverged[env] is None and self._recording[env]:
            self._diverged[env] = {"step": self._steps, "episode": len(self._episode_steps[env])}
            self._recording[env] = False

    def finished(self) -> bool:
        return self._steps >= self._max_steps or not any(self._recording)

    def report(self) -> list[dict]:
        return [{"episodes_recorded": len(self._episode_steps[env]), "episode_steps": list(self._episode_steps[env]),
                 "frames": self._frames[env], "diverged": self._diverged[env]}
                for env in range(len(self._recording))]


def start_seed(seed: int, episode: int) -> int:
    """The random seed for the reset of an env's `episode`-th episode (0-based)."""
    return (seed * 1_000_003 + episode * 7919 + 1) % (2 ** 31)


def same_start_apply(apply: Any, num_envs: int, seed: int, *, set_seed: Any, env_index: Any,
                     rng_state: Any = None) -> Any:
    """A replacement for the event manager's `apply` that gives every env the same reset.

    Calls with mode "reset" are done one env at a time, each after seeding the random generators
    with `start_seed(seed, k)`, where k counts that env's resets. The reset events then draw the
    same numbers for every env's k-th episode. Other modes pass through unchanged.

    `set_seed(n)` seeds the generators the events draw from; `env_index(i)` makes the `env_ids`
    argument for the single env `i`; `rng_state`, if given, is a pair `(save, restore)` used to
    leave the generators as they were, so that nothing else in the episode changes its numbers.
    """
    episodes = [0] * num_envs

    def wrapped(mode: str, env_ids: Any = None, *args: Any, **kwargs: Any) -> Any:
        if mode != "reset":
            return apply(mode, env_ids, *args, **kwargs)
        if env_ids is None:
            ids = list(range(num_envs))
        elif isinstance(env_ids, slice):
            ids = list(range(num_envs))[env_ids]
        else:
            ids = [int(i) for i in (env_ids.tolist() if hasattr(env_ids, "tolist") else env_ids)]
        saved = rng_state[0]() if rng_state is not None else None
        try:
            for i in ids:
                set_seed(start_seed(seed, episodes[i]))
                episodes[i] += 1
                apply(mode, env_index(i), *args, **kwargs)
        finally:
            if rng_state is not None:
                rng_state[1](saved)
        return None

    return wrapped


def _plain(value: Any) -> Any:
    """Tuples as lists, so that a config dumped to YAML compares equal to one that was not."""
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _is_absolute_path(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("/")


def _is_ignored(path: str, ignored: frozenset[str]) -> bool:
    """Whether the dotted `path`, or one above it, is in `ignored`."""
    parts = path.split(".")
    return any(".".join(parts[:i]) in ignored for i in range(1, len(parts) + 1))


def _diff(built: Any, saved: Any, path: str, out: list[str], ignored: frozenset[str] = frozenset(),
          added: Mapping[str, Any] | None = None) -> None:
    if isinstance(built, Mapping) and isinstance(saved, Mapping):
        for key in list(built) + [key for key in saved if key not in built]:
            if f"{path}.{key}" in ignored:
                continue
            if key in built and key not in saved and added is not None and f"{path}.{key}" in added \
                    and _plain(added[f"{path}.{key}"]) == built[key]:
                continue  # a key added since the run, at the value runs from before had
            if key not in built or key not in saved:
                side = "the run's saved config" if key in saved else "the config built for playback"
                out.append(f"{path}.{key}: only in {side}")
            else:
                _diff(built[key], saved[key], f"{path}.{key}", out, ignored, added)
    elif _is_absolute_path(built) and _is_absolute_path(saved):
        pass  # the same file at another place: the run was trained on another machine
    elif built != saved:
        out.append(f"{path}: playback has {built!r}, the run was trained with {saved!r}")


def _observation_layout(group: Any) -> tuple[list[str], Any]:
    """(ordered term names, history length) of one observation group."""
    if not isinstance(group, Mapping):
        return [], None
    terms = [name for name, value in group.items() if isinstance(value, Mapping) and "func" in value]
    return terms, group.get("history_length")


def sections_not_compared(built: Mapping, saved: Mapping) -> list[str]:
    """The sections of a manager-based env (`commands`, `actions`, `observations`) that neither
    config has, as in a direct-workflow env: `config_mismatches` cannot compare them."""
    return [section for section in MANAGER_SECTIONS if built.get(section) is None and saved.get(section) is None]


def config_mismatches(built: Mapping, saved: Mapping, ignored: frozenset[str] = frozenset(),
                      added: Mapping[str, Any] | None = None) -> list[str]:
    """Differences between the env config built for playback and the run's saved one, in the parts
    that define the policy's inputs and outputs and the control rate: `decimation`, `sim.dt`,
    `commands`, `actions`, and per observation group the ordered term names and `history_length`.
    One readable line per difference; [] when they agree. Two absolute file paths count as equal,
    since a run trained on the cluster refers to the cluster's copy of a file. `ignored` holds dotted
    paths, like "commands.<term>.<key>", that are left out with everything below them. `added` maps
    dotted paths of keys added since the run to the value runs from before had: such a key only in
    the built config is no difference when it has that value. A section of `sections_not_compared`
    is skipped; one that only one config has is a difference."""
    built, saved = _plain(built), _plain(saved)
    out: list[str] = []
    not_compared = sections_not_compared(built, saved)
    missing = object()
    for path in (("decimation",), ("sim", "dt")):
        if _is_ignored(".".join(path), ignored):
            continue
        values = []
        for config in (built, saved):
            node: Any = config
            for key in path:
                node = node.get(key, missing) if isinstance(node, Mapping) else missing
            values.append(node)
        if values[0] is missing or values[1] is missing or values[0] != values[1]:
            shown = ["missing" if v is missing else repr(v) for v in values]
            out.append(f"{'.'.join(path)}: playback has {shown[0]}, the run was trained with {shown[1]}")
    for section in ("commands", "actions"):
        if section in ignored or section in not_compared:
            continue
        if built.get(section) is None or saved.get(section) is None:
            side = "the saved config" if built.get(section) is not None else "the built config"
            out.append(f"{section}: missing in {side}")
        else:
            _diff(built[section], saved[section], section, out, ignored, added)
    if "observations" in ignored or "observations" in not_compared:
        return out
    built_obs, saved_obs = built.get("observations"), saved.get("observations")
    if not isinstance(built_obs, Mapping) or not isinstance(saved_obs, Mapping):
        out.append("observations: missing in one of the configs")
        return out
    for group in list(built_obs) + [group for group in saved_obs if group not in built_obs]:
        if f"observations.{group}" in ignored:
            continue
        if not isinstance(built_obs.get(group), Mapping) and not isinstance(saved_obs.get(group), Mapping):
            continue  # a plain setting of the observations section, not a group
        if not isinstance(built_obs.get(group), Mapping) or not isinstance(saved_obs.get(group), Mapping):
            side = "the run's saved config" if isinstance(saved_obs.get(group), Mapping) else "the config built for playback"
            out.append(f"observations.{group}: group only in {side}")
            continue
        built_terms, built_history = _observation_layout(built_obs.get(group))
        saved_terms, saved_history = _observation_layout(saved_obs.get(group))
        built_terms, saved_terms = ([term for term in terms if f"observations.{group}.{term}" not in ignored]
                                    for terms in (built_terms, saved_terms))
        if built_terms != saved_terms:
            out.append(f"observations.{group}: playback has terms {built_terms}, the run was trained with {saved_terms}")
        if built_history != saved_history and f"observations.{group}.history_length" not in ignored:
            out.append(f"observations.{group}.history_length: playback has {built_history!r}, "
                       f"the run was trained with {saved_history!r}")
    return out


def _termination_terms(config: Mapping) -> set[str]:
    """The names of the termination terms that are on; a term set to null is off."""
    section = config.get("terminations")
    if not isinstance(section, Mapping):
        return set()
    return {name for name, term in section.items() if isinstance(term, Mapping)}


def termination_differences(built: Mapping, saved: Mapping) -> dict[str, list[str]]:
    """The termination terms of the config built for playback that the run's saved config lacks, and
    the other way round, as sorted names. These are reported, not refused: an episode may end
    earlier or later than in training, but the policy's inputs and outputs are the same."""
    built_terms, saved_terms = _termination_terms(built), _termination_terms(saved)
    return {"only_in_playback": sorted(built_terms - saved_terms), "only_in_run": sorted(saved_terms - built_terms)}


def video_results(output_dir: Path, files: Sequence[str], reports: Sequence[dict], *, encoder_failed: set[int],
                  has_variants: bool) -> list[dict]:
    """The result entry per video. A video without frames, or one whose encoder failed (its file
    may be unplayable), is removed from `output_dir` and reported with zero frames. The encoder of a
    video without frames may fail on the empty input; that loses nothing and is not reported."""
    results = []
    for i, (name, report) in enumerate(zip(files, reports)):
        entry = {"file": name, "mode": i if has_variants else None, **report}
        if i in encoder_failed and entry["frames"] > 0:
            entry.update(frames=0, encoder_failed=True)
        if entry["frames"] == 0:
            (output_dir / name).unlink(missing_ok=True)
        results.append(entry)
    return results


def exit_code(results: Sequence[dict]) -> int:
    """0 when every video has frames or diverged before its first frame, else EXIT_NO_FRAMES."""
    written = all(video["frames"] > 0 or (video.get("diverged") is not None and not video.get("encoder_failed"))
                  for video in results)
    return 0 if written else EXIT_NO_FRAMES


def _load_yaml(path: Path) -> dict:
    """A config YAML written by the lab, with Python tags read as plain values."""
    import yaml

    class Loader(yaml.SafeLoader):
        pass

    def construct(loader: yaml.SafeLoader, suffix: str, node: yaml.Node) -> Any:
        if isinstance(node, yaml.SequenceNode):
            return loader.construct_sequence(node, deep=True)
        if isinstance(node, yaml.MappingNode):
            return loader.construct_mapping(node, deep=True)
        return loader.construct_scalar(node)

    Loader.add_multi_constructor("tag:yaml.org,2002:python/", construct)
    with path.open(encoding="utf-8") as f:
        data = yaml.load(f, Loader=Loader)  # noqa: S506 - a SafeLoader subclass
    return data if isinstance(data, dict) else {}


def _parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    own, play = (argv[:argv.index("--")], argv[argv.index("--") + 1:]) if "--" in argv else (argv, [])
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--episodes", type=int, required=True)
    parser.add_argument("--expect-env-yaml", type=Path, required=True)
    parser.add_argument("--bridge", type=Path, required=True)
    parser.add_argument("--task-hook", type=Path, default=None)
    parser.add_argument("--variants", nargs="+", default=None, help="one env and video `<name>.mp4` each")
    parser.add_argument("--same-start", action="store_true",
                        help="every env starts its k-th episode from the same state")
    parser.add_argument("--camera-eye", type=float, nargs=3, default=(3.0, 0.0, 1.5))
    parser.add_argument("--camera-lookat", type=float, nargs=3, default=(0.0, 0.0, 0.8))
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--added-key", action="append", default=[], metavar="PATH=JSON",
                        help="a key added since the run, set to this value (see the module doc)")
    args = parser.parse_args(own)
    try:
        args.added_keys = {path: json.loads(value) for path, value in (item.split("=", 1) for item in args.added_key)}
    except ValueError:
        parser.error(f"--added-key takes PATH=JSON, got {args.added_key}")
    if args.episodes < 1:
        parser.error("--episodes must be positive")
    if args.variants is not None and args.task_hook is None:
        parser.error("--variants needs --task-hook")
    return args, play


def _encoder(path: Path, width: int, height: int, fps: int) -> subprocess.Popen:
    return subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}",
         "-r", str(fps), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", str(path)],
        stdin=subprocess.PIPE)


def load_module(path: Path, role: str = "hook") -> ModuleType:
    """The Python file at `path` as a module named `render_play_bridge` (`role` "bridge") or
    `render_play_hook_<stem>`, so that a hook file named `bridge.py` cannot replace the bridge's
    entry in `sys.modules`; this script cannot import `tracker`, where these files live."""
    name = "render_play_bridge" if role == "bridge" else f"render_play_hook_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} cannot be loaded as a Python module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def camera_options(eye: Sequence[float], lookat: Sequence[float], width: int, height: int,
                   override: Mapping[str, Any] | None = None) -> dict:
    """The camera a bridge puts into the scene: `{"pos", "rot", "width", "height"}`. `override`, a
    task hook's `CAMERA`, replaces each of `eye`, `lookat`, `width`, `height` it gives."""
    options: dict[str, Any] = {"eye": eye, "lookat": lookat, "width": width, "height": height}
    unknown = sorted(set(override or {}) - set(CAMERA_KEYS))
    if unknown:
        raise ValueError(f"task hook CAMERA: unknown keys {unknown}; known are {list(CAMERA_KEYS)}")
    options.update(override or {})
    return {"pos": tuple(float(v) for v in options["eye"]), "rot": look_at_quat(options["eye"], options["lookat"]),
            "width": int(options["width"]), "height": int(options["height"])}


def main(argv: list[str] | None = None) -> int:
    args, play_argv = _parse_args(sys.argv[1:] if argv is None else argv)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    bridge = load_module(args.bridge, role="bridge")
    hook = load_module(args.task_hook) if args.task_hook is not None else None
    if args.variants and not callable(getattr(hook, "pin_envs", None)):
        raise SystemExit(f"--variants needs the task hook to define pin_envs(base_env, variants): {args.task_hook}")
    view = camera_options(args.camera_eye, args.camera_lookat, args.width, args.height, getattr(hook, "CAMERA", None))
    ignored_keys = getattr(hook, "IGNORED_CONFIG_KEYS", ())
    if not isinstance(ignored_keys, (list, tuple, set, frozenset)) or not all(isinstance(k, str) for k in ignored_keys):
        raise SystemExit(f"task hook IGNORED_CONFIG_KEYS must be a collection of dotted paths, got {ignored_keys!r}: "
                         f"{args.task_hook}")
    ignored = frozenset(ignored_keys)

    import torch

    results: list[dict] = []
    terminations: dict[str, list[str]] = {}
    not_compared: list[str] = []
    with bridge.configure(play_argv, view, args.output_dir) as configured:
        # The setup check: dump the built config the way training does, then compare like with like.
        with tempfile.TemporaryDirectory() as tmp:
            configured.dump_env_config(Path(tmp) / "built.yaml")
            built = _load_yaml(Path(tmp) / "built.yaml")
        saved = _load_yaml(args.expect_env_yaml)
        mismatches = config_mismatches(built, saved, ignored, args.added_keys)
        if mismatches:
            for line in mismatches:
                print(MISMATCH_PREFIX + line, flush=True)
            return EXIT_MISMATCH
        terminations = termination_differences(built, saved)
        not_compared = sections_not_compared(built, saved)

        created = bridge.create(configured)
        env, base, policy = created.env, created.base, created.policy
        policy_is_recurrent = getattr(policy, "is_recurrent", False)
        if args.same_start and getattr(base, "event_manager", None) is None:
            raise SystemExit("--same-start: the env has no event manager (a direct-workflow env without `events`), so "
                             "its envs cannot be reset alike; to render this task, set `[render] same_start = false` "
                             "in config.toml (it applies to every task)")

        num_envs = base.num_envs
        if not args.variants:
            if num_envs != 1:
                raise SystemExit(f"a run without variants is played with one env, got num_envs={num_envs}")
            files = [PLAY_VIDEO]
        else:
            if num_envs != len(args.variants):
                raise SystemExit(f"{len(args.variants)} variants need as many envs; got num_envs={num_envs}")
            hook.pin_envs(base, list(args.variants))  # env `i` plays variant `i`
            files = [f"{variant}.mp4" for variant in args.variants]

        if args.same_start:
            def save_rng() -> tuple:
                return torch.get_rng_state(), (torch.cuda.get_rng_state_all() if torch.cuda.is_available() else None)

            def restore_rng(state: tuple) -> None:
                torch.set_rng_state(state[0])
                if state[1] is not None:
                    torch.cuda.set_rng_state_all(state[1])

            base.event_manager.apply = same_start_apply(
                base.event_manager.apply, num_envs, configured.seed, set_seed=torch.manual_seed,
                env_index=lambda i: torch.tensor([i], device=base.device), rng_state=(save_rng, restore_rng))
            # The envs were reset once when they were created, each with its own random start: reset
            # them again, now alike. This is every env's episode 0.
            env.reset()

        obs = env.get_observations()
        camera = base.scene.sensors["render_cam"]
        camera_views = getattr(bridge, "camera_views", None)
        arrows = getattr(bridge, "arrows", None)
        fps = round(1.0 / base.step_dt)
        tracker = EpisodeTracker(num_envs, args.episodes, args.episodes * int(base.max_episode_length))
        encoders: list[subprocess.Popen | None] = [
            _encoder(args.output_dir / name, view["width"], view["height"], fps) for name in files]
        diverged = torch.zeros(num_envs, dtype=torch.bool, device=base.device)
        encoder_failed: set[int] = set()  # videos ffmpeg could not write, e.g. on a full disk

        def close_finished(recording: list[bool]) -> None:
            for i, encoder in enumerate(encoders):
                if encoder is not None and not recording[i]:
                    try:
                        encoder.stdin.close()
                    except OSError:  # ffmpeg is already gone
                        encoder_failed.add(i)
                    if encoder.wait() != 0:
                        encoder_failed.add(i)
                    encoders[i] = None

        try:
            while not tracker.finished():
                with torch.inference_mode():
                    actions = policy(obs)
                    bad = ~torch.isfinite(actions).flatten(1).all(dim=1)
                    for i in (bad & ~diverged).nonzero().flatten().tolist():
                        tracker.diverge(i)
                    diverged |= bad
                    if diverged.any():
                        # Only to keep the simulation alive for the other envs; none of this is recorded.
                        actions = actions.clone()
                        actions[diverged] = 0.0
                    recording = tracker.recording()
                    close_finished(recording)
                    obs, _, dones, _ = env.step(actions)
                    if policy_is_recurrent:
                        policy.reset(dones)
                    views = None if camera_views is None else camera_views(base)
                    if views is not None:
                        camera.set_world_poses_from_view(*views)
                    if any(recording):
                        frames = torch.as_tensor(camera.data.output["rgb"])[..., :3].contiguous().cpu().numpy()
                        if arrows is not None:
                            draw_arrows(frames, recording, arrows(base), camera)
                        for i, encoder in enumerate(encoders):
                            if encoder is not None and recording[i] and i not in encoder_failed:
                                try:
                                    encoder.stdin.write(frames[i].tobytes())
                                except OSError:  # ffmpeg died; the other videos go on
                                    encoder_failed.add(i)
                    tracker.step(dones.bool().tolist())
                    # A diverged env that was reset has finite observations again but stays cut.
        finally:
            try:
                close_finished([False] * num_envs)
            finally:
                env.close()

        results = video_results(args.output_dir, files, tracker.report(), encoder_failed=encoder_failed,
                                has_variants=bool(args.variants))

    print(RESULT_PREFIX + json.dumps({"videos": results, "terminations": terminations,
                                      "sections_not_compared": not_compared}), flush=True)
    return exit_code(results)


if __name__ == "__main__":
    sys.exit(main())
