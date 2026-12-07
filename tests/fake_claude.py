#!/usr/bin/env python3
"""Stand-in for the Claude Code CLI in the chat runner tests.

Writes `{"argv", "path", "cwd", "pythonpath", "virtual_env"}` as JSON to `$FAKE_CLAUDE_ARGS` and
its stdin to `$FAKE_CLAUDE_STDIN` (each if set), then prints the lines of `$FAKE_CLAUDE_SCRIPT`
with `$FAKE_CLAUDE_DELAY` seconds between them; a line `SLEEP` sleeps 30 s instead. Exits with
`$FAKE_CLAUDE_EXIT` (default 0).
"""

import json
import os
import sys
import time
from pathlib import Path

env = os.environ
prompt = sys.stdin.read()
if env.get("FAKE_CLAUDE_STDIN"):
    Path(env["FAKE_CLAUDE_STDIN"]).write_text(prompt)
if env.get("FAKE_CLAUDE_ARGS"):
    Path(env["FAKE_CLAUDE_ARGS"]).write_text(json.dumps({
        "argv": sys.argv[1:], "path": env.get("PATH"), "cwd": os.getcwd(),
        "pythonpath": env.get("PYTHONPATH"), "virtual_env": env.get("VIRTUAL_ENV")}))
delay = float(env.get("FAKE_CLAUDE_DELAY") or 0)
script = Path(env["FAKE_CLAUDE_SCRIPT"]).read_text().splitlines() if env.get("FAKE_CLAUDE_SCRIPT") else []
for i, line in enumerate(script):
    if i and delay:
        time.sleep(delay)
    if line.strip() in ("SLEEP", '"SLEEP"'):
        time.sleep(30)
        continue
    print(line, flush=True)
sys.exit(int(env.get("FAKE_CLAUDE_EXIT") or 0))
