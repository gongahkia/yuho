from collections import Counter, defaultdict
from dataclasses import dataclass, replace

from .ast import (
    Atom,
    Definition,
    Effect,
    Interpretation,
    Issue,
    Node,
    Reference,
    SanctionGroup,
    containment,
    cross_links,
)
from .source import Anchor, Source
from .validate import ValidatedArtifact

_EDGE_LABELS = {
    "when": "when",
    "then": "then",
    "otherwise": "otherwise (stated)",
    "member": "member",
    "sanction": "sanction",
    "operand": "negates",
    "qualifies": "qualified statement",
    "modifier": "modified by",
    "exception_when": "exception condition",
    "exception_to": "exception to",
    "subject_to": "subject to",
    "mentions": "mentions",
    "refers_to": "refers to",
}
_LABEL_LIMIT = 160


@dataclass(frozen=True, slots=True)
class GraphNode:
    id: str
    ast_id: str
    kind: str
    label: str
    anchors: tuple[Anchor, ...]


@dataclass(frozen=True, slots=True)
class GraphEdge:
    id: str
    source: str
    target: str
    ast_id: str
    kind: str
    label: str
    anchors: tuple[Anchor, ...]


@dataclass(frozen=True, slots=True)
class DiagramGraph:
    status: Interpretation
    roots: tuple[str, ...]
    nodes: tuple[GraphNode, ...]
    edges: tuple[GraphEdge, ...]
    sources: tuple[Source, ...]


def project(validated: ValidatedArtifact) -> DiagramGraph:
    artifact = validated.artifact
    sources = {source.id: source.original_bytes() for source in artifact.sources}
    by_id = {node.id: node for node in artifact.nodes}
    nodes: list[GraphNode] = []
    edges: list[GraphEdge] = []
    pending = list(reversed(artifact.roots))
    while pending:
        node = by_id[pending.pop()]
        node_id = f"n_{node.id}"
        anchors = node.anchors
        if isinstance(node, Definition):
            anchors = (*anchors, *node.term, *node.meaning)
        nodes.append(
            GraphNode(node_id, node.id, node.kind, _label(node, sources), anchors)
        )
        owned = containment(node)
        for index, (role, link) in enumerate((*owned, *cross_links(node)), start=1):
            edges.append(
                GraphEdge(
                    f"e_{node.id}_{index}",
                    node_id,
                    f"n_{link.to}",
                    node.id,
                    role,
                    _EDGE_LABELS[role],
                    link.anchors,
                )
            )
        pending.extend(link.to for _, link in reversed(owned))
    return DiagramGraph(
        artifact.status,
        tuple(f"n_{key}" for key in artifact.roots),
        tuple(nodes),
        tuple(edges),
        artifact.sources,
    )


def project_for_rendering(validated: ValidatedArtifact) -> DiagramGraph:
    graph = project(validated)
    artifact = validated.artifact
    by_id = {node.id: node for node in artifact.nodes}
    roots = set(artifact.roots)
    scopes: dict[str, GraphEdge] = {}
    subjects: dict[str, tuple[str, tuple[Anchor, ...]]] = {}
    uses: dict[str, Counter[Anchor]] = defaultdict(Counter)
    for owner_id in artifact.roots:
        owner = by_id[owner_id]
        if not isinstance(owner, Effect) or owner.mode != "permit":
            continue
        local = [
            link
            for link in owner.references
            if isinstance(ref := by_id[link.to], Reference) and ref.target is not None
        ]
        if len(local) != 1:
            continue
        # A sole local reference lets this option sit below its power without a return path.
        mention = local[0]
        ref = by_id[mention.to]
        assert isinstance(ref, Reference) and ref.target is not None
        parent = by_id[ref.target.to]
        if (
            parent.id not in roots
            or not isinstance(parent, Effect)
            or parent.mode != "permit"
        ):
            continue
        count = len(parent.anchors)
        if (
            len(owner.anchors) <= count
            or owner.anchors[:count] != parent.anchors
            or not set(ref.anchors).issubset(parent.anchors)
        ):
            continue
        subject = owner.anchors[count:]
        subjects[owner.id] = (parent.id, subject)
        uses[parent.id].update(set(subject))
        scopes[ref.id] = GraphEdge(
            f"e_{ref.id}_1",
            f"n_{parent.id}",
            f"n_{owner.id}",
            ref.id,
            "scope",
            "may cover",
            tuple(dict.fromkeys((*ref.anchors, *mention.anchors, *ref.target.anchors))),
        )

    sources = {source.id: source.original_bytes() for source in graph.sources}
    nodes = []
    for node in graph.nodes:
        if node.ast_id in scopes:
            continue
        if node.kind == "effect":
            effect = by_id[node.ast_id]
            assert isinstance(effect, Effect)
            if scoped := subjects.get(node.ast_id):
                parent_id, subject = scoped
                # Show the clause specific to this option first when opening its source evidence.
                focus = next(
                    (anchor for anchor in subject if uses[parent_id][anchor] == 1),
                    subject[0],
                )
                index = node.anchors.index(focus)
                node = replace(
                    node,
                    label=_effect_caption(effect.mode, subject, sources),
                    anchors=(focus, *node.anchors[:index], *node.anchors[index + 1 :]),
                )
            elif len(node.anchors) > 1 and node.label.endswith("…"):
                node = replace(
                    node, label=_effect_caption(effect.mode, node.anchors, sources)
                )
        nodes.append(node)
    removed = {f"n_{key}" for key in scopes}
    edges = tuple(
        scopes.get(edge.ast_id, edge)
        for edge in graph.edges
        if edge.kind != "mentions" or edge.target not in removed
    )
    return replace(
        graph,
        roots=tuple(root for root in graph.roots if root[2:] not in subjects),
        nodes=tuple(nodes),
        edges=edges,
    )


def _effect_caption(
    mode: str, anchors: tuple[Anchor, ...], sources: dict[str, bytes]
) -> str:
    parts = [
        " ".join(sources[anchor.source_id][anchor.start : anchor.end].decode().split())
        for anchor in anchors
    ]
    prefix = f"{mode.upper()}: "
    separator = " … "
    room = _LABEL_LIMIT - len(prefix) - len(separator) * (len(parts) - 1)
    if room < len(parts):
        return (prefix + separator.join(parts))[: _LABEL_LIMIT - 1] + "…"
    # Short fragments free up room for the substantive clauses.
    remaining = len(parts)
    for index in sorted(range(len(parts)), key=lambda idx: len(parts[idx])):
        part = parts[index]
        cap = room // remaining
        if len(part) > cap:
            head = (cap - 1) * 2 // 3
            tail = cap - head - 1
            start = part[:head].rpartition(" ")[0] or part[:head]
            end = (part[-tail:].partition(" ")[2] or part[-tail:]) if tail else ""
            parts[index] = start.rstrip() + "…" + end.lstrip()
        room -= len(parts[index])
        remaining -= 1
    return prefix + separator.join(parts)


def _label(node: Node, sources: dict[str, bytes]) -> str:
    def excerpt(anchors: tuple[Anchor, ...]) -> str:
        return " … ".join(
            sources[a.source_id][a.start : a.end].decode("utf-8") for a in anchors
        )

    match node:
        case Atom():
            label = excerpt(node.anchors)
        case Effect(mode=mode):
            label = f"{mode.upper()}: {excerpt(node.anchors)}"
        case SanctionGroup(mode=mode):
            label = {
                "one_of": "ONE OPTION",
                "all_of": "APPLY TOGETHER",
                "one_or_more": "ONE OR ANY COMBINATION",
            }[mode]
        case Definition(mode=mode):
            label = f"{excerpt(node.term)} {mode} {excerpt(node.meaning)}"
        case Reference(resolution=resolution):
            text = excerpt(node.anchors)
            label = (
                text
                if resolution == "local"
                else f"{resolution.replace('_', ' ')}: {text}"
            )
        case Issue(status=status, reason=reason):
            label = f"{status.upper()}: {reason}"
        case _:
            label = (
                "IF"
                if node.kind == "conditional"
                else node.kind.replace("_", " ").upper()
            )
    # Only display labels are shortened. The source map retains all evidence.
    return label if len(label) <= _LABEL_LIMIT else label[: _LABEL_LIMIT - 1] + "…"


def source_map(graph: DiagramGraph) -> dict[str, object]:
    return {
        "schema_version": "yuho.source-map/v1",
        "status": graph.status,
        "roots": graph.roots,
        "sources": [
            source.model_dump(mode="json", exclude={"text"}) for source in graph.sources
        ],
        "nodes": [
            {
                "id": n.id,
                "ast_id": n.ast_id,
                "kind": n.kind,
                "label": n.label,
                "anchors": [a.model_dump(mode="json") for a in n.anchors],
            }
            for n in graph.nodes
        ],
        "edges": [
            {
                "id": e.id,
                "ast_id": e.ast_id,
                "source": e.source,
                "target": e.target,
                "kind": e.kind,
                "anchors": [a.model_dump(mode="json") for a in e.anchors],
            }
            for e in graph.edges
        ],
    }
