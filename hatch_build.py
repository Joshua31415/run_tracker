"""Build hook: a wheel of the tracker carries everything it needs to run, so a plain
`pip install` works without the uv workspace or Node.

- The built frontend (`frontend/dist`) goes into the wheel as `tracker/web`, which
  `tracker.api.app.find_frontend` prefers. Build it first: `npm --prefix frontend ci && npm --prefix
  frontend run build`. The sdist carries it too, so a wheel built from the sdist has it.
- `code_snapshot/code_snapshot.py` goes into the wheel as the top-level module `code_snapshot`.
  The tracker does not depend on a `code-snapshot` distribution: on PyPI that name belongs to an
  unrelated project.
- `config.example.toml` goes into the wheel as `tracker/config.example.toml`, which `tracker init`
  writes out (see `tracker.cli.example_config_path`).

Editable installs (`uv sync`) get none of these: they run from the checkout (see `dev-mode-dirs` in
pyproject.toml).
"""

from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

FRONTEND = Path("frontend") / "dist"
CODE_SNAPSHOT = Path("code_snapshot") / "code_snapshot.py"
EXAMPLE_CONFIG = Path("config.example.toml")


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if self.target_name == "wheel" and version == "editable":
            return
        root = Path(self.root)
        frontend = root / FRONTEND
        if not (frontend / "index.html").is_file():
            raise RuntimeError(
                f"{frontend} is not built; run `npm --prefix frontend ci && npm --prefix frontend run build` first")
        if self.target_name == "wheel":
            build_data["force_include"][str(frontend)] = "tracker/web"
            build_data["force_include"][str(root / CODE_SNAPSHOT)] = "code_snapshot.py"
            build_data["force_include"][str(root / EXAMPLE_CONFIG)] = "tracker/config.example.toml"
        elif self.target_name == "sdist":  # git-ignored, so not in the sdist by default
            build_data["force_include"][str(frontend)] = str(FRONTEND)
