"""Fetching the Cluster page's data from a source's host, and caching it. The source uses the test
lab's launcher `jobs`, whose host prints the status as JSON (`cluster-status`)."""

import json
import shlex
import threading
from dataclasses import replace

import pytest
from test_config import source_block, write_config
from testlab import LAB, jobs

from tracker.cluster import ClusterCache, cluster_sources, ssh_command
from tracker.config import load_settings


def queue_job(job_id: str, name: str, state: str, **fields) -> dict:
    return {"job_id": job_id, "name": name, "state": state, "time_used": "0:00", "time_limit": "1-00:00:00",
            "partition": "gpu.24h", "cpus": 8, "memory": "32G", "gpus": "1× gpu_a", "reason": None,
            "start": None, "submitted": "2026-11-23T13:02:52", **fields}


# What `cluster-status` prints on the host: a pending job array, a running job and a job without GPUs.
QUEUE = json.dumps({
    "jobs": [queue_job("1001_[0-24]", "Walk-Modes_k8", "PENDING", reason="Priority", start="2026-11-23T15:10:38"),
             queue_job("1002", "Walk-Modes_base-k1", "RUNNING", time_used="3:12:05"),
             queue_job("1003", "evaluate", "RUNNING", gpus=None, cpus=2, memory="8G")],
    "gpus": [["gpu_a", 5, 32], ["gpu_b", 0, 8]],
    "fairshare": [["lab_share", 0.880835]],
    "warnings": [],
})
# What `cluster-share` prints on the host.
SHARE = "The lab_share share contains 272 CPU cores, 960 GiB of system RAM, and 34 GPUs.\n"
SHARE_CALL = shlex.join(jobs.SHARE_COMMAND)


@pytest.fixture
def settings(tmp_path):
    sources = (source_block(name="cluster", kind="ssh", host="h") + 'scheduler = "jobs"\n'
               + source_block(name="here") + f'\n[lab]\npath = "{LAB}"\n')
    return load_settings(write_config(tmp_path, sources=sources))


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class FakeHost:
    """The `run` of a ClusterCache: records each command; answers with the fixtures or fails."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.fail: str | None = None

    def __call__(self, cmd: list[str]) -> str:
        self.calls.append(cmd)
        if self.fail is not None:
            raise RuntimeError(self.fail)
        return SHARE if cmd[-1] == SHARE_CALL else QUEUE


def cache_with(settings, host, clock):
    return ClusterCache(settings, run=host, clock=clock)


def test_cluster_sources_are_ssh_sources_with_a_cluster_launcher(settings):
    assert [src.name for src in cluster_sources(settings)] == ["cluster"]


def test_caches_the_queue_for_30_s(settings):
    host, clock = FakeHost(), Clock()
    cache = cache_with(settings, host, clock)
    [src] = cluster_sources(settings)
    first = cache.queue(src)
    assert first.source == "cluster" and first.error is None and first.fetched_at == 0
    assert len(first.status.jobs) == 3
    clock.now = 29
    cache.queue(src)
    assert len(host.calls) == 1
    clock.now = 31
    assert cache.queue(src).fetched_at == 31
    assert len(host.calls) == 2


def test_failure_keeps_the_last_good_status(settings):
    host, clock = FakeHost(), Clock()
    cache = cache_with(settings, host, clock)
    [src] = cluster_sources(settings)
    good = cache.queue(src).status
    host.fail = "ssh: connect to host h port 22: Connection timed out"
    clock.now = 31
    answer = cache.queue(src)
    assert answer.status == good and answer.fetched_at == 0
    assert "Connection timed out" in answer.error
    clock.now = 40  # the failure is cached too: no new attempt
    cache.queue(src)
    assert len(host.calls) == 2


def test_first_failure_has_no_status(settings):
    host, clock = FakeHost(), Clock()
    host.fail = "ssh: Could not resolve hostname h"
    [src] = cluster_sources(settings)
    answer = cache_with(settings, host, clock).queue(src)
    assert answer.status is None and answer.fetched_at is None
    assert "Could not resolve hostname" in answer.error


def test_concurrent_gets_run_one_fetch(settings):
    release, started = threading.Event(), threading.Event()
    calls = []

    def slow_host(cmd):
        calls.append(cmd)
        started.set()
        release.wait(5)
        return QUEUE

    cache = ClusterCache(settings, run=slow_host, clock=Clock())
    [src] = cluster_sources(settings)
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(cache.queue(src))) for _ in range(2)]
    threads[0].start()
    started.wait(5)
    threads[1].start()
    release.set()
    for t in threads:
        t.join(5)
    assert len(calls) == 1
    assert len(answers) == 2 and answers[0] == answers[1]


def test_share_is_cached_for_a_day_and_fetched_separately(settings):
    host, clock = FakeHost(), Clock()
    cache = cache_with(settings, host, clock)
    [src] = cluster_sources(settings)
    answer = cache.share(src)
    assert "34 GPUs" in answer.text and answer.error is None and answer.fetched_at == 0
    assert host.calls[0][-1] == SHARE_CALL
    clock.now = 3600
    cache.share(src)
    assert len(host.calls) == 1
    clock.now = 24 * 3600 + 1
    cache.share(src)
    assert len(host.calls) == 2


def test_slow_fetch_is_not_repeated_by_waiters(settings):
    clock = Clock()
    release, started = threading.Event(), threading.Event()
    calls = []

    def slow_host(cmd):  # takes 40 s of the clock, then fails (a hanging connection)
        calls.append(cmd)
        started.set()
        release.wait(5)
        clock.now += 40
        raise RuntimeError("ssh timed out")

    cache = ClusterCache(settings, run=slow_host, clock=clock)
    [src] = cluster_sources(settings)
    threads = [threading.Thread(target=lambda: cache.queue(src)) for _ in range(3)]
    threads[0].start()
    started.wait(5)
    for t in threads[1:]:
        t.start()
    release.set()
    for t in threads:
        t.join(5)
    assert len(calls) == 1
    clock.now += 20  # the next poll, 20 s after the slow failure ended: still cached
    cache.queue(src)
    assert len(calls) == 1


def test_failed_share_is_retried_after_30_s(settings):
    host, clock = FakeHost(), Clock()
    cache = cache_with(settings, host, clock)
    [src] = cluster_sources(settings)
    host.fail = "ssh: Could not resolve hostname h"
    assert cache.share(src).error is not None
    host.fail = None
    clock.now = 31
    answer = cache.share(src)
    assert answer.error is None and "34 GPUs" in answer.text


def test_fresh_refetches_an_answer_older_than_5_s(settings):
    host, clock = FakeHost(), Clock()
    cache = cache_with(settings, host, clock)
    [src] = cluster_sources(settings)
    cache.queue(src)
    clock.now = 4
    cache.queue(src, fresh=True)
    assert len(host.calls) == 1
    clock.now = 6
    assert cache.queue(src, fresh=True).fetched_at == 6
    assert len(host.calls) == 2


def test_control_socket_goes_in_the_runtime_dir(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    [src] = cluster_sources(settings)
    assert f"ControlPath={tmp_path}/tracker-ssh-%C" in ssh_command(settings, src, ("true",))


def test_command_goes_over_ssh_with_connection_sharing(settings, monkeypatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    [src] = cluster_sources(settings)
    cmd = ssh_command(settings, src, ("sh", "-c", "echo 'a b'; cluster-status"))
    assert cmd[0] == "ssh" and "BatchMode=yes" in cmd
    assert "ControlMaster=auto" in cmd and "ControlPersist=120" in cmd
    assert f"ControlPath={settings.state_dir}/ssh-%C" in cmd
    assert cmd[-2:] == ["h", shlex.join(("sh", "-c", "echo 'a b'; cluster-status"))]


def test_cluster_commands_take_the_ssh_settings(settings, monkeypatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    [src] = cluster_sources(settings)
    custom = replace(settings, sync_ssh_options=("-o", "ConnectTimeout=60"), sync_own_ssh_connection=False)
    cmd = ssh_command(custom, src, ("true",))
    assert cmd[:3] == ["ssh", "-o", "ConnectTimeout=60"]
    assert not any(arg.startswith(("ControlMaster", "ControlPath", "ControlPersist")) for arg in cmd)
