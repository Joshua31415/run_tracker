-- Whether the run's page was opened in the dashboard (unviewed runs stand out in the runs table).
-- Runs from before this migration start as not viewed.

ALTER TABLE run_flags ADD COLUMN viewed INTEGER NOT NULL DEFAULT 0;
