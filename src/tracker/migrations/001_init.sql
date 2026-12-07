-- Annotation tables. Runs are referred to by run ID (`<source>/<experiment>/<run_dir_name>`);
-- there is no foreign key to the index, which can be deleted and rebuilt at any time.

CREATE TABLE run_flags (
    run_id TEXT PRIMARY KEY,
    favorite INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    baseline_run_id TEXT
);

CREATE TABLE tags (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE run_tags (
    run_id TEXT NOT NULL,
    tag_id INTEGER NOT NULL,
    PRIMARY KEY (run_id, tag_id)
);
CREATE INDEX run_tags_by_tag ON run_tags (tag_id);

-- AUTOINCREMENT: the UI refers to groups by ID, so a deleted group's ID is never reused.
CREATE TABLE groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE group_runs (
    group_id INTEGER NOT NULL,
    run_id TEXT NOT NULL,
    PRIMARY KEY (group_id, run_id)
);
CREATE INDEX group_runs_by_run ON group_runs (run_id);

CREATE TABLE experiment_baselines (
    source TEXT NOT NULL,
    experiment TEXT NOT NULL,
    run_id TEXT NOT NULL,
    PRIMARY KEY (source, experiment)
);

CREATE TABLE settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
