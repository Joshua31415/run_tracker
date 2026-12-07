"""The layout of a run's visualizations (`tracker.visualizations`): one folder per rendered checkpoint, the
user's own files next to them, and the one-time move of videos rendered into the run's folder itself."""

import os
from dataclasses import replace

import pytest
from render_helpers import local_scene, make_run

from tracker.render_manifest import (
    MANIFEST_FILE,
    read_failed,
    read_manifest,
    write_manifest,
)
from tracker.visualizations import (
    IMAGE,
    VIDEO,
    Visualization,
    folder_iteration,
    iteration_dir_name,
    kind_of,
    list_visualizations,
    move_flat_videos,
    visualization_count,
    visualization_dir,
    visualization_groups,
)

RUN = "2026-01-01_00-00-00_a"
RID = f"loc/exp/{RUN}"
MODES = ("mode_00.mp4", "mode_01.mp4")
FELL_OVER = {"only_in_playback": ["fell_over"], "only_in_run": []}


def entry(checkpoint: str, **more) -> dict:
    return {"checkpoint": checkpoint, "episodes": 3, "seed": 42, "same_start": True, "frames": 30,
            "diverged": None, **more}


def put(folder, *names) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_bytes(f"video {name}".encode())


def rendered(settings, iteration: int, checkpoint: str, names=MODES, **more) -> None:
    folder = visualization_dir(settings, RID) / iteration_dir_name(iteration)
    put(folder, *names)
    write_manifest(folder, {name: entry(checkpoint, **more) for name in names})


def files(folder) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def names(group) -> list[str]:
    return [visualization.name for visualization in group.visualizations]


def test_iteration_folder_name():
    assert iteration_dir_name(2500) == "iter_002500"
    assert iteration_dir_name(9999) == "iter_009999"
    assert iteration_dir_name(1234567) == "iter_1234567"
    assert folder_iteration("iter_002500") == 2500 and folder_iteration("iter_1234567") == 1234567
    for name in ["iter_2500", "iter_0002500", "iter_abc", "iter_", "model_002500", "iter_002500.mp4",
                 "ITER_002500", "iter_-00001"]:
        assert folder_iteration(name) is None, name


def test_groups_of_a_run(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, checkpoints=("model_2500.pt", "model_9999.pt"))
    rendered(settings, 2500, "model_2500.pt")
    folder = visualization_dir(settings, RID) / "iter_009999"
    put(folder, *MODES)
    write_manifest(folder, {"mode_00.mp4": entry("model_9999.pt"),
                            "mode_01.mp4": entry("model_9999.pt", termination_differences=FELL_OVER)})
    put(visualization_dir(settings, RID), "mine.mp4")
    (visualization_dir(settings, RID) / "notes.txt").write_text("not a video")
    write_manifest(visualization_dir(settings, RID) / "iter_005000", {},
                   failed={"checkpoint": "model_5000.pt"})  # no video
    put(visualization_dir(settings, RID) / "iter_007500")  # empty
    put(visualization_dir(settings, RID) / "other", "x.mp4")  # not a group folder

    groups = visualization_groups(settings, RID)
    assert [(g.iteration, g.checkpoint, g.latest, names(g)) for g in groups] == [
        (9999, "model_9999.pt", True, list(MODES)),
        (2500, "model_2500.pt", False, list(MODES)),
        (None, None, False, ["mine.mp4"]),
    ]
    assert [g.dir for g in groups] == [visualization_dir(settings, RID) / "iter_009999",
                                       visualization_dir(settings, RID) / "iter_002500",
                                       visualization_dir(settings, RID)]
    assert groups[0].note == ("The lab's current code differs from this run's training: "
                              "terminations only in playback: fell_over.")
    assert groups[1].note is None and groups[2].note is None
    assert visualization_count(groups) == 2


def test_latest_without_videos_of_the_newest_checkpoint(tmp_path):
    # `latest` marks only the group of the run's newest checkpoint; while that one has no videos,
    # no group has it. The video count is that of the first group.
    settings, root = local_scene(tmp_path)
    run_dir = make_run(root, "exp", RUN, checkpoints=("model_2500.pt", "model_9999.pt", "model_12000.pt"))
    rendered(settings, 2500, "model_2500.pt", names=("play.mp4",))
    rendered(settings, 9999, "model_9999.pt")
    assert [(g.iteration, g.latest) for g in visualization_groups(settings, RID)] == [(9999, False), (2500, False)]
    assert visualization_count(visualization_groups(settings, RID)) == 2
    put(visualization_dir(settings, RID), "mine.mp4")
    assert visualization_count(visualization_groups(settings, RID)) == 2  # not the user's own files
    for checkpoint in run_dir.glob("model_*.pt"):
        checkpoint.unlink()  # no checkpoint at all
    assert [(g.iteration, g.latest) for g in visualization_groups(settings, RID)] == [
        (9999, False), (2500, False), (None, False)]


def test_groups_of_a_run_without_rendered_videos(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN)
    assert visualization_groups(settings, RID) == [] and visualization_count([]) == 0
    put(visualization_dir(settings, RID), "b.webm", "a.mp4", "c.txt")
    (visualization_dir(settings, RID) / "d.mp4").mkdir()  # a folder is not a video
    groups = visualization_groups(settings, RID)
    assert [(g.iteration, g.latest, names(g)) for g in groups] == [(None, False, ["a.mp4", "b.webm"])]
    assert visualization_count(groups) == 2


def test_a_file_is_a_video_or_an_image_by_its_suffix():
    assert [kind_of(name) for name in ("a.mp4", "b.WEBM", "top_p_0.9.mp4")] == [VIDEO] * 3
    assert [kind_of(name) for name in ("map.png", "b.JPG", "c.jpeg", "d.webp", "v1.2.png")] == [IMAGE] * 4 + [IMAGE]
    for name in ("notes.txt", "render.json", "top_p_0.9", "png", "a.svg", "a.gif", ".map.png.part"):
        assert kind_of(name) is None, name


def test_images_are_listed_with_the_videos(tmp_path):
    """A checkpoint's group, and the user's own files, hold videos and images alike, sorted by name;
    the count is of both."""
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, checkpoints=("model_9999.pt",))
    rendered(settings, 9999, "model_9999.pt", names=("neighbours_00.mp4", "map_pca.png"))
    put(visualization_dir(settings, RID), "sketch.jpg", "mine.mp4", "notes.txt")
    latest, own = visualization_groups(settings, RID)
    assert latest.visualizations == [Visualization("map_pca.png", IMAGE), Visualization("neighbours_00.mp4", VIDEO)]
    assert own.visualizations == [Visualization("mine.mp4", VIDEO), Visualization("sketch.jpg", IMAGE)]
    assert visualization_count([latest, own]) == 2
    assert list_visualizations(settings, RID, 9999) == ["map_pca.png", "neighbours_00.mp4"]
    assert list_visualizations(settings, RID) == ["mine.mp4", "sketch.jpg"]


def test_a_checkpoint_with_only_an_image_is_a_group(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, checkpoints=("model_9999.pt",))
    rendered(settings, 9999, "model_9999.pt", names=("map_pca.png",))
    [group] = visualization_groups(settings, RID)
    assert (group.iteration, group.latest, names(group)) == (9999, True, ["map_pca.png"])


def test_groups_of_a_run_whose_source_is_gone(tmp_path):
    settings, _ = local_scene(tmp_path)
    put(visualization_dir(settings, "gone/exp/run") / "iter_000100", "play.mp4")
    [group] = visualization_groups(settings, "gone/exp/run")
    assert (group.iteration, group.checkpoint, group.latest) == (100, None, False)  # no checkpoint known


def test_move_flat_videos(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, checkpoints=("model_9999.pt",))
    folder = visualization_dir(settings, RID)
    put(folder, *MODES, "mine.mp4")
    entries = {name: entry("model_9999.pt") for name in MODES}
    write_manifest(folder, entries)
    deleted = visualization_dir(settings, "loc/exp/2026-01-02_00-00-00_deleted")  # no run folder any more
    put(deleted, "play.mp4")
    write_manifest(deleted, {"play.mp4": entry("model_100.pt")})

    assert move_flat_videos(settings).moved == 3
    target = folder / "iter_009999"
    assert files(target) == [*MODES, MANIFEST_FILE]
    assert read_manifest(target) == entries
    assert (target / "mode_00.mp4").read_bytes() == b"video mode_00.mp4"
    assert files(folder) == ["iter_009999", "mine.mp4"]
    assert (folder / "mine.mp4").read_bytes() == b"video mine.mp4"
    assert files(deleted) == ["iter_000100"] and files(deleted / "iter_000100") == ["play.mp4", MANIFEST_FILE]
    assert move_flat_videos(settings).moved == 0
    assert files(folder) == ["iter_009999", "mine.mp4"]


@pytest.mark.parametrize("state", ["manifest written", "first file moved", "manifest written, first file moved"])
def test_move_survives_an_interruption(tmp_path, state):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, checkpoints=("model_9999.pt",))
    folder = visualization_dir(settings, RID)
    put(folder, *MODES)
    entries = {name: entry("model_9999.pt") for name in MODES}
    write_manifest(folder, entries)
    target = folder / "iter_009999"
    target.mkdir()
    if "manifest written" in state:
        write_manifest(target, entries)
    if "first file moved" in state:
        os.replace(folder / "mode_00.mp4", target / "mode_00.mp4")

    assert move_flat_videos(settings).moved == (1 if "first file moved" in state else 2)
    assert files(folder) == ["iter_009999"]  # each file exists once
    assert files(target) == [*MODES, MANIFEST_FILE]
    assert read_manifest(target) == entries


def test_move_leaves_unreadable_manifests_alone(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, checkpoints=("model_9999.pt",))
    folder = visualization_dir(settings, RID)
    put(folder, *MODES)
    (folder / MANIFEST_FILE).write_text('{"version": 1, "vid')
    assert move_flat_videos(settings).moved == 0
    assert files(folder) == [*MODES, MANIFEST_FILE]
    assert (folder / MANIFEST_FILE).read_text() == '{"version": 1, "vid'

    # The same for an iteration folder whose manifest cannot be read: it is not extended.
    write_manifest(folder, {name: entry("model_9999.pt") for name in MODES})
    put(folder / "iter_009999")
    (folder / "iter_009999" / MANIFEST_FILE).write_text("[]")
    assert move_flat_videos(settings).moved == 0
    assert files(folder) == ["iter_009999", *MODES, MANIFEST_FILE]
    assert files(folder / "iter_009999") == [MANIFEST_FILE]


def test_move_handles_entries_from_several_checkpoints(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, checkpoints=("model_9999.pt",))
    folder = visualization_dir(settings, RID)
    put(folder, *MODES, "play.mp4")
    no_frame = entry("model_9999.pt", frames=0, diverged={"step": 0, "episode": 0})  # has no file
    failed = {"checkpoint": "model_9999.pt", "episodes": 3, "seed": 42, "same_start": True, "lab_commit": None,
              "error": "boom", "attempts": 1, "failed_at": "2026-11-19T10:00:00"}
    write_manifest(folder, {"mode_00.mp4": entry("model_9200.pt"), "mode_01.mp4": entry("model_9999.pt"),
                            "mode_02.mp4": no_frame, "play.mp4": entry("weights.bin")}, failed=failed)

    assert move_flat_videos(settings).moved == 2
    assert files(folder / "iter_009200") == ["mode_00.mp4", MANIFEST_FILE]
    assert read_manifest(folder / "iter_009200") == {"mode_00.mp4": entry("model_9200.pt")}
    assert files(folder / "iter_009999") == ["mode_01.mp4", MANIFEST_FILE]
    assert read_manifest(folder / "iter_009999") == {"mode_01.mp4": entry("model_9999.pt"), "mode_02.mp4": no_frame}
    assert read_failed(folder / "iter_009999") == failed and read_failed(folder / "iter_009200") is None
    # A checkpoint name without an iteration: the file stays, and is one of the run's own files.
    assert files(folder) == ["iter_009200", "iter_009999", "play.mp4", MANIFEST_FILE]
    assert read_manifest(folder) == {"play.mp4": entry("weights.bin")} and read_failed(folder) is None
    assert names(visualization_groups(settings, RID)[-1]) == ["play.mp4"]
    assert move_flat_videos(settings).moved == 0


def test_move_never_overwrites_a_file(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, checkpoints=("model_9999.pt",))
    folder = visualization_dir(settings, RID)
    put(folder, *MODES)
    write_manifest(folder, {name: entry("model_9999.pt") for name in MODES})
    put(folder / "iter_009999")
    (folder / "iter_009999" / "mode_00.mp4").write_bytes(b"put there by hand")
    assert move_flat_videos(settings).moved == 1
    assert (folder / "iter_009999" / "mode_00.mp4").read_bytes() == b"put there by hand"
    assert (folder / "mode_00.mp4").read_bytes() == b"video mode_00.mp4"  # stays, still listed
    assert read_manifest(folder) == {"mode_00.mp4": entry("model_9999.pt")}
    assert read_manifest(folder / "iter_009999") == {"mode_01.mp4": entry("model_9999.pt")}


def test_move_keeps_a_newer_record_of_the_iteration_folder(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, checkpoints=("model_9999.pt",))
    folder = visualization_dir(settings, RID)
    put(folder, "mode_00.mp4")
    write_manifest(folder, {"mode_00.mp4": entry("model_9999.pt", seed=1)})
    target = folder / "iter_009999"
    put(target, "mode_00.mp4")
    write_manifest(target, {"mode_00.mp4": entry("model_9999.pt", seed=2)})
    assert move_flat_videos(settings).moved == 0
    assert read_manifest(target) == {"mode_00.mp4": entry("model_9999.pt", seed=2)}
    assert read_manifest(folder) == {"mode_00.mp4": entry("model_9999.pt", seed=1)}
    assert (folder / "mode_00.mp4").is_file() and (target / "mode_00.mp4").is_file()


def test_move_needs_the_data_disk(tmp_path):
    settings, root = local_scene(tmp_path)
    folder = visualization_dir(settings, RID)
    put(folder, *MODES)
    write_manifest(folder, {name: entry("model_9999.pt") for name in MODES})
    assert move_flat_videos(replace(settings, require_mount=tmp_path / "not_mounted")).moved == 0
    assert files(folder) == [*MODES, MANIFEST_FILE]


def test_move_takes_only_file_names(tmp_path):
    settings, root = local_scene(tmp_path)
    folder = visualization_dir(settings, RID)
    put(folder.parent, "outside.mp4")
    put(folder, "mode_00.mp4")
    write_manifest(folder, {"../outside.mp4": entry("model_9999.pt"), "mode_00.mp4": entry("model_9999.pt")})
    assert move_flat_videos(settings).moved == 1
    assert (folder.parent / "outside.mp4").is_file() and files(folder / "iter_009999") == ["mode_00.mp4", MANIFEST_FILE]
    assert read_manifest(folder) == {"../outside.mp4": entry("model_9999.pt")}


def test_move_takes_only_video_files(tmp_path):
    settings, root = local_scene(tmp_path)
    folder = visualization_dir(settings, RID)
    put(folder, "mode_00.mp4")
    put(folder / "clips", "a.mp4")  # sub-folders, one of them with a video suffix
    put(folder / "old.mp4", "b.mp4")
    target = folder / "iter_009999"
    put(target, "mode_01.mp4")
    write_manifest(target, {"mode_01.mp4": entry("model_9999.pt")})
    listed = {name: entry("model_9999.pt") for name in ("render.json", "clips", "old.mp4", "mode_00.mp4")}
    write_manifest(folder, listed)

    assert move_flat_videos(settings).moved == 1
    assert read_manifest(target) == {"mode_00.mp4": entry("model_9999.pt"), "mode_01.mp4": entry("model_9999.pt")}
    assert files(target) == ["mode_00.mp4", "mode_01.mp4", MANIFEST_FILE]
    assert read_manifest(folder) == {name: listed[name] for name in ("render.json", "clips", "old.mp4")}
    assert files(folder) == ["clips", "iter_009999", "old.mp4", MANIFEST_FILE]
    assert files(folder / "clips") == ["a.mp4"] and files(folder / "old.mp4") == ["b.mp4"]


def test_move_goes_on_after_a_run_whose_folder_fails(tmp_path, monkeypatch):
    import tracker.visualizations
    settings, root = local_scene(tmp_path)
    other = "loc/exp/2026-01-02_00-00-00_b"
    for run_id in (RID, other):
        put(visualization_dir(settings, run_id), *MODES)
        write_manifest(visualization_dir(settings, run_id), {name: entry("model_9999.pt") for name in MODES})
    real = tracker.visualizations.write_manifest

    def failing(folder, *args, **kwargs):
        if visualization_dir(settings, RID) in folder.parents:
            raise OSError(5, "Input/output error")
        return real(folder, *args, **kwargs)

    monkeypatch.setattr(tracker.visualizations, "write_manifest", failing)
    result = move_flat_videos(settings)
    assert result.moved == 2 and result.failed == {RID: "OSError: [Errno 5] Input/output error"}
    assert files(visualization_dir(settings, other)) == ["iter_009999"]
    assert files(visualization_dir(settings, RID)) == [*MODES, MANIFEST_FILE]
