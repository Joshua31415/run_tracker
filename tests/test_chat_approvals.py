import asyncio
import json
import threading
import time

import pytest
from testlab import PROFILE

from tracker.chat.approvals import (
    ApprovalWaiter,
    BashApproval,
    Decision,
    allow_answer,
    deny_answer,
    is_chained,
)
from tracker.chat.approvals import like_key as core_like_key
from tracker.chat.approvals import like_label as core_like_label
from tracker.profiles import Profile


def like_key(tool_name, tool_input):
    return core_like_key(tool_name, tool_input, PROFILE)


def like_label(tool_name, tool_input):
    return core_like_label(tool_name, tool_input, PROFILE)


class ApprovesAll(Profile):
    """Offers "approve all" for every command the core lets through."""

    def approve_all_bash(self, command):
        return BashApproval(key=command, label=f"all of {command}")


def test_a_profile_offers_no_bash_approval_unless_it_says_so(tmp_path):
    stock = Profile(tmp_path)
    assert core_like_key("Bash", {"command": "ls -l"}, stock) is None
    assert core_like_label("Bash", {"command": "ls -l"}, stock) == ""
    assert core_like_key("Edit", {"file_path": "/a.py"}, stock) == "Edit:/a.py"  # edits do not ask the profile


@pytest.mark.parametrize("cmd", ["ls; rm -rf x", "ls $HOME", "ls ~/x", "ls a*", "ls \\x", "ls > f", "ls é"])
def test_the_profile_is_never_asked_about_unsafe_commands(tmp_path, cmd):
    profile = ApprovesAll(tmp_path)
    assert core_like_key("Bash", {"command": "ls -l"}, profile) == "Bash:ls -l"
    assert core_like_label("Bash", {"command": "ls -l"}, profile) == "all of ls -l"
    assert core_like_key("Bash", {"command": cmd}, profile) is None

@pytest.mark.parametrize(
    "cmd",
    ["a; b", "a && b", "a || b", "a | b", "a & b", "echo $(x)", "echo `x`", "a\nb", "a > f", "a < f"],
)
def test_is_chained(cmd):
    assert is_chained(cmd)


SUBMIT = "submit --task Walk --gpus 1 --name a"


def test_not_chained():
    assert not is_chained(SUBMIT)


def test_the_lab_profile_gives_the_key_of_a_bash_command():
    """The core asks the lab profile (here the test lab's `submit` rule) for the key of a safe command."""
    key = like_key("Bash", {"command": SUBMIT})
    assert key == "Bash:submit --gpus=1 --name=* --task=Walk"
    assert like_key("Bash", {"command": "submit --name b --task Walk --gpus 1"}) == key
    assert like_key("Bash", {"command": "submit --task Walk --gpus 2 --name a"}) != key
    assert like_key("Bash", {"command": "submit --task Walk --name a stray"}) is None  # the profile refuses it
    assert like_key("Bash", {"command": "ls -l"}) is None  # not the profile's tool
    assert like_key("Bash", {"command": SUBMIT + "; rm -rf x"}) is None  # the core refuses it first
    assert like_key("Bash", {"command": "submit --task Walk~ --name a"}) is None


def test_like_key_other_tools_have_no_key():
    for tool in ["Read", "Glob", "Grep", "WebFetch", "WebSearch", "Task", "mcp__tracker__runs", "TodoWrite"]:
        assert like_key(tool, {"file_path": "x", "pattern": "y", "url": "z"}) is None


@pytest.mark.parametrize(
    ("tool", "tool_input", "label"),
    [
        ("Bash", {"command": SUBMIT}, "submit with exactly these options; only --name may differ"),
        ("Edit", {"file_path": "/lab/a.py"}, "Edit of /lab/a.py"),
        ("Write", {"file_path": "/lab/b.py"}, "Write of /lab/b.py"),
        ("NotebookEdit", {"notebook_path": "/lab/c.ipynb"}, "NotebookEdit of /lab/c.ipynb"),
        ("Bash", {"command": "ls"}, ""),
        ("Bash", {"command": SUBMIT + " > f"}, ""),
        ("Read", {"file_path": "x"}, ""),
    ],
)
def test_like_label(tool, tool_input, label):
    assert like_label(tool, tool_input) == label


def test_like_key_of_an_edit_is_the_file():
    """Approve all like this for an edit covers that file only (an edit of the lab's job tool would
    change what an approved submit does)."""
    assert like_key("Edit", {"file_path": "/lab/a.py"}) == "Edit:/lab/a.py"
    assert like_key("Write", {"file_path": "/lab/b.py"}) == "Write:/lab/b.py"
    assert like_key("NotebookEdit", {"notebook_path": "/lab/c.ipynb"}) == "NotebookEdit:/lab/c.ipynb"
    assert like_key("Edit", {"file_path": "/lab/a.py"}) != like_key("Edit", {"file_path": "/lab/b.py"})
    assert like_key("Edit", {}) is None
    assert like_key("Write", {"file_path": ""}) is None
    assert like_key("NotebookEdit", {"file_path": "/lab/c.ipynb"}) is None
    assert like_key("Edit", {"file_path": 3}) is None


def test_is_chained_expansion_and_escape():
    assert is_chained("echo $HOME")
    assert is_chained("a\\b")


def test_answers_are_single_json_text():
    assert json.loads(allow_answer({"command": "x"})) == {
        "behavior": "allow",
        "updatedInput": {"command": "x"},
    }
    assert json.loads(deny_answer("no")) == {"behavior": "deny", "message": "no"}


def test_wait_answered_from_another_thread():
    w = ApprovalWaiter()

    async def main():
        def later():
            while not w.answer("c", "t", Decision("approve")):
                time.sleep(0.01)

        threading.Thread(target=later).start()
        return await w.wait("c", "t", 5)

    assert asyncio.run(main()) == Decision("approve")


def test_wait_times_out():
    w = ApprovalWaiter()
    assert asyncio.run(w.wait("c", "t", 0.05)).kind == "timeout"
    assert w.answer("c", "t", Decision("approve")) is False


def test_answer_other_chat_does_not_resolve():
    w = ApprovalWaiter()

    async def main():
        a = asyncio.ensure_future(w.wait("A", "t", 5))
        b = asyncio.ensure_future(w.wait("B", "t", 5))
        await asyncio.sleep(0.05)
        assert w.answer("B", "t", Decision("deny", "no")) is True
        assert w.answer("B", "t", Decision("approve")) is False
        assert w.answer("A", "unknown", Decision("approve")) is False
        assert (await b).kind == "deny"
        assert not a.done()
        assert w.answer("A", "t", Decision("approve")) is True
        return await a

    assert asyncio.run(main()).kind == "approve"


def test_cancel_chat_stops_only_that_chat():
    w = ApprovalWaiter()

    async def main():
        a = asyncio.ensure_future(w.wait("A", "t", 5))
        b = asyncio.ensure_future(w.wait("B", "t", 5))
        await asyncio.sleep(0.05)
        w.cancel_chat("A")
        assert (await a).kind == "stopped"
        assert not b.done()
        w.answer("B", "t", Decision("approve"))
        return await b

    assert asyncio.run(main()).kind == "approve"
