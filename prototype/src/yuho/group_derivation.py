"""Compare an interpretation with a complete derivation from a known source grammar."""

from collections.abc import Iterator

from .ast import Artifact, EnrichedArtifact, Link, Node, containment


def _ordered_nodes(artifact: Artifact | EnrichedArtifact) -> Iterator[Node]:
    by_id = {node.id: node for node in artifact.nodes}
    pending = list(reversed(artifact.roots))
    while pending:
        node = by_id[pending.pop()]
        yield node
        pending.extend(link.to for _, link in reversed(containment(node)))


def same_derivation(
    left: Artifact | EnrichedArtifact, right: Artifact | EnrichedArtifact
) -> bool:
    """Compare every node, ordered role, cross-link and byte range; IDs are incidental."""
    if (
        left.status != right.status
        or len(left.roots) != len(right.roots)
        or len(left.nodes) != len(right.nodes)
    ):
        return False
    pairs = tuple(zip(_ordered_nodes(left), _ordered_nodes(right), strict=True))
    names = {a.id: b.id for a, b in pairs}

    def rename(link: Link) -> Link:
        return link.model_copy(update={"to": names[link.to]})

    for a, b in pairs:
        if type(a) is not type(b):
            return False
        updates: dict[str, object] = {"id": b.id}
        for field in type(a).model_fields:
            value = getattr(a, field)
            if isinstance(value, Link):
                updates[field] = rename(value)
            elif isinstance(value, tuple) and value and isinstance(value[0], Link):
                updates[field] = tuple(map(rename, value))
        if a.model_copy(update=updates) != b:
            return False
    return True
