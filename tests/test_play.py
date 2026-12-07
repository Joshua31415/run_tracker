import os
import signal
import time
from dataclasses import replace

import pytest
from play_helpers import PLAY_ARGS, RID, RUN, SCOPE_RUN, install_fake_system, play_scene
from render_helpers import JOB_RUN, indexed, make_run, mirrored_scene

import tracker.render
from tracker.annotations import AnnotationStore
from tracker.config import PlayCfg, RenderExperimentCfg
from tracker.index import IndexStore
from tracker.key_changes import LabKeyChanges, Rename
from tracker.play import Player, PlayRefused, UnknownRun
from tracker.render_manifest import write_manifest
from tracker.visualizations import visualization_dir

LINKS = f"loc__exp__{RUN}"


@pytest.fixture
def system(monkeypatch):
    fake = install_fake_system(monkeypatch)
    yield fake
    fake.end_all()


@pytest.fixture
def open_player():
    """Builds a Player on the settings' stores; closes the stores at the end."""
    stores = []

    def make(settings):
        index = IndexStore(settings.index_dir)
        annotations = AnnotationStore(settings.annotations_db, settings.backups_dir)
        stores.extend([index, annotations])
        return Player(settings, index, annotations)

    yield make
    for store in stores:
        store.close()


def wait_until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def test_play_command(tmp_path, system, open_player):
    settings, _ = play_scene(tmp_path)
    status = open_player(settings).start(RID, None)
    [proc] = system.processes
    links = settings.state_dir / "play_runs" / LINKS
    assert proc.args == [str(tmp_path / "lab/python"), str(tmp_path / "lab/scripts/play.py"), "--task", "T",
                         "--checkpoint", str(links / "model_200.pt"), "--num_envs", "8",
                         "--viz", "newton_gl", "--real-time", "a.b=1"]
    assert proc.kwargs["cwd"] == tmp_path / "lab"
    assert proc.kwargs["env"]["LAB_VAR"] == "lab"
    assert proc.kwargs["start_new_session"] is True
    assert (status["running"], status["run_id"], status["checkpoint"], status["num_envs"]) == (
        True, RID, "model_200.pt", 8)
    assert status["error"] is None and status["ended_at"] is None and status["started_at"] is not None


def test_play_args_come_from_the_config(tmp_path, system, open_player):
    settings, _ = play_scene(tmp_path)
    settings = replace(settings, play=PlayCfg(script=settings.play.script, num_envs=2, args=("--x", "y")))
    open_player(settings).start(RID, "model_100.pt")
    [proc] = system.processes
    checkpoint = settings.state_dir / "play_runs" / LINKS / "model_100.pt"
    assert proc.args[2:] == ["--task", "T", "--checkpoint", str(checkpoint), "--num_envs", "2", "--x", "y", "a.b=1"]


def test_task_and_overrides_from_the_job_launcher(tmp_path, system, open_player):
    settings, root = mirrored_scene(tmp_path)
    settings = replace(settings, play=PlayCfg(script=tmp_path / "elsewhere/play.py", args=PLAY_ARGS))  # an absolute script path
    make_run(root, "walk_modes", JOB_RUN, modes=1)
    indexed(settings).close()
    open_player(settings).start(f"eu/walk_modes/{JOB_RUN}", None)
    [proc] = system.processes
    assert proc.args[1:4] == [str(tmp_path / "elsewhere/play.py"), "--task", "Walk-Modes"]
    # The log's command also has a curriculum override; `drop_overrides` leaves it out.
    assert proc.args[-6:] == ["8", "--viz", "newton_gl", "--real-time", "env.commands.mode.num_modes=1",
                              "agent.algorithm.warmup_iterations=0"]


def test_the_hook_s_replayed_config_keys_are_played(tmp_path, system, open_player):
    settings, run_dir = play_scene(tmp_path, modes=2, experiments={"exp": RenderExperimentCfg(task="Walk-Modes")})
    with (run_dir / "params/env.yaml").open("a") as f:
        f.write("scene:\n  terrain:\n    friction: 0.8\n")
    (run_dir / "model_300.pt").write_bytes(b"newer")  # a changed run folder is indexed again
    indexed(settings).close()
    open_player(settings).start(RID, None)
    [proc] = system.processes
    assert proc.args[-1] == "env.scene.terrain.friction=0.8"


def test_the_lab_s_key_changes_are_played(tmp_path, system, open_player, monkeypatch):
    """As in a render (see `tracker.render._replay`): old keys get their new names, added keys their old value."""
    settings, _ = play_scene(tmp_path, modes=2)
    lab = LabKeyChanges(renames=(Rename("a.b", "a.c"),), defaults={"env.commands.mode.mirrored": False,
                                                                     "agent.seed_offset": 0})  # the run has `agent.seed`
    monkeypatch.setattr(tracker.render, "lab_key_changes", lambda settings: lab)
    open_player(settings).start(RID, None)
    [proc] = system.processes
    assert proc.args[-2:] == ["a.c=1", "env.commands.mode.mirrored=false"]


@pytest.mark.parametrize(("modes", "num_envs"), [(16, "16"), (4, "8"), (None, "8")])
def test_num_envs_is_at_least_the_mode_count(tmp_path, system, open_player, modes, num_envs):
    settings, _ = play_scene(tmp_path, modes=modes, experiments={"exp": RenderExperimentCfg(task="Walk-Modes")})
    status = open_player(settings).start(RID, None)
    [proc] = system.processes
    assert proc.args[proc.args.index("--num_envs") + 1] == num_envs
    assert status["num_envs"] == int(num_envs)


@pytest.mark.parametrize(("task", "modes", "num_envs"), [
    ("Walk-Modes", 12, 12), ("Walk", 12, 8), ("Walk-Modes", "many", 8)])
def test_play_env_count_follows_the_hook(tmp_path, system, open_player, task, modes, num_envs):
    # [play] num_envs is 8; a task without hook, or a bad mode count, plays with that
    settings, _ = play_scene(tmp_path, modes=modes, experiments={"exp": RenderExperimentCfg(task=task)})
    assert open_player(settings).check(RID, None)["num_envs"] == num_envs


def test_an_image_variant_is_not_an_env_to_play(tmp_path, system, open_player, monkeypatch):
    """The env count follows the hook's video variants only: an image is not played."""
    settings, _ = play_scene(tmp_path, experiments={"exp": RenderExperimentCfg(task="Motion-Prior")})
    hook = settings.profile.task_hook("Motion-Prior")
    names = [f"clip_{i}" for i in range(9)] + ["map.png", "curve.png"]
    monkeypatch.setattr(settings.profile, "task_hook", lambda task: replace(hook, variants=lambda config: names))
    assert open_player(settings).check(RID, None)["num_envs"] == 9


def test_checkpoint_path_is_inside_a_folder_of_links(tmp_path, system, open_player):
    settings, run_dir = play_scene(tmp_path)
    before = sorted(os.listdir(run_dir))
    links = settings.state_dir / "play_runs" / LINKS
    links.mkdir(parents=True)
    (links / "left_by_an_earlier_playback.txt").write_text("x")
    player = open_player(settings)
    player.start(RID, "model_100.pt")
    [proc] = system.processes
    checkpoint = proc.args[proc.args.index("--checkpoint") + 1]
    assert checkpoint == str(links / "model_100.pt")
    assert links.is_relative_to(settings.state_dir)
    assert sorted(os.listdir(links)) == before  # one entry per entry; the old folder was removed first
    for name in before:
        if (run_dir / name).is_dir():  # a real folder of links, so that new files land in the links folder
            assert (links / name).is_dir() and not (links / name).is_symlink()
            for inner in os.listdir(run_dir / name):
                assert (links / name / inner).readlink() == run_dir / name / inner
        elif name == "model_100.pt":  # the played checkpoint is a copy (see the next test)
            assert not (links / name).is_symlink() and (links / name).read_bytes() == (run_dir / name).read_bytes()
        else:
            assert (links / name).is_symlink() and (links / name).readlink() == run_dir / name
    assert (links / "params").is_dir()  # the fixture's run has one
    params_before = sorted(os.listdir(run_dir / "params"))
    (links / "written_by_the_playback.txt").write_text("x")
    (links / "params/new.txt").write_text("x")
    assert sorted(os.listdir(run_dir)) == before
    assert sorted(os.listdir(run_dir / "params")) == params_before


def test_the_played_checkpoint_stays_when_a_sync_replaces_it(tmp_path, system, open_player):
    # An interval sync may replace a training run's latest checkpoint while the simulator starts.
    settings, run_dir = play_scene(tmp_path)
    content = (run_dir / "model_200.pt").read_bytes()
    open_player(settings).start(RID, None)
    (run_dir / "model_200.pt").unlink()
    assert (settings.state_dir / "play_runs" / LINKS / "model_200.pt").read_bytes() == content
    assert (settings.state_dir / "play_runs" / LINKS / "model_100.pt").is_symlink()  # the others stay links


def test_a_second_start_does_not_follow_the_links(tmp_path, system, open_player):
    settings, run_dir = play_scene(tmp_path)
    player = open_player(settings)
    player.start(RID, None)
    player.stop()
    player.start(RID, None)  # the folder of links is removed and made again
    assert (run_dir / "params/agent.yaml").is_file() and (run_dir / "params/env.yaml").is_file()
    assert (run_dir / "model_200.pt").is_file()
    assert (settings.state_dir / "play_runs" / LINKS / "params/agent.yaml").is_symlink()


def test_named_checkpoint_must_be_one_of_the_run(tmp_path, system, open_player):
    settings, _ = play_scene(tmp_path)
    player = open_player(settings)
    for name in ("../x.pt", "model_1.pt/../../y", "/etc/passwd", "model_300.pt", "params", ".", ""):
        with pytest.raises(PlayRefused, match="no such checkpoint"):
            player.start(RID, name)
        assert player.check(RID, name)["available"] is False
    with pytest.raises(UnknownRun):
        player.start("loc/exp/nope", None)
    with pytest.raises(UnknownRun):
        player.check("loc/exp/nope", None)
    assert system.processes == []


def test_started_in_a_scope_under_the_service(tmp_path, system, open_player, monkeypatch):
    settings, _ = play_scene(tmp_path)
    monkeypatch.setattr("tracker.systemd.service_unit", lambda: "experiment-tracker.service")
    open_player(settings).start(RID, None)
    [proc] = system.processes
    assert [*SCOPE_RUN, "--", "true"] in system.runs  # the scope check
    assert proc.args[:7] == [*SCOPE_RUN, "--unit=experiment-tracker-play", "--"]
    assert proc.args[7:9] == [str(tmp_path / "lab/python"), str(tmp_path / "lab/scripts/play.py")]
    assert proc.kwargs["start_new_session"] is True


def test_started_by_hand_without_systemd_run(tmp_path, system, open_player):
    settings, _ = play_scene(tmp_path)
    open_player(settings).start(RID, None)
    [proc] = system.processes
    assert proc.args[0] == str(tmp_path / "lab/python")
    assert not any(command[0] == "systemd-run" for command in system.runs)
    assert proc.kwargs["start_new_session"] is True


def test_without_working_scopes_the_service_starts_it_plain(tmp_path, system, open_player, monkeypatch, caplog):
    settings, _ = play_scene(tmp_path)
    monkeypatch.setattr("tracker.systemd.service_unit", lambda: "experiment-tracker.service")
    system.scopes_work = False
    open_player(settings).start(RID, None)
    [proc] = system.processes
    assert proc.args[0] == str(tmp_path / "lab/python")
    assert any(r.levelname == "WARNING" and "systemd-run" in r.getMessage() for r in caplog.records)


def test_display_comes_from_the_user_manager(tmp_path, system, open_player, monkeypatch):
    settings, _ = play_scene(tmp_path)
    player = open_player(settings)
    system.environment = "HOME=/home/u\nDISPLAY=:1\nXAUTHORITY=/x\n"
    player.start(RID, None)
    [proc] = system.processes
    assert proc.kwargs["env"]["DISPLAY"] == ":1" and proc.kwargs["env"]["XAUTHORITY"] == "/x"
    assert ["systemctl", "--user", "show-environment"] in system.runs
    player.stop()

    # Neither the user manager nor the server has one.
    system.environment = "HOME=/home/u\n"
    assert player.check(RID, None)["reason"] == "The server has no display. Log in at the desktop."
    with pytest.raises(PlayRefused, match="no display"):
        player.start(RID, None)
    assert len(system.processes) == 1

    # The server's own environment is the fallback.
    monkeypatch.setenv("DISPLAY", ":0")
    assert player.check(RID, None)["available"] is True
    player.start(RID, None)
    assert system.processes[-1].kwargs["env"]["DISPLAY"] == ":0"


def test_only_one_playback(tmp_path, system, open_player):
    settings, _ = play_scene(tmp_path)
    player = open_player(settings)
    player.start(RID, None)
    with pytest.raises(PlayRefused) as refused:
        player.start(RID, "model_100.pt")
    assert str(refused.value) == f"A policy is already playing: {RID}. Stop it first."
    assert player.check(RID, None)["reason"] == f"A policy is already playing: {RID}. Stop it first."
    assert len(system.processes) == 1


def test_stop_by_hand_ends_the_process_group(tmp_path, system, open_player):
    settings, _ = play_scene(tmp_path)
    player = open_player(settings)
    player.start(RID, None)
    [proc] = system.processes
    status = player.stop()
    assert system.killed == [(proc.pid, signal.SIGKILL)]
    assert status["running"] is False and status["error"] is None and status["ended_at"] is not None
    assert player.stop()["running"] is False  # nothing plays: nothing to do
    assert len(system.killed) == 1


def test_stop_under_the_service_stops_the_scope(tmp_path, system, open_player, monkeypatch):
    settings, _ = play_scene(tmp_path)
    monkeypatch.setattr("tracker.systemd.service_unit", lambda: "experiment-tracker.service")
    player = open_player(settings)
    player.start(RID, None)
    system.scope_active = True
    status = player.stop()
    assert ["systemctl", "--user", "stop", "experiment-tracker-play.scope"] in system.runs
    assert system.killed == []
    assert status["running"] is False and status["error"] is None


def test_error_after_a_failed_playback(tmp_path, system, open_player):
    settings, _ = play_scene(tmp_path)
    player = open_player(settings)
    system.log_lines = ["one", "two", "three"]
    player.start(RID, None)
    log = settings.state_dir / "play_logs" / f"{LINKS}.log"
    assert log.read_text() == "one\ntwo\nthree\n"
    system.processes[0].end(1)
    assert wait_until(lambda: player.status()["running"] is False)
    status = player.status()
    assert status["error"] == "one\ntwo\nthree"
    assert status["ended_at"] is not None and status["run_id"] == RID

    system.log_lines = ["fresh"]
    status = player.start(RID, None)
    assert status["error"] is None and status["running"] is True
    assert log.read_text() == "fresh\n"  # overwritten per start


def test_a_playback_that_ends_well_has_no_error(tmp_path, system, open_player):
    settings, _ = play_scene(tmp_path)
    player = open_player(settings)
    system.log_lines = ["bye"]
    player.start(RID, None)
    system.processes[0].end(0)
    assert wait_until(lambda: player.status()["running"] is False)
    assert player.status()["error"] is None


def test_warning_from_the_last_render(tmp_path, system, open_player):
    settings, _ = play_scene(tmp_path)
    player = open_player(settings)
    assert player.check(RID, None)["warning"] is None  # no manifest
    entry = {"checkpoint": "model_200.pt", "rendered_at": "2026-11-19T10:00:00",
             "termination_differences": {"only_in_playback": ["fell_over"], "only_in_run": []}}
    write_manifest(visualization_dir(settings, RID) / "iter_000200", {"play.mp4": entry})
    check = player.check(RID, None)
    assert check == {"available": True, "reason": None, "checkpoint": "model_200.pt", "num_envs": 8,
                     "warning": "The lab's current code differs from this run's training: "
                                "terminations only in playback: fell_over."}
    assert player.check(RID, "model_100.pt")["warning"] is None  # another checkpoint's render

    both = {"only_in_playback": ["a", "b"], "only_in_run": ["c"]}
    write_manifest(visualization_dir(settings, RID) / "iter_000200", {"play.mp4": {**entry, "termination_differences": both}})
    assert player.check(RID, None)["warning"] == ("The lab's current code differs from this run's training: "
                                                  "terminations only in playback: a, b; "
                                                  "terminations only in the run: c.")
    write_manifest(visualization_dir(settings, RID) / "iter_000200", {"play.mp4": {**entry, "termination_differences": None}})
    assert player.check(RID, None)["warning"] is None


def test_play_warning_reads_the_iteration_manifest(tmp_path, system, open_player):
    settings, _ = play_scene(tmp_path)
    player = open_player(settings)
    entry = {"checkpoint": "model_100.pt", "rendered_at": "2026-11-19T10:00:00",
             "termination_differences": {"only_in_playback": [], "only_in_run": ["bad_tilt"]}}
    write_manifest(visualization_dir(settings, RID), {"play.mp4": entry})  # the layout before iteration folders
    assert player.check(RID, "model_100.pt")["warning"] is None
    write_manifest(visualization_dir(settings, RID) / "iter_000100", {"play.mp4": entry})
    assert player.check(RID, "model_100.pt")["warning"] == ("The lab's current code differs from this run's "
                                                            "training: terminations only in the run: bad_tilt.")
    assert player.check(RID, None)["warning"] is None  # model_200.pt has no render


def test_process_start_time_and_boot_id(tmp_path, monkeypatch):
    from tracker import play
    assert play.process_start_time(os.getpid()).isdigit()
    assert play.boot_id()
    monkeypatch.setattr(play, "PROC", tmp_path)
    (tmp_path / "7").mkdir()
    # The command name may hold spaces and ")"; field 22 is counted after its closing ")".
    (tmp_path / "7/stat").write_text("7 (a) b) S " + " ".join(str(n) for n in range(4, 22)) + " 4242 23 24\n")
    assert play.process_start_time(7) == "4242"
    assert play.process_start_time(8) is None


def under_the_service(monkeypatch) -> None:
    monkeypatch.setattr("tracker.systemd.service_unit", lambda: "experiment-tracker.service")


def is_active_calls(system) -> int:
    return system.runs.count(["systemctl", "--user", "is-active", "experiment-tracker-play.scope"])


def test_a_leftover_scope_is_stopped_before_the_next_start(tmp_path, system, open_player, monkeypatch, caplog):
    # A process outlived the play script: the scope stays although the playback ended.
    from tracker import play
    settings, _ = play_scene(tmp_path)
    under_the_service(monkeypatch)
    player = open_player(settings)
    player.start(RID, None)
    system.scope_active = True
    system.processes[0].end(0)
    assert wait_until(lambda: player.status()["running"] is False)
    scope_at_start = []
    fake_popen = play.subprocess.Popen

    def popen(command, **kwargs):
        scope_at_start.append(system.scope_active)
        return fake_popen(command, **kwargs)

    monkeypatch.setattr(play.subprocess, "Popen", popen)
    status = player.start(RID, None)
    assert status["running"] is True and len(system.processes) == 2
    assert ["systemctl", "--user", "stop", "experiment-tracker-play.scope"] in system.runs
    assert scope_at_start == [False]  # stopped before the new one started
    assert any(r.levelname == "WARNING" and "experiment-tracker-play.scope" in r.getMessage() for r in caplog.records)


def test_a_leftover_scope_that_does_not_stop_refuses_the_start(tmp_path, system, open_player, monkeypatch):
    from tracker import play
    settings, _ = play_scene(tmp_path)
    under_the_service(monkeypatch)
    monkeypatch.setattr(play, "STOP_WAIT_S", 0.1)
    system.scope_active = True  # nothing is recorded as playing
    real_run = system.run

    def stuck_stop(command, **kwargs):
        result = real_run(command, **kwargs)
        system.scope_active = True  # still there
        return result

    monkeypatch.setattr(play.subprocess, "run", stuck_stop)
    with pytest.raises(PlayRefused, match="experiment-tracker-play.scope"):
        open_player(settings).start(RID, None)
    assert system.processes == []


def test_status_asks_systemd_without_holding_the_lock(tmp_path, system, open_player, monkeypatch):
    import threading

    from tracker import play
    settings, _ = play_scene(tmp_path)
    under_the_service(monkeypatch)
    first = open_player(settings)
    first.start(RID, None)
    first.close()
    system.scope_active = True
    player = open_player(settings)  # a restarted server: it asks systemd whether the scope runs
    asking, answer, results = threading.Event(), threading.Event(), []
    real_run = system.run

    def slow_run(command, **kwargs):
        if command[:3] == ["systemctl", "--user", "is-active"]:
            asking.set()
            answer.wait(5)
        return real_run(command, **kwargs)

    monkeypatch.setattr(play.subprocess, "run", slow_run)
    asker = threading.Thread(target=lambda: results.append(player.status()))
    asker.start()
    try:
        assert asking.wait(5)
        got = player._lock.acquire(timeout=1)  # e.g. another status request, or the end of a playback
        if got:
            player._lock.release()
        assert got
    finally:
        answer.set()
        asker.join(5)
    assert results[0]["running"] is True


@pytest.mark.parametrize("server", ["service", "by hand"])
def test_a_playback_that_ends_after_a_server_restart(tmp_path, system, open_player, monkeypatch, server):
    # The reviewer's case: the server restarts while a playback runs, then the playback ends.
    settings, _ = play_scene(tmp_path)
    if server == "service":
        under_the_service(monkeypatch)
    first = open_player(settings)
    first.start(RID, None)
    first.close()
    system.scope_active = server == "service"
    player = open_player(settings)
    assert player.status()["running"] is True
    system.processes[0].end(0)
    system.scope_active = False
    status = player.status()
    assert status["running"] is False and status["ended_at"] is not None and status["error"] is None
    asked = is_active_calls(system)
    assert player.status() == status  # recorded once: later polls do not ask again
    assert is_active_calls(system) == asked
    assert player.start(RID, None)["running"] is True and len(system.processes) == 2


def test_a_task_that_plays_itself_is_played_by_its_hook(tmp_path, system, open_player):
    settings, _ = play_scene(tmp_path, experiments={"exp": RenderExperimentCfg(task="Motion-Prior")})
    player = open_player(settings)
    assert player.check(RID, None)["available"] is True
    player.start(RID, None)
    [proc] = system.processes
    hook = settings.profile.task_hook("Motion-Prior")
    links = settings.state_dir / "play_runs" / LINKS
    # Neither the lab's play script nor its arguments and the run's overrides: the hook plays.
    assert proc.args == [str(tmp_path / "lab/python"), str(hook.path), "--play",
                         "--checkpoint", str(links / "model_200.pt"), "--num-envs", "8"]
