"""Runner tests. The lab is faked: `tests/fake_play.py` stands in for the play script and runs
under this Python; everything else (command line, placement, manifest, lock) is real."""

import errno
import fcntl
import json
import os
import shutil
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from render_helpers import indexed, local_scene, make_lab, make_run

import tracker.render
from tracker.config import RenderExperimentCfg
from tracker.render import RenderBusy, Skipped, plan_renders, render_all, render_job
from tracker.render_manifest import (
    MANIFEST_FILE,
    read_failed,
    read_manifest,
    write_manifest,
)
from tracker.visualizations import iteration_dir, visualization_dir

FAKE_PLAY = Path(__file__).with_name("fake_play.py")
RUN = "2026-01-01_00-00-00_a"
RID = f"loc/exp/{RUN}"


@pytest.fixture
def scene(tmp_path, monkeypatch):
    """(settings, runs root) with the fake play script; `set_mode(mode)` gives settings for a behavior."""
    monkeypatch.setattr(tracker.render, "PLAY_SCRIPT", FAKE_PLAY)
    settings, root = local_scene(tmp_path, python=Path(sys.executable),
                                 env={"MODEL_PATH": "/models/last.pt", "FAKE_MODE": "ok",
                                      "FAKE_RECORD": str(tmp_path / "record.json"),
                                      "FAKE_PIDS": str(tmp_path / "pids")})
    make_lab(settings)
    return settings, root


def with_mode(settings, mode):
    return replace(settings, render=replace(settings.render, env={**settings.render.env, "FAKE_MODE": mode}))


def the_job(settings, **kwargs):
    store = indexed(settings)
    try:
        [job] = plan_renders(settings, store, **kwargs)[0]
        return job
    finally:
        store.close()


def replan(settings):
    store = indexed(settings)
    try:
        return plan_renders(settings, store)
    finally:
        store.close()


def test_places_videos_and_manifest(scene):
    settings, root = scene
    make_run(root, "exp", RUN, modes=2)
    job = the_job(settings)
    result = render_job(settings, job)
    assert result.ok and result.error is None and result.run_id == RID
    assert result.rendered == ("mode_00.mp4", "mode_01.mp4") and result.diverged == ()
    folder = rendered(settings)
    assert sorted(p.name for p in folder.iterdir()) == ["mode_00.mp4", "mode_01.mp4", MANIFEST_FILE]
    assert (folder / "mode_01.mp4").read_bytes() == b"video mode_01.mp4 3"
    entry = read_manifest(folder)["mode_00.mp4"]
    assert entry["checkpoint"] == "model_100.pt" and entry["episodes"] == 3 and entry["seed"] == 42
    assert entry["task"] == "Walk-Modes" and entry["overrides"] == [] and entry["dropped_overrides"] == []
    assert entry["frames"] == 30 and entry["episodes_recorded"] == 3 and entry["diverged"] is None
    assert entry["lab_commit"] is None and entry["lab_dirty"] is False  # the fake lab is not a git checkout
    assert entry["rendered_at"]
    assert replan(settings) == ([], [Skipped(RID, "up to date", "model_100.pt")])
    assert list(settings.render_tmp_dir.iterdir()) == []
    assert result.checkpoint == "model_100.pt"
    # one log per checkpoint: two jobs of one run may render at the same time
    assert "starting the simulator" in (settings.render_logs_dir / RID / "iter_000100.log").read_text()


def test_diverged_video_is_recorded_and_up_to_date(scene):
    settings, root = scene
    settings = with_mode(settings, "diverged")
    make_run(root, "exp", RUN, modes=2)
    result = render_job(settings, the_job(settings))
    assert result.ok and result.rendered == ("mode_00.mp4", "mode_01.mp4") and result.diverged == ("mode_01.mp4",)
    assert read_manifest(rendered(settings))["mode_01.mp4"]["diverged"] == {"step": 36, "episode": 1}
    assert replan(settings) == ([], [Skipped(RID, "up to date", "model_100.pt")])


def test_manifest_records_the_task_hook(scene):
    settings, root = scene
    make_run(root, "exp", RUN, modes=2)
    assert render_job(settings, the_job(settings)).ok
    entries = read_manifest(rendered(settings))
    assert sorted(entries) == ["mode_00.mp4", "mode_01.mp4"]
    for entry in entries.values():
        assert entry["task_hook"] == "modes" and len(entry["task_hook_sha"]) == 64


def test_manifest_of_a_task_without_hook(scene):
    settings, root = scene
    settings = replace(settings, render=replace(settings.render,
                                                experiments={"exp": RenderExperimentCfg("Walk")}))
    make_run(root, "exp", RUN, modes=2)
    assert render_job(settings, the_job(settings)).ok
    [(name, entry)] = read_manifest(rendered(settings)).items()
    assert (name, entry["task_hook"], entry["task_hook_sha"]) == ("play.mp4", None, None)


def test_hook_change_does_not_make_videos_stale(scene):
    settings, root = scene
    make_run(root, "exp", RUN, modes=2)
    assert render_job(settings, the_job(settings)).ok
    folder = rendered(settings)
    entries = read_manifest(folder)
    write_manifest(folder, {name: {**entry, "task_hook_sha": "0" * 64} for name, entry in entries.items()})
    assert replan(settings) == ([], [Skipped(RID, "up to date", "model_100.pt")])


def old_state(settings, root):
    """Render a first checkpoint, then add a newer one. Returns (job for the newer one, bytes before)."""
    make_run(root, "exp", RUN, modes=2)
    assert render_job(settings, the_job(settings)).ok
    (root / "exp" / RUN / "model_200.pt").write_bytes(b"newer")
    folder = rendered(settings)
    return the_job(settings), {p.name: p.read_bytes() for p in folder.iterdir()}


def rendered(settings, run_id=RID, iteration=100):
    """The iteration folder of the run's checkpoint `model_<iteration>.pt`."""
    return iteration_dir(settings, run_id, iteration)


def folder_state(settings):
    return {p.name: p.read_bytes() for p in rendered(settings).iterdir()}


def assert_old_videos_kept(settings, before):
    """The folder's files and the manifest's video entries are as `before`; only the failure record changed."""
    after = folder_state(settings)
    assert {name: data for name, data in after.items() if name != MANIFEST_FILE} == \
        {name: data for name, data in before.items() if name != MANIFEST_FILE}
    assert read_manifest(rendered(settings)) == json.loads(before[MANIFEST_FILE])["videos"]


@pytest.mark.parametrize(("mode", "message"), [
    ("fail", "boom: the simulator crashed"),
    ("mismatch", "decimation: playback has 4"),
    ("noresult", "no result"),
    ("missingfile", "mode_00.mp4"),
    ("noframes", "mode_00.mp4"),
])
def test_failures_keep_old_videos(scene, mode, message):
    settings, root = scene
    job, before = old_state(settings, root)
    result = render_job(with_mode(settings, mode), job)
    assert not result.ok and result.rendered == () and message in result.error
    assert_old_videos_kept(settings, before)
    assert list(settings.render_tmp_dir.iterdir()) == []


def test_mismatch_error_is_the_mismatch_lines_only(scene):
    settings, root = scene
    make_run(root, "exp", RUN)
    result = render_job(with_mode(settings, "mismatch"), the_job(settings))
    assert result.error == "setup does not match the run: decimation: playback has 4, the run was trained with 20"


def process_gone(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except FileNotFoundError:
        return True


def test_timeout_kills_process_group(scene, tmp_path, monkeypatch):
    settings, root = scene
    monkeypatch.setattr(tracker.render, "SECONDS_PER_MINUTE", 0.1)  # 15 "minutes" are 1.5 s
    make_run(root, "exp", RUN)
    started = time.monotonic()
    result = render_job(with_mode(settings, "hang"), the_job(settings))
    assert time.monotonic() - started < 30
    assert not result.ok and "timed out" in result.error
    pids = [int(pid) for pid in (tmp_path / "pids").read_text().split()]
    deadline = time.monotonic() + 5
    while not all(process_gone(pid) for pid in pids) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert all(process_gone(pid) for pid in pids)
    assert [p.name for p in rendered(settings).iterdir()] == [MANIFEST_FILE]  # the failure, no video


def test_placement_failure_leaves_no_partial_files(scene, monkeypatch):
    settings, root = scene
    job, before = old_state(settings, root)
    real_copy, calls = shutil.copyfile, []

    def copy_until_full(src, dst, **kwargs):
        calls.append(dst)
        if len(calls) == 2:
            Path(dst).write_bytes(b"half")  # the disk fills up while the second video is copied
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_copy(src, dst, **kwargs)

    monkeypatch.setattr(tracker.render.shutil, "copyfile", copy_until_full)
    result = render_job(settings, job)
    assert not result.ok and "No space left" in result.error
    assert_old_videos_kept(settings, before)  # no .part files, old videos and manifest entries as they were
    # Not counted as a failed attempt: a full disk is not the run's fault, and retried syncs would
    # otherwise reach max_attempts within minutes and skip the run for good.
    assert read_failed(rendered(settings)) is None
    assert folder_state(settings)[MANIFEST_FILE] == before[MANIFEST_FILE]


def test_one_failure_does_not_stop_others(scene, monkeypatch):
    settings, root = scene
    make_run(root, "exp", RUN)
    make_run(root, "exp", "2026-01-02_00-00-00_b")
    real = tracker.render.render_job
    monkeypatch.setattr(tracker.render, "render_job",
                        lambda s, job: real(with_mode(s, "fail") if job.run_id == RID else s, job))
    seen = []
    store = indexed(settings)
    summary = render_all(settings, store, on_result=seen.append)
    store.close()
    assert [r.ok for r in summary.results] == [False, True] and summary.failed == 1 and summary.rendered == 1
    assert (rendered(settings, "loc/exp/2026-01-02_00-00-00_b") / "play.mp4").is_file()
    assert sorted(r.run_id for r in seen) == sorted(r.run_id for r in summary.results)


def test_render_all_reports_skips_and_passes_filters(scene):
    settings, root = scene
    make_run(root, "exp", RUN)
    make_run(root, "exp", "2026-01-02_00-00-00_b", checkpoints=())
    store = indexed(settings)
    summary = render_all(settings, store, episodes=5)
    assert summary.skipped == (Skipped("loc/exp/2026-01-02_00-00-00_b", "no checkpoint"),)
    assert (rendered(settings) / "play.mp4").read_bytes() == b"video play.mp4 5"
    again = render_all(settings, store, episodes=5)
    assert again.results == () and again.rendered == 0 and Skipped(RID, "up to date", "model_100.pt") in again.skipped
    forced = render_all(settings, store, episodes=5, force=True, run="_a")
    assert [r.run_id for r in forced.results] == [RID] and forced.skipped == ()
    store.close()


def test_parallel_runs(scene):
    settings, root = scene
    settings = replace(settings, render=replace(settings.render, parallel_runs=3))
    for day in range(1, 5):
        make_run(root, "exp", f"2026-01-0{day}_00-00-00_r")
    store = indexed(settings)
    summary = render_all(settings, store)
    store.close()
    assert summary.rendered == 4 and summary.failed == 0
    assert [r.run_id for r in summary.results] == sorted(r.run_id for r in summary.results)


def test_lock(scene, monkeypatch):
    monkeypatch.setattr(tracker.render, "LOCK_WAIT_S", 0.1)
    settings, root = scene
    make_run(root, "exp", RUN)
    store = indexed(settings)
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    with (settings.state_dir / "render.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(RenderBusy):
            render_all(settings, store)
    assert not rendered(settings).exists()
    assert render_all(settings, store).rendered == 1
    assert render_all(settings, store, force=True).rendered == 1  # the lock is released after each call
    store.close()


def test_render_all_needs_config_and_disk(scene, tmp_path):
    settings, root = scene
    store = indexed(settings)
    with pytest.raises(RuntimeError, match=r"\[render\]"):
        render_all(replace(settings, render=None), store)
    with pytest.raises(RuntimeError, match="not mounted"):
        render_all(replace(settings, require_mount=tmp_path / "not-a-mount"), store)
    store.close()


def test_env_cwd_and_command_line(scene, tmp_path):
    settings, root = scene
    run_dir = make_run(root, "exp", RUN, modes=2)
    assert render_job(settings, the_job(settings)).ok
    record = json.loads((tmp_path / "record.json").read_text())
    assert record["cwd"] == str(settings.render.lab_dir) and record["model"] == "/models/last.pt"
    argv = record["argv"]
    assert argv[argv.index("--expect-env-yaml") + 1] == str(run_dir / "params/env.yaml")
    assert argv[argv.index("--"):] == ["--", "--task", "Walk-Modes",
                                       "--checkpoint", str(run_dir / "model_100.pt"), "--num_envs", "2", "--seed", "42"]
    assert Path(argv[argv.index("--output-dir") + 1]).parent == settings.render_tmp_dir


def test_mirror_untouched(scene):
    settings, root = scene
    run_dir = make_run(root, "exp", RUN, modes=2)

    def snapshot():
        return sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in [run_dir, *run_dir.rglob("*")])

    job, before = the_job(settings), snapshot()
    assert render_job(settings, job).ok
    assert snapshot() == before


def test_other_videos_in_the_manifest_are_kept(scene):
    settings, root = scene
    make_run(root, "exp", RUN)
    assert render_job(settings, the_job(settings)).ok
    folder = rendered(settings)
    manifest = json.loads((folder / MANIFEST_FILE).read_text())
    manifest["videos"]["by_hand.mp4"] = {"checkpoint": "x"}
    (folder / MANIFEST_FILE).write_text(json.dumps(manifest))
    assert render_job(settings, the_job(settings, force=True)).ok
    assert sorted(read_manifest(folder)) == ["by_hand.mp4", "play.mp4"]


def test_disk_gone_before_placement_fails_the_run(scene, tmp_path, monkeypatch):
    settings, root = scene
    make_run(root, "exp", RUN)
    job = the_job(settings)
    monkeypatch.setattr(type(settings), "data_root_available", lambda self: False)
    result = render_job(settings, job)
    assert not result.ok and "not mounted" in result.error
    assert not settings.visualizations_root.exists()  # nothing was written under the bare mount point


def test_interrupt_kills_the_play_process(scene, tmp_path):
    import os
    import signal
    import threading

    settings, root = scene
    settings = with_mode(settings, "hang")
    make_run(root, "exp", RUN)
    store = indexed(settings)
    pids_file = tmp_path / "pids"

    def interrupt_when_started():
        deadline = time.monotonic() + 20
        while not pids_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        os.kill(os.getpid(), signal.SIGINT)  # a real signal, as Ctrl-C sends: it wakes the waiting main thread

    threading.Thread(target=interrupt_when_started, daemon=True).start()
    started = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        render_all(settings, store)
    store.close()
    assert time.monotonic() - started < 30  # not the 60 s the fake would sleep
    pids = [int(pid) for pid in pids_file.read_text().split()]
    deadline = time.monotonic() + 5
    while not all(process_gone(pid) for pid in pids) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert all(process_gone(pid) for pid in pids)
    assert list(settings.render_tmp_dir.iterdir()) == []
    assert not rendered(settings).exists()  # an interrupted render is not a failure of the run
    assert not render_job(with_mode(settings, "fail"), the_job(settings)).ok
    assert read_failed(rendered(settings))["attempts"] == 1  # and later failures count again


def test_leftover_temp_folders_are_removed_at_start(scene):
    settings, root = scene
    make_run(root, "exp", RUN)
    stale = settings.render_tmp_dir / "left-by-a-killed-render"
    stale.mkdir(parents=True)
    (stale / "mode_00.mp4").write_bytes(b"x")
    store = indexed(settings)
    assert render_all(settings, store).rendered == 1
    store.close()
    assert list(settings.render_tmp_dir.iterdir()) == []


def test_render_all_writes_its_progress(scene, monkeypatch):
    from tracker.render_progress import is_render_running, read_progress
    settings, root = scene
    make_run(root, "exp", RUN)
    make_run(root, "exp", "2026-01-02_00-00-00_b")
    assert read_progress(settings) is None and not is_render_running(settings)
    real = tracker.render.render_job
    seen = []

    def watched(s, job):
        seen.append((read_progress(s), is_render_running(s)))  # what the server sees while this run renders
        return real(with_mode(s, "fail") if job.run_id == RID else s, job)

    monkeypatch.setattr(tracker.render, "render_job", watched)
    store = indexed(settings)
    render_all(settings, store)
    (first, running_first), (second, running_second) = seen
    assert running_first and running_second
    assert (first.total, first.done, first.failed, first.current, first.finished_at) == (2, 0, 0, (RID,), None)
    assert (second.done, second.failed, second.visualizations_done) == (1, 1, 0)
    assert second.current == ("loc/exp/2026-01-02_00-00-00_b",)
    end = read_progress(settings)
    assert (end.total, end.done, end.failed, end.visualizations_total, end.visualizations_done, end.current) == (2, 2, 1, 2, 1, ())
    assert end.finished_at is not None and not is_render_running(settings)
    render_all(settings, store)  # nothing left to do but the failed run
    assert read_progress(settings).total == 1
    store.close()


def test_render_with_nothing_to_do_keeps_the_last_progress(scene):
    # A render after each interval sync usually has nothing to do; the header's summary of the last
    # render that did something stays.
    from tracker.render_progress import progress_path
    settings, root = scene
    make_run(root, "exp", RUN)
    store = indexed(settings)
    assert render_all(settings, store).rendered == 1
    before = progress_path(settings).read_bytes()
    summary = render_all(settings, store)
    store.close()
    assert summary.results == () and [skip.reason for skip in summary.skipped] == ["up to date"]
    assert progress_path(settings).read_bytes() == before


def test_render_status_route(scene):
    from fastapi.testclient import TestClient

    from tracker.api.app import create_app
    settings, root = scene
    make_run(root, "exp", RUN)
    store = indexed(settings)
    with TestClient(create_app(settings, start_scheduler=False, allowed_hosts=["testserver"])) as client:
        assert client.get("/api/render/status").json() == {"enabled": True, "running": False, "progress": None}
        render_all(settings, store)
        status = client.get("/api/render/status").json()
        assert status["running"] is False
        assert (status["progress"]["total"], status["progress"]["done"], status["progress"]["current"]) == (1, 1, [])
        with (settings.state_dir / "render.lock").open("w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            assert client.get("/api/render/status").json()["running"] is True
        (settings.state_dir / "render_progress.json").write_text("{broken")
        assert client.get("/api/render/status").json()["progress"] is None
    store.close()


def test_render_waits_briefly_for_the_lock(scene):
    # The dashboard's status probe holds a shared lock for a moment; a render starting then must not be skipped.
    import threading
    settings, root = scene
    make_run(root, "exp", RUN)
    store = indexed(settings)
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    with (settings.state_dir / "render.lock").open("w") as probe:
        fcntl.flock(probe, fcntl.LOCK_SH)
        threading.Timer(0.3, fcntl.flock, args=(probe, fcntl.LOCK_UN)).start()
        assert render_all(settings, store).rendered == 1
    with (settings.state_dir / "render.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        started = time.monotonic()
        with pytest.raises(RenderBusy):
            render_all(settings, store, force=True)
        assert time.monotonic() - started <= 2.5
    store.close()


def test_lab_version_takes_no_git_locks(monkeypatch, tmp_path):
    commands = []

    def fake_run(cmd, **kwargs):
        commands.append(cmd)
        return tracker.render.subprocess.CompletedProcess(cmd, 0, stdout="abc\n", stderr="")

    monkeypatch.setattr(tracker.render.subprocess, "run", fake_run)
    assert tracker.render.read_lab_version(tmp_path) == ("abc", True)
    assert ["git", "-C", str(tmp_path), "--no-optional-locks", "status", "--porcelain"] in commands


def test_failed_render_is_recorded(scene, monkeypatch):
    settings, root = scene
    commit = {"now": "abc"}
    monkeypatch.setattr(tracker.render, "read_lab_commit", lambda lab_dir: commit["now"])
    job, before = old_state(settings, root)
    failing = with_mode(settings, "fail")
    result = render_job(failing, job)
    assert not result.ok
    folder = rendered(settings, iteration=200)  # recorded with the checkpoint that failed
    assert read_failed(rendered(settings)) is None
    failed = read_failed(folder)
    assert failed["attempts"] == 1 and failed["error"] == result.error and "boom" in failed["error"]
    assert (failed["checkpoint"], failed["episodes"], failed["seed"], failed["same_start"], failed["lab_commit"]) \
        == ("model_200.pt", 3, 42, True, "abc")
    assert failed["task_hook"] == "modes" and len(failed["task_hook_sha"]) == 64
    assert failed["failed_at"]
    assert_old_videos_kept(settings, before)
    render_job(failing, job)
    assert read_failed(folder)["attempts"] == 2
    [skipped] = replan(settings)[1]
    one_line = "; ".join(line.strip() for line in result.error.splitlines() if line.strip())
    assert "\n" in result.error and skipped == Skipped(RID, f"failed before: {one_line}", "model_200.pt")
    commit["now"] = "def"  # the lab changed: the run is tried again, and its count starts again
    [again] = replan(settings)[0]
    render_job(failing, again)
    assert (read_failed(folder)["attempts"], read_failed(folder)["lab_commit"]) == (1, "def")


def test_success_clears_failed(scene):
    settings, root = scene
    make_run(root, "exp", RUN)
    job = the_job(settings)
    assert not render_job(with_mode(settings, "fail"), job).ok
    folder = rendered(settings)
    assert read_failed(folder) is not None
    assert render_job(settings, job).ok
    assert read_failed(folder) is None and "failed" not in json.loads((folder / MANIFEST_FILE).read_text())


def test_mode_diverged_at_step_zero(scene):
    settings, root = scene
    job, _ = old_state(settings, root)  # mode_00.mp4 and mode_01.mp4 of an older checkpoint
    result = render_job(with_mode(settings, "diverged0"), job)
    assert result.ok and result.error is None
    assert result.rendered == ("mode_01.mp4",) and result.no_frames == ("mode_00.mp4",) and result.diverged == ()
    folder = rendered(settings, iteration=200)
    assert sorted(p.name for p in folder.iterdir()) == ["mode_01.mp4", MANIFEST_FILE]
    assert sorted(folder_state(settings)) == ["mode_00.mp4", "mode_01.mp4", MANIFEST_FILE]  # the older checkpoint's
    entry = read_manifest(folder)["mode_00.mp4"]
    assert entry["checkpoint"] == "model_200.pt" and entry["frames"] == 0
    assert entry["diverged"] == {"step": 0, "episode": 0}
    assert read_manifest(folder)["mode_01.mp4"]["frames"] == 30
    assert replan(settings) == ([], [Skipped(RID, "up to date", "model_200.pt")])


def test_videos_outside_the_plan_are_removed(scene):
    settings, root = scene
    run_dir = make_run(root, "exp", RUN)
    assert render_job(settings, the_job(settings)).ok
    folder = rendered(settings)
    (folder / "by_hand.mp4").write_bytes(b"mine")  # not in the manifest: never touched
    (run_dir / "params/env.yaml").write_text("decimation: 4\ncommands:\n  mode:\n    num_modes: 2\n")
    job = the_job(settings)
    assert job.visualizations == ("mode_00.mp4", "mode_01.mp4")
    assert render_job(settings, job).ok
    assert sorted(folder_state(settings)) == ["by_hand.mp4", "mode_00.mp4", "mode_01.mp4", MANIFEST_FILE]
    assert sorted(read_manifest(folder)) == ["mode_00.mp4", "mode_01.mp4"]
    assert (folder / "by_hand.mp4").read_bytes() == b"mine"

    (run_dir / "params/env.yaml").write_text("decimation: 4\ncommands:\n  mode:\n    num_modes: 1\n")
    assert render_job(settings, the_job(settings, force=True)).ok  # fewer modes; mode_00.mp4 alone is up to date
    assert sorted(folder_state(settings)) == ["by_hand.mp4", "mode_00.mp4", MANIFEST_FILE]
    assert sorted(read_manifest(folder)) == ["mode_00.mp4"]


def self_playing(settings, monkeypatch, variants) -> None:
    """Make the `modes` hook one that plays its task itself and names `variants`; the fake play script is
    its file."""
    hook = settings.profile.task_hook("Walk-Modes")
    monkeypatch.setattr(settings.profile, "task_hook", lambda task: replace(
        hook, plays_itself=True, path=FAKE_PLAY, variants=lambda config: list(variants)))


def test_an_image_is_placed_and_recorded_with_the_videos(scene, monkeypatch):
    """An image variant goes the way of a video: placed, recorded without the video-only keys, up to
    date afterwards, and stale once its file is gone."""
    settings, root = scene
    make_run(root, "exp", RUN)
    self_playing(settings, monkeypatch, ["clip", "map.png"])
    job = the_job(settings)
    assert job.visualizations == ("clip.mp4", "map.png")
    result = render_job(settings, job)
    assert result.ok and result.rendered == ("clip.mp4", "map.png") and result.diverged == ()
    folder = rendered(settings)
    assert sorted(p.name for p in folder.iterdir()) == ["clip.mp4", "map.png", MANIFEST_FILE]
    assert (folder / "map.png").read_bytes() == b"image map.png"
    entries = read_manifest(folder)
    assert entries["clip.mp4"]["frames"] == 30 and entries["clip.mp4"]["episodes_recorded"] == 3
    image = entries["map.png"]
    assert not {"frames", "episodes_recorded", "diverged"} & image.keys()
    assert (image["checkpoint"], image["episodes"], image["seed"]) == ("model_100.pt", 3, 42) and image["rendered_at"]
    assert replan(settings) == ([], [Skipped(RID, "up to date", "model_100.pt")])
    (folder / "map.png").unlink()
    assert [job.reason for job in replan(settings)[0]] == ["missing file"]


def test_an_image_that_was_not_written_fails_the_render(scene, monkeypatch):
    """A reported image without a file fails the checkpoint's render, and nothing of it is placed."""
    settings, root = scene
    settings = with_mode(settings, "missingimage")
    make_run(root, "exp", RUN)
    self_playing(settings, monkeypatch, ["clip", "map.png", "curve.jpg"])
    result = render_job(settings, the_job(settings))
    assert not result.ok and result.error == "no image was written for map.png, curve.jpg"
    folder = rendered(settings)
    assert sorted(p.name for p in folder.iterdir()) == [MANIFEST_FILE]
    assert read_manifest(folder) == {} and read_failed(folder)["error"] == result.error


def test_an_image_the_play_script_does_not_report_fails_the_render(scene, monkeypatch):
    """A file in the output folder is not enough: the play script must report the image."""
    settings, root = scene
    make_run(root, "exp", RUN)
    self_playing(settings, monkeypatch, ["clip", "map.png"])
    job = replace(the_job(settings), variants=("clip",))  # the script is asked for the video only
    run_play = tracker.render._run_play

    def with_unreported_image(profile, render, job, tmp, log_path):
        (tmp / "map.png").write_bytes(b"written, not reported")
        return run_play(profile, render, job, tmp, log_path)

    monkeypatch.setattr(tracker.render, "_run_play", with_unreported_image)
    result = render_job(settings, job)
    assert not result.ok and result.error == "no image was written for map.png"


def test_a_render_of_images_only(scene, monkeypatch):
    settings, root = scene
    make_run(root, "exp", RUN)
    self_playing(settings, monkeypatch, ["map.png", "curve.webp"])
    result = render_job(settings, the_job(settings))
    assert result.ok and result.rendered == ("map.png", "curve.webp")
    assert sorted(read_manifest(rendered(settings))) == ["curve.webp", "map.png"]
    assert replan(settings) == ([], [Skipped(RID, "up to date", "model_100.pt")])


def test_an_image_outside_the_plan_is_removed(scene, monkeypatch):
    settings, root = scene
    make_run(root, "exp", RUN)
    self_playing(settings, monkeypatch, ["clip", "map.png"])
    assert render_job(settings, the_job(settings)).ok
    folder = rendered(settings)
    (folder / "by_hand.png").write_bytes(b"mine")  # not in the manifest: never touched
    self_playing(settings, monkeypatch, ["clip"])
    assert render_job(settings, the_job(settings, force=True)).ok
    assert sorted(p.name for p in folder.iterdir()) == ["by_hand.png", "clip.mp4", MANIFEST_FILE]
    assert sorted(read_manifest(folder)) == ["clip.mp4"]


def test_hand_placed_image_is_not_overwritten(scene, monkeypatch):
    settings, root = scene
    make_run(root, "exp", RUN)
    self_playing(settings, monkeypatch, ["clip", "map.png"])
    folder = rendered(settings)
    folder.mkdir(parents=True)
    (folder / "map.png").write_bytes(b"mine")
    result = render_job(settings, the_job(settings))
    assert not result.ok and "map.png" in result.error and "was not made by a render" in result.error
    assert (folder / "map.png").read_bytes() == b"mine" and not (folder / "clip.mp4").exists()


def test_a_manifest_name_outside_the_folder_is_never_removed(scene):
    settings, root = scene
    make_run(root, "exp", RUN)
    assert render_job(settings, the_job(settings)).ok
    folder = rendered(settings)
    outside = folder.parent / "outside.mp4"
    outside.write_bytes(b"not the render's")
    entries = read_manifest(folder)
    write_manifest(folder, {**entries, "../outside.mp4": entries["play.mp4"]})  # a manifest edited by hand
    assert render_job(settings, the_job(settings, force=True)).ok
    assert outside.read_bytes() == b"not the render's"


def test_hand_placed_video_is_not_overwritten(scene, tmp_path):
    settings, root = scene
    make_run(root, "exp", RUN, modes=2)
    folder = rendered(settings)
    folder.mkdir(parents=True)
    (folder / "mode_00.mp4").write_bytes(b"mine")
    result = render_job(settings, the_job(settings))
    assert not result.ok and "mode_00.mp4" in result.error and "move or delete it" in result.error
    assert folder_state(settings) == {"mode_00.mp4": b"mine"}  # nothing placed, and no failure recorded
    assert not (tmp_path / "record.json").exists()  # the play script was not started
    (folder / "mode_00.mp4").unlink()
    assert render_job(settings, the_job(settings)).ok


def test_termination_differences_are_recorded(scene):
    settings, root = scene
    make_run(root, "exp", RUN, modes=2)
    differences = {"only_in_playback": ["fell_over"], "only_in_run": []}
    noted = replace(settings, render=replace(settings.render, env={
        **settings.render.env, "FAKE_TERMINATIONS": json.dumps(differences)}))
    result = render_job(noted, the_job(settings))
    assert result.ok and result.termination_differences == differences
    folder = rendered(settings)
    assert read_manifest(folder)["mode_00.mp4"]["termination_differences"] == differences
    assert replan(settings) == ([], [Skipped(RID, "up to date", "model_100.pt")])  # a difference does not make videos stale

    none = replace(settings, render=replace(settings.render, env={
        **settings.render.env, "FAKE_TERMINATIONS": json.dumps({"only_in_playback": [], "only_in_run": []})}))
    result = render_job(none, the_job(settings, force=True))
    assert result.ok and result.termination_differences is None
    assert read_manifest(folder)["mode_00.mp4"]["termination_differences"] is None
    assert render_job(settings, the_job(settings, force=True)).termination_differences is None  # an older play script


def test_sections_not_compared_are_recorded(scene):
    settings, root = scene
    make_run(root, "exp", RUN, modes=2)
    sections = ["commands", "actions", "observations"]
    direct = replace(settings, render=replace(settings.render, env={
        **settings.render.env, "FAKE_NOT_COMPARED": json.dumps(sections)}))
    assert render_job(direct, the_job(settings)).ok
    folder = rendered(settings)
    assert read_manifest(folder)["mode_00.mp4"]["sections_not_compared"] == sections
    assert replan(settings) == ([], [Skipped(RID, "up to date", "model_100.pt")])  # the note does not make videos stale

    # Every section compared, or a play script that does not report it: no key, as in older entries.
    for env in ({"FAKE_NOT_COMPARED": "[]"}, {}):
        manager = replace(settings, render=replace(settings.render, env={**settings.render.env, **env}))
        assert render_job(manager, the_job(settings, force=True)).ok
        assert "sections_not_compared" not in read_manifest(folder)["mode_00.mp4"]


def test_unreadable_manifest_blocks_the_render(scene, tmp_path):
    settings, root = scene
    make_run(root, "exp", RUN, modes=2)
    assert render_job(settings, the_job(settings)).ok
    folder = rendered(settings)
    (folder / MANIFEST_FILE).write_text('{"version": 1, "vid')
    (tmp_path / "record.json").unlink()
    before = folder_state(settings)
    result = render_job(settings, the_job(settings))
    assert not result.ok and str(folder / MANIFEST_FILE) in result.error and "cannot be read" in result.error
    assert "not made by a render" not in result.error
    assert folder_state(settings) == before  # nothing deleted, overwritten or recorded
    assert not (tmp_path / "record.json").exists()  # the play script was not started


def test_lab_version_is_read_before_the_videos_are_placed(scene, monkeypatch):
    settings, root = scene
    make_run(root, "exp", RUN)
    placed_before = []
    monkeypatch.setattr(tracker.render, "read_lab_version", lambda lab_dir: (
        placed_before.append((rendered(settings) / "play.mp4").exists()) or ("abc", False)))
    assert render_job(settings, the_job(settings)).ok
    assert placed_before == [False]


def test_render_writes_into_the_iteration_folder(scene):
    settings, root = scene
    make_run(root, "exp", RUN, modes=2, checkpoints=("model_9999.pt",))
    own = visualization_dir(settings, RID)
    own.mkdir(parents=True)
    (own / "mode_00.mp4").write_bytes(b"mine")  # a planned name, but in the run's own files
    (own / "mine.mp4").write_bytes(b"mine too")
    job = the_job(settings)
    assert job.iteration == 9999
    result = render_job(settings, job)
    assert result.ok, result.error
    folder = own / "iter_009999"
    assert sorted(p.name for p in folder.iterdir()) == ["mode_00.mp4", "mode_01.mp4", MANIFEST_FILE]
    assert (folder / "mode_00.mp4").read_bytes() == b"video mode_00.mp4 3"
    assert read_manifest(folder)["mode_01.mp4"]["checkpoint"] == "model_9999.pt"
    assert {p.name: p.is_file() and p.read_bytes() for p in own.iterdir()} == {
        "iter_009999": False, "mode_00.mp4": b"mine", "mine.mp4": b"mine too"}
    assert replan(settings) == ([], [Skipped(RID, "up to date", "model_9999.pt")])


def test_render_all_moves_flat_videos_first(scene, tmp_path):
    settings, root = scene
    make_run(root, "exp", RUN, modes=2, checkpoints=("model_9999.pt",))
    job = the_job(settings)
    folder = visualization_dir(settings, RID)
    folder.mkdir(parents=True)
    for name in job.visualizations:
        (folder / name).write_bytes(b"rendered before")
    write_manifest(folder, {name: {"checkpoint": "model_9999.pt", "episodes": job.episodes, "seed": job.seed,
                                   "same_start": settings.render.same_start, "diverged": None}
                            for name in job.visualizations})
    store = indexed(settings)
    summary = render_all(settings, store)
    store.close()
    assert summary.results == () and summary.skipped == (Skipped(RID, "up to date", "model_9999.pt"),)
    assert not (tmp_path / "record.json").exists()  # nothing was rendered again
    assert (folder / "iter_009999" / "mode_00.mp4").read_bytes() == b"rendered before"
    assert sorted(p.name for p in folder.iterdir()) == ["iter_009999"]


# Every kept checkpoint (`[sync] checkpoint_every`) is rendered.

KEPT = ("model_2500.pt", "model_5000.pt", "model_9999.pt")


def test_one_checkpoint_failing_does_not_stop_the_others(scene, monkeypatch):
    settings, root = scene
    settings = replace(settings, sync_checkpoint_every=2500)
    make_run(root, "exp", RUN, checkpoints=KEPT)
    real = tracker.render.render_job
    monkeypatch.setattr(tracker.render, "render_job",
                        lambda s, job: real(with_mode(s, "fail") if job.iteration == 5000 else s, job))
    store = indexed(settings)
    summary = render_all(settings, store)
    store.close()
    assert [(r.checkpoint, r.ok) for r in summary.results] == [
        ("model_9999.pt", True), ("model_5000.pt", False), ("model_2500.pt", True)]
    for iteration in (9999, 2500):
        assert (rendered(settings, iteration=iteration) / "play.mp4").read_bytes() == b"video play.mp4 3"
        assert read_failed(rendered(settings, iteration=iteration)) is None
    assert read_failed(rendered(settings, iteration=5000))["checkpoint"] == "model_5000.pt"
    assert not (rendered(settings, iteration=5000) / "play.mp4").exists()
    assert [job.iteration for job in replan(settings)[0]] == [5000]


def test_progress_counts_jobs(scene, monkeypatch):
    from tracker.render_progress import read_progress
    settings, root = scene
    settings = replace(settings, sync_checkpoint_every=2500)
    make_run(root, "exp", RUN, checkpoints=KEPT)
    make_run(root, "exp", "2026-01-02_00-00-00_b")
    real = tracker.render.render_job
    seen = []

    def watched(s, job):
        seen.append(read_progress(s))
        return real(s, job)

    monkeypatch.setattr(tracker.render, "render_job", watched)
    store = indexed(settings)
    render_all(settings, store)
    store.close()
    assert [(p.total, p.done, p.current) for p in seen] == [
        (4, 0, (RID,)), (4, 1, (RID,)), (4, 2, (RID,)), (4, 3, ("loc/exp/2026-01-02_00-00-00_b",))]
    end = read_progress(settings)
    assert (end.total, end.done, end.failed, end.visualizations_total, end.visualizations_done, end.current) == (4, 4, 0, 4, 4, ())


def test_progress_names_a_run_once_while_two_of_its_jobs_render(scene):
    from tracker.render_progress import ProgressWriter, RenderProgress
    settings, root = scene
    progress = ProgressWriter(settings, RenderProgress(started_at=0.0, total=3))
    progress.start(RID)
    progress.start(RID)
    progress.start("loc/exp/b")
    assert progress.progress.current == (RID, "loc/exp/b")
    progress.end(RID, ok=True, visualizations=1)
    assert progress.progress.current == (RID, "loc/exp/b")  # its other job still renders
    progress.end(RID, ok=True, visualizations=1)
    assert progress.progress.current == ("loc/exp/b",)


def test_videos_of_a_checkpoint_gone_from_the_mirror_stay(scene):
    settings, root = scene
    run_dir = make_run(root, "exp", RUN, checkpoints=KEPT)
    store = indexed(settings)
    assert render_all(replace(settings, sync_checkpoint_every=2500), store).rendered == 3
    before = {p.name: p.read_bytes() for p in rendered(settings, iteration=2500).iterdir()}
    (run_dir / "model_2500.pt").unlink()  # the sync removed it: `checkpoint_every` is now 5000
    settings = replace(settings, sync_checkpoint_every=5000)
    assert replan(settings) == ([], [Skipped(RID, "up to date", "model_9999.pt"),
                                     Skipped(RID, "up to date", "model_5000.pt")])
    summary = render_all(settings, store, force=True)
    store.close()
    assert [r.checkpoint for r in summary.results] == ["model_9999.pt", "model_5000.pt"]
    assert {p.name: p.read_bytes() for p in rendered(settings, iteration=2500).iterdir()} == before


def test_a_run_whose_videos_cannot_be_moved_is_not_rendered(scene, monkeypatch):
    import tracker.visualizations
    settings, root = scene
    other = "loc/exp/2026-01-02_00-00-00_b"
    make_run(root, "exp", RUN, checkpoints=("model_9999.pt",))
    make_run(root, "exp", "2026-01-02_00-00-00_b")
    folder = visualization_dir(settings, RID)
    folder.mkdir(parents=True)
    (folder / "play.mp4").write_bytes(b"rendered before")
    write_manifest(folder, {"play.mp4": {"checkpoint": "model_9999.pt", "episodes": 3, "seed": 42,
                                         "same_start": True, "diverged": None}})
    real = tracker.visualizations.write_manifest

    def failing(target, *args, **kwargs):
        if folder in target.parents:
            raise OSError(5, "Input/output error")
        return real(target, *args, **kwargs)

    monkeypatch.setattr(tracker.visualizations, "write_manifest", failing)
    seen = []
    store = indexed(settings)
    summary = render_all(settings, store, on_result=seen.append)
    assert [(r.run_id, r.ok) for r in summary.results] == [(RID, False), (other, True)]
    assert summary.results[0].error == ("could not move its videos into iteration folders: "
                                        "OSError: [Errno 5] Input/output error")
    assert summary.failed == 1 and seen[0] == summary.results[0]
    assert not rendered(settings, iteration=9999).exists()  # not rendered again, and no failure recorded
    assert sorted(p.name for p in folder.iterdir()) == ["play.mp4", MANIFEST_FILE]
    # Outside the filters, a run whose move failed is not reported.
    assert [r.run_id for r in render_all(settings, store, run="_b", force=True).results] == [other]
    store.close()


def unlistable(monkeypatch, folder: Path) -> None:
    """`folder.iterdir()` raises, as for a folder that cannot be read (EACCES, EIO)."""
    real = Path.iterdir

    def iterdir(self):
        if self == folder:
            raise PermissionError(13, "Permission denied", str(folder))
        return real(self)

    monkeypatch.setattr(Path, "iterdir", iterdir)


def test_a_run_whose_video_folder_cannot_be_listed_fails_alone(scene, monkeypatch):
    settings, root = scene
    other = "loc/exp/2026-01-02_00-00-00_b"
    make_run(root, "exp", RUN)
    make_run(root, "exp", "2026-01-02_00-00-00_b")
    folder = visualization_dir(settings, RID)
    folder.mkdir(parents=True)  # no flat render.json: the move does not list it, the plan does
    unlistable(monkeypatch, folder)
    jobs, skipped = replan(settings)
    assert [job.run_id for job in jobs] == [other]
    assert skipped == [Skipped(RID, f"could not read its files: PermissionError: [Errno 13] Permission denied: "
                                    f"'{folder}'", error=True)]
    seen = []
    store = indexed(settings)
    summary = render_all(settings, store, on_result=seen.append)
    store.close()
    assert [(r.run_id, r.ok, r.checkpoint) for r in summary.results] == [(RID, False, None), (other, True, "model_100.pt")]
    assert summary.results[0].error == skipped[0].reason and summary.skipped == () and summary.failed == 1
    assert seen[0] == summary.results[0]
    assert not rendered(settings).exists() and not (settings.render_logs_dir / RID).exists()  # not tried, not recorded


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads any folder")
def test_a_run_whose_video_folder_cannot_be_read_fails_alone(scene):
    settings, root = scene
    other = "loc/exp/2026-01-02_00-00-00_b"
    make_run(root, "exp", RUN)
    make_run(root, "exp", "2026-01-02_00-00-00_b")
    folder = visualization_dir(settings, RID)
    folder.mkdir(parents=True)
    folder.chmod(0)  # the move and the plan both fail on it
    try:
        store = indexed(settings)
        summary = render_all(settings, store)
        store.close()
    finally:
        folder.chmod(0o755)
    assert [(r.run_id, r.ok) for r in summary.results] == [(RID, False), (other, True)]
    assert "Permission denied" in summary.results[0].error
