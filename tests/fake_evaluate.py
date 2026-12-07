"""Stand-in for a lab's evaluation script in the evaluation tests. It takes the real command line and
behaves as `$FAKE_EVAL_MODE` says: ok | fail | noreport | badreport | hang."""

import json
import os
import sys
import time
from pathlib import Path

argv = sys.argv[1:]
mode = os.environ.get("FAKE_EVAL_MODE", "ok")
if record := os.environ.get("FAKE_EVAL_RECORD"):
    Path(record).write_text(json.dumps({"cwd": os.getcwd(), "argv": argv, "model": os.environ.get("MODEL_PATH")}))
print("starting the simulator")
if mode == "fail":
    print("boom: the evaluation crashed", file=sys.stderr)
    sys.exit(3)
if mode == "hang":
    time.sleep(60)
report = {"distinct_gaits": 2, "modes": [{"speed": 1.0}, {"speed": 0.5}],
          "separation": {"all": {"ratio": 1.5}, "left arm": {"ratio": 2.0}}}
if mode == "badreport":
    report = ["not", "an", "object"]
if mode != "noreport":
    Path(argv[argv.index("--output") + 1]).write_text(json.dumps(report))
