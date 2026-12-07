"""What a run is compared with: its baseline run, else the most common values of its experiment.

Used by the "What this run tests" panel (`/api/run/diff`) and by the run describer, so both pick
the same reference.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Literal

from tracker.annotations import AnnotationStore
from tracker.config import Settings
from tracker.diff import common_present, diff_against_baseline, diff_against_common
from tracker.index import IndexStore
from tracker.key_changes import ConfigView
from tracker.models import RunRecord


@dataclass(frozen=True)
class Reference:
    """`kind` is "run" (compared with the run `baseline`), "common" (with the most common value of
    each key among `runs` runs of the experiment) or None (the run is alone; `rows` is empty).
    `rows` are the config diff rows, not yet cleaned of nan and infinity. `compared` are the two
    configs compared: the reference's (the baseline run's, or the most common values) and the
    run's; None when the run is alone."""
    kind: Literal["run", "common"] | None
    baseline: str | None
    runs: int
    rows: list[dict]
    compared: tuple[dict, dict] | None = field(default=None, compare=False, repr=False)


def ignore_keys(settings: Settings, annotations: AnnotationStore) -> list[str]:
    """The config keys left out of diffs: the UI setting `diff_ignore_keys`, else the default from
    `config.toml`."""
    return annotations.get_setting("diff_ignore_keys", list(settings.default_diff_ignore_keys))


def effective_baseline(index: IndexStore, annotations: AnnotationStore, record: RunRecord) -> str | None:
    """The run's own baseline if that run is in the index, else its experiment baseline if that run
    is in the index, else None. Never the run itself."""
    own = annotations.get(record.run_id).baseline_run_id
    experiment = annotations.experiment_baselines().get((record.source, record.experiment))
    for baseline in (own, experiment):
        if baseline is not None and baseline != record.run_id and index.get_run(baseline) is not None:
            return baseline
    return None


def run_reference(index: IndexStore, annotations: AnnotationStore, record: RunRecord,
                  ignore: Collection[str], *, baseline: str | None = None,
                  view: ConfigView, configs: Mapping[str, dict] | None = None) -> Reference:
    """The config keys where the run differs from its reference. The reference is the run
    `baseline` (the one given, else the run's effective baseline); without one, the most common
    value of each key among the runs of the same experiment name (of every source, this run
    included; on a tie, the value of the run that started first); none when the run is alone in
    its experiment.

    `configs` are the configs of the runs to take the most common values from, by run ID, oldest
    first, this run included; by default those of all the experiment's runs, read here. The
    describer passes them so that it reads them once per experiment, not once per run.

    Configs are compared with the renamed and added keys applied (see `tracker.key_changes`); `view`
    reads them."""
    if baseline is None:
        baseline = effective_baseline(index, annotations, record)
    if baseline is not None:
        pair = view.get_many([record.run_id, baseline])
        rows = diff_against_baseline(pair[record.run_id], pair[baseline], ignore)
        return Reference("run", baseline, 1, rows, (pair[baseline], pair[record.run_id]))
    if configs is None:
        runs = sorted((r for r in index.list_runs() if r.experiment == record.experiment),
                      key=lambda r: (r.started is None, r.started or "", r.run_id))
        configs = view.get_many([r.run_id for r in runs]) if len(runs) >= 2 else {}
    if len(configs) < 2:
        return Reference(None, None, 0, [])
    common = common_present(list(configs.values()), ignore)
    rows = diff_against_common(configs[record.run_id], list(configs.values()), ignore, common=common)
    return Reference("common", None, len(configs), rows, (common, configs[record.run_id]))
