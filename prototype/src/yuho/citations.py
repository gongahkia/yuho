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
    matches = sorted(
        (*SECTION_CITATION.finditer(text), *SUBSECTION_CITATION.finditer(text)),
        key=lambda m: m.start(),
    )
    for match in matches:
        if match.start() < consumed:
            continue
        end = match.end()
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
    return sorted(citations)
