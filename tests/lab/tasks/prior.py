"""The test lab's hook for motion priors, which are not policies of an env: it plays its task itself
(`PLAYS_ITSELF`). Run by the render, it writes one video per sample count and one image, a map of the
samples, and reports them; run with `--play` ("Run policy"), it would open the lab's viewer. Standard
library only."""

import argparse
import json
import sys
from pathlib import Path

MATCH = ["Motion-Prior"]
PLAYS_ITSELF = True
KIND_KEY = "agent.model.kind"
SAMPLES = (1, 4)
SAMPLE_MAP = "sample_map.png"  # a variant with an image suffix is an image, under that file name
FRAMES = 30
RESULT_PREFIX = "RENDER_RESULT "


def variants(config):
    if KIND_KEY not in config:
        raise ValueError("not a motion prior run")
    return [f"samples_{n}" for n in SAMPLES] + [SAMPLE_MAP]


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--episodes", type=int, default=1)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--variants", nargs="*", default=[])
    parser.add_argument("--play", action="store_true")
    parser.add_argument("--num-envs", type=int, default=1)
    args = parser.parse_args(argv)
    if args.play:
        return 0
    videos = []
    images = []
    for variant in args.variants:
        if variant == SAMPLE_MAP:
            (args.output_dir / variant).write_bytes(b"image")
            images.append({"file": variant})
        else:
            (args.output_dir / f"{variant}.mp4").write_bytes(b"video")
            videos.append({"file": f"{variant}.mp4", "frames": FRAMES, "episodes_recorded": args.episodes,
                           "diverged": None})
    print(RESULT_PREFIX + json.dumps({"videos": videos, "images": images}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
