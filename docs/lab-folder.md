# The lab folder

A lab folder holds what is specific to your lab: how your training commands look, how to set up
your simulator for a render, which visualizations (videos, images) a task gets, how your jobs are submitted and how your
run folders are laid out. It lives outside the tracker's package, so updating the tracker leaves it
alone. Name it in `config.toml`:

```toml
[lab]
path = "~/my-lab"
```

It is not the lab checkout of `[render] lab_dir` (the code your policies train with); keep it
anywhere, for example in your own repository.

## Layout

Every file is optional:

```
~/my-lab/
├── profile.py      # PROFILE: your lab profile (a subclass of tracker.profiles.Profile)
├── bridge.py       # the simulator side of the render script
└── tasks/          # task hooks, one file per hook
    └── walk.py
```

What the tracker uses:

- **With `profile.py`**, its `PROFILE` is the active profile, with the folder's `bridge.py`, or the
  stock IsaacLab bridge when the folder has none, and only the folder's task hooks (`tasks/`).
  `[lab] profile` may be left out; if given, it must be the `name` of that profile.
- **Without `profile.py`**, the active profile is the built-in one named by `[lab] profile`
  (`isaaclab` when not set), with the folder laid over it: the folder's `bridge.py` if it has one,
  else the built-in bridge; the folder's task hooks, then the built-in profile's.

A task hook is known by its file name, so a hook in the folder may not have the name of a built-in
hook. If it does, the config does not load and the message names both files.

## A profile

`profile.py` runs in the tracker's Python, so it may import `tracker`. The folder is imported as a
package (it needs no `__init__.py`), so `profile.py` may import the folder's other modules with
relative imports, such as `from .launchers import MyLauncher`; the tracker reads them all again
when the config loads again. It sets `PROFILE` to an instance of a `Profile` subclass, made with
the folder it is in. The smallest useful one adds the boolean
flags of your training script, so that a flag such as `--fast` does not swallow the override that
follows it (it renders with the stock IsaacLab bridge):

```python
from pathlib import Path

from tracker.profiles import Profile


class MyLab(Profile):
    name = "mylab"
    flags_without_value = Profile.flags_without_value | {"--fast", "--log"}


PROFILE = MyLab(Path(__file__).parent)
```

A profile may also override `parse_train_command`, `play_command` and `run_policy_command`
(`src/tracker/profiles/base.py` describes each), and bring its own job launchers and run formats:

- `launchers()` returns `{name: launcher}`; a source uses one with `scheduler = "<name>"`. A
  launcher implements `Launcher` (`src/tracker/launchers/base.py`): `name`, `sync_steps`,
  `read_jobs` and `running_check` are required; `cluster_query` (the Cluster page), `label`,
  `job_logs`, `sweeps_from_jobs`, `option_keys` and `check_options` are optional. Its own keys of
  a `[[sources]]` block, if any, are listed in `option_keys` and checked by `check_options` (see
  [Add a job launcher](development.md#add-a-job-launcher)).
- `adapters()` returns `{name: adapter}`; a source uses one with `adapter = "<name>"`. An adapter
  is a subclass of `RunFormatAdapter` (`src/tracker/adapters/base.py`); see
  [Add a run format](development.md#add-a-run-format).

Two more settings change the chat panel (see [Claude chat](chat.md)):

- `chat_prompt`: lines the chat's Claude gets after the dashboard's own instructions, for example
  which skill of your lab checkout describes how to submit jobs.
- `approve_all_bash(command)`: whether the approval card offers "approve all like this" for a Bash
  command, and what one approval covers (a `tracker.chat.approvals.BashApproval` with a key and a
  label). Two commands with the same key are approved alike. Without it every Bash command is asked
  about each time. The chat asks only about commands without chaining, redirects, expansions or
  escapes, made of a small set of safe characters; give a key only to commands whose later variants
  are as safe as the one approved, such as your job submission tool with the same options.

A source may name the built-in launchers and adapters and those of the active profile. An unknown
name fails when the config loads, and the message lists the known ones.
The dict keys must be the objects' own `name`s. The config load calls `adapters()` and
`launchers()` and checks this, that every adapter is a `RunFormatAdapter` (one that sets
`checkpoint_glob` must also override `checkpoint_iteration`), and that every launcher has the
required methods; a mistake, or an error raised in them, fails with a message that names
`profile.py`.

## A task hook

A task hook says which visualizations a run of a task gets, for example one video per behavior mode. A task
without a hook gets one video, `play.mp4`. This hook gives every run of the tasks named
`Walk-...` two videos, `slow.mp4` and `fast.mp4`:

```python
"""Two videos for every walking task: one env walks slowly, the other fast."""

MATCH = ["Walk-*"]


def variants(config):
    return ["slow", "fast"]


def pin_envs(base_env, variants):
    """Make env i play variants[i]: called by the render script once the env exists."""
    ...
```

Hook files import only the standard library at module level: the render script loads them in the
lab's Python, which has no `tracker`. Import `torch` and the simulator inside `pin_envs`. The full
interface (`IGNORED_CONFIG_KEYS`, `CAMERA`, `REPLAYED_CONFIG_KEYS`, evaluations, hooks that play
their task themselves) and how to test a hook are in [Task hooks](task-hooks.md).

## A bridge

The bridge sets up your simulator for the render script (`tracker/render_play.py`), which runs it
in the lab's Python. Without a `bridge.py` in the lab folder, the stock IsaacLab bridge is used. If
your simulator setup differs, start from a copy of that bridge and adapt it to your lab. In the
tracker's checkout:

```
cp "$(uv run python -c 'from tracker.profiles import get_profile; print(get_profile("isaaclab").bridge)')" ~/my-lab/bridge.py
```

(With the tracker installed as a package, use the Python it is installed in instead of
`uv run python`.) The docstring at the top of the file describes the interface (`configure` and
`create`) and what the IsaacLab version assumes; `src/tracker/profiles/isaaclab/README.md` has
more. Like hook files, the bridge imports only the standard library at module level.

With `[render]` set, the active profile's bridge must be valid Python, or the config does not load.

## When changes take effect

The tracker reads `profile.py` and checks the bridge when the service starts, and reads the task
hooks once, the first time it needs them. After you change any file in the lab folder, restart the
service:

```
systemctl --user restart experiment-tracker
```

A changed hook does not render existing visualizations again; `tracker render --force` does.

## Errors

The config does not load, and the message names the file, when:

- `[lab] path` is not a folder;
- `profile.py` fails to import, has no `PROFILE`, or its `PROFILE` is not a `Profile`;
- `[lab] profile` is not the name of the `PROFILE` in `profile.py`;
- two task hooks have the same file name;
- with `[render]`: the bridge cannot be read or is not valid Python.

A task hook that cannot be loaded does not stop the service: every run with a task is skipped by
the render, and the message names the file.
