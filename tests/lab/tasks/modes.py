"""The test lab's hook for tasks with behavior modes: one video per mode.

Standard library only at module level, as every hook: the render script loads it without `tracker`.
"""

MATCH = ["Walk-Modes*"]
# The render pins each mode itself, so a fixed mode in the built config is not a mismatch.
IGNORED_CONFIG_KEYS = {"commands.mode.fixed_mode"}
COUNT_KEY = "env.commands.mode.num_modes"
# The terrain friction decides how a gait plays out, and its default in the lab has changed.
REPLAYED_CONFIG_KEYS = ["env.scene.terrain.friction"]
# The lab's report on how the modes of a checkpoint differ (see `tracker.evaluate`).
EVALUATION_SCRIPT = "scripts/evaluate_modes.py"
# One more video per checkpoint, of all modes next to each other, made by a lab script (see `tracker.overview`).
OVERVIEW_SCRIPTS = {"all_modes.mp4": "scripts/render_all_modes.py"}


def variants(config):
    """`mode_00`, `mode_01`, ... for a run's flattened config; none if the run has no modes."""
    if COUNT_KEY not in config:
        return []
    count = config[COUNT_KEY]
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("bad mode count")
    return [f"mode_{i:02d}" for i in range(count)]


def evaluation_scalars(report):
    """How many distinct gaits the modes make, the slowest mode's speed, and the separation per body part."""
    scalars = {"distinct_gaits": report["distinct_gaits"], "slowest_mode": min(m["speed"] for m in report["modes"])}
    for part, row in report["separation"].items():
        scalars[f"separation_{part.replace(' ', '_')}"] = row["ratio"]
    return scalars


def pin_envs(base_env, variants):
    """Render side: env `i` holds mode `i` on every resample of the mode command."""
    term = base_env.command_manager.get_term("mode")
    if base_env.num_envs != len(variants):
        raise SystemExit(f"{len(variants)} variants need as many envs; got num_envs={base_env.num_envs}")

    def hold_own_mode(env_ids):
        term.mode_ids[env_ids] = list(range(base_env.num_envs))[env_ids] if isinstance(env_ids, slice) else env_ids

    term._resample_command = hold_own_mode
    hold_own_mode(slice(None))
