# Rendering visualizations

`tracker render` plays each run's kept checkpoints in the lab's simulator and writes
visualizations into the dashboard's visualization folders, one folder per checkpoint. A
visualization is an MP4 video or a still image (PNG, JPEG or WebP). Playing a policy gives videos;
a [task hook that plays its task itself](task-hooks.md#hooks-that-play-their-task-themselves) can
also write images, for example a map of what a model generates.

## Rendered visualizations

With a `[render]` section in `config.toml`, the dashboard renders the visualizations itself: after each
sync it plays every kept checkpoint of each run in the lab and writes one video per variant of the
run's task (`play.mp4` for a task without a task hook; see [Lab profiles and task
hooks](#lab-profiles-and-task-hooks)) into that checkpoint's folder `iter_<N>/` in the run's
visualization folder (`render.json` there records what each file was made from). A variant whose
name ends in `.png`, `.jpg`, `.jpeg` or `.webp` is an image instead of a video. Images are
planned, checked, stored, counted and shown like videos; what is said about episodes, frames and
diverged videos below does not apply to them.

- With `same_start = true` (the default), all videos start alike: the k-th episode begins from
  the same state (robot pose and joints, object placement) in every video, and in every run rendered with the same
  `seed` and the same reset settings. The episodes still differ from one another (episode 2
  starts differently from episode 1). Set it to `false` for an independent random start per video.
  A task whose env has no event manager (a direct-workflow env without `events`) cannot start
  alike: its render stops and names `[render] same_start = false`.
- The kept checkpoints are the ones the mirror keeps (see [Sync](sync.md#sync)): the latest, and with
  `[sync] checkpoint_every = 2500` also 2500, 5000, 7500. Each is rendered on its own, the newest
  first. Render time grows with the number kept: 4 checkpoints per run take about 4 times as long
  as the latest alone, and the first render after setting `checkpoint_every` renders the earlier
  checkpoints of every run.
- A checkpoint is rendered when it has no visualizations yet, a video or image file is missing, or
  its render settings changed. Runs with status `running` are skipped with all their checkpoints.
  Visualizations of a checkpoint that is no longer kept stay in their folder; they are not rendered
  again and not deleted.
- A failed render keeps that checkpoint's old visualizations and is recorded in its `render.json`; the
  run's other checkpoints are still rendered. After `max_attempts` (default 2) failures with the
  same settings and lab commit that checkpoint is skipped as "failed before";
  `tracker render --force --run <text>` tries it again. A failure to write the files (for example
  a full disk) is not recorded: the next render tries the checkpoint again.
- The renderer only replaces or removes files that `render.json` lists, and only inside the
  checkpoint's `iter_<N>/` folder. A file you put in that folder under a name the renderer would
  use (`play.mp4`, `<variant>.mp4`, an image variant's name) makes that checkpoint's render fail
  until you move it.
- A sync that ends while a render runs (scheduled, "Sync now" or while runs train) does not
  start a second render: one more render is queued and starts when the running one has ended.
- Videos are played with the lab code checked out now. Termination terms that differ from the
  run's training are reported in the render output, not refused. The `commands`, `actions` and
  `observations` sections that a direct-workflow env does not have are left out of the setup check,
  and `render.json` notes it. Details: [Playback uses the lab's current code](#playback-uses-the-labs-current-code).
- The renderer needs the run's training command (task and config overrides). It takes it from
  the run's job, as the source's launcher reads it (its job log, else the job script the run was
  submitted with, both mirrored at every sync), else from `[render.experiments.<experiment>]` in
  `config.toml`. A run for which
  none of these exists is skipped as "no task known". With the `isaaclab` profile, IsaacLab's
  preset selectors (`presets=`, `physics=`, `renderer=`) are replayed with the `env.*` and `agent.*`
  overrides.
- The job script is the one Slurm says the run's job was submitted with; if Slurm does not know
  the job, the newest script for that run name written before the run started.
- Mirrored job scripts are kept when they disappear from the cluster (scratch is purged), so a
  run stays renderable once a sync has seen its script.
- The dashboard's header always shows the render's state: a progress bar while a render runs
  (checkpoints done of checkpoints to render, where a checkpoint's overview counts as one more to
  render, then, starting again, checkpoints done of checkpoints
  to evaluate; hover for a panel with the counts and the runs being rendered or evaluated), else "No
  render running" (hover for what the last render did). "Server status" has a line on it too. The runs table counts a run's new visualizations as soon as that run is done.
- Output of the render after a sync: `~/.local/share/experiment-tracker/render_logs/server-render.log`,
  one log per checkpoint next to it (`<run id>/iter_<N>.log`). Before a render starts, a
  `server-render.log` over 10 MB is moved to `server-render.log.1` (replacing an older one).

```bash
uv run tracker render --dry-run        # what would be rendered ("<run id> @ <checkpoint>: <reason>"), and why
uv run tracker render --run my-run     # only runs whose ID contains the text, all their kept checkpoints
uv run tracker render --force          # again, even when the visualizations are up to date
uv run tracker render --force-overview # make the overviews again (see "Overviews")
uv run tracker render --force-eval     # evaluate again what is already evaluated
```

## Which checkpoints

A run's kept checkpoints are its latest and those whose iteration is a multiple of
`[sync] checkpoint_every` (iteration 0 excluded): with 2500 and 10,000 iterations, 2500, 5000,
7500 and 9999. With `checkpoint_every = 0` (or not set) only the latest is kept. The sync keeps
these in the mirror; for a `local` source the same rule picks among the checkpoints it has.

Each kept checkpoint is rendered on its own, like the latest: same settings, same skip rules, same
failure memory, its own `iter_<N>/` folder. Within a run the newest checkpoint is rendered first.

- Render time grows with the number kept: 4 kept checkpoints per run make 4 jobs, about 4 times
  the time of "latest only" (most of a job is simulator startup, see Notes). The first render
  after setting `checkpoint_every` renders the earlier checkpoints of every finished run.
- Visualizations of a checkpoint that is no longer kept (for example after `checkpoint_every` changed and
  the sync removed the file) stay where they are. They are not rendered again and not deleted.

## What it does

- One job per run and kept checkpoint. A run whose task has a task hook that names variants gets
  one video `<variant>.mp4` per variant (one env per variant, rendered together); any other run
  gets `play.mp4`. A hook that plays its task itself can name image variants too (`map.png`). See
  "Task hooks" below.
- Each video shows N episodes back to back, at one frame per env step.
- The camera stands at `[render.camera]` relative to each env's origin. A lab's bridge can film
  otherwise, e.g. with a camera that follows each env's robot, or draw onto the frames
  ([The lab folder](lab-folder.md)).
- The run's task and config overrides come from its training command: from its job log, else
  the job script the run was submitted with (as the launcher reads them), else the
  `[render.experiments.<experiment>]` entry in `config.toml`. A run
  with none of these is skipped as "no task known". The overrides are the `env.*` and `agent.*`
  tokens and, in the `isaaclab` profile, IsaacLab's preset selectors `presets=`, `physics=` and
  `renderer=`, in their order.
- A task hook can name config keys whose value is taken from the run's saved config and added to
  those overrides (`REPLAYED_CONFIG_KEYS`), for settings whose default in the lab has changed
  since the run. A key the training command already set keeps that value.
- Before rendering, the env built for playback is checked against the run's saved
  `params/env.yaml` (see "Playback uses the lab's current code"). A mismatch fails the run and
  names the differing key.
- A checkpoint whose visualizations are current is skipped as "up to date". A checkpoint without any
  is rendered as "new checkpoint" when the run has visualizations of another checkpoint, else as "new".
  A checkpoint is rendered again when N, `seed` or `same_start` changed ("settings changed"), or
  when a video or image file is missing. A newer checkpoint goes into its own folder; the earlier
  one's visualizations stay.
- Runs that are still training are skipped, with all their checkpoints, until they finish
  (`skip_running`).
- A checkpoint whose render failed `max_attempts` times is skipped (see "Failed renders").

## Commands

```bash
uv run tracker render                 # everything that is not up to date
uv run tracker render --dry-run       # print the plan, render nothing
uv run tracker render --run my-run    # only runs whose ID contains the text, all their kept checkpoints
uv run tracker render --experiment my_experiment
uv run tracker render --episodes 5    # N for this call only
uv run tracker render --force         # also runs that are up to date
uv run tracker render --force-overview  # make again the overviews that are up to date or failed before (see "Overviews")
uv run tracker render --force-eval    # evaluate again what is already evaluated (see "Evaluations")
```

Each output line names the run and the checkpoint, e.g.
`cluster/exp/2026-11-18_23-14-55_my-run @ model_5000.pt: new checkpoint, task ..., 8 visualizations`
in `--dry-run`. A line about the whole run (for example "skipped, running") names the run only.
The summary line counts visualizations rendered and diverged videos, then checkpoints: `render: 24
visualizations rendered, 0 diverged, 3 up to date, 0 failed, 1 skipped`. There is no option to render a single checkpoint of a run.

`tracker sync` renders after the index step (`--no-render` to skip it). The server does the same
after a scheduled sync and after "Sync now", in a separate process. Set `after_sync = false` to
switch both off.

## Overviews

An overview is one more video or image of a checkpoint that the recorder cannot make, for example
all behavior modes next to each other in one video. A lab script of its own makes it. After the
renders, and before the evaluations, `tracker render` makes the overviews that are missing or out
of date.

- A task has overviews when its task hook names scripts for them (`OVERVIEW_SCRIPTS`, file name to
  lab script, see [Task hooks](task-hooks.md#overview-visualizations)). Only runs with variants get
  them: a run that renders one `play.mp4` has none.
- Every kept checkpoint of such a run gets each file once, with the task and the overrides its
  render uses and `[render] seed`. The checkpoints are those a render can be planned for, so a run
  that is still training (`skip_running`) or has no known task gets none.
- It is a pass of its own: a checkpoint whose videos are up to date gets only its overview script
  run, and its videos are not recorded again. An overview does not need the checkpoint's render
  to have succeeded, and a failed overview changes nothing about its videos.
- The script runs in the lab, in its own process, one checkpoint at a time, for at most
  `timeout_minutes`. It succeeds when it exits with code 0 and has written the file.
- The file goes into the checkpoint's `iter_<N>/` folder, next to the render's visualizations, and
  is listed, counted and shown like them, before the others. `overview.json` in that folder
  records what each overview was made from; `render.json` does not list it, and the renderer never
  touches it.
- An overview is made again when its file is missing, or when the checkpoint file, `seed`, the
  script's path or the run's overrides are not the ones it was made from. A changed hook, lab or
  script content does not make it again; `--force-overview` does, also together with `--run` or
  `--experiment`. `--force` (the renders) does not.
- A failed run of the script is recorded in `overview.json` and tried again at the next render;
  after `max_attempts` failures with the same checkpoint, seed, script path, overrides and lab
  commit it is skipped as "failed before". `--force-overview` tries it again. An earlier overview
  of the checkpoint is kept. A failure to place the file (for example a full disk) is not recorded.
- A file of an overview's name that `overview.json` does not list (put there by hand) is never
  overwritten: the overview fails with "... was not made by an overview script and would be
  overwritten; move or delete it", which is not counted as a failed attempt.
- While the lab has no file at a script's path, the run's overviews are skipped ("no overview
  script ...") and nothing is recorded. An overview the hook no longer names stays in its folder.

Output lines: `<run id> @ <checkpoint>: overview all_modes.mp4`, and the summary `overview: 12
visualizations rendered, 140 up to date, 0 failed, 0 skipped`. `--dry-run` lists the planned ones
as `<run id> @ <checkpoint>: overview all_modes.mp4, new, task ...` (the reason is "new", "new
checkpoint", "settings changed", "missing file" or "forced"). In the dashboard's render progress
an overview counts as one more checkpoint to render and one more visualization.

## Evaluations

After the visualizations and the overviews, `tracker render` evaluates checkpoints: the sync pipeline is
sync, index, render, overviews and evaluate, then index again.

- A task is evaluated when its task hook names an evaluation script of the lab
  (`EVALUATION_SCRIPT`, see [Task hooks](task-hooks.md)). Other tasks are only
  rendered.
- Every kept checkpoint of such a run is evaluated once, with the task and the overrides its
  render uses. The checkpoints are those a render can be planned for, so a run that is still
  training or has no known task is not evaluated either.
- The script runs in the lab, in its own process, after all renders and one checkpoint at a time.
  It writes a report; the hook picks the numbers of the report that are indexed.
- The result is `eval.json` in the checkpoint's `iter_<N>/` folder: the report, the picked
  numbers, and what they were made from.
- The index reads those numbers as curves named `Eval/<name>`, one point per evaluated
  checkpoint at its iteration. They work like training curves: as table columns, in the run
  page's curves and in Compare.
- A failed evaluation is recorded in `eval.json` and tried again at the next render; after
  `max_attempts` failures of the same checkpoint, hook and lab commit it is skipped.
  `--force-eval` tries it again. An earlier evaluation of the checkpoint is kept.
- A changed hook, lab or evaluation script does not evaluate a checkpoint again; `--force-eval`
  does, also together with `--run` or `--experiment`.

Output lines: `<run id> @ <checkpoint>: evaluated, 9 scalars`, and the summary
`eval: 12 checkpoints evaluated, 140 up to date, 0 failed, 0 skipped`. `--dry-run` lists the
planned evaluations as `<run id> @ <checkpoint>: evaluate, task ...`. The dashboard's render
progress goes on with the evaluations once the renders are done: "Evaluating 3 of 20 checkpoints",
with the run being evaluated in its hover panel. The runs table gets a run's `Eval/...` values as
soon as that run is evaluated.

## Settings

All in the `[render]` section of `config.toml`; removing the section switches rendering off.
The number of episodes per video is `episodes`. Changing it renders everything again on the
next render. `timeout_minutes` is per checkpoint (one play process), and `parallel_runs` is the
number of checkpoints rendered at the same time; two checkpoints of one run may be among them.

`same_start = true` (the default) starts every env's k-th episode from the same state (robot pose
and joints, object placement): the reset's random numbers depend only on `seed` and k, not on the
env. Videos of different variants, and of runs rendered with the same `seed` and reset settings,
can then be compared side by side. Episode 2 still starts differently from episode 1. With
`false`, each env gets its own random start.

`same_start` works through the env's event manager, which a direct-workflow env only has when its
config sets `events`. The render of a task whose env has none stops with a message that names
`[render] same_start = false`; that setting renders every task with its own random start. In a
direct-workflow env with `events`, only the reset events start alike; what the env's own reset
code (`_reset_idx`) draws still differs between envs.

`drop_overrides` lists prefixes of training-only config overrides (for example
`env.curriculum.`) that the play script cannot take. They are left out of the play command. The
default is none.

## Lab profiles and task hooks

`[lab] profile` (default `isaaclab`) selects a built-in lab profile, and `[lab] path` a lab folder
with your own (see [The lab folder](lab-folder.md)). The profile says how to read a training command and how to
set up the simulator (`bridge.py`, which `tracker/render_play.py` loads by path). A task hook in a
`tasks/` folder of the profile, matched by task name, names the visualizations of a run, for example one
video per behavior mode. A task without a hook renders one video, `play.mp4`. The `[lab]` settings and how
the profile is picked: [Lab profiles and task hooks](configuration.md#lab-profiles-and-task-hooks).

- The tracker passes the hook's file and the variant names to the recorder
  (`--task-hook`, `--variants`). Env `i` plays variant `i`.
- A hook that raises `ValueError`, names unusable variants (not a list of unique names matching
  `[A-Za-z0-9][A-Za-z0-9_.-]{0,63}`, one named `play`, or one ending in `.mp4` or `.webm`), or
  cannot be loaded skips the run, with the reason shown. So does an image variant (a name ending
  in `.png`, `.jpg`, `.jpeg` or `.webp`) of a hook that does not play its task itself: the recorder
  writes videos only. A task matched by two hooks skips the run too.
- `render.json` records the hook as `task_hook` and `task_hook_sha`. A changed hook file does not
  render existing visualizations again; `--force` does.
- The setup check skips the dotted paths in the hook's `IGNORED_CONFIG_KEYS`, and the hook's
  `CAMERA` replaces keys of `[render.camera]` for its task.
- A hook can be the play script of its task (`PLAYS_ITSELF`), for runs that are not policies of a
  lab task. The render runs the hook file instead of `render_play.py`; such a run needs no saved
  env config, and the setup check, `[render.camera]` and `same_start` do not apply to it. "Run
  policy" plays such a run through the hook as well. Only such a hook can render images next to
  its videos. Example: a generative motion prior, with videos of what it generates and a map of
  its samples.

How to write a hook: [Task hooks](task-hooks.md).

## Where things are

| What | Where |
| --- | --- |
| Rendered visualizations of the checkpoint of iteration N | `<data_root>/videos/<source>/<experiment>/<run>/iter_<N>/` (N as 6 digits, e.g. `iter_009999`) |
| What was rendered, from which checkpoint | `render.json` in the same `iter_<N>/` folder |
| Which overviews were made, from what | `overview.json` in the same `iter_<N>/` folder |
| The evaluation of that checkpoint | `eval.json` in the same `iter_<N>/` folder |
| Your own videos and images of the run | `<data_root>/videos/<source>/<experiment>/<run>/` itself |
| Log of the play process of a checkpoint | `<state_dir>/render_logs/<source>/<experiment>/<run>/iter_<N>.log` |
| Log of an overview script of a checkpoint | `<state_dir>/render_logs/<source>/<experiment>/<run>/iter_<N>.<file>.log`, e.g. `iter_009999.all_modes.mp4.log` |
| Log of the evaluation of a checkpoint | `<state_dir>/render_logs/<source>/<experiment>/<run>/iter_<N>.eval.log` |
| Log of renders started by the server | `<state_dir>/render_logs/server-render.log` |

The folder under `data_root` is named `videos`, and it holds the images too: the name is the one it
had when only videos were rendered, so that what was rendered then stays where it is.

## Diverged videos

If the policy outputs a non-finite action for an env (one variant), that video ends at that step and is
marked `diverged` in `render.json` (with the step and episode) and in the command's output. The
renderer never changes the policy's finite actions, so a video only shows what the policy did. A
diverged video counts as up to date; the same seed would diverge again.

A variant that diverges at step 0 has no frame, so it gets no file. Its entry in `render.json` has
`frames: 0` and `diverged`, the output says "no video for <variant>.mp4 (diverged at step 0)", and
the other videos and the images are kept. The run counts as up to date without that file.

## Failed renders

A checkpoint whose render fails (the play script crashes or times out, the setup does not match, a
video or image is missing) keeps its previous visualizations, and the run's other checkpoints are still rendered.
The failure is recorded under `failed` in the `render.json` of that checkpoint's `iter_<N>/`
folder: what was tried (checkpoint, `episodes`, `seed`, `same_start`, lab commit, `task_hook`, `task_hook_sha`,
the play overrides), the error, the number of attempts and the time. The checkpoint is tried again at the next render, up to
`max_attempts` (default 2) failures in a row with the same settings and lab commit. After that it
is skipped as "failed before: <error>" (also in `--dry-run`), and does not fail the command.
Changed settings, other play overrides (for example after an edit of the lab's record of renamed
and added keys, see below) or another lab commit try it again; so does `--force`. A record written
before the overrides were recorded counts as other overrides. A successful render
removes the record. An interrupted render (Ctrl-C or SIGTERM) is not counted, and neither is a
failure to write the files into the visualization folder (for example a full disk): the checkpoint fails
for this render only and is tried again at the next one.

A run whose files cannot be read while the render is planned (for example its visualization folder
cannot be listed) is not rendered this time: it shows as failed with "could not read its files: ...",
also in `--dry-run`, which is not counted as a failed render. The other runs are planned and rendered.

A failure that is not recorded as an attempt (a full disk, run files that cannot be read) is
tried again at every sync's render, the syncs while runs train included.

## Fixes by Claude

With a `[render.fix]` section in `config.toml`, Claude Code investigates the checkpoints that are
skipped as "failed before" and fixes the cause on a git branch. It never changes your checkouts:
you read what it found on the "Render fixes" page (header link) and apply a fix yourself.

```toml
[render.fix]                         # off without the section
claude = "~/.local/bin/claude"       # the Claude Code CLI; it uses its own login
model = "claude-opus-5-5"            # any --model value of the CLI
python_path = ["my_lab_package"]     # folders of the lab checkout its Python imports the lab code from
timeout_minutes = 60                 # per investigation
max_budget_usd = 10                  # per investigation (claude --max-budget-usd)
# tracker_repo = "~/experiment_tracking"   # default: the checkout the tracker runs from
```

- After each sync and index build (one follows every render), the server plans a render and
  takes the checkpoints it would skip as "failed before". They are grouped by their error, with
  paths and numbers left out, and the lab commit: one cause often fails many runs. Each group is
  investigated once, at most 3 per pass, one at a time.
- For a group, the tracker's checkout (`tracker_repo`) and the lab's (`[render] lab_dir`) each get
  a git worktree on a new branch `render-fix/<id>`, in `<state_dir>/render_fixes/<id>/`. The branch
  starts from a commit of the checkout as it is, with its uncommitted and untracked files, because
  the render used them. The checkout's own index, branch and files are not touched. Git submodules
  are not checked out in the worktrees: a cause inside one is described, not fixed.
- Claude may edit files only in the two worktrees. It may read the checkouts, the data folder and
  the render logs, run read-only git commands, and two scripts of the fix's folder:
  `try-render <run id> <checkpoint>` renders a failed checkpoint with the worktrees' code into
  `tries/` (`tracker render-try`, below), and `tracker-tests` runs the tracker's tests on its
  worktree. `python_path` names the folders of the lab checkout that the lab's Python imports the
  lab's code from (an editable install points into the checkout); `try-render` puts the worktree's
  copies first on `PYTHONPATH`, so the fixed code is the one that plays.
- When Claude is done, each worktree's changes are committed to its branch with Claude's commit
  message, and the worktrees are removed. A branch without changes is deleted. When the checkout's
  commit hooks refuse the commit (for example a hook that needs the submodules), it is committed
  without them and the page says what the hooks said.
- The record `fix.json` (with the prompt, Claude's output and the test renders in the same folder)
  holds the diagnosis, the cause, whether Claude verified the fix with a test render, the cost, and
  per branch the command that applies the fix to your checkout:
  `git -C <checkout> diff <base> <branch> | git -C <checkout> apply`. It works with uncommitted
  changes in the checkout, as long as the changed lines were not edited since.
- After you applied a fix: a committed change of the lab is a new lab commit, so the render tries
  the checkpoints again by itself. Otherwise (a tracker fix, or uncommitted lab changes) run
  `uv run tracker render --force --run <run>`; restart the service first after a tracker fix.
- A group is not investigated again, whatever the outcome, unless its investigation failed (the
  CLI was not found, timed out or gave no answer: tried again after 6 hours) or was interrupted
  (the server stopped meanwhile: tried again at the next pass). A new lab commit with the same
  error is a new group; its prompt includes the earlier diagnoses of that error.
- Claude runs with your Claude Code login. Each investigation costs at most `max_budget_usd`.

```bash
uv run tracker render-fix --dry-run    # the errors that would be investigated, with their checkpoints
uv run tracker render-fix              # one pass now, in the foreground (not while the server runs one)
uv run tracker render-try --run <run id> --checkpoint model_5000.pt --out /tmp/try \
    [--lab-dir DIR] [--lab-folder DIR] [--key-changes FILE] [--python-path DIR]
```

`tracker render-try` renders one kept checkpoint of one run as the render would plan it, into
`--out` (visualizations and `play.log`), with the lab checkout, the lab folder and the lab's record of key
changes replaced by the options. Nothing is placed in the visualization folders and no failure is recorded.

## Files in the visualization folder

The renderer writes only into the `iter_<N>/` folder of the checkpoint it renders. Files directly
in the run's visualization folder are yours: the renderer never changes them, and a name there never
blocks a render. The dashboard lists them as "Other visualizations". The rules below are per `iter_<N>/`
folder: a file in one checkpoint's folder never blocks the render of another.

Inside an `iter_<N>/` folder, `render.json` lists the videos and images the renderer made (all
under its key `videos`, which has kept its name). The renderer removes or overwrites only those:

- Files of an earlier plan are removed after the next render of the run, e.g. `play.mp4` once the
  run is rendered per variant, or `mode_07.mp4` when it now has fewer variants.
- A file with the name of a video or image to render that `render.json` does not list (put there by hand)
  is never overwritten: the run fails with "... was not made by a render and would be overwritten;
  move or delete it". This is not counted as a failed render.
- Other files (any name that is not a video or image of the plan) are left alone, a checkpoint's
  overviews among them (see "Overviews").
- If `render.json` cannot be read, the run's render fails and nothing in the folder is changed:
  repair the file, or delete it together with the rendered files.

## Playback uses the lab's current code

Renders use whatever is checked out in `lab_dir` at that moment, not the code the run was trained
with. `render.json` records the commit and whether there were uncommitted changes.

The env built for playback is compared with the run's saved `params/env.yaml` on the parts that
define the policy's inputs and outputs and the control rate: `decimation`, `sim.dt`, `commands`,
`actions`, and per observation group the ordered term names and `history_length`. A difference
there fails the run.

A direct-workflow env has no `commands`, `actions` or `observations` sections. A section that
neither config has is not compared, and the render goes on; `decimation` and `sim.dt` are still
compared. `render.json` lists such sections as `sections_not_compared`. An entry without that key
had every section compared, so videos rendered before it existed are not rendered again. A section
that only one of the configs has still fails the run. The `isaaclab` profile's bridge has not been
run against a simulator yet (see its README), with a direct-workflow env or any other.

Everything else follows the lab's current code and defaults, unless the run's training command
set it. A default that changed since a run was trained therefore changes its replay without a
warning, in the videos and in the evaluations. For a setting where that matters, the task's hook
names its config key in `REPLAYED_CONFIG_KEYS`: the run's saved value is then passed as an
override. Videos rendered before a key was added keep the setting they were rendered with until
they are rendered again (`--force`).

Keys the lab renamed or added since a run trained are taken from the lab's record, the file of
`[lab] key_changes` (uncommitted edits
and other worktrees count, as in the dashboard's diffs). A render, an evaluation and "Run policy"
replay the run with them:

- A training override of a renamed key is passed under its new name, so that a run trained before
  `agent.algorithm.mode_classifier.*` became `agent.algorithm.mode_reward_model.*` still plays.
- An added `env.*` key the run's saved config lacks is passed as an override with the value the
  record gives (the value runs from before had), where the run's config has the key's parent (a
  run without `env.commands.behavior_mode` gets no `env.commands.behavior_mode.mirrored_modes`).
  The setup check accepts such a key at exactly that value. Added `agent.*` keys are not passed:
  one section can hold different classes (`mode_reward_model` is a `ModeRepulsion` in some tasks),
  and a key set on a class without it fails when the model is built. They keep today's default.

The UI's own renamed and added keys (the "Renamed keys" and "Added keys" lists) are not used here:
they say which keys mean the same when runs are compared, not what the lab code calls them.

Termination terms are only reported, not refused: they change when an episode ends, not what the
policy sees or does. A term only one side has is stored in `render.json` as
`termination_differences` and noted in the run's output line, e.g.
`...: 8 visualizations (played with terminations the run was not trained with: <term>)`. It does not
make the visualizations out of date.

## Run policy

With a `[play]` section in `config.toml`, the run page has a "Run policy" button. It plays the
checkpoint chosen in the Visualizations panel (see [Visualizations](dashboard.md#visualizations)), the newest by default, on this computer
with the lab's own play script, in a window on the desktop's screen; nothing is shown in the
browser. The tooltip names the checkpoint; with an earlier one chosen, the button reads
"Run policy (iteration 7500)". The task and training overrides are found as for a render (Slurm
log, job script, `[render.experiments.<experiment>]`; `drop_overrides` applies), and the lab,
its Python and its extra environment come from `[render]`. Without `[render]`, "Run policy" is
off.

- The button is in the run page's header, left of "⋯". While a policy plays, a line under the
  header of every page names the run (a link to it), with "Stop".
- The window is the lab's viewer, chosen by `--viz` in `[play] args` (for example
  `["--viz", "newton_gl"]`; `[play] args` is empty by default). Without `--viz` the lab plays
  without a window.
- One playback at a time. "Stop" ends it; so does closing its window. A render may run at the
  same time.
- The button is disabled, with the reason as its tooltip, when the run has no checkpoint on this
  computer, no training command is known for it, or the server has no display. The display is
  read from your desktop login at each click, so log in at the desktop first.
- The lab's play script does not compare the lab's setup with the run's. When the last render
  of that checkpoint found termination terms that differ from training, the button's tooltip and
  the "Playing…" line say so; the playback is not refused.
- The playback gets a folder of links to the run's files,
  `~/.local/share/experiment-tracker/play_runs/<run>/`, made anew at each start: real folders,
  and a link for each file, except the played checkpoint, which is copied (so a sync that replaces
  a training run's latest checkpoint does not take it away). New files the play script writes
  land there, never in the run folder.
  A playback that overwrites a file the run folder already has, by the same name, writes into the
  run folder.
- Its output is in `~/.local/share/experiment-tracker/play_logs/<run>.log` (`<run>` is the run
  ID with `/` as `__`), overwritten at each start. When a playback ends with an error, the
  dashboard shows the last lines of it.
- Under the service, the playback runs in its own systemd scope and goes on when the service
  restarts. If a process of a playback outlives its window, the next "Run policy" stops it first.
  To stop it from a terminal:

```bash
systemctl --user stop experiment-tracker-play.scope
```

A server started by hand (`tracker serve`) stops a playback by ending its process group.

```toml
[play]                         # remove the section to switch "Run policy" off
script = "path/to/play.py"     # relative to [render] lab_dir
num_envs = 8                   # a run whose task hook names more videos (image variants do not count) plays with that many envs
args = ["--viz", "newton_gl"]  # extra arguments, none by default; --viz: the viewer (without it, no window)
```
