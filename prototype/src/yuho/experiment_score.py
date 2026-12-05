"""Provision-level comparison of already validated, source-aligned interpretations."""

from collections import Counter
from dataclasses import dataclass
from typing import Any

from .ast import (
    Atom,
    Definition,
    Effect,
    Issue,
    Node,
    Reference,
    SanctionGroup,
    TemporalModifier,
    containment,
    cross_links,
)
from .experiment_inputs import layout_key
from .source import Anchor
from .validate import ValidatedArtifact

SCORING_VERSION = "yuho.experiment-scoring/v1"


@dataclass(frozen=True)
class Meaning:
    status: str
    tree: tuple
    features: dict[str, Counter]


def meaning(validated: ValidatedArtifact, *, include_wording: bool = True) -> Meaning:
    artifact = validated.artifact
    nodes = {node.id: node for node in artifact.nodes}
    sources = {src.id: src for src in artifact.sources}
    offsets = {}
    for src in artifact.sources:
        byte = position = 0
        locations = {0: 0}
        for char in src.text:
            byte += len(char.encode("utf-8"))
            position += not char.isspace()
            locations[byte] = position
        offsets[src.id] = locations

    def wording(anchors: tuple[Anchor, ...]) -> tuple:
        return tuple(
            sorted(
                (
                    offsets[a.source_id][a.start],
                    offsets[a.source_id][a.end],
                    layout_key(sources[a.source_id].recover_text(a)),
                )
                for a in anchors
            )
        )

    def label(node: Node) -> tuple:
        if not include_wording:
            return ()
        match node:
            case (
                Atom()
                | Effect()
                | Reference()
                | Issue()
                | SanctionGroup()
                | TemporalModifier()
            ):
                return wording(node.anchors)
            case Definition():
                return (wording(node.term), wording(node.meaning))
            case _:
                return ()

    def value(node: Node) -> str:
        match node:
            case Effect() | Definition() | SanctionGroup():
                return node.mode
            case TemporalModifier():
                return node.relation
            case Reference():
                return node.resolution
            case Issue():
                return node.status
            case _:
                return ""

    def tree(node: Node) -> tuple:
        children = [(role, tree(nodes[link.to])) for role, link in containment(node)]
        # Role and membership are semantic. Peer serialization order is immaterial.
        return (node.kind, label(node), value(node), tuple(sorted(children)))

    roots = tuple(sorted(tree(nodes[root]) for root in artifact.roots))
    features: dict[str, Counter] = {
        key: Counter()
        for key in (
            "condition",
            "operator_scope",
            "modality",
            "effect",
            "definition",
            "external_reference",
            "attachment",
            "scope",
            "unresolved",
        )
    }

    def add(key: str, *item: object) -> None:
        features[key][item] += 1

    def visit(node: Node, path: tuple) -> None:
        links = containment(node)
        match node:
            case Atom():
                add("condition", label(node))
            case Effect():
                add("effect", label(node))
                add("modality", label(node), node.mode)
            case Definition():
                add("definition", label(node), node.mode)
            case Reference():
                add("external_reference", label(node), node.resolution)
            case Issue():
                add("unresolved", label(node), node.status)
        if node.kind in ("all", "any", "not", "sanction_group"):
            add("operator_scope", tree(node))
        for role, link in links:
            target = nodes[link.to]
            if role in ("qualifies", "modifier", "subject_to"):
                add("attachment", role, path, tree(node), tree(target))
            elif role in (
                "when",
                "then",
                "otherwise",
                "mentions",
                "exception_when",
                "temporal_event",
            ):
                add("scope", role, path, tree(node), tree(target))
            visit(target, (*path, (role, node.kind)))

    for root in artifact.roots:
        visit(nodes[root], ())
    for node in artifact.nodes:
        for role, link in cross_links(node):
            target = nodes[link.to]
            # The target's anchored occurrence also distinguishes identical sibling clauses.
            add(
                "attachment",
                role,
                tree(node),
                tree(target),
                wording(target.anchors) if include_wording else (),
            )
    return Meaning(artifact.status, roots, features)


def _counts(values: Counter) -> list[dict[str, Any]]:
    return [{"item": key, "count": count} for key, count in sorted(values.items())]


def differences(expected: Meaning, actual: Meaning) -> dict[str, dict]:
    return {
        key: {
            "missing": _counts(expected.features[key] - actual.features[key]),
            "unexpected": _counts(actual.features[key] - expected.features[key]),
        }
        for key in expected.features
        if expected.features[key] != actual.features[key]
    }


def compare(gold: Meaning | None, actual: Meaning) -> dict[str, Any]:
    if gold is None:
        return {
            "exact_match": None,
            "full_interpretation_match": None,
            "correct_abstention": None,
            "critical_errors": None,
            "differences": None,
            "manual_adjudication": True,
        }
    delta = differences(gold, actual)
    exact = gold.status == actual.status and gold.tree == actual.tree and not delta
    abstained = actual.status != "interpreted"
    critical = []
    if not abstained:
        critical = list(delta)
        if gold.status != "interpreted":
            critical.append("overinterpretation")
        if not exact and not critical:
            critical.append("tree_structure")
    return {
        "reference_status": gold.status,
        "exact_match": exact,
        "full_interpretation_match": exact and not abstained,
        "correct_abstention": exact and abstained,
        "critical_errors": critical,
        "differences": delta,
        "manual_adjudication": not exact,
    }
