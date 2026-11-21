import re
import unicodedata

from .diagnostics import CompilerError, Diagnostic
from .graph import DiagramGraph

_ID = re.compile(r"[ne]_[A-Za-z][A-Za-z0-9_]{0,70}")


def escape_label(text: str) -> str:
    parts: list[str] = []
    for char in text.replace("\r\n", "\n"):
        if char == "\n" or char == "\r":
            parts.append(" ⏎ ")
        elif char == "\t":
            parts.append(" ")
        elif unicodedata.category(char).startswith("C"):
            parts.append("�")
        elif char.isalnum() or char in " ,.-":
            parts.append(char)
        else:
            # Mermaid flowcharts support decimal entity codes inside quoted labels.
            parts.append(f"#{ord(char)};")
    return "".join(parts)


def to_mermaid(graph: DiagramGraph) -> str:
    ids = {n.id for n in graph.nodes}
    all_ids = [n.id for n in graph.nodes] + [e.id for e in graph.edges]
    if len(set(all_ids)) != len(all_ids) or any(
        not _ID.fullmatch(key) for key in all_ids
    ):
        raise CompilerError(
            Diagnostic("GRAPH_ID", "Mermaid requires unique, safe graph IDs.")
        )
    if any(e.source not in ids or e.target not in ids for e in graph.edges):
        raise CompilerError(
            Diagnostic("GRAPH_ENDPOINT", "A diagram edge names a missing node.")
        )
    lines = ["flowchart TD"]
    lines.extend(f'    {node.id}["{escape_label(node.label)}"]' for node in graph.nodes)
    lines.extend(
        f'    {edge.source} {edge.id}@-->|"{escape_label(edge.label)}"| {edge.target}'
        for edge in graph.edges
    )
    return "\n".join(lines) + "\n"
