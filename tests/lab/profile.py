"""The test lab: the lab folder the core tests run against. It is no real lab's: its job launcher
`jobs` reads simple files a test writes, its hooks `modes` and `prior` stand for a task with
behavior modes and for a model that plays itself, and its job tool `submit` may be approved all
alike in the chat. It has no bridge, so renders use the stock IsaacLab one."""

from pathlib import Path

from tracker.chat.approvals import BashApproval
from tracker.launchers import Launcher
from tracker.profiles import Profile

from .launchers import JobsLauncher


class TestLab(Profile):
    name = "testlab"
    flags_without_value = Profile.flags_without_value | {"--log"}
    chat_prompt = "The `jobs` skill describes how to submit."

    def launchers(self) -> dict[str, Launcher]:
        return {JobsLauncher.name: JobsLauncher()}

    def approve_all_bash(self, command: str) -> BashApproval | None:
        """`submit --<option> <value> ...`: one approval covers later calls with the same options, of
        which only the value of `--name` may differ."""
        words = command.split()
        options = dict(zip(words[1::2], words[2::2]))
        if words[:1] != ["submit"] or len(words) % 2 == 0 or len(options) != len(words) // 2 \
                or not all(name.startswith("--") for name in options):
            return None
        key = " ".join(f"{name}={'*' if name == '--name' else value}" for name, value in sorted(options.items()))
        return BashApproval(key=f"submit {key}", label="submit with exactly these options; only --name may differ")


PROFILE = TestLab(Path(__file__).parent)
