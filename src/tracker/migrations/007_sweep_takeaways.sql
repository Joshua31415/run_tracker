-- What a sweep found (written by a lab tool over the API, or edited in the dashboard), Markdown.

ALTER TABLE sweeps ADD COLUMN takeaway TEXT NOT NULL DEFAULT '';
