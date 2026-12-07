"""The pieces a render and an evaluation share (`tracker.render`): running a lab script to its end and
recording a failure. The scripts are small Python programs run under this Python."""

import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from render_helpers import make_render, make_settings

import tracker.render
from tracker.render import record_failure, run_lab_script


class Failed(Exception):
    pass


@pytest.fixture
def render(tmp_path):
    cfg = make_render(tmp_path, python=Path(sys.executable), env={"LAB_VALUE": "from the config"})
    cfg.lab_dir.mkdir()
    return cfg


def python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def test_runs_in_the_lab_and_returns_the_exit_code(render, tmp_path):
    log = tmp_path / "logs" / "run.log"
    code = run_lab_script(render, python("import os, sys; print(os.getcwd(), os.environ['LAB_VALUE'], flush=True);"
                                         "print('to stderr', file=sys.stderr); sys.exit(3)"),
                          log, name="thing", failed=Failed)
    assert code == 3
    assert log.read_text().splitlines() == [f"{render.lab_dir} from the config", "to stderr"]
    assert not tracker.render._running


def test_a_script_that_cannot_start_raises(render, tmp_path):
    with pytest.raises(Failed, match="^could not start the thing: .*No such file"):
        run_lab_script(render, [str(tmp_path / "missing")], tmp_path / "run.log", name="thing", failed=Failed)


def test_a_timeout_kills_the_whole_group(render, tmp_path, monkeypatch):
    # 15 "minutes" are 1.5 s: time for the script to start its child and write the pids file first.
    monkeypatch.setattr(tracker.render, "SECONDS_PER_MINUTE", 0.1)
    pids = tmp_path / "pids"
    script = (f"import os, subprocess, sys, time; child = subprocess.Popen([sys.executable, '-c', 'import time; "
              f"time.sleep(60)']); open({str(pids)!r}, 'w').write(f'{{os.getpid()}} {{child.pid}}'); time.sleep(60)")
    started = time.monotonic()
    with pytest.raises(Failed, match="^timed out after 15 min$"):
        run_lab_script(render, python(script), tmp_path / "run.log", name="thing", failed=Failed)
    assert time.monotonic() - started < 30
    deadline = time.monotonic() + 5
    while any(alive(int(pid)) for pid in pids.read_text().split()) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not any(alive(int(pid)) for pid in pids.read_text().split())
    assert not tracker.render._running


def alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


def test_record_failure(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    written = []
    assert record_failure(settings, "boom", lambda: written.append(1)) == "boom" and written == [1]

    def full_disk():
        raise OSError("No space left on device")

    note = " (the failure could not be recorded: No space left on device)"
    assert record_failure(settings, "boom", full_disk) == "boom" + note
    assert record_failure(settings, "x" * 600, full_disk) == ("x" * 600 + note)[-500:]
    unmounted = replace(settings, require_mount=tmp_path / "not-mounted")
    assert record_failure(unmounted, "boom", lambda: pytest.fail("written")) == "boom"
