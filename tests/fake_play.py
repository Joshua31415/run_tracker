"""Stand-in for `render_play.py`, and for a task hook that plays its task itself, in the runner tests.
It takes the real command line and behaves as `$FAKE_MODE` says:
ok | diverged | diverged0 | fail | mismatch | noresult | missingfile | noframes | missingimage | hang.
`diverged0`: the first video's mode diverges before its first frame (no file, exit code 0); `noframes`:
the first video has no frames and did not diverge (no file, exit code 1); `missingimage`: the images
are reported but not written. A variant with an image suffix is an image, reported under `images`. `$FAKE_TERMINATIONS`, if set,
is printed as the result's `terminations`, and `$FAKE_NOT_COMPARED` as its `sections_not_compared`."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

argv = sys.argv[1:]
value = lambda flag, default=None: argv[argv.index(flag) + 1] if flag in argv else default  # noqa: E731
out = Path(value("--output-dir"))
variants = []
if "--variants" in argv:
    for token in argv[argv.index("--variants") + 1:]:
        if token.startswith("--"):
            break
        variants.append(token)
mode = os.environ.get("FAKE_MODE", "ok")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
names = [v if v.endswith(IMAGE_SUFFIXES) else f"{v}.mp4" for v in variants] or ["play.mp4"]

if record := os.environ.get("FAKE_RECORD"):
    Path(record).write_text(json.dumps({
        "cwd": os.getcwd(), "argv": argv, "model": os.environ.get("MODEL_PATH"), "pid": os.getpid()}))
print("starting the simulator")
if mode == "fail":
    print("boom: the simulator crashed", file=sys.stderr)
    sys.exit(3)
if mode == "mismatch":
    print("CONFIG MISMATCH: decimation: playback has 4, the run was trained with 20")
    print("simulator shutdown noise")
    sys.exit(2)
if mode == "hang":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    Path(os.environ["FAKE_PIDS"]).write_text(f"{os.getpid()} {child.pid}")
    time.sleep(60)

videos = []
images = []
for i, name in enumerate(names):
    if name.endswith(IMAGE_SUFFIXES):
        if mode != "missingimage":
            (out / name).write_bytes(f"image {name}".encode())
        images.append({"file": name})
        continue
    first = i == 0
    if not (first and mode in ("missingfile", "noframes", "diverged0")):
        (out / name).write_bytes(f"video {name} {value('--episodes')}".encode())
    if first and mode in ("noframes", "diverged0"):
        videos.append({"file": name, "mode": i if variants else None, "episodes_recorded": 0, "episode_steps": [],
                       "frames": 0, "diverged": {"step": 0, "episode": 0} if mode == "diverged0" else None,
                       **({"encoder_failed": True} if mode == "noframes" else {})})
        continue
    diverged = {"step": 36, "episode": 1} if mode == "diverged" and i == len(names) - 1 else None
    videos.append({"file": name, "mode": i if variants else None, "episodes_recorded": 3,
                   "episode_steps": [10, 10, 10], "frames": 30, "diverged": diverged})
result = {"videos": videos}
if images:
    result["images"] = images
if terminations := os.environ.get("FAKE_TERMINATIONS"):
    result["terminations"] = json.loads(terminations)
if not_compared := os.environ.get("FAKE_NOT_COMPARED"):
    result["sections_not_compared"] = json.loads(not_compared)
if mode != "noresult":
    print("RENDER_RESULT " + json.dumps(result))
print("simulator shutdown noise")
sys.exit(1 if mode == "noframes" else 0)
