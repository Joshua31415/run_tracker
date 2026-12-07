# The `isaaclab` profile

The default profile (`[lab] profile = "isaaclab"`, or no `[lab]` section). It assumes stock
IsaacLab and RSL-RL.

**What the bridge follows.** `bridge.py` mirrors `isaaclab_rl/entrypoints/backends/play_rsl_rl.py`
of an IsaacLab `develop` checkout (commit 81954d1e6): it builds
`OnPolicyRunner` or `DistillationRunner` directly, from `to_dict(agent_cfg)`. Upstream IsaacLab
releases (for example v3.0.0) add rsl_rl version handling to that file: a version check, migration
of deprecated agent-config fields and a runner factory. The bridge does none of that. Compare it
with the `play_rsl_rl.py` of your own IsaacLab and adapt it. For IsaacLab 2.x, which has no
`isaaclab_rl.entrypoints`, write your own profile.

**Not yet run against a simulator.** `bridge.py` is only tested with fake simulator modules. Expect
to fix it on the first real render.

## What it assumes

- Training commands name the task with `--task <name>` and set config overrides as
  `env.<key>=<value>` and `agent.<key>=<value>` tokens and IsaacLab's preset selectors
  `presets=<names>`, `physics=<name>` and `renderer=<name>`; all of these are replayed in their
  order. `visualizer=` is not: it picks an on-screen viewer. The `--physics <name>` spelling of a
  selector is not read either; write `physics=<name>`. The selector names are `preset_selectors` in
  `base.py`; a profile subclass can add its own.
- The boolean flags of stock IsaacLab 3.0 (`--headless`, `--video`, ...) take no value; any other
  `--flag` takes the next token, unless that token is an override or another `--flag`. The list is
  `flags_without_value` in `base.py`; add your own flags in a profile subclass.
- Direct-workflow envs: the setup check compares `decimation` and `sim.dt`, and skips the
  `commands`, `actions` and `observations` sections such an env does not have (`render.json` lists
  them as `sections_not_compared`). `same_start` needs the env's event manager, which a direct env
  only has with `events` in its config; for a task without one, set `[render] same_start = false`
  (see `docs/rendering.md`). Like the rest of the bridge, this is not yet tested with a real env.
- Play uses IsaacLab's own play arguments (`isaaclab_rl.entrypoints.backends.play_rsl_rl`).
  `--checkpoint` is a file path. `--train_env_cfg` is not honored: the recorder plays with the
  play-mode env config.
- `bridge.py` sets the simulator up the way IsaacLab's RSL-RL play backend does, adds one camera
  per env with IsaacLab's default camera renderer, and turns cameras on (`enable_cameras`), which
  the stock parser does only for `capture_env_sensors`.
- No task hooks: every task renders one video, `play.mp4`. Add hooks in a lab folder's `tasks/`
  (the guide is `docs/task-hooks.md`).
- No job launcher: a lab folder's profile adds its own (`docs/development.md`, "Add a job
  launcher"). Without a scheduler on a source, a run's training command has to
  come from `[render.experiments.<experiment>]` in `config.toml`.
- `[render] drop_overrides` and `[play] args` default to empty. Set them in `config.toml` if your
  play script cannot take training-only overrides, or needs `--viz`.

To adapt it to your lab, use a lab folder (`[lab] path`, see `docs/lab-folder.md`): put a copy
of `bridge.py` there and change it, and add a `profile.py` with a `Profile` subclass if your
training commands differ.
