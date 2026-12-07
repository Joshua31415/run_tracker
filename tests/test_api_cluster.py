import pytest
from fastapi.testclient import TestClient
from test_cluster import QUEUE, SHARE, SHARE_CALL
from test_config import source_block, write_config
from testlab import LAB

from tracker.api.app import create_app
from tracker.cluster import ClusterCache
from tracker.config import load_settings

TEST_HOSTS = ["testserver"]


def fake_host(cmd: list[str]) -> str:
    """The host of a source with the test lab's launcher `jobs` (see `test_cluster.QUEUE`)."""
    return SHARE if cmd[-1] == SHARE_CALL else QUEUE


def client_for(settings):
    app = create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)
    app.state.cluster = ClusterCache(settings, run=fake_host, clock=lambda: 100.0)
    return TestClient(app)


@pytest.fixture
def cluster_settings(tmp_path):
    return load_settings(write_config(tmp_path, sources=source_block(name="cluster", kind="ssh", host="h")
                                      + 'scheduler = "jobs"\n' + f'\n[lab]\npath = "{LAB}"\n'))


def test_get_cluster(cluster_settings):
    with client_for(cluster_settings) as client:
        [answer] = client.get("/api/cluster").json()
    assert answer["source"] == "cluster" and answer["fetched_at"] == 100.0 and answer["error"] is None
    status = answer["status"]
    assert status["warnings"] == []
    assert status["jobs"][0]["job_id"] == "1001_[0-24]"
    assert status["jobs"][0]["gpus"] == "1× gpu_a"
    assert {"model": "gpu_a", "free": 5, "total": 32} in status["gpus"]
    assert {"account": "lab_share", "fairshare": 0.880835} in status["fairshare"]


def test_get_cluster_share(cluster_settings):
    with client_for(cluster_settings) as client:
        [answer] = client.get("/api/cluster/share").json()
    assert answer["source"] == "cluster" and answer["error"] is None
    assert "34 GPUs" in answer["text"]


def test_server_info_names_the_cluster_sources(cluster_settings):
    with client_for(cluster_settings) as client:
        assert client.get("/api/server/info").json()["cluster_sources"] == ["cluster"]


def test_no_cluster_sources(settings):
    with client_for(settings) as client:  # the conftest settings: one local source
        assert client.get("/api/cluster").json() == []
        assert client.get("/api/cluster/share").json() == []
        assert client.get("/api/server/info").json()["cluster_sources"] == []


def test_get_cluster_fresh(cluster_settings):
    calls = []
    with client_for(cluster_settings) as client:
        clock = [100.0]
        client.app.state.cluster = ClusterCache(cluster_settings, run=lambda cmd: calls.append(cmd) or fake_host(cmd),
                                                clock=lambda: clock[0])
        client.get("/api/cluster")
        clock[0] = 110.0
        client.get("/api/cluster")
        assert len(calls) == 1
        [answer] = client.get("/api/cluster", params={"fresh": "1"}).json()
    assert len(calls) == 2 and answer["fetched_at"] == 110.0
