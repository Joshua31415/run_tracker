import pytest

from tracker.annotations import AnnotationStore
from tracker.index import IndexStore, RunContents
from tracker.key_changes import ConfigView, KeyChanges
from tracker.models import RunRecord
from tracker.reference import Reference, effective_baseline, ignore_keys, run_reference

A, B, C = "fx/sweep/a", "fx/sweep/b", "fx/sweep/c"


@pytest.fixture
def index(tmp_path):
    store = IndexStore(tmp_path / "index")
    yield store
    store.close()


@pytest.fixture
def annotations(tmp_path):
    return AnnotationStore(tmp_path / "annotations.db", tmp_path / "backups")


def add_run(index, run_id: str, config: dict, started: str | None = None) -> RunRecord:
    source, experiment, dir_name = run_id.split("/")
    record = RunRecord(run_id=run_id, source=source, experiment=experiment, dir_name=dir_name, run_name="",
                       display_name=dir_name, started=started, status="finished", status_as_of=None,
                       last_iteration=None, max_iterations=None, scalar_tags=(), visualization_count=0,
                       job_id=None, error=None)
    index.upsert_run(record, fingerprint=None, contents=RunContents(config=config, reward_terms=[], scalars={}))
    return record


def add_sweep(index) -> dict[str, RunRecord]:
    """A, B, C started in that order; C differs in `x`."""
    return {rid: add_run(index, rid, {"x": x, "seed": 1}, f"2026-11-01T1{i}:00:00")
            for i, (rid, x) in enumerate([(A, 1), (B, 1), (C, 2)])}


def test_reference_is_own_baseline_then_experiment_baseline_then_common(index, annotations):
    runs = add_sweep(index)
    common = run_reference(index, annotations, runs[C], [], view=ConfigView(index, KeyChanges()))
    assert (common.kind, common.baseline, common.runs) == ("common", None, 3)
    assert [r["key"] for r in common.rows] == ["x"]

    annotations.set_experiment_baseline("fx", "sweep", A)
    assert effective_baseline(index, annotations, runs[C]) == A
    ref = run_reference(index, annotations, runs[C], [], view=ConfigView(index, KeyChanges()))
    assert (ref.kind, ref.baseline, ref.runs) == ("run", A, 1)
    assert [r["key"] for r in ref.rows] == ["x"]

    annotations.set_baseline(C, B)
    assert effective_baseline(index, annotations, runs[C]) == B
    assert run_reference(index, annotations, runs[C], [], view=ConfigView(index, KeyChanges())).baseline == B
    # An explicit baseline wins over the stored ones.
    assert run_reference(index, annotations, runs[C], [], view=ConfigView(index, KeyChanges()), baseline=A).baseline == A
    # The experiment baseline is never its own reference.
    assert effective_baseline(index, annotations, runs[A]) is None


def test_given_configs_are_used_instead_of_reading_the_index(index, annotations, monkeypatch):
    runs = add_sweep(index)
    configs = index.get_configs([A, B, C])
    expected = run_reference(index, annotations, runs[C], [], view=ConfigView(index, KeyChanges()))
    monkeypatch.setattr(index, "get_configs", lambda run_ids: pytest.fail("read the configs again"))
    monkeypatch.setattr(index, "list_runs", lambda: pytest.fail("read the runs again"))
    assert run_reference(index, annotations, runs[C], [], view=ConfigView(index, KeyChanges()), configs=configs) == expected
    # The runs compared with are the ones given.
    assert run_reference(index, annotations, runs[C], [], view=ConfigView(index, KeyChanges()), configs={A: configs[A], C: configs[C]}).runs == 2
    assert run_reference(index, annotations, runs[C], [], view=ConfigView(index, KeyChanges()), configs={C: configs[C]}) == Reference(None, None, 0, [])


def test_deleted_baseline_falls_back_to_experiment_baseline(index, annotations):
    runs = add_sweep(index)
    annotations.set_experiment_baseline("fx", "sweep", A)
    annotations.set_baseline(C, "fx/sweep/gone")
    assert effective_baseline(index, annotations, runs[C]) == A
    assert run_reference(index, annotations, runs[C], [], view=ConfigView(index, KeyChanges())).baseline == A


def test_alone_in_experiment_has_no_reference(index, annotations):
    record = add_run(index, A, {"x": 1})
    add_run(index, "fx/other/z", {"x": 2})
    assert run_reference(index, annotations, record, [], view=ConfigView(index, KeyChanges())) == Reference(None, None, 0, [])


def test_ignore_keys_prefers_ui_setting(settings, annotations):
    assert ignore_keys(settings, annotations) == ["env.log_dir", "agent.run_name"]
    annotations.set_setting("diff_ignore_keys", ["seed"])
    assert ignore_keys(settings, annotations) == ["seed"]
