"""Scan citation wording in source order before resolving numbered destinations."""

import re

SUBSECTION_ID = r"\(\d+[A-Z]?\)"
_PARAGRAPH_ID = r"\([a-z]+\)"
_CITATION_PATH = re.compile(
    rf"{SUBSECTION_ID}(?:{_PARAGRAPH_ID})*|(?:{_PARAGRAPH_ID})+", re.IGNORECASE
)
_CITATION_SIBLINGS = (
    rf"(?:\s*(?:,|,?\s*\b(?:and|or)\b)\s*(?:{_CITATION_PATH.pattern}))*"
)
SUBSECTION_CITATION = re.compile(
    rf"\bsubsections?\s+(?P<labels>{SUBSECTION_ID}(?:{_PARAGRAPH_ID})*{_CITATION_SIBLINGS})",
    re.IGNORECASE,
)
SECTION_CITATION = re.compile(
    rf"\bsection\s+(?P<section>\d+[A-Z]*)(?!\w)"
    rf"(?:(?P<subsection>{SUBSECTION_ID})(?:{_PARAGRAPH_ID})*{_CITATION_SIBLINGS})?",
    re.IGNORECASE,
)
_GROUP_SECTION_BASE = r"[1-9][0-9]{0,5}[A-Z]*"
_GROUP_SECTION_PATH = (
    rf"{_GROUP_SECTION_BASE}(?:{SUBSECTION_ID}(?:{_PARAGRAPH_ID})*)?(?![\w(])"
)
GROUPED_SECTION_CITATION = re.compile(
    rf"\bsections\s+(?P<first>{_GROUP_SECTION_PATH})(?:"
    rf"\s+to\s+(?P<last>{_GROUP_SECTION_PATH})|"
    rf"(?P<list>(?:\s*,\s*{_GROUP_SECTION_PATH})*\s*,?\s+(?:and|or)\s+{_GROUP_SECTION_PATH}))",
    re.I,
)
_GROUP_MEMBER = re.compile(_GROUP_SECTION_PATH, re.I)
_GROUP_BASE = re.compile(_GROUP_SECTION_BASE, re.I)
_SECTION_ALTERNATIVE = re.compile(
    r"\s+or\s+(\d+[A-Z]*)\b"
    r"(?=[^\S\r\n]*(?:[,;.)]|$)|[^\S\r\n]+in[^\S\r\n]+respect\b)",
    re.IGNORECASE,
)
_SECTION_ACT = re.compile(
    r"\s+of\s+(?:(?P<recall>that)\s+Act|(?P<current>this)\s+Act|"
    r"(?:the\s+)?(?P<name>[^,.;\r\n()]+?\s+Act(?:\s+\d{4})?))\b",
    re.IGNORECASE,
)
_OF_SECTION = re.compile(r"\s+of\s+(?=section\s)", re.I)
_SECTION_RECALL = re.compile(
    r"\breferred\s+to\s+in\s+(this\s+section)\b", re.IGNORECASE
)
_ACT_REFERENCE = re.compile(r"\bprovision\s+of\s+(this\s+Act)\b", re.IGNORECASE)
OTHER_PROVISION = re.compile(
    rf"(?:article|regulation|rule|paragraph)\s+{_GROUP_SECTION_PATH}",
    re.IGNORECASE,
)
CONTEXT_CITATION = re.compile(
    r"(?P<role>under|for\s+the\s+purposes?\s+of)\s+(?P<citation>.+)",
    re.IGNORECASE | re.DOTALL,
)


def citation_context_label(text: str) -> str | None:
    """Label an edge whose evidence includes the complete written context."""
    match = CONTEXT_CITATION.fullmatch(text)
    if not match:
        return None
    citation = match["citation"]
    if not (OTHER_PROVISION.fullmatch(citation) or exact_citation(citation)):
        return None
    return "under" if match["role"].casefold() == "under" else "for the purposes of"


def exact_citation(text: str) -> bool:
    mentions = citation_mentions(text, "", None)
    return len(mentions) == 1 and mentions[0][:2] == (len(text), text)


REPORTING_VERB = (
    r"(?:say|says|said|states?|stated|records?|recorded|certif(?:y|ies|ied)|"
    r"reports?|reported|declares?|declared|specif(?:y|ies|ied))"
)
_REPRODUCED_WORDING = re.compile(
    r"\b(?:copy|reproduce|print|write|inscribe|display)\s+(?:the\s+)?"
    r"(?:following\s+)?(?:words|wording|phrase|text|inscription)\s*(?:[:—–]\s*)?"
    r'(?P<quote>“[^”\r\n]+”|‘[^’\r\n]+’|"[^"\r\n]+")',
    re.I,
)
_REPORTED_QUOTATION = re.compile(
    rf"\b{REPORTING_VERB}"
    r"(?:\s+that)?\s*:?\s*"
    r'(?P<quote>“[^”\r\n]+”|‘[^’\r\n]+’|"[^"\r\n]+")',
    re.I,
)


def inscription_literal(action: str) -> tuple[int, int] | None:
    """Return the literal governed by an inscription verb at the action opening."""
    match = _REPRODUCED_WORDING.match(action)
    return match.span("quote") if match else None


def reproduced_wording(text: str) -> tuple[tuple[int, int], ...]:
    """Locate literal content of an inscription or report."""
    return tuple(
        (match.start("quote"), match.end("quote"))
        for pattern in (_REPRODUCED_WORDING, _REPORTED_QUOTATION)
        for match in pattern.finditer(text)
    )


def _group_contains(match: re.Match[str], section: str) -> bool:
    if not section:
        return False
    endpoints = [match["first"]]
    if not match["last"]:
        endpoints.extend(member[0] for member in _GROUP_MEMBER.finditer(match["list"]))
        return any(
            (base := _GROUP_BASE.match(member)) is not None
            and base[0].upper() == section
            for member in endpoints
        )
    endpoints.extend((section, match["last"]))
    order = []
    for endpoint in endpoints:
        base = re.match(r"([1-9][0-9]{0,5})([A-Z]*)(?=\(|$)", endpoint, re.I)
        if base is None:
            return False
        order.append((int(base[1]), base[2].upper()))
    first, current, last = order
    return min(first, last) <= current <= max(first, last)


def path_citations(
    text: str, start: int, labels: int, end: int
) -> list[tuple[int, str, str]]:
    citations: list[tuple[int, str, str]] = []
    path = ""
    for i, token in enumerate(_CITATION_PATH.finditer(text, labels, end)):
        if token[0][1].isdigit():
            path = token[0]
        else:
            # A lettered shorthand inherits the preceding subsection path.
            parent = path.rsplit("(", 1)[0]
            if not parent:
                continue
            path = parent + token[0]
        phrase = text[start : token.end()] if i == 0 else token[0]
        citations.append((token.end(), phrase, path))
    return citations


def citation_mentions(
    text: str, section: str, statute: str | None
) -> list[tuple[int, str, str]]:
    """Return (end, exact wording, destination label) for each explicit mention."""
    citations: list[tuple[int, str, str]] = []
    named_act = None
    consumed = 0
    quoted = reproduced_wording(text)
    matches = sorted(
        (
            *SECTION_CITATION.finditer(text),
            *GROUPED_SECTION_CITATION.finditer(text),
            *SUBSECTION_CITATION.finditer(text),
        ),
        key=lambda m: m.start(),
    )
    for match in matches:
        if match.start() < consumed or any(
            lo <= match.start() < hi for lo, hi in quoted
        ):
            continue
        end = match.end()
        if match.re is GROUPED_SECTION_CITATION:
            authority = _SECTION_ACT.match(text, end)
            consumed = authority.end() if authority else end
            if authority and authority["name"]:
                named_act = authority["name"]
            elif authority and authority["current"]:
                named_act = statute
            # One mention names the range or list. It has no single local target.
            group = (
                ""
                if _group_contains(match, section)
                else text[match.start("first") : end]
            )
            if authority and not authority["current"]:
                label = named_act or ""
                if (
                    label
                    and statute
                    and " ".join(label.casefold().split())
                    == " ".join(statute.casefold().split())
                ):
                    label = group
            else:
                label = group
            citations.append((consumed, text[match.start() : consumed], label))
            continue
        if match.re is SUBSECTION_CITATION:
            paths = path_citations(text, match.start(), match.start("labels"), end)
            of_section = _OF_SECTION.match(text, end)
            parent = (
                SECTION_CITATION.match(text, of_section.end()) if of_section else None
            )
            number = parent["section"] if parent else section
            if parent:
                end = parent.end()
        else:
            number = match["section"]
            parent = None
            paths = (
                path_citations(text, match.start(), match.start("subsection"), end)
                if match["subsection"]
                else []
            )
        authority = _SECTION_ACT.match(text, end)
        if authority:
            consumed = authority.end()
            if authority["name"]:
                named_act = authority["name"]
            elif authority["current"]:
                named_act = statute
        else:
            consumed = end

        if paths:
            local = number.upper() == section
            destination = number
            if authority and not authority["current"]:
                destination = named_act or "that Act"
                local = bool(
                    local
                    and named_act
                    and statute
                    and " ".join(named_act.casefold().split())
                    == " ".join(statute.casefold().split())
                )
            if parent or authority:
                phrase = text[match.start() : consumed]
                if parent and parent["subsection"]:
                    # Two explicit subsection paths do not establish a single destination.
                    citations.append((consumed, phrase, ""))
                elif local and number:
                    citations.extend((consumed, phrase, path) for _, _, path in paths)
                else:
                    citations.append((consumed, phrase, destination))
            else:
                citations.extend(
                    (stop, phrase, path if local else number)
                    for stop, phrase, path in paths
                )
        elif authority and authority["name"]:
            # Preserve the separately addressable section and Act title.
            name = authority["name"]
            citations.extend(
                ((end, match[0], name), (authority.end("name"), name, name))
            )
        elif authority and authority["current"]:
            citations.append((consumed, text[match.start() : consumed], number))
        elif authority and authority["recall"]:
            citations.append(
                (consumed, text[match.start() : consumed], named_act or section)
            )
        else:
            citations.append((end, match[0], number))
            if other := _SECTION_ALTERNATIVE.match(text, end):
                citations.append((other.end(1), other[1], other[1]))
    citations.extend((m.end(), m[1], section) for m in _SECTION_RECALL.finditer(text))
    citations.extend((m.end(), m[1], "this Act") for m in _ACT_REFERENCE.finditer(text))
    return sorted(
        (end, phrase, destination)
        for end, phrase, destination in citations
        if not any(lo <= end - len(phrase) < hi for lo, hi in quoted)
    )
