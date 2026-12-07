# Code snapshots

The "Code" tab on a run's page shows the code the run trained with: for each git repo its base
commit, its branch and HEAD, and the diff of every changed file (click a file to open it).

- **Code snapshot** (`<run>/code/`): the whole working tree of each repo and its submodules, made
  with `code-snapshot` (`code_snapshot/`, see [its README](../code_snapshot/README.md)). The tab
  shows the command that rebuilds it. The tracker does not care how the folder got into the run folder, so this works with any
  job launcher, or none.
- **Logged diff**, for runs without a snapshot: the `git/<repo>.diff` files rsl_rl writes. They
  hold only the tracked changes of the repos rsl_rl was told about, against their HEAD, which may
  never have been pushed, so such a run's code usually cannot be rebuilt exactly. rsl_rl diffs the
  repo it finds around its own install, which is not always the code the run used.
- A run with neither says so. A snapshot or logged diff that cannot be read shows the error.

## Record snapshots in your lab

Any launcher works. The training script writes the snapshot when the run starts, not at
submit time: a job that waits in the queue runs whatever code is there when it starts.

1. **Install** `code-snapshot` in the environment that trains, and in the one you copy code from:

   ```bash
   pip install "git+https://github.com/Joshua31415/run_tracker.git#subdirectory=code_snapshot"
   ```

   This needs read access to this repo. Without access, copy `code_snapshot/code_snapshot.py`
   into your code: it is one file and needs only Python 3.10+ and `git`.

2. **Record** in the training script, once the run folder exists, from one process only:

   ```python
   from pathlib import Path
   import code_snapshot

   if rank == 0:  # however your script tells the main process apart
       code_snapshot.record(Path(log_dir), Path(__file__).parent)
   ```

   - `log_dir` is the run folder. In IsaacLab's rsl_rl train script, put the call where the
     script sets `log_dir`.
   - The second argument is any folder in your code. Submodules are recorded with their
     superproject.

3. **Embed**, only if jobs run from a copy without `.git` (rsync, a container image). Run
   `code-snapshot embed` in your checkout right before each copy. Put it in the script that
   copies the code, so it cannot be forgotten. It writes `.code_snapshot/` at the repo root,
   and `record` copies that folder when it finds no git.

   - Make sure your copy includes `.code_snapshot/`. If it filters by `.gitignore`, don't list
     the folder there. To hide it from `git status`, add it to `.git/info/exclude`.
   - If jobs run from a git clone, skip this step: `record` snapshots the clone directly.

To check the setup, start a short run and open its Code tab. `record` raises, and so stops the
run, when there is no snapshot to record, a repo's base cannot be found, or `<run>/code/`
exists already (for example, a run resumed into its own folder). The error says how to fix it.
