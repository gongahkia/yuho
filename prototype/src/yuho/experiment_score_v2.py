"""Separate graph structure from evidence while retaining the v1 strict score."""

from collections import Counter
from collections.abc import Callable
from functools import cache
from typing import Any

from .ast import Definition, Node, Reference, containment, cross_links
from .experiment_inputs import layout_key
from .experiment_score import compare as compare_v1
from .experiment_score import differences as differences_v1
from .experiment_score import meaning
from .source import Anchor
from .validate import ValidatedArtifact

SCORING_VERSION = "yuho.experiment-scoring/v2"

type Ranges = tuple[tuple[int, int, int], ...]
type Edge = tuple[str, str, str]
type AnchoredTree = tuple[str, Ranges, tuple[tuple[str, AnchoredTree], ...]]

MATERIAL_KINDS = {
    "atom": "condition",
    "effect": "effect",
    "definition": "definition",
    "temporal": "attachment",
    "reference": "external_reference",
}


def _locations(validated: ValidatedArtifact) -> Callable[[tuple[Anchor, ...]], Ranges]:
    offsets: dict[str, tuple[int, dict[int, int]]] = {}
    for index, source in enumerate(validated.artifact.sources):
        byte = position = 0
        by_byte = {0: 0}
        for char in source.text:
            byte += len(char.encode("utf-8"))
            position += not char.isspace()
            by_byte[byte] = position
        offsets[source.id] = index, by_byte

    def locate(anchors: tuple[Anchor, ...]) -> Ranges:
        return tuple(
            sorted(
                (index, offsets_by_byte[anchor.start], offsets_by_byte[anchor.end])
                for anchor in anchors
                for index, offsets_by_byte in (offsets[anchor.source_id],)
            )
        )

    return locate


def _coverage(ranges: Ranges) -> Ranges:
    spans: list[tuple[int, int, int]] = []
    for source, start, end in ranges:
        if spans and spans[-1][0] == source and start <= spans[-1][2]:
            _, left, right = spans[-1]
            spans[-1] = source, left, max(right, end)
        else:
            spans.append((source, start, end))
    return tuple(spans)


def _covers(wider: Ranges, narrower: Ranges) -> bool:
    return all(
        any(
            src == source and left <= start and end <= right
            for src, left, right in wider
        )
        for source, start, end in narrower
    )


def _unique_pairs(candidates: list[tuple[str, str]]) -> dict[str, str]:
    ref_counts = Counter(left for left, _ in candidates)
    pred_counts = Counter(right for _, right in candidates)
    return {
        left: right
        for left, right in candidates
        if ref_counts[left] == pred_counts[right] == 1
    }


def _align(
    expected: dict[str, Node],
    actual: dict[str, Node],
    reference_ranges: dict[str, Ranges],
    prediction_ranges: dict[str, Ranges],
) -> dict[str, str]:
    ref_coverage = {key: _coverage(r) for key, r in reference_ranges.items()}
    pred_coverage = {key: _coverage(r) for key, r in prediction_ranges.items()}
    pairs: dict[str, str] = {}
    # Resolve exact locations first. Containment is a fallback only when
    # both unmatched occurrences have a unique same-kind counterpart.
    for allow_containment in (False, True):
        free_prediction = actual.keys() - pairs.values()
        candidates = [
            (left, right)
            for left, reference in expected.items()
            if left not in pairs
            for right in free_prediction
            if reference.kind == actual[right].kind
            and (
                ref_coverage[left] == pred_coverage[right]
                or (
                    allow_containment
                    and (
                        _covers(ref_coverage[left], pred_coverage[right])
                        or _covers(pred_coverage[right], ref_coverage[left])
                    )
                )
            )
        ]
        pairs.update(_unique_pairs(candidates))
    return pairs


def _align_contained_occurrences(
    pairs: dict[str, str],
    expected: dict[str, Node],
    actual: dict[str, Node],
    reference_ranges: dict[str, Ranges],
    prediction_ranges: dict[str, Ranges],
    *,
    align_siblings: bool = False,
    align_local_references: bool = False,
) -> None:
    def relations(
        nodes: dict[str, Node],
    ) -> tuple[dict[str, tuple[str, str]], dict[str, set[tuple[str, str]]]]:
        owners = {}
        children = {}
        for ident, node in nodes.items():
            children[ident] = {(role, link.to) for role, link in containment(node)}
            owners.update({child: (ident, role) for role, child in children[ident]})
        return owners, children

    ref_owners, ref_children = relations(expected)
    pred_owners, pred_children = relations(actual)

    @cache
    def signature(left: bool, ident: str) -> AnchoredTree:
        nodes, ranges, children = (
            (expected, reference_ranges, ref_children)
            if left
            else (actual, prediction_ranges, pred_children)
        )
        return (
            nodes[ident].kind,
            ranges[ident],
            tuple(
                sorted(
                    (role, signature(left, child)) for role, child in children[ident]
                )
            ),
        )

    while True:
        matched = set(pairs.values())
        candidates = []
        for left in expected.keys() - pairs.keys():
            associated = {
                (role, pairs[child])
                for role, child in ref_children[left]
                if child in pairs
            }
            parent, role = ref_owners.get(left, ("", ""))
            paired_parent = pairs.get(parent)
            source = reference_ranges[left]
            for right in actual.keys() - matched:
                if expected[left].kind != actual[right].kind:
                    continue
                target = prediction_ranges[right]
                if not any(
                    a == b and x < v and u < y
                    for a, x, y in source
                    for b, u, v in target
                ):
                    continue
                if associated and associated != {
                    edge for edge in pred_children[right] if edge[1] in matched
                }:
                    continue
                if associated or (
                    (paired_parent, role) == pred_owners.get(right)
                    and (_covers(source, target) or _covers(target, source))
                ):
                    candidates.append((left, right))
        found = _unique_pairs(candidates)
        if not found and align_siblings:
            # A shared scope can contain several same-kind modifiers at the same bytes.
            found = _unique_pairs(
                [
                    (left, right)
                    for left, right in candidates
                    if signature(True, left) == signature(False, right)
                ]
            )
        if not found and align_local_references:
            # Reference candidates already share a paired owner and owning role.
            # Use established destination pairs to distinguish the same citation span.
            found = _unique_pairs(
                [
                    (left, right)
                    for left, right in candidates
                    if isinstance(ref := expected[left], Reference)
                    and isinstance(pred := actual[right], Reference)
                    and ref.target is not None
                    and pred.target is not None
                    and reference_ranges[left] == prediction_ranges[right]
                    and pairs.get(ref.target.to) == pred.target.to
                ]
            )
        if not found:
            return
        pairs.update(found)


def _edges(validated: ValidatedArtifact) -> dict[Edge, tuple[Anchor, ...]]:
    return {
        (node.id, role, link.to): link.anchors
        for node in validated.artifact.nodes
        for role, link in (*containment(node), *cross_links(node))
    }


def _edge_category(role: str) -> str:
    if role in ("qualifies", "modifier", "subject_to", "exception_to", "refers_to"):
        return "attachment"
    if role in ("member", "operand"):
        return "operator_scope"
    return "scope"


def _node_evidence(
    node: Node, locate: Callable[[tuple[Anchor, ...]], Ranges]
) -> dict[str, Ranges]:
    evidence = {"anchors": locate(node.anchors)}
    if isinstance(node, Definition):
        evidence.update(term=locate(node.term), meaning=locate(node.meaning))
    return evidence


def compare(
    gold: ValidatedArtifact | None,
    actual: ValidatedArtifact,
    *,
    align_containment: bool = False,
    align_siblings: bool = False,
    align_local_references: bool = False,
) -> dict[str, Any]:
    legacy = compare_v1(meaning(gold) if gold is not None else None, meaning(actual))
    if gold is None:
        return {
            **legacy,
            "topology_match": None,
            "evidence_match": None,
            "legacy_v1": legacy,
        }

    reference, prediction = gold.artifact, actual.artifact
    if [layout_key(s.text) for s in reference.sources] != [
        layout_key(s.text) for s in prediction.sources
    ]:
        raise ValueError(
            "Scoring requires the same source wording in the same source order."
        )

    expected_nodes = {node.id: node for node in reference.nodes}
    actual_nodes = {node.id: node for node in prediction.nodes}
    locate_ref, locate_pred = _locations(gold), _locations(actual)
    ref_ranges = {key: locate_ref(node.anchors) for key, node in expected_nodes.items()}
    pred_ranges = {key: locate_pred(node.anchors) for key, node in actual_nodes.items()}
    pairs = _align(expected_nodes, actual_nodes, ref_ranges, pred_ranges)
    if align_containment:
        _align_contained_occurrences(
            pairs,
            expected_nodes,
            actual_nodes,
            ref_ranges,
            pred_ranges,
            align_siblings=align_siblings,
            align_local_references=align_local_references,
        )
    reverse = {right: left for left, right in pairs.items()}

    evidence = []
    for left, right in sorted(pairs.items()):
        ref_evidence = _node_evidence(expected_nodes[left], locate_ref)
        pred_evidence = _node_evidence(actual_nodes[right], locate_pred)
        if ref_evidence != pred_evidence:
            evidence.append(
                {
                    "reference_node": left,
                    "prediction_node": right,
                    "expected": ref_evidence,
                    "actual": pred_evidence,
                }
            )

    reference_edges, actual_edges = _edges(gold), _edges(actual)
    mapped_reference = {
        key: locate_ref(anchors)
        for key, anchors in reference_edges.items()
        if key[0] in pairs and key[2] in pairs
    }
    mapped_actual = {
        (reverse[left], role, reverse[right]): locate_pred(anchors)
        for (left, role, right), anchors in actual_edges.items()
        if left in reverse and right in reverse
    }
    changed_links = [
        {
            "reference_link": key,
            "prediction_link": (pairs[key[0]], key[1], pairs[key[2]]),
            "expected": mapped_reference[key],
            "actual": mapped_actual[key],
        }
        for key in sorted(mapped_reference.keys() & mapped_actual.keys())
        if mapped_reference[key] != mapped_actual[key]
    ]

    expected_shape = meaning(gold, include_wording=False)
    actual_shape = meaning(actual, include_wording=False)
    shape_changes = differences_v1(expected_shape, actual_shape)
    link_changes = {
        "missing": sorted(mapped_reference.keys() - mapped_actual.keys()),
        "unexpected": sorted(mapped_actual.keys() - mapped_reference.keys()),
    }
    moved_roots = set(reference.roots).intersection(pairs) ^ {
        reverse[root] for root in prediction.roots if root in reverse
    }
    structural_errors = set(shape_changes)
    structural_errors.update(
        _edge_category(role) for links in link_changes.values() for _, role, _ in links
    )
    if moved_roots:
        structural_errors.add("roots")
    if expected_shape.tree != actual_shape.tree and not structural_errors:
        structural_errors.add("tree_structure")

    unpaired = {
        "reference": [
            {"node": key, "kind": node.kind, "anchors": ref_ranges[key]}
            for key, node in sorted(expected_nodes.items())
            if key not in pairs
        ],
        "prediction": [
            {"node": key, "kind": node.kind, "anchors": pred_ranges[key]}
            for key, node in sorted(actual_nodes.items())
            if key not in reverse
        ],
    }
    uncertain = any(unpaired.values())
    topology_match = False if structural_errors else None if uncertain else True
    incomplete_evidence = uncertain or any(link_changes.values())
    evidence_match = (
        False if evidence or changed_links else None if incomplete_evidence else True
    )
    delta: dict[str, Any] = {}
    if structural_errors:
        delta["topology"] = {
            "categories": sorted(structural_errors),
            "shape": shape_changes,
            "links": link_changes,
            "root_membership": sorted(moved_roots),
        }
    if evidence or changed_links:
        delta["source_evidence"] = {"nodes": evidence, "links": changed_links}
    if uncertain or reference.status != prediction.status:
        delta["unresolved"] = {
            "unpaired": unpaired,
            "interpretation_status": [reference.status, prediction.status],
        }

    material_errors = {
        MATERIAL_KINDS[item["kind"]]
        for side in unpaired.values()
        for item in side
        if item["kind"] in MATERIAL_KINDS
    }
    if material_errors:
        delta["material"] = {
            "categories": sorted(material_errors),
            "possible_omissions": [
                item for item in unpaired["reference"] if item["kind"] in MATERIAL_KINDS
            ],
            "possible_inventions": [
                item
                for item in unpaired["prediction"]
                if item["kind"] in MATERIAL_KINDS
            ],
        }

    exact = legacy["exact_match"] and not delta
    abstained = prediction.status != "interpreted"
    critical = structural_errors | material_errors
    if reference.status != "interpreted":
        critical.add("overinterpretation")
    return {
        "reference_status": reference.status,
        "exact_match": exact,
        "full_interpretation_match": exact and not abstained,
        "correct_abstention": exact and abstained,
        "critical_errors": [] if abstained else sorted(critical),
        "topology_match": topology_match,
        "evidence_match": evidence_match,
        "differences": delta,
        "manual_adjudication": not exact,
        "legacy_v1": legacy,
    }
