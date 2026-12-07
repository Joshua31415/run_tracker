# Development

Python runs through uv; Node through nvm (`source ~/.nvm/nvm.sh` in each new shell, version in
`.nvmrc`). Node is only needed to build the frontend, not to serve it.

```bash
uv run pytest                          # Python tests of the core
uv run pytest -c pyproject.toml --rootdir . <lab folder>/tests   # a lab folder's tests, with the core's fixtures
source ~/.nvm/nvm.sh
nvm install                            # the Node version in .nvmrc (first time on a machine)
npm --prefix frontend ci               # install the frontend's packages (first time, or after package-lock.json changes)
npm --prefix frontend test             # frontend tests
npm --prefix frontend run build        # build into frontend/dist/
```

Before a commit, also check the frontend's types and lint (run in `frontend/`):
`npx tsc --noEmit -p tsconfig.app.json` and `npm run lint`.

- After a frontend change: build, then reload the browser. The server reads `frontend/dist/` on
  each request, so no restart is needed.
- `npm --prefix frontend run dev` serves the frontend with hot reload at <http://localhost:5173> and
  passes `/api` to the running server (`TRACKER_PORT` when its port is not 8000). The server
  refuses changes from that page until you add its origin to `config.toml` and restart:
  `[server] dev_origins = ["http://localhost:5173"]`. With `[server] token = true`, open the link
  of `tracker url` once in the same browser: the cookie it sets is not bound to a port, so the dev
  server's requests carry it too.
- After a Python or `config.toml` change: `systemctl --user restart experiment-tracker`, then
  check `systemctl --user status experiment-tracker` (see
  [If the service does not start](operations.md#if-the-service-does-not-start)).

## Add a run format

A run format tells the tracker how to read a run folder. Run-format knowledge lives only in the
adapters: the built-in one, `rslrl` (IsaacLab with rsl_rl, `src/tracker/adapters/rslrl.py`), and
those of your lab folder.

The tracker fixes where run folders are: `<runs_path>/<experiment>/<run>/`, or one level deeper,
`<runs_path>/<group>/<experiment>/<run>/`. An adapter only says which of those folders are runs
and what is in them. Other layouts are not supported.

An adapter is a subclass of `RunFormatAdapter` (`src/tracker/adapters/base.py`, which describes
each member). It must set `name` and implement three methods:

- `is_run_dir(path)`: whether a folder is a run of this format;
- `load_config(run_dir)`: the run's config as a flat dict with dotted keys (`flatten` helps);
- `read_scalars(run_dir)`: the logged series by tag.

Everything else has a default that means "this format has none", so a format adds only what it
has:

| Member | Default |
|---|---|
| `parse_dir_name` | no start time in the folder name; the run name is the folder name |
| `max_iterations`, `reached_end` | unknown, so a run is never `finished` from its files alone |
| `last_iteration` | the highest step of any series |
| `fingerprint`, `events_mtime` | the sizes and times of all files in the run folder |
| `reward_terms`, `logged_git_diffs` | none |
| `saved_env_config` | none: runs are rendered only by a task hook that plays the task itself |
| `checkpoint_glob`, `checkpoint_iteration` | none: the sync copies every file; nothing is rendered or played |
| `default_diff_ignore_keys`, `default_table_columns`, `default_pinned_curves` | empty (see below) |

`checkpoint_glob` is a pattern relative to the run folder and may name a subfolder, for example
`"checkpoints/agent_*.pt"`; `checkpoint_iteration(file_name)` reads the iteration from a
checkpoint's file name. A checkpoint's name must be unique within its run. A format that sets
`checkpoint_glob` must override `checkpoint_iteration` (the default finds no checkpoint); the
config refuses a lab's format that does not.

The `default_*` lists are the values of the `[defaults]` keys that `config.toml` does not set:
those of all sources' formats, in source order (RSL-RL's when there is no source).

To add a format:

1. Put the subclass in your lab folder's `profile.py` and return it from the profile's
   `adapters()` ([The lab folder](lab-folder.md)). `tests/test_adapter_seam.py` has a
   small complete example. (A format for everyone goes into `src/tracker/adapters/` instead,
   registered in `_adapters` in `base.py`.)
2. Use its name as `adapter = "..."` in the source's `[[sources]]` block, restart the
   service, and check `systemctl --user status experiment-tracker`: an adapter name that is not
   known makes `config.toml` fail to load, so the service does not start.

## Add a job launcher

Knowledge of how jobs are submitted (log file names and their `[hpc]` lines, job scripts,
`sacct`) lives in the lab profiles: a launcher is a class that implements `Launcher`
(`src/tracker/launchers/base.py`), and a profile lists its launchers in `Profile.launchers()`.
None is built in; the test lab's `jobs` (`tests/lab/launchers.py`) is an example. To support a
scheduler:

1. Add a file with a class that implements `Launcher` (`tests/lab/launchers.py` is a short
   example) to the lab folder of the profile that uses it. Give it a unique `name`. Three methods are required (the config
   refuses a lab's launcher without them):
   `sync_steps` lists what the sync fetches after the runs: folders to mirror and read-only
   commands whose output is saved. `read_jobs` returns the source's mirrored job files, which
   find a run's job, its training commands and its log tail. `running_check` gives a read-only
   command and how to read its output to tell whether a job runs now (for
   `[sync] running_interval_minutes`). The rest is optional.
   `cluster_query` gives the read-only commands for the Cluster page (the queue, free GPUs,
   the share) and how to read their output; left out, or returning None, the source has no
   Cluster page.
   If it needs settings of its own in the source's `[[sources]]` block (e.g. remote folders),
   list their keys in `option_keys` and check their values in `check_options(source_name, kind,
   options)`: raise `ValueError` with a message that starts with `source '<name>': ` and names
   the key, and return the options to keep (or None to keep them as given). The launcher finds
   them in `src.launcher_options`. Without the two, a launcher takes no keys of its own. Keep the
   folders it mirrors under the data root in the launcher too (as `logs_root` and
   `scripts_root` in `tests/lab/launchers.py` do). Three optional attributes change only what
   the dashboard shows: `label` (its name for the job system, e.g. "Slurm"; default: `name`),
   `job_logs` (false: no job log panel; default true) and `sweeps_from_jobs` (true when `sweep`
   reads the sweep from the job; default false).
2. Return it from that profile's `launchers()` ([The lab folder](lab-folder.md)). A lab folder's
   launchers are known while its profile is active.
3. Use that name as `scheduler = "..."` in the source's `[[sources]]` block, restart the
   service, and check `systemctl --user status experiment-tracker`: a scheduler name that is not
   registered makes `config.toml` fail to load, so the service does not start.

A source without `scheduler` has no launcher: no job logs, job states or job scripts. Its status
comes from the run's files alone.

## Add a database migration

The annotation schema is versioned with SQLite's `user_version`.

1. Add `src/tracker/migrations/NNN_<what>.sql` with the next number (`002_...`, `003_...`; no
   gaps). Do not put `BEGIN` or `COMMIT` in it: each file runs in its own transaction.
2. Restart the service. The migration runs when the server opens `annotations.db`, after a
   backup to `backups/annotations-...-pre-migration-N.db`; no other `tracker` command migrates
   (each stops with "annotations.db is of an older version ...; restart the service first"). If
   the migration fails, the database stays at the last migration that succeeded and the service
   does not start. Check
   `systemctl --user status experiment-tracker`; if it is `failed`, read
   `journalctl --user -u experiment-tracker -n 50` and fix the file before starting again (see
   [If the service does not start](operations.md#if-the-service-does-not-start)). Each start attempt writes
   another pre-migration backup.

Code older than the database's version refuses to open it.
