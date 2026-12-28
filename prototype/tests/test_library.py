"""Every encoded section in the library must still pass its check and its own tests."""

from pathlib import Path

import pytest
from yuho.lang.ask import liability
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
        assert act.info["source"] and act.info["version"] and act.strict


def test_a_statute_from_another_jurisdiction_is_encoded_with_the_same_language() -> (
    None
):
    """The Theft Act 1968 has no illustrations, cross-refers its definitions and grades its penalties."""
    act = acts(LIBRARY)["uk_theft_act"]
    assert act.info["jurisdiction"] == "England and Wales" and act.info["licence"]
    provisions = act.provisions
    assert {"1", "2", "2(1)(c)", "5(1)", "6(1)", "7", "8", "9", "9(2)", "10"} <= set(
        provisions
    )
    taking = {
        ("1", "dishonestly"): True,
        ("3", "assumes_rights"): True,
        ("4", "is_property"): True,
        ("5(1)", "possession_or_control"): True,
        ("1", "means_permanent_loss"): True,
    }
    theft = decide(provisions, "1", taking)
    assert theft.result.outcome == "applies"  # each word is decided by its own section
    assert {r.section: r.outcome for r in theft.follow_on}["7"] == "applies"
    honest = decide(
        provisions, "1", {**taking, ("2", "belief_in_consent"): True}
    ).result
    assert (honest.outcome, honest.raised) == ("excepted", ["not_dishonest"])
    entry = {("9", "enters_as_trespasser"): True, ("9(2)", "stealing"): True}
    burglary = decide(provisions, "9", entry).result
    assert burglary.outcome == "applies"  # guilt does not wait for the grading facts
    assert [(describe(p), chosen) for p, chosen in burglary.penalties] == [
        ("imprisonment for up to 14 years", None),
        ("imprisonment for up to 10 years", None),
    ]
    house = {**entry, ("9", "on_indictment"): True, ("9", "dwelling"): True}
    assert [
        describe(p) for p, _ in decide(provisions, "9", house).result.penalties
    ] == ["imprisonment for up to 14 years"]
    shop = {**house, ("9", "dwelling"): False}
    assert [describe(p) for p, _ in decide(provisions, "9", shop).result.penalties] == [
        "imprisonment for up to 10 years"
    ]
    armed = decide(provisions, "10", {**entry, ("10", "has_weapon"): True}).result
    assert (
        armed.outcome == "applies" and not armed.general
    )  # this Act has no general exceptions


@pytest.mark.parametrize(
    "path", SECTIONS, ids=lambda path: f"{path.parent.parent.name}/{path.parent.name}"
)
def test_section_quotes_its_statute_and_passes_its_tests(path: Path) -> None:
    checked = check_file(path)
    assert [f.message for f in checked.findings if f.severity == "error"] == []
    assert all(result.passed for result in checked.tests)
    decides = any(statute.elements for statute in checked.statutes)
    assert (
        len(checked.tests) >= 2 or not decides
    )  # a bare definition has nothing to test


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


def test_the_penal_codes_general_exceptions_excuse_the_offence_charged() -> None:
    provisions = acts(LIBRARY)["penal_code"].provisions
    assert [n for n, p in provisions.items() if p.kind == "general_exception"] == [
        *("76", "77", "78", "79", "80", "81", "82", "83", "84", "85", "87", "88"),
        *("89", "92", "93", "94", "95", "96"),
    ]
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
    threat = {("94", "compelled"): True, ("94", "apprehension_of_instant_death"): True}
    duress = {**threat, ("94", "did_not_place_himself"): True}
    plain = decide(provisions, "378", theft).result
    assert plain.outcome == "applies" and len(plain.general) == 18  # none was raised
    child = decide(provisions, "379", {**theft, ("82", "child_under_ten"): True}).result
    assert (child.outcome, child.raised, liability(child)) == (
        "excepted",
        ["section 82"],
        "not liable",
    )
    assert decide(provisions, "378", {**theft, **duress}).result.raised == [
        "section 94"
    ]
    unsettled = decide(provisions, "378", {**theft, **threat})  # the proviso is asked
    assert unsettled.result.outcome == "undetermined"
    assert ("94", "did_not_place_himself") in [
        (q.section, q.name) for q in unsettled.questions
    ]
    joined = {**theft, **threat, ("94", "did_not_place_himself"): False}
    assert decide(provisions, "378", joined).result.outcome == "applies"
    consent = {  # consent to harm is no answer to an offence that is not about that harm
        ("87", "offence_by_reason_of_harm"): False,
        ("87", "consent_to_suffer"): True,
    }
    assert decide(provisions, "378", {**theft, **consent}).result.outcome == "applies"
    murder = {
        ("299", "causes_death"): True,
        ("299", "intention_death"): True,
        ("300", "act_causing_death"): True,
        ("300", "intention_to_kill"): True,
    }
    forced = decide(provisions, "300", {**murder, **duress}).result
    assert (
        forced.outcome == "applies" and forced.raised == []
    )  # duress is no answer to murder
    assert (
        "94" not in forced.general
    )  # it was weighed, and its own exception took it away
    # "except murder" asks what is charged, not whether murder's facts happen to be stated
    both = decide(provisions, "378", {**theft, **duress, **murder}).result
    assert (both.outcome, both.raised) == ("excepted", ["section 94"])
    punished = decide(provisions, "302", {**murder, **duress}).result
    assert (
        punished.outcome == "applies" and punished.raised == []
    )  # built on section 300
    lesser = {("299", "causes_death"): True, ("299", "intention_death"): True}
    assert decide(provisions, "299", {**lesser, **duress}).result.raised == [
        "section 94"
    ]


def test_the_sections_own_illustrations_are_run_and_a_proviso_takes_an_excuse_away() -> (
    None
):
    run = passed = quoted = 0
    for path in SECTIONS:
        checked = check_file(path)
        quoted += sum(len(s.illustrations) for s in checked.statutes)
        run += sum(t.illustration for t in checked.tests)
        passed += sum(t.illustration and t.passed for t in checked.tests)
    assert quoted >= 105 and run >= 85 and passed == run
    provisions = acts(LIBRARY)["penal_code"].provisions
    finder = {
        ("403", name): True
        for name in (
            "dishonestly",
            "misappropriates",
            "movable_property",
            "finds_property",
            "takes_to_protect_or_restore",
        )
    }
    held = decide(provisions, "403", finder)
    assert (
        held.result.outcome == "undetermined"
    )  # what the finder did next is not known
    assert [q.name for q in held.questions][0] == "appropriates_to_own_use"
    kept = {
        ("403", "appropriates_to_own_use"): True,
        ("403", "owner_discoverable"): True,
    }
    assert decide(provisions, "403", {**finder, **kept}).result.outcome == "applies"
    returned = {**finder, ("403", "appropriates_to_own_use"): False}
    assert decide(provisions, "403", returned).result.raised == ["finder_in_good_faith"]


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
    assert {r.section for r in decision.follow_on} == {"48I(1)", "48I(2)", "48J(1)"}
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
