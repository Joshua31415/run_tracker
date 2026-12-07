"""The command runner the sync and the Cluster page share (`tracker.remote`). The commands are local
shell commands; ssh itself is faked in `test_sync.py`."""

import pytest

import tracker.remote
from tracker.remote import CommandFailed, error_text, run_command


def sh(script: str) -> list[str]:
    return ["sh", "-c", script]


def test_run_returns_the_output_of_an_accepted_exit_code():
    assert run_command(sh("echo out")).stdout == "out\n"
    assert run_command(sh("echo some; exit 24"), ok_codes=(0, 24)).returncode == 24
    assert run_command(["cat"], stdin="in").stdout == "in"


def test_run_raises_with_the_error_output_or_the_exit_code():
    with pytest.raises(CommandFailed, match="^it broke$"):
        run_command(sh("echo it broke >&2; exit 1"))
    with pytest.raises(CommandFailed, match="^sh exited with code 3$"):
        run_command(sh("exit 3"))
    with pytest.raises(CommandFailed, match="^no-such-command-here: "):
        run_command(["no-such-command-here"])


def test_run_times_out_with_the_error_output_first(monkeypatch):
    with pytest.raises(CommandFailed, match="^waiting\nsh timed out after 0.3 s$"):
        run_command(sh("echo waiting >&2; exec sleep 5"), timeout_s=0.3)
    monkeypatch.setattr(tracker.remote, "COMMAND_TIMEOUT_S", 0.3)
    with pytest.raises(CommandFailed, match="timed out after 0.3 s$"):
        run_command(sh("exec sleep 5"))


def test_run_tries_a_refused_login_again(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(tracker.remote, "_sleep", waits.append)
    count = tmp_path / "count"
    count.write_text("0")
    script = (f"n=$(cat {count}); echo $((n + 1)) > {count}; "
              "if [ $n -lt 2 ]; then echo 'kex_exchange_identification: Connection reset' >&2; exit 255; fi; echo in")
    assert run_command(sh(script)).stdout == "in\n"
    assert waits == [5, 20] and count.read_text().strip() == "3"


def test_error_text():
    assert error_text(CommandFailed("rsync: gone")) == "rsync: gone"
    assert error_text(ValueError("bad")) == "ValueError: bad"
    assert error_text(CommandFailed("x" * 600 + "end")) == ("x" * 600 + "end")[-500:]
    assert error_text(CommandFailed("caf\udce9")) == "caf?"  # a byte that is not UTF-8, from surrogateescape
