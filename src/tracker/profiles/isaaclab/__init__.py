"""The stock IsaacLab profile: the base class as it is."""

from pathlib import Path

from tracker.profiles.base import Profile

PROFILE = Profile(Path(__file__).parent)
