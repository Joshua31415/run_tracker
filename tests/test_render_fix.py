"""Claude's fixes of failed renders (`tracker.render_fix`), `tracker render-try` and `[render.fix]`.
The lab is faked as in the runner tests (`tests/fake_play.py`); the lab checkout and the tracker
checkout are real git repositories in the test's folder; Claude is a function that edits the worktrees."""

import argparse
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from render_helpers import indexed, local_scene, make_lab, make_run
from test_config import LAB_SECTION, local_source, write_config

import tracker.render
from tracker import render_fix
from tracker.annotations import AnnotationStore
from tracker.api.app import create_app
from tracker.cli import _point_at_fix
from tracker.config import ConfigError, RenderFixCfg, load_settings
from tracker.render import plan_renders, render_job, try_job
from tracker.render_fix import (FAILED, FIXED, INTERRUPTED, NOT_FIXED, RUNNING, GivenUp, RenderFixer, error_key,
                                group, investigate, is_due, mark_interrupted, read_records, snapshot)
from tracker.render_manifest import read_failed
from tracker.visualizations import iteration_dir, visualization_dir

FAKE_PLAY = Path(__file__).with_name("fake_play.py")
RUN = "2026-01-01_00-00-00_a"
RID = f"loc/exp/{RUN}"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def make_repo(folder: Path, files: dict[str, str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.email", "test@example.com")
    git(folder, "config", "user.name", "Test")
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "start")
    return folder


@pytest.fixture
def scene(tmp_path, monkeypatch):
    """Settings with the fake play script, `[render.fix]`, a lab checkout and a tracker checkout (git
    repositories), and one run whose checkpoint failed `max_attempts` times."""
    monkeypatch.setattr(tracker.render, "PLAY_SCRIPT", FAKE_PLAY)
    tracker_repo = make_repo(tmp_path / "tracker", {"src/tracker/render.py": "# the renderer\n"})
    settings, root = local_scene(tmp_path, python=Path(sys.executable),
                                 env={"FAKE_MODE": "fail", "FAKE_RECORD": str(tmp_path / "record.json")},
                                 fix=RenderFixCfg(claude=Path("/no/claude"), tracker_repo=tracker_repo))
    make_lab(settings)
    make_repo(settings.render.lab_dir, {"lab.py": "BROKEN = True\n"})
    make_run(root, "exp", RUN)
    for _ in range(settings.render.max_attempts):
        store = indexed(settings)
        try:
            [job] = plan_renders(settings, store)[0]
        finally:
            store.close()
        assert not render_job(settings, job).ok
    return settings


def store_of(settings):
    return indexed(settings)


def fake_claude(edit: dict[str, str] | None = None, *, answer: dict | None = None, seen: list | None = None):
    """A stand-in for `call_claude`: writes `edit` (paths relative to the lab's worktree) and answers."""

    def call(settings, cfg, prompt, space):
        if seen is not None:
            seen.append((prompt, space))
        for name, text in (edit or {}).items():
            (space.lab / name).write_text(text)
        return {"total_cost_usd": 0.5, "structured_output": {
            "summary": "lab.py was broken", "diagnosis": "**broken**", "cause": "lab", "fixed": bool(edit),
            "verified": bool(edit), "verification": "try-render: ok", "commit_message": "Fix lab.py",
            "follow_up": "", **(answer or {})}}

    return call


# --- grouping and records ---------------------------------------------------------------------------

def test_error_key_leaves_out_paths_and_numbers():
    a = "play script exited with code 1: KeyError: 'mode' in /data/runs/exp/2026-01-01_a/params/env.yaml line 12"
    b = "play script exited with code 1: KeyError: 'mode' in /data/runs/exp/2026-02-03_b/params/env.yaml line 40"
    assert error_key(a) == error_key(b)
    assert error_key(a) != error_key("play script exited with code 1: KeyError: 'other'")


def test_group_by_error_and_lab_commit():
    checkpoints = [GivenUp("r1", "model_1.pt", "boom 1"), GivenUp("r2", "model_2.pt", "crash"),
                   GivenUp("r3", "model_3.pt", "boom 7")]
    groups = group(checkpoints, "abc")
    assert [[c.run_id for c in g.checkpoints] for g in groups] == [["r1", "r3"], ["r2"]]
    assert groups[0].error == "boom 1" and groups[0].lab_commit == "abc"
    assert group(checkpoints, "def")[0].key != groups[0].key  # another lab commit: investigated again


@pytest.mark.parametrize(("status", "age_s", "due"), [
    (FIXED, 10 ** 6, False), (NOT_FIXED, 10 ** 6, False), (RUNNING, 0, False), (INTERRUPTED, 0, True),
    (FAILED, 60, False), (FAILED, render_fix.RETRY_AFTER_S + 1, True),
])
def test_is_due(status, age_s, due):
    [g] = group([GivenUp("r", "model_1.pt", "boom")], "abc")
    assert is_due(g, [{"key": g.key, "status": status, "started_ts": 1000.0}], 1000.0 + age_s) is due
    assert is_due(g, [{"key": "other", "status": FIXED}], 0.0)


def test_mark_interrupted(tmp_path):
    settings, _ = local_scene(tmp_path)
    for fix_id, status in (("a", RUNNING), ("b", FIXED)):
        folder = render_fix.fixes_dir(settings) / fix_id
        folder.mkdir(parents=True)
        (folder / "fix.json").write_text(json.dumps({"id": fix_id, "status": status, "started_at": fix_id}))
    mark_interrupted(settings)
    assert {r["id"]: r["status"] for r in read_records(settings)} == {"a": INTERRUPTED, "b": FIXED}


# --- git ---------------------------------------------------------------------------------------------

def test_snapshot_holds_uncommitted_and_untracked_files_and_leaves_the_checkout_alone(tmp_path):
    repo = make_repo(tmp_path / "repo", {"a.py": "a\n", ".gitignore": "ignored/\n"})
    head = git(repo, "rev-parse", "HEAD")
    assert snapshot(repo) == head  # nothing changed
    (repo / "a.py").write_text("a changed\n")
    (repo / "new.py").write_text("new\n")
    (repo / "ignored").mkdir()
    (repo / "ignored/big.bin").write_text("x")
    git(repo, "add", "new.py")  # staged; the snapshot must not change what is staged
    status = git(repo, "status", "--porcelain")
    commit = snapshot(repo)
    assert git(repo, "rev-parse", f"{commit}^") == head
    assert git(repo, "show", f"{commit}:a.py") == "a changed" and git(repo, "show", f"{commit}:new.py") == "new"
    assert "ignored/big.bin" not in git(repo, "ls-tree", "-r", "--name-only", commit)
    assert git(repo, "status", "--porcelain") == status and git(repo, "rev-parse", "HEAD") == head


# --- the investigation -------------------------------------------------------------------------------

def test_given_up_checkpoints_are_found(scene):
    store = store_of(scene)
    try:
        [g] = render_fix.due_groups(scene, store, frozenset(), 0.0)
    finally:
        store.close()
    assert [(c.run_id, c.checkpoint) for c in g.checkpoints] == [(RID, "model_100.pt")]
    assert "boom" in g.error and g.lab_commit == git(scene.render.lab_dir, "rev-parse", "HEAD")


def test_a_fix_is_committed_to_a_branch_and_the_checkouts_stay_as_they_were(scene):
    lab = scene.render.lab_dir
    (lab / "wip.py").write_text("work in progress\n")  # uncommitted, untracked: the render used it
    status = git(lab, "status", "--porcelain")
    seen = []
    store = store_of(scene)
    try:
        [g] = render_fix.due_groups(scene, store, frozenset(), 0.0)
        record = investigate(scene, store, g, records=[], call=fake_claude({"lab.py": "BROKEN = False\n"}, seen=seen))
    finally:
        store.close()
    [(prompt, space)] = seen
    assert RID in prompt and "boom" in prompt and str(space.folder / "try-render") in prompt
    assert record["status"] == FIXED and record["summary"] == "lab.py was broken" and record["cost_usd"] == 0.5
    assert set(record["branches"]) == {"lab"}  # the tracker's worktree had no change: no branch
    branch = record["branches"]["lab"]
    assert git(lab, "show", f"{branch['branch']}:lab.py") == "BROKEN = False"
    assert git(lab, "show", f"{branch['branch']}:wip.py") == "work in progress"  # started from the checkout as it was
    assert git(lab, "log", "-1", "--format=%s", branch["branch"]) == "Fix lab.py"
    assert git(scene.render.fix.tracker_repo, "branch", "--list", "render-fix/*") == ""
    # The checkouts: unchanged, and no worktree is left.
    assert git(lab, "status", "--porcelain") == status and (lab / "lab.py").read_text() == "BROKEN = True\n"
    assert not space.lab.exists() and not space.tracker.exists()
    assert len(git(lab, "worktree", "list").splitlines()) == 1
    # The apply command puts the fix into the checkout with its uncommitted changes.
    subprocess.run(branch["apply"], shell=True, check=True)
    assert (lab / "lab.py").read_text() == "BROKEN = False\n" and (lab / "wip.py").exists()
    assert read_records(scene)[0]["status"] == FIXED


def test_no_change_is_not_fixed_and_leaves_no_branch(scene):
    store = store_of(scene)
    try:
        [g] = render_fix.due_groups(scene, store, frozenset(), 0.0)
        record = investigate(scene, store, g, records=[], call=fake_claude(answer={"cause": "run data"}))
    finally:
        store.close()
    assert record["status"] == NOT_FIXED and record["branches"] == {} and record["cause"] == "run data"
    assert git(scene.render.lab_dir, "branch", "--list", "render-fix/*") == ""


def test_a_failing_call_is_recorded_and_cleans_up(scene):
    def call(settings, cfg, prompt, space):
        (space.lab / "lab.py").write_text("half done\n")
        raise render_fix.FixError("Claude CLI timed out after 60 min")

    store = store_of(scene)
    try:
        [g] = render_fix.due_groups(scene, store, frozenset(), 0.0)
        record = investigate(scene, store, g, records=[], call=call)
    finally:
        store.close()
    assert record["status"] == FAILED and "timed out" in record["failure"]
    for repo in (scene.render.lab_dir, scene.render.fix.tracker_repo):
        assert git(repo, "branch", "--list", "render-fix/*") == ""
        assert len(git(repo, "worktree", "list").splitlines()) == 1


def test_a_refusing_commit_hook_does_not_lose_the_fix(scene):
    lab = scene.render.lab_dir
    hook = lab / ".git/hooks/pre-commit"
    hook.write_text("#!/bin/sh\necho 'submodules missing' >&2\nexit 1\n")
    hook.chmod(0o755)
    store = store_of(scene)
    try:
        [g] = render_fix.due_groups(scene, store, frozenset(), 0.0)
        record = investigate(scene, store, g, records=[], call=fake_claude({"lab.py": "BROKEN = False\n"}))
    finally:
        store.close()
    branch = record["branches"]["lab"]
    assert "submodules missing" in branch["hook_failure"]
    assert git(lab, "show", f"{branch['branch']}:lab.py") == "BROKEN = False"


def test_the_pass_investigates_each_error_once(scene):
    calls = []
    annotations = AnnotationStore(scene.annotations_db, scene.backups_dir)
    store = store_of(scene)
    try:
        fixer = RenderFixer(scene, store, annotations, call=fake_claude(seen=calls))
        assert [r["status"] for r in fixer.run_pass()] == [NOT_FIXED]
        assert fixer.run_pass() == [] and len(calls) == 1
        fixer.trigger()
        assert fixer.wait(10) and len(calls) == 1
    finally:
        store.close()
        annotations.close()


def test_the_pass_is_off_without_the_section(scene):
    settings = replace(scene, render=replace(scene.render, fix=None))
    annotations = AnnotationStore(settings.annotations_db, settings.backups_dir)
    try:
        fixer = RenderFixer(settings, None, annotations, call=fake_claude())
        assert not fixer.enabled and fixer.run_pass() == []
    finally:
        annotations.close()


def test_the_scripts_point_render_try_at_the_worktrees(scene, tmp_path):
    space = render_fix.Workspace(folder=tmp_path / "fix", tracker=tmp_path / "fix/tracker", lab=tmp_path / "fix/lab",
                                 tracker_repo=scene.render.fix.tracker_repo, lab_repo=scene.render.lab_dir)
    space.folder.mkdir()
    settings = replace(scene, lab_key_changes=scene.render.lab_dir / "keys/changes.yaml",
                       render=replace(scene.render, fix=replace(scene.render.fix, python_path=("pkg",))))
    render_fix.write_scripts(settings, settings.render.fix, space)
    script = (space.folder / "try-render").read_text()
    assert f"PYTHONPATH={space.tracker / 'src'}" in script and "render-try" in script
    assert f"--lab-dir {space.lab}" in script and f"--key-changes {space.lab / 'keys/changes.yaml'}" in script
    assert f"--python-path {space.lab / 'pkg'}" in script
    assert "--lab-folder" not in script  # the test lab's folder is in neither checkout


# --- render-try --------------------------------------------------------------------------------------

def test_try_job_renders_into_its_folder_only(scene, tmp_path):
    settings = replace(scene, render=replace(scene.render, env={**scene.render.env, "FAKE_MODE": "ok"}))
    store = store_of(settings)
    try:
        [job] = plan_renders(settings, store, force=True)[0]
    finally:
        store.close()
    folder = iteration_dir(settings, RID, job.iteration)
    failed_before = read_failed(folder)
    result = try_job(settings, job, tmp_path / "try")
    assert result.ok and {f"{v}.mp4" for v in job.variants} <= {p.name for p in (tmp_path / "try").iterdir()}
    assert (tmp_path / "try/play.log").is_file()
    assert read_failed(folder) == failed_before  # nothing recorded, nothing placed
    assert not any(visualization_dir(settings, RID).rglob("*.mp4"))
    failing = try_job(scene, job, tmp_path / "try2")
    assert not failing.ok and "boom" in failing.error and read_failed(folder) == failed_before


def test_render_try_points_the_config_at_the_worktrees(tmp_path):
    lab = tmp_path / "lab"
    (lab / "env/bin").mkdir(parents=True)
    path = write_config(tmp_path, sources=LAB_SECTION + local_source("loc", tmp_path / "runs")
                        + f'\n[render]\nlab_dir = "{lab}"\npython = "env/bin/python"\n[render.env]\nX = "1"\n')
    args = argparse.Namespace(lab_dir=str(tmp_path / "wt"), lab_folder=None, key_changes=str(tmp_path / "keys.yaml"),
                              python_path=[str(tmp_path / "wt/pkg")])
    settings = load_settings(path, patch=_point_at_fix(args))
    assert settings.render.lab_dir == tmp_path / "wt" and settings.render.python == lab / "env/bin/python"
    assert settings.render.env == {"X": "1", "PYTHONPATH": str(tmp_path / "wt/pkg")}
    assert settings.lab_key_changes == tmp_path / "keys.yaml"


# --- [render.fix] ------------------------------------------------------------------------------------

def render_config(tmp_path: Path, fix: str) -> Path:
    return write_config(tmp_path, sources=LAB_SECTION + local_source("loc", tmp_path / "runs")
                        + f'\n[render]\nlab_dir = "{tmp_path}"\npython = "/usr/bin/python3"\n{fix}')


def test_render_fix_is_off_without_the_section(tmp_path):
    assert load_settings(render_config(tmp_path, "")).render.fix is None


def test_render_fix_defaults(tmp_path):
    cfg = load_settings(render_config(tmp_path, "[render.fix]\n")).render.fix
    assert cfg.model == "claude-opus-5-5" and cfg.timeout_minutes == 60 and cfg.max_budget_usd == 10.0
    assert cfg.claude == Path("~/.local/bin/claude").expanduser() and (cfg.tracker_repo / ".git").exists()
    assert cfg.python_path == ()


@pytest.mark.parametrize(("line", "message"), [
    ('tracker_repo = "/nonexistent"', "render.fix.tracker_repo: not a git checkout"),
    ("max_budget_usd = 0", "render.fix.max_budget_usd"),
    ('python_path = ["/abs"]', "render.fix.python_path"),
    ('python_path = ["../up"]', "render.fix.python_path"),
    ('model = ""', "render.fix.model"),
    ("timeout_minutes = 0", "render.fix.timeout_minutes"),
    ("modle = 'x'", "render.fix"),
])
def test_render_fix_refuses_bad_values(tmp_path, line, message):
    with pytest.raises(ConfigError, match=message):
        load_settings(render_config(tmp_path, f"[render.fix]\n{line}\n"))


# --- the API -----------------------------------------------------------------------------------------

def test_fixes_route_lists_the_records(scene):
    folder = render_fix.fixes_dir(scene) / "20260101-000000-abc"
    folder.mkdir(parents=True)
    (folder / "fix.json").write_text(json.dumps({"id": "20260101-000000-abc", "status": RUNNING, "key": "k",
                                                 "started_at": "2026-01-01T00:00:00", "summary": None}))
    app = create_app(scene, start_scheduler=False, allowed_hosts=["testserver"])
    with TestClient(app) as client:
        body = client.get("/api/render/fixes").json()
    assert body["enabled"] and not body["running"] and body["current"] is None
    [fix] = body["fixes"]
    assert fix["id"] == "20260101-000000-abc" and fix["status"] == INTERRUPTED  # the server started after it
    assert "key" not in fix
