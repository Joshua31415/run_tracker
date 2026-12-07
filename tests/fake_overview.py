"""Stand-in for a lab's overview script in the overview tests. It takes the real command line and
behaves as `$FAKE_OVERVIEW_MODE` says: ok | fail | nofile | empty | hang. It prints no result line: the
file at `--output` is all it gives."""

import json
import os
import sys
import time
from pathlib import Path

argv = sys.argv[1:]
mode = os.environ.get("FAKE_OVERVIEW_MODE", "ok")
output = Path(argv[argv.index("--output") + 1])
if record := os.environ.get("FAKE_OVERVIEW_RECORD"):
    Path(record).write_text(json.dumps({"cwd": os.getcwd(), "argv": argv, "model": os.environ.get("MODEL_PATH")}))
print("rolling out every mode")
if mode == "fail":
    print("boom: the rollout crashed", file=sys.stderr)
    sys.exit(3)
if mode == "hang":
    time.sleep(60)
if mode == "empty":
    output.write_bytes(b"")
elif mode != "nofile":
    output.write_bytes(f"overview {output.name} seed {argv[argv.index('--seed') + 1]}".encode())
