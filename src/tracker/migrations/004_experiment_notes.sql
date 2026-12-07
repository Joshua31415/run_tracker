-- A note per experiment (a "project" in the UI), Markdown, written in the dashboard's Notes page.
-- Keyed by experiment name like `experiment_descriptions`, so it stays when the experiment's runs
-- leave the index. `updated_at`: the last save (Unix time).

CREATE TABLE experiment_notes (
    experiment TEXT PRIMARY KEY,
    text TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);
