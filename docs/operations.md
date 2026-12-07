# Running the tracker

How to open the dashboard, who can reach it, how to run it as a service or from a package, and how
to rebuild the index or restore the annotations.

## Open the dashboard

On the desktop: <http://localhost:8000>.

From another machine, open an SSH tunnel to the desktop, then open <http://localhost:8000> there:

```bash
ssh -N -L 8000:localhost:8000 <desktop>     # <desktop>: your ssh alias of the machine running the service
```

`-N` prints nothing and looks like it hangs. That is the tunnel working; stop it with Ctrl+C.
The tunnel must end on the server's port on your machine too (`8000:` above): the server refuses
changes from a page on another port (see below), unless that address is in `[server] dev_origins`.

`tracker url` prints the address to open. With `[server] token = true` it is the access link (see
below); open it once in each browser.

## Who can reach the dashboard

The server has no login. Four rules decide who can use it:

- **Loopback only.** The server listens on `127.0.0.1` only. `config.toml` rejects any
  `[server] host` other than `127.0.0.1` or `localhost`, so the tunnel is the only way in from
  another machine.
- **Host check.** The server answers only requests addressed to `localhost` or `127.0.0.1` (any
  port) and returns 400 "Invalid host header" for any other name, so a web page cannot reach it by
  pointing its own domain at your machine (DNS rebinding). Open it by one of those two names.
- **Origin check.** A request that changes something (anything but GET, HEAD and OPTIONS) sent by
  a page in the browser gets 403 "cross-site request refused" unless the page is the dashboard
  itself: `http://localhost:<port>` or `http://127.0.0.1:<port>`, with the server's `[server] port`.
  So a web page, also one served by another program on your machine, cannot start a sync or delete
  runs. Add other pages that may change things (the development server) to `[server] dev_origins`,
  e.g. `dev_origins = ["http://localhost:5173"]`. Requests without an `Origin` header (curl,
  scripts) pass.
- **Access token.** Anyone logged in to the machine can reach its loopback port. On a machine other
  people can log in to, set `[server] token = true` (the example config does). Then every `/api`
  request needs the token, and the dashboard shows "This dashboard needs its access link" until you
  open the link `tracker url` prints (`http://localhost:8000/?token=...`). Opening it sets a cookie
  for a year and drops the token from the address. Scripts send the header
  `Authorization: Bearer <token>` instead. The token is made on first use and kept in
  `<state_dir>/token`, readable by you only (the server warns when the file's mode is not 600).
  `tracker serve` logs only the plain address, since the service log may be readable by more
  accounts than the token file. The link and the address you open must use the same host name
  (`localhost`). To make a new token (and lock out every browser that has the old one), delete the
  file and restart the service, then run `tracker url`.

  The limit: a browser sends a cookie to every port of the host it belongs to. So with the token
  on, do not open pages that other users of the machine serve on `localhost` or `127.0.0.1` in the
  browser that holds the cookie: their server would receive your token. Opened through an ssh
  tunnel from your own computer, as above, this does not arise, since other users cannot serve
  pages on your computer. The cookie is named after the port (`tracker_token_<port>`), so two
  dashboards on one machine keep their own.

## The service

The dashboard runs as a systemd user service, `experiment-tracker`. It serves the dashboard and
runs the daily sync. When it starts, it updates the index, then runs the full sync if the last
scheduled one was missed (see [Sync](sync.md#sync)). With lingering on (`loginctl enable-linger`, see
[Install on a fresh machine](#install-on-a-fresh-machine)), it runs after a reboot without anyone
logging in.

```bash
systemctl --user status experiment-tracker
systemctl --user restart experiment-tracker
journalctl --user -u experiment-tracker -f      # the service's log
```

The log shows every request, one line per source for each sync (`INFO tracker.sync: sync of
cluster: ok`, or `WARNING tracker.sync: sync of cluster failed: <error>`), and the traceback of any
background job that failed. "Server status" in the dashboard shows the same without the lines of
GET requests that worked.

Restart the service after any change to `config.toml` or to the Python code. The frontend does
not need a restart (see [Development](development.md)). "Restart server…" in the "Server status"
panel (top right of the dashboard) asks first, then does the same as
`systemctl --user restart experiment-tracker` and reloads the page when the server is back. It
is refused while a sync, an index build or a render runs, and it is disabled when the server
was started by hand (`tracker serve` in a terminal) instead of as the service.

Stopping or restarting the service ends a sync that is running, with its `rsync` and `ssh`; the
next sync copies the rest. A render that the service started after a sync runs in its own
systemd scope and goes on. The restarted server does not follow it, so its new visualizations are
counted at the next index build (sync or service start). When systemd scopes do not work, the
render starts inside the service instead (a warning in the log says so), and a stop or restart
ends it. To stop a render the service started:

```bash
systemctl --user stop experiment-tracker-render.scope
```

### If the service does not start

After a restart, check `systemctl --user status experiment-tracker`. If it says `failed`, read the
log, fix the cause (often a mistake in `config.toml`), then start it again. A mistake in the config
is one line in the log, `tracker: <config file>: <setting>: <what is wrong>` (see
[Changing the config](configuration.md#changing-the-config)):

```bash
journalctl --user -u experiment-tracker -n 50
# fix the cause, then:
systemctl --user reset-failed experiment-tracker
systemctl --user start experiment-tracker
```

A crashing service is restarted every 10 seconds. systemd counts every start, manual restarts
included: after more than 4 starts within 60 seconds it gives up and leaves the service
`failed`. From then on, `start` and `restart` are refused ("Start request repeated too quickly")
until you run `systemctl --user reset-failed experiment-tracker`.

### Install on a fresh machine

Everything that differs between users is in the config file. A `config.toml` in the repo folder is
git-ignored; `config.example.toml` is the committed template. The repo can be anywhere. Only
`[paths] data_root` and a `[[sources]]` block per place runs come from are needed; every other
setting has a default.

```bash
cd <repo>
cp config.example.toml config.toml     # then edit the values marked CHANGE (paths, ssh host, lab folder)
source ~/.nvm/nvm.sh && nvm install    # installs the Node version in .nvmrc
npm --prefix frontend ci && npm --prefix frontend run build
deploy/install-service.sh              # uv from PATH; or UV=/path/to/uv deploy/install-service.sh
systemctl --user start experiment-tracker
loginctl enable-linger $USER           # keep it running after a reboot without a login
```

`deploy/experiment-tracker.service` is a template. `deploy/install-service.sh` fills in the
repo folder and the path of `uv`, writes the result to `~/.config/systemd/user/` and enables it.
After changing the template or moving the repo, run the script again and restart the service.

The service runs `tracker serve` in the repo folder (the unit's `WorkingDirectory`), so it reads
`config.toml` there, else `~/.config/experiment-tracker/config.toml` (the file `tracker init` writes;
see [The config file](configuration.md#the-config-file)). When both exist, it reads the one in the
repo folder. The service has the environment of your systemd user manager, not your shell's: a
`$TRACKER_CONFIG` set only in the shell does not reach it (set it in a file in
`~/.config/environment.d/` instead). `install-service.sh` warns when the service would find no
config, and when your shell's `$TRACKER_CONFIG` is one the service does not see.

### Install as a package

To run the dashboard without a checkout (for example on another person's machine), build a wheel
and install it with pip. The wheel holds the built frontend and the `code_snapshot` module, so the
machine it is installed on needs neither Node nor this repo:

```bash
cd <repo>
npm --prefix frontend ci && npm --prefix frontend run build   # the build refuses to run without it
uv build                                                       # writes dist/tracker-<version>-py3-none-any.whl
pip install dist/tracker-*.whl                                 # on the other machine, in a Python 3.12+ venv
tracker init                                                   # writes ~/.config/experiment-tracker/config.toml
# edit the values marked CHANGE in it, then:
tracker serve                                                  # logs the address; tracker url prints the access link
```

`tracker init` and where the commands look for the config: [The config file](configuration.md#the-config-file).

From a checkout, the server serves `frontend/dist/` of that checkout, wherever `config.toml` is.

## Rebuild the index

Not needed normally: the index is updated after each sync and at service start, and runs whose
files did not change are skipped. Rebuild it after removing a source, or if the index looks
wrong:

```bash
systemctl --user stop experiment-tracker
cd <repo> && uv run tracker index --rebuild
systemctl --user start experiment-tracker
systemctl --user status experiment-tracker     # check that it is `active (running)`
```

`--rebuild` deletes `index.db` and `scalars/` of the current version's folder (`index/v<N>/`)
and builds them again from the mirror, the local sources and the visualization folders
(`sync_state.json` stays). It refuses to run while the data disk is not mounted, and while a
server runs on the same `state_dir` ("a server is running on ...; stop it first"): that server
would keep showing the deleted index.

What is safe while the service runs, also from code updated on disk but not yet restarted:

- `tracker index`, `tracker sync` and `tracker render` never delete or change another version's
  index. When the code's index version changed, `index` and `sync` build the new version's folder
  next to the old one; `render` stops with `index is of another version; restart the service (or
  run "tracker index") first` and changes nothing.
- Only one sync or index build runs at a time: the service's and those of `tracker sync` and
  `tracker index` take the same lock (`state_dir/job.lock`). A command started while one runs
  stops with "another sync or index build is running" and exit code 1. While a command holds
  the lock, the dashboard shows a sync as running, "Sync now" answers that one is running, and a
  scheduled sync is skipped. The render after a sync does not hold this lock.
- Only the service (`tracker serve`) migrates `annotations.db`. When the code on disk is newer
  than the database, any other command stops with "annotations.db is of an older version ...;
  restart the service first" and changes nothing.
- One server per `state_dir`: a second `tracker serve` on the same folder stops with "another
  server is running on <state_dir>" (the first holds `state_dir/server.lock`).

So after updating the code, restart the service; until then the old code keeps running on its
own index. At its first start the new code builds its index (the run list fills up while it
runs; a catch-up sync waits until it is done), then removes what other versions left in `index/`:
the folders `v<N>` of other versions and the `index.db` and `scalars/` of code from before
versioned folders. Nothing else there is touched. An index of the current version that is
damaged is rebuilt at service start; `tracker index`, `tracker sync` and `tracker render` stop on
it and say to restart the service, or to stop it and run `tracker index --rebuild`. Without the
data disk the list stays empty until the disk is back and the next sync or index build runs. A
damaged scalar file of one run gives that run no curves and is written again at the next index
build.

## Restore annotations from a backup

Backups are in `~/.local/share/experiment-tracker/backups/`, named
`annotations-YYYYMMDD-HHMMSS.db`. One is written after each sync (scheduled, "Sync now" or
`uv run tracker sync`) when the annotations changed, by `uv run tracker backup`, and
automatically before a database migration (`...-pre-migration-N.db`). After each backup, the
oldest regular backups beyond the newest 30 are deleted (`[backups] keep` in `config.toml`; 0 keeps
all); `...-pre-migration-N.db` files and other files in the folder are never deleted.

```bash
systemctl --user stop experiment-tracker
cd ~/.local/share/experiment-tracker
# A leftover journal would be applied to the restored file; move it aside if there is one.
ls annotations.db-journal 2>/dev/null && mv annotations.db-journal annotations-before-restore.db-journal
cp annotations.db annotations-before-restore.db              # keep the current state
cp backups/annotations-20261118-070012.db annotations.db     # the backup you want
systemctl --user start experiment-tracker
systemctl --user status experiment-tracker                   # check that it is `active (running)`
```

Runs that the backup lists as deleted are deleted again, with the dates in the backup. The next
sync removes the files of those deleted more than `[trash] keep_days` (30) days before now. A run
whose files the backup lists as removed ("removed <date>" in "Deleted runs") loses its files at
the next sync whatever its age, if they are on disk again (it was restored and synced again since
that backup). Open "Deleted runs" and restore the ones to keep before that sync. The service runs
a sync at start when a scheduled sync was missed, so restore a backup on a day the 07:00 sync
already ran.

## Notes for installs from before 2026-12-07

Only for an install that ran older code of the tracker. A new install can skip this section.

### Visualizations (2026-12-07)

A run's videos and images are its visualizations. For an install that ran code from before:

- Build the frontend and restart the service at the same time
  (`npm --prefix frontend run build && systemctl --user restart experiment-tracker`). The API's
  names changed (`visualization_count`, `visualization_groups`, `GET /api/visualization`), so a
  page from before does not work with the new server, nor the new page with a server from before.
- Until that restart, the render a running server starts after a sync does nothing: the render
  command is the new code, finds no index of its version and stops with "restart the service ...
  first".
- The index has a new version (`index/v6/`): the first start builds it anew from the mirror and
  the local sources, then removes the one from before.
- Nothing under `data_root` moves or changes. The folder is still `videos/`, and `render.json`
  keeps its key `videos`, so rendered checkpoints stay up to date.
- A run page link with `tab=videos` opens the Overview, and a compare link's `video=` is not read:
  they are `tab=visualizations` and `visualization=`.
- A tool of your own that reads `/api/runs` or `/api/run` needs the new names.
- The header's summary of the last render is empty until the next render has run.

### Locks (2026-11-27)

The locks protect against code from this version on. A server running code from before them (its
index is directly in `index/`) takes no lock, so a `tracker sync` from newer code could run at the
same time as its sync, and a `tracker serve` of the newer code on the same `state_dir` would start
next to it and, after its build, delete that server's index files. Stop or restart the old service
before running `tracker sync`, `tracker index` or `tracker serve` from the new code.

### Sweep tree (2026-11-24)

- Until 2026-11-24 groups held runs. Annotations migration 005 turned the three groups of
  2026-11-18 into hand-set sweeps with the same
  names, runs and descriptions, at the top level. An old `?group=` link to one of them shows
  "The group no longer exists."
- Sweeps submitted before 2026-11-24 have no sweep description.
- Going back to code from before the sweep tree means restoring
  `backups/annotations-*-pre-migration-5.db` (older code refuses a schema-5 database; see
  [Restore annotations from a backup](#restore-annotations-from-a-backup)), which loses the
  annotation changes made since.

### `[render.modes]` (2026-11-20)

`[render.modes]` no longer exists: a config that has it does not load, and the message names the
folders of the active profile's hooks. Behavior modes are task hooks now (see
[Lab profiles and task hooks](rendering.md#lab-profiles-and-task-hooks)).

### Videos rendered before the iteration folders (2026-11-19)

Renders before 2026-11-19 wrote into the run's visualization folder itself, with one `render.json` there.
These are moved, not rendered again: the server start, every sync (`tracker sync`, "Sync now",
the scheduled ones) and every render first move each file that `render.json` lists into the
`iter_<N>/` folder of the checkpoint its entry names, and write its entry into that folder's
`render.json`. A recorded failure moves with them, to the folder of the checkpoint it names.

- The entry is written in the new folder before the file is renamed, and dropped from the old
  `render.json` after. If the move stops in the middle, each file is still in exactly one place
  and the next move goes on. The old `render.json` is removed once it lists nothing.
- Files the old `render.json` does not list stay where they are, as your own files. So do entries
  whose checkpoint name has no iteration, and entries that are not video files (`.mp4`, `.webm`) or
  name a folder: they stay listed in the old `render.json`.
- A file is never overwritten: if the `iter_<N>/` folder already has a file of that name, or a
  different entry for it, the file stays in the run's folder and is still listed in the old
  `render.json`.
- A run whose `render.json` cannot be read is not moved (a warning is logged).
- A sync while a render runs leaves the move to the render; the render does it at its start,
  under the render lock.
- If the move of one run fails (a file or folder cannot be read or written), the other runs are
  still moved. A sync logs the run and the error and goes on. A render does not render that run
  this time, so that nothing is rendered again: it shows as failed with "could not move its videos
  into iteration folders: ...", which is not counted as a failed render. If the visualization folders
  cannot be listed at all, the render stops before rendering anything.
