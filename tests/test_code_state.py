import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import code_snapshot
from tracker.adapters import get_adapter
from tracker.api.app import create_app
from tracker.code_state import FileDiff, read_run_code, split_patch
from tracker.config import SourceCfg
from tracker.index import IndexStore
from tracker.indexer import build_index

FIXTURE_RUN = Path(__file__).parent / "fixtures" / "runs" / "g1_push" / "2026-10-09_13-32-35"
EXP = "g1_push"
RUN = "2026-10-09_13-32-35_a"
RID = f"loc/{EXP}/{RUN}"
TEST_HOSTS = ["testserver"]
adapter = get_adapter("rslrl")

PATCH = """diff --git a/train.py b/train.py
index 1..2 100644
--- a/train.py
+++ b/train.py
@@ -1 +1 @@
-a
+b
diff --git a/old name.py b/new name.py
similarity index 90%
rename from old name.py
rename to new name.py
diff --git "a/t\\303\\244sk.py" "b/t\\303\\244sk.py"
new file mode 100644
"""

LOGGED = """--- git commit ---
abc123


--- git status ---
On branch main
Changes not staged for commit:
	modified:   train.py


--- git diff ---
diff --git a/train.py b/train.py
--- a/train.py
+++ b/train.py
@@ -1 +1 @@
-a
+b
"""


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)


@pytest.fixture(autouse=True)
def git_env(monkeypatch):
    for name, value in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null",
                        "GIT_CONFIG_NOSYSTEM": "1"}.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def run_dir(tmp_path) -> Path:
    path = tmp_path / "runs" / EXP / RUN
    shutil.copytree(FIXTURE_RUN, path)
    return path


def snapshot_into(run_dir: Path, tmp_path: Path) -> code_snapshot.Snapshot:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init")
    (repo / "train.py").write_text("a\n")
    git(repo, "add", "train.py")
    git(repo, "commit", "-m", "init")
    (repo / "train.py").write_text("b\n")
    (repo / "task.py").write_text("t\n")
    return code_snapshot.create(repo, run_dir / "code")


def test_split_patch_by_file_with_renames_and_quoted_paths():
    files = split_patch("preamble\n" + PATCH)
    assert [f.path for f in files] == ["train.py", "new name.py", '"a/t\\303\\244sk.py" "b/t\\303\\244sk.py"']
    assert files[0].diff.startswith("diff --git a/train.py") and files[0].diff.endswith("+b\n")
    assert split_patch("") == ()


def test_run_without_code(run_dir):
    assert read_run_code(run_dir, adapter) is None


def test_run_with_snapshot(run_dir, tmp_path):
    snapshot = snapshot_into(run_dir, tmp_path)
    code = read_run_code(run_dir, adapter)
    assert code.kind == "snapshot" and code.id == snapshot.id and code.dir == str(run_dir / "code")
    [repo] = code.repos
    assert repo.path == "." and repo.remote is None and repo.base == repo.head
    assert [f.path for f in repo.files] == ["task.py", "train.py"]


def test_snapshot_wins_over_logged_diff(run_dir, tmp_path):
    (run_dir / "git").mkdir()
    (run_dir / "git" / "lab.diff").write_text(LOGGED)
    snapshot_into(run_dir, tmp_path)
    assert read_run_code(run_dir, adapter).kind == "snapshot"


def test_logged_diff_is_read_when_there_is_no_snapshot(run_dir):
    (run_dir / "git").mkdir()
    assert read_run_code(run_dir, adapter) is None  # rsl_rl's folder without a diff in it
    (run_dir / "git" / "lab.diff").write_text(LOGGED)
    code = read_run_code(run_dir, adapter)
    assert code.kind == "logged_diff" and code.id is None
    [repo] = code.repos
    assert (repo.path, repo.base, repo.head) == ("lab", "abc123", "abc123")
    assert repo.files == (FileDiff("train.py", LOGGED.partition("--- git diff ---\n")[2]),)


def test_logged_diff_without_its_sections_fails(run_dir):
    (run_dir / "git").mkdir()
    (run_dir / "git" / "lab.diff").write_text("not rsl_rl's format")
    with pytest.raises(ValueError, match="lacks rsl_rl's"):
        read_run_code(run_dir, adapter)


@pytest.fixture
def client(settings, run_dir):
    s = replace(settings, sources=(SourceCfg(name="loc", kind="local", adapter="rslrl", host=None,
                                             runs_path=str(run_dir.parent.parent), skip=()),))
    store = IndexStore(s.index_dir)
    try:
        build_index(s, store, now=2e9)
    finally:
        store.close()
    with TestClient(create_app(s, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        yield c


def test_api_run_code(client, run_dir, tmp_path):
    assert client.get("/api/run/code", params={"id": RID}).json() == {"code": None}
    snapshot = snapshot_into(run_dir, tmp_path)
    code = client.get("/api/run/code", params={"id": RID}).json()["code"]
    assert code["kind"] == "snapshot" and code["id"] == snapshot.id
    assert [f["path"] for f in code["repos"][0]["files"]] == ["task.py", "train.py"]
    assert client.get("/api/run/code", params={"id": f"loc/{EXP}/nope"}).status_code == 404


def test_api_run_code_with_a_bad_patch_is_an_error_with_the_reason(client, run_dir, tmp_path):
    snapshot = snapshot_into(run_dir, tmp_path)
    patch = run_dir / "code" / snapshot.repos[0].patch
    patch.write_bytes(b"not gzip")
    r = client.get("/api/run/code", params={"id": RID})
    assert r.status_code == 500 and "not a valid gzip" in r.json()["detail"]


def test_api_run_code_with_unreadable_snapshot_is_500(client, run_dir):
    (run_dir / "code").mkdir()
    r = client.get("/api/run/code", params={"id": RID})
    assert r.status_code == 500 and "has no manifest.json" in r.json()["detail"]
