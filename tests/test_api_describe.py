import threading
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from play_helpers import RID, play_scene

from tracker.api.app import create_app
from tracker.config import DescribeCfg
from tracker.describe import Describer

TEST_HOSTS = ["testserver"]
EXPERIMENT = "exp"


def fake_call(cfg, prompt):
    return {"summary": "s", "runs": []}


def make_client(settings, *, call=fake_call) -> TestClient:
    app = create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)
    app.state.describer = Describer(settings, app.state.index, app.state.annotations, call=call)
    return TestClient(app)


@pytest.fixture
def on_settings(tmp_path):
    settings, _ = play_scene(tmp_path)
    return replace(settings, describe=DescribeCfg(claude=Path("claude")))


def test_runs_carry_description(on_settings):
    with make_client(on_settings) as c:
        assert c.get("/api/run", params={"id": RID}).json()["description"] is None
        c.app.state.annotations.save_descriptions(EXPERIMENT, "sum", {RID: "Base run"}, model="opus", at=1.0)
        assert c.get("/api/run", params={"id": RID}).json()["description"] == "Base run"
        assert [r["description"] for r in c.get("/api/runs").json()["runs"]] == ["Base run"]
        c.app.state.annotations.save_descriptions(EXPERIMENT, "", {RID: ""}, model="opus", at=2.0)
        assert c.get("/api/run", params={"id": RID}).json()["description"] is None


def test_stored_descriptions_are_left_out_when_describing_is_off(on_settings):
    with make_client(replace(on_settings, describe=None)) as c:
        c.app.state.annotations.save_descriptions(EXPERIMENT, "sum", {RID: "Base run"}, model="opus", at=1.0)
        assert c.get("/api/run", params={"id": RID}).json()["description"] is None
        assert [r["description"] for r in c.get("/api/runs").json()["runs"]] == [None]


def test_experiment_description_404_then_found(on_settings):
    with make_client(on_settings) as c:
        assert c.get("/api/experiment_description", params={"experiment": EXPERIMENT}).status_code == 404
        c.app.state.annotations.save_descriptions(EXPERIMENT, "All alike", {}, model="opus", at=5.0)
        r = c.get("/api/experiment_description", params={"experiment": EXPERIMENT})
        assert r.status_code == 200
        assert r.json() == {"experiment": EXPERIMENT, "summary": "All alike", "model": "opus",
                            "generated_at": 5.0, "attempted_at": 5.0, "error": None}


def test_regenerate_starts_and_409_while_running(on_settings):
    release = threading.Event()

    def slow(cfg, prompt):
        release.wait(10)
        return {"summary": "s", "runs": []}

    with make_client(on_settings, call=slow) as c:
        try:
            r = c.post("/api/experiment_description/regenerate", json={"experiment": EXPERIMENT})
            assert (r.status_code, r.json()) == (202, {"started": True})
            assert c.get("/api/describe/status").json()["running"] is True
            r = c.post("/api/experiment_description/regenerate", json={"experiment": EXPERIMENT})
            assert r.status_code == 409
            assert r.json() == {"detail": "Descriptions are being written; try again when done."}
        finally:
            release.set()
            assert c.app.state.describer.wait(10)


def test_regenerate_404_when_off_or_unknown(tmp_path, on_settings):
    with make_client(on_settings) as c:
        r = c.post("/api/experiment_description/regenerate", json={"experiment": "nope"})
        assert r.status_code == 404
        assert not c.app.state.describer.status()["running"]
    with make_client(replace(on_settings, describe=None)) as c:
        r = c.post("/api/experiment_description/regenerate", json={"experiment": EXPERIMENT})
        assert r.status_code == 404
        assert r.json() == {"detail": "Descriptions are off: config.toml has no [describe] section."}


def test_status_reports_enabled(on_settings):
    with make_client(on_settings) as c:
        assert c.get("/api/describe/status").json() == {
            "enabled": True, "running": False, "experiment": None, "finished_at": None}
    with make_client(replace(on_settings, describe=None)) as c:
        assert c.get("/api/describe/status").json()["enabled"] is False


def test_a_finished_job_triggers_the_apps_describer(on_settings, monkeypatch):
    triggered = []
    monkeypatch.setattr(Describer, "trigger", lambda self: triggered.append(self))
    app = create_app(on_settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)
    with TestClient(app):
        assert app.state.sync_runner.trigger_index()
        assert app.state.sync_runner.wait(10)
        assert triggered == [app.state.describer]


def test_cross_site_regenerate_is_refused(on_settings):
    with make_client(on_settings) as c:
        r = c.post("/api/experiment_description/regenerate", json={"experiment": EXPERIMENT},
                   headers={"Origin": "http://evil.example"})
        assert r.status_code == 403
        assert not c.app.state.describer.status()["running"]
