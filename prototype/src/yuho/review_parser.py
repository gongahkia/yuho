"""Parse the indented review notation into source-anchored syntax."""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field

from .diagnostics import CompilerError, Diagnostic
from .source import Anchor, Record, Source, ingest_source

REVIEW_SOURCE_ID = "review"
SCOPE_KEYWORD = "SCOPE"
COMPARISON_KEYWORDS = frozenset(
    {"MORE THAN", "NO MORE THAN", "LESS THAN", "AT LEAST", "EXACTLY"}
)
GROUP_KEYWORDS = frozenset({"ANY", "ALL", "BOTH"})
_KEYWORDS = COMPARISON_KEYWORDS | frozenset(
    {
        "IF",
        "THEN",
        "ELSE",
        "AND",
        "OR",
        "NOT",
        "UNLESS",
        "ONLY IF",
        "SUBJECT TO",
        SCOPE_KEYWORD,
        "REQUIRE",
        "PERMIT",
        "PROHIBIT",
        "STATE",
        "MEANS",
        "INCLUDES",
        "EXCLUDES",
        "ISSUE",
    }
)
_MAX_INDENT_DEPTH = 32


class ReviewLine(Record):
    kind: Literal["line"] = "line"
    text: str
    keyword: str | None
    anchor: Anchor
    children: tuple["ReviewNode", ...]


class ReviewConditional(Record):
    kind: Literal["conditional"] = "conditional"
    condition: ReviewLine
    then: ReviewLine
    otherwise: ReviewLine | None = None


ReviewNode = Annotated[ReviewLine | ReviewConditional, Field(discriminator="kind")]


def is_source_reference(node: ReviewNode) -> bool:
    return isinstance(node, ReviewLine) and node.text.strip() == "Source reference"


def split_source_references(
    body: tuple[ReviewNode, ...],
) -> tuple[tuple[ReviewNode, ...], tuple[ReviewNode, ...]]:
    start = next(
        (index for index, node in enumerate(body) if is_source_reference(node)),
        len(body),
    )
    return body[:start], body[start:]


class ReviewSyntax(Record):
    schema_version: Literal["yuho.review-syntax/v1"] = "yuho.review-syntax/v1"
    source: Source
    roots: tuple[ReviewNode, ...]


@dataclass(frozen=True, slots=True)
class _Line:
    number: int
    depth: int
    text: str
    keyword: str | None
    anchor: Anchor


def _error(code: str, message: str, source: Source, line: int) -> CompilerError:
    return CompilerError(
        Diagnostic(code, message, path=("lines", line), source_id=source.id)
    )


def _lines(raw: bytes, source: Source, keywords: frozenset[str]) -> list[_Line]:
    lines = []
    offset = 0
    for number, original in enumerate(raw.splitlines(keepends=True), start=1):
        start = offset
        offset += len(original)
        content = original.removesuffix(b"\n").removesuffix(b"\r")
        if not content.strip(b" \t"):
            continue
        body = content.lstrip(b" \t")
        indentation = content[: len(content) - len(body)]
        if b"\t" in indentation or len(indentation) % 2:
            raise _error(
                "REVIEW_INDENT", "Indent with two spaces per level.", source, number
            )
        depth = len(indentation) // 2
        if depth > _MAX_INDENT_DEPTH:
            raise _error(
                "RESOURCE_LIMIT", "Review notation exceeds 32 levels.", source, number
            )
        text = body.decode("utf-8")
        spelling = text.rstrip(" ")
        lines.append(
            _Line(
                number,
                depth,
                text,
                spelling if spelling in keywords else None,
                Anchor(
                    source_id=source.id,
                    start=start + len(indentation),
                    end=start + len(content),
                ),
            )
        )
    return lines


class _Parser:
    def __init__(self, source: Source, lines: list[_Line]):
        self.source = source
        self.lines = lines
        self.position = 0

    def peek(self) -> _Line | None:
        if self.position < len(self.lines):
            return self.lines[self.position]
        return None

    def line(self, current: _Line) -> ReviewLine:
        self.position += 1
        children = self.block(current.depth + 1)
        if current.keyword and not children:
            raise _error(
                "REVIEW_BODY",
                f"{current.keyword} needs an indented body.",
                self.source,
                current.number,
            )
        return ReviewLine(
            text=current.text,
            keyword=current.keyword,
            anchor=current.anchor,
            children=children,
        )

    def conditional(self, head: _Line) -> ReviewConditional:
        condition = self.line(head)
        then = self.peek()
        if then is None or then.depth != head.depth or then.keyword != "THEN":
            raise _error(
                "REVIEW_BRANCH",
                "Expected THEN aligned with IF.",
                self.source,
                head.number,
            )
        consequence = self.line(then)
        alternative = self.peek()
        otherwise = (
            self.line(alternative)
            if alternative
            and alternative.depth == head.depth
            and alternative.keyword == "ELSE"
            else None
        )
        return ReviewConditional(
            condition=condition, then=consequence, otherwise=otherwise
        )

    def block(self, depth: int) -> tuple[ReviewNode, ...]:
        nodes: list[ReviewNode] = []
        while (current := self.peek()) is not None and current.depth >= depth:
            if current.depth != depth:
                raise _error(
                    "REVIEW_INDENT",
                    "Indent by one level at a time.",
                    self.source,
                    current.number,
                )
            if current.keyword in {"THEN", "ELSE"}:
                raise _error(
                    "REVIEW_BRANCH",
                    f"{current.keyword} needs a matching IF at this indentation.",
                    self.source,
                    current.number,
                )
            if current.keyword in {"AND", "OR"} and not nodes:
                raise _error(
                    "REVIEW_OPERATOR",
                    f"{current.keyword} needs a preceding item at this indentation.",
                    self.source,
                    current.number,
                )
            nodes.append(
                self.conditional(current)
                if current.keyword == "IF"
                else self.line(current)
            )
        return tuple(nodes)


def parse_review(data: bytes, *, explicit_groups: bool = True) -> ReviewSyntax:
    source = ingest_source(REVIEW_SOURCE_ID, data)
    keywords = _KEYWORDS | GROUP_KEYWORDS if explicit_groups else _KEYWORDS
    lines = _lines(data, source, keywords)
    if not lines:
        raise _error("REVIEW_EMPTY", "Expected review notation.", source, 1)
    return ReviewSyntax(source=source, roots=_Parser(source, lines).block(0))
