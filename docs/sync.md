# Sync and run status

How the tracker copies runs from ssh sources, reads local ones, and tells what state a run is in.

## Sync

- Runs every day at 07:00 (`[sync] cron = "0 7 * * *"`, local time), and when you click
  "Sync now" in the runs table. If the service was not running at 07:00 (desktop off, service
  stopped), it syncs when it next starts: at startup it runs the full sync when no ssh source
  was synced since the last scheduled time, and only updates the index otherwise.
- A sync that fails for an ssh source (for example right after a reboot, before the network or
  VPN is up) is tried again on its own: after 1, 2, 5, 15 and 30 minutes, then every hour, until
  it works. This covers the scheduled sync and the one at service start. A failed "Sync now" is
  not retried when the last scheduled sync of that source worked.
- While a run trains, it also syncs every 10 minutes, counted from the end of the last sync
  (`[sync] running_interval_minutes = 10`; 0 or absent: off; at least 2), so a sync that takes
  longer than that is not followed at once by the next. To see whether a run trains, it asks
  each ssh source with a `scheduler` once per interval whether a job of yours runs: one read-only
  command over ssh that the source's launcher gives (`running_check`). A run that the
  index shows as `running` counts too, so its last data is fetched after its job ended; a source
  without `scheduler` is followed by this alone. An open page shows the new data within a minute.
- Each of these syncs is a normal sync: it also fetches the newest checkpoint of every run that
  trains (about 18 MB per run per interval) and removes the one before. To fetch less, set
  `running_interval_minutes` higher, or to 0.
- If the host cannot be asked (for example VPN off), this check is quiet: no sync and no error in
  the dashboard, one line in the service log when it starts failing and one when it works again.
  A failed interval sync shows its error like any sync, but is not put on the retry schedule
  above; the next interval tries again. (If the 07:00 sync of that source failed too, its retries
  go on as before.)
- For each ssh source it copies the runs with `rsync`. Of each run's checkpoints
  (`model_<iteration>.pt`) it copies the latest and those at multiples of
  `[sync] checkpoint_every = 2500` (not iteration 0): with 10,000 iterations, 2500, 5000, 7500
  and the latest. 0 or absent copies only the latest. Then, for a source with a `scheduler`, it
  runs the launcher's steps: it copies the job logs and job scripts and saves the job states the
  launcher reads (see [Run status](#run-status)).
- Once all of a run's checkpoints to keep are in the mirror, its other mirrored checkpoints are
  deleted, so a smaller `checkpoint_every` (or 0) frees the space at the next sync. A checkpoint
  the cluster no longer has stays when it is the run's highest one in the mirror or at a
  multiple; a run that is gone from the cluster keeps all it has.
- Only copying the runs decides whether the sync of a source worked. If copying the Slurm logs
  or the job scripts or reading the job states fails (for example, the folder was cleaned up on
  the cluster), the sync still counts as done, the other steps still run, and the runs table
  shows a warning next to that source. The warning goes away with the next sync that has none.
- A run that is gone from the cluster stays in the mirror, and nothing on the cluster is ever
  changed. Runs leave the mirror only when you delete them in the dashboard (see
  [Deleting runs](dashboard.md#deleting-runs)).
- Before the copy it removes the files of runs deleted more than `[trash] keep_days` days ago,
  and the files of runs whose files were removed before but are on disk again (see
  [Deleting runs](dashboard.md#deleting-runs)). After the copy it updates the index, then backs up
  `annotations.db` if it changed. `tracker sync` on the command line does the same steps.
- Only one job runs at a time. A sync asked for (scheduled or "Sync now") while the startup
  index build runs waits and starts right after it. A scheduled sync that comes due while
  another sync runs is skipped; "Sync now" shows "Updating…" and is disabled meanwhile.
- With `[paths] require_mount` set (e.g. `"/media/<user>/DATA"`), that disk must be mounted.
  Without it, ssh sources are not synced and the index is left as it was.
- If a source cannot be reached (for example VPN off), the runs table shows the error next to
  that source's last successful sync. Nothing else breaks.
- ssh runs with `BatchMode=yes`: the host must accept your key without a password or
  passphrase prompt. A connection that stops answering (VPN dropped) ends after about a minute,
  and `rsync` gives up after 2 minutes without data.

ssh: every ssh and rsync call (the sync, the checks while a run trains, the Cluster page) uses the
host aliases of `~/.ssh/config` and shares one connection per host, which the tracker opens and
keeps 2 minutes after the last call. Two settings change that:

```toml
[sync]
ssh_options = ["-o", "ConnectTimeout=60"]   # extra ssh arguments; they come before the tracker's own, so they win
own_ssh_connection = false                  # the tracker passes no ControlMaster/ControlPath/ControlPersist
```

With `own_ssh_connection = false`, `~/.ssh/config` decides about connection sharing. Use it for a
host with two-factor login: set `ControlMaster auto`, `ControlPath` and `ControlPersist` for that
host in `~/.ssh/config`, log in once yourself (`ssh <host>`), and the tracker's calls go through
your connection while it is open. Remote paths (`runs_path` and the other folders of an ssh
source) must be absolute: `ssh <host> pwd` shows your home folder on the host.

Local runs are picked up whenever the index is built: at service start, after the daily sync,
after "Sync now" and after the syncs while a run trains.

To sync or index by hand (from the repo folder; the commands read `config.toml` in the current
folder, or another file, see [The config file](configuration.md#the-config-file)):

```bash
cd <repo>
uv run tracker sync      # the same as "Sync now": sync all sources, update the index, back up, render
uv run tracker index     # update the index only
uv run tracker backup    # back up annotations.db if it changed
```

## Run status

| Status | Meaning |
| --- | --- |
| finished | The Slurm job completed, or (without job information) the last iteration was reached. |
| running | The run wrote training data within 15 minutes before the last sync (`[status] running_window_minutes`). |
| timed out | Slurm ended the job at its time limit. |
| cancelled | The job was cancelled. |
| failed | The job ended with an error (also out of memory, node failure). |
| stopped early | The run is not running and ended before its last iteration; the reason is not known. |
| unknown | None of the above can be told, e.g. a source that never synced. |

For a source with a `scheduler`, each sync saves what the launcher reads on the host about your
jobs (for example how the jobs of the last weeks ended, with a command that only reads) on the
data disk. A job belongs to a run when its name ends in
`_<run name>` and it started at most 60 minutes before the run's folder was created
(`[status] job_match_window_minutes`, formerly `slurm_match_window_minutes`, which still works; give
only one of them); of several such jobs, the one that started last. When
the name ends in two run names of the same source (`Task_base_k8` ends in `_k8` and in
`_base_k8`), the job belongs to the longer one, also when that run was deleted. Job logs and job
scripts are matched the same way. These are the launchers' rules (`tests/lab/launchers.py` has
them); a launcher may match otherwise. The status is as of the last successful sync; hover over it
for the time. If reading the job states fails, the sync still succeeds and the runs table shows a
warning.
