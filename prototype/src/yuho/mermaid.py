import re
import unicodedata
from textwrap import wrap

from .diagnostics import CompilerError, Diagnostic
from .graph import DiagramGraph

_ID = re.compile(r"[ne]_[A-Za-z][A-Za-z0-9_]{0,70}")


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
    powers = {edge.source for edge in graph.edges if edge.kind == "scope"}
    provisions = any(node.kind == "proposition" for node in graph.nodes)
    lines = ["flowchart LR" if powers or provisions else "flowchart TD"]
    for node in graph.nodes:
        # Only generated line breaks use markup. The original wording stays escaped.
        if node.wrap and "\n" not in node.label and "\r" not in node.label:
            parts = wrap(node.label, 80, break_long_words=False, break_on_hyphens=False)
            caption = "<br/>".join(map(escape_label, parts))
        else:
            caption = escape_label(node.label)
        lines.append(f'    {node.id}["{caption}"]')
    for edge in graph.edges:
        if edge.kind in {
            "scope_note",
            "unresolved_alternative",
            "sentencing_context",
            "wording",
            "withheld_quote",
        }:
            arrow = "-.-"
        elif powers and edge.kind in ("mentions", "refers_to"):
            arrow = "-.->"
        else:
            arrow = "-->"
        lines.append(
            f'    {edge.source} {edge.id}@{arrow}|"{escape_label(edge.label)}"| {edge.target}'
        )
    if powers:
        power_ids = ",".join(node.id for node in graph.nodes if node.id in powers)
        lines.append("    classDef power fill:#eee7fa,stroke:#695296,stroke-width:2px")
        lines.append(f"    class {power_ids} power")
    return "\n".join(lines) + "\n"
