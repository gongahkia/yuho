from pathlib import Path

import pytest
from yuho.assessment_ownership import has_assessment_wording
from yuho.ast import All, Any
from yuho.extract import ground_proposal, load_proposal, prepare_selection
from yuho.listed_group_evidence import checked_list_groups
from yuho.source import ingest_source

FIXTURE = Path(__file__).resolve().parents[1] / "experiments" / "synthetic"


def listed():
    source = ingest_source("selection", (FIXTURE / "nested.txt").read_bytes())
    proposal = load_proposal((FIXTURE / "nested.proposal.json").read_bytes())
    return source, ground_proposal(prepare_selection(source), proposal).artifact


def test_explicit_list_keeps_common_requirement_and_negative_alternative():
    source, artifact = listed()
    assert checked_list_groups(artifact, source) == {"criteria", "alternatives"}


@pytest.mark.parametrize(
    "change",
    [
        "outer",
        "inner",
        "shared",
        "mode",
        "effect",
        "not",
        "operand",
        "swapped_edge",
        "shared_edge",
    ],
)
def test_written_list_certifies_only_its_complete_relationships(change):
    source, artifact = listed()
    nodes = {n.id: n for n in artifact.nodes}
    if change == "outer":
        row = nodes["criteria"].model_dump()
        nodes["criteria"] = Any.model_validate({**row, "kind": "any"})
    elif change == "inner":
        row = nodes["alternatives"].model_dump()
        nodes["alternatives"] = All.model_validate({**row, "kind": "all"})
    elif change == "shared":
        nodes["open"] = nodes["open"].model_copy(
            update={"anchors": nodes["food"].anchors}
        )
    elif change == "mode":
        nodes["permit"] = nodes["permit"].model_copy(update={"mode": "permit"})
    elif change == "effect":
        nodes["permit"] = nodes["permit"].model_copy(
            update={"anchors": nodes["open"].anchors}
        )
    elif change == "not":
        nodes["no_drinks"] = nodes["no_drinks"].model_copy(
            update={"anchors": nodes["drinks"].anchors}
        )
    elif change == "operand":
        nodes["drinks"] = nodes["drinks"].model_copy(
            update={"anchors": nodes["no_drinks"].anchors}
        )
    else:
        ident = "criteria" if change == "shared_edge" else "alternatives"
        a, b = nodes[ident].members
        nodes[ident] = nodes[ident].model_copy(
            update={"members": (a.model_copy(update={"anchors": b.anchors}), b)}
        )
    changed = artifact.model_copy(update={"nodes": tuple(nodes.values())})
    assert checked_list_groups(changed, source) == frozenset()


def test_layout_cannot_promote_a_nested_item_to_a_sibling():
    source, artifact = listed()
    # Preserve offsets while indenting only (b).
    changed = ingest_source(
        source.id, source.original_bytes().replace(b"\r\n(b)", b"\n (b)")
    )
    assert checked_list_groups(artifact, changed) == frozenset()


@pytest.mark.parametrize("indent", ["  ", "\u00a0\u00a0", "\t"])
def test_lettered_grounds_respect_indentation_in_pasted_text(indent):
    lead = "Copies may be filed if it appears to the examiner that —"
    first = f"\r\n{indent}(a) the seal is present; or\r\n"
    second = "(b) the receipt is signed."
    assert has_assessment_wording(lead + first + indent + second)
    assert not has_assessment_wording(lead + first + indent * 2 + second)
