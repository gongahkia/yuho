import pytest
from yuho.analysis import analyze
from yuho.ast import Conditional, Effect
from yuho.document_contents import match_document_contents
from yuho.rule_passage import Passage


@pytest.mark.parametrize("gap", [" ", "\n  ", "\r\n  "])
@pytest.mark.parametrize(
    ("opening", "document"),
    [
        ("sign a sworn declaration stating", "a sworn declaration"),
        ("file the certificate specifying", "the certificate"),
        ("submit a report setting out", "a report"),
        ("file a notice containing", "a notice"),
    ],
)
def test_exact_list_contents_stay_attached_to_one_document_action(
    gap, opening, document
):
    doclist = (
        f"—{gap}(a) that the accused must attend the hearing under subsection (3);"
        f" and{gap}(b) the date of the café inspection"
    )
    text = f"The café inspector who holds a warrant must {opening} {doclist}."
    result = match_document_contents(Passage(13, text))
    assert result is not None
    assert result.actor.text == "The café inspector"
    assert (
        result.restriction is not None
        and result.restriction.text == "who holds a warrant"
    )
    assert result.modal.text == "must"
    assert result.action.text == opening
    assert result.document.text == document
    assert result.content_list.text == doclist
    assert [part.text for part in result.contents] == [
        "that the accused must attend the hearing under subsection (3)",
        "the date of the café inspection",
    ]
    for part in (
        result.actor,
        result.restriction,
        result.modal,
        result.action,
        result.document,
        result.content_list,
        *result.contents,
    ):
        start = part.start - 13
        assert text[start : start + len(part.text)] == part.text


def test_citation_punctuation_stays_inside_the_reported_content():
    text = (
        "The officer may sign a certificate specifying — "
        "(a) that the requirements of section 7(1)(a), (b) and (c) are satisfied; "
        "and (b) the location of the hearing."
    )
    result = match_document_contents(Passage(0, text))
    assert result is not None and result.restriction is None
    assert result.contents[0].text == (
        "that the requirements of section 7(1)(a), (b) and (c) are satisfied"
    )


@pytest.mark.parametrize(
    "text",
    [
        "The officer must sign a declaration stating — (a) the time; or (b) the date.",
        "The officer must sign a declaration stating — (a) the time; and (c) the date.",
        "The officer must sign a declaration stating — (a) the time; and (b) the date; and (c) the place.",
        "The officer must sign a declaration stating —\n  (a) the time; and\n    (b) the date.",
        "The officer must sign a declaration stating — (a) the time; and (b) the date, subject to approval.",
        "The officer must sign a declaration stating — (a) the time, the place; and (b) the date.",
        "The officer must sign a declaration stating — (a) the time; and (b) the accused must attend the hearing.",
        "The officer must sign a declaration stating — (a) the time; and (b) the magistrate closes the hearing.",
        "The officer must sign a declaration stating — (a) the time; and (b) that the accused must.",
        "The officer must sign a declaration stating — (a) the time; and (b) that the accused is.",
        "The officer must sign a declaration stating — (a) the time; and (b) that the accused must attend if summoned.",
        "The officer who holds a warrant or a permit must sign a declaration stating — (a) the time; and (b) the date.",
        "The officer must sign and file a declaration stating — (a) the time; and (b) the date.",
        "The officer must sign a declaration stating — (a) the time; and (b) the date",
    ],
)
def test_incomplete_or_competing_document_content_stays_unmatched(text):
    assert match_document_contents(Passage(0, text)) is None


def test_reported_modal_is_evidence_for_a_single_signing_duty():
    text = (
        "(4) The officer who holds a warrant under subsection (2) must sign a certificate stating —"
        "\r\n  (a) that the accused must attend the hearing under subsection (3); and"
        "\r\n  (b) the date of the hearing."
    )
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {n.id: n for n in artifact.nodes}
    (rule,) = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Conditional)
    (effect,) = (n for n in nodes.values() if isinstance(n, Effect))
    (source,) = artifact.sources
    assert effect.id == rule.then.to and effect.mode == "require"
    assert source.recover_text(effect.anchors[2]) == "sign a certificate stating"
    assert "the accused must attend the hearing" in source.recover_text(
        effect.anchors[3]
    )
    assert (
        source.recover_text(nodes[rule.condition.to].references[0].anchors[0])
        == "subsection (2)"
    )
    assert source.recover_text(effect.references[0].anchors[0]) == "subsection (3)"
