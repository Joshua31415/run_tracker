import signal
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from play_helpers import RID, install_fake_system, play_scene

from tracker.api.app import create_app

TEST_HOSTS = ["testserver"]
NOTHING_PLAYED = {"enabled": True, "reason": None, "running": False, "run_id": None, "checkpoint": None,
                  "num_envs": None, "started_at": None, "ended_at": None, "error": None}


@pytest.fixture
def system(monkeypatch):
    fake = install_fake_system(monkeypatch)
    yield fake
    fake.end_all()


def client_for(settings) -> TestClient:
    return TestClient(create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS))


def test_status_before_any_playback(tmp_path, system):
    settings, _ = play_scene(tmp_path)
    with client_for(settings) as c:
        assert c.get("/api/play/status").json() == NOTHING_PLAYED


def test_start_check_and_stop(tmp_path, system):
    settings, _ = play_scene(tmp_path)
    with client_for(settings) as c:
        assert c.get("/api/play/check", params={"id": RID}).json() == {
            "available": True, "reason": None, "checkpoint": "model_200.pt", "num_envs": 8, "warning": None}
        assert c.get("/api/play/check", params={"id": RID, "checkpoint": "model_100.pt"}).json()["checkpoint"] \
            == "model_100.pt"
        r = c.post("/api/play/start", json={"run_id": RID, "checkpoint": None})
        assert r.status_code == 202
        status = r.json()
        assert (status["running"], status["run_id"], status["checkpoint"], status["num_envs"]) == (
            True, RID, "model_200.pt", 8)
        assert c.get("/api/play/status").json() == status
        r = c.post("/api/play/stop", json={})
        assert r.status_code == 202 and r.json()["running"] is False


def test_unknown_run_or_checkpoint_is_refused(tmp_path, system):
    settings, _ = play_scene(tmp_path)
    with client_for(settings) as c:
        assert c.post("/api/play/start", json={"run_id": "loc/exp/nope", "checkpoint": None}).status_code == 404
        assert c.get("/api/play/check", params={"id": "loc/exp/nope"}).status_code == 404
        for name in ("../x.pt", "model_1.pt/../../y", "/tmp/x.pt", str(tmp_path / "runs/exp/model_100.pt"),
                     "model_300.pt"):
            r = c.post("/api/play/start", json={"run_id": RID, "checkpoint": name})
            assert r.status_code == 409
            assert r.json() == {"detail": "This run has no such checkpoint on this computer."}
    assert system.processes == []


@pytest.mark.parametrize(("change", "reason"), [
    ("no checkpoint", "This run has no checkpoint on this computer."),
    ("no task", "No training command is known for this run."),
    ("no display", "The server has no display. Log in at the desktop."),
    ("no [play]", "Run policy is switched off ([play] in config.toml)."),
    ("no [render]", "Run policy needs the [render] section of config.toml (where the lab is)."),
])
def test_reasons_the_button_is_off(tmp_path, system, change, reason):
    if change == "no checkpoint":
        settings, _ = play_scene(tmp_path, checkpoints=())
    elif change == "no task":
        settings, _ = play_scene(tmp_path, experiments={})
    else:
        settings, _ = play_scene(tmp_path)
    if change == "no display":
        system.environment = "HOME=/home/u\n"
    elif change == "no [play]":
        settings = replace(settings, play=None)
    elif change == "no [render]":
        settings = replace(settings, render=None)
    switched_off = change in ("no [play]", "no [render]")
    with client_for(settings) as c:
        status = c.get("/api/play/status").json()
        assert status == ({**NOTHING_PLAYED, "enabled": False, "reason": reason} if switched_off else NOTHING_PLAYED)
        check = c.get("/api/play/check", params={"id": RID}).json()
        assert check["available"] is False and check["reason"] == reason
        r = c.post("/api/play/start", json={"run_id": RID, "checkpoint": None})
        assert r.status_code == 409 and r.json() == {"detail": reason}
    assert system.processes == []


def test_only_one_playback(tmp_path, system):
    settings, _ = play_scene(tmp_path)
    with client_for(settings) as c:
        assert c.post("/api/play/start", json={"run_id": RID, "checkpoint": None}).status_code == 202
        r = c.post("/api/play/start", json={"run_id": RID, "checkpoint": "model_100.pt"})
        assert r.status_code == 409
        assert r.json() == {"detail": f"A policy is already playing: {RID}. Stop it first."}
    assert len(system.processes) == 1


def test_status_survives_a_server_restart(tmp_path, system, monkeypatch):
    settings, _ = play_scene(tmp_path)
    monkeypatch.setattr("tracker.systemd.service_unit", lambda: "experiment-tracker.service")
    with client_for(settings) as c:
        started = c.post("/api/play/start", json={"run_id": RID, "checkpoint": None}).json()
    system.scope_active = True
    with client_for(settings) as c:  # a fresh server on the same state dir
        status = c.get("/api/play/status").json()
        assert status == started
        assert ["systemctl", "--user", "is-active", "experiment-tracker-play.scope"] in system.runs
        r = c.post("/api/play/start", json={"run_id": RID, "checkpoint": None})
        assert r.status_code == 409
        stopped = c.post("/api/play/stop", json={}).json()
        assert ["systemctl", "--user", "stop", "experiment-tracker-play.scope"] in system.runs
        assert stopped["running"] is False and stopped["run_id"] == RID and stopped["error"] is None
    assert system.killed == []


def test_a_playback_that_ended_while_the_server_was_down_reads_as_ended(tmp_path, system, monkeypatch):
    settings, _ = play_scene(tmp_path)
    monkeypatch.setattr("tracker.systemd.service_unit", lambda: "experiment-tracker.service")
    with client_for(settings) as c:
        c.post("/api/play/start", json={"run_id": RID, "checkpoint": None})
    system.scope_active = False
    with client_for(settings) as c:
        status = c.get("/api/play/status").json()
        assert status["running"] is False and status["run_id"] == RID and status["error"] is None
        assert c.post("/api/play/start", json={"run_id": RID, "checkpoint": None}).status_code == 202


def test_status_survives_a_restart_of_a_server_started_by_hand(tmp_path, system):
    settings, _ = play_scene(tmp_path)
    with client_for(settings) as c:
        c.post("/api/play/start", json={"run_id": RID, "checkpoint": None})
    [proc] = system.processes
    with client_for(settings) as c:
        assert c.get("/api/play/status").json()["running"] is True  # its process group is still there
        assert c.post("/api/play/stop", json={}).json()["running"] is False
    assert system.killed == [(proc.pid, signal.SIGKILL)]


def test_a_reused_pid_is_not_the_playback(tmp_path, system):
    # After a reboot or a long downtime, another process may have the recorded pid and lead a group.
    settings, _ = play_scene(tmp_path)
    with client_for(settings) as c:
        c.post("/api/play/start", json={"run_id": RID, "checkpoint": None})
    [proc] = system.processes
    system.start_times[proc.pid] = "999999"  # the same pid, started at another time
    with client_for(settings) as c:
        assert c.get("/api/play/status").json()["running"] is False
        assert c.post("/api/play/stop", json={}).json()["running"] is False
        assert c.post("/api/play/start", json={"run_id": RID, "checkpoint": None}).status_code == 202
    assert system.killed == []


def test_a_pid_from_before_a_reboot_is_not_the_playback(tmp_path, system):
    settings, _ = play_scene(tmp_path)
    with client_for(settings) as c:
        c.post("/api/play/start", json={"run_id": RID, "checkpoint": None})
    system.boot_id = "another-boot"
    with client_for(settings) as c:
        assert c.get("/api/play/status").json()["running"] is False
        c.post("/api/play/stop", json={})
    assert system.killed == []


def test_stop_needs_a_json_body_and_answers_when_nothing_plays(tmp_path, system):
    settings, _ = play_scene(tmp_path)
    with client_for(settings) as c:
        assert c.post("/api/play/stop").status_code == 422
        assert c.post("/api/play/stop", content="x=1",
                      headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 422
        r = c.post("/api/play/stop", json={})
        assert r.status_code == 202 and r.json() == NOTHING_PLAYED
        assert c.post("/api/play/start", content="run_id=x",
                      headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 422


def test_cross_site_start_is_refused(tmp_path, system):
    settings, _ = play_scene(tmp_path)
    with client_for(settings) as c:
        r = c.post("/api/play/start", json={"run_id": RID, "checkpoint": None},
                   headers={"Origin": "https://evil.example"})
        assert r.status_code == 403
        r = c.post("/api/play/stop", json={}, headers={"Sec-Fetch-Site": "cross-site"})
        assert r.status_code == 403
    assert system.processes == []
