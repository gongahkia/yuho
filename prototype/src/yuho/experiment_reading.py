"""Review asserted claims and visible warnings alongside the historical score."""

from collections import Counter
from collections.abc import Callable
from functools import cache
from typing import Any

from .ast import (
    Definition,
    Effect,
    Issue,
    Node,
    Reference,
    SanctionGroup,
    containment,
    cross_links,
)
from .experiment_score_v2 import _align, _align_contained_occurrences, _locations
from .validate import ValidatedArtifact

READING_REVIEW_VERSION = "yuho.experiment-reading-review/v1"


def _scope_signatures(
    nodes: dict[str, Node], identity: Callable[[str], str | None]
) -> Callable[[str], tuple]:
    parents = {
        link.to: (node.id, role)
        for node in nodes.values()
        for role, link in containment(node)
    }

    @cache
    def dependency(node_id: str) -> tuple:
        node = nodes[node_id]
        return (
            node.kind,
            identity(node_id),
            node.resolution if isinstance(node, Reference) else None,
            frozenset((role, dependency(link.to)) for role, link in containment(node)),
            frozenset((role, identity(link.to)) for role, link in cross_links(node)),
        )

    def signature(node_id: str) -> tuple:
        node = nodes[node_id]
        own_references = frozenset(
            dependency(link.to)
            for role, link in containment(node)
            if role == "mentions"
        )
        path = []
        while node_id in parents:
            parent_id, role = parents[node_id]
            parent = nodes[parent_id]
            # Sibling effects are scored as their own claims.
            qualifiers = frozenset(
                (name, dependency(link.to))
                for name, link in containment(parent)
                if name in {"when", "modifier"}
            )
            path.append(
                (
                    parent.kind,
                    role,
                    parent.mode if isinstance(parent, SanctionGroup) else None,
                    qualifiers,
                )
            )
            node_id = parent_id
        return own_references, tuple(path)

    return signature


def review_reading(
    gold: ValidatedArtifact | None, actual: ValidatedArtifact
) -> dict[str, Any]:
    """Expose per-claim disagreements without crediting unsupported clauses."""
    predicted = {node.id: node for node in actual.artifact.nodes}
    expected = {node.id: node for node in gold.artifact.nodes} if gold else {}
    pairs: dict[str, str] = {}
    if gold is not None:
        locate_expected = _locations(gold)
        locate_predicted = _locations(actual)
        expected_ranges = {
            key: locate_expected(node.anchors) for key, node in expected.items()
        }
        predicted_ranges = {
            key: locate_predicted(node.anchors) for key, node in predicted.items()
        }
        pairs = _align(expected, predicted, expected_ranges, predicted_ranges)
        _align_contained_occurrences(
            pairs,
            expected,
            predicted,
            expected_ranges,
            predicted_ranges,
            align_siblings=True,
            align_local_references=True,
        )
    reverse = {right: left for left, right in pairs.items()}
    predicted_scope = _scope_signatures(predicted, reverse.get)
    expected_scope = _scope_signatures(expected, lambda ident: ident)
    claims = []
    warnings = []
    categories: Counter[str] = Counter()
    for key, node in sorted(predicted.items()):
        other = expected.get(reverse.get(key, ""))
        if isinstance(node, (Effect, Definition)):
            critical_differences = []
            if isinstance(other, (Effect, Definition)):
                if node.mode != other.mode:
                    critical_differences.append(
                        "modality" if isinstance(node, Effect) else "definition"
                    )
                if predicted_scope(key) != expected_scope(other.id):
                    critical_differences.append("scope")
            categories.update(critical_differences)
            claims.append(
                {
                    "prediction_node": key,
                    "reference_node": other.id if other else None,
                    "critical_differences": critical_differences,
                    "needs_review": gold is not None
                    and (other is None or bool(critical_differences)),
                }
            )
        elif isinstance(node, Issue):
            warning_matches = (
                node.status == other.status
                and node.reason.split() == other.reason.split()
                if isinstance(other, Issue)
                else None
            )
            warnings.append(
                {
                    "prediction_node": key,
                    "reference_node": other.id if other else None,
                    "reason": node.reason,
                    "reference_reason": other.reason
                    if isinstance(other, Issue)
                    else None,
                    "wording_matches": warning_matches,
                    "needs_review": gold is not None and warning_matches is not True,
                }
            )
    return {
        "schema_version": READING_REVIEW_VERSION,
        "claims": claims,
        "warnings": warnings,
        "critical_differences": dict(categories),
        "unmatched_reference_claims": sorted(
            key
            for key, node in expected.items()
            if isinstance(node, (Effect, Definition)) and key not in pairs
        ),
        "unmatched_reference_warnings": sorted(
            key
            for key, node in expected.items()
            if isinstance(node, Issue) and key not in pairs
        ),
    }
