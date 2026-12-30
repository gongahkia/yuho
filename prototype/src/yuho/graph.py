"""A diagram as nodes and edges, each tied to the words of the Act it stands for."""

from dataclasses import dataclass
from typing import Literal

from .source import Anchor, Source

Interpretation = Literal["interpreted", "partial", "ambiguous", "unsupported"]


@dataclass(frozen=True, slots=True)
class GraphNode:
    id: str
    ast_id: str
    kind: str
    label: str
    anchors: tuple[Anchor, ...]
    wrap: bool = False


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
