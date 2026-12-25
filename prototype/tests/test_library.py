"""Every encoded section in the library must still pass its check and its own tests."""

from pathlib import Path

import pytest
from yuho.lang.compile import check_file
from yuho.lang.evaluate import decide, describe
from yuho.lang.library import acts

LIBRARY = Path(__file__).resolve().parents[2] / "library"
SECTIONS = sorted(LIBRARY.glob("*/*/statute.yh"))


def test_the_library_holds_two_acts_of_different_kinds() -> None:
    found = acts(LIBRARY)
    assert {"penal_code", "pdpa"} <= set(found)
    assert (
        len(found["penal_code"].provisions) >= 40
        and len(found["pdpa"].provisions) >= 12
    )
    for act in found.values():  # where the text came from travels with the Act
        assert act.info["source"] == "Singapore Statutes Online" and act.info["version"]


@pytest.mark.parametrize(
    "path", SECTIONS, ids=lambda path: f"{path.parent.parent.name}/{path.parent.name}"
)
def test_section_quotes_its_statute_and_passes_its_tests(path: Path) -> None:
    checked = check_file(path)
    assert [f.message for f in checked.findings if f.severity == "error"] == []
    assert len(checked.tests) >= 2 and all(result.passed for result in checked.tests)


def test_a_penal_code_outcome_carries_through_to_its_punishment() -> None:
    provisions = acts(LIBRARY)["penal_code"].provisions
    theft = {
        ("378", name): True
        for name in (
            "dishonest_intention",
            "movable_property",
            "in_possession",
            "no_consent",
            "moves_property",
        )
    }
    decision = decide(provisions, "378", theft)
    assert decision.result.outcome == "applies"
    punished = {r.section: r for r in decision.follow_on}["379"]
    assert punished.outcome == "applies" and punished.penalties
    killing = {
        ("299", "causes_death"): True,
        ("299", "intention_death"): True,
        ("300", "act_causing_death"): True,
        ("300", "intention_to_kill"): True,
    }
    assert decide(provisions, "302", killing).result.outcome == "applies"
    provoked = {**killing, ("300", "grave_and_sudden_provocation"): True}
    assert decide(provisions, "302", provoked).result.outcome == "does_not_apply"
    assert (
        decide(
            provisions, "304", {**provoked, ("304", "intention_to_cause_death"): True}
        ).result.outcome
        == "applies"
    )


def test_a_pdpa_breach_carries_through_to_the_regulator_and_an_offence_to_its_fine() -> (
    None
):
    provisions = acts(LIBRARY)["pdpa"].provisions
    lax = {
        ("24", "organisation"): True,
        ("24", "has_data"): True,
        ("24", "protect_against_unauthorised_actions"): False,
    }
    decision = decide(provisions, "24", lax)
    assert decision.result.outcome == "breached" and not decision.result.criminal
    assert {r.section for r in decision.follow_on} == {"48I(1)", "48J(1)"}
    later = [(q.section, q.name) for q in decision.questions if q.phase == "follow_on"]
    assert later[:2] == [("48I(1)", "satisfied"), ("48J(1)", "satisfied")]
    penalised = decide(
        provisions,
        "48J(1)",
        {**lax, ("48J(1)", "satisfied"): True, ("48J(1)", "negligently"): True},
    )
    assert penalised.result.outcome == "applies" and penalised.result.open_exceptions
    asked = decide(
        provisions, "48J(1)", {("48J(1)", "satisfied"): True}
    ).questions  # twenty duties behind one question
    assert [(q.section, q.name) for q in asked][0] == (
        "48J(1)",
        "organisation_contravened",
    )
    misuse = {
        ("48E(1)", name): True
        for name in ("makes_use", "not_authorised", "reckless", "gain")
    }
    offence = decide(provisions, "48E(1)", misuse).result
    assert offence.criminal and offence.outcome == "applies"
    assert [describe(p) for p, chosen in offence.penalties if chosen] == [
        "a fine of up to $5,000, or imprisonment for up to 2 years, or both"
    ]
