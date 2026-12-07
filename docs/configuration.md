# Configuration

All settings are in one TOML file. Only `[paths] data_root` and a `[[sources]]` block per place runs
come from are needed; every other setting has a default. `config.example.toml` lists the settings
with comments.

## The config file

`tracker init [PATH]` writes the example config to PATH (default:
`~/.config/experiment-tracker/config.toml`, or `$XDG_CONFIG_HOME/experiment-tracker/config.toml`),
creating the folder. It never overwrites a file. `tracker --version` prints the installed version.

Every `tracker` command reads the config from the first of these that applies:

1. `tracker --config PATH <command>` (before the command)
2. `$TRACKER_CONFIG`
3. `config.toml` in the folder it runs from, if there is one
4. `~/.config/experiment-tracker/config.toml` (`$XDG_CONFIG_HOME` if set)

The render the server starts after a sync reads the same file as the server (the command sets
`$TRACKER_CONFIG` to it for its child processes).

The service (`deploy/`) runs in the repo folder, so it reads `config.toml` there if there is one.
The rest of the manual calls the file `config.toml` wherever it is.

## Sections

| Section | What it sets | More |
| --- | --- | --- |
| `[paths]` | `data_root` (required), `state_dir`, `require_mount` | [Where data lives](#where-data-lives) |
| `[[sources]]` | one block per place runs come from | [Changing the config](#changing-the-config) |
| `[server]` | `host`, `port`, `token`, `dev_origins` | [Who can reach the dashboard](operations.md#who-can-reach-the-dashboard) |
| `[sync]` | the schedule, syncs while runs train, kept checkpoints, ssh options | [Sync](sync.md#sync) |
| `[status]` | when a run counts as running, how its job is found | [Run status](sync.md#run-status) |
| `[trash]` | days a deleted run's files stay | [Deleting runs](dashboard.md#deleting-runs) |
| `[backups]` | how many backups of `annotations.db` are kept | [Restore annotations from a backup](operations.md#restore-annotations-from-a-backup) |
| `[defaults]` | table columns, pinned curves and config keys left out of diffs, until changed in the UI | `config.example.toml` |
| `[lab]` | the lab profile, the lab folder, the lab's record of renamed config keys | [Lab profiles and task hooks](#lab-profiles-and-task-hooks), [Runs table](dashboard.md#runs-table) |
| `[render]` | rendered visualizations (videos, images) and evaluations; off without the section | [Rendering visualizations](rendering.md) |
| `[render.fix]` | Claude investigates renders that failed repeatedly and fixes them on a branch; off without the section | [Fixes by Claude](rendering.md#fixes-by-claude) |
| `[play]` | the "Run policy" button; off without the section | [Run policy](rendering.md#run-policy) |
| `[describe]` | run descriptions written by Claude; off without the section | [Run descriptions](dashboard.md#run-descriptions) |
| `[chat]` | the Claude chat panel; off without the section | [Claude chat](chat.md) |

## Changing the config

Edit `config.toml`, then `systemctl --user restart experiment-tracker`. Check
`systemctl --user status experiment-tracker`; if it is `failed`, read
`journalctl --user -u experiment-tracker -n 50` and fix the file before starting again (see
[If the service does not start](operations.md#if-the-service-does-not-start)).

The config is checked when it is read. Each mistake gives one line that names the setting, and
every `tracker` command exits with code 2:

```
tracker: /home/me/repo/config.toml: sync.runing_interval_minutes: unknown key; did you mean running_interval_minutes?
tracker: /home/me/repo/config.toml: sources[1].skip: expected a list of non-empty strings, got 'slurm'
```

A key the tracker does not know is refused (with the closest known key as a hint), and so is a
value of the wrong type (`port = "8000"`, `skip = "slurm"`). `sources[1]` is the first
`[[sources]]` block. Only the names under `[render.env]` and `[render.experiments.<name>]` are
free.

Sync schedule: `[sync] cron` takes a standard cron expression, read in local time. For example,
twice a day:

```toml
[sync]
cron = "0 7,19 * * *"
```

Add a source: add a `[[sources]]` block.

```toml
[[sources]]
name = "fantasia"                     # becomes part of run IDs and mirror folders; no "/"
kind = "ssh"                          # "ssh" (mirrored) or "local" (read in place)
adapter = "rslrl"                     # optional (default "rslrl"): run format (development.md); an unknown one is rejected
host = "fantasia"                     # ssh host alias (required for ssh sources)
runs_path = "/path/to/runs"           # contains <experiment>/<run>/ folders; absolute for ssh (`ssh <host> pwd` shows your home)
scheduler = "jobs"                    # optional, ssh sources only: the job launcher, from the lab folder (see Run status)
skip = ["logs"]                       # optional: folders under runs_path (or a group folder in it) that are not projects
# the scheduler's own settings, here those of the test lab's `jobs` launcher (tests/lab/launchers.py)
logs_path = "/path/to/runs/logs"      # folder of the job logs
scripts_path = "/path/to/jobs"        # folder of the job scripts (see Rendering visualizations)
```

Keys other than those above belong to the source's scheduler (its job launcher), which checks
them when the config loads. Without a `scheduler` they are refused ("needs a scheduler"), and a
key no launcher knows is refused as unknown, with the closest known key as a hint.

Runs one folder deeper, `<runs_path>/<group>/<experiment>/<run>/` (for example one group folder
per git branch, for jobs submitted from git worktrees): a folder under `runs_path` that holds no
runs is read as a group folder. The index finds such runs in any source, under the project
`<group>/<experiment>` (run ID `<source>/<group>/<experiment>/<run>`). Where their job logs and
scripts are is up to the launcher.

Do not rename a source once it has runs: the name is part of every run ID, so the runs would
lose their annotations.

Name the task of runs that have no scheduler job logs or scripts (for example local runs), so they
can be rendered (`overrides` is optional):

```toml
[render.experiments.my_experiment]   # <experiment> is the run's experiment folder name
task = "My-Task-v0"
overrides = ["env.some.key=1", "agent.seed=7"]
```

Removing a source from `config.toml` does not remove its runs from the index. They stay
listed until you rebuild the index.

## Where data lives

```
<data_root>/                                 [paths] data_root (e.g. on a data disk)
  runs/<source>/<experiment>/<run>/          mirror of the ssh sources (only some checkpoints, see Sync)
    code/                                    the run's code snapshot, if the lab records one (see Code)
  slurm/<source>/                            mirrored Slurm logs
  slurm_jobs/<source>.json                   how the Slurm jobs ended (from `sacct`)
  job_scripts/<source>/                      mirrored job scripts (`*.sbatch`)
  videos/<source>/<experiment>/<run>/        your own videos and images of a run (see Visualizations)
    iter_<N>/                                rendered videos and images of its checkpoint of iteration N, render.json, overview.json, eval.json

<state_dir>/                                 [paths] state_dir (default ~/.local/share/experiment-tracker)
  annotations.db                             tags, favorites, groups, hand-set sweeps, run and project notes, baselines, UI settings
  backups/                                   dated copies of annotations.db
  index/                                     sync_state.json
    v<N>/                                    the index of schema version N: index.db, scalars/
  job.lock, server.lock                      locks between tracker processes (see Rebuild the index)
  render_logs/                               output of the renders after a sync (see Rendered visualizations)
  play.json                                  the last "Run policy" playback (see Run policy)
  play_runs/<run>/                           folder of links each playback runs from
  play_logs/<run>.log                        output of each run's last playback
```

- A run's ID is `<source>/<experiment>/<run folder name>`, e.g.
  `cluster/my_experiment/2026-11-18_05-44-18_my-run`. Annotations are stored
  by this ID.
- The mirror keeps a few checkpoints per run (see [Sync](sync.md#sync)), about 18 MB per kept
  checkpoint: with `checkpoint_every = 2500`, three more per 10,000-iteration run than the latest
  alone.
- `annotations.db` is the only file that cannot be rebuilt. Everything in `index/` is a cache,
  except `sync_state.json`, which holds each source's last sync times and errors. Each version of
  the index has its own folder, so code of another version never touches the index a running
  server uses (see [Rebuild the index](operations.md#rebuild-the-index)).
- `local` sources (e.g. your lab's `logs/` folder on this computer) are read in place. Nothing is
  copied from them and nothing is written to them. They have no Slurm logs.
- With `require_mount` set (a data disk, e.g. NTFS), `state_dir` must not be on that disk (SQLite
  does not work reliably there): `config.toml` is rejected if `state_dir` is inside `data_root` or
  `require_mount`, or if `data_root` is not inside `require_mount`. Without `require_mount`, any
  two folders are fine.

## Lab profiles and task hooks

Two things describe how your lab trains and plays policies:

- A **lab profile** says how a training command names its task and overrides, and how to set up
  the simulator to play a checkpoint (its bridge, `bridge.py`). `[lab] profile` in `config.toml`
  picks a built-in one; the only one is `isaaclab` (stock IsaacLab and RSL-RL), the default. A
  lab with its own profile keeps it in its lab folder (`[lab] path`, see [The lab
  folder](lab-folder.md)). An unknown name fails when the config loads, and the message lists the
  known ones.
- A **task hook** is an optional Python file in a `tasks/` folder. It matches tasks by name and
  says which visualizations a run's render produces, for example one video per behavior mode. A task without a
  hook renders one video, `play.mp4`.

Your lab's own profile, bridge and task hooks go in a **lab folder** outside the tracker, named by
`[lab] path = "~/my-lab"`. Without a `profile.py` there, the folder's bridge and hooks are laid
over the built-in profile; with one, its `PROFILE` is your profile (with the folder's hooks, and its
`bridge.py` or else the stock IsaacLab one), and it can also bring its own job launchers and run
formats. How to set one up: [The lab folder](lab-folder.md). The
tracker reads the lab folder when the service starts and the hooks the first time it needs them:
restart the service after a change.

The same profile is used for "Run policy", where a hook's count of video variants sets the env count. The
launchers (`scheduler = "..."`) are those of the active profile; the built-in one has none. The dashboard says what "Run policy" plays in with the profile's `display_name` ("Isaac
Lab" for the built-in profile), and names a source's job system with its launcher's `label`
(e.g. "Slurm": the run page's "Slurm log"). What a source lacks is not shown: a source
without a launcher has no job log panel, and a run without reward terms no reward terms panel.
Start `config.toml` from `config.example.toml`, or from your lab folder's example config if it has
one.

`drop_overrides` and `[play] args` default to empty.

The hook interface, the import rule, how to test a hook and how to check it with a real render are
in [Task hooks](task-hooks.md). Details on rendering: [Rendering visualizations](rendering.md).
