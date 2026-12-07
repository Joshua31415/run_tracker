import gzip
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import code_snapshot
from code_snapshot import EMBEDDED_DIR, SnapshotError, create, embed, read, read_patch, record, restore


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture(autouse=True)
def git_env(monkeypatch):
    for name, value in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
                        # Submodules cloned from local paths need the file protocol.
                        "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "protocol.file.allow",
                        "GIT_CONFIG_VALUE_0": "always", "GIT_CONFIG_KEY_1": "init.defaultBranch",
                        "GIT_CONFIG_VALUE_1": "main"}.items():
        monkeypatch.setenv(name, value)


def published_repo(tmp_path: Path, name: str, files: dict[str, str]) -> tuple[Path, Path]:
    """(bare origin, clone) of a repo with one commit holding `files`, pushed to origin's main."""
    work = tmp_path / f"{name}-init"
    work.mkdir()
    git(work, "init")
    for rel, text in files.items():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text(text)
    git(work, "add", "--all")
    git(work, "commit", "-m", "init")
    origin = tmp_path / f"{name}.git"
    subprocess.run(["git", "clone", "--bare", str(work), str(origin)], check=True, capture_output=True)
    clone = tmp_path / name
    subprocess.run(["git", "clone", str(origin), str(clone)], check=True, capture_output=True)
    return origin, clone


def commit(repo: Path, rel: str, text: str) -> str:
    (repo / rel).write_text(text)
    git(repo, "add", rel)
    git(repo, "commit", "-m", f"edit {rel}")
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def lab(tmp_path) -> Path:
    """A clone with one submodule, both published on their origins' main."""
    lib_origin, _ = published_repo(tmp_path, "lib", {"lib.py": "x = 1\n"})
    _, lab = published_repo(tmp_path, "lab", {"train.py": "print('hi')\n", ".gitignore": "logs/\n"})
    git(lab, "submodule", "add", str(lib_origin), "lib")
    git(lab, "commit", "-m", "add lib")
    git(lab, "push", "origin", "HEAD:main")
    git(lab, "fetch", "origin")
    return lab


def test_clean_checkout_has_no_patches(lab, tmp_path):
    snapshot = create(lab, tmp_path / "snap")
    assert [repo.path for repo in snapshot.repos] == [".", "lib"]
    assert all(repo.patch is None and repo.base == repo.head for repo in snapshot.repos)
    assert snapshot.repos[0].base_ref == "origin/main" and snapshot.repos[0].branch == "main"
    assert read(tmp_path / "snap") == snapshot


def test_patch_holds_unpushed_commits_edits_and_untracked_files_but_not_ignored_ones(lab, tmp_path):
    pushed = git(lab, "rev-parse", "HEAD")
    commit(lab, "train.py", "print('unpushed')\n")
    (lab / "train.py").write_text("print('edited')\n")
    (lab / "new_task.py").write_text("task = 1\n")
    (lab / "logs").mkdir()
    (lab / "logs" / "model.pt").write_text("weights")
    staged_before = git(lab, "diff", "--cached", "--name-only")

    snapshot = create(lab, tmp_path / "snap")
    root = snapshot.repos[0]
    patch = read_patch(tmp_path / "snap", root).decode()
    assert root.base == pushed and root.head != pushed
    assert "+print('edited')" in patch and "new_task.py" in patch and "model.pt" not in patch
    assert git(lab, "diff", "--cached", "--name-only") == staged_before  # the repo's own index is untouched


def test_same_size_edit_with_the_indexed_mtime_is_recorded(lab, tmp_path):
    # A file edited in the same second as `git add`, to the same size, looks unchanged by its stat
    # data; git rehashes it only because its mtime is not older than the index file's.
    path = lab / "train.py"
    git(lab, "config", "core.trustctime", "false")  # a test cannot set ctime back
    old = path.stat().st_mtime_ns - 100 * 10**9  # older than the index write, so git does not smudge the entry
    os.utime(path, ns=(old, old))
    git(lab, "add", "train.py")
    path.write_text("print('ho')\n")
    os.utime(path, ns=(old, old))
    os.utime(lab / ".git" / "index", ns=(old, old))
    snapshot = create(lab, tmp_path / "snap")
    assert "+print('ho')" in read_patch(tmp_path / "snap", snapshot.repos[0]).decode()


def test_submodule_changes_are_recorded_in_the_submodule_not_the_root(lab, tmp_path):
    (lab / "lib" / "lib.py").write_text("x = 2\n")
    snapshot = create(lab, tmp_path / "snap")
    root, lib = snapshot.repos
    assert root.patch is None
    assert "+x = 2" in read_patch(tmp_path / "snap", lib).decode()
    assert lib.patch == "submodules/lib.patch.gz"


def test_id_depends_only_on_the_code(lab, tmp_path):
    first = create(lab, tmp_path / "a")
    assert create(lab, tmp_path / "b").id == first.id
    (lab / "train.py").write_text("print('changed')\n")
    assert create(lab, tmp_path / "c").id != first.id


def test_restore_rebuilds_the_working_tree(lab, tmp_path):
    commit(lab, "train.py", "print('unpushed')\n")
    (lab / "new_task.py").write_text("task = 1\n")
    (lab / "lib" / "lib.py").write_text("x = 2\n")
    create(lab, tmp_path / "snap")

    target = tmp_path / "restored"
    restore(tmp_path / "snap", target)
    assert (target / "train.py").read_text() == "print('unpushed')\n"
    assert (target / "new_task.py").read_text() == "task = 1\n"
    assert (target / "lib" / "lib.py").read_text() == "x = 2\n"


def test_repo_without_origin_uses_head_as_base_and_needs_a_source_to_restore(tmp_path):
    repo = tmp_path / "local"
    repo.mkdir()
    git(repo, "init")
    head = commit(repo, "a.txt", "a\n")
    (repo / "a.txt").write_text("b\n")
    snapshot = create(repo, tmp_path / "snap")
    assert snapshot.repos[0].remote is None and snapshot.repos[0].base == head
    with pytest.raises(SnapshotError, match="no remote"):
        restore(tmp_path / "snap", tmp_path / "restored")
    restore(tmp_path / "snap", tmp_path / "restored", source=str(repo))
    assert (tmp_path / "restored" / "a.txt").read_text() == "b\n"


def test_unknown_default_branch_fails(lab, tmp_path):
    git(lab, "remote", "set-head", "origin", "--delete")
    with pytest.raises(SnapshotError, match="set-head"):
        create(lab, tmp_path / "snap")


def test_too_large_patch_names_the_largest_untracked_file(lab, tmp_path, monkeypatch):
    monkeypatch.setattr(code_snapshot, "MAX_PATCH_BYTES", 100)
    (lab / "data.csv").write_text("1,2,3\n" * 100)
    with pytest.raises(SnapshotError, match="data.csv"):
        create(lab, tmp_path / "snap")
    assert not (tmp_path / "snap").exists()


def test_existing_out_dir_is_refused(lab, tmp_path):
    (tmp_path / "snap").mkdir()
    with pytest.raises(SnapshotError, match="exists"):
        create(lab, tmp_path / "snap")


def test_read_refuses_another_format(lab, tmp_path):
    create(lab, tmp_path / "snap")
    manifest = tmp_path / "snap" / "manifest.json"
    manifest.write_text(json.dumps({**json.loads(manifest.read_text()), "format": 99}))
    with pytest.raises(SnapshotError, match="format 99"):
        read(tmp_path / "snap")


def rewrite_patch_name(snap: Path, name: object) -> None:
    manifest = snap / "manifest.json"
    data = json.loads(manifest.read_text())
    data["repos"][0]["patch"] = name
    manifest.write_text(json.dumps(data))


@pytest.mark.parametrize("name", ["/etc/passwd", "../x.patch.gz", "submodules/../../x", "a/./b", "a\\b", "", "a//b",
                                  ".."])
def test_read_refuses_a_patch_name_that_leaves_the_snapshot(lab, tmp_path, name):
    (lab / "train.py").write_text("changed\n")
    create(lab, tmp_path / "snap")
    rewrite_patch_name(tmp_path / "snap", name)
    with pytest.raises(SnapshotError, match="patch name"):
        read(tmp_path / "snap")


def test_read_patch_refuses_a_symlinked_patch_file(lab, tmp_path):
    (lab / "train.py").write_text("changed\n")
    snapshot = create(lab, tmp_path / "snap")
    outside = tmp_path / "outside.patch.gz"
    outside.write_bytes(gzip.compress(b"secret"))
    patch = tmp_path / "snap" / snapshot.repos[0].patch
    patch.unlink()
    patch.symlink_to(outside)
    with pytest.raises(SnapshotError, match="outside the snapshot"):
        read_patch(tmp_path / "snap", snapshot.repos[0])


def test_read_patch_refuses_a_symlinked_submodules_folder(lab, tmp_path):
    (lab / "lib" / "lib.py").write_text("changed\n")
    snapshot = create(lab, tmp_path / "snap")
    sub = next(repo for repo in snapshot.repos if repo.path == "lib")
    outside = tmp_path / "outside"
    shutil.move(tmp_path / "snap" / "submodules", outside)
    (tmp_path / "snap" / "submodules").symlink_to(outside)
    with pytest.raises(SnapshotError, match="outside the snapshot"):
        read_patch(tmp_path / "snap", sub)


def test_read_accepts_the_names_create_writes(lab, tmp_path):
    (lab / "lib" / "lib.py").write_text("changed\n")
    (lab / "train.py").write_text("changed\n")
    snapshot = create(lab, tmp_path / "snap")
    assert [repo.patch for repo in read(tmp_path / "snap").repos] == [repo.patch for repo in snapshot.repos]
    assert "submodules/lib.patch.gz" in [repo.patch for repo in snapshot.repos]


@pytest.mark.parametrize("content", [b"not gzip at all", gzip.compress(b"x" * 100)[:20]])
def test_read_patch_of_a_broken_gzip_is_a_snapshot_error(lab, tmp_path, content):
    (lab / "train.py").write_text("changed\n")
    snapshot = create(lab, tmp_path / "snap")
    (tmp_path / "snap" / snapshot.repos[0].patch).write_bytes(content)
    with pytest.raises(SnapshotError, match=r"root\.patch\.gz.*not a valid gzip"):
        read_patch(tmp_path / "snap", snapshot.repos[0])


def test_read_patch_of_a_missing_file_is_a_snapshot_error(lab, tmp_path):
    (lab / "train.py").write_text("changed\n")
    snapshot = create(lab, tmp_path / "snap")
    (tmp_path / "snap" / snapshot.repos[0].patch).unlink()
    with pytest.raises(SnapshotError, match=r"missing.*root\.patch\.gz"):
        read_patch(tmp_path / "snap", snapshot.repos[0])


def test_patches_are_gzip_and_reproducible(lab, tmp_path):
    (lab / "train.py").write_text("print('changed')\n")
    create(lab, tmp_path / "a")
    create(lab, tmp_path / "b")
    a, b = (tmp_path / "a" / "root.patch.gz").read_bytes(), (tmp_path / "b" / "root.patch.gz").read_bytes()
    assert a == b and gzip.decompress(a).startswith(b"diff --git")


def test_create_from_inside_a_submodule_snapshots_the_superproject(lab, tmp_path):
    """A folder inside a submodule names the outermost repo, so a script's own folder is enough."""
    assert [repo.path for repo in create(lab / "lib", tmp_path / "snap").repos] == [".", "lib"]


def test_embed_writes_and_replaces_its_folder_at_the_root(lab, tmp_path):
    """embed writes .code_snapshot/ at the outermost repo's root and replaces an earlier one."""
    (lab / "train.py").write_text("print('one')\n")
    first = embed(lab / "lib")
    assert read(lab / EMBEDDED_DIR) == first
    (lab / "train.py").write_text("print('two')\n")
    second = embed(lab)
    assert second.id != first.id and read(lab / EMBEDDED_DIR) == second


def test_record_in_a_git_checkout_takes_a_new_snapshot(lab, tmp_path):
    """In a checkout, record snapshots the working tree as it is and leaves an embedded snapshot out."""
    embed(lab)
    (lab / "train.py").write_text("print('after embed')\n")
    snapshot = record(tmp_path / "run", lab)
    patch = read_patch(tmp_path / "run" / "code", snapshot.repos[0]).decode()
    assert "+print('after embed')" in patch and EMBEDDED_DIR not in patch


@pytest.mark.parametrize("ignore_file", [".gitignore", ".git/info/exclude"])
def test_record_in_a_git_checkout_works_with_the_embedded_snapshot_ignored(lab, tmp_path, ignore_file):
    """A checkout that hides .code_snapshot/ from git (as the docs suggest) still snapshots, without it."""
    with (lab / ignore_file).open("a") as ignore:
        ignore.write(f"/{EMBEDDED_DIR}/\n")
    embed(lab)
    (lab / "train.py").write_text("print('after embed')\n")
    snapshot = record(tmp_path / "run", lab)
    patch = read_patch(tmp_path / "run" / "code", snapshot.repos[0]).decode()
    assert "+print('after embed')" in patch and f"diff --git a/{EMBEDDED_DIR}/" not in patch


def test_record_in_a_copy_without_git_copies_the_embedded_snapshot(lab, tmp_path):
    """A copy without .git gets the snapshot embed left at its root, found from any folder in it."""
    (lab / "train.py").write_text("print('synced')\n")
    embedded = embed(lab)
    copy = tmp_path / "cluster"
    shutil.copytree(lab, copy, ignore=shutil.ignore_patterns(".git"))
    assert record(tmp_path / "run", copy / "lib") == embedded
    assert read(tmp_path / "run" / "code") == embedded
    with pytest.raises(SnapshotError, match="exists"):
        record(tmp_path / "run", copy)


def test_record_without_git_or_embedded_snapshot_fails(tmp_path):
    """Code that is neither a checkout nor carries a snapshot is refused with the fix in the message."""
    (tmp_path / "code").mkdir()
    with pytest.raises(SnapshotError, match="code-snapshot embed"):
        record(tmp_path / "run", tmp_path / "code")


def test_cli_create_prints_id_and_folder(lab, tmp_path, capsys):
    assert code_snapshot.main(["create", str(tmp_path / "snap"), "--repo", str(lab)]) == 0
    assert capsys.readouterr().out.split() == [read(tmp_path / "snap").id, str(tmp_path / "snap")]
    assert code_snapshot.main(["create", str(tmp_path / "snap"), "--repo", str(lab)]) == 1
