"""The atomic JSON write that the manifests, the sync state, the render progress, the playback state and
the saved Slurm jobs share. Their files are read back by people and by an older running version, so
the bytes are pinned here."""

import json
import os

import pytest

from tracker.files import write_json

CONTENT = {"b": 1, "a": [1.5, None, True, "café"]}


def test_writes_json_as_before(tmp_path):
    path = tmp_path / "state.json"
    write_json(path, CONTENT)
    assert path.read_bytes() == b'{"b": 1, "a": [1.5, null, true, "caf\\u00e9"]}'  # no newline, ASCII, key order
    write_json(path, CONTENT, indent=2)
    assert path.read_bytes() == json.dumps(CONTENT, indent=2).encode()
    assert os.stat(path).st_mode & 0o777 == 0o600


def test_creates_the_folder_and_leaves_no_temp_file(tmp_path):
    path = tmp_path / "a" / "b" / "state.json"
    write_json(path, CONTENT)
    write_json(path, [])
    assert json.loads(path.read_text()) == []
    assert [p.name for p in path.parent.iterdir()] == ["state.json"]


def test_a_failed_write_keeps_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    write_json(path, CONTENT)
    names = []
    real_replace = os.replace

    def failing_replace(src, dst):
        names.append(os.path.basename(src))
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError, match="disk full"):
        write_json(path, [])
    monkeypatch.setattr(os, "replace", real_replace)
    assert names[0].startswith(".state.json.")  # the temp file sits next to it, hidden
    with pytest.raises(TypeError):
        write_json(path, {"not json": object()})
    assert json.loads(path.read_text()) == CONTENT
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]
