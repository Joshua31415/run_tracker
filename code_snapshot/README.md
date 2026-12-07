# code-snapshot

Records the code a training run used, so it can be rebuilt later, and rebuilds it. Needs only
Python 3.10+ and `git`. To set it up in a lab, see "Record snapshots in your lab" in the
tracker's [docs/code-snapshots.md](../docs/code-snapshots.md#record-snapshots-in-your-lab).

```bash
pip install "git+https://github.com/Joshua31415/run_tracker.git#subdirectory=code_snapshot"
code-snapshot record <run_dir> [--repo <dir>]    # at run start: write <run_dir>/code
code-snapshot embed [--repo <dir>]               # before copying the code without .git
code-snapshot create <out_dir> [--repo <dir>]    # write a snapshot anywhere
code-snapshot restore <snapshot_dir> <target>    # clone, check out the bases, apply the patches
```

In Python, the same commands are `code_snapshot.record(run_dir, repo)`, `embed(repo)`,
`create(repo, out_dir)` and `restore(snapshot_dir, target)`.

A snapshot holds, for the repo and each initialized submodule, a base commit and a patch from
that commit to the working tree. The patch includes untracked files but not ignored ones. The
base is the merge base of HEAD with origin's default branch, so commits that were never pushed,
or were rebased away later, are in the patch. `--repo` may be any folder in the code: inside a
submodule, the outermost superproject is recorded. The module docstring in `code_snapshot.py`
describes the folder layout.

`record` takes a new snapshot when the code is a git checkout. Otherwise it copies the
`.code_snapshot/` that `embed` wrote at the root of the copied code.

`create` and `record` refuse:

- a repo whose `origin` has no known default branch: run `git remote set-head origin --auto`;
- patches over 50 MB in total, which almost always means a data file or checkpoint that
  `.gitignore` misses; the error names the largest untracked files.

A repo without `origin` is recorded at its HEAD; `restore` then needs `--source` to clone it from.
