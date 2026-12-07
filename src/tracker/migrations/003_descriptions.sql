-- Descriptions written by Claude (see `tracker.describe`). Keyed by run ID like the other
-- annotations, so they stay when a run leaves the index.
-- `experiment_descriptions`: one row per experiment name; `generated_at` is the last success,
-- `attempted_at` the last try, `error` why the last try failed (NULL after a success).
-- `run_descriptions`: one line per described run; the line may be empty.

CREATE TABLE experiment_descriptions (
    experiment TEXT PRIMARY KEY,
    summary TEXT NOT NULL DEFAULT '',
    model TEXT,
    generated_at REAL,
    attempted_at REAL,
    error TEXT
);

CREATE TABLE run_descriptions (
    run_id TEXT PRIMARY KEY,
    line TEXT NOT NULL,
    model TEXT,
    generated_at REAL
);
