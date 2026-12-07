# Task hooks

This guide is for a coding agent adding a task hook to a lab. A lab's hooks live in the `tasks/`
folder of its lab folder (`[lab] path`, see [The lab folder](lab-folder.md)). A hook's file name
must differ from those of the built-in profile's hooks. Examples: the test lab's hooks in
`tests/lab/tasks/`, used below.

## What a hook is

By default a task renders one video, `play.mp4`, from one env. A task hook changes that for the
tasks it matches: it names the visualizations of a run (its variants), and says how the recorder
makes env `i` play variant `i`. Example: one video per behavior mode of a run. A variant is a
video, or, in a hook that plays its task itself, an image (see "Image variants").

A hook matches a task by name. Two hooks matching one task is an error: the run is skipped and the
message names both hooks (by module name). A hook file that cannot be loaded skips every run of that profile that
has a task, and the message names the file.

## The interface

A hook is one Python file with these module-level names:

| Name | Needed | Side | Meaning |
| --- | --- | --- | --- |
| `MATCH` | yes | tracker | A list of `fnmatch` patterns matched against the task name, e.g. `["Walk-Modes"]` or `["Walk-*"]`. A string is rejected. |
| `variants(config) -> list[str]` | yes | tracker | The names of the run's visualizations: a video `<name>.mp4` each, or an image for a name that ends in an image suffix (see "Image variants"). `config` is the run's flattened config (keys like `env.commands.mode.num_modes`). Return `[]` for one video, `play.mp4`. Raise `ValueError("reason")` to skip the run; the message is shown. |
| `pin_envs(base_env, variants)` | if `variants` ever returns names | render | Called after the env is created. Env `i` must play `variants[i]` in every episode. |
| `IGNORED_CONFIG_KEYS` | no | render | A list, tuple or set of dotted paths (a string is an error) that the setup check skips, with everything below each. It can name `decimation`, `sim.dt` (or `sim`), `commands`, `actions`, `observations`, `observations.<group>`, `observations.<group>.<term>` and `observations.<group>.history_length`, and keys below `commands` and `actions`. For settings that differ between the run and its render by design. |
| `REPLAYED_CONFIG_KEYS` | no | tracker | A list of flattened config keys (e.g. `env.scene.terrain.friction`; a string is an error). For each key the run's saved config has, `<key>=<its value>` is added to the overrides of the run's renders, evaluations and "Run policy", unless the training command already set the key. For settings whose default in the lab changed between runs. |
| `EVALUATION_SCRIPT` | no | tracker | Path, relative to the lab folder, of the lab's script that evaluates a checkpoint of the task (see "Evaluating checkpoints"). Needs `evaluation_scalars`. |
| `evaluation_scalars(report) -> dict[str, float]` | with `EVALUATION_SCRIPT` | tracker | The numbers of the script's report that are indexed. Names must match `[A-Za-z0-9][A-Za-z0-9_.-]{0,63}`, values must be finite numbers; anything else fails the evaluation. |
| `OVERVIEW_SCRIPTS` | no | tracker | A dict, file name to path of a lab script relative to the lab folder, e.g. `{"all_modes.mp4": "scripts/render_all_modes.py"}`: each script makes one more video or image of a checkpoint (see "Overview visualizations"). Not for a hook with `PLAYS_ITSELF`. |
| `CAMERA` | no | render | A dict that replaces keys of `[render.camera]` for this task: `eye`, `lookat`, `width`, `height`. Other keys are an error. |
| `PLAYS_ITSELF` | no | tracker | `True`: the hook file is also the play script of its task, for rendering and for "Run policy" (see "Hooks that play their task themselves"). `pin_envs`, `IGNORED_CONFIG_KEYS` and `CAMERA` are then not used. |

Variant names must match `[A-Za-z0-9][A-Za-z0-9_.-]{0,63}`, be unique, not be `play`, and not end
in `.mp4` or `.webm`. A video is `<variant>.mp4`. A bad list skips the run with "bad variants:
[...]".

## Image variants

A variant whose name ends in `.png`, `.jpg`, `.jpeg` or `.webp` (in any case) is a still image. Its
file is the variant's name itself: the variant `map_pca.png` is the file `map_pca.png`, where the
variant `neighbours_00` is the video `neighbours_00.mp4`. One `variants` list can name both:

```python
def variants(config):
    return ["neighbours_00", "neighbours_01", "map_pca.png"]
```

- Only a hook with `PLAYS_ITSELF = True` can name image variants, since the recorder of
  `render_play.py` writes one video per env. In any other hook they skip the run with "image
  variants need a task hook that plays its task itself: [...]".
- The name rules are those of every variant, the suffix included in the 64 characters.
- The hook writes the image under that name and reports it under `images` in its `RENDER_RESULT`
  line (see "Hooks that play their task themselves"). An image that is not reported, is missing
  or is empty fails the render with "no image was written for ...". There is no other check: no
  size limit, and the content is not looked at, so write a file browsers show as that type.
- From there an image goes the way of a video: `iter_<N>/` folder, `render.json` (its entry has
  no `frames`, `episodes_recorded` or `diverged`), the run's count in the runs table, and the run
  and compare pages, where it shows as a picture that opens at full size on a click. A missing
  image file renders the checkpoint again, like a missing video.
- An image variant is not an env: "Run policy" does not count it for `--num-envs`.

"Tracker side" means the code runs in the tracker's Python (planning, `tracker render --dry-run`,
"Run policy"). "Render side" means it runs in `tracker/render_play.py`, in the lab's Python and in
the simulator process. `pin_envs` is only called there, and only when `variants` named something.
The recorder checks that `pin_envs` exists before it starts the simulator.

## Hooks that play their task themselves

`render_play.py` and the lab's play script play a policy in an env the lab builds from the task
name. A run that is something else (a generative prior, say, that needs its own rollout script) gets
a hook with `PLAYS_ITSELF = True`. The hook file is then the one place that says how such a run is
executed. It is run in the lab folder, with the lab's Python and the `[render.env]` variables, in
two ways.

For a render, instead of `render_play.py`:

```
<lab python> <hook file> --output-dir D --checkpoint C --episodes N --seed S [--variants NAME ...]
```

The file must write `<variant>.mp4` for every video variant into `D` (`play.mp4` without variants)
and `<variant>` for every image variant, and print as its last line

```
RENDER_RESULT {"videos": [{"file": "<name>.mp4", "frames": <count>, "episodes_recorded": <count>, "diverged": null}, ...], "images": [{"file": "<name>.png"}, ...]}
```

with one entry per video and one per image. A video needs `frames` of at least 1. `images` is left out, or
empty, when there are none, and so is `videos` in a hook that only makes images. Exit code 0 means
every file was written. Everything it prints goes to the checkpoint's render log.

For "Run policy", instead of the lab's play script (`[play] script`):

```
<lab python> <hook file> --play --checkpoint C --num-envs N
```

It must open the lab's viewer and play until the window is closed or the process is stopped. `C`
is the checkpoint's copy in the playback's folder of links, `N` is `[play] num_envs`, or the number
of video variants when that is larger. `[play] args` and the run's training overrides belong to the lab's
play script and are not passed. The file should replace itself with the lab's process (`os.execv`)
rather than start it as a child.

Differences from other hooks:

- The run needs no saved env config (`params/env.yaml`), and no setup check is made.
- The task name is only a label that selects the hook. Runs get it from
  `[render.experiments.<experiment>]` in `config.toml`, since no training command names it.
- `[render.camera]`, `same_start` and the diverged-video handling are the hook's own business.

The worked example is the test lab's `prior.py`: for a render it writes one video per sample
count and one image, `sample_map.png`, and reports them; with `--play` it would open the lab's viewer. A real one calls the lab's own play
script and replaces itself with it (`os.execv`).

## Evaluating checkpoints

A hook with `EVALUATION_SCRIPT` has every kept checkpoint of its runs evaluated after the renders
(see "Evaluations" in `docs/rendering.md`). The tracker runs the script in the lab folder, with the
lab's Python and the `[render.env]` variables:

```
<lab python> <lab folder>/<EVALUATION_SCRIPT> --task T --checkpoint C --output F [override ...]
```

The overrides are the ones the run's render gets. The script must write its report, a JSON object,
to `F` and exit with code 0. `evaluation_scalars(report)` then picks the numbers to index; they
become the run's curves `Eval/<name>`, one point per evaluated checkpoint. The whole report is
kept in the checkpoint's `eval.json`.

The worked example is the test lab's `modes.py`: the lab's `scripts/evaluate_modes.py` reports how
the modes of a checkpoint differ, and the hook indexes the count of distinct gaits, the slowest
mode's speed and the separation per body part.

## Overview visualizations

The recorder makes one video per env, so it cannot make a video of all variants next to each
other, or a plot of them. A hook names a lab script for each such file:

```python
OVERVIEW_SCRIPTS = {"all_modes.mp4": "scripts/render_all_modes.py"}
```

Every kept checkpoint of the hook's runs that have variants (`variants` named at least one) then
gets each of these files, in a pass of its own after the renders (see "Overviews" in
`docs/rendering.md`). The tracker runs the script in the lab folder, with the lab's Python and the
`[render.env]` variables, once per checkpoint and file:

```
<lab python> <lab folder>/<script> --task T --checkpoint C --output F --seed S [override ...]
```

- `F` is the file to write: a path in a temporary folder that exists, with the declared file name
  (so a writer that picks its format by the suffix works). `S` is `[render] seed`. The overrides
  are the ones the run's render and evaluation get.
- Exit code 0 and a file with content at `F` mean success. The script prints what it likes (it
  goes to a log); there is no result line. `[render] timeout_minutes` holds for one run of it.
- A file name is `<name>.mp4` for a video or ends in an image suffix (`.png`, `.jpg`, `.jpeg`,
  `.webp`), with the name rules of a variant. It must not be `play.mp4` or the file of one of the
  run's variants; else the run's overviews are skipped with "bad overview files: [...]" (its
  renders go on).
- A hook with `PLAYS_ITSELF` cannot declare overview scripts (the hook file does not load): it
  writes such a file itself, as one more variant.
- While the lab has no file at a script's path, the run's overviews are skipped with "no overview
  script <path>" and no failed attempt is counted. The declaration is the switch: once the hook
  declares a script the lab has, the next render runs it for every kept checkpoint of the hook's
  runs.
- The dashboard lists a checkpoint's overviews before its other visualizations.

The worked example is the test lab's `modes.py`, with `all_modes.mp4`.

## The import rule

Module-level imports are the standard library only (numpy is allowed for the render side). Never
import `tracker`: the render script loads the same file by path in the lab's Python, which has no
`tracker`. Import `torch` and the simulator inside `pin_envs`.

## The worked example: `modes.py`

The test lab's hook (`tests/lab/tasks/modes.py`):

- `MATCH = ["Walk-Modes*"]`.
- `variants(config)` reads `env.commands.mode.num_modes`: `[]` when the key is absent,
  `ValueError("bad mode count")` when it is not an int of at least 1, else `mode_00`, `mode_01`, ...
- `IGNORED_CONFIG_KEYS = {"commands.mode.fixed_mode"}`: the recorder pins each mode itself, so a
  fixed mode in the built config is not a mismatch.
- `pin_envs(base_env, variants)` replaces the mode command's resample step so that env `i` holds
  mode `i` every time the command is resampled, and refuses (exit message) when the env count is
  not `len(variants)`.
- `OVERVIEW_SCRIPTS = {"all_modes.mp4": "scripts/render_all_modes.py"}`: one more video per
  checkpoint, of all modes next to each other, which a lab script makes.

## Adding a hook

1. Add `tasks/<name>.py` with `MATCH` and `variants` (and the rest if needed). The file name is the
   hook's name in `render.json`. A file whose name starts with `_` is not a hook; it is skipped.
2. Add tests (below). Run `uv run pytest -q`.
3. Check it end to end (below).

Restart the service after adding or changing a hook: the tracker loads hooks once and keeps them
for its lifetime.

A changed hook does not render existing visualizations again; `tracker render --force` does. `render.json`
records `task_hook` (the name) and `task_hook_sha` (the file's hash).

## Testing `variants`

Test `variants` against a fixture config in pytest. This is the pattern of `tests/test_task_hooks.py`, for tests in `<lab folder>/tests/`:

```python
from pathlib import Path

import pytest

from tracker.adapters import get_adapter
from tracker.profiles import get_profile, load_profile_file

LAB = Path(__file__).parents[1]
# As `[lab] path` loads the folder: its profile.py if it has one, else the folder over the built-in profile.
PROFILE = (load_profile_file(LAB / "profile.py") if (LAB / "profile.py").exists()
           else get_profile("isaaclab").with_lab_folder(LAB))
RUN = Path(__file__).parent / "fixtures" / "runs" / "my_task" / "2026-10-09_13-32-35"  # a saved run


def test_my_task_variants(tmp_path):
    hook = PROFILE.task_hook("My-Task-Name")  # also tests MATCH
    assert hook.name == "my_task"
    assert hook.variants(get_adapter("rslrl").load_config(RUN)) == ["left", "right"]
    assert hook.variants({}) == []  # no setting: one play.mp4


def test_my_task_rejects_a_bad_setting():
    hook = PROFILE.task_hook("My-Task-Name")
    with pytest.raises(ValueError, match="bad count"):
        hook.variants({"env.my.count": 0})
```

To test `pin_envs` without a simulator, load the file with `tracker.render_play.load_module`, put a
fake `torch` into `sys.modules` (`monkeypatch.setitem`), and pass a fake env built from
`types.SimpleNamespace`; see `test_a_hook_pins_env_i_to_mode_i` in `tests/test_task_hooks.py`.

## End-to-end check

`pin_envs` only runs in the simulator, so check it once with a real render. Use a scratch config,
never your real `config.toml`: copy `config.example.toml` (or your lab's) to a scratch file,
point `data_root` and `state_dir` at scratch folders, and set `$TRACKER_CONFIG` to it.

```bash
TRACKER_CONFIG=/path/to/scratch.toml uv run tracker render --dry-run --run <run id>   # the plan counts the visualizations
TRACKER_CONFIG=/path/to/scratch.toml uv run tracker render --run <run id> --force
```

Check that the output counts one visualization per variant, that each one shows what its name says (for
`modes`: mode `i` in video `i`), and that `render.json` in the checkpoint's `iter_<N>/`
folder has `task_hook` and `task_hook_sha`. Do not run `tracker` commands with the real config
from a working tree that differs from the running service: a newer tree can change the live index.
