-- Runs deleted in the dashboard. A row keeps the run out of the index and out of the sync.
-- Its files stay on disk until they are purged (`purged_at`); the row stays after that, so that
-- the sync does not copy the run again.

CREATE TABLE deleted_runs (
    run_id TEXT PRIMARY KEY,
    deleted_at REAL NOT NULL,
    purged_at REAL
);
