import math

from tracker.diff import MISSING, common_values, diff_against_baseline, diff_against_common, diff_many


def test_baseline_diff_only_differing_keys():
    base = {"agent.algorithm.warmup_iterations": 500, "agent.run_name": "a", "env.x": [1, 2], "only_base": 1}
    run = {"agent.algorithm.warmup_iterations": 0, "agent.run_name": "b", "env.x": [1, 2], "only_run": 2}
    assert diff_against_baseline(run, base, ["agent.run_name"]) == [
        {"key": "agent.algorithm.warmup_iterations", "baseline": 500, "value": 0},
        {"key": "only_base", "baseline": 1, "value": MISSING},
        {"key": "only_run", "baseline": MISSING, "value": 2}]


def test_int_and_float_with_equal_value_are_equal():
    assert diff_against_baseline({"a": 1}, {"a": 1.0}, []) == []
    assert diff_against_baseline({"a": 1}, {"a": 1.5}, []) == [{"key": "a", "baseline": 1.5, "value": 1}]


def test_prefix_ignore():
    base = {"env.scene.a.b": 1, "env.scene.c": 1, "env.scenery": 1, "env.other": 1}
    run = {"env.scene.a.b": 2, "env.scene.d": 2, "env.scenery": 2, "env.other": 2}
    assert diff_against_baseline(run, base, ["env.scene.*", "env.other"]) == [
        {"key": "env.scenery", "baseline": 1, "value": 2}]


def test_exact_ignore_does_not_match_as_prefix():
    assert diff_against_baseline({"a": 1, "a.b": 1}, {"a": 2, "a.b": 2}, ["a"]) == [
        {"key": "a.b", "baseline": 2, "value": 1}]


def test_nan_equals_nan():
    assert diff_against_baseline({"a": math.nan}, {"a": float("nan")}, []) == []
    assert diff_against_baseline({"a": [1, math.nan]}, {"a": [1, math.nan]}, []) == []
    d = diff_against_baseline({"a": math.nan}, {"a": 0.0}, [])
    assert len(d) == 1 and math.isnan(d[0]["value"]) and d[0]["baseline"] == 0.0


def test_bool_never_equals_number():
    assert diff_against_baseline({"a": True, "b": False}, {"a": 1, "b": 0.0}, []) == [
        {"key": "a", "baseline": 1, "value": True},
        {"key": "b", "baseline": 0.0, "value": False}]
    assert diff_against_baseline({"a": [True]}, {"a": [1]}, []) == [{"key": "a", "baseline": [1], "value": [True]}]
    assert diff_against_baseline({"a": True, "b": False}, {"a": True, "b": False}, []) == []


def test_none_differs_from_missing():
    assert diff_against_baseline({"a": None}, {}, []) == [{"key": "a", "baseline": MISSING, "value": None}]
    assert diff_against_baseline({}, {"a": None}, []) == [{"key": "a", "baseline": None, "value": MISSING}]
    assert diff_against_baseline({"a": None}, {"a": None}, []) == []
    assert diff_against_baseline({"a": None}, {"a": 0}, []) == [{"key": "a", "baseline": 0, "value": None}]


def test_lists_compare_element_wise():
    assert diff_against_baseline({"a": [1, 2.0]}, {"a": [1.0, 2]}, []) == []
    assert diff_against_baseline({"a": [[1], "x"]}, {"a": [[1.0], "x"]}, []) == []
    assert diff_against_baseline({"a": [1, 2]}, {"a": [1, 2, 3]}, []) == [
        {"key": "a", "baseline": [1, 2, 3], "value": [1, 2]}]
    assert diff_against_baseline({"a": [2, 1]}, {"a": [1, 2]}, []) == [{"key": "a", "baseline": [1, 2], "value": [2, 1]}]


def test_dict_values_compare_key_wise():
    assert diff_against_baseline({"a": {}}, {"a": {}}, []) == []
    assert diff_against_baseline({"a": {"x": 1, "y": [2]}}, {"a": {"y": [2.0], "x": 1.0}}, []) == []
    assert diff_against_baseline({"a": {"x": 1}}, {"a": {}}, []) == [{"key": "a", "baseline": {}, "value": {"x": 1}}]


def test_different_types_differ():
    assert diff_against_baseline({"a": "1", "b": [1], "c": {}}, {"a": 1, "b": 1, "c": []}, []) == [
        {"key": "a", "baseline": 1, "value": "1"},
        {"key": "b", "baseline": 1, "value": [1]},
        {"key": "c", "baseline": [], "value": {}}]


def test_diff_many():
    assert diff_many({"r1": {"a": 1, "b": 2}, "r2": {"a": 1, "b": 3}, "r3": {"a": 1}}, []) == [
        {"key": "b", "values": {"r1": 2, "r2": 3, "r3": MISSING}}]


def test_diff_many_with_one_run_is_empty():
    assert diff_many({"r1": {"a": 1, "b": [1, 2]}}, []) == []
    assert diff_many({}, []) == []


def test_diff_many_sorted_and_ignores():
    configs = {
        "r1": {"z": 1, "a": True, "env.scene.x": 1, "seed": 1, "same": [1, 2.0]},
        "r2": {"z": 2, "a": 1, "env.scene.x": 2, "seed": 2, "same": [1.0, 2]},
    }
    assert diff_many(configs, ["env.scene.*", "seed"]) == [
        {"key": "a", "values": {"r1": True, "r2": 1}},
        {"key": "z", "values": {"r1": 1, "r2": 2}}]


def test_diff_many_nan_none_and_missing():
    configs = {"r1": {"n": math.nan, "v": None}, "r2": {"n": math.nan, "v": None}, "r3": {"n": math.nan}}
    assert diff_many(configs, []) == [{"key": "v", "values": {"r1": None, "r2": None, "r3": MISSING}}]


def test_common_values_majority():
    assert common_values([{"a": 1}, {"a": 1}, {"a": 2}], []) == {"a": 1}


def test_common_values_tie_takes_first():
    assert common_values([{"a": 1}, {"a": 2}], []) == {"a": 1}
    assert common_values([{"a": 2}, {"a": 1}], []) == {"a": 2}
    # the value seen first wins, also when its runs come later
    assert common_values([{"a": 2}, {"a": 1}, {"a": 1}, {"a": 2}], []) == {"a": 2}


def test_common_values_absent_key():
    configs = [{"a": 1, "only": "x"}, {"a": 1}, {"a": 1}]
    assert common_values(configs, []) == {"a": 1, "only": MISSING}
    assert diff_against_common(configs[0], configs, []) == [{"key": "only", "baseline": MISSING, "value": "x"}]
    assert diff_against_common(configs[1], configs, []) == []


def test_common_values_uses_diff_equality():
    assert common_values([{"a": 2}, {"a": 1}, {"a": 1.0}], []) == {"a": 1}
    assert common_values([{"a": 2}, {"a": True}, {"a": 1}], []) == {"a": 2}
    assert common_values([{"a": [1, 2.0]}, {"a": [1.0, 2]}, {"a": [2, 1]}], []) == {"a": [1, 2.0]}
    nan = common_values([{"a": 0.0}, {"a": math.nan}, {"a": math.nan}], [])["a"]
    assert math.isnan(nan)


def test_common_values_ignore_and_empty():
    assert common_values([{"a": 1, "seed": 1, "env.scene.x": 1}], ["seed", "env.scene.*"]) == {"a": 1}
    assert common_values([], []) == {}


def test_diff_against_common_ignores_keys():
    configs = [{"a": 1, "seed": 1}, {"a": 1, "seed": 2}, {"a": 2, "seed": 3}]
    assert diff_against_common(configs[2], configs, ["seed"]) == [{"key": "a", "baseline": 1, "value": 2}]


# --- fold_subtrees, same_file, readable ---

from tracker.diff import fold_subtrees, readable, same_file, section_usage  # noqa: E402

# Observation terms swapped: the reference switches `joints` off with None and has `keys`; the run
# has `joints` and not `keys`. `gravity` is in both.
REFERENCE = {"obs.keys.scale": 1.0, "obs.keys.clip": None, "obs.joints": None, "obs.gravity.scale": 1.0, "lr": 1}
RUN = {"obs.joints.scale": 1.0, "obs.joints.func": "joint_pos", "obs.gravity.scale": 1.0, "lr": 2}


def test_a_term_one_side_has_folds_into_one_entry_per_parent():
    keys = [r["key"] for r in diff_against_baseline(RUN, REFERENCE, [])]
    subtree, folds = fold_subtrees(keys, [REFERENCE, RUN], [])
    assert subtree == {"obs.keys.scale": "obs.keys", "obs.keys.clip": "obs.keys",
                       "obs.joints": "obs.joints", "obs.joints.scale": "obs.joints", "obs.joints.func": "obs.joints"}
    assert folds == [{"parent": "obs", "on": [["keys"], ["joints"]]}]


def test_a_key_the_runs_with_the_term_disagree_on_stays_a_row():
    a = {"obs.joints.scale": 1.0, "obs.joints.func": "f"}
    b = {"obs.joints.scale": 2.0, "obs.joints.func": "f"}
    c = {"obs.joints": None}
    subtree, folds = fold_subtrees(["obs.joints", "obs.joints.func", "obs.joints.scale"], [a, b, c], [])
    assert subtree == {"obs.joints": "obs.joints", "obs.joints.func": "obs.joints"}
    assert folds == [{"parent": "obs", "on": [["joints"], ["joints"], []]}]


def test_a_section_both_sides_have_is_not_folded():
    # A key the code added later is missing in old runs, but its section is there in both.
    old = {"agent.oc.ratio": None}
    new = {"agent.oc.ratio": 0.9, "agent.oc.decay": 0.9}
    assert fold_subtrees(["agent.oc.decay", "agent.oc.ratio"], [old, new], []) == ({}, [])


def test_a_value_that_is_not_none_where_the_other_has_a_section_is_not_folded():
    assert fold_subtrees(["n", "n.std"], [{"n": "gauss"}, {"n.std": 0.1}], []) == ({}, [])


def test_ignored_keys_do_not_make_a_side_have_the_term():
    ref = {"obs.joints.log": "x", "obs.gravity": 1}
    run = {"obs.joints.log": "y", "obs.joints.scale": 1.0, "obs.gravity": 1}
    assert fold_subtrees(["obs.joints.scale"], [ref, run], ["obs.joints.log"])[0] == {"obs.joints.scale": "obs.joints"}


def test_same_file_in_two_places():
    cluster = "/cluster/work/shared/dataset/models/motion_v1_1/last.pt"
    local = "/home/me/.local/share/data/models/motion_v1_1/last.pt"
    assert same_file([cluster, local])
    assert same_file([cluster, "~/data/models/motion_v1_1/last.pt"])
    # Another checkpoint, a short path, the same path, not a path, a missing value: not the same file.
    assert not same_file([cluster, "/cluster/work/shared/dataset/models/motion_v1_2/last.pt"])
    assert not same_file(["/a/last.pt", "/b/last.pt"])
    assert not same_file([cluster, cluster])
    assert not same_file(["models/motion_v1_1/last.pt", "x/models/motion_v1_1/last.pt"])
    assert not same_file([cluster, MISSING])
    assert not same_file([[1], [2]])


def test_readable_marks_rows():
    ref = {**REFERENCE, "ckpt": "/c/a/models/v1/last.pt"}
    run = {**RUN, "ckpt": "/h/models/v1/last.pt"}
    rows, folds, sections = readable(diff_against_baseline(run, ref, []), [ref, run], [], lambda r: [r["baseline"], r["value"]])
    shown = {r["key"]: (r.get("subtree"), r.get("moved", False)) for r in rows}
    assert shown["ckpt"] == (None, True)
    assert shown["lr"] == (None, False)
    assert shown["obs.keys.scale"] == ("obs.keys", False)
    assert folds == [{"parent": "obs", "on": [["keys"], ["joints"]]}]
    assert sections == []


def test_a_section_with_only_none_or_missing_keys_is_not_used():
    old = {"agent.oc.ratio": None, "agent.lr": 1}
    new = {"agent.oc.ratio": 0.9, "agent.oc.decay": 0.9, "agent.lr": 1}
    keys = ["agent.oc.decay", "agent.oc.ratio"]
    assert section_usage(keys, [old, new], []) == [{"key": "agent.oc", "used": [False, True]}]
    # Both use it: no section; a key at the top has no section.
    assert section_usage(keys, [{**old, "agent.oc.ratio": 0.5}, new], []) == []
    assert section_usage(["lr"], [{"lr": None}, {"lr": 1}], []) == []
    # The shortest such prefix only; ignored keys do not count as using it.
    assert section_usage(["a.b.c"], [{"a.b.c": None, "a.log": "x"}, {"a.b.c": 1}], ["a.log"]) == [
        {"key": "a", "used": [False, True]}]


def test_readable_gives_sections_only_for_rows_left_as_they_are():
    ref = {"obs.keys.scale": 1.0, "agent.oc.ratio": None, "agent.lr": 1}
    run = {"obs.joints.scale": 1.0, "agent.oc.ratio": 0.9, "agent.oc.decay": 0.9, "agent.lr": 1}
    _, folds, sections = readable(diff_against_baseline(run, ref, []), [ref, run], [], lambda r: [r["baseline"], r["value"]])
    assert folds == [{"parent": "obs", "on": [["keys"], ["joints"]]}]
    assert sections == [{"key": "agent.oc", "used": [False, True]}]
