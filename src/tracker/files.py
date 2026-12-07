"""Writing a small state file so that a reader never sees half of it.

The render and evaluation manifests, the sync state, the render progress, the playback state and
the saved Slurm jobs are all written with `write_json`. People and a running older version read
them back, so the format stays as it was: `json.dump` with its defaults (ASCII only, keys in the
order given, no newline at the end), mode 0600, no fsync.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


def write_json(path: Path, content: object, *, indent: int | None = None) -> None:
    """Replace `path` with `content` as JSON, creating its folder if needed. The JSON goes into a
    hidden temp file next to it (`.<name>.<random>`), which is then renamed over `path`; on any
    failure the temp file is removed and `path` keeps its old content."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(content, f, indent=indent)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
