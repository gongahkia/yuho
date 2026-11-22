"""Deterministic structured annotations within already-grounded clauses."""

import re
from decimal import Decimal
from itertools import accumulate
from typing import Literal, cast

from .ast import (
    ENRICHED_SCHEMA_VERSION,
    Artifact,
    Atom,
    Comparison,
    Definition,
    DurationUnit,
    Effect,
    EnrichedArtifact,
    ExceptionModifier,
    Node,
    Penalty,
    Quantity,
    QuantityUnit,
    Sanction,
    TimeWindow,
    UnitQualifier,
    WindowWording,
)
from .diagnostics import CompilerError, Diagnostic
from .source import Anchor

MAX_FACTS_PER_KIND = 2048
_SMALL = dict(
    zip(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
        ],
        range(20),
        strict=True,
    )
)
_TENS = dict(
    zip(
        ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"],
        range(20, 100, 10),
        strict=True,
    )
)
_UNITS = "|".join(word for word, value in _SMALL.items() if 0 < value < 10)
_NUMBER = (
    rf"(?:[0-9]{{1,3}}(?:,[0-9]{{3}})+|[0-9]+)(?:\.[0-9]+)?|"
    rf"(?:{'|'.join(_TENS)})(?:[ \u2010\u2011-]+(?:{_UNITS}))?|{'|'.join(_SMALL)}"
)
_DURATION = r"minutes?|hours?|days?|weeks?|months?|years?"
_COMPARISONS: dict[str, Comparison] = {
    "no more than": "le",
    "not more than": "le",
    "not exceeding": "le",
    "does not exceed": "le",
    "at most": "le",
    "up to": "le",
    "may extend to": "le",
    "more than": "gt",
    "exceeding": "gt",
    "exceeds": "gt",
    "less than": "lt",
    "fewer than": "lt",
    "no less than": "ge",
    "not less than": "ge",
    "at least": "ge",
    "exactly": "eq",
    "equal to": "eq",
}
_BOUNDS = "|".join(phrase.replace(" ", r"\s+") for phrase in _COMPARISONS)
_MEASURE = re.compile(
    rf"(?<![\w.,/$+−–—-])(?:(?P<bound>{_BOUNDS})\s+)?"
    rf"(?P<currency>\$)?(?P<value>{_NUMBER})\b"
    r"(?:\s+(?P<suffix>or\s+(?:more|less))\b(?!\s+than\b))?"
    rf"(?:\s+(?:(?P<qualifier>working|business|calendar|consecutive|continuous)\s+)?"
    rf"(?P<unit>{_DURATION}|persons?|people)\b)?",
    re.IGNORECASE,
)
_PERIOD = re.compile(
    rf"\s+(?P<phrase>(?P<kind>in|per)\s+"
    rf"(?:(?P<continuous>any\s+continuous\s+period\s+of)\s+)?"
    rf"(?:any\s+)?(?:(?P<value>a|an|{_NUMBER})\s+)?"
    rf"(?P<unit>{_DURATION})\b)",
    re.IGNORECASE,
)
_COMPLEX_NUMBER = re.compile(
    rf"(?:\b(?:hundred|thousand|million|billion)(?:\s+and)?|\b(?:point|minus|negative)|"
    rf"\b(?:{_NUMBER})\s*(?:to|or|[–—-])|[+−-][^\S\r\n]+)\s*$",
    re.IGNORECASE,
)
_TERM = (
    rf"(?:\s+for\s+(?:life|(?:a\s+term\s+(?:which\s+)?)?"
    rf"(?:(?:of|may\s+extend\s+to|not\s+exceeding|up\s+to|no\s+more\s+than)\s+)?"
    rf"(?:{_NUMBER})\s+(?:{_DURATION})))?"
)
_FINE_AMOUNT = (
    rf"(?:\s+(?:of|which\s+may\s+extend\s+to|not\s+exceeding|up\s+to)\s+"
    rf"\$(?:{_NUMBER}))?"
)
_SANCTION = rf"(?:(?:imprisonment|jail){_TERM}|(?:a\s+)?fine{_FINE_AMOUNT})"
_PENALTY = re.compile(
    rf"\b(?:shall\s+be\s+punished\s+with|is\s+liable\s+on\s+conviction\s+to)\s+"
    rf"(?P<first>{_SANCTION})\b"
    rf"(?:(?:\s*,\s*|\s+)(?P<join>or|and)\s+(?:with\s+)?(?P<second>{_SANCTION})\b"
    r"(?P<both>(?:\s*,\s*|\s+)or\s+(?:with\s+)?both\b)?)?"
    r"(?=\s*(?:[.!?](?!\d)|$))",
    re.IGNORECASE,
)
_PENALTY_GLUE = re.compile(rb"[,\s]*(?:with[,\s]*)?", re.IGNORECASE)


def source_offsets(text: str) -> list[int]:
    return list(accumulate((len(char.encode("utf-8")) for char in text), initial=0))


def _value(wording: str) -> Decimal | None:
    wording = wording.lower()
    if wording[0].isascii() and wording[0].isdigit():
        digits = wording.replace(",", "")
        whole, _, decimal = digits.partition(".")
        if len(whole) + len(decimal) > 18 or len(decimal) > 9:
            return None
        return Decimal(digits)
    first, *rest = re.split(r"[\s\u2010\u2011-]+", wording)
    if first in _SMALL:
        return Decimal(_SMALL[first])
    return Decimal(_TENS[first] + (_SMALL[rest[0]] if rest else 0))


def _period(
    text: str, end: int, source_id: str, offsets: list[int]
) -> TimeWindow | None:
    match = _PERIOD.match(text, end)
    if match is None:
        return None
    wording = match["kind"].lower()
    if not match["value"] and wording == "in":
        return None
    spelling = (match["value"] or "a").lower()
    value = Decimal(1) if spelling in ("a", "an") else _value(spelling)
    if value is None:
        return None
    return TimeWindow(
        value=value,
        unit=cast(DurationUnit, match["unit"].lower().removesuffix("s")),
        wording="continuous" if match["continuous"] else cast(WindowWording, wording),
        anchor=Anchor(
            source_id=source_id,
            start=offsets[match.start("phrase")],
            end=offsets[match.end()],
        ),
    )


def infer_quantities(
    nodes: tuple[Node, ...], sources: dict[str, bytes]
) -> tuple[Quantity, ...]:
    by_source: dict[str, list[tuple[str, Anchor]]] = {}
    for node in nodes:
        if isinstance(node, Definition):
            anchors = node.meaning
        elif isinstance(node, (Atom, Effect, ExceptionModifier)):
            anchors = node.anchors
        else:
            continue
        for anchor in anchors:
            by_source.setdefault(anchor.source_id, []).append((node.id, anchor))

    result: list[Quantity] = []
    for source_id, raw in sources.items():
        if source_id not in by_source:
            continue
        text = raw.decode("utf-8")
        offsets = source_offsets(text)
        consumed = 0
        for match in _MEASURE.finditer(text):
            if offsets[match.start()] < consumed:
                continue
            if not any(match[name] for name in ("unit", "currency", "bound", "suffix")):
                continue
            if match["bound"] and match["suffix"]:
                continue
            if _COMPLEX_NUMBER.search(text[max(0, match.start() - 64) : match.start()]):
                continue
            value = _value(match["value"])
            if value is None:
                continue
            comparison: Comparison | None = None
            if match["bound"]:
                comparison = _COMPARISONS[" ".join(match["bound"].lower().split())]
            elif match["suffix"]:
                comparison = "ge" if match["suffix"].lower().endswith("more") else "le"
            unit = (match["unit"] or "number").lower().removesuffix("s")
            if unit == "people":
                unit = "person"
            if match["currency"]:
                unit = "dollar"
            period = _period(text, match.end(), source_id, offsets)
            span = Anchor(
                source_id=source_id,
                start=offsets[match.start()],
                end=period.anchor.end if period else offsets[match.end()],
            )
            owners = dict.fromkeys(
                owner
                for owner, anchor in by_source[source_id]
                if anchor.start <= span.start and span.end <= anchor.end
            )
            for owner in owners:
                if len(result) == MAX_FACTS_PER_KIND:
                    raise CompilerError(
                        Diagnostic("RESOURCE_LIMIT", "Too many quantity annotations.")
                    )
                result.append(
                    Quantity(
                        owner=owner,
                        anchor=span,
                        value=value,
                        unit=cast(QuantityUnit, unit),
                        comparison=comparison,
                        unit_qualifier=(
                            cast(UnitQualifier, match["qualifier"].lower())
                            if match["qualifier"]
                            else None
                        ),
                        period=period,
                    )
                )
                consumed = span.end
    return tuple(result)


def _effect_spans(
    anchors: tuple[Anchor, ...], raw: bytes, source_id: str
) -> list[tuple[int, int]]:
    ranges = sorted((a.start, a.end) for a in anchors if a.source_id == source_id)
    spans: list[tuple[int, int]] = []
    for start, end in ranges:
        if spans:
            left, right = spans[-1]
            if start <= right or _PENALTY_GLUE.fullmatch(raw[right:start]):
                spans[-1] = (left, max(right, end))
                continue
        spans.append((start, end))
    return spans


def infer_penalties(
    nodes: tuple[Node, ...], sources: dict[str, bytes], quantities: tuple[Quantity, ...]
) -> tuple[Penalty, ...]:
    result: list[Penalty] = []
    effects = [
        node for node in nodes if isinstance(node, Effect) and node.mode != "prohibit"
    ]
    for source_id, raw in sources.items():
        owned = [
            (node.id, span)
            for node in effects
            for span in _effect_spans(node.anchors, raw, source_id)
        ]
        if not owned:
            continue
        text = raw.decode("utf-8")
        offsets = source_offsets(text)
        for match in _PENALTY.finditer(text):
            join = (match["join"] or "").lower()
            if (join == "or" and not match["both"]) or (
                join == "and" and match["both"]
            ):
                continue
            anchor = Anchor(
                source_id=source_id,
                start=offsets[match.start()],
                end=offsets[match.end()],
            )
            for owner, (start, end) in owned:
                if not (start <= anchor.start <= anchor.end <= end):
                    continue
                sanctions: list[Sanction] = []
                for group in ("first", "second"):
                    if not match[group]:
                        continue
                    wording = match[group].lower()
                    kind: Literal["fine", "imprisonment"] = (
                        "fine"
                        if wording.startswith(("fine", "a fine"))
                        else "imprisonment"
                    )
                    part = Anchor(
                        source_id=source_id,
                        start=offsets[match.start(group)],
                        end=offsets[match.end(group)],
                    )
                    values = [
                        q.anchor
                        for q in quantities
                        if q.owner == owner
                        and q.anchor.source_id == source_id
                        and part.start <= q.anchor.start <= q.anchor.end <= part.end
                    ]
                    sanctions.append(
                        Sanction(
                            kind=kind,
                            anchor=part,
                            quantity_anchor=values[0] if len(values) == 1 else None,
                            life=wording.split()[-1] == "life",
                        )
                    )
                if len({sanction.kind for sanction in sanctions}) != len(sanctions):
                    continue
                if len(result) == MAX_FACTS_PER_KIND:
                    raise CompilerError(
                        Diagnostic("RESOURCE_LIMIT", "Too many penalty annotations.")
                    )
                result.append(
                    Penalty(
                        owner=owner,
                        anchor=anchor,
                        sanctions=tuple(sanctions),
                        choice="one_or_both"
                        if join == "or"
                        else "both_required"
                        if join
                        else "single",
                    )
                )
    return tuple(result)


def enrich(artifact: Artifact | EnrichedArtifact) -> EnrichedArtifact:
    sources = {source.id: source.original_bytes() for source in artifact.sources}
    quantities = infer_quantities(artifact.nodes, sources)
    return EnrichedArtifact(
        schema_version=ENRICHED_SCHEMA_VERSION,
        sources=artifact.sources,
        status=artifact.status,
        roots=artifact.roots,
        nodes=artifact.nodes,
        quantities=quantities,
        penalties=infer_penalties(artifact.nodes, sources, quantities),
    )
