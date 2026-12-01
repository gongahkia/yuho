"""Matched source positions used to ground structured rules."""

import re
from dataclasses import dataclass


class Unmatched(Exception):
    """A phrase or its exact occurrence did not match this rule."""


@dataclass(frozen=True, slots=True)
class Passage:
    start: int
    text: str

    def slice(self, start: int, end: int | None = None) -> "Passage":
        text = self.text[start:end]
        return Passage(
            self.start + start + len(text) - len(text.lstrip()), text.strip()
        )

    def match(self, pattern: str) -> "Capture":
        match = re.fullmatch(pattern, self.text, re.IGNORECASE)
        if match is None:
            raise Unmatched
        return Capture(self, match)


@dataclass(frozen=True, slots=True)
class Capture:
    passage: Passage
    match: re.Match[str]

    def __getitem__(self, group: str | int) -> Passage:
        start, end = self.match.span(group)
        if start < 0 or start == end:
            raise Unmatched
        return self.passage.slice(start, end)
