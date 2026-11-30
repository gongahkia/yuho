from collections import Counter, defaultdict
from dataclasses import dataclass, replace

from .ast import (
    Atom,
    Conditional,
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


@dataclass(frozen=True, slots=True)
class _PermitOption:
    owner: Effect
    parent: Effect
    reference: Reference
    mention_id: str
    citation: tuple[Anchor, ...]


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


def _permit_options(
    root_ids: tuple[str, ...], by_id: dict[str, Node]
) -> list[_PermitOption]:
    roots = set(root_ids)
    options = []
    for owner_id in root_ids:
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
        options.append(
            _PermitOption(
                owner,
                parent,
                ref,
                f"e_{owner.id}_{owner.references.index(mention) + 1}",
                tuple(
                    dict.fromkeys((*ref.anchors, *mention.anchors, *ref.target.anchors))
                ),
            )
        )
    return options


def _scope_notes(
    roots: tuple[Node, ...], sources: dict[str, bytes]
) -> tuple[GraphEdge, ...]:
    def separated_only_by_commas(data: bytes, start: int, end: int) -> bool:
        return start <= end and not data[start:end].decode().replace(",", "").strip()

    issues = sorted(
        (
            root
            for root in roots
            if isinstance(root, Issue)
            and root.status == "ambiguous"
            and len(root.anchors) == 1
        ),
        key=lambda issue: (issue.anchors[0].source_id, issue.anchors[0].start),
    )
    runs: list[list[Issue]] = []
    for issue in issues:
        (span,) = issue.anchors
        if runs:
            (prior,) = runs[-1][-1].anchors
            if prior.source_id == span.source_id and separated_only_by_commas(
                sources[span.source_id], prior.end, span.start
            ):
                runs[-1].append(issue)
                continue
        runs.append([issue])

    rules = [root for root in roots if isinstance(root, Conditional)]
    notes: list[GraphEdge] = []
    for run in runs:
        first, last = run[0].anchors[0], run[-1].anchors[0]
        data = sources[first.source_id]
        owners = []
        for rule in rules:
            spans = [span for span in rule.anchors if span.source_id == first.source_id]
            if any(
                separated_only_by_commas(data, span.end, first.start) for span in spans
            ) and any(
                separated_only_by_commas(data, last.end, span.start) for span in spans
            ):
                owners.append(rule)
        # Bracketing evidence is source context. Multiple eligible rules leave the note separate.
        if len(owners) == 1:
            notes.extend(
                GraphEdge(
                    f"e_{issue.id}_note",
                    f"n_{owners[0].id}",
                    f"n_{issue.id}",
                    issue.id,
                    "scope_note",
                    "scope unresolved",
                    issue.anchors,
                )
                for issue in run
            )
    return tuple(notes)


def project_for_rendering(validated: ValidatedArtifact) -> DiagramGraph:
    graph = project(validated)
    artifact = validated.artifact
    by_id = {node.id: node for node in artifact.nodes}
    sources = {source.id: source.original_bytes() for source in graph.sources}
    removed_refs: set[str] = set()
    changed_edges: dict[str, GraphEdge | None] = {}
    subjects: dict[str, tuple[str, tuple[Anchor, ...]]] = {}
    siblings: dict[tuple[str, Anchor, tuple[Anchor, ...]], list[_PermitOption]] = (
        defaultdict(list)
    )
    for option in _permit_options(artifact.roots, by_id):
        owner, parent, ref = option.owner, option.parent, option.reference
        count = len(parent.anchors)
        if (
            len(owner.anchors) > count
            and owner.anchors[:count] == parent.anchors
            and set(ref.anchors).issubset(parent.anchors)
        ):
            subjects[owner.id] = (parent.id, owner.anchors[count:])
            removed_refs.add(ref.id)
            changed_edges[option.mention_id] = None
            reference_id = f"e_{ref.id}_1"
            changed_edges[reference_id] = GraphEdge(
                reference_id,
                f"n_{parent.id}",
                f"n_{owner.id}",
                ref.id,
                "scope",
                "may cover",
                option.citation,
            )
        elif len(owner.anchors) >= 2:
            siblings[parent.id, owner.anchors[0], option.citation].append(option)

    headings: dict[str, GraphNode] = {}
    for options in siblings.values():
        if len(options) < 2:
            continue
        opening = _shared_opening(options)
        tails = [option.owner.anchors[len(opening) :] for option in options]
        if len(set(tails)) < 2:
            continue
        first = options[0]
        heading_id = f"n_{first.reference.id}"
        headings[first.owner.id] = GraphNode(
            heading_id,
            first.reference.id,
            "scope",
            _effect_caption("permit", opening, sources),
            opening,
        )
        for option, tail in zip(options, tails, strict=True):
            owner, ref = option.owner, option.reference
            subjects[owner.id] = (first.reference.id, tail)
            removed_refs.add(ref.id)
            changed_edges[option.mention_id] = GraphEdge(
                option.mention_id,
                heading_id,
                f"n_{owner.id}",
                owner.id,
                "scope",
                "may cover",
                tuple(dict.fromkeys((*opening, *option.citation))),
            )
            if option is not first:
                changed_edges[f"e_{ref.id}_1"] = None

    heading_refs = {heading.ast_id for heading in headings.values()}
    uses: dict[str, Counter[Anchor]] = defaultdict(Counter)
    for group_id, subject in subjects.values():
        uses[group_id].update(set(subject))
    nodes = []
    for node in graph.nodes:
        if heading := headings.get(node.ast_id):
            nodes.append(heading)
        if node.ast_id in removed_refs:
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
                    label=_effect_caption(
                        "" if parent_id in heading_refs else effect.mode,
                        subject,
                        sources,
                    ),
                    anchors=(focus, *node.anchors[:index], *node.anchors[index + 1 :]),
                )
            elif len(node.anchors) > 1 and node.label.endswith("…"):
                node = replace(
                    node, label=_effect_caption(effect.mode, node.anchors, sources)
                )
        nodes.append(node)
    edges = tuple(
        replacement
        for edge in graph.edges
        if (replacement := changed_edges.get(edge.id, edge)) is not None
    )
    notes = (
        _scope_notes(tuple(by_id[key] for key in artifact.roots), sources)
        if graph.status == "partial"
        else ()
    )
    return replace(
        graph,
        roots=tuple(
            headings[root[2:]].id if root[2:] in headings else root
            for root in graph.roots
            if root[2:] in headings or root[2:] not in subjects
        ),
        nodes=tuple(nodes),
        edges=(*edges, *notes),
    )


def _shared_opening(options: list[_PermitOption]) -> tuple[Anchor, ...]:
    opening = []
    # Leave one span for the individual subject even if its full text is shared.
    for aligned in zip(
        *(option.owner.anchors[:-1] for option in options), strict=False
    ):
        if any(anchor != aligned[0] for anchor in aligned[1:]):
            break
        opening.append(aligned[0])
    return tuple(opening)


def _effect_caption(
    mode: str, anchors: tuple[Anchor, ...], sources: dict[str, bytes]
) -> str:
    parts = [
        " ".join(sources[anchor.source_id][anchor.start : anchor.end].decode().split())
        for anchor in anchors
    ]
    prefix = f"{mode.upper()}: " if mode else ""
    separator = " … "
    room = _LABEL_LIMIT - len(prefix) - len(separator) * (len(parts) - 1)
    if room < len(parts):
        return (prefix + separator.join(parts))[: _LABEL_LIMIT - 1] + "…"
    # Keep the final subject intact where the earlier fragments can still provide context.
    last = len(parts) - 1
    indices = sorted(range(len(parts)), key=lambda idx: len(parts[idx]))
    if last and len(parts[last]) + sum(min(len(p), 24) for p in parts[:last]) <= room:
        room -= len(parts[last])
        indices.remove(last)
    remaining = len(indices)
    for index in indices:
        part = parts[index]
        cap = room // remaining
        if len(part) > cap:
            # Joining the two ends of a source span can hide a negation or qualification.
            marker = "…" if index == last else ""
            end = cap - len(marker)
            head = part[:end]
            if part[end] != " ":
                head = head.rpartition(" ")[0] or head
            parts[index] = head.rstrip() + marker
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
