import fcntl
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from testlab import LAB

from tracker import systemd
from tracker.api import serverapi
from tracker.api.app import create_app
from tracker.config import load_settings

TEST_HOSTS = ["testserver"]


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        yield c


@pytest.fixture
def commands(monkeypatch):
    """The commands the server started, instead of running them."""
    started = []
    monkeypatch.setattr(serverapi.subprocess, "Popen", lambda cmd, **kwargs: started.append(cmd))
    return started


def test_info(client, monkeypatch):
    monkeypatch.setattr(serverapi, "service_unit", lambda: None)
    info = client.get("/api/server/info").json()
    assert {key: info[key] for key in ("started_at", "restartable", "unit", "trash_keep_days", "cluster_sources")} == {
        "started_at": serverapi.STARTED_AT, "restartable": False, "unit": None, "trash_keep_days": 30,
        "cluster_sources": []}
    monkeypatch.setattr(serverapi, "service_unit", lambda: "experiment-tracker.service")
    info = client.get("/api/server/info").json()
    assert info["restartable"] is True and info["unit"] == "experiment-tracker.service"


def test_info_of_an_install_with_nothing_optional(client):
    """The conftest settings: one local source without a launcher, no [render], [play] or
    [describe], and (conftest) no desktop."""
    info = client.get("/api/server/info").json()
    assert info["features"] == {"render": False, "play": False, "describe": False, "desktop": False, "chat": False,
                                "render_fix": False}
    assert info["sources"] == [{"name": "fx", "kind": "local", "launcher": None, "job_log": False, "cluster": False,
                                "sweeps_from_jobs": False, "step": "iteration"}]
    assert info["terms"] == {"play_target": "Isaac Lab", "launcher_label": {}}


def test_info_of_an_install_with_a_job_launcher(tmp_path, monkeypatch):
    """The test lab's config: an ssh source with the `jobs` launcher and a local source, rendering and
    "Run policy" on, no access token, on a desktop."""
    path = tmp_path / "config.toml"
    path.write_text(f"""
[lab]
path = "{LAB}"

[paths]
data_root = "{tmp_path / 'data'}"
state_dir = "{tmp_path / 'state'}"

[[sources]]
name = "cluster"
kind = "ssh"
host = "login"
runs_path = "/remote/runs"
scheduler = "jobs"
logs_path = "/remote/job_logs"
scripts_path = "/remote/job_scripts"

[[sources]]
name = "local"
kind = "local"
runs_path = "{tmp_path / 'runs'}"

[render]
lab_dir = "{tmp_path / 'lab'}"
python = "env/bin/python"

[play]
script = "scripts/play.py"
""")
    settings = replace(load_settings(path), require_token=False)
    monkeypatch.setattr(serverapi, "desktop_available", lambda: True)
    with TestClient(create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        info = c.get("/api/server/info").json()
    assert info["features"] == {"render": True, "play": True, "describe": False, "desktop": True, "chat": False,
                                "render_fix": False}
    assert info["sources"] == [
        {"name": "cluster", "kind": "ssh", "launcher": "jobs", "job_log": True, "cluster": True,
         "sweeps_from_jobs": True, "step": "iteration"},
        {"name": "local", "kind": "local", "launcher": None, "job_log": False, "cluster": False,
         "sweeps_from_jobs": False, "step": "iteration"},
    ]
    assert info["cluster_sources"] == ["cluster"]
    assert info["terms"] == {"play_target": "Isaac Lab", "launcher_label": {"cluster": "Job"}}


class BareLauncher:
    """A lab's launcher with none of the optional attributes and methods: only a name (and the
    required methods, which the server does not call here)."""

    name = "bare"


def test_info_reads_a_launcher_without_the_optional_attributes(settings, tmp_path):
    src = replace(settings.sources[0], scheduler="bare", launcher=BareLauncher())
    with TestClient(create_app(replace(settings, sources=(src,)), start_scheduler=False,
                               allowed_hosts=TEST_HOSTS)) as c:
        info = c.get("/api/server/info").json()
    [entry] = info["sources"]
    assert entry["launcher"] == "bare" and entry["job_log"] is True and entry["sweeps_from_jobs"] is False
    assert info["terms"]["launcher_label"] == {"fx": "bare"}


@pytest.mark.parametrize("cluster_query", ["left out", None])
def test_info_of_an_ssh_source_whose_launcher_has_no_cluster_query(settings, cluster_query):
    launcher = BareLauncher()
    if cluster_query is None:
        launcher.cluster_query = None
    src = replace(settings.sources[0], kind="ssh", host="h", scheduler="bare", launcher=launcher)
    with TestClient(create_app(replace(settings, sources=(src,)), start_scheduler=False,
                               allowed_hosts=TEST_HOSTS)) as c:
        response = c.get("/api/server/info")
    assert response.status_code == 200
    assert response.json()["sources"][0]["cluster"] is False and response.json()["cluster_sources"] == []


def test_restart_asks_systemd(client, monkeypatch, commands):
    monkeypatch.setattr(serverapi, "service_unit", lambda: "experiment-tracker.service")
    r = client.post("/api/server/restart", json={"confirm": True})
    assert r.status_code == 202
    assert commands == [["systemctl", "--user", "--no-block", "restart", "experiment-tracker.service"]]


def test_restart_needs_systemd_a_json_body_and_no_running_job(client, monkeypatch, commands):
    monkeypatch.setattr(serverapi, "service_unit", lambda: None)
    assert client.post("/api/server/restart", json={"confirm": True}).status_code == 409
    monkeypatch.setattr(serverapi, "service_unit", lambda: "experiment-tracker.service")
    assert client.post("/api/server/restart").status_code == 422
    assert client.post("/api/server/restart", content="confirm=true",
                       headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 422
    assert client.post("/api/server/restart", json={"confirm": False}).status_code == 400
    monkeypatch.setattr(client.app.state.sync_runner, "is_running", lambda: True)
    r = client.post("/api/server/restart", json={"confirm": True})
    assert r.status_code == 409 and "sync" in r.json()["detail"]
    assert commands == []


def test_no_service_unit_outside_systemd(monkeypatch):
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    assert serverapi.service_unit() is None  # not started by systemd


def test_status_runs_systemctl_status(client, monkeypatch):
    monkeypatch.setattr(serverapi, "service_unit", lambda: "experiment-tracker.service")
    ran = []

    def fake_run(cmd, **kwargs):
        ran.append(cmd)
        return serverapi.subprocess.CompletedProcess(cmd, 0, stdout="● experiment-tracker.service\n", stderr="")

    monkeypatch.setattr(serverapi.subprocess, "run", fake_run)
    r = client.get("/api/server/status")
    assert r.status_code == 200
    assert r.json() == {"unit": "experiment-tracker.service", "text": "● experiment-tracker.service\n",
                        "render": {"enabled": False, "running": False, "progress": None}}
    # Enough journal lines that the filtered log part is not empty: most lines are GETs that worked
    # (366 of the last 400 on the live server), and every open tab adds some.
    assert ran == [["systemctl", "--user", "status", "experiment-tracker.service",
                    "--no-pager", "--full", "--lines=5000"]]


def test_status_without_systemd_says_so(client, monkeypatch):
    monkeypatch.setattr(serverapi, "service_unit", lambda: None)
    status = client.get("/api/server/status").json()
    assert status["unit"] is None
    assert "not by systemd" in status["text"]


def test_status_when_systemctl_fails_to_run(client, monkeypatch):
    monkeypatch.setattr(serverapi, "service_unit", lambda: "experiment-tracker.service")

    def broken(cmd, **kwargs):
        raise serverapi.subprocess.TimeoutExpired(cmd, 10)

    monkeypatch.setattr(serverapi.subprocess, "run", broken)
    r = client.get("/api/server/status")
    assert r.status_code == 500 and "systemctl" in r.json()["detail"]


def test_restart_refused_while_render_runs(client, settings, monkeypatch, commands):
    monkeypatch.setattr(serverapi, "service_unit", lambda: "experiment-tracker.service")
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    with (settings.state_dir / "render.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        r = client.post("/api/server/restart", json={"confirm": True})
    assert r.status_code == 409 and r.json()["detail"] == "A render is running; restart when it is done."
    assert commands == []


@pytest.mark.parametrize("unit, expected", [("tmux.service", None),
                                            ("experiment-tracker.service", "experiment-tracker.service"),
                                            ("my-experiment-tracker.service", None)])
def test_service_unit_only_for_own_unit(tmp_path, monkeypatch, unit, expected):
    cgroup = tmp_path / "cgroup"
    cgroup.write_text(f"0::/user.slice/user-1002.slice/user@1002.service/app.slice/{unit}\n")
    monkeypatch.setattr(systemd, "CGROUP_FILE", cgroup)
    monkeypatch.setenv("INVOCATION_ID", "abc")
    assert systemd.service_unit() == expected
    monkeypatch.delenv("INVOCATION_ID")
    assert systemd.service_unit() is None


def test_unit_file_keeps_the_default_kill_mode():
    # A stop must end the server's own children, such as a sync's rsync and ssh.
    unit_file = Path(__file__).parents[1] / "deploy" / "experiment-tracker.service"
    assert not [line for line in unit_file.read_text().splitlines() if line.strip().startswith("KillMode")]


STATUS_HEADER = """● experiment-tracker.service - Experiment tracking dashboard
     Active: active (running) since Thu 2026-11-19 14:47:10 CET; 51min ago
     CGroup: /user.slice/user-1002.slice/user@1002.service/app.slice/experiment-tracker.service
             └─1498924 /home/user/experiment_tracking/.venv/bin/python3 tracker serve
"""
LOG_PREFIX = "Nov 19 14:57:22 host uv[1498924]: "


def fake_systemctl_status(monkeypatch, text):
    ran = []

    def fake_run(cmd, **kwargs):
        ran.append(cmd)
        return serverapi.subprocess.CompletedProcess(cmd, 3, stdout=text, stderr="")

    monkeypatch.setattr(serverapi, "service_unit", lambda: "experiment-tracker.service")
    monkeypatch.setattr(serverapi.subprocess, "run", fake_run)
    return ran


def test_status_text_drops_successful_get_lines(client, monkeypatch):
    lines = [f'{LOG_PREFIX}INFO:     127.0.0.1:58152 - "GET /api/runs HTTP/1.1" 200 OK',
             f'{LOG_PREFIX}INFO:     127.0.0.1:58152 - "POST /api/sync/run HTTP/1.1" 202 Accepted',
             f'{LOG_PREFIX}INFO:     127.0.0.1:58152 - "GET /api/run?id=x HTTP/1.1" 404 Not Found',
             f"{LOG_PREFIX}INFO tracker.sync: sync of cluster: ok"]
    ran = fake_systemctl_status(monkeypatch, STATUS_HEADER + "\n" + "\n".join(lines) + "\n")
    text = client.get("/api/server/status").json()["text"]
    assert text == STATUS_HEADER + "\n" + serverapi.LOG_NOTE + "\n".join(lines[1:]) + "\n"
    assert ran == [["systemctl", "--user", "status", "experiment-tracker.service", "--no-pager", "--full",
                    f"--lines={serverapi.STATUS_JOURNAL_LINES}"]]


def test_status_text_keeps_the_last_log_lines(client, monkeypatch):
    lines = [f"{LOG_PREFIX}INFO tracker.sync: line {i}" for i in range(serverapi.STATUS_LOG_LINES + 10)]
    gets = [f'{LOG_PREFIX}INFO:     127.0.0.1:1 - "GET /api/sync/status HTTP/1.1" 304 Not Modified'] * 20
    fake_systemctl_status(monkeypatch, STATUS_HEADER + "\n" + "\n".join(lines + gets) + "\n")
    text = client.get("/api/server/status").json()["text"]
    assert text == STATUS_HEADER + "\n" + serverapi.LOG_NOTE + "\n".join(lines[10:]) + "\n"


def test_info_names_what_the_profile_plays_in(settings):
    class OtherSimulator(type(settings.profile)):
        display_name = "Other Sim"

    profile = OtherSimulator(settings.profile.root)
    with TestClient(create_app(replace(settings, profile=profile), start_scheduler=False,
                               allowed_hosts=TEST_HOSTS)) as c:
        assert c.get("/api/server/info").json()["terms"]["play_target"] == "Other Sim"


def test_info_says_whether_chat_is_on(tmp_path, settings_text, settings, client):
    assert client.get("/api/server/info").json()["features"]["chat"] is False
    path = tmp_path / "chat.toml"
    path.write_text(settings_text + f'\n[chat]\ncwd = "{tmp_path}"\n')
    with TestClient(create_app(load_settings(path), start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        assert c.get("/api/server/info").json()["features"]["chat"] is True
