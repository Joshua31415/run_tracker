import pytest

from tracker.index import IndexStore, RunContents
from tracker.key_changes import ConfigView, KeyChanges, Rename, parse_defaults, parse_renames
from tracker.models import RunRecord

SECTION = Rename("algo.mode_classifier.*", "algo.mode_reward_model.*")
LR = Rename("algo.classifier_lr", "algo.mode_reward_model_lr")


def test_exact_and_section_renames():
    changes = KeyChanges((SECTION, LR))
    assert changes.renamed("algo.mode_classifier.hidden_dims") == "algo.mode_reward_model.hidden_dims"
    assert changes.renamed("algo.mode_classifier.a.b") == "algo.mode_reward_model.a.b"
    assert changes.renamed("algo.classifier_lr") == "algo.mode_reward_model_lr"
    assert changes.renamed("algo.mode_classifier") == "algo.mode_classifier"  # the section, not a key under it
    assert changes.renamed("algo.mode_classifier_x.y") == "algo.mode_classifier_x.y"
    assert changes.renamed("algo.other") == "algo.other"


def test_renames_chain_and_stop_at_a_cycle():
    assert KeyChanges((Rename("a", "b"), Rename("b", "c"))).renamed("a") == "c"
    assert KeyChanges((Rename("b", "c"), Rename("a", "b"))).renamed("a") == "c"  # order does not matter
    cycle = KeyChanges((Rename("a", "b"), Rename("b", "a")))
    assert cycle.renamed("a") == "b" and cycle.renamed("b") == "a"


def test_sources_are_every_name_that_becomes_the_key():
    changes = KeyChanges((SECTION, LR, Rename("x.*", "algo.mode_classifier.*")))
    assert changes.sources("algo.mode_reward_model.dims") == {
        "algo.mode_reward_model.dims", "algo.mode_classifier.dims", "x.dims"}
    assert changes.sources("algo.mode_reward_model_lr") == {"algo.mode_reward_model_lr", "algo.classifier_lr"}
    # a name some other rename takes elsewhere first is not a source
    shadowed = KeyChanges((Rename("a", "z"), Rename("a.*", "b.*")))
    assert shadowed.sources("z") == {"z", "a"}


def test_rename_prefers_the_key_that_already_has_the_new_name():
    changes = KeyChanges((LR,))
    assert changes.rename({"algo.classifier_lr": 1, "algo.mode_reward_model_lr": 2}) == {"algo.mode_reward_model_lr": 2}
    assert changes.rename({"algo.mode_reward_model_lr": 2, "algo.classifier_lr": 1}) == {"algo.mode_reward_model_lr": 2}
    assert changes.rename({"algo.classifier_lr": 1, "seed": 3}) == {"algo.mode_reward_model_lr": 1, "seed": 3}


def test_fill_adds_only_missing_keys_that_are_asked_for():
    changes = KeyChanges(defaults={"p": 0.0, "q": "x"})
    assert changes.fill({"p": 0.5}, ["p", "q"]) == {"p": 0.5, "q": "x"}
    assert changes.fill({}, ["p"]) == {"p": 0.0}
    assert changes.fill({}, ["other"]) == {}


def test_parse_renames():
    assert parse_renames([{"old": "a.*", "new": "b.*"}, {"old": "c", "new": "d"}]) == (Rename("a.*", "b.*"), Rename("c", "d"))
    assert parse_renames([]) == ()
    for bad in ["a", [{"old": "a"}], [{"old": "a", "new": "b", "x": 1}], [{"old": "a.*", "new": "b"}],
                [{"old": "a", "new": "a"}], [{"old": "", "new": "b"}], [{"old": " a", "new": "b"}],
                [{"old": ".*", "new": "b.*"}], [{"old": "a*b", "new": "c"}], [{"old": 1, "new": "b"}],
                [{"old": "a", "new": "b"}, {"old": "a", "new": "c"}]]:
        with pytest.raises(ValueError):
            parse_renames(bad)


def test_parse_defaults():
    assert parse_defaults([{"key": "a", "value": [1, "x"]}, {"key": "b", "value": None}]) == {"a": [1, "x"], "b": None}
    for bad in [{}, [{"key": "a"}], [{"key": "a.*", "value": 1}], [{"key": "a", "value": float("nan")}],
                [{"key": "a", "value": [float("inf")]}], [{"key": "a", "value": 1}, {"key": "a", "value": 2}]]:
        with pytest.raises(ValueError):
            parse_defaults(bad)


@pytest.fixture
def index(tmp_path):
    store = IndexStore(tmp_path / "index")
    yield store
    store.close()


def add_run(index, run_id: str, config: dict) -> None:
    source, experiment, dir_name = run_id.split("/")
    record = RunRecord(run_id=run_id, source=source, experiment=experiment, dir_name=dir_name, run_name="",
                       display_name=dir_name, started=None, status="finished", status_as_of=None,
                       last_iteration=None, max_iterations=None, scalar_tags=(), visualization_count=0,
                       job_id=None, error=None)
    index.upsert_run(record, fingerprint=None, contents=RunContents(config=config, reward_terms=[], scalars={}))


OLD, NEW, OTHER_TASK, UNREAD = "e/push/old", "e/push/new", "e/walk/w", "e/push/unread"


@pytest.fixture
def view(index):
    """An old and a new push run (the classifier was renamed, `mask` added) and a run of another task."""
    add_run(index, OLD, {"algo.mode_classifier.dims": [8], "algo.classifier_lr": 1e-3, "seed": 1})
    add_run(index, NEW, {"algo.mode_reward_model.dims": [8], "algo.mode_reward_model_lr": 1e-3,
                         "algo.mode_reward_model.mask": 0.5, "seed": 1})
    add_run(index, OTHER_TASK, {"seed": 1})
    add_run(index, UNREAD, {})
    return ConfigView(index, KeyChanges((SECTION, LR), {"algo.mode_reward_model.mask": 0.0}))


def test_view_renames_and_fills_defaults_only_in_projects_with_the_key(view):
    configs = view.get_many([OLD, NEW, OTHER_TASK, UNREAD])
    assert configs[OLD] == {"algo.mode_reward_model.dims": [8], "algo.mode_reward_model_lr": 1e-3,
                            "algo.mode_reward_model.mask": 0.0, "seed": 1}
    assert configs[NEW]["algo.mode_reward_model.mask"] == 0.5
    assert configs[OTHER_TASK] == {"seed": 1}  # no walk run has the key
    assert configs[UNREAD] == {}  # a config not read gets no defaults
    assert view.get(OLD) == configs[OLD]


def test_view_values_reads_old_names(view):
    keys = ["algo.mode_reward_model_lr", "algo.mode_reward_model.mask", "seed", "nope"]
    values = view.values([OLD, NEW, OTHER_TASK], keys)
    assert values[OLD] == {"algo.mode_reward_model_lr": 1e-3, "algo.mode_reward_model.mask": 0.0, "seed": 1, "nope": None}
    assert values[NEW]["algo.mode_reward_model.mask"] == 0.5
    assert values[OTHER_TASK] == {"algo.mode_reward_model_lr": None, "algo.mode_reward_model.mask": None,
                                  "seed": 1, "nope": None}


def test_view_all_keys_are_current_names(view):
    assert view.all_keys() == ["algo.mode_reward_model.dims", "algo.mode_reward_model.mask",
                               "algo.mode_reward_model_lr", "seed"]


def test_view_without_changes_is_the_index(index, view):
    plain = ConfigView(index, KeyChanges())
    assert plain.get(OLD) == index.get_config(OLD)
    assert plain.values([OLD], ["seed", "x"]) == {OLD: {"seed": 1, "x": None}}
    assert plain.all_keys() == index.all_config_keys()


# --- the lab's record ---

import subprocess  # noqa: E402
from dataclasses import replace  # noqa: E402

from tracker.annotations import AnnotationStore  # noqa: E402
from tracker.key_changes import LabKeyChanges, key_changes, lab_key_changes, read_lab_key_changes  # noqa: E402

RECORD = "lab/config_keys/changes.yaml"


def git(cwd, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


def write(path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture
def lab(tmp_path):
    """A lab repository with a committed record, and a worktree whose record adds an uncommitted rename."""
    repo = tmp_path / "repo"
    write(repo / RECORD, "renames:\n  - {old: a.cls.*, new: a.rm.*}\nadded:\n  - {key: a.rm.mask, value: 0.0}\nremoved: [x]\n")
    git(repo.parent, "init", "-q", str(repo))
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "record")
    git(repo, "worktree", "add", "-q", "-b", "feature", str(tmp_path / "wt"))
    write(tmp_path / "wt" / RECORD, "renames:\n  - {old: a.cls.*, new: a.rm.*}\n  - {old: a.lr, new: a.rm_lr}\n"
                                    "added:\n  - {key: a.rm.mask, value: 0.0}\n  - {key: a.rm.gain, value: 1}\n")
    return repo


def test_lab_record_is_read_from_every_worktree(lab, tmp_path):
    record = read_lab_key_changes(lab / RECORD)
    assert record.renames == (Rename("a.cls.*", "a.rm.*"), Rename("a.lr", "a.rm_lr"))
    assert record.defaults == {"a.rm.mask": 0.0, "a.rm.gain": 1}
    assert record.files == (str(lab / RECORD), str(tmp_path / "wt" / RECORD))
    assert record.problems == ()


def test_lab_record_conflicts_and_bad_files_are_problems(lab, tmp_path):
    other = tmp_path / "wt" / RECORD
    other.write_text("renames:\n  - {old: a.cls.*, new: a.other.*}\nadded:\n  - {key: a.rm.mask, value: 2}\n")
    record = read_lab_key_changes(lab / RECORD)
    assert record.renames == (Rename("a.cls.*", "a.rm.*"),) and record.defaults == {"a.rm.mask": 0.0}
    assert [p.split(": ", 1)[1] for p in record.problems] == [
        f"a.cls.* → a.other.* left out, {lab / RECORD} renames it to a.rm.*",
        f"added a.rm.mask = 2 left out, {lab / RECORD} gives 0.0"]
    other.write_text("renames:\n  - {old: a.*, new: b}\n")
    record = read_lab_key_changes(lab / RECORD)
    assert record.files == (str(lab / RECORD),) and "both keys must end in .*" in record.problems[0]


def test_lab_record_outside_git_and_missing(tmp_path):
    write(tmp_path / "changes.yaml", "renames:\n  - {old: a, new: b}\n")
    assert read_lab_key_changes(tmp_path / "changes.yaml").renames == (Rename("a", "b"),)
    missing = read_lab_key_changes(tmp_path / "nope.yaml")
    assert missing.renames == () and missing.problems == (f"{tmp_path / 'nope.yaml'}: no such file",)


def test_ui_settings_win_over_the_lab(tmp_path):
    annotations = AnnotationStore(tmp_path / "annotations.db", tmp_path / "backups")
    lab = LabKeyChanges((Rename("a", "b"), Rename("c", "d")), {"k": 1, "m": 2})
    annotations.set_setting("config_key_renames", [{"old": "a", "new": "z"}])
    annotations.set_setting("config_key_defaults", [{"key": "k", "value": 5}])
    changes = key_changes(annotations, lab)
    assert changes.renamed("a") == "z" and changes.renamed("c") == "d"
    assert changes.defaults == {"k": 5, "m": 2}


def test_lab_record_is_cached(settings, tmp_path, monkeypatch):
    write(tmp_path / "rec.yaml", "renames:\n  - {old: a, new: b}\n")
    s = replace(settings, lab_key_changes=tmp_path / "rec.yaml")
    assert lab_key_changes(s).renames == (Rename("a", "b"),)
    (tmp_path / "rec.yaml").write_text("renames: []\n")
    assert lab_key_changes(s).renames == (Rename("a", "b"),)  # within LAB_CACHE_SECONDS
    monkeypatch.setattr("tracker.key_changes.LAB_CACHE_SECONDS", 0.0)
    assert lab_key_changes(s).renames == ()
    assert lab_key_changes(replace(settings, lab_key_changes=None)) == LabKeyChanges()


# --- replaying a run in today's lab code ---

from tracker.key_changes import added_keys, override_key, renamed_overrides  # noqa: E402

LAB = LabKeyChanges(renames=(Rename("agent.algorithm.mode_classifier.*", "agent.algorithm.mode_reward_model.*"),
                             Rename("env.a", "env.b")),
                    defaults={"env.commands.mode.mirrored": False, "env.actions.t.mirror": None,
                              "agent.algorithm.mode_reward_model.normalize": True,
                              "env.events.new_term.func": None})


def test_override_key():
    assert [override_key(o) for o in ("env.a.b=1", "+env.a.b=1", "++env.a=x=y", "~env.a.b")] == [
        "env.a.b", "env.a.b", "env.a", "env.a.b"]


def test_renamed_overrides_give_old_keys_their_new_names():
    assert renamed_overrides(LAB, ["agent.algorithm.mode_classifier.lr=1e-3", "+env.a=x=1", "~env.a", "env.c=2",
                                   "--flag"]) == (
        "agent.algorithm.mode_reward_model.lr=1e-3", "+env.b=x=1", "~env.b", "env.c=2", "--flag")
    assert renamed_overrides(LabKeyChanges(), ["env.a=1"]) == ("env.a=1",)


def test_added_keys_only_where_the_run_has_the_part_and_lacks_the_key():
    config = KeyChanges(renames=LAB.renames).rename({
        "env.commands.mode.num_modes": 8, "env.actions.t.scale": 1.0, "env.actions.t.mirror": "mode",
        "agent.algorithm.mode_classifier.lr": 1e-3})
    assert added_keys(LAB, config, ["env.commands.mode.mirrored=true"]) == {
        "agent.algorithm.mode_reward_model.normalize": True}  # the run has t.mirror, the override sets mirrored
    assert added_keys(LAB, config, []) == {"env.commands.mode.mirrored": False,
                                            "agent.algorithm.mode_reward_model.normalize": True}
    # a task without that part (no `env.commands.mode`, no `env.events.new_term`) gets none of them
    assert added_keys(LAB, {"env.commands.other.x": 1, "env.events.reset.func": "f"}, []) == {}
