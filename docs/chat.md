# Claude chat

"Claude" in the header opens a chat panel that runs the Claude Code CLI on this machine. It reads
your runs through the tracker's own read tools (projects, runs, run, run config, compare, scalars,
sweeps, notes, job log), and it can look at files, run the lab's tools and edit code in
the lab checkout. Each message carries what the page shows (project, sweep, run) as "Looking at".
Several chats can exist; the panel stays open across page changes. The header button shows when a
chat works and, more visibly, when one waits for an approval.

It is off unless `config.toml` has a `[chat]` section (without it the button is hidden and
`/api/chat` answers 404). Copy the commented `[chat]` block from `config.example.toml`, then restart the service:

| Key | Meaning |
|---|---|
| `claude` | the Claude Code CLI (`~` expanded); it uses its own login; default `~/.local/bin/claude` |
| `cwd` | where Claude works: the lab checkout (required, a directory) |
| `model` | any `--model` value of the CLI; default `opus` |
| `add_dirs` | extra directories for Claude, relative to `cwd` (e.g. the folder whose `.claude/skills` has the lab's submit skill) |
| `path` | directories put in front of `PATH` for Claude's commands (for `uv`) |
| `allow` | rules that run without asking; everything else waits for a click |
| `approval_timeout_minutes` | an approval nobody answers is denied after this; default 60 |
| `log_lines` | lines of a chat's log the page shows; default 500 |

**What runs without asking, what asks.** Only the commands and tools in `allow` run at once. The
example list holds the read tools, `Read`/`Glob`/`Grep`, and read-only `git` and
`ls`/`head`/`tail`/`wc`; add your lab's read-only tools. Everything else (a submit tool, other
shell commands, edits) shows a card with the command or the change, and waits for Approve or Deny
(with a reason that Claude sees). Your own `~/.claude/settings.json` modes (such as `auto`) never
apply to the chat: it reads only the lab's project settings (`.claude/settings.json`), not your user
or local settings. Stop denies the open approval and ends the request.

**Project settings that would skip the approvals stop the chat.** Before each message the dashboard
reads `.claude/settings.json` and `.claude/settings.local.json` in `cwd` and in each `add_dirs`
folder. If one sets `hooks`, or `permissions` with `allow`, `ask`, `defaultMode` or
`additionalDirectories`, Claude is not started and the chat shows which file and key; remove them
or move them to your user settings (`~/.claude/settings.json`, which the chat does not read). A
file that is not valid JSON stops it too. Other keys, such as `env` or `permissions.deny`, are
fine.

**Approve all like this** covers the rest of the current request only:

- For a shell command it exists only when the lab profile offers it (`approve_all_bash`, see
  [The lab folder](lab-folder.md#a-profile)), and only when the command is made of ASCII letters,
  digits, spaces and `_ - = . / , : + @ % ' "` with no chaining, redirect, expansion or escape (any
  other character, such as `* ~ # ( ) { } [ ] ! ?` or a newline, gives no button). The profile says
  which commands one click covers, typically the lab's job submission tool with the same options,
  and the card says it too. Without such a profile every shell command gets no such button.
- For an edit (Edit, Write, NotebookEdit) it covers the same file only (an edit of the lab's job
  tool could change what an approved submission does). Other tools get no such button.

A command with any other character never gets an approve-all rule and never matches one, so a
chained or nested command (`a; b`, `$(...)`, `bash -c`) cannot ride on an earlier click. (This is
about the approve-all rules; the `allow` list is matched by Claude Code itself.)

**Cost and privacy.** Requests are billed to your Claude plan through the CLI's login. The chat's
state stays in `<state_dir>/chat/` (the chat never writes the index or `annotations.db`); the
conversation itself, with what Claude reads, goes to Anthropic through the Claude Code CLI like any
Claude Code session. The read tools (`/mcp`) need the access token whenever `/api` does
(`[server] token = true`, see [Who can reach the dashboard](operations.md#who-can-reach-the-dashboard)); the
chat passes it to the CLI in the request's MCP config file, which only you can read. Without the token
setting they are open to any local program, like the `/api/*` routes.

**Read tools from a terminal Claude Code:**

```
claude mcp add --transport http tracker http://127.0.0.1:8000/mcp
```

(use your `[server]` port).

**A stuck chat.** Under the systemd service each request runs in its own scope, so
`systemctl --user stop 'experiment-tracker-chat-*'` ends all of them without stopping the
dashboard. Without the service, Stop in the panel ends the request's process.
