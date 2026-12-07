"""The code a run trained with: its code snapshot in `<run>/code/` (written by `code-snapshot`, see
the `code_snapshot` package), else the git diffs its training library logged, which are partial.

A lab puts the snapshot there by making one where git is (`code-snapshot create`) and copying the
folder into the run folder when the run starts. Nothing else in the tracker depends on how.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import code_snapshot

from tracker.adapters import RunFormatAdapter

DIFF_HEADER = "diff --git "


@dataclass(frozen=True)
class FileDiff:
    path: str
    diff: str  # the file's part of the patch, from its `diff --git` line


@dataclass(frozen=True)
class RepoCode:
    path: str  # relative to the root repo ("." for it); a logged diff gives the repo's folder name
    remote: str | None
    branch: str | None
    base: str  # the commit the files' diffs apply to
    base_ref: str | None  # e.g. "origin/main"; None when unknown
    head: str
    files: tuple[FileDiff, ...]


@dataclass(frozen=True)
class RunCode:
    # "snapshot": the whole working tree of every repo. "logged_diff": tracked changes only, of the
    # repos the training library logged.
    kind: Literal["snapshot", "logged_diff"]
    id: str | None  # the snapshot's id; None for logged diffs
    created: str | None
    dir: str  # the folder the code was read from
    repos: tuple[RepoCode, ...]


def split_patch(patch: str) -> tuple[FileDiff, ...]:
    """The per-file parts of a `git diff` output, in order. Text before the first file is dropped."""
    first, *rest = patch.split(f"\n{DIFF_HEADER}")
    parts = [first.removeprefix(DIFF_HEADER), *rest] if first.startswith(DIFF_HEADER) else rest
    files = []
    for part in parts:
        header = part.partition("\n")[0]
        # "a/<path> b/<path>"; for a rename the new path comes last. Git quotes unusual paths;
        # those are shown as the header says.
        same = header[2:2 + (len(header) - 5) // 2]
        if header == f"a/{same} b/{same}":
            path = same
        elif header.startswith("a/") and " b/" in header:
            path = header.rpartition(" b/")[2]
        else:
            path = header
        files.append(FileDiff(path=path, diff=f"{DIFF_HEADER}{part.rstrip('\n')}\n"))
    return tuple(files)


def read_run_code(run_dir: Path, adapter: RunFormatAdapter) -> RunCode | None:
    """The run's code; None when the run recorded none. Raises `code_snapshot.SnapshotError` for a
    snapshot that cannot be read and ValueError for a logged diff that cannot be."""
    snapshot_dir = run_dir / code_snapshot.RUN_CODE_DIR
    if snapshot_dir.is_dir():
        snapshot = code_snapshot.read(snapshot_dir)
        repos = tuple(RepoCode(
            path=repo.path, remote=repo.remote, branch=repo.branch, base=repo.base, base_ref=repo.base_ref,
            head=repo.head,
            files=split_patch(code_snapshot.read_patch(snapshot_dir, repo).decode("utf-8", errors="replace")),
        ) for repo in snapshot.repos)
        return RunCode(kind="snapshot", id=snapshot.id, created=snapshot.created, dir=str(snapshot_dir), repos=repos)
    logged = adapter.logged_git_diffs(run_dir)
    if not logged:
        return None
    repos = tuple(RepoCode(path=diff.repo, remote=None, branch=None, base=diff.commit, base_ref=None,
                           head=diff.commit, files=split_patch(diff.diff)) for diff in logged)
    return RunCode(kind="logged_diff", id=None, created=None, dir=str(run_dir), repos=repos)
