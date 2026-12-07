import json

from tracker.render_manifest import (
    MANIFEST_FILE,
    failure_record,
    has_no_video,
    is_current,
    manifest_unreadable,
    next_failure,
    read_failed,
    read_manifest,
    same_failure,
    same_setup,
    write_manifest,
)

ENTRY = {"checkpoint": "model_100.pt", "episodes": 3, "seed": 42, "task": "T", "overrides": [],
         "dropped_overrides": [], "lab_commit": None, "lab_dirty": False, "rendered_at": "2026-11-19T10:00:00",
         "episodes_recorded": 3, "frames": 1200, "diverged": None}


def test_round_trip(tmp_path):
    write_manifest(tmp_path, {"mode_00.mp4": ENTRY})
    assert read_manifest(tmp_path) == {"mode_00.mp4": ENTRY}
    assert [p.name for p in tmp_path.iterdir()] == [MANIFEST_FILE]  # no temp file left behind


def test_write_creates_the_folder_and_replaces(tmp_path):
    folder = tmp_path / "a" / "b"
    write_manifest(folder, {"play.mp4": ENTRY})
    write_manifest(folder, {"mode_00.mp4": ENTRY})
    assert list(read_manifest(folder)) == ["mode_00.mp4"]


def test_unreadable_manifest_is_empty(tmp_path):
    assert read_manifest(tmp_path) == {}  # missing file
    assert read_manifest(tmp_path / "missing") == {}  # missing folder
    for content in (b'{"version": 1, "vid', b"[]", b'{"version": 1, "videos": 3}', b"\xff\xfe", b""):
        (tmp_path / MANIFEST_FILE).write_bytes(content)
        assert read_manifest(tmp_path) == {}


def test_entries_that_are_not_objects_are_dropped(tmp_path):
    (tmp_path / MANIFEST_FILE).write_text('{"version": 1, "videos": {"a.mp4": 3, "b.mp4": {"episodes": 3}}}')
    assert read_manifest(tmp_path) == {"b.mp4": {"episodes": 3}}


def test_is_current():
    match = dict(checkpoint="model_100.pt", episodes=3, seed=42)
    assert is_current(ENTRY, **match)
    assert is_current({**ENTRY, "diverged": {"step": 7, "episode": 0}}, **match)
    assert not is_current(None, **match)
    assert not is_current({}, **match)
    assert not is_current(ENTRY, **{**match, "checkpoint": "model_200.pt"})
    assert not is_current(ENTRY, **{**match, "episodes": 5})
    assert not is_current(ENTRY, **{**match, "seed": 1})
    # videos from before the same-start option were rendered without it
    assert not is_current(ENTRY, **match, same_start=True)
    assert is_current({**ENTRY, "same_start": True}, **match, same_start=True)
    assert not is_current({**ENTRY, "same_start": True}, **match)


FAILED = {"checkpoint": "model_100.pt", "episodes": 3, "seed": 42, "same_start": True, "lab_commit": "abc",
          "task_hook": "modes", "task_hook_sha": "ab", "overrides": ["env.a=1"], "error": "boom",
          "attempts": 1, "failed_at": "2026-11-19T10:00:00"}
SETUP = dict(checkpoint="model_100.pt", episodes=3, seed=42, same_start=True, lab_commit="abc",
             task_hook="modes", task_hook_sha="ab", overrides=("env.a=1",))


def test_failed_round_trip(tmp_path):
    write_manifest(tmp_path, {"mode_00.mp4": ENTRY}, failed=FAILED)
    assert read_failed(tmp_path) == FAILED and read_manifest(tmp_path) == {"mode_00.mp4": ENTRY}
    write_manifest(tmp_path, {"mode_00.mp4": ENTRY})  # a success clears it
    assert read_failed(tmp_path) is None
    assert "failed" not in json.loads((tmp_path / MANIFEST_FILE).read_text())


def test_older_and_broken_failed_records(tmp_path):
    # manifests written before failures were recorded: version 1 without `failed`
    (tmp_path / MANIFEST_FILE).write_text(json.dumps({"version": 1, "videos": {"play.mp4": ENTRY}}))
    assert read_failed(tmp_path) is None and read_manifest(tmp_path) == {"play.mp4": ENTRY}
    (tmp_path / MANIFEST_FILE).write_text(json.dumps({"version": 1, "videos": {}, "failed": "boom"}))
    assert read_failed(tmp_path) is None
    assert read_failed(tmp_path / "missing") is None


def test_failure_record_counts_consecutive_failures_of_the_same_setup():
    first = failure_record(None, **SETUP, error="boom", failed_at="t1")
    assert first == {**FAILED, "failed_at": "t1"}
    second = failure_record(first, **SETUP, error="boom again", failed_at="t2")
    assert (second["attempts"], second["error"], second["failed_at"]) == (2, "boom again", "t2")
    for change in ({"checkpoint": "model_200.pt"}, {"episodes": 5}, {"seed": 7}, {"same_start": False},
                   {"lab_commit": "def"}, {"task_hook": None}, {"task_hook_sha": "cd"},
                   {"overrides": ("env.a=1", "env.b=null")}):
        assert failure_record(second, **{**SETUP, **change}, error="boom", failed_at="t3")["attempts"] == 1
    assert failure_record({**first, "attempts": "two"}, **SETUP, error="boom", failed_at="t3")["attempts"] == 1


def test_same_failure():
    assert same_failure(FAILED, **SETUP)
    assert same_failure({**FAILED, "lab_commit": None}, **{**SETUP, "lab_commit": None})
    assert not same_failure(None, **SETUP)
    for change in ({"checkpoint": "model_200.pt"}, {"episodes": 5}, {"seed": 7}, {"same_start": False},
                   {"lab_commit": "def"}, {"task_hook": None}, {"task_hook_sha": "cd"},
                   {"overrides": ("env.a=1", "env.b=null")}):
        assert not same_failure(FAILED, **{**SETUP, **change})


def test_failure_record_without_hook_keys_counts_as_the_same_hook():
    old = {"checkpoint": "model_1.pt", "episodes": 3, "seed": 42, "same_start": True, "lab_commit": "c",
           "overrides": [], "attempts": 2}
    assert same_failure(old, checkpoint="model_1.pt", episodes=3, seed=42, same_start=True, lab_commit="c",
                        task_hook="modes", task_hook_sha="ab", overrides=())


def test_failure_record_without_overrides_is_another_setup():
    """Records from before the overrides were recorded are tried again: the overrides may have changed."""
    old = {**FAILED, "attempts": 2}
    del old["overrides"]
    assert not same_failure(old, **SETUP)
    assert failure_record(old, **SETUP, error="boom", failed_at="t2")["attempts"] == 1


def test_old_failure_record_without_same_start_does_not_match_same_start():
    old = {"checkpoint": "model_1.pt", "episodes": 3, "seed": 42, "lab_commit": "c", "attempts": 2}
    assert not same_failure(old, checkpoint="model_1.pt", episodes=3, seed=42, same_start=True, lab_commit="c",
                            task_hook=None, task_hook_sha=None, overrides=())


def test_failure_record_counts_on_from_an_old_record():
    old = {"checkpoint": "model_1.pt", "episodes": 3, "seed": 42, "same_start": True, "lab_commit": "c",
           "overrides": [], "error": "boom", "attempts": 2, "failed_at": "t1"}
    record = failure_record(old, checkpoint="model_1.pt", episodes=3, seed=42, same_start=True, lab_commit="c",
                            task_hook="modes", task_hook_sha="ab", overrides=(), error="boom", failed_at="t2")
    assert record["attempts"] == 3 and (record["task_hook"], record["task_hook_sha"]) == ("modes", "ab")


def test_new_failure_record_compares_the_hook():
    rec = failure_record(None, checkpoint="m", episodes=3, seed=1, same_start=False, lab_commit=None,
                         task_hook="h", task_hook_sha="s1", overrides=(), error="e", failed_at="t")
    assert not same_failure(rec, checkpoint="m", episodes=3, seed=1, same_start=False, lab_commit=None,
                            task_hook="h", task_hook_sha="s2", overrides=())


def test_same_setup_compares_the_keys_and_lets_optional_ones_be_absent():
    keys, setup = ("a", "b", "c"), {"a": 1, "b": None, "c": "x", "other": 9}
    assert same_setup({"a": 1, "b": None, "c": "x", "attempts": 3}, setup, keys)
    assert not same_setup(None, setup, keys)
    assert not same_setup({"a": 1, "c": "x"}, {**setup, "b": 2}, keys)  # an absent key is None
    assert same_setup({"a": 1, "c": "x"}, {**setup, "b": 2}, keys, optional=("b",))
    assert not same_setup({"a": 1, "b": 3, "c": "x"}, {**setup, "b": 2}, keys, optional=("b",))


def test_next_failure_counts_on_from_the_same_setup():
    keys, setup = ("a", "b"), {"b": 2, "a": 1, "other": 9}
    first = next_failure(None, setup, keys, error="boom", failed_at="t1")
    assert list(first.items()) == [("a", 1), ("b", 2), ("error", "boom"), ("attempts", 1), ("failed_at", "t1")]
    assert next_failure(first, setup, keys, error="e", failed_at="t2")["attempts"] == 2
    assert next_failure(first, {**setup, "a": 0}, keys, error="e", failed_at="t2")["attempts"] == 1
    for count in (True, "2", None):  # `failed_attempts` reads no count from these
        assert next_failure({**first, "attempts": count}, setup, keys, error="e", failed_at="t2")["attempts"] == 1
    assert next_failure({**first, "attempts": 5}, setup, keys, error="e", failed_at="t2",
                        attempts=lambda failed: 10)["attempts"] == 11


def test_has_no_video():
    assert has_no_video({**ENTRY, "frames": 0, "diverged": {"step": 0, "episode": 0}})
    assert not has_no_video(ENTRY)
    assert not has_no_video({**ENTRY, "frames": 0})  # no frames without a divergence is a failure, never recorded


def test_manifest_unreadable(tmp_path):
    assert not manifest_unreadable(tmp_path)  # missing: nothing rendered yet
    write_manifest(tmp_path, {"play.mp4": ENTRY})
    assert not manifest_unreadable(tmp_path)
    for content in (b'{"version": 1, "vid', b"[]", b'{"version": 1, "videos": 3}', b"\xff\xfe", b""):
        (tmp_path / MANIFEST_FILE).write_bytes(content)
        assert manifest_unreadable(tmp_path)
