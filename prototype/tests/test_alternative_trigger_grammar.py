import pytest
from yuho.alternative_triggers import match_alternative_trigger
from yuho.rule_passage import Passage


@pytest.mark.parametrize("gap", [" ", "\n  ", "\r\n  "])
def test_explicit_alternatives_share_one_modal_effect(gap):
    text = (
        f"If —{gap}(a) the seal is damaged; or{gap}(b) the café is closed, "
        "the registrar may, within 2 days after the café is closed, issue a summons."
    )
    result = match_alternative_trigger(Passage(17, text))
    assert result is not None
    assert not result.shared_trigger
    assert result.lead.text == "If"
    assert [part.text for part in result.alternatives] == [
        "the seal is damaged",
        "the café is closed",
    ]
    assert result.disjunction.text == "; or"
    assert result.actor.text == "the registrar"
    assert result.modal.text == "may"
    assert result.action.text == "issue a summons"
    assert result.interrupted is not None
    assert result.interrupted.text == "within 2 days after the café is closed"
    for part in (
        result.condition,
        result.lead,
        *result.alternatives,
        result.disjunction,
        result.actor,
        result.modal,
        result.action,
        result.interrupted,
    ):
        offset = part.start - 17
        assert text[offset : offset + len(part.text)] == part.text


@pytest.mark.parametrize(
    ("common", "complement"), [("finds", "that "), ("is satisfied that", "")]
)
def test_a_finite_shared_trigger_uses_its_own_evidence(common, complement):
    text = (
        f"If the tribunal {common} —\r\n"
        f"  (a) {complement}the record is missing; or\r\n"
        f"  (b) {complement}the certificate is damaged,\r\n"
        "the registrar must, if the prosecutor consents, issue a summons."
    )
    result = match_alternative_trigger(Passage(0, text))
    assert result is not None and result.shared_trigger
    assert result.lead.text == f"If the tribunal {common}"
    assert result.alternatives[0].text == f"{complement}the record is missing"
    assert result.interrupted is not None
    assert result.interrupted.text == "if the prosecutor consents"


def test_ruling_branches_keep_the_matter_and_time_qualification():
    text = (
        "If the tribunal rules —\n"
        "  (a) on a request as a preliminary matter that the document is valid; or\n"
        "  (b) on an application at any stage of the proceedings that the seal is defective,\n"
        "any participant may, within 7 days after having received notice of that ruling, "
        "apply for review under section 7(1)."
    )
    result = match_alternative_trigger(Passage(0, text))
    assert result is not None and result.shared_trigger
    assert result.lead.text == "If the tribunal rules"
    assert result.alternatives[0].text == (
        "on a request as a preliminary matter that the document is valid"
    )
    assert result.alternatives[1].text == (
        "on an application at any stage of the proceedings that the seal is defective"
    )
    assert result.interrupted is not None
    assert (
        result.interrupted.text
        == "within 7 days after having received notice of that ruling"
    )
    assert result.action.text == "apply for review under section 7(1)"


@pytest.mark.parametrize(
    "text",
    [
        "If — (a) the seal is damaged; and (b) the café is closed, the court may issue a summons.",
        "If — (a) the seal is damaged; or (c) the café is closed, the court may issue a summons.",
        "If — (a) the seal is damaged; or (b) the café is closed; or (c) the record is missing, the court may issue a summons.",
        "If — (a) the seal is damaged; or (b) the café is closed and the clerk objects, the court may issue a summons.",
        "If — (a) the seal is damaged; or (b) the café is closed / the clerk objects, the court may issue a summons.",
        "If — (a) the seal is damaged; or (b) the café is closed, the court may issue a summons and require attendance.",
        "If — (a) the seal is damaged; or (b) the café is closed, the accused may be held in custody.",
        "If the tribunal finds — (a) the seal is damaged; or (b) that the café is closed, the court may issue a summons.",
        "If the tribunal rules — (a) on a request or objection that the document is valid; or (b) that the seal is damaged, the court may issue a summons.",
        "If the tribunal rules — (a) on a request that the document is; or (b) that the seal is damaged, the court may issue a summons.",
        "If — (a) the seal is damaged; or (b) the café is closed, the court may issue a summons (recommended).",
        "If —\n  (a) the seal is damaged; or\n    (b) the café is closed, the court may issue a summons.",
        "If —\n  (a) the seal is damaged; or\n  (b) the café is closed,\n  the court may issue a summons.",
        "If — (a) the seal is damaged; or (b) the café is closed, the court may, within 2 days after, issue a summons.",
        "If — (a) the seal is damaged; or (b) the café is closed, the court may issue a summons under.",
        "The court may — (a) issue a summons; or (b) discharge the accused.",
    ],
)
def test_unsafe_siblings_and_unsettled_interruption_stay_unmatched(text):
    assert match_alternative_trigger(Passage(0, text)) is None
