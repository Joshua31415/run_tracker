# Experiment tracker

A dashboard for browsing and comparing reinforcement-learning training runs (RSL-RL format). It
mirrors the runs from your cluster over ssh, reads local runs in place, and lets you tag, file into
sweeps, annotate and compare them, with their curves, configs and visualizations (videos and images).
It runs as a web server on one machine, which you open in a browser there or through an ssh tunnel.

## Requirements

- Linux. Other systems are untested.
- Python 3.12 or newer, and [uv](https://docs.astral.sh/uv/) to run it from a checkout.
- For cluster sources: `ssh` with key login (no password or passphrase prompt) and GNU `rsync` on
  this machine, and `rsync` on the cluster.
- systemd, only to run it as a service.
- Node (the version in `.nvmrc`), only to build the frontend from a checkout.

## Quickstart

From nothing to a dashboard of the runs in a folder on this machine. Run every command in the
checkout folder: `uv run` finds the tracker there.

1. Get the code and build the frontend:

   ```bash
   git clone <repo-url> experiment-tracker && cd experiment-tracker
   uv sync
   source ~/.nvm/nvm.sh && nvm install     # the Node version in .nvmrc (or install it another way)
   npm --prefix frontend ci && npm --prefix frontend run build
   ```

2. Write the config. This writes the example config to `~/.config/experiment-tracker/config.toml`
   (it never overwrites a file):

   ```bash
   uv run tracker init
   ```

3. Edit two values in that file:
   - `[paths] data_root`: a folder for the tracker's copies and visualizations, e.g. `"~/tracker-data"`.
   - `runs_path` of the `[[sources]]` block named `local`: the folder that holds your runs as
     `<experiment>/<run>/`, e.g. `"~/runs"`. For IsaacLab with rsl_rl that is `logs/rsl_rl` in your
     lab checkout.

4. Start the server:

   ```bash
   uv run tracker serve
   ```

   It logs ``open the dashboard at http://localhost:8000/ (run `tracker url` for the access link)``.

5. In another terminal, in the checkout folder, print the access link and open it in a browser on
   this machine:

   ```bash
   uv run tracker url      # http://localhost:8000/?token=...
   ```

   The example config sets `[server] token = true`, so each browser needs this link once (it sets
   a cookie). The server indexes the folder at start; pick a project on the left, or "All
   projects", to see its runs. Stop the server with Ctrl+C.

`[render]` and `[play]` in the example config do nothing for these runs until you set up rendering
([Rendering visualizations](docs/rendering.md)); remove them if you do not want it.

## Add a cluster source

The example config has a cluster source commented out: uncomment it (remove one `# ` per line)
and set its values, or add a block like this one per host the runs are copied from:

```toml
[[sources]]
name = "cluster"                   # part of every run ID; do not rename it once it has runs
kind = "ssh"
host = "<host>"                    # a host alias of ~/.ssh/config
runs_path = "/absolute/path/runs"  # on the host: holds <experiment>/<run>/; `ssh <host> pwd` shows your home
```

Check first that `ssh <host> true` works without a prompt: the tracker runs ssh with
`BatchMode=yes`. Restart the server, then click "Sync now" in the runs table, or wait for the daily
sync (07:00, `[sync] cron`). The sync copies each run with `rsync` into `data_root`, keeping only some
checkpoints (`[sync] checkpoint_every`); nothing on the host is ever changed.

- A host with two-factor login: set `[sync] own_ssh_connection = false` and share your own ssh
  connection ([Sync](docs/sync.md#sync)).
- Job states, job logs and the Cluster page need a job launcher for your scheduler
  (`scheduler = "<name>"`), which a lab folder adds; none is built in. See [Add a job
  launcher](docs/development.md#add-a-job-launcher). Without one, a run's status comes from its
  files alone.

All the keys of a source: [Changing the config](docs/configuration.md#changing-the-config).

## Run it as a service

A systemd user service keeps the dashboard running and runs the daily sync. From the checkout,
after building the frontend:

```bash
deploy/install-service.sh              # uv from PATH; or UV=/path/to/uv deploy/install-service.sh
systemctl --user start experiment-tracker
loginctl enable-linger $USER           # keep it running after a reboot without a login
```

The service runs `uv run tracker serve` in the checkout folder. It reads `config.toml` in that
folder if there is one, else `~/.config/experiment-tracker/config.toml` from `tracker init`. The
script warns when neither exists.

```bash
systemctl --user restart experiment-tracker     # after a change to the config or the code
journalctl --user -u experiment-tracker -f      # the service's log
```

If it does not start, the log names the problem:
[If the service does not start](docs/operations.md#if-the-service-does-not-start). To run it without a
checkout (a wheel with the frontend inside): [Install as a package](docs/operations.md#install-as-a-package).

## Who can reach the dashboard

The server has no login. It is meant for one user per install.

- It listens on `127.0.0.1` only and answers only requests addressed to `localhost` or
  `127.0.0.1`.
- From another computer, open an ssh tunnel on the same port, then open `http://localhost:8000`
  (or the `tracker url` link) there:

  ```bash
  ssh -N -L 8000:localhost:8000 <host>    # <host>: the machine the server runs on
  ```

- A web page of another site cannot change anything: a request that changes something must come
  from the dashboard's own address (`[server] dev_origins` adds others).
- Other users of the same machine can reach its loopback port. `[server] token = true` (set in the
  example config) makes every API request need a token that only you can read;
  `tracker url` prints the link that hands it to your browser.

The full rules, and what the token does not protect against:
[Who can reach the dashboard](docs/operations.md#who-can-reach-the-dashboard).

## Optional features

Each is off without its setting; the example config turns several on. The dashboard shows only what
the install has: for example, no render progress without `[render]`, no job log panel for a source
without a launcher.

| Feature | Turned on by | Details |
| --- | --- | --- |
| Runs copied from a host over ssh | a `[[sources]]` block with `kind = "ssh"` | [Sync](docs/sync.md) |
| Job states, job logs, sweeps from jobs, Cluster page | `scheduler` in an ssh source | [Run status](docs/sync.md#run-status), [Cluster page](docs/cluster.md) |
| Earlier checkpoints kept, not only the latest | `[sync] checkpoint_every` | [Sync](docs/sync.md#sync) |
| Syncs while a run trains | `[sync] running_interval_minutes` | [Sync](docs/sync.md#sync) |
| Access token | `[server] token = true` | [Who can reach the dashboard](docs/operations.md#who-can-reach-the-dashboard) |
| Sync only while a data disk is mounted | `[paths] require_mount` | [Where data lives](docs/configuration.md#where-data-lives) |
| Visualizations (videos, images) of each kept checkpoint, and evaluations | `[render]`; evaluations also need a task hook that names a script | [Rendering visualizations](docs/rendering.md) |
| "Run policy": play a checkpoint on the desktop | `[play]`, with `[render]` | [Run policy](docs/rendering.md#run-policy) |
| Run descriptions written by Claude | `[describe]` | [Run descriptions](docs/dashboard.md#run-descriptions) |
| Claude chat: ask about runs, submit sweeps with your approval | `[chat]` | [Claude chat](docs/chat.md) |
| Your lab's profile, task hooks, launchers, run formats | `[lab] path` | [The lab folder](docs/lab-folder.md) |
| Config keys the lab renamed or added | `[lab] key_changes` | [Runs table](docs/dashboard.md#runs-table) |
| The run's full code on its Code tab | no setting: the training script records it | [Code snapshots](docs/code-snapshots.md) |

## Status and limits

- Run folders must be laid out as `<runs_path>/<experiment>/<run>/` (or one level deeper). RSL-RL
  runs are read out of the box; another format needs an adapter
  ([Add a run format](docs/development.md#add-a-run-format)).
- The stock IsaacLab bridge that renders and plays policies (`[lab] profile = "isaaclab"`) has not
  been run against a simulator yet; expect to fix it on the first real render.
- No job launcher is built in: a lab writes one for its scheduler.

## The manual

| Page | What it covers |
| --- | --- |
| [Configuration](docs/configuration.md) | the config file and where it is looked for, every section, sources, where data lives, lab profiles |
| [Sync and run status](docs/sync.md) | the daily sync, syncs while runs train, ssh settings, kept checkpoints, run status |
| [Using the dashboard](docs/dashboard.md) | runs table, projects, sweeps, notes, run descriptions, curves, compare, deleting runs, visualizations |
| [Code snapshots](docs/code-snapshots.md) | the Code tab, and how a lab records each run's code |
| [Rendering visualizations](docs/rendering.md) | rendered videos and images, evaluations, "Run policy" |
| [Cluster page](docs/cluster.md) | your jobs in the queue and free GPUs |
| [Claude chat](docs/chat.md) | the chat panel, what runs without asking, approvals, cost and privacy |
| [The lab folder](docs/lab-folder.md) | your lab's profile, bridge and task hooks |
| [Task hooks](docs/task-hooks.md) | writing and testing a task hook: videos and images per run, evaluations, hooks that play their task |
| [Your lab's tools and Claude](docs/lab-tools.md) | takeaways over HTTP, rules for a submit skill, chat settings, the MCP endpoint |
| [Running the tracker](docs/operations.md) | opening the dashboard, the service, install as a package, rebuild the index, restore from a backup |
| [Development](docs/development.md) | tests and builds, adding a run format, a job launcher or a database migration |
