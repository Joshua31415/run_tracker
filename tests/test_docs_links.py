"""Every relative link in the README and the manual (`docs/*.md`) and a lab's own pages leads somewhere:
the file exists and, for a link with `#anchor`, the page has a heading with that anchor (GitHub's rule)."""

import re
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent
PAGES = [REPO / "README.md", *sorted((REPO / "docs").glob("*.md")),
         *sorted(REPO.glob("labs/*/README.md")), *sorted(REPO.glob("labs/*/docs/*.md"))]  # a lab's own pages too
FENCE = re.compile(r"^\s*(```|~~~)")
CODE_SPAN = re.compile(r"`+[^`]*`+")
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
EXTERNAL = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)  # http:, https:, mailto:


def prose_lines(text: str) -> list[str]:
    """The lines outside fenced code blocks."""
    lines, in_code = [], False
    for line in text.splitlines():
        if FENCE.match(line):
            in_code = not in_code
        elif not in_code:
            lines.append(line)
    return lines


def paragraphs(text: str) -> list[str]:
    """The text outside fenced code blocks, one string per paragraph (lines up to a blank line or a fence,
    joined by spaces), so that a link or code span that wraps to the next line is read whole."""
    found, lines, in_code = [], [], False
    for line in text.splitlines():
        if FENCE.match(line):
            in_code = not in_code
        if FENCE.match(line) or in_code or not line.strip():
            if lines:
                found.append(" ".join(lines))
            lines = []
        else:
            lines.append(line.strip())
    if lines:
        found.append(" ".join(lines))
    return found


def slug(heading: str) -> str:
    """GitHub's anchor of a heading: lower case, punctuation dropped, spaces as `-`."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)  # a link in a heading counts by its text
    text = text.replace("`", "").strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def anchors(page: Path) -> set[str]:
    """The anchors of a page's headings; a repeated heading gets `-1`, `-2`, ... as on GitHub."""
    seen: dict[str, int] = {}
    found = set()
    for line in prose_lines(page.read_text(encoding="utf-8")):
        match = HEADING.match(line)
        if match is None:
            continue
        base = slug(match.group(1))
        count = seen.get(base, 0)
        seen[base] = count + 1
        found.add(base if count == 0 else f"{base}-{count}")
    return found


def broken_links(page: Path) -> list[str]:
    """The relative links of `page` whose file or anchor does not exist, as `target: reason`."""
    broken = []
    for paragraph in paragraphs(page.read_text(encoding="utf-8")):
        for target in LINK.findall(CODE_SPAN.sub("", paragraph)):
            if EXTERNAL.match(target):
                continue
            path, _, anchor = target.partition("#")
            linked = (page.parent / path).resolve() if path else page
            if not linked.exists():
                broken.append(f"{target}: no file {linked}")
            elif anchor and (linked.suffix != ".md" or anchor not in anchors(linked)):
                broken.append(f"{target}: no heading with that anchor in {linked.name}")
    return broken


def test_pages_are_found():
    assert REPO / "README.md" in PAGES and len(PAGES) > 1


@pytest.mark.parametrize("page", PAGES, ids=lambda p: str(p.relative_to(REPO)))
def test_relative_links_resolve(page):
    assert broken_links(page) == []


def test_a_missing_file_or_anchor_is_reported(tmp_path):
    (tmp_path / "other.md").write_text("# Other page\n\n## The `[sync]` section\n")
    page = tmp_path / "page.md"
    page.write_text(
        "# Page\n\n## Two words\n\n## Two words\n\n"
        "[ok](other.md) [ok](other.md#the-sync-section) [ok](#two-words) [ok](#two-words-1) [web](https://x.y/#z)\n"
        "`[in code](nowhere.md)`\n```\n[in a block](nowhere.md)\n# not a heading\n```\n"
        "[gone](missing.md) [bad](other.md#nope) [bad](#not-a-heading)\n")
    assert broken_links(page) == [
        f"missing.md: no file {tmp_path / 'missing.md'}",
        "other.md#nope: no heading with that anchor in other.md",
        "#not-a-heading: no heading with that anchor in page.md",
    ]


def test_a_link_whose_text_wraps_to_the_next_line_is_checked(tmp_path):
    page = tmp_path / "page.md"
    page.write_text("# Page\n\nSee [a link that\nwraps](wrapped.md) and `code that\nwraps [x](nowhere.md)`.\n\n"
                    "- a list item with [a\n  wrapped link](#page)\n")
    assert broken_links(page) == [f"wrapped.md: no file {tmp_path / 'wrapped.md'}"]
