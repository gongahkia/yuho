"""Deterministic structured annotations within already-grounded clauses."""

import re
from decimal import Decimal
from itertools import accumulate
from typing import Literal, cast

from .ast import (
    ALTERNATIVE_ENRICHED_SCHEMA_VERSION,
    BRANCHED_ENRICHED_SCHEMA_VERSION,
    CANING_SENTENCE_SCHEMA_VERSION,
    CONDITIONAL_LIST_SANCTION_SCHEMA_VERSION,
    ENRICHED_SANCTION_GROUP_SCHEMA_VERSION,
    ENRICHED_SCHEMA_VERSION,
    ENRICHED_TEMPORAL_SCHEMA_VERSION,
    EXTENDED_ENRICHED_SCHEMA_VERSION,
    INLINE_SANCTION_SCHEMA_VERSION,
    INTERRUPTED_ENRICHED_SCHEMA_VERSION,
    LETTERED_ENRICHED_SCHEMA_VERSION,
    SCOPED_ENRICHED_SCHEMA_VERSION,
    SHARED_CANING_SCHEMA_VERSION,
    STATUTORY_PENALTY_SCHEMA_VERSION,
    All,
    Any,
    Artifact,
    Atom,
    Comparison,
    Conditional,
    ConditionalSanction,
    Definition,
    DurationUnit,
    Effect,
    EnrichedArtifact,
    ExceptionModifier,
    Node,
    Penalty,
    Qualified,
    Quantity,
    QuantityUnit,
    Sanction,
    SanctionGroup,
    TemporalModifier,
    TimeWindow,
    UnitQualifier,
    WindowWording,
)
from .diagnostics import CompilerError, Diagnostic
from .review_parser import (
    COMPARISON_KEYWORDS,
    GROUP_KEYWORDS,
    REVIEW_SOURCE_ID,
    ReviewConditional,
    ReviewLine,
    ReviewNode,
    parse_review,
    split_source_references,
)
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
_V2_COMPARISONS: dict[str, Comparison] = {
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
_COMPARISONS: dict[str, Comparison] = _V2_COMPARISONS | {
    "not exceed": "le",
    "do not exceed": "le",
}


def _measure_pattern(
    comparisons: dict[str, Comparison], compound_marks: str = "", extra_units: str = ""
) -> re.Pattern[str]:
    bounds = "|".join(phrase.replace(" ", r"\s+") for phrase in comparisons)
    return re.compile(
        rf"(?<![\w.,/$+−–—{compound_marks}-])(?:(?P<bound>{bounds})\s+)?"
        rf"(?P<currency>\$)?(?P<value>{_NUMBER})\b"
        r"(?:\s+(?P<suffix>or\s+(?:more|less))\b(?!\s+than\b))?"
        rf"(?:\s+(?:(?P<qualifier>working|business|calendar|consecutive|continuous)\s+)?"
        rf"(?P<unit>{_DURATION}|persons?|people{extra_units})\b)?",
        re.IGNORECASE,
    )


_LEGACY_MEASURE = _measure_pattern(_V2_COMPARISONS)
_MEASURE = _measure_pattern(_COMPARISONS, "⁄‐‑")
_EXTENDED_MEASURE = _measure_pattern(_COMPARISONS, "⁄‐‑", "|strokes?")
_UNSUPPORTED_MEASURE_TAIL = re.compile(
    r"[‐‑–—-](?=\w)|[^\S\r\n]*(?:[%％‰]|[/⁄][^\S\r\n]*\d)"
    r"|[^\S\r\n]+(?:per[^\S\r\n]+cent(?:um)?|percent|half|halves|quarters?|"
    r"thirds?|fourths?|fifths?|sixths?|sevenths?|eighths?|ninths?|tenths?)\b",
    re.IGNORECASE,
)
_FRACTION_PREFIX = re.compile(r"\d[^\S\r\n]*[/⁄][^\S\r\n]*$")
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
_SANCTIONS = (
    rf"(?P<first>{_SANCTION})\b"
    rf"(?:(?:\s*,\s*|\s+)(?P<join>or|and)\s+(?:with\s+)?(?P<second>{_SANCTION})\b"
    r"(?P<both>(?:\s*,\s*|\s+)or\s+(?:with\s+)?both\b)?)?"
)
_INLINE_THAT_TERM = (
    r"(?P<first>imprisonment\s+for\s+a\s+term\s+that\s+may\s+extend\s+to\s+"
    rf"(?:{_NUMBER})\s+(?:{_DURATION}))"
)
_PENALTY_WORDING = (
    r"\b(?:shall\s+be\s+punished\s+with|is\s+liable\s+on\s+conviction\s+to)\s+"
    + _SANCTIONS
)
LETTERED_PENALTY = rf"be\s+punished\s+with\s+{_SANCTIONS}"
PENALTY_CATEGORY = r"in\s+the\s+case\s+of\s+an\s+individual|in\s+any\s+other\s+case"
_PENALTY = re.compile(_PENALTY_WORDING + r"(?=\s*(?:[.!?](?!\d)|$))", re.IGNORECASE)
_THAT_TERM = re.compile(r"\bfor\s+a\s+term\s+that\s+may\s+extend\s+to\b", re.I)
_PENALTY_WITH_THAT_TERM = re.compile(
    _PENALTY_WORDING.replace(
        r"(?:which\s+)?", r"(?:(?:which|that(?=\s+may\s+extend\s+to\b))\s+)?"
    ),
    re.I,
)
_EXTENDED_PENALTY = re.compile(
    _PENALTY_WORDING
    + r"(?=\s*(?:[.!?](?!\d)|$|,?\s+and\s+shall\s+also\s+(?:be\s+liable\s+to|be\s+punished\s+with)\b))",
    re.IGNORECASE,
)
_IMPRISONMENT_RANGE = re.compile(
    rf"shall\s+be\s+punished\s+with\s+(?P<sanction>imprisonment\s+for\s+a\s+term\s+of\s+"
    rf"not\s+less\s+than\s+(?P<lower>{_NUMBER})\s+(?P<from_unit>{_DURATION})\s+and\s+"
    rf"not\s+more\s+than\s+(?P<upper>{_NUMBER})\s+(?P<to_unit>{_DURATION}))",
    re.IGNORECASE,
)
_CANING = rf"caning(?:\s+with\s+not\s+less\s+than\s+(?P<strokes>{_NUMBER})\s+strokes?)?"
_ADDITIONAL_SANCTION = re.compile(
    rf"shall\s+also\s+(?P<mode>be\s+liable\s+to|be\s+punished\s+with)\s+"
    rf"(?P<sanction>{_CANING}|(?:a\s+)?fine{_FINE_AMOUNT})",
    re.IGNORECASE,
)
_SHARED_CANING = re.compile(rf"with\s+(?P<sanction>{_CANING})", re.I)
_CANING_SENTENCE = re.compile(
    rf"shall\s+be\s+punished\s+with\s+(?P<sanction>{_CANING})", re.I
)
_LIFE_OR_TERM_SANCTIONS = (
    r"(?P<life>imprisonment\s+for\s+life),?\s+or\s+(?:with\s+)?"
    r"(?P<term>(?:imprisonment\s+)?for\s+a\s+term\s+(?:which\s+may\s+extend\s+to|"
    rf"not\s+exceeding)\s+(?P<maximum>{_NUMBER})\s+(?:{_DURATION}))"
)
LIFE_OR_TERM = (
    r"shall\s+be\s+punished\s+(?:at\s+the\s+discretion\s+of\s+the\s+court\s+)?with\s+"
    + _LIFE_OR_TERM_SANCTIONS
)
_NON_LIFE = (
    r"(?:he|she|the\s+person)\s+is\s+not\s+sentenced\s+to\s+imprisonment\s+for\s+life"
)
NON_LIFE_CONDITION = rf"if\s+{_NON_LIFE}"
CONDITIONAL_FINE = rf"also\s+be\s+liable\s+to\s+(?P<fine>(?:a\s+)?fine{_FINE_AMOUNT})"
ADDITIONAL_SANCTION_CHOICE = re.compile(
    rf"\bshall\s+also\s+be\s+liable\s+to\s+(?:"
    rf"(?P<fine_first>(?:a\s+)?fine{_FINE_AMOUNT})\s+or\s+to\s+(?P<caning_second>caning)"
    rf"|(?P<caning_first>caning)\s+or\s+(?P<condition>(?P<cue>if)\s+{_NON_LIFE}),?\s+"
    rf"liable\s+to\s+(?P<fine_second>(?:a\s+)?fine{_FINE_AMOUNT}))\b",
    re.I,
)
_PENALTY_GLUE = re.compile(rb"[,\s]*(?:with[,\s]*)?", re.IGNORECASE)
_REVIEW_PENALTY_LEAD = re.compile(
    r".+\b(?:is\s+(?:also\s+)?liable(?:\s+on\s+conviction)?\s+to|"
    r"shall\s+be\s+punished\s+with)\s*:?",
    re.IGNORECASE,
)
_SANCTION_HEADING = re.compile(
    r"(?:imprisonment|jail)(?:\s+for\s+a\s+term)?|(?:a\s+)?fine(?:\s+of)?",
    re.IGNORECASE,
)
_INLINE_SANCTION = re.compile(_SANCTION, re.IGNORECASE)
_DURATION_UNIT = re.compile(_DURATION)
_REVIEW_JOIN = re.compile(rb"(?m)^ +(?:AND|OR) *\r?$")


def is_penalty_glue(gap: bytes) -> bool:
    return _PENALTY_GLUE.fullmatch(gap) is not None


def has_penalty_wording(text: str) -> bool:
    return _PENALTY.search(text) is not None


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


def _review_cue(effect: Effect, source_id: str, raw: bytes) -> Anchor | None:
    if source_id != REVIEW_SOURCE_ID or len(effect.anchors) not in (2, 3):
        return None
    cue = effect.anchors[0]
    if all(anchor.source_id == source_id for anchor in effect.anchors) and (
        raw[cue.start : cue.end].rstrip(b" ") == effect.mode.upper().encode()
    ):
        return cue
    return None


def _indented_number(text: str, start: int, end: int) -> bool:
    line_start = text.rfind("\n", 0, start) + 1
    if line_start == start or text[line_start:start].strip(" "):
        return False
    line_end = text.find("\n", end)
    if text[end : line_end if line_end >= 0 else len(text)].strip():
        return False
    previous_end = line_start
    while previous_end and text[previous_end - 1] in "\r\n \t":
        previous_end -= 1
    if not previous_end:
        return False
    previous_start = text.rfind("\n", 0, previous_end) + 1
    first_character = previous_start
    while first_character < previous_end and text[first_character] == " ":
        first_character += 1
    return start - line_start > first_character - previous_start


def infer_quantities(
    nodes: tuple[Node, ...],
    sources: dict[str, bytes],
    *,
    legacy: bool = False,
    extended: bool = False,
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
        review = any(
            isinstance(node, Effect) and _review_cue(node, source_id, raw)
            for node in nodes
        )
        consumed = 0
        measures = (
            _LEGACY_MEASURE if legacy else _EXTENDED_MEASURE if extended else _MEASURE
        )
        for match in measures.finditer(text):
            if offsets[match.start()] < consumed:
                continue
            if not legacy and (
                _UNSUPPORTED_MEASURE_TAIL.match(text, match.end("value"))
                or _FRACTION_PREFIX.search(
                    text[max(0, match.start() - 64) : match.start()]
                )
            ):
                continue
            if not any(match[name] for name in ("unit", "currency", "bound", "suffix")):
                if not review or not _indented_number(text, match.start(), match.end()):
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
            if start <= right or is_penalty_glue(raw[right:start]):
                spans[-1] = (left, max(right, end))
                continue
        spans.append((start, end))
    return spans


def _sanction_kind(wording: str) -> Literal["fine", "imprisonment", "caning"]:
    if wording.startswith("caning"):
        return "caning"
    return "fine" if wording.startswith(("fine", "a fine")) else "imprisonment"


def _penalty_choice(
    match: re.Match[str],
) -> Literal["single", "both_required", "one_or_both"] | None:
    join = (match["join"] or "").lower()
    if (join == "or" and not match["both"]) or (join == "and" and match["both"]):
        return None
    return "one_or_both" if join == "or" else "both_required" if join else "single"


def _complete_penalty_choice(
    match: re.Match[str] | None,
) -> Literal["single", "both_required", "one_or_both"] | None:
    if match is None or (
        match["second"]
        and _sanction_kind(match["first"].lower())
        == _sanction_kind(match["second"].lower())
    ):
        return None
    return _penalty_choice(match)


def is_complete_penalty_effect(wording: str, *, that_term: bool = False) -> bool:
    pattern = _PENALTY_WITH_THAT_TERM if that_term else _PENALTY
    return (
        _complete_penalty_choice(pattern.fullmatch(wording.removesuffix(".")))
        is not None
    )


def match_imprisonment_range(wording: str) -> re.Match[str] | None:
    match = _IMPRISONMENT_RANGE.fullmatch(wording)
    if match is None:
        return None
    lower, upper = _value(match["lower"]), _value(match["upper"])
    if (
        lower is None
        or upper is None
        or not 0 < lower <= upper
        or match["from_unit"].lower().removesuffix("s")
        != match["to_unit"].lower().removesuffix("s")
    ):
        return None
    return match


def _match_with_strokes(pattern: re.Pattern[str], wording: str) -> re.Match[str] | None:
    match = pattern.fullmatch(wording)
    if match is not None and match["strokes"]:
        strokes = _value(match["strokes"])
        if strokes is None or strokes <= 0 or strokes != strokes.to_integral_value():
            return None
    return match


def match_additional_sanction(wording: str) -> re.Match[str] | None:
    return _match_with_strokes(_ADDITIONAL_SANCTION, wording)


def match_life_or_term(wording: str) -> re.Match[str] | None:
    match = re.fullmatch(LIFE_OR_TERM, wording, re.I)
    if match is None:
        return None
    maximum = _value(match["maximum"])
    return match if maximum is not None and maximum > 0 else None


def _sanction(wording: str, part: Anchor, quantities: tuple[Quantity, ...]) -> Sanction:
    return Sanction(
        kind=_sanction_kind(wording),
        anchor=part,
        quantity_anchor=quantities[0].anchor if len(quantities) == 1 else None,
        life=wording.split()[-1] == "life",
    )


def _quantities_in(
    owner: str, span: Anchor, quantities: tuple[Quantity, ...]
) -> tuple[Quantity, ...]:
    return tuple(
        quantity
        for quantity in quantities
        if quantity.owner == owner
        and quantity.anchor.source_id == span.source_id
        and span.start <= quantity.anchor.start <= quantity.anchor.end <= span.end
    )


def _review_sanction(
    line: ReviewLine,
    owner: str,
    raw: bytes,
    quantities: tuple[Quantity, ...],
) -> Sanction | None:
    spelling = line.text.strip().removesuffix(".").lower()
    if line.keyword is not None:
        return None
    if not line.children:
        if _INLINE_SANCTION.fullmatch(spelling):
            return _sanction(
                spelling, line.anchor, _quantities_in(owner, line.anchor, quantities)
            )
        return None
    if not _SANCTION_HEADING.fullmatch(spelling):
        return None
    first, *more = line.children
    bounds = [first]
    for item in more:
        if (
            not isinstance(item, ReviewLine)
            or item.keyword != "AND"
            or len(item.children) != 1
        ):
            return None
        bounds.append(item.children[0])

    amounts = []
    is_fine = spelling.startswith(("fine", "a fine"))
    for bound in bounds:
        if not isinstance(bound, ReviewLine):
            return None
        if bound.keyword in COMPARISON_KEYWORDS and len(bound.children) == 1:
            value = bound.children[0]
        elif bound.keyword is None and len(bounds) == 1:
            value = bound
        else:
            return None
        if (
            not isinstance(value, ReviewLine)
            or value.keyword is not None
            or value.children
        ):
            return None
        end = value.anchor.end
        part = Anchor(
            source_id=line.anchor.source_id, start=bound.anchor.start, end=end
        )
        values = _quantities_in(owner, part, quantities)
        if len(values) != 1:
            return None
        (quantity,) = values
        if quantity.anchor.start != part.start or raw[quantity.anchor.end : end].strip(
            b" \t."
        ):
            return None
        if is_fine:
            if quantity.unit != "dollar":
                return None
        elif not _DURATION_UNIT.fullmatch(quantity.unit):
            return None
        amounts.append(quantity)
    return _sanction(
        spelling,
        Anchor(source_id=line.anchor.source_id, start=line.anchor.start, end=end),
        tuple(amounts),
    )


def _review_choice_body(line: ReviewLine) -> tuple[ReviewNode, ...]:
    body, _ = split_source_references(line.children)
    if len(body) == 1:
        (first,) = body
        if (
            isinstance(first, ReviewLine)
            and first.children
            and _REVIEW_PENALTY_LEAD.fullmatch(first.text.strip())
        ):
            return first.children
    return body


def review_penalty_group(line: ReviewLine) -> ReviewLine | None:
    body = _review_choice_body(line)
    if len(body) == 1:
        (group,) = body
        if isinstance(group, ReviewLine) and group.keyword in GROUP_KEYWORDS:
            return group
    return None


def _review_group_penalty(
    effect: Effect,
    line: ReviewLine,
    group: ReviewLine,
    start: int,
    raw: bytes,
    quantities: tuple[Quantity, ...],
) -> Penalty | None:
    if len(group.children) != 2:
        return None
    sanctions = []
    for child in group.children:
        if not isinstance(child, ReviewLine):
            return None
        sanction = _review_sanction(child, effect.id, raw, quantities)
        if sanction is None:
            return None
        sanctions.append(sanction)
    first, second = sanctions
    if first.kind == second.kind:
        return None
    span = Anchor(source_id=line.anchor.source_id, start=start, end=second.anchor.end)
    if effect.anchors != (line.anchor, span, group.anchor):
        return None
    return Penalty(
        owner=effect.id,
        anchor=span,
        choice="one_or_both" if group.keyword == "ANY" else "both_required",
        sanctions=(first, second),
    )


def _review_penalty(
    effect: Effect,
    line: ReviewLine,
    raw: bytes,
    quantities: tuple[Quantity, ...],
) -> Penalty | None:
    head = line.children[0]
    if not isinstance(head, ReviewLine):
        return None
    start = head.anchor.start
    if group := review_penalty_group(line):
        return _review_group_penalty(effect, line, group, start, raw, quantities)
    body = _review_choice_body(line)
    if not body:
        return None
    first, *joins = body
    if not isinstance(first, ReviewLine):
        return None
    sanction = _review_sanction(first, effect.id, raw, quantities)
    if sanction is None:
        return None
    sanctions: tuple[Sanction, ...] = (sanction,)
    choice: Literal["single", "both_required", "one_or_both"] = "single"
    end = sanction.anchor.end
    if joins:
        second, *extra = joins
        if not isinstance(second, ReviewLine) or len(second.children) != 1:
            return None
        (option,) = second.children
        if not isinstance(option, ReviewLine):
            return None
        other = _review_sanction(option, effect.id, raw, quantities)
        if other is None or sanction.kind == other.kind:
            return None
        sanctions += (other,)
        if second.keyword == "AND" and not extra:
            choice = "both_required"
            end = other.anchor.end
        elif second.keyword == "OR" and len(extra) == 1:
            (both,) = extra
            if (
                not isinstance(both, ReviewLine)
                or both.keyword != "OR"
                or len(both.children) != 1
            ):
                return None
            (wording,) = both.children
            if (
                not isinstance(wording, ReviewLine)
                or wording.children
                or wording.text.strip().removesuffix(".").lower()
                not in {"both", "both sanctions"}
            ):
                return None
            choice = "one_or_both"
            end = wording.anchor.end
        else:
            return None
    span = Anchor(source_id=line.anchor.source_id, start=start, end=end)
    if effect.anchors != (line.anchor, span):
        return None
    return Penalty(owner=effect.id, anchor=span, choice=choice, sanctions=sanctions)


def _review_penalties(
    effects: list[Effect],
    source_id: str,
    raw: bytes,
    quantities: tuple[Quantity, ...],
) -> dict[str, Penalty | None]:
    # A separately cited group cue distinguishes explicit groups from older
    # artifacts where those words appeared as ordinary prose.
    owners: dict[Anchor, list[Effect]] = {}
    explicit_groups = False
    for effect in effects:
        if cue := _review_cue(effect, source_id, raw):
            owners.setdefault(cue, []).append(effect)
            explicit_groups |= len(effect.anchors) == 3
    if not owners:
        return {}
    try:
        syntax = parse_review(raw, explicit_groups=explicit_groups)
    except CompilerError:
        return {}
    if syntax.source.id != source_id:
        return {}
    pending = list(reversed(syntax.roots))
    penalties: dict[str, Penalty | None] = {}
    while pending:
        node = pending.pop()
        if isinstance(node, ReviewConditional):
            if node.otherwise:
                pending.append(node.otherwise)
            pending.extend((node.then, node.condition))
            continue
        if node.children:
            for effect in owners.get(node.anchor, []):
                penalty = _review_penalty(effect, node, raw, quantities)
                body = effect.anchors[1]
                # A prose match must not turn one branch of an authored
                # conjunction or alternative into a standalone penalty.
                if (
                    len(effect.anchors) == 3
                    or penalty is not None
                    or _REVIEW_JOIN.search(raw[body.start : body.end])
                ):
                    penalties[effect.id] = penalty
            pending.extend(reversed(node.children))
    return penalties


def _scoped_penalties(
    nodes: tuple[Node, ...],
    sources: dict[str, bytes],
    quantities: tuple[Quantity, ...],
    *,
    later_labels: bool = False,
    interrupted: bool = False,
) -> list[Penalty]:
    by_id = {node.id: node for node in nodes}
    guards: dict[str, set[Anchor]] = {}
    conditions: dict[str, set[Anchor]] = {}
    for node in nodes:
        if isinstance(node, Conditional) and isinstance(
            guard := by_id[node.condition.to], All
        ):
            direct = {
                anchor
                for member in guard.members
                if isinstance(test := by_id[member.to], Atom)
                and member.anchors == test.anchors
                for anchor in test.anchors
            }
            scoped = set(node.condition.anchors)
            guards[node.then.to] = direct & scoped
            if interrupted:
                # the interruption can sit in the shared predicate inside the
                # category guard, but an alternative is not a prerequisite
                evidence = direct.copy()
                members = list(guard.members)
                while members:
                    member = members.pop()
                    test = by_id[member.to]
                    if member.anchors != test.anchors:
                        continue
                    if isinstance(test, Atom):
                        evidence.update(test.anchors)
                    elif isinstance(test, All):
                        members.extend(test.members)
                conditions[node.then.to] = evidence & scoped

    result = []
    for node in nodes:
        if not isinstance(node, Effect):
            continue
        if len(node.anchors) == 1 and node.mode == "require":
            (phrase,) = node.anchors
            raw = sources[phrase.source_id]
            wording = raw[phrase.start : phrase.end].decode()
            if match := match_life_or_term(wording):
                result.append(
                    _matched_penalty(
                        node.id, phrase, match, ("life", "term"), "one_of", quantities
                    )
                )
        elif len(node.anchors) == 2 and node.mode == "require":
            if penalty := _lettered_penalty(
                node,
                sources,
                guards.get(node.id, set()),
                quantities,
                later_labels=later_labels,
                conditions=conditions.get(node.id, set()),
            ):
                result.append(penalty)
        elif len(node.anchors) == 2 and node.mode == "state":
            modal, phrase = node.anchors
            if modal.source_id != phrase.source_id or modal.end >= phrase.start:
                continue
            raw = sources[phrase.source_id]
            if raw[modal.start : modal.end].lower() != b"shall":
                continue
            gap = raw[modal.end : phrase.start].decode()
            condition = re.fullmatch(rf",\s*({NON_LIFE_CONDITION}),\s*", gap, re.I)
            if condition is None:
                continue
            criterion = Anchor(
                source_id=phrase.source_id,
                start=modal.end + len(gap[: condition.start(1)].encode()),
                end=modal.end + len(gap[: condition.end(1)].encode()),
            )
            if criterion not in guards.get(node.id, ()):
                continue
            if match := re.fullmatch(
                CONDITIONAL_FINE, raw[phrase.start : phrase.end].decode(), re.I
            ):
                penalty = _matched_penalty(
                    node.id, phrase, match, ("fine",), "single", quantities
                )
                result.append(
                    penalty.model_copy(
                        update={
                            "anchor": Anchor(
                                source_id=phrase.source_id,
                                start=modal.start,
                                end=phrase.end,
                            )
                        }
                    )
                )
    return result


def _lettered_penalty(
    effect: Effect,
    sources: dict[str, bytes],
    guards: set[Anchor],
    quantities: tuple[Quantity, ...],
    *,
    later_labels: bool = False,
    conditions: set[Anchor] | None = None,
) -> Penalty | None:
    modal, phrase = effect.anchors
    if modal.source_id != phrase.source_id or not guards or modal.end >= phrase.start:
        return None
    raw = sources[phrase.source_id]
    modal_wording = raw[modal.start : modal.end].decode()
    gap_start = modal.end
    gap = raw[gap_start : phrase.start].decode()
    if not re.fullmatch(r"shall\s*[—–:]", modal_wording, re.I):
        if not conditions or modal_wording.casefold() != "shall":
            return None
        opening = re.match(
            r",[^\S\r\n]*(?P<test>(?:if|where)[^\S\r\n]+[^;\r\n]+?)"
            r"[^\S\r\n]*[—–:](?=\r?\n)",
            gap,
            re.I,
        )
        if opening is None:
            return None
        condition = Anchor(
            source_id=phrase.source_id,
            start=gap_start + len(gap[: opening.start("test")].encode()),
            end=gap_start + len(gap[: opening.end("test")].encode()),
        )
        if condition not in conditions:
            return None
        gap_start += len(gap[: opening.end()].encode())
        gap = gap[opening.end() :]
    first = r"[a-y]" if later_labels else "a"
    second = r"[b-z]" if later_labels else "b"
    category = re.fullmatch(
        rf"\r?\n(?P<indent>[ \t]*)\((?P<label>{first})\)[^\S\r\n]+"
        r"(?:(?P<individual>in\s+the\s+case\s+of\s+an\s+individual),[^\S\r\n]+|"
        r"in\s+the\s+case\s+of\s+an\s+individual,[^\r\n]+;[^\S\r\n]+or[^\S\r\n]*"
        rf"\r?\n(?P=indent)\((?P<next>{second})\)[^\S\r\n]+(?P<other>in\s+any\s+other\s+case),[^\S\r\n]+)",
        gap,
        re.I,
    )
    if category is None or (
        category["next"]
        and ord(category["next"].lower()) != ord(category["label"].lower()) + 1
    ):
        return None
    group = "individual" if category["individual"] is not None else "other"
    criterion = Anchor(
        source_id=phrase.source_id,
        start=gap_start + len(gap[: category.start(group)].encode()),
        end=gap_start + len(gap[: category.end(group)].encode()),
    )
    if criterion not in guards:
        return None
    match = re.fullmatch(
        LETTERED_PENALTY, raw[phrase.start : phrase.end].decode(), re.I
    )
    if match is None or (choice := _penalty_choice(match)) is None:
        return None
    if match["second"] and _sanction_kind(match["first"].lower()) == _sanction_kind(
        match["second"].lower()
    ):
        return None
    return _matched_penalty(
        effect.id, phrase, match, ("first", "second"), choice, quantities
    )


def _matched_penalty(
    owner: str,
    phrase: Anchor,
    match: re.Match[str],
    groups: tuple[str, ...],
    choice: Literal["single", "both_required", "one_or_both", "one_of"],
    quantities: tuple[Quantity, ...],
) -> Penalty:
    offsets = source_offsets(match[0])
    sanctions = []
    for name in groups:
        if match[name] is None:
            continue
        part = Anchor(
            source_id=phrase.source_id,
            start=phrase.start + offsets[match.start(name)],
            end=phrase.start + offsets[match.end(name)],
        )
        sanctions.append(
            _sanction(
                match[name].lower(), part, _quantities_in(owner, part, quantities)
            )
        )
    return Penalty(
        owner=owner, anchor=phrase, choice=choice, sanctions=tuple(sanctions)
    )


def _alternative_penalties(
    nodes: tuple[Node, ...],
    sources: dict[str, bytes],
    quantities: tuple[Quantity, ...],
) -> list[Penalty]:
    penalties = []
    for node in nodes:
        if (
            not isinstance(node, Effect)
            or node.mode != "state"
            or len(node.anchors) != 1
        ):
            continue
        (phrase,) = node.anchors
        wording = sources[phrase.source_id][phrase.start : phrase.end].decode()
        match = ADDITIONAL_SANCTION_CHOICE.fullmatch(wording)
        if match is None:
            continue
        if match["condition"] is None:
            penalty = _matched_penalty(
                node.id,
                phrase,
                match,
                ("fine_first", "caning_second"),
                "one_of",
                quantities,
            )
        else:
            penalty = _matched_penalty(
                node.id,
                phrase,
                match,
                ("caning_first", "fine_second"),
                "one_of",
                quantities,
            )
            offsets = source_offsets(wording)
            condition = Anchor(
                source_id=phrase.source_id,
                start=phrase.start + offsets[match.start("condition")],
                end=phrase.start + offsets[match.end("condition")],
            )
            caning, fine = penalty.sanctions
            penalty = penalty.model_copy(
                update={
                    "sanctions": (
                        caning,
                        ConditionalSanction(
                            kind=fine.kind,
                            anchor=fine.anchor,
                            quantity_anchor=fine.quantity_anchor,
                            condition_anchor=condition,
                        ),
                    )
                }
            )
        penalties.append(penalty)
    return penalties


def _qualified_penalty_switches(
    nodes: tuple[Node, ...],
    sources: dict[str, bytes],
    quantities: tuple[Quantity, ...],
) -> list[Penalty]:
    by_id = {node.id: node for node in nodes}
    rules = [node for node in nodes if isinstance(node, Conditional)]
    result = []
    for qualification in nodes:
        if (
            not isinstance(qualification, Qualified)
            or len(qualification.modifiers) != 1
            or not isinstance(ordinary := by_id[qualification.target.to], Conditional)
            or not isinstance(
                modifier := by_id[qualification.modifiers[0].to], ExceptionModifier
            )
            or modifier.target.to != ordinary.id
            or not isinstance(switch := by_id[modifier.condition.to], All)
            or switch.anchors != modifier.condition.anchors
            or len(switch.members) < 2
            or any(
                not isinstance(test := by_id[member.to], Atom)
                or test.anchors != member.anchors
                for member in switch.members
            )
            or not isinstance(effect := by_id[ordinary.then.to], Effect)
            or effect.mode != "require"
            or len(effect.anchors) != 1
            or ordinary.then.anchors != effect.anchors
        ):
            continue
        (primary,) = effect.anchors
        raw = sources[primary.source_id]
        wording = raw[primary.start : primary.end].decode()
        modal = re.match(r"shall\s+be\s+punished\b", wording, re.I)
        first = re.fullmatch(_PENALTY_WORDING, wording, re.I)
        if (
            first is None
            or modal is None
            or (basic_choice := _penalty_choice(first)) is None
            or (
                first["second"]
                and _sanction_kind(first["first"].lower())
                == _sanction_kind(first["second"].lower())
            )
        ):
            continue
        shared = Anchor(
            source_id=primary.source_id,
            start=primary.start,
            end=primary.start + len(modal[0].encode()),
        )
        matches = []
        for rule in rules:
            if (
                not isinstance(guard := by_id[rule.condition.to], All)
                or guard.anchors != rule.condition.anchors
                or tuple(link.anchors for link in guard.members[-len(switch.members) :])
                != tuple(link.anchors for link in switch.members)
                or any(
                    not isinstance(test := by_id[member.to], Atom)
                    or test.anchors != member.anchors
                    for member in guard.members[-len(switch.members) :]
                )
                or not isinstance(alternative := by_id[rule.then.to], Effect)
                or alternative.mode != "require"
                or alternative.anchors != rule.then.anchors
                or len(alternative.anchors) != 2
                or alternative.anchors[0] != shared
            ):
                continue
            phrase = alternative.anchors[1]
            if phrase.source_id != primary.source_id or phrase.start <= primary.end:
                continue
            gap = raw[primary.end : phrase.start].decode()
            separator = re.fullmatch(
                r";\s*(?P<cue>or,)\s*(?P<test>if\s+[^;]+),\s*", gap, re.I
            )
            if separator is None:
                continue
            offsets = source_offsets(gap)
            cue, criterion = (
                Anchor(
                    source_id=primary.source_id,
                    start=primary.end + offsets[separator.start(key)],
                    end=primary.end + offsets[separator.end(key)],
                )
                for key in ("cue", "test")
            )
            if qualification.anchors != (cue,) or switch.members[-1].anchors != (
                criterion,
            ):
                continue
            match = re.fullmatch(
                rf"with\s+{_SANCTIONS}", raw[phrase.start : phrase.end].decode(), re.I
            )
            if (
                match is not None
                and (choice := _penalty_choice(match)) is not None
                and (
                    not match["second"]
                    or _sanction_kind(match["first"].lower())
                    != _sanction_kind(match["second"].lower())
                )
            ):
                matches.append(
                    _matched_penalty(
                        alternative.id,
                        phrase,
                        match,
                        ("first", "second"),
                        choice,
                        quantities,
                    )
                )
        if len(matches) == 1:
            result.append(
                _matched_penalty(
                    effect.id,
                    primary,
                    first,
                    ("first", "second"),
                    basic_choice,
                    quantities,
                )
            )
            result.extend(matches)
    return result


def _inline_condition_spans(rule: Conditional, by_id: dict[str, Node]) -> set[Anchor]:
    if (
        not isinstance(guard := by_id[rule.condition.to], All)
        or rule.condition.anchors != guard.anchors
    ):
        return set()
    anchors = set()
    pending = list(guard.members)
    while pending:
        link = pending.pop()
        test = by_id[link.to]
        if link.anchors != test.anchors:
            continue
        if isinstance(test, Atom) and len(test.anchors) == 1:
            anchors.add(test.anchors[0])
        elif isinstance(test, All):
            pending.extend(test.members)
    return anchors & set(rule.condition.anchors)


def _interposed_condition_text(
    modal: Anchor, wording: Anchor, raw: bytes, criteria: set[Anchor]
) -> bool:
    inside = sorted(
        (
            part
            for part in criteria
            if part.source_id == modal.source_id
            and modal.end <= part.start < part.end <= wording.start
        ),
        key=lambda part: part.start,
    )
    if not inside:
        return False
    first, *rest = inside
    if not re.fullmatch(r",\s*", raw[modal.end : first.start].decode()) or not re.match(
        r"(?:if|where)[^\S\r\n]+\S", raw[first.start : first.end].decode(), re.I
    ):
        return False
    end = first.end
    for part in rest:
        if not re.fullmatch(r",\s*and\s+", raw[end : part.start].decode(), re.I):
            return False
        end = part.end
    return re.fullmatch(r",\s*", raw[end : wording.start].decode()) is not None


def _alternate_inline_criterion(
    modal: Anchor, verb: Anchor, phrase: Anchor, raw: bytes, criteria: set[Anchor]
) -> bool:
    if not re.fullmatch(r"be\s+punished", raw[verb.start : verb.end].decode(), re.I):
        return False
    event = r"(?:that|the)\s+offence(?P<name>[^,;\r\n]*?)"
    positive = re.fullmatch(
        rf",\s*(?P<positive>if\s+{event}\s+is\s+committed"
        r"(?:\s+in\s+consequence\s+of\s+[^,;\r\n]+)?),\s*",
        raw[modal.end : verb.start].decode(),
        re.I,
    )
    separator = raw[verb.end : phrase.start].decode()
    alternate = re.fullmatch(
        rf"\s+with\s+(?P<primary>{_SANCTIONS})(?:,\s*or,\s*|;\s*and\s+)"
        rf"(?P<negative>if\s+{event}\s+is\s+not\s+committed),\s*",
        separator,
        re.I,
    )
    if (
        positive is None
        or alternate is None
        or positive["name"].casefold().split() != alternate["name"].casefold().split()
        or _penalty_choice(alternate) is None
        or (
            alternate["second"]
            and _sanction_kind(alternate["first"].lower())
            == _sanction_kind(alternate["second"].lower())
        )
    ):
        return False
    offsets = source_offsets(separator)
    negative = Anchor(
        source_id=phrase.source_id,
        start=verb.end + offsets[alternate.start("negative")],
        end=verb.end + offsets[alternate.end("negative")],
    )
    first = Anchor(
        source_id=phrase.source_id,
        start=modal.end + len(positive[0][: positive.start("positive")].encode()),
        end=modal.end + len(positive[0][: positive.end("positive")].encode()),
    )
    return negative in criteria and first not in criteria


def _inline_penalties(
    nodes: tuple[Node, ...],
    sources: dict[str, bytes],
    quantities: tuple[Quantity, ...],
) -> list[Penalty]:
    by_id = {node.id: node for node in nodes}
    results = []
    for rule in nodes:
        if (
            not isinstance(rule, Conditional)
            or rule.otherwise is not None
            or not isinstance(effect := by_id[rule.then.to], Effect)
            or effect.mode != "require"
            or effect.anchors != rule.then.anchors
            or len(effect.anchors) not in (2, 3)
        ):
            continue
        modal, *middle, phrase = effect.anchors
        raw = sources[modal.source_id]
        if not all(anchor.source_id == modal.source_id for anchor in effect.anchors):
            continue
        if any(
            left.end >= right.start
            for left, right in zip(effect.anchors, effect.anchors[1:])
        ):
            continue
        if raw[modal.start : modal.end].lower() != b"shall":
            continue
        criteria = _inline_condition_spans(rule, by_id)
        if middle:
            if not _alternate_inline_criterion(modal, middle[0], phrase, raw, criteria):
                continue
            prefix = r"with\s+"
        else:
            if not _interposed_condition_text(modal, phrase, raw, criteria):
                continue
            prefix = r"be\s+punished\s+with\s+"
        wording = raw[phrase.start : phrase.end].decode()
        if wording.endswith("."):
            wording = wording[:-1]
            phrase = phrase.model_copy(update={"end": phrase.end - 1})
        groups: tuple[str, ...]
        if match := re.fullmatch(prefix + _SANCTIONS, wording, re.I):
            if (choice := _penalty_choice(match)) is None or (
                match["second"]
                and _sanction_kind(match["first"].lower())
                == _sanction_kind(match["second"].lower())
            ):
                continue
            groups = ("first", "second")
        elif match := re.fullmatch(prefix + _INLINE_THAT_TERM, wording, re.I):
            choice, groups = "single", ("first",)
        else:
            continue
        results.append(
            _matched_penalty(effect.id, phrase, match, groups, choice, quantities)
        )
    return results


_SANCTION_ITEM_LABEL = re.compile(r"\r?\n([ \t]*)\(([a-z])\)[^\S\r\n]+")
_SANCTION_ITEM_TEST = r"if[^\S\r\n]+(?:(?!\bif\b)[^;.!?\r\n])+?"
_SANCTION_ITEM_END = r"(?:;[^\S\r\n]*(?:or|and)?|\.)[^\S\r\n]*\r?"


def _sanction_item_tests(
    modal: Anchor, phrase: Anchor, raw: bytes, *, shared_shall: bool = False
) -> tuple[Anchor, ...]:
    gap = raw[modal.end : phrase.start].decode()
    labels = list(_SANCTION_ITEM_LABEL.finditer(gap))
    if (
        not labels
        or not re.fullmatch(r"[^\S\r\n]*[—–:]", gap[: labels[0].start()])
        or any(
            match[1] != labels[0][1] or ord(match[2]) != ord("a") + index
            for index, match in enumerate(labels)
        )
        or any(
            not re.fullmatch(
                r"[^\r\n]+;[^\S\r\n]*(?:or|and)?[^\S\r\n]*",
                gap[left.end() : right.start()],
                re.I,
            )
            for left, right in zip(labels, labels[1:])
        )
    ):
        return ()
    opening = gap[labels[-1].end() :]
    ending = raw[phrase.end :].split(b"\n", 1)[0].decode()
    test = _SANCTION_ITEM_TEST
    if shared_shall and not opening:
        return ()
    if opening:
        tail_pattern = (
            r"(?:,?[^\S\r\n]+and[^\S\r\n]+(?P<extra>shall[^\r\n.;]+))?"
            if shared_shall
            else ""
        )
        tail = re.fullmatch(tail_pattern + _SANCTION_ITEM_END, ending, re.I)
        if tail is None or (
            shared_shall
            and tail["extra"]
            and match_additional_sanction(tail["extra"]) is None
        ):
            return ()
        match = re.fullmatch(rf"(?P<first>{test}),[^\S\r\n]+", opening, re.I)
        start = phrase.start - len(opening.encode())
    else:
        match = re.fullmatch(
            r"(?:,?[^\S\r\n]+and[^\S\r\n]+shall[^\S\r\n]+also[^\S\r\n]+"
            r"be[^\S\r\n]+liable[^\S\r\n]+to[^\S\r\n]+[^,;.!?\r\n]+)?"
            rf",[^\S\r\n]+(?P<first>{test})(?:,?[^\S\r\n]+or[^\S\r\n]+"
            rf"(?P<second>{test}))?{_SANCTION_ITEM_END}",
            ending,
            re.I,
        )
        start = phrase.end
    if match is None:
        return ()
    offsets = source_offsets(match[0])
    return tuple(
        Anchor(
            source_id=phrase.source_id,
            start=start + offsets[match.start(name)],
            end=start + offsets[match.end(name)],
        )
        for name, value in match.groupdict().items()
        if value is not None
    )


def _conditional_list_penalties(
    nodes: tuple[Node, ...],
    sources: dict[str, bytes],
    quantities: tuple[Quantity, ...],
    *,
    shared_shall: bool = False,
) -> list[Penalty]:
    by_id = {node.id: node for node in nodes}
    results = []
    for rule in nodes:
        if (
            not isinstance(rule, Conditional)
            or rule.otherwise is not None
            or not isinstance(effect := by_id[rule.then.to], Effect)
            or effect.mode != "require"
            or len(effect.anchors) != 2
            or effect.anchors != rule.then.anchors
        ):
            continue
        modal, phrase = effect.anchors
        if modal.source_id != phrase.source_id or modal.end >= phrase.start:
            continue
        raw = sources[modal.source_id]
        if not re.fullmatch(
            r"shall" if shared_shall else r"shall[^\S\r\n]+be[^\S\r\n]+punished",
            raw[modal.start : modal.end].decode(),
            re.I,
        ):
            continue
        tests = _sanction_item_tests(modal, phrase, raw, shared_shall=shared_shall)
        if not tests:
            continue
        if len(tests) == 1:
            if tests[0] not in _inline_condition_spans(rule, by_id):
                continue
        else:
            guard = by_id[rule.condition.to]
            if (
                not isinstance(guard, All)
                or rule.condition.anchors != guard.anchors
                or not any(
                    link.anchors == alternatives.anchors == tests
                    and tuple(member.anchors for member in alternatives.members)
                    == tuple((test,) for test in tests)
                    and all(
                        isinstance(atom := by_id[member.to], Atom)
                        and atom.anchors == member.anchors
                        for member in alternatives.members
                    )
                    for link in guard.members
                    if isinstance(alternatives := by_id[link.to], Any)
                )
            ):
                continue
        wording = raw[phrase.start : phrase.end].decode()
        prefix = r"be\s+punished\s+with\s+" if shared_shall else r"with\s+"
        if match := re.fullmatch(prefix + _LIFE_OR_TERM_SANCTIONS, wording, re.I):
            maximum = _value(match["maximum"])
            if maximum is None or maximum <= 0:
                continue
            penalty = _matched_penalty(
                effect.id, phrase, match, ("life", "term"), "one_of", quantities
            )
        elif (match := re.fullmatch(prefix + _SANCTIONS, wording, re.I)) and (
            choice := _complete_penalty_choice(match)
        ) is not None:
            penalty = _matched_penalty(
                effect.id, phrase, match, ("first", "second"), choice, quantities
            )
        else:
            continue
        results.append(penalty)
    return results


def _that_term_penalties(
    nodes: tuple[Node, ...], sources: dict[str, bytes], quantities: tuple[Quantity, ...]
) -> list[Penalty]:
    results = []
    for effect in nodes:
        if (
            not isinstance(effect, Effect)
            or effect.mode != "require"
            or len(effect.anchors) != 1
        ):
            continue
        (phrase,) = effect.anchors
        wording = (
            sources[phrase.source_id][phrase.start : phrase.end]
            .decode()
            .removesuffix(".")
        )
        if not _THAT_TERM.search(wording):
            continue
        match = _PENALTY_WITH_THAT_TERM.fullmatch(wording)
        if (
            match is not None
            and (choice := _complete_penalty_choice(match)) is not None
        ):
            results.append(
                _matched_penalty(
                    effect.id, phrase, match, ("first", "second"), choice, quantities
                )
            )
    return results


def _grouped_penalties(
    nodes: tuple[Node, ...],
    sources: dict[str, bytes],
    quantities: tuple[Quantity, ...],
    *,
    shared_caning: bool = False,
) -> list[Penalty]:
    by_id = {node.id: node for node in nodes}
    results = []
    for group in nodes:
        if not isinstance(group, SanctionGroup):
            continue
        shared_modal = (
            shared_caning
            and group.mode == "all_of"
            and isinstance(first := by_id[group.members[0].to], Effect)
            and first.mode == "require"
            and len(first.anchors) == 1
            and re.match(
                r"shall\s+be\s+punished\s+with\b",
                sources[first.anchors[0].source_id][
                    first.anchors[0].start : first.anchors[0].end
                ].decode(),
                re.I,
            )
            is not None
        )
        for index, member in enumerate(group.members):
            effect = by_id[member.to]
            if not isinstance(effect, Effect):
                continue
            (phrase,) = effect.anchors
            wording = sources[phrase.source_id][phrase.start : phrase.end].decode()
            match = re.fullmatch(rf"(?P<sanction>{_SANCTION}|caning)", wording, re.I)
            if match is None and shared_modal and index and effect.mode == "require":
                match = _match_with_strokes(_SHARED_CANING, wording)
            if match is not None:
                results.append(
                    _matched_penalty(
                        effect.id, phrase, match, ("sanction",), "single", quantities
                    )
                )
    return results


def infer_penalties(
    nodes: tuple[Node, ...],
    sources: dict[str, bytes],
    quantities: tuple[Quantity, ...],
    *,
    extended: bool = False,
    scoped: bool = False,
    alternatives: bool = False,
    branched: bool = False,
    later_labels: bool = False,
    interrupted: bool = False,
    inline: bool = False,
    conditional_list: bool = False,
    statutory: bool = False,
    grouped: bool = False,
    shared_caning: bool = False,
    caning_sentence: bool = False,
) -> tuple[Penalty, ...]:
    result = (
        _scoped_penalties(
            nodes,
            sources,
            quantities,
            later_labels=later_labels,
            interrupted=interrupted,
        )
        if scoped
        else []
    )
    if alternatives:
        result.extend(_alternative_penalties(nodes, sources, quantities))
    if branched:
        result.extend(_qualified_penalty_switches(nodes, sources, quantities))
    if inline:
        result.extend(_inline_penalties(nodes, sources, quantities))
    if conditional_list:
        result.extend(_conditional_list_penalties(nodes, sources, quantities))
    if statutory:
        result.extend(
            _conditional_list_penalties(nodes, sources, quantities, shared_shall=True)
        )
        result.extend(_that_term_penalties(nodes, sources, quantities))
    if grouped:
        result.extend(
            _grouped_penalties(nodes, sources, quantities, shared_caning=shared_caning)
        )
    if len(result) > MAX_FACTS_PER_KIND:
        raise CompilerError(
            Diagnostic("RESOURCE_LIMIT", "Too many penalty annotations.")
        )
    effects = [
        node for node in nodes if isinstance(node, Effect) and node.mode != "prohibit"
    ]
    required = {
        node.id
        for node in effects
        if caning_sentence and node.mode == "require" and len(node.anchors) == 1
    }
    for source_id, raw in sources.items():
        owned = [
            (node.id, span)
            for node in effects
            for span in _effect_spans(node.anchors, raw, source_id)
        ]
        if not owned:
            continue
        review = _review_penalties(effects, source_id, raw, quantities)
        text = raw.decode("utf-8")
        offsets = source_offsets(text)
        pattern = _EXTENDED_PENALTY if extended else _PENALTY
        for match in pattern.finditer(text):
            choice = _penalty_choice(match)
            if choice is None:
                continue
            anchor = Anchor(
                source_id=source_id,
                start=offsets[match.start()],
                end=offsets[match.end()],
            )
            for owner, (start, end) in owned:
                if owner in review or not (start <= anchor.start <= anchor.end <= end):
                    continue
                sanctions: list[Sanction] = []
                for group in ("first", "second"):
                    if not match[group]:
                        continue
                    wording = match[group].lower()
                    part = Anchor(
                        source_id=source_id,
                        start=offsets[match.start(group)],
                        end=offsets[match.end(group)],
                    )
                    sanctions.append(
                        _sanction(
                            wording, part, _quantities_in(owner, part, quantities)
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
                        choice=choice,
                    )
                )
        if extended:
            for owner, (start, end) in owned:
                if owner in review:
                    continue
                wording = raw[start:end].decode().removesuffix(".")
                extended_match = match_imprisonment_range(
                    wording
                ) or match_additional_sanction(wording)
                if extended_match is None and owner in required:
                    extended_match = _match_with_strokes(_CANING_SENTENCE, wording)
                if extended_match is None:
                    continue
                part = Anchor(
                    source_id=source_id,
                    start=start
                    + len(wording[: extended_match.start("sanction")].encode()),
                    end=start + len(wording.encode()),
                )
                if len(result) == MAX_FACTS_PER_KIND:
                    raise CompilerError(
                        Diagnostic("RESOURCE_LIMIT", "Too many penalty annotations.")
                    )
                result.append(
                    Penalty(
                        owner=owner,
                        anchor=Anchor(source_id=source_id, start=start, end=part.end),
                        choice="single",
                        sanctions=(
                            _sanction(
                                extended_match["sanction"].lower(),
                                part,
                                _quantities_in(owner, part, quantities),
                            ),
                        ),
                    )
                )
        authored = [penalty for penalty in review.values() if penalty is not None]
        if len(result) + len(authored) > MAX_FACTS_PER_KIND:
            raise CompilerError(
                Diagnostic("RESOURCE_LIMIT", "Too many penalty annotations.")
            )
        result.extend(authored)
    return tuple(result)


def enrich(artifact: Artifact | EnrichedArtifact) -> EnrichedArtifact:
    sources = {source.id: source.original_bytes() for source in artifact.sources}
    temporal = any(isinstance(node, TemporalModifier) for node in artifact.nodes)
    caning_sentence = temporal or any(
        _match_with_strokes(
            _CANING_SENTENCE,
            sources[part.source_id][part.start : part.end].decode().removesuffix("."),
        )
        for node in artifact.nodes
        if isinstance(node, Effect)
        and node.mode == "require"
        and len(node.anchors) == 1
        for part in node.anchors
    )
    grouped = caning_sentence or any(
        isinstance(node, SanctionGroup) for node in artifact.nodes
    )
    shared_caning = (
        caning_sentence
        or grouped
        and len(_grouped_penalties(artifact.nodes, sources, (), shared_caning=True))
        > len(_grouped_penalties(artifact.nodes, sources, ()))
    )
    statutory = grouped or bool(
        _conditional_list_penalties(artifact.nodes, sources, (), shared_shall=True)
        or _that_term_penalties(artifact.nodes, sources, ())
    )
    conditional_list = statutory or bool(
        _conditional_list_penalties(artifact.nodes, sources, ())
    )
    inline = conditional_list or bool(_inline_penalties(artifact.nodes, sources, ()))
    initial_labels = _scoped_penalties(artifact.nodes, sources, ())
    all_labels = _scoped_penalties(artifact.nodes, sources, (), later_labels=True)
    interrupted = inline or len(
        _scoped_penalties(
            artifact.nodes, sources, (), later_labels=True, interrupted=True
        )
    ) > len(all_labels)
    later_labels = interrupted or len(all_labels) > len(initial_labels)
    branched = later_labels or bool(
        _qualified_penalty_switches(artifact.nodes, sources, ())
    )
    alternatives = branched or bool(_alternative_penalties(artifact.nodes, sources, ()))
    scoped = alternatives or bool(initial_labels)
    extended = scoped or any(
        match_imprisonment_range(wording) or match_additional_sanction(wording)
        for node in artifact.nodes
        if isinstance(node, Effect) and node.mode != "prohibit"
        for source_id in {anchor.source_id for anchor in node.anchors}
        for start, end in _effect_spans(node.anchors, sources[source_id], source_id)
        if (wording := sources[source_id][start:end].decode().removesuffix("."))
    )
    quantities = infer_quantities(artifact.nodes, sources, extended=extended)
    return EnrichedArtifact(
        schema_version=ENRICHED_TEMPORAL_SCHEMA_VERSION
        if temporal
        else CANING_SENTENCE_SCHEMA_VERSION
        if caning_sentence
        else SHARED_CANING_SCHEMA_VERSION
        if shared_caning
        else ENRICHED_SANCTION_GROUP_SCHEMA_VERSION
        if grouped
        else STATUTORY_PENALTY_SCHEMA_VERSION
        if statutory
        else CONDITIONAL_LIST_SANCTION_SCHEMA_VERSION
        if conditional_list
        else INLINE_SANCTION_SCHEMA_VERSION
        if inline
        else INTERRUPTED_ENRICHED_SCHEMA_VERSION
        if interrupted
        else LETTERED_ENRICHED_SCHEMA_VERSION
        if later_labels
        else BRANCHED_ENRICHED_SCHEMA_VERSION
        if branched
        else ALTERNATIVE_ENRICHED_SCHEMA_VERSION
        if alternatives
        else SCOPED_ENRICHED_SCHEMA_VERSION
        if scoped
        else EXTENDED_ENRICHED_SCHEMA_VERSION
        if extended
        else ENRICHED_SCHEMA_VERSION,
        sources=artifact.sources,
        status=artifact.status,
        roots=artifact.roots,
        nodes=artifact.nodes,
        quantities=quantities,
        penalties=infer_penalties(
            artifact.nodes,
            sources,
            quantities,
            extended=extended,
            scoped=scoped,
            alternatives=alternatives,
            branched=branched,
            later_labels=later_labels,
            interrupted=interrupted,
            inline=inline,
            conditional_list=conditional_list,
            statutory=statutory,
            grouped=grouped,
            shared_caning=shared_caning,
            caning_sentence=caning_sentence,
        ),
    )
