from dataclasses import dataclass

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
    return label if len(label) <= 160 else label[:159] + "…"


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
