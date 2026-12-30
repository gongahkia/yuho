"""Draw a provision as a ladder diagram: every box quotes the statute and opens its words."""

import unicodedata
from collections.abc import Mapping
from textwrap import wrap

from ..graph import DiagramGraph, GraphEdge, GraphNode
from .evaluate import Result, describe, is_offence
from .ground import Grounding
from .tree import ANY_OFFENCE, Element, Member, Ref, Statute


def escape_label(text: str) -> str:
    parts: list[str] = []
    literal_currency = "$$" not in text
    for char in text.replace("\r\n", "\n"):
        if char == "\n" or char == "\r":
            parts.append(" ⏎ ")
        elif char in "\t\u00a0\u202f":
            parts.append(" ")
        elif unicodedata.category(char).startswith("C"):
            parts.append("�")
        elif (
            char.isalnum()
            or char in " ,.-:()'’…–—‑"
            or (char == "$" and literal_currency)
        ):
            parts.append(char)
        else:
            # Mermaid flowcharts support decimal entity codes inside quoted labels.
            parts.append(f"#{ord(char)};")
    return "".join(parts)


_ROLE = {
    "actus_reus": "ACTUS REUS",
    "mens_rea": "MENS REA",
    "circumstance": "CIRCUMSTANCE",
    "condition": "IF",
}
_FORCE = {
    "obligation": "MUST",
    "prohibition": "MUST NOT",
    "permission": "MAY",
    "consequence": "THEN",
}
_SHOWN = {True: "yes", False: "no", None: "unknown"}


def ladder(
    grounding: Grounding,
    result: Result | None = None,
    provisions: Mapping[str, Statute] | None = None,
) -> tuple[DiagramGraph, str]:
    """ALL OF runs in series and ANY OF in parallel, so any path across is enough.

    Conditions lead to what follows from them: a duty, a power, a legal result or a penalty.
    With a result, boxes are coloured by what the facts establish. With the Act's provisions,
    an offence gets one more box: the Act's general exceptions, any of which excuses it.
    """
    statute = grounding.statute
    nodes: list[GraphNode] = []
    edges: list[GraphEdge] = []
    classes: dict[str, str] = {}

    def box(node_id: str, kind: str, label: str, anchors=()) -> str:
        nodes.append(
            GraphNode(node_id, node_id, kind, label, tuple(anchors), wrap=True)
        )
        return node_id

    def wire(sources: list[str], target: str, label: str = "") -> None:
        for source in sources:
            edge_id = f"e_{len(edges) + 1}"
            edges.append(GraphEdge(edge_id, source, target, edge_id, "then", label, ()))

    def words(node: object, fallback: str) -> tuple[str, tuple]:
        quote = grounding.quotes.get(id(node))
        if quote:
            return quote.text, quote.anchors
        written = getattr(
            node, "text", None
        )  # the drafter's wording, with no Act words
        return (written.value if written else fallback), ()

    def seen(ref: Ref) -> str:
        """A reference in a box's label: the section, and whose facts decide it."""
        where = "any offence" if ref.section == ANY_OFFENCE else ref.section
        return f"{where} for the {ref.of.replace('_', ' ')}" if ref.of else where

    def rung(member: Member, entries: list[str]) -> list[str]:
        if isinstance(member, Element):
            text, anchors = words(member, member.name)
            sections = f" {member.joined} ".join(
                dict.fromkeys(
                    [seen(r) for r in member.refers] + [c.section for c in member.cites]
                )
            )
            see = f" (see section {sections})" if sections else ""
            see = see.replace("section any offence", "any offence")
            target = box(
                f"n_{member.name}",
                member.kind,
                f"{_ROLE[member.kind]}: {text}{see}",
                anchors,
            )
            wire(entries, target)
            return [target]
        if member.combinator == "any_of":
            return [e for inner in member.members for e in rung(inner, entries)]
        for inner in member.members:  # in series: each needs the one before it
            entries = rung(inner, entries)
        return entries

    exits = [box("n_start", "statute", f"Section {statute.section}: {statute.title}")]
    for member in statute.elements:
        exits = rung(member, exits)
    for exception in statute.exceptions:
        if exception.text is not None:
            text, anchors = words(exception, exception.label)
        else:
            parts = [words(e, e.name) for e in _elements(exception.members)]
            text = " … ".join(t for t, _ in parts) or exception.label
            anchors = tuple(a for _, found in parts for a in found)
        provisos = [words(e, e.name) for e in _elements(exception.unless)]
        if provisos:  # the box opens the proviso's words as well as the exception's
            text += " (BUT NOT WHERE: " + " … ".join(t for t, _ in provisos) + ")"
            anchors = (*anchors, *(a for _, found in provisos for a in found))
        target = box(f"n_{exception.label}", "exception", f"UNLESS: {text}", anchors)
        wire(exits, target, "unless")
        exits = [target]
    general = [
        number
        for number, other in (provisions or {}).items()
        if other.kind == "general_exception" and is_offence(statute)
    ]
    if general:  # their words are in their own sections, so this box names them
        raised = [
            r for r in (result.raised if result else []) if r in _sections(general)
        ]
        label = f"UNLESS a general exception applies: sections {', '.join(general)}"
        if raised:
            label += f" (raised: {', '.join(raised)})"
        target = box("n_general_exceptions", "exception", label)
        wire(exits, target, "unless")
        exits = [target]
        if result is not None:
            classes[target] = "yes" if raised else "unknown" if result.general else "no"
    for effect in statute.effects:
        text, anchors = words(effect, effect.name)
        target = box(
            f"n_{effect.name}", effect.force, f"{_FORCE[effect.force]}: {text}", anchors
        )
        wire(exits, target, "then")
        exits = [target]
    for number, penalty in enumerate(statute.penalties, 1):
        target = box(
            f"n_penalty_{number}",
            "penalty",
            f"PENALTY: {describe(penalty)}",
            grounding.punishment,
        )
        said = (penalty.when or "").replace("_", " ")  # names read as words on the wire
        label = (
            "in any other case"
            if penalty.otherwise
            else f"when {said}"
            if said
            else "then"
        )
        wire(exits, target, label)
        if result is not None:
            chosen = {p is penalty: v for p, v in result.penalties}.get(True, False)
            classes[target] = (
                _SHOWN[chosen]
                if result.holds
                else _SHOWN[None if result.outcome == "undetermined" else False]
            )
    if not statute.effects and not statute.penalties:
        wire(
            exits, box("n_end", "outcome", f"Section {statute.section} applies"), "then"
        )

    graph = DiagramGraph(
        "interpreted", ("n_start",), tuple(nodes), tuple(edges), (grounding.source,)
    )
    lines = ["flowchart LR"]
    for node in nodes:
        caption = "<br/>".join(
            map(escape_label, wrap(node.label, 42, break_long_words=False))
        )
        lines.append(f'    {node.id}["{caption}"]')
    for edge in edges:
        arrow = f'-->|"{escape_label(edge.label)}"|' if edge.label else "-->"
        lines.append(f"    {edge.source} {edge.id}@{arrow} {edge.target}")
    if result is not None:
        lines += [
            "    classDef yes fill:#dcf5e3,stroke:#2f7d4f,stroke-width:2px",
            "    classDef no fill:#fde2e1,stroke:#b3403a,stroke-width:2px",
            "    classDef unknown fill:#f3f1ea,stroke:#8a8676,stroke-dasharray:4 3",
        ]
        ids = {node.id for node in nodes}
        for name, value in result.values.items():
            if f"n_{name}" in ids:
                classes.setdefault(f"n_{name}", _SHOWN[value])
        for (
            duty
        ) in result.duties:  # a duty is green when complied with, whatever was done
            status = {"complied": "yes", "breached": "no"}.get(duty.status, "unknown")
            classes[f"n_{duty.effect.name}"] = status
        if "n_end" in ids:
            classes["n_end"] = _SHOWN[
                None if result.outcome == "undetermined" else result.holds
            ]
        for shown in ("yes", "no", "unknown"):
            if chosen_ids := [
                node_id for node_id, value in classes.items() if value == shown
            ]:
                lines.append(f"    class {','.join(chosen_ids)} {shown}")
    return graph, "\n".join(lines) + "\n"


def _sections(numbers: list[str]) -> set[str]:
    return {f"section {number}" for number in numbers}


def _elements(members: tuple[Member, ...]) -> list[Element]:
    from .tree import elements_of

    return elements_of(members)
