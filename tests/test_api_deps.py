"""What the route modules share (`tracker.api.deps`): the app's settings, index and annotation store,
a run looked up by ID, and the `id` query parameter."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from tracker.api import deps
from tracker.api.deps import RunId


def request_with(**state):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(**state)))


def test_the_app_state():
    request = request_with(settings="the settings", index="the index", annotations="the store")
    assert (deps.settings(request), deps.index(request), deps.annotations(request)) == (
        "the settings", "the index", "the store")


def test_require_run():
    runs = {"src/exp/run": "the record"}
    request = request_with(index=SimpleNamespace(get_run=runs.get))
    assert deps.require_run(request, "src/exp/run") == "the record"
    with pytest.raises(HTTPException) as e:
        deps.require_run(request, "src/exp/other")
    assert (e.value.status_code, e.value.detail) == (404, "unknown run 'src/exp/other'")


def test_run_id_is_the_id_query_parameter():
    app = FastAPI()

    @app.get("/run")
    def route(run_id: RunId) -> str:
        return run_id

    assert TestClient(app).get("/run", params={"id": "src/exp/run"}).json() == "src/exp/run"
