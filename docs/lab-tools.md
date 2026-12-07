# Your lab's tools and Claude

What a lab's own tools (a submit tool, a tool that writes takeaways) and its Claude Code skill need
from the tracker, and what the tracker needs from them. How a launcher reads a lab's jobs: [Add a
job launcher](development.md#add-a-job-launcher).

## Takeaways over HTTP

A sweep's takeaway is stored in the tracker, not on the cluster. A tool reads and writes it with
the tracker's API on the same machine:

| Call | Body | Answer |
| --- | --- | --- |
| `GET /api/sweeps` | none | a list of rows `{name, takeaway, description, group_id, …}`; a sweep with no row has no takeaway |
| `PATCH /api/sweeps` | `{"name": "<sweep>", "takeaway": "<markdown>"}` | the sweep's stored row |

- Send `Content-Type: application/json`. Do not send an `Origin` header (a script does not by
  default): a write from another origin is refused with 403.
- With `[server] token = true`, send `Authorization: Bearer <token>`; the token is in
  `<state_dir>/token`. Without it the answer is 401.
- `PATCH` replaces the whole takeaway, so read it first and send the rewritten text.

## Rules a submit skill should give Claude

These are what make the dashboard readable.

1. Always name the run (`--run-name <abbr>`): short, lowercase, hyphens, about 24 characters. It
   ends the job name and the run folder, which is how jobs are matched to runs.
2. Runs that test one idea share one sweep name. Always pass a description with a sweep; the
   submit tool should refuse one without the other.
3. Descriptions: short `- ` bullets, one per line, as few as needed: what the sweep varies and the
   question it answers. No numbers, ranges, config keys or run names (the tracker shows each run's
   values next to it).
4. Before adding runs to a sweep, look it up (with a lab tool, or the tracker's `sweeps` tool), reuse the exact name,
   and rewrite the newest description for the sweep as it now stands instead of appending.
5. After analyzing a sweep's results, read its takeaway, rewrite it (keep what still holds; the
   user may have edited it in the dashboard), and write it back. Short `- ` bullets, numbers only
   where they are the result. If no tracker is configured, skip takeaways.

## The chat panel and lab settings

The chat panel ([Claude chat](chat.md)) runs Claude Code in the lab checkout and reads only the
lab's project settings. It refuses to start when `.claude/settings.json` or
`.claude/settings.local.json` in `cwd` or an `add_dirs` folder sets `hooks`, or `permissions` with
`allow`, `ask`, `defaultMode` or `additionalDirectories`. A lab that commits such settings must
move them to each user's `~/.claude/settings.json`, or the chat cannot be used in that checkout.

The `allow` list in `[chat]` names the commands that run without asking by their exact prefix
(e.g. `Bash(uv run my-lab-tool status *)`). Leave out the tools that submit jobs or write
takeaways, so that they wait for a click.

## Claude outside the dashboard

Your terminal Claude Code can use the same read tools (projects, runs, configs, curves,
sweeps, notes, job logs):

```bash
claude mcp add --transport http tracker http://127.0.0.1:8000/mcp
```

With `[server] token = true` the MCP endpoint needs the token too
(`--header "Authorization: Bearer <token>"`).
