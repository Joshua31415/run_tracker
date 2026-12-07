"""Lab profiles: the built-in ones, chosen by `[lab] profile` in config.toml, and the one a lab folder
(`[lab] path`) may define in its `profile.py`."""

import hashlib
import importlib.util
import sys
import types
from pathlib import Path
from types import ModuleType
from typing import Any

from tracker.profiles.base import Profile


def _profiles() -> dict[str, Profile]:
    from tracker.profiles import isaaclab
    profiles: dict[str, Profile] = {}
    for profile in (isaaclab.PROFILE,):
        if profile.name in profiles:
            raise ValueError(f"two lab profiles are named {profile.name!r}; set a distinct `name` on each Profile")
        profiles[profile.name] = profile
    return profiles


def profile_names() -> tuple[str, ...]:
    return tuple(sorted(_profiles()))


def get_profile(name: str) -> Profile:
    """The built-in profile called `name`; KeyError if there is none."""
    return _profiles()[name]


def _lab_package(folder: Path) -> str:
    """The name of the package a lab folder is imported as, registered in `sys.modules`: named after
    the folder's path, so that two lab folders stay apart. The folder needs no `__init__.py`."""
    folder = folder.absolute()
    name = f"tracker_lab_{hashlib.sha256(str(folder).encode()).hexdigest()[:12]}"
    if name not in sys.modules:
        package = types.ModuleType(name, f"the lab folder {folder}")
        package.__path__ = [str(folder)]
        package.__package__ = name
        sys.modules[name] = package
    return name


def _forget_lab_modules(package: str) -> None:
    """Drop the lab folder's imported modules, so that the next load reads its files again."""
    for name in [name for name in sys.modules if name.startswith(f"{package}.")]:
        del sys.modules[name]


def import_lab_module(folder: Path, name: str) -> ModuleType:
    """The module `name` of the lab folder `folder` (its file `<name>.py`), imported as the profile
    imports it; for tests of a lab folder's own code."""
    return importlib.import_module(f"{_lab_package(folder)}.{name}")


def load_profile_file(path: Path) -> Profile:
    """The `PROFILE` of a lab folder's `profile.py`. The folder is imported as a package, so the file
    may import the folder's other modules relatively (`from .launchers import MyLauncher`), and it
    may import `tracker`. Each call reads the folder's files again. Raises ValueError naming the
    file when it cannot be loaded or its `PROFILE` is missing or not a `Profile`."""
    package = _lab_package(path.parent)
    _forget_lab_modules(package)
    module_name = f"{package}.{path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ValueError(f"{path} cannot be loaded")
    module: Any = importlib.util.module_from_spec(spec)
    # In sys.modules while it runs, as an imported module is: dataclasses with postponed annotations
    # look their module up there.
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as e:  # a syntax error, a failed import, an error in the file's own code
        _forget_lab_modules(package)
        raise ValueError(f"{path} cannot be loaded: {type(e).__name__}: {e}") from e
    if not hasattr(module, "PROFILE"):
        raise ValueError(f"{path} defines no PROFILE; set PROFILE = <your Profile subclass>(Path(__file__).parent)")
    profile = module.PROFILE
    if not isinstance(profile, Profile):
        raise ValueError(f"{path}: PROFILE must be an instance of a tracker.profiles.Profile subclass,"
                         f" got {type(profile).__name__}")
    return profile


__all__ = ["Profile", "get_profile", "import_lab_module", "load_profile_file", "profile_names"]
