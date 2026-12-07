# Cluster page

The header link named after the cluster source opens `/cluster`: what the source's launcher
reports about the cluster (`cluster_query`, see [Add a job launcher](development.md#add-a-job-launcher)):
your jobs in the queue (state, time used / limit, partition, CPUs, memory, GPUs, pending reason,
estimated start), the free and total GPUs per model, your fairshare per account, and your share. A
job whose ID the sync matched to a run links to that run.

It is asked from the host live, only while the page is open: the page refreshes every 30 s, and
the server asks the host at most once per 30 s (the share, which takes 10–20 s, once a day; a failed
attempt is tried again after 30 s). Refresh asks the host again unless the data is under 5 s old. ssh
keeps one connection open for 2 minutes after the last call (socket in `$XDG_RUNTIME_DIR`), so a refresh
costs about 3–4 s instead of 7–9 s. When the host cannot be reached the page shows the error and the last state it
got. Which commands give these numbers is up to the launcher; GPU counts that are cluster-wide
include GPUs in partitions you cannot use. Only sources whose launcher reports a queue get the
page.
