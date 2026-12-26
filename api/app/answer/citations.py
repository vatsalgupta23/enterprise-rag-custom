"""Checks a finished answer: every source must be one that was really supplied."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from app.answer.prompt import NOT_FOUND
from app.search.service import Hit

NOT_FOUND_TEXT = "I couldn't find this in your documents"

# [1], [1, 2], [1; 2] and [1-3], with any spaces before. Other bracketed numbers, such as the
# CAS number [67-63-0] or the year [2024], are part of the answer and not sources.
_ONE = r"\d{1,2}(?:\s*[\u2013-]\s*\d{1,2})?"
_CITED = re.compile(rf"[ \t]*\[\s*(-\d{{1,2}}|{_ONE}(?:\s*[,;]\s*{_ONE})*)\s*\]")


@dataclass(frozen=True)
class Citation:
    number: int
    document_id: UUID
    title: str
    page_from: int
    page_to: int


@dataclass(frozen=True)
class CheckedAnswer:
    text: str
    citations: list[Citation] = field(default_factory=list)
    found: bool = False
    # How many sources were taken out because no such passage exists.
    removed: int = 0


def check_answer(text: str, hits: Sequence[Hit]) -> CheckedAnswer:
    if re.match(rf"\W*{NOT_FOUND}", text):
        return CheckedAnswer(NOT_FOUND_TEXT)
    used: set[int] = set()
    removed = 0

    def keep_valid(match: re.Match[str]) -> str:
        nonlocal removed
        numbers, all_valid = _numbers(match[1], len(hits))
        used.update(numbers)
        removed += not all_valid
        if not numbers:
            return ""
        space = match[0][: len(match[0]) - len(match[0].lstrip())]
        return space + "".join(f"[{number}]" for number in numbers)

    text = _CITED.sub(keep_valid, text).replace(NOT_FOUND, "not found in your documents").strip()
    if not used:
        return CheckedAnswer(NOT_FOUND_TEXT, removed=removed)
    citations = [
        Citation(n, hit.document_id, hit.title, hit.page_from, hit.page_to)
        for n, hit in enumerate(hits, 1)
        if n in used
    ]
    return CheckedAnswer(text, citations, True, removed)


def _numbers(written: str, count: int) -> tuple[list[int], bool]:
    """The passages a marker points at, and whether all of them exist."""
    if written.startswith("-"):
        return [], False
    numbers: list[int] = []
    all_valid = True
    for part in re.split(r"[,;]", written):
        ends = [int(end) for end in re.split(r"[\u2013-]", part)]
        first, last = ends[0], ends[-1]
        if 1 <= first <= last <= count:
            numbers += [n for n in range(first, last + 1) if n not in numbers]
        else:
            all_valid = False
    return numbers, all_valid
