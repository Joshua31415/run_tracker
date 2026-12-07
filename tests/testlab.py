"""The test lab (`tests/lab/`), the lab folder the core tests run against, and its launcher's module."""

from pathlib import Path

from tracker.profiles import get_profile, import_lab_module, load_profile_file

LAB = Path(__file__).with_name("lab")


def lab_profile():
    """The test lab's profile, as `[lab] path` loads it: with the stock IsaacLab bridge."""
    profile = load_profile_file(LAB / "profile.py")
    profile.bridge = get_profile("isaaclab").bridge
    return profile


PROFILE = lab_profile()
jobs = import_lab_module(LAB, "launchers")
