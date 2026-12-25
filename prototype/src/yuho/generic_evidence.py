"""Recogniser-independent evidence checks: connective witness, byte coverage and modal force."""

import re
from itertools import pairwise
from typing import NoReturn

from .ast import (
    All,
    Any,
    Artifact,
    Atom,
    Definition,
    Effect,
    EnrichedArtifact,
    ExceptionModifier,
    Issue,
    Node,
    Not,
    Reference,
    containment,
    cross_links,
)
from .diagnostics import CompilerError, Diagnostic
from .source import Anchor, Source

_MARKER = r"\((?:[a-z]{1,4}|\d{1,3})\)"
_PUNCTUATION = r"\s|[,;:.()—–\"“”‘’'-]"  # brackets and quotation marks carry no words
_FILLER = re.compile(rf"(?:{_PUNCTUATION}|{_MARKER}|\b(?:and|or)\b)*", re.I)
_RESIDUE = re.compile(
    rf"(?:{_PUNCTUATION}|{_MARKER}|\d{{1,4}}[A-Z]{{0,2}}\.|"
    r"\b(?:and|or|then|if|where|when|who|whoever|which|that)\b)*",
    re.I,
)
# Closed-class words: they join, point or subordinate, and none names a condition.
# A link that quotes only these carries them, whatever cue they spell together.
# Negations and modals stay out: a not node or an effect has to own those.
_FUNCTION = frozenset(
    """
    a an the this that these those such any each every either both all some other another same
    he she it they him her them his its their who whom whose which what whoever whichever whatever there
    of in to for with on at by from under over into upon within as about against between through
    during before after above below since until till towards toward per than out off up down
    along across behind beyond among amongst throughout onto via
    and or but if unless whether while whilst although though because where wherever when
    whenever once so lest then else provided except excepting save despite notwithstanding
    is are was were be been being has have had having do does did
    only also even
    case cases event extent fact far long soon respect regard relation accordance pursuant
    subject following namely insofar
    """.split()
)
_WORD = re.compile(r"[^\W\d_]+|\d+")
_MARKED = re.compile(_MARKER, re.I)


def _carried(words: str) -> bool:
    return all(w in _FUNCTION for w in _WORD.findall(_MARKED.sub(" ", words).lower()))


_CONNECTIVE = re.compile(r"\b(?:and|or)\b", re.I)
_EDGE = re.compile(r"\b(?:and|or)\W*$", re.I)
_LEAD = re.compile(r"^\W*(?:and|or)\b", re.I)
_RELATIVE = re.compile(r"\s*(which|who|whom|that)\b", re.I)
_ADJUNCT = re.compile(
    r"\s*(?:by|with|without|in|on|upon|after|before|for|being|having|"
    r"(?!(?:any|no|some|every)thing\b)\w+ing)\b",
    re.I,
)
_MODAL = re.compile(r"\b(must|shall|may|cannot)(\s+not)?\b", re.I)
_EMBEDDED = re.compile(r"\b(?:who|whom|which)\s+(?:\w+\s+){0,2}$", re.I)
_NEGATED = re.compile(r"\b(?:no|nothing|neither|nobody|none)\b", re.I)
_DENIAL = re.compile(
    rb"\b(?:not|no|never|neither|nor|without|otherwise\s+than)\b", re.I
)
_DENYING = _FUNCTION | frozenset(
    "not no never neither nor without otherwise shall will".split()
)


def _denied(words: str) -> bool:
    """A written negation with its auxiliary and joining words, carried by a not node."""
    return all(w in _DENYING for w in _WORD.findall(_MARKED.sub(" ", words).lower()))


_EXCEPTING = re.compile(rb"\b(?:other\s+than|except|unless|save|excluding)\b", re.I)
_ENTITLED = re.compile(r"\b(?:entitled|at\s+liberty|lawful)\b", re.I)
_SENTENCE_END = re.compile(rb"[.!?](?=\s|$)")
_FORCES = {
    "must": {"require"},
    "must not": {"prohibit"},
    "shall": {"require", "state"},
    "shall not": {"prohibit", "state"},
    "may": {"permit", "state"},
    "may not": {"prohibit", "state"},
    "cannot": {"prohibit", "state"},
}
_LEAVES = (Atom, Effect, Reference, Issue, Definition)
_Nodes = dict[str, Node]


def _own(node: Node) -> tuple[Anchor, ...]:
    return (*node.anchors, *getattr(node, "term", ()), *getattr(node, "meaning", ()))


def _leaf_anchors(nodes: _Nodes, root: str) -> list[Anchor]:
    found: list[Anchor] = []
    stack = [root]
    while stack:
        node = nodes[stack.pop()]
        stack.extend(link.to for _, link in containment(node))
        if isinstance(node, _LEAVES):
            found.extend(_own(node))
    return found


def _blank(
    raw: bytes, lo: int, hi: int, anchors: list[Anchor], fill: int = 32
) -> bytes:
    part = bytearray(raw[lo:hi])
    for a in anchors:
        for i in range(max(a.start, lo) - lo, min(a.end, hi) - lo):
            part[i] = fill
    return bytes(part)


def _fail(node: Node, source: Source, message: str) -> NoReturn:
    raise CompilerError(
        Diagnostic("EVIDENCE_SCOPE", message, node_id=node.id, source_id=source.id)
    )


class _Layout:
    """Where each member's own words sit, and what is written between them."""

    def __init__(self, raw: bytes, nodes: _Nodes, group: All | Any):
        members = [_leaf_anchors(nodes, m.to) for m in group.members]
        cores = [
            [
                a
                for a in own
                if not any(
                    b.start <= a.start and a.end <= b.end
                    for j, other in enumerate(members)
                    if j != i
                    for b in other
                )
            ]
            for i, own in enumerate(members)
        ]  # a quotation shared with a sibling locates neither member
        self.ok = len(members) > 1 and all(cores)
        if not self.ok:
            return
        spans = [(min(a.start for a in c), max(a.end for a in c)) for c in cores]
        self.ok = all(left[1] <= right[0] for left, right in pairwise(spans))
        if not self.ok:
            return  # members interleave or are listed out of source order
        leaves = [a for own in members for a in own]
        links = [a for m in group.members for a in m.anchors]
        self.texts = [raw[lo:hi].decode() for lo, hi in spans]
        self.gaps = [
            _blank(raw, left[1], right[0], leaves).decode()
            for left, right in pairwise(spans)
        ]
        self.ok = all(
            _FILLER.fullmatch(_blank(raw, left[1], right[0], leaves + links).decode())
            for left, right in pairwise(spans)
        )  # uncited words between two members belong to neither

    def connectives(self) -> list[set[str]]:
        """Joining words between members, including one quoted at a member's edge."""
        return [
            {
                w.lower()
                for part in (gap, *_EDGE.findall(left), *_LEAD.findall(right))
                for w in _CONNECTIVE.findall(part)
            }
            for gap, (left, right) in zip(self.gaps, pairwise(self.texts))
        ]

    def tight(self) -> bool:
        """A marked list or parallel relative clauses bind before the outer connective."""
        if all(re.search(_MARKER, gap) for gap in self.gaps):
            return True
        return all(
            (word := _RELATIVE.match(right))
            and re.search(rf"\b{word[1]}\b", left, re.I)
            for left, right in pairwise(self.texts)
        )


def _verdict(raw: bytes, nodes: _Nodes, group: All | Any) -> str:
    """witnessed: the wording proves the group. refuted: it contradicts it. open: neither."""
    layout = _Layout(raw, nodes, group)
    if not layout.ok:
        return "open"
    words = layout.connectives()
    if isinstance(group, Any):
        if "or" not in words[-1] or any("and" in w for w in words):
            return "refuted"
    elif any("or" in w for w in words):
        return (
            "refuted"  # stacked conditions are cumulative only without a written "or"
        )
    last = len(group.members) - 1
    for i, member in enumerate(group.members):
        inner = nodes[member.to]
        if isinstance(inner, (All, Any)) and type(inner) is not type(group):
            nested = _Layout(raw, nodes, inner)
            fronted = (
                0 < i == last
                and not words[i - 1]
                and _ADJUNCT.match(layout.texts[i - 1])
                and not _ADJUNCT.match(layout.texts[i])
            )  # an adjunct written before the whole coordination governs each branch
            if not nested.ok or not (fronted or nested.tight()):
                return (
                    "open"  # mixed "and"/"or" in running text leaves the nesting open
                )
    return "witnessed"


def group_verdicts(
    artifact: Artifact | EnrichedArtifact, source: Source
) -> tuple[frozenset[str], frozenset[str]]:
    """Groups the written connectives prove, and groups they contradict."""
    raw = source.original_bytes()
    nodes = {n.id: n for n in artifact.nodes}
    verdicts = {
        n.id: _verdict(raw, nodes, n)
        for n in artifact.nodes
        if isinstance(n, (All, Any))
    }
    return (
        frozenset(k for k, v in verdicts.items() if v == "witnessed"),
        frozenset(k for k, v in verdicts.items() if v == "refuted"),
    )


def groups_under(artifact: Artifact | EnrichedArtifact, root: str) -> frozenset[str]:
    nodes = {n.id: n for n in artifact.nodes}
    found, stack = set(), [root]
    while stack:
        node = nodes[stack.pop()]
        stack.extend(link.to for _, link in containment(node))
        if isinstance(node, (All, Any)):
            found.add(node.id)
    return frozenset(found)


def check_coverage(artifact: Artifact | EnrichedArtifact, source: Source) -> None:
    """Every word in a root's sentences is quoted on a leaf or withheld in an issue."""
    raw = source.original_bytes()
    nodes = {n.id: n for n in artifact.nodes}
    owned = [a for n in artifact.nodes if isinstance(n, _LEAVES) for a in _own(n)]
    links = [
        a
        for n in artifact.nodes
        for _, link in (*containment(n), *cross_links(n))
        for a in link.anchors
    ]
    denials = [
        a
        for n in artifact.nodes
        if isinstance(n, Not)
        for a in (*n.anchors, *(x for _, link in containment(n) for x in link.anchors))
    ]
    ends = [m.end() for m in _SENTENCE_END.finditer(raw)]
    for root_id in artifact.roots:
        root = nodes[root_id]
        hull = _leaf_anchors(nodes, root_id)
        if isinstance(root, Issue) or not hull:
            continue
        first, last = min(a.start for a in hull), max(a.end for a in hull)
        lo = max((e for e in ends if e <= first), default=0)
        hi = min((e for e in ends if e >= last), default=len(raw))
        for run in re.finditer(rb"[^\x00]+", _blank(raw, lo, hi, owned, fill=0)):
            words = run[0].decode()
            if _RESIDUE.fullmatch(words):
                continue
            at = lo + run.start()
            uncited = _blank(raw, at, at + len(run[0]), links).decode()
            if _carried(words) and _RESIDUE.fullmatch(uncited):
                continue  # a cue quoted on its link is carried by that relationship
            undenied = _blank(raw, at, at + len(run[0]), denials).decode()
            if _denied(words) and _RESIDUE.fullmatch(undenied):
                continue  # the written negation is the not node itself
            start = lo + run.start() + len(words) - len(words.lstrip())
            phrase = " ".join(words.split())
            _fail(
                root,
                source,
                f"No condition or effect quotes “{phrase[:100]}” at bytes "
                f"[{start}, {start + len(words.strip().encode())}). Quote or withhold these words.",
            )


def check_negation(artifact: Artifact | EnrichedArtifact, source: Source) -> None:
    """A written negation is shown once: by the not node, never again inside its test."""
    raw = source.original_bytes()
    nodes = {n.id: n for n in artifact.nodes}
    for node in artifact.nodes:
        if not isinstance(node, Not):
            continue
        links = [link for _, link in containment(node)]
        cited = (*node.anchors, *(a for link in links for a in link.anchors))
        tests = [a for link in links for a in _leaf_anchors(nodes, link.to)]
        for anchor in cited:
            for word in _DENIAL.finditer(raw, anchor.start, anchor.end):
                if any(t.start <= word.start() and word.end() <= t.end for t in tests):
                    _fail(
                        node,
                        source,
                        f"The test under NOT quotes the written “{word[0].decode()}” at bytes "
                        f"[{word.start()}, {word.end()}), so the negation is shown twice. "
                        "Quote the negation on the not node and only the positive words on its test.",
                    )


def check_exception_cue(artifact: Artifact | EnrichedArtifact, source: Source) -> None:
    """An exception's condition states the excepted case, without the cue that excepts it."""
    raw = source.original_bytes()
    nodes = {n.id: n for n in artifact.nodes}
    for node in artifact.nodes:
        if not isinstance(node, ExceptionModifier):
            continue
        for _, link in containment(node):
            for test in _leaf_anchors(nodes, link.to):
                if cue := _EXCEPTING.search(raw, test.start, test.end):
                    _fail(
                        node,
                        source,
                        f"The exception's condition quotes its own cue “{cue[0].decode()}” at bytes "
                        f"[{cue.start()}, {cue.end()}), so it reads as the opposite case. Quote the "
                        "cue on the exception's links and only the excepted case on its condition.",
                    )


def check_modal_force(artifact: Artifact | EnrichedArtifact, source: Source) -> None:
    """A written modal can refute a proposed force. It never establishes one."""
    raw = source.original_bytes()
    for node in artifact.nodes:
        if not isinstance(node, Effect):
            continue
        text = " ".join(raw[a.start : a.end].decode() for a in node.anchors)
        for modal in _MODAL.finditer(text):
            if _EMBEDDED.search(text[: modal.start()]):
                continue  # a modal inside a relative clause describes, it does not govern
            force = " ".join(modal[0].lower().split())
            rest = text[modal.end() :]
            allowed = set(_FORCES[force])
            if _ENTITLED.search(rest):
                allowed.add("permit")
            if re.match(r"\s+be\b", rest):
                allowed.add("state")  # a passive status such as "must be treated as"
            if _NEGATED.search(text[: modal.start()]):
                allowed |= {"prohibit", "state"}  # "no person may" forbids
            if node.mode not in allowed:
                _fail(
                    node,
                    source,
                    f"The written “{force}” cannot support the force “{node.mode}”.",
                )
            break
