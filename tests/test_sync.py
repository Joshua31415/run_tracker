"""Sync tests run real `rsync` between temp folders. An ssh source with `host = None` is a plain
local path; a fake `ssh` on PATH (runs the command through a local `sh`) stands in for a host. The
sources use the test lab's launcher `jobs`; a fake `job-states` on PATH answers with no jobs unless a
test puts another one there."""

import json
import os
import shlex
import shutil
import stat
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from testlab import PROFILE, jobs

from tracker.adapters import get_adapter, pick_checkpoints
from tracker.config import Settings, SourceCfg
from tracker.remote import ssh_base
from tracker.sync import (
    CheckFailed,
    ask_job_running,
    load_sync_states,
    sync_all,
    sync_source,
)

RUN = "exp/2026-01-01_00-00-00_a"
REAL_RSYNC = shutil.which("rsync")  # before a test puts a fake one on PATH
JOBS = PROFILE.launchers()["jobs"]


@pytest.fixture(autouse=True)
def silent_job_states(tmp_path, monkeypatch):
    """No test runs a `job-states` of the machine."""
    (tmp_path / "bin").mkdir()
    fake_job_states(tmp_path, "#!/bin/sh\n")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")


def make_settings(tmp_path: Path, *sources: SourceCfg) -> Settings:
    return Settings(
        data_root=tmp_path / "data", state_dir=tmp_path / "state", require_mount=None,
        host="127.0.0.1", port=8000,
        sync_cron="0 7 * * *", running_window_min=15, job_match_window_min=30,
        default_diff_ignore_keys=(), default_table_columns=(), default_pinned_curves=(),
        sources=sources, profile=PROFILE,
    )


def settings_with(settings: Settings, *sources: SourceCfg) -> Settings:
    return replace(settings, sources=sources)


def make_remote(tmp_path: Path, name: str = "remote", run: str = RUN) -> Path:
    remote = tmp_path / name
    run_dir = remote / run
    (run_dir / "params").mkdir(parents=True)
    (run_dir / "params/agent.yaml").write_text("seed: 1\n")
    (run_dir / "events.out.tfevents.1").write_bytes(b"events")
    (run_dir / "model_0.pt").write_bytes(b"0")
    (run_dir / "model_100.pt").write_bytes(b"100")
    (remote / "logs").mkdir()
    (remote / "logs/Walk_a_1.log").write_text("started: 2026-01-01T00:00:00\n")
    return remote


def ssh_source(remote: Path, name: str = "cluster", host: str | None = None, **options: str | None) -> SourceCfg:
    """A `jobs` source whose launcher options are `logs_path` and `options` (None leaves one out)."""
    options = {key: value for key, value in {"logs_path": str(remote / "logs"), **options}.items()
               if value is not None}
    return SourceCfg(name=name, kind="ssh", adapter="rslrl", host=host, runs_path=str(remote), skip=("logs",),
                     scheduler="jobs", launcher_options=options, launcher=JOBS)


def setup(tmp_path: Path) -> tuple[Settings, SourceCfg, Path]:
    remote = make_remote(tmp_path)
    src = ssh_source(remote)
    return make_settings(tmp_path, src), src, remote


def checkpoints(run_dir: Path) -> list[str]:
    return sorted(p.name for p in run_dir.glob("model_*.pt"))


def snapshot(root: Path) -> list[tuple[str, int, int]]:
    """(relative path, size, mtime_ns) of every file under `root`."""
    return sorted((str(p.relative_to(root)), p.stat().st_size, p.stat().st_mtime_ns)
                  for p in root.rglob("*") if p.is_file())


def test_pick_checkpoints_of_several_runs():
    paths = ["e/r1/model_0.pt", "e/r1/model_100.pt", "e/r1/model_1000.pt", "e/r2/model_200.pt",
             "Many modules are hidden in this stack", "e/r1/events.out.tfevents.1"]
    assert sorted(pick_checkpoints(paths, get_adapter("rslrl"), 0)) == ["e/r1/model_1000.pt", "e/r2/model_200.pt"]


def test_pick_checkpoints():
    rslrl = get_adapter("rslrl")
    paths = [f"e/r/model_{i}.pt" for i in [*range(0, 10000, 100), 9999]]
    assert pick_checkpoints(paths, rslrl, 2500) == [
        "e/r/model_2500.pt", "e/r/model_5000.pt", "e/r/model_7500.pt", "e/r/model_9999.pt"]
    assert pick_checkpoints(paths, rslrl, 0) == ["e/r/model_9999.pt"]
    assert pick_checkpoints(paths, rslrl, 5000) == ["e/r/model_5000.pt", "e/r/model_9999.pt"]
    # the latest is itself a multiple: listed once
    assert pick_checkpoints([*paths[:-1], "e/r/model_10000.pt"], rslrl, 2500) == [
        "e/r/model_2500.pt", "e/r/model_5000.pt", "e/r/model_7500.pt", "e/r/model_10000.pt"]
    # iteration 0 only when it is the latest
    assert pick_checkpoints(["e/r/model_0.pt", "e/r/model_50.pt"], rslrl, 2500) == ["e/r/model_50.pt"]
    assert pick_checkpoints(["e/q/model_0.pt"], rslrl, 2500) == ["e/q/model_0.pt"]


def test_sync_mirrors_everything_except_old_checkpoints(tmp_path):
    settings, src, remote = setup(tmp_path)
    before = snapshot(remote)
    st = sync_source(settings, src)
    assert snapshot(remote) == before  # the source is never changed
    assert (remote / RUN / "model_0.pt").is_file()
    run = settings.runs_root(src) / RUN
    assert st.last_error is None and st.last_success is not None
    assert (run / "params/agent.yaml").exists() and (run / "events.out.tfevents.1").exists()
    assert checkpoints(run) == ["model_100.pt"]
    assert not (settings.runs_root(src) / "logs").exists()  # skipped as an experiment
    assert (jobs.logs_root(settings, src) / "Walk_a_1.log").exists()


def test_second_sync_replaces_older_local_checkpoint(tmp_path):
    settings, src, remote = setup(tmp_path)
    sync_source(settings, src)
    (remote / RUN / "model_200.pt").write_bytes(b"200")
    before = snapshot(remote)
    st = sync_source(settings, src)
    assert st.last_error is None
    assert snapshot(remote) == before  # older checkpoints go from the mirror only
    assert checkpoints(settings.runs_root(src) / RUN) == ["model_200.pt"]


def test_never_deletes_a_newer_local_checkpoint(tmp_path):
    settings, src, remote = setup(tmp_path)
    sync_source(settings, src)
    local_run = settings.runs_root(src) / RUN
    (local_run / "model_500.pt").write_bytes(b"500")  # newer than anything left on the source
    sync_source(settings, src)
    assert checkpoints(local_run) == ["model_100.pt", "model_500.pt"]


def test_run_deleted_on_source_stays_in_mirror(tmp_path):
    settings, src, remote = setup(tmp_path)
    sync_source(settings, src)
    for p in sorted((remote / RUN).rglob("*"), reverse=True):
        p.rmdir() if p.is_dir() else p.unlink()
    (remote / RUN).rmdir()
    st = sync_source(settings, src)
    run = settings.runs_root(src) / RUN
    assert st.last_error is None
    assert (run / "params/agent.yaml").exists() and checkpoints(run) == ["model_100.pt"]


def test_local_kind_copies_nothing(tmp_path):
    remote = make_remote(tmp_path)
    src = SourceCfg(name="desk", kind="local", adapter="rslrl", host=None, runs_path=str(remote),
                    skip=())
    settings = make_settings(tmp_path, src)
    st = sync_source(settings, src, now=50.0)
    assert st.last_success == 50.0 and st.last_error is None
    assert not settings.mirror_runs.exists() or not any(settings.mirror_runs.iterdir())
    assert checkpoints(remote / RUN) == ["model_0.pt", "model_100.pt"]  # source untouched


def test_unreachable_source_records_error_and_keeps_last_success(tmp_path):
    settings, src, _ = setup(tmp_path)
    first = sync_source(settings, src, now=100.0)
    assert first.last_error is None
    broken = replace(src, runs_path=str(tmp_path / "does-not-exist"))
    st = sync_source(settings_with(settings, broken), broken, now=200.0)
    assert st.last_error and st.last_success == 100.0 and st.last_attempt == 200.0
    assert checkpoints(settings.runs_root(src) / RUN) == ["model_100.pt"]  # mirror untouched
    [saved] = load_sync_states(settings)
    assert saved == st


def test_sync_all_continues_after_one_source_fails(tmp_path):
    good = ssh_source(make_remote(tmp_path), name="good")
    broken = ssh_source(tmp_path / "does-not-exist", name="broken")
    settings = make_settings(tmp_path, broken, good)
    states = sync_all(settings)
    assert [s.source for s in states] == ["broken", "good"]
    assert states[0].last_error and states[0].last_success is None
    assert states[1].last_error is None and states[1].last_success is not None
    assert load_sync_states(settings) == states


def test_load_sync_states_without_a_sync(tmp_path):
    settings, src, _ = setup(tmp_path)
    [st] = load_sync_states(settings)
    assert (st.source, st.kind, st.last_attempt, st.last_success, st.last_error, st.last_warning) == (
        "cluster", "ssh", None, None, None, None)


FAKE_SSH = '#!/bin/sh\nwhile [ "$1" = "-o" ]; do shift 2; done\nshift\nexec sh -c "$*"\n'


def fake_ssh(tmp_path: Path, monkeypatch, script_text: str = FAKE_SSH) -> None:
    """An `ssh` that drops `-o` options and the host, then runs the command in a local shell,
    the way a remote shell would."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    script = bin_dir / "ssh"
    script.write_text(script_text)
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")


def test_names_with_shell_characters_survive_the_remote_shell(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch)
    run = "exp $HOME/2026-01-01_00-00-00_it's; a `b` (c)"
    remote = make_remote(tmp_path, name="remote dir; $x", run=run)
    src = ssh_source(remote, host="fakehost")
    settings = make_settings(tmp_path, src)
    before = snapshot(remote)
    st = sync_source(settings, src)
    assert st.last_error is None
    assert snapshot(remote) == before  # the source is never changed
    assert (remote / run / "model_0.pt").is_file()
    local_run = settings.runs_root(src) / run
    assert (local_run / "params/agent.yaml").exists()
    assert checkpoints(local_run) == ["model_100.pt"]
    assert (jobs.logs_root(settings, src) / "Walk_a_1.log").exists()


def test_timeout_records_error(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch, script_text="#!/bin/sh\nexec sleep 5\n")
    monkeypatch.setattr("tracker.remote.COMMAND_TIMEOUT_S", 0.5)
    src = ssh_source(make_remote(tmp_path), host="fakehost")
    st = sync_source(make_settings(tmp_path, src), src, now=1.0)
    assert st.last_error.endswith("timed out after 0.5 s") and st.last_success is None


@pytest.mark.parametrize("code, ok", [(24, True), (23, False)])
def test_rsync_vanished_files_is_success_other_codes_fail(tmp_path, monkeypatch, code, ok):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "rsync"  # copies nothing, as if every source file vanished
    fake.write_text(f"#!/bin/sh\necho 'file has vanished' >&2\nexit {code}\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    settings, src, _ = setup(tmp_path)
    st = sync_source(settings, src, now=1.0)
    if ok:
        assert st.last_error is None and st.last_success == 1.0
    else:
        assert st.last_error == "file has vanished" and st.last_success is None


@pytest.mark.parametrize("content", [b"{not json", b"\xff\xfe\x00", b"[1, 2]", b'{"cluster": 5}'])
def test_corrupt_state_file_counts_as_no_state(tmp_path, content):
    settings, src, _ = setup(tmp_path)
    settings.index_dir.mkdir(parents=True)
    (settings.index_dir / "sync_state.json").write_bytes(content)
    [st] = load_sync_states(settings)
    assert (st.last_attempt, st.last_success, st.last_error) == (None, None, None)
    st = sync_source(settings, src, now=7.0)
    assert st.last_error is None and st.last_success == 7.0
    assert load_sync_states(settings) == [st]


def test_unmounted_data_disk_skips_ssh_sync(tmp_path):
    settings, src, _ = setup(tmp_path)
    plain = tmp_path / "plain"  # a folder, not a mount point
    plain.mkdir()
    settings = replace(settings, require_mount=plain)
    settings.index_dir.mkdir(parents=True)
    (settings.index_dir / "sync_state.json").write_text(json.dumps(
        {"cluster": {"last_attempt": 100.0, "last_success": 100.0, "last_error": None}}))
    st = sync_source(settings, src, now=200.0)
    assert st.last_error == f"data disk is not mounted: {plain}"
    assert st.last_attempt == 200.0 and st.last_success == 100.0
    assert not settings.data_root.exists()  # no mirror folder created
    assert load_sync_states(settings) == [st]


def test_unmounted_data_disk_does_not_affect_local_sources(tmp_path):
    src = SourceCfg(name="desk", kind="local", adapter="rslrl", host=None,
                    runs_path=str(make_remote(tmp_path)), skip=())
    settings = replace(make_settings(tmp_path, src), require_mount=tmp_path)
    st = sync_source(settings, src, now=5.0)
    assert st.last_error is None and st.last_success == 5.0


def test_mounted_data_disk_syncs(tmp_path):
    settings, src, _ = setup(tmp_path)
    settings = replace(settings, require_mount=Path("/"))
    assert settings.data_root_available()
    st = sync_source(settings, src)
    assert st.last_error is None
    assert checkpoints(settings.runs_root(src) / RUN) == ["model_100.pt"]


# A `find` that lists what it finds and then exits 1, as after a folder vanished during the walk.
FAKE_SSH_FIND_EXITS_1 = (
    '#!/bin/sh\nwhile [ "$1" = "-o" ]; do shift 2; done\nshift\n'
    'case "$1" in find*) sh -c "$*"; echo "find: transient" >&2; exit 1;; esac\n'
    'exec sh -c "$*"\n'
)


def test_find_exit_1_with_checkpoints_is_success(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch, FAKE_SSH_FIND_EXITS_1)
    src = ssh_source(make_remote(tmp_path), host="fakehost")
    settings = make_settings(tmp_path, src)
    st = sync_source(settings, src)
    assert st.last_error is None
    assert checkpoints(settings.runs_root(src) / RUN) == ["model_100.pt"]


def test_find_exit_1_without_checkpoints_fails(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch, FAKE_SSH_FIND_EXITS_1)
    remote = make_remote(tmp_path)
    for p in (remote / RUN).glob("model_*.pt"):
        p.unlink()
    src = ssh_source(remote, host="fakehost")
    st = sync_source(make_settings(tmp_path, src), src)
    assert st.last_error == "find: transient" and st.last_success is None


def test_find_does_not_walk_skipped_folders(tmp_path):
    # Glob characters in the path must not break the prune pattern. The skipped folder is
    # unreadable, so walking it would make find exit 1 with no checkpoint to show for it.
    remote = make_remote(tmp_path, name="remote [x] *")
    for p in (remote / RUN).glob("model_*.pt"):
        p.unlink()
    src = ssh_source(remote, logs_path=None)
    (remote / "logs").chmod(0)
    try:
        st = sync_source(make_settings(tmp_path, src), src)
    finally:
        (remote / "logs").chmod(0o755)
    assert st.last_error is None


def test_sync_logs_its_outcome(tmp_path, caplog):
    settings, src, _ = setup(tmp_path)
    caplog.set_level("INFO", logger="tracker.sync")
    sync_source(settings, src)
    broken = replace(src, runs_path=str(tmp_path / "does-not-exist"))
    st = sync_source(settings_with(settings, broken), broken)
    [ok, failed] = [r for r in caplog.records if r.name == "tracker.sync"]
    assert ok.levelname == "INFO" and "cluster" in ok.getMessage()
    assert failed.levelname == "WARNING" and "cluster" in failed.getMessage()
    assert st.last_error in failed.getMessage()


def test_excluded_runs_are_not_copied(tmp_path):
    settings, src, remote = setup(tmp_path)
    other = "exp/2026-01-02_00-00-00_other"
    shutil.copytree(remote / RUN, remote / other)
    before = snapshot(remote)
    st = sync_source(settings, src, exclude=frozenset({f"{src.name}/{RUN}", "elsewhere/exp/run"}))
    assert st.last_error is None and snapshot(remote) == before
    root = settings.runs_root(src)
    assert not (root / RUN).exists()  # neither its files nor its checkpoint
    assert (root / other / "params/agent.yaml").exists() and checkpoints(root / other) == ["model_100.pt"]


def test_excluding_a_run_leaves_its_mirrored_files_alone(tmp_path):
    settings, src, remote = setup(tmp_path)
    sync_source(settings, src)
    (remote / RUN / "model_200.pt").write_bytes(b"200")
    sync_source(settings, src, exclude=frozenset({f"{src.name}/{RUN}"}))
    run = settings.runs_root(src) / RUN
    assert (run / "params/agent.yaml").exists() and checkpoints(run) == ["model_100.pt"]


ITERATIONS = [*range(0, 9900, 100), 9999]  # 100 checkpoints
KEPT = ["model_2500.pt", "model_5000.pt", "model_7500.pt", "model_9999.pt"]  # with checkpoint_every = 2500


def add_checkpoints(run_dir: Path, iterations: list[int]) -> None:
    for iteration in iterations:
        (run_dir / f"model_{iteration}.pt").write_bytes(str(iteration).encode())


def remove_checkpoints(run_dir: Path, keep: list[int]) -> None:
    for path in run_dir.glob("model_*.pt"):
        if int(path.stem.removeprefix("model_")) not in keep:
            path.unlink()


def every(settings: Settings, value: int) -> Settings:
    return replace(settings, sync_checkpoint_every=value)


def rsync_of_checkpoints_does(tmp_path: Path, action: str) -> None:
    """Put an `rsync` in `tmp_path/bin` that runs the shell code `action` for the copy of the
    picked checkpoints (`--files-from=-`) and the real rsync for everything else."""
    script = tmp_path / "bin" / "rsync"
    script.write_text(f'#!/bin/sh\nREAL={shlex.quote(REAL_RSYNC)}\nfor arg in "$@"; do\n'
                      f'  if [ "$arg" = --files-from=- ]; then\n    {action}\n  fi\ndone\n'
                      f'exec "$REAL" "$@"\n')
    script.chmod(script.stat().st_mode | stat.S_IXUSR)


def test_sync_fetches_the_kept_checkpoints(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch)
    remote = make_remote(tmp_path)
    add_checkpoints(remote / RUN, ITERATIONS)
    src = ssh_source(remote, host="fakehost")
    settings = every(make_settings(tmp_path, src), 2500)
    before = snapshot(remote)
    st = sync_source(settings, src)
    assert st.last_error is None and snapshot(remote) == before
    assert checkpoints(settings.runs_root(src) / RUN) == KEPT


def test_checkpoints_are_removed_only_after_the_kept_ones_arrived(tmp_path):
    settings, src, remote = setup(tmp_path)
    other = "exp/2026-01-02_00-00-00_other"
    shutil.copytree(remote / RUN, remote / other)
    add_checkpoints(remote / RUN, ITERATIONS[:-1])
    sync_source(settings, src)  # latest only: model_9800 and, for the other run, model_100
    run, other_run = settings.runs_root(src) / RUN, settings.runs_root(src) / other
    assert checkpoints(run) == ["model_9800.pt"]
    add_checkpoints(remote / RUN, [9999])
    add_checkpoints(remote / other, [200])
    settings = every(settings, 2500)

    rsync_of_checkpoints_does(tmp_path, 'echo "rsync: connection lost" >&2; exit 12')
    st = sync_source(settings, src)
    assert st.last_error == "rsync: connection lost"
    assert checkpoints(run) == ["model_9800.pt"] and checkpoints(other_run) == ["model_100.pt"]

    rsync_of_checkpoints_does(tmp_path, 'exec "$REAL" --exclude=model_5000.pt "$@"')  # one does not arrive
    assert sync_source(settings, src).last_error is None
    assert checkpoints(run) == ["model_2500.pt", "model_7500.pt", "model_9800.pt", "model_9999.pt"]
    assert checkpoints(other_run) == ["model_200.pt"]  # all of its kept checkpoints arrived

    (tmp_path / "bin" / "rsync").unlink()
    assert sync_source(settings, src).last_error is None
    assert checkpoints(run) == KEPT


def test_changing_checkpoint_every(tmp_path):
    settings, src, remote = setup(tmp_path)
    gone = "exp/2026-01-02_00-00-00_gone"
    shutil.copytree(remote / RUN, remote / gone)
    for run in (RUN, gone):
        add_checkpoints(remote / run, ITERATIONS)
    sync_source(every(settings, 2500), src)
    root = settings.runs_root(src)
    assert checkpoints(root / RUN) == KEPT and checkpoints(root / gone) == KEPT
    shutil.rmtree(remote / gone)

    assert sync_source(every(settings, 5000), src).last_error is None
    assert checkpoints(root / RUN) == ["model_5000.pt", "model_9999.pt"]
    assert sync_source(every(settings, 0), src).last_error is None
    assert checkpoints(root / RUN) == ["model_9999.pt"]
    assert checkpoints(root / gone) == KEPT  # gone from the source: keeps what the mirror has


@pytest.mark.parametrize("value", [0, 2500])
def test_latest_checkpoint_is_never_removed(tmp_path, value):
    settings, src, remote = setup(tmp_path)
    add_checkpoints(remote / RUN, ITERATIONS)
    settings = every(settings, value)
    sync_source(settings, src)
    run = settings.runs_root(src) / RUN
    remove_checkpoints(remote / RUN, keep=list(range(0, 5000, 100)))  # the source cleaned up: latest 4900
    assert sync_source(settings, src).last_error is None
    expected = {0: ["model_4900.pt", "model_9999.pt"],
                2500: ["model_2500.pt", "model_4900.pt", "model_5000.pt", "model_7500.pt", "model_9999.pt"]}
    assert checkpoints(run) == expected[value]


FAKE_JOB_STATES = """#!/bin/sh
echo "$@" > "$(dirname "$0")/job-states.args"
echo "21411552|Walk-Modes_k8|TIMEOUT|2026-11-18T22:54:39|2026-11-19T02:54:58"
"""


def fake_job_states(tmp_path: Path, script_text: str = FAKE_JOB_STATES) -> Path:
    """Put a `job-states` next to the fake `ssh` (call `fake_ssh` first). The default one writes
    its arguments to `job-states.args`, so a test can tell that it ran."""
    script = tmp_path / "bin" / "job-states"
    script.write_text(script_text)
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def saved_states(settings: Settings, src: SourceCfg) -> list[tuple[str, str]]:
    """(job id, state) of the job states the sync saved for the source."""
    return [(r.job_id, r.state) for r in jobs.load_states(jobs.states_file(settings, src))]


def test_sync_saves_the_job_states(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch)
    fake_job_states(tmp_path)
    src = ssh_source(make_remote(tmp_path), host="fakehost")
    settings = make_settings(tmp_path, src)
    assert sync_source(settings, src).last_error is None
    assert saved_states(settings, src) == [("21411552", "TIMEOUT")]
    assert (tmp_path / "bin" / "job-states.args").exists()  # asked on the host


def test_sync_without_a_scheduler_does_not_ask_for_jobs(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch)
    fake_job_states(tmp_path)
    src = replace(ssh_source(make_remote(tmp_path), host="fakehost", logs_path=None), scheduler=None,
                  launcher=None)
    settings = make_settings(tmp_path, src)
    assert sync_source(settings, src).last_error is None
    assert not (tmp_path / "bin" / "job-states.args").exists() and not jobs.states_file(settings, src).exists()


def test_job_states_failure_is_a_warning(tmp_path, monkeypatch, caplog):
    fake_ssh(tmp_path, monkeypatch)
    fake_job_states(tmp_path, "#!/bin/sh\necho 'job-states: the scheduler is down' >&2\nexit 1\n")
    src = ssh_source(make_remote(tmp_path), host="fakehost")
    settings = make_settings(tmp_path, src)
    st = sync_source(settings, src, now=5.0)
    assert st.last_error is None and st.last_success == 5.0
    assert st.last_warning == "job states: job-states: the scheduler is down"
    assert "the scheduler is down" in caplog.text
    assert (settings.runs_root(src) / RUN / "params/agent.yaml").exists()


def test_job_scripts_are_mirrored(tmp_path):
    remote = make_remote(tmp_path)
    scripts = tmp_path / "job_scripts"
    (scripts / "sub").mkdir(parents=True)
    (scripts / "Walk_a_20260101_000000.job").write_text("command: train.py\n")
    (scripts / "other.txt").write_text("x")
    (scripts / "sub" / "Walk_b_20260101_000000.job").write_text("command: train.py\n")
    src = ssh_source(remote, scripts_path=str(scripts))
    settings = make_settings(tmp_path, src)
    before = snapshot(scripts)
    assert sync_source(settings, src).last_error is None
    assert snapshot(scripts) == before
    assert sorted(p.name for p in jobs.scripts_root(settings, src).iterdir()) == ["Walk_a_20260101_000000.job"]
    # a script that is gone from the source stays in the mirror
    (scripts / "Walk_a_20260101_000000.job").unlink()
    assert sync_source(settings, src).last_error is None
    assert (jobs.scripts_root(settings, src) / "Walk_a_20260101_000000.job").is_file()


def auxiliary_steps_setup(tmp_path: Path, monkeypatch) -> tuple[Settings, SourceCfg, Path]:
    """A `jobs` source (local paths) with a job script folder, a fake `job-states` and a fake `rsync`
    (see `rsync_fails_for`). Returns the settings, the source and the remote folder."""
    remote = make_remote(tmp_path)
    scripts = tmp_path / "job_scripts"
    scripts.mkdir()
    (scripts / "Walk_a_20260101_000000.job").write_text("command: train.py\n")
    src = ssh_source(remote, scripts_path=str(scripts))
    fake_job_states(tmp_path)
    rsync_fails_for(tmp_path, None)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/usr/bin:/bin")
    return make_settings(tmp_path, src), src, remote


def rsync_fails_for(tmp_path: Path, folder: Path | None) -> None:
    """Put an `rsync` in `tmp_path/bin` that fails with exit 23 when asked to copy `folder` and
    runs the real rsync otherwise."""
    fail = shlex.quote(f"{folder}/") if folder is not None else "''"
    script = tmp_path / "bin" / "rsync"
    script.write_text(f'#!/bin/sh\nfor arg in "$@"; do\n  if [ "$arg" = {fail} ]; then\n'
                      f'    echo "rsync: change_dir {folder} failed" >&2; exit 23\n  fi\ndone\n'
                      f'exec {shlex.quote(REAL_RSYNC)} "$@"\n')
    script.chmod(script.stat().st_mode | stat.S_IXUSR)


def test_sync_succeeds_when_job_log_copy_fails(tmp_path, monkeypatch):
    settings, src, remote = auxiliary_steps_setup(tmp_path, monkeypatch)
    rsync_fails_for(tmp_path, remote / "logs")
    st = sync_source(settings, src, now=5.0)
    assert st.last_error is None and st.last_success == 5.0
    assert st.last_warning == f"job logs: rsync: change_dir {remote / 'logs'} failed"
    assert (tmp_path / "bin" / "job-states.args").exists()  # the later steps still ran
    assert saved_states(settings, src) == [("21411552", "TIMEOUT")]
    assert (jobs.scripts_root(settings, src) / "Walk_a_20260101_000000.job").is_file()
    assert (settings.runs_root(src) / RUN / "params/agent.yaml").exists()
    assert load_sync_states(settings) == [st]


def test_sync_succeeds_when_job_script_copy_fails(tmp_path, monkeypatch):
    settings, src, _ = auxiliary_steps_setup(tmp_path, monkeypatch)
    rsync_fails_for(tmp_path, Path(src.launcher_options["scripts_path"]))
    st = sync_source(settings, src, now=5.0)
    assert st.last_error is None and st.last_success == 5.0
    assert st.last_warning.startswith("job scripts: ")
    assert (tmp_path / "bin" / "job-states.args").exists()
    assert (jobs.logs_root(settings, src) / "Walk_a_1.log").exists()


def test_sync_fails_when_run_transfer_fails(tmp_path, monkeypatch):
    settings, src, remote = auxiliary_steps_setup(tmp_path, monkeypatch)
    assert sync_source(settings, src, now=5.0).last_error is None
    (tmp_path / "bin" / "job-states.args").unlink()
    rsync_fails_for(tmp_path, remote)
    st = sync_source(settings, src, now=6.0)
    assert st.last_error == f"rsync: change_dir {remote} failed"
    assert st.last_success == 5.0 and st.last_warning is None
    assert not (tmp_path / "bin" / "job-states.args").exists()  # no auxiliary step after a failed transfer


def test_warning_cleared_by_next_clean_sync(tmp_path, monkeypatch):
    settings, src, remote = auxiliary_steps_setup(tmp_path, monkeypatch)
    rsync_fails_for(tmp_path, remote / "logs")
    assert sync_source(settings, src, now=5.0).last_warning.startswith("job logs: ")
    rsync_fails_for(tmp_path, None)
    st = sync_source(settings, src, now=6.0)
    assert (st.last_error, st.last_warning, st.last_success) == (None, None, 6.0)
    assert load_sync_states(settings) == [st]


def test_warnings_of_several_steps_are_joined(tmp_path, monkeypatch):
    settings, src, remote = auxiliary_steps_setup(tmp_path, monkeypatch)
    rsync_fails_for(tmp_path, remote / "logs")
    fake_job_states(tmp_path, "#!/bin/sh\necho 'job-states: down' >&2\nexit 1\n")
    st = sync_source(settings, src)
    assert st.last_warning == f"job logs: rsync: change_dir {remote / 'logs'} failed; job states: job-states: down"


def test_a_step_that_raises_is_a_warning(tmp_path, monkeypatch, caplog):
    # Any error of an auxiliary step (here a bug in the launcher's `save`) is that step's warning:
    # the run transfer is still recorded and the other steps still run.
    import tracker.sync
    from tracker.launchers import Query
    settings, src, _ = auxiliary_steps_setup(tmp_path, monkeypatch)
    real = tracker.sync.source_launcher(src)

    def broken_save(output: str) -> None:
        raise ValueError("cannot read the output")

    class WithABrokenStep:
        def sync_steps(self, settings, src):
            return (Query("broken step", ("true",), broken_save), *real.sync_steps(settings, src))

    monkeypatch.setattr(tracker.sync, "source_launcher", lambda src: WithABrokenStep())
    st = sync_source(settings, src, now=5.0)
    assert st.last_error is None and st.last_success == 5.0
    assert st.last_warning == "broken step: ValueError: cannot read the output"
    assert load_sync_states(settings) == [st]
    assert (jobs.logs_root(settings, src) / "Walk_a_1.log").exists()  # the other steps still ran
    assert (jobs.scripts_root(settings, src) / "Walk_a_20260101_000000.job").is_file()
    assert saved_states(settings, src) == [("21411552", "TIMEOUT")]
    [record] = [r for r in caplog.records if "broken step" in r.getMessage()]
    assert record.levelname == "WARNING" and record.exc_info is not None  # with its traceback


def test_a_launcher_whose_sync_steps_raises_is_a_warning(tmp_path, monkeypatch, caplog):
    # A bug in the launcher's `sync_steps` itself: the run transfer is still recorded.
    import tracker.sync
    settings, src, _ = auxiliary_steps_setup(tmp_path, monkeypatch)

    class BrokenSteps:
        def sync_steps(self, settings, src):
            raise RuntimeError("boom")

    monkeypatch.setattr(tracker.sync, "source_launcher", lambda src: BrokenSteps())
    st = sync_source(settings, src, now=5.0)
    assert st.last_error is None and st.last_success == 5.0
    assert st.last_warning == "the launcher's sync steps: RuntimeError: boom"
    assert load_sync_states(settings) == [st]
    assert (settings.runs_root(src) / RUN / "params/agent.yaml").exists()
    [record] = [r for r in caplog.records if "boom" in r.getMessage()]
    assert record.levelname == "WARNING" and record.exc_info is not None


def test_ssh_and_rsync_have_timeouts(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch)
    fake_job_states(tmp_path)
    scripts = tmp_path / "job_scripts"
    scripts.mkdir()
    src = ssh_source(make_remote(tmp_path), host="fakehost", scripts_path=str(scripts))
    commands = []
    real_run = subprocess.run

    def recording_run(cmd, *args, **kwargs):
        commands.append(cmd)
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr("tracker.remote.subprocess.run", recording_run)
    assert sync_source(make_settings(tmp_path, src), src).last_error is None
    rsyncs = [cmd for cmd in commands if cmd[0] == "rsync"]
    ssh_calls = [cmd for cmd in commands if cmd[0] == "ssh"]
    ssh_calls += [shlex.split(cmd[cmd.index("-e") + 1]) for cmd in rsyncs]
    assert len(rsyncs) == 4 and len(ssh_calls) == 6  # runs, checkpoints, logs, scripts; find; job states
    for cmd in rsyncs:
        assert "--timeout=120" in cmd
    for cmd in ssh_calls:
        options = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == "-o"]
        assert "ServerAliveInterval=15" in options and "ServerAliveCountMax=4" in options


def test_every_ssh_call_of_a_sync_shares_one_connection(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch)
    fake_job_states(tmp_path)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    src = ssh_source(make_remote(tmp_path), host="fakehost")
    commands = []
    real_run = subprocess.run

    def recording_run(cmd, *args, **kwargs):
        commands.append(cmd)
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr("tracker.remote.subprocess.run", recording_run)
    assert sync_source(make_settings(tmp_path, src), src).last_error is None
    ssh_calls = [cmd for cmd in commands if cmd[0] == "ssh"]
    ssh_calls += [shlex.split(cmd[cmd.index("-e") + 1]) for cmd in commands if cmd[0] == "rsync"]
    assert ssh_calls
    for cmd in ssh_calls:
        options = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == "-o"]
        assert "ControlMaster=auto" in options and f"ControlPath={tmp_path}/tracker-ssh-%C" in options


def test_ssh_options_come_before_the_trackers_own(tmp_path, monkeypatch):
    # ssh takes the first value of an option, so the user's options win.
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    settings = replace(make_settings(tmp_path), sync_ssh_options=("-o", "ConnectTimeout=60", "-J", "jump"))
    cmd = ssh_base(settings)
    assert cmd[:5] == ["ssh", "-o", "ConnectTimeout=60", "-J", "jump"]
    assert cmd.index("ConnectTimeout=60") < cmd.index("ConnectTimeout=20")
    assert "ControlMaster=auto" in cmd


def test_without_own_ssh_connection_every_call_leaves_sharing_to_the_ssh_config(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch)
    fake_job_states(tmp_path)
    src = ssh_source(make_remote(tmp_path), host="fakehost")
    commands = []
    real_run = subprocess.run

    def recording_run(cmd, *args, **kwargs):
        commands.append(cmd)
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr("tracker.remote.subprocess.run", recording_run)
    settings = replace(make_settings(tmp_path, src), sync_own_ssh_connection=False,
                       sync_ssh_options=("-o", "LogLevel=ERROR"))
    assert sync_source(settings, src).last_error is None
    ssh_calls = [cmd for cmd in commands if cmd[0] == "ssh"]
    ssh_calls += [shlex.split(cmd[cmd.index("-e") + 1]) for cmd in commands if cmd[0] == "rsync"]
    assert ssh_calls
    for cmd in ssh_calls:
        assert cmd[1:3] == ["-o", "LogLevel=ERROR"]
        assert not any(arg.startswith(("ControlMaster", "ControlPath", "ControlPersist")) for arg in cmd)


def counting_ssh(tmp_path: Path, monkeypatch, refusals: int, message: str) -> Path:
    """A fake ssh that fails with `message` the first `refusals` times, then works like `FAKE_SSH`."""
    count = tmp_path / "ssh.count"
    count.write_text("0")
    fake_ssh(tmp_path, monkeypatch, f"""#!/bin/sh
n=$(cat {shlex.quote(str(count))}); echo $((n + 1)) > {shlex.quote(str(count))}
if [ "$n" -lt {refusals} ]; then echo {shlex.quote(message)} >&2; exit 255; fi
""" + FAKE_SSH.removeprefix("#!/bin/sh\n"))
    return count


REFUSED = "kex_exchange_identification: read: Connection reset by peer"


def test_a_refused_login_is_tried_again(tmp_path, monkeypatch):
    count = counting_ssh(tmp_path, monkeypatch, refusals=2, message=REFUSED)
    fake_job_states(tmp_path, FAKE_JOB_STATES + f"printf '%s' '{RUNNING_JOB}'\n")
    waits = []
    monkeypatch.setattr("tracker.remote._sleep", waits.append)
    src = ssh_source(make_remote(tmp_path), host="fakehost")
    assert ask_job_running(make_settings(tmp_path, src), src) is True
    assert waits == [5, 20] and count.read_text().strip() == "3"


def test_a_login_refused_every_time_fails_after_the_last_try(tmp_path, monkeypatch):
    count = counting_ssh(tmp_path, monkeypatch, refusals=99, message=REFUSED)
    monkeypatch.setattr("tracker.remote._sleep", lambda s: None)
    src = ssh_source(make_remote(tmp_path), host="fakehost")
    with pytest.raises(CheckFailed, match="kex_exchange_identification"):
        ask_job_running(make_settings(tmp_path, src), src)
    assert count.read_text().strip() == "3"


def test_other_ssh_failures_are_not_tried_again(tmp_path, monkeypatch):
    count = counting_ssh(tmp_path, monkeypatch, refusals=99, message="Permission denied (publickey).")
    monkeypatch.setattr("tracker.remote._sleep", lambda s: pytest.fail("waited"))
    src = ssh_source(make_remote(tmp_path), host="fakehost")
    with pytest.raises(CheckFailed, match="Permission denied"):
        ask_job_running(make_settings(tmp_path, src), src)
    assert count.read_text().strip() == "1"


RUNNING_JOB = "21411600|Walk-Modes_live|RUNNING|2026-11-19T10:00:00|Unknown\n"


def test_running_check_asks_the_host_and_writes_nothing(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch)
    fake_job_states(tmp_path, FAKE_JOB_STATES + f"printf '%s' '{RUNNING_JOB}'\n")
    src = ssh_source(make_remote(tmp_path), host="fakehost")
    settings = make_settings(tmp_path, src)
    assert ask_job_running(settings, src) is True
    assert (tmp_path / "bin" / "job-states.args").exists()  # asked on the host
    fake_job_states(tmp_path)  # one job, ended
    assert ask_job_running(settings, src) is False
    assert not settings.state_dir.exists() and not settings.data_root.exists()  # no sync state, no job states


def test_running_check_without_a_launcher_asks_nothing(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch)
    fake_job_states(tmp_path)
    src = replace(ssh_source(make_remote(tmp_path), host="fakehost", logs_path=None), scheduler=None,
                  launcher=None)
    assert ask_job_running(make_settings(tmp_path, src), src) is None
    assert not (tmp_path / "bin" / "job-states.args").exists()


def test_running_check_that_cannot_reach_the_host_fails(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch, "#!/bin/sh\necho 'ssh: connect to host fakehost: Network is unreachable' >&2\n"
                                    "exit 255\n")
    src = ssh_source(make_remote(tmp_path), host="fakehost")
    with pytest.raises(CheckFailed, match="Network is unreachable"):
        ask_job_running(make_settings(tmp_path, src), src)


def test_running_check_has_a_short_timeout(tmp_path, monkeypatch):
    fake_ssh(tmp_path, monkeypatch, script_text="#!/bin/sh\nexec sleep 5\n")
    monkeypatch.setattr("tracker.sync.CHECK_TIMEOUT_S", 0.5)
    src = ssh_source(make_remote(tmp_path), host="fakehost")
    with pytest.raises(CheckFailed, match="timed out after 0.5 s"):
        ask_job_running(make_settings(tmp_path, src), src)


def test_a_mirror_step_with_a_subfolder_copies_only_those_folders(tmp_path, monkeypatch):
    # `Mirror.subfolder`: of each folder in the step's path only its `<subfolder>/` is copied, to the
    # same place under the destination, with `include` applied to its files. The runs of the group
    # folder `branch` are mirrored as usual, without its skipped `logs` folder.
    import tracker.sync
    from tracker.launchers import Mirror
    remote = make_remote(tmp_path)
    make_remote(tmp_path / "remote", name="branch", run="walk/2026-01-02_00-00-00_m")
    trees = tmp_path / "trees"
    (trees / "branch" / "jobs").mkdir(parents=True)
    (trees / "branch" / "jobs" / "Walk_m_20260102_000000.job").write_text("command: train.py\n")
    (trees / "branch" / "jobs" / "notes.txt").write_text("not a job script")
    (trees / "branch" / "train.py").write_text("code")
    (trees / "branch" / "src").mkdir()
    src = ssh_source(remote)
    settings = make_settings(tmp_path, src)
    copied = tmp_path / "data" / "tree_scripts"

    class WithASubfolderStep:
        def sync_steps(self, settings, src):
            return (Mirror("tree scripts", str(trees), copied, include="*.job", subfolder="jobs"),
                    *JOBS.sync_steps(settings, src))

    monkeypatch.setattr(tracker.sync, "source_launcher", lambda src: WithASubfolderStep())
    st = sync_source(settings, src)
    assert st.last_error is None and st.last_warning is None
    run = settings.runs_root(src) / "branch" / "walk" / "2026-01-02_00-00-00_m"
    assert checkpoints(run) == ["model_100.pt"]
    assert not (settings.runs_root(src) / "branch" / "logs").exists()  # skipped inside a group folder too
    assert sorted(str(p.relative_to(copied)) for p in copied.rglob("*") if p.is_file()) == [
        "branch/jobs/Walk_m_20260102_000000.job"]
    assert (jobs.logs_root(settings, src) / "Walk_a_1.log").exists()
