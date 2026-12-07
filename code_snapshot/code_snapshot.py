"""Record the code a run trained with, as a base commit per git repo plus a patch, and rebuild it.

A snapshot is a folder:

    manifest.json                 format, id, created, repos (see `RepoState`)
    root.patch.gz                 the root repo's patch, if its working tree differs from its base
    submodules/<path>.patch.gz    the same for each initialized submodule, nested ones included

Each patch takes its repo from `base` to the working tree as it was, untracked files included
(those not ignored by .gitignore). `base` is the merge base of HEAD with origin's default branch,
so the patch also holds commits that were never pushed or were rewritten later. Submodule
pointers are not part of a repo's patch: each submodule is recorded on its own.

`id` depends only on the bases and patch contents, so two snapshots of the same code share it.

A run keeps its snapshot in `<run_dir>/code`. A copy of the code without `.git` (rsync, a
container image) carries its snapshot in `.code_snapshot/` at its root, written by `embed`
before the copy; snapshots never include that folder.

Needs only the Python standard library and the `git` command. Run it as a script or as
`code-snapshot` once installed:

    code-snapshot embed [--repo <dir>]                # before copying the code to where jobs run
    code-snapshot record <run_dir> [--repo <dir>]     # when a run starts
    code-snapshot create <out_dir> [--repo <dir>]
    code-snapshot restore <snapshot_dir> <target_dir> [--source <url>]
"""

import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zlib
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

FORMAT_VERSION = 1
MANIFEST = "manifest.json"
ROOT_PATCH = "root.patch.gz"
SUBMODULE_PATCH_DIR = "submodules"
RUN_CODE_DIR = "code"
EMBEDDED_DIR = ".code_snapshot"
ID_LENGTH = 16
# Uncompressed, over all repos. A larger patch almost always holds a data file or a checkpoint
# that .gitignore misses.
MAX_PATCH_BYTES = 50 * 1024 * 1024
LARGEST_FILES_SHOWN = 5


class SnapshotError(Exception):
    """A snapshot cannot be made, read or restored."""


@dataclass(frozen=True)
class RepoState:
    path: str  # relative to the root repo, "." for the root
    remote: str | None  # URL of `origin`; None when the repo has none
    base: str  # the commit the patch applies to
    base_ref: str | None  # origin's default branch, e.g. "origin/main"; None without `origin`
    head: str
    branch: str | None  # None on a detached HEAD
    patch: str | None  # file name in the snapshot folder; None when the working tree equals `base`


@dataclass(frozen=True)
class Snapshot:
    id: str
    created: str  # ISO time
    repos: tuple[RepoState, ...]  # the root first, then submodules, parents before their children


def _git(repo: Path, *args: str, env: dict[str, str] | None = None, check: bool = True) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=env, check=False)
    if check and proc.returncode != 0:
        raise SnapshotError(f"git {' '.join(args)} failed in {repo}: {proc.stderr.strip()}")
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _git_bytes(repo: Path, *args: str, env: dict[str, str]) -> bytes:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, env=env, check=False)
    if proc.returncode != 0:
        raise SnapshotError(f"git {' '.join(args)} failed in {repo}: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout


def _submodule_paths(root: Path) -> list[str]:
    """The initialized submodules of `root`, nested ones included, relative to `root`, parents first."""
    out = _git(root, "submodule", "foreach", "--recursive", "--quiet", 'printf "%s\\0" "$displaypath"')
    return sorted((path for path in out.split("\0") if path), key=lambda path: (path.count("/"), path))


def _base(repo: Path, rel: str) -> tuple[str | None, str | None, str]:
    """(remote URL, base ref, base commit) of the repo at `repo`."""
    remote = _git(repo, "remote", "get-url", "origin", check=False) or None
    if remote is None:
        return None, None, _git(repo, "rev-parse", "HEAD")
    base_ref = _git(repo, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD", check=False)
    if not base_ref:
        raise SnapshotError(f"repo {rel}: origin's default branch is unknown; set it with "
                            f"`git -C {repo} remote set-head origin --auto`")
    base = _git(repo, "merge-base", "HEAD", base_ref, check=False)
    if not base:
        raise SnapshotError(f"repo {rel}: HEAD shares no history with {base_ref}")
    return remote, base_ref, base


def _working_tree_patch(repo: Path, base: str) -> bytes:
    """The diff from `base` to the working tree, untracked files included, without touching the
    repo's own index: it stages everything in a copy of the index."""
    index = Path(_git(repo, "rev-parse", "--git-path", "index"))
    index = index if index.is_absolute() else repo / index
    with tempfile.TemporaryDirectory() as tmp:
        tmp_index = Path(tmp) / "index"
        if index.is_file():
            # The copy keeps the stat cache, so `git add` rehashes only changed files. It must keep
            # the index's mtime too: git rehashes entries not older than the index file ("racily
            # clean"), and a fresh mtime would hide a same-size edit made within the same second.
            shutil.copy2(index, tmp_index)
        env = {**os.environ, "GIT_INDEX_FILE": str(tmp_index)}
        # An ignored embedded snapshot stays out anyway, and `git add` fails when a pathspec names an
        # ignored path, the exclude too.
        ignored = _git(repo, "check-ignore", EMBEDDED_DIR, check=False)
        _git(repo, "add", "--all", "--", ".", *([] if ignored else [f":(exclude){EMBEDDED_DIR}"]), env=env)
        return _git_bytes(repo, "diff", "--cached", "--binary", "--find-renames", "--ignore-submodules=all",
                          "--no-color", "--no-ext-diff", base, env=env)


def _largest_untracked(repo: Path) -> list[str]:
    names = [name for name in _git(repo, "ls-files", "--others", "--exclude-standard", "-z").split("\0") if name]
    sized = sorted(((repo / name).stat().st_size, name) for name in names if (repo / name).is_file())
    return [f"{name} ({size / 1e6:.1f} MB)" for size, name in reversed(sized[-LARGEST_FILES_SHOWN:])]


def _patch_name(rel: str) -> str:
    return ROOT_PATCH if rel == "." else f"{SUBMODULE_PATCH_DIR}/{rel}.patch.gz"


def _snapshot_id(entries: list[tuple[str, str, bytes]]) -> str:
    """The id of the repos' (path, base, patch) triples."""
    digest = json.dumps([[rel, base, hashlib.sha256(patch).hexdigest()] for rel, base, patch in entries])
    return hashlib.sha256(digest.encode()).hexdigest()[:ID_LENGTH]


def _outermost_repo(path: Path) -> Path:
    """The top level of the git repo around `path`; for a submodule, that of its outermost superproject."""
    root = Path(_git(path, "rev-parse", "--show-toplevel"))
    while superproject := _git(root, "rev-parse", "--show-superproject-working-tree"):
        root = Path(superproject)
    return root


def create(repo: Path, out_dir: Path) -> Snapshot:
    """Write a snapshot of the outermost git repo around `repo`, and its submodules, to `out_dir`,
    which must not exist. Raises SnapshotError when a repo's base cannot be found or the patches
    are larger than `MAX_PATCH_BYTES`."""
    if out_dir.exists():
        raise SnapshotError(f"{out_dir} exists already")
    root = _outermost_repo(repo)
    repos: list[RepoState] = []
    patches: list[tuple[str, str, bytes]] = []
    for rel in [".", *_submodule_paths(root)]:
        path = root / rel
        remote, base_ref, base = _base(path, rel)
        patch = _working_tree_patch(path, base)
        patches.append((rel, base, patch))
        repos.append(RepoState(
            path=rel, remote=remote, base=base, base_ref=base_ref, head=_git(path, "rev-parse", "HEAD"),
            branch=_git(path, "symbolic-ref", "--quiet", "--short", "HEAD", check=False) or None,
            patch=_patch_name(rel) if patch else None,
        ))
    total = sum(len(patch) for _, _, patch in patches)
    if total > MAX_PATCH_BYTES:
        largest = [f"{rel}: {name}" for rel, _, _ in patches for name in _largest_untracked(root / rel)]
        raise SnapshotError(f"the patches hold {total / 1e6:.0f} MB, more than {MAX_PATCH_BYTES / 1e6:.0f} MB; "
                            f"add large files to .gitignore. Largest untracked files: {', '.join(largest) or 'none'}")

    snapshot = Snapshot(id=_snapshot_id(patches), created=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        repos=tuple(repos))
    # Built next to `out_dir` and renamed, so a reader never sees half a snapshot.
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{out_dir.name}.", dir=out_dir.parent))
    try:
        for state, (_, _, patch) in zip(repos, patches, strict=True):
            if state.patch is None:
                continue
            target = tmp / state.patch
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(gzip.compress(patch, mtime=0))
        manifest = {"format": FORMAT_VERSION, **asdict(snapshot)}
        (tmp / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        tmp.rename(out_dir)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return snapshot


def embed(repo: Path) -> Snapshot:
    """Replace the `.code_snapshot/` at the root of the repo around `repo` with a new snapshot.
    The old one is removed first, so a failed snapshot leaves none rather than a stale one."""
    out_dir = _outermost_repo(repo) / EMBEDDED_DIR
    if out_dir.exists():
        shutil.rmtree(out_dir)
    return create(repo, out_dir)


def record(run_dir: Path, repo: Path) -> Snapshot:
    """Write the code at `repo` to `<run_dir>/code`: a new snapshot when `repo` is in a git
    checkout, else a copy of the `.code_snapshot/` in `repo` or the nearest folder above it.
    Raises SnapshotError when there is neither, or when `<run_dir>/code` exists."""
    out_dir = run_dir / RUN_CODE_DIR
    if _git(repo, "rev-parse", "--is-inside-work-tree", check=False) == "true":
        return create(repo, out_dir)
    repo = repo.resolve()
    embedded = next((folder / EMBEDDED_DIR for folder in [repo, *repo.parents] if (folder / EMBEDDED_DIR).is_dir()),
                    None)
    if embedded is None:
        raise SnapshotError(f"{repo} is not in a git checkout and no {EMBEDDED_DIR}/ is in it or above it; "
                            f"run `code-snapshot embed` in the checkout before copying the code")
    snapshot = read(embedded)
    if out_dir.exists():
        raise SnapshotError(f"{out_dir} exists already")
    shutil.copytree(embedded, out_dir)
    return snapshot


def read(snapshot_dir: Path) -> Snapshot:
    """The snapshot in `snapshot_dir`. Raises SnapshotError when its manifest is missing, of another
    format version, or malformed."""
    path = snapshot_dir / MANIFEST
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SnapshotError(f"{snapshot_dir} has no {MANIFEST}") from None
    except json.JSONDecodeError as err:
        raise SnapshotError(f"{path} is not valid JSON: {err}") from None
    if manifest.get("format") != FORMAT_VERSION:
        raise SnapshotError(f"{path}: format {manifest.get('format')!r}, this code reads {FORMAT_VERSION}")
    try:
        snapshot = Snapshot(id=manifest["id"], created=manifest["created"],
                            repos=tuple(RepoState(**repo) for repo in manifest["repos"]))
    except (KeyError, TypeError) as err:
        raise SnapshotError(f"{path} is malformed: {err!r}") from None
    for repo in snapshot.repos:
        if repo.patch is not None and not _is_patch_name(repo.patch):
            raise SnapshotError(f"{path}: the patch name {repo.patch!r} of repo {repo.path!r} is not a file inside "
                                f"the snapshot folder (no absolute path, no '..'); refusing to read it")
    return snapshot


def _is_patch_name(name: object) -> bool:
    """True for a relative path inside the snapshot folder: `root.patch.gz` or `submodules/<path>.patch.gz`.
    Absolute paths, backslashes and empty, `.` or `..` parts are not."""
    if not isinstance(name, str) or not name or "\\" in name or "\0" in name:
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))


def read_patch(snapshot_dir: Path, repo: RepoState) -> bytes:
    """The uncompressed patch of `repo`; empty when the repo had no changes."""
    if repo.patch is None:
        return b""
    if not _is_patch_name(repo.patch):
        raise SnapshotError(f"the patch name {repo.patch!r} of repo {repo.path!r} is not a file inside the snapshot")
    path = snapshot_dir / repo.patch
    # A symlink (the file, or a folder above it) must not lead out of the snapshot folder.
    if not path.resolve().is_relative_to(snapshot_dir.resolve()):
        raise SnapshotError(f"the patch of repo {repo.path!r} ({path}) is outside the snapshot folder; refusing "
                            f"to read it")
    try:
        return gzip.decompress(path.read_bytes())
    except FileNotFoundError:
        raise SnapshotError(f"the patch of repo {repo.path!r} is missing: {path}") from None
    except (OSError, EOFError, zlib.error) as err:  # BadGzipFile is an OSError
        raise SnapshotError(f"{path} is not a valid gzip file: {err}") from None


def _apply(repo: Path, patch: bytes) -> None:
    if not patch:
        return
    proc = subprocess.run(["git", "-C", str(repo), "apply", "--binary", "--whitespace=nowarn", "-"],
                          input=patch, capture_output=True, check=False)
    if proc.returncode != 0:
        raise SnapshotError(f"the patch does not apply in {repo}: {proc.stderr.decode(errors='replace').strip()}")


def _parent_repo(rel: str, paths: list[str]) -> str:
    """The recorded repo that holds submodule `rel` directly: the longest recorded path above it."""
    above = [path for path in paths if path != "." and rel.startswith(f"{path}/")]
    return max(above, key=len, default=".")


def restore(snapshot_dir: Path, target: Path, source: str | None = None) -> Snapshot:
    """Rebuild the snapshot's code in `target`, which must not exist: clone the root repo from
    `source` (default: its recorded remote), check out each repo's base and apply its patch.
    Only the submodules the snapshot recorded are initialized."""
    snapshot = read(snapshot_dir)
    if target.exists():
        raise SnapshotError(f"{target} exists already")
    root, *submodules = snapshot.repos
    url = source or root.remote
    if url is None:
        raise SnapshotError("the root repo had no remote; pass the repo to clone from as `source`")
    _git(Path.cwd(), "clone", "--no-checkout", url, str(target))
    _git(target, "checkout", "--detach", root.base)
    _apply(target, read_patch(snapshot_dir, root))
    paths = [repo.path for repo in snapshot.repos]
    for repo in submodules:
        parent = _parent_repo(repo.path, paths)
        parent_dir = target if parent == "." else target / parent
        _git(parent_dir, "submodule", "update", "--init", "--", repo.path.removeprefix(f"{parent}/"))
        path = target / repo.path
        if not _git(path, "cat-file", "-t", f"{repo.base}^{{commit}}", check=False):
            _git(path, "fetch", "origin")
        _git(path, "checkout", "--detach", repo.base)
        _apply(path, read_patch(snapshot_dir, repo))
    return snapshot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="code-snapshot", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    repo_help = "a folder in the code (default: here)"
    embed_parser = commands.add_parser("embed", help=f"write {EMBEDDED_DIR}/ into the repo, before copying it")
    embed_parser.add_argument("--repo", type=Path, default=Path.cwd(), help=repo_help)
    record_parser = commands.add_parser("record", help=f"write the code's snapshot to <run_dir>/{RUN_CODE_DIR}")
    record_parser.add_argument("run_dir", type=Path)
    record_parser.add_argument("--repo", type=Path, default=Path.cwd(), help=repo_help)
    make = commands.add_parser("create", help="snapshot a git repo and its submodules")
    make.add_argument("out_dir", type=Path, help="the snapshot folder to write; must not exist")
    make.add_argument("--repo", type=Path, default=Path.cwd(), help=repo_help)
    rebuild = commands.add_parser("restore", help="rebuild a snapshot's code")
    rebuild.add_argument("snapshot_dir", type=Path)
    rebuild.add_argument("target", type=Path, help="the folder to clone into; must not exist")
    rebuild.add_argument("--source", help="clone the root repo from here instead of its recorded remote")
    args = parser.parse_args(argv)
    try:
        if args.command == "embed":
            print(embed(args.repo).id)
        elif args.command == "record":
            print(record(args.run_dir, args.repo).id)
        elif args.command == "create":
            snapshot = create(args.repo, args.out_dir)
            print(f"{snapshot.id} {args.out_dir}")
        else:
            snapshot = restore(args.snapshot_dir, args.target, args.source)
            print(f"restored {snapshot.id} in {args.target}")
    except SnapshotError as err:
        print(f"code-snapshot: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
