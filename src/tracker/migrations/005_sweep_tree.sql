-- Groups become a tree of folders that hold sweeps. A sweep is the runs sharing a `sweep` in their
-- launch metadata, or a name set by hand (`run_sweeps`); the `sweeps` table holds where it is filed
-- and its description.
--
-- The old flat groups were what people used to name sweeps by hand, so each one is converted to a
-- sweep of the same name, filed at the top level, keeping its description. A run that was in several
-- groups gets the one with the lowest ID (a run has one hand-set sweep). The tree starts empty.
--
-- The group ID sequence is carried over: the UI refers to groups by ID, so an ID of a deleted group
-- must never come back for a new one.

CREATE TABLE sweeps (
    name TEXT PRIMARY KEY,
    group_id INTEGER,
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE run_sweeps (
    run_id TEXT PRIMARY KEY,
    sweep TEXT NOT NULL
);
CREATE INDEX run_sweeps_by_sweep ON run_sweeps (sweep);

INSERT INTO sweeps (name, group_id, description) SELECT name, NULL, description FROM groups;

INSERT INTO run_sweeps (run_id, sweep)
    SELECT group_runs.run_id, groups.name
    FROM (SELECT run_id, MIN(group_id) AS group_id FROM group_runs GROUP BY run_id) AS group_runs
    JOIN groups ON groups.id = group_runs.group_id;

CREATE TABLE groups_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    parent_id INTEGER
);

INSERT INTO sqlite_sequence (name, seq)
    SELECT 'groups_new', MAX(seq) FROM sqlite_sequence WHERE name = 'groups' HAVING MAX(seq) IS NOT NULL;

DROP TABLE group_runs;
DROP TABLE groups;
ALTER TABLE groups_new RENAME TO groups;
CREATE INDEX groups_by_parent ON groups (parent_id);
