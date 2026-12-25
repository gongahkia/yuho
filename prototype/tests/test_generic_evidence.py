import json

import pytest
from yuho.diagnostics import CompilerError
from yuho.extract import ReplayExtractor, extract
from yuho.generic_evidence import check_modal_force
from yuho.source import ingest_source

LIST = (
    "Any vendor who is found to have kept at the stall —\n"
    "(a) an unsealed gas cylinder;\n"
    "(b) the keys of a locked store; or\n"
    "(c) a ledger of unpaid fees,\n"
    "is presumed, until the contrary is shown, to have kept it knowingly."
)
MIXED = (
    "Whoever, by misleading any clerk, dishonestly obtains a permit, or knowingly causes "
    "the clerk to issue a receipt which the clerk had refused to issue, and which "
    "receipt is used to claim a refund, is said to defraud the registry."
)
POWER = "An inspector may, without a warrant, enter any stall which is open."


def _ev(items):
    return [
        {"segment": s, "excerpt": e}
        for s, e in (i if isinstance(i, tuple) else ("s0", i) for i in items)
    ]


def _replay(text, nodes, links, *, generic=True, unproven=False):
    source = ingest_source("selection", text.encode())
    proposal = {
        "schema_version": "yuho.extraction-proposal/v1",
        "source_sha256": source.sha256,
        "roots": ["rule"],
        "nodes": [
            {
                "id": i,
                "kind": k,
                "evidence": _ev(e),
                "value": v,
                "reason": None,
                "term": [],
                "meaning": [],
            }
            for i, k, e, v in nodes
        ],
        "links": [
            {"owner": o, "to": t, "role": r, "evidence": _ev(e)} for o, t, r, e in links
        ],
    }
    extractor = ReplayExtractor(json.dumps(proposal).encode())
    return extract(source, extractor, generic=generic, unproven=unproven).artifact


def _kinds(artifact):
    return sorted(node.kind for node in artifact.nodes)


LEAD = ("s1", "is found to have kept at the stall")
PRESUMED = "is presumed, until the contrary is shown, to have kept it knowingly"


def _list(group="any", effect=(("s1", "Any vendor"), ("s5", PRESUMED)), **options):
    return _replay(
        LIST,
        [
            ("rule", "conditional", [LIST], None),
            ("items", group, [LIST[LIST.index("(a)") : LIST.index(",\nis")]], None),
            ("a", "atom", [LEAD, ("s2", "an unsealed gas cylinder")], None),
            ("b", "atom", [LEAD, ("s3", "the keys of a locked store")], None),
            ("c", "atom", [LEAD, ("s4", "a ledger of unpaid fees")], None),
            ("eff", "effect", list(effect), "state"),
        ],
        [
            ("rule", "items", "when", [("s1", "Any vendor who is found to have kept")]),
            ("rule", "eff", "then", [("s5", "is presumed")]),
            ("items", "a", "member", [("s2", "(a) an unsealed gas cylinder;")]),
            ("items", "b", "member", [("s3", "(b) the keys of a locked store; or")]),
            ("items", "c", "member", [("s4", "(c) a ledger of unpaid fees")]),
        ],
        **options,
    )


def test_written_or_witnesses_a_lettered_alternative_list():
    artifact = _list()
    assert artifact.status == "interpreted"
    assert _kinds(artifact) == ["any", "atom", "atom", "atom", "conditional", "effect"]


def test_written_or_refutes_a_cumulative_reading():
    assert _kinds(_list("all")) == ["issue"]


def test_dropped_rebuttal_is_not_covered():
    short = (
        ("s1", "Any vendor"),
        ("s5", "is presumed"),
        ("s5", "to have kept it knowingly"),
    )
    with pytest.raises(CompilerError) as error:
        _list(effect=short)
    assert error.value.diagnostics[0].code == "EVIDENCE_SCOPE"
    assert "until the contrary is shown" in error.value.diagnostics[0].message


MISLEAD = "by misleading any clerk"
OBTAIN = "dishonestly obtains a permit"
CAUSE = (
    "knowingly causes the clerk to issue a receipt which the clerk had refused to issue"
)
USED = "which receipt is used to claim a refund"
_MIXED_NODES = [
    ("rule", "conditional", [MIXED], None),
    ("all", "all", [MIXED[MIXED.index(MISLEAD) : MIXED.index(", is said")]], None),
    ("mislead", "atom", [MISLEAD], None),
    ("limbs", "any", [MIXED[MIXED.index(OBTAIN) : MIXED.index(", is said")]], None),
    ("obtain", "atom", [OBTAIN], None),
    ("cause", "atom", [CAUSE], None),
    ("used", "atom", [USED], None),
    ("eff", "effect", ["Whoever", "is said to defraud the registry"], "state"),
]
_MIXED_LINKS = [
    ("rule", "all", "when", ["Whoever, by misleading any clerk"]),
    ("rule", "eff", "then", ["is said to defraud the registry"]),
    ("all", "mislead", "member", [MISLEAD]),
    ("all", "limbs", "member", [OBTAIN]),
    ("limbs", "obtain", "member", [OBTAIN + ", or"]),
]


def test_parallel_relative_clause_binds_inside_its_own_limb():
    artifact = _replay(
        MIXED,
        [
            *_MIXED_NODES,
            (
                "second",
                "all",
                [MIXED[MIXED.index(CAUSE) : MIXED.index(", is said")]],
                None,
            ),
        ],
        [
            *_MIXED_LINKS,
            ("limbs", "second", "member", ["or knowingly causes"]),
            ("second", "cause", "member", [CAUSE]),
            ("second", "used", "member", ["and which receipt is used"]),
        ],
    )
    assert artifact.status == "interpreted"
    assert _kinds(artifact).count("all") == 2


def _lifted(**options):
    return _replay(
        MIXED,
        _MIXED_NODES,
        [
            *_MIXED_LINKS,
            ("limbs", "cause", "member", ["or knowingly causes"]),
            ("all", "used", "member", ["and which receipt is used"]),
        ],
        **options,
    )


def test_trailing_clause_cannot_be_lifted_over_both_limbs():
    artifact = _lifted()
    assert artifact.status != "interpreted"
    assert "any" not in _kinds(artifact)


def test_unproven_nesting_survives_only_as_a_model_reading():
    reading = _lifted(unproven=True)  # nothing written contradicts it or proves it
    assert reading.status == "interpreted"
    assert "any" in _kinds(reading)


def test_model_reading_still_stops_a_refuted_group():
    assert _kinds(_list("all", unproven=True)) == ["issue"]


def test_model_reading_needs_the_refutation_checks():
    with pytest.raises(ValueError):
        _lifted(generic=False, unproven=True)


CASE = "In any case where the stall is open, an inspector may enter it."


def _case(cue):
    return _replay(
        CASE,
        [
            ("rule", "conditional", [CASE], None),
            ("open", "atom", ["the stall is open"], None),
            ("eff", "effect", ["an inspector may enter it"], "permit"),
        ],
        [
            ("rule", "open", "when", [cue]),
            ("rule", "eff", "then", ["an inspector may enter it"]),
        ],
    )


def test_cue_counts_as_covered_only_when_its_link_quotes_it():
    assert _case("In any case where the stall is open").status == "interpreted"
    with pytest.raises(CompilerError) as error:
        _case("the stall is open")
    assert "In any case where" in error.value.diagnostics[0].message


def _opened(lead, cue):
    text = f"{lead} the stall is open, an inspector may enter it."
    return _replay(
        text,
        [
            ("rule", "conditional", [text], None),
            ("open", "atom", ["the stall is open"], None),
            ("eff", "effect", ["an inspector may enter it"], "permit"),
        ],
        [
            ("rule", "open", "when", [cue]),
            ("rule", "eff", "then", ["an inspector may enter it"]),
        ],
    )


@pytest.mark.parametrize(
    "lead",
    [
        "Whenever",
        "As soon as",
        "Once",
        "Until",
        "To the extent that",  # no cue list names these: they are all function words
        "For so long as",
        "In the event that",
        "Save in so far as",
    ],
)
def test_subordinator_is_carried_by_the_link_that_quotes_it(lead):
    assert _opened(lead, f"{lead} the stall is open").status == "interpreted"


def test_content_word_is_not_carried_by_a_link():
    with pytest.raises(CompilerError) as error:
        _opened("Twice whenever", "Twice whenever the stall is open")
    assert "Twice" in error.value.diagnostics[0].message


def test_negation_is_not_carried_by_a_link():
    with pytest.raises(CompilerError) as error:
        _opened("Not when", "Not when the stall is open")
    assert "Not when" in error.value.diagnostics[0].message


LAPSED = "An inspector may close a stall if the vendor does not hold a permit."


def _lapsed(test, denial="does not hold a permit"):
    return _replay(
        LAPSED,
        [
            ("rule", "conditional", [LAPSED], None),
            ("no", "not", [denial], None),
            ("held", "atom", test, None),
            ("eff", "effect", ["An inspector may close a stall"], "permit"),
        ],
        [
            ("rule", "no", "when", ["if the vendor does not hold a permit"]),
            ("no", "held", "operand", [denial]),
            ("rule", "eff", "then", ["An inspector may close a stall"]),
        ],
    )


def test_not_node_carries_the_written_negation():
    assert _lapsed(["the vendor", "hold a permit"]).status == "interpreted"


def test_negation_quoted_again_inside_its_test_is_refused():
    with pytest.raises(CompilerError) as error:
        _lapsed(["the vendor does not hold a permit"])
    assert "shown twice" in error.value.diagnostics[0].message


def _exempt(test, cue="unless", text=None, duty=("A vendor must display the permit",)):
    text = text or f"{duty[0]} {cue} the stall is closed."
    excepted = f"{cue} the stall is closed"
    return _replay(
        text,
        [
            ("rule", "qualified", [text], None),
            ("eff", "effect", list(duty), "require"),
            ("exc", "exception", [excepted], None),
            ("closed", "atom", [test], None),
        ],
        [
            ("rule", "eff", "qualifies", list(duty)),
            ("rule", "exc", "modifier", [excepted]),
            ("exc", "closed", "exception_when", [excepted]),
            ("exc", "eff", "exception_to", [cue, *duty]),
        ],
    )


def test_exception_cue_stays_on_its_links():
    assert _exempt("the stall is closed").status == "interpreted"


def test_exception_condition_quoting_its_cue_is_refused():
    with pytest.raises(CompilerError) as error:
        _exempt("unless the stall is closed")
    assert "opposite case" in error.value.diagnostics[0].message


def test_longer_exception_cue_is_carried_by_its_links():
    assert _exempt("the stall is closed", "except in so far as").status == "interpreted"


def test_bracketed_exception_cue_is_carried_by_its_links():
    text = "A vendor must (unless the stall is closed) display the permit."
    duty = ("A vendor must", "display the permit")
    assert _exempt("the stall is closed", text=text, duty=duty).status == "interpreted"


WITHOUT = "An inspector may close a stall if the vendor trades without a permit."


def _without(test):
    return _replay(
        WITHOUT,
        [
            ("rule", "conditional", [WITHOUT], None),
            ("no", "not", ["without a permit"], None),
            ("held", "atom", test, None),
            ("eff", "effect", ["An inspector may close a stall"], "permit"),
        ],
        [
            ("rule", "no", "when", ["if the vendor trades without a permit"]),
            ("no", "held", "operand", ["without a permit"]),
            ("rule", "eff", "then", ["An inspector may close a stall"]),
        ],
    )


def test_not_node_carries_a_written_without():
    assert _without(["the vendor trades", "a permit"]).status == "interpreted"


def test_without_quoted_again_inside_its_test_is_refused():
    with pytest.raises(CompilerError) as error:
        _without(["the vendor trades without a permit"])
    assert "shown twice" in error.value.diagnostics[0].message


BEING = "An inspector may seize a cart if the vendor, not being a licensed hawker, blocks a stall."


def _being(test):
    return _replay(
        BEING,
        [
            ("rule", "conditional", [BEING], None),
            ("both", "all", ["the vendor, not being a licensed hawker, blocks"], None),
            ("no", "not", ["not being"], None),
            ("held", "atom", test, None),
            ("blocks", "atom", ["the vendor", "blocks a stall"], None),
            ("eff", "effect", ["An inspector may seize a cart"], "permit"),
        ],
        [
            ("rule", "both", "when", ["if the vendor"]),
            ("both", "no", "member", ["not being"]),
            ("both", "blocks", "member", ["blocks a stall"]),
            ("no", "held", "operand", ["not being"]),
            ("rule", "eff", "then", ["An inspector may seize a cart"]),
        ],
    )


def test_not_node_carries_the_function_words_beside_its_negation():
    assert _being(["the vendor", "a licensed hawker"]).status == "interpreted"
    with pytest.raises(CompilerError) as error:
        _being(["the vendor, not being a licensed hawker"])
    assert "shown twice" in error.value.diagnostics[0].message


def test_quotation_marks_need_no_quotation():
    text = "An inspector may mark a stall “closed” if the vendor is absent."
    artifact = _replay(
        text,
        [
            ("rule", "conditional", [text], None),
            ("absent", "atom", ["the vendor is absent"], None),
            ("eff", "effect", ["An inspector may mark a stall", "closed"], "permit"),
        ],
        [
            ("rule", "absent", "when", ["if the vendor is absent"]),
            ("rule", "eff", "then", ["An inspector may mark a stall"]),
        ],
    )
    assert artifact.status == "interpreted"


def test_negation_after_a_connective_is_carried_by_its_not_node():
    text = "An inspector may close a stall if the vendor holds a licence and no permit."
    artifact = _replay(
        text,
        [
            ("rule", "conditional", [text], None),
            ("both", "all", ["the vendor holds", "and no permit"], None),
            ("licence", "atom", ["the vendor holds", "a licence"], None),
            ("no", "not", ["no permit"], None),
            ("permit", "atom", ["the vendor holds", "permit"], None),
            ("eff", "effect", ["An inspector may close a stall"], "permit"),
        ],
        [
            ("rule", "both", "when", ["if the vendor holds a licence and no permit"]),
            ("both", "licence", "member", ["a licence"]),
            ("both", "no", "member", ["and no permit"]),
            ("no", "permit", "operand", ["no permit"]),
            ("rule", "eff", "then", ["An inspector may close a stall"]),
        ],
        unproven=True,
    )
    assert _kinds(artifact).count("not") == 1


DEEMED = "Where a receipt is issued, that fee shall be deemed to have been paid."


def _deemed(mode):
    paid = "that fee shall be deemed to have been paid"
    return _replay(
        DEEMED,
        [
            ("rule", "conditional", [DEEMED], None),
            ("issued", "atom", ["a receipt is issued"], None),
            ("eff", "effect", [paid], mode),
        ],
        [
            ("rule", "issued", "when", ["Where a receipt is issued"]),
            ("rule", "eff", "then", [paid]),
        ],
    )


def test_determiner_that_does_not_hide_the_governing_modal():
    artifact = _deemed("state")
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    check_modal_force(artifact, source)
    relabelled = artifact.model_copy(
        update={
            "nodes": tuple(
                n.model_copy(update={"mode": "permit"}) if n.kind == "effect" else n
                for n in artifact.nodes
            )
        }
    )
    with pytest.raises(CompilerError) as error:
        check_modal_force(relabelled, source)
    assert "cannot support the force" in error.value.diagnostics[0].message


def _power(mode, condition="which is open"):
    act = "An inspector may, without a warrant, enter any stall"
    return _replay(
        POWER,
        [
            ("rule", "conditional", [POWER], None),
            ("open", "atom", [condition], None),
            ("eff", "effect", [act], mode),
        ],
        [
            ("rule", "open", "when", ["enter any stall which"]),
            ("rule", "eff", "then", [act]),
        ],
    )


def test_written_may_refutes_a_duty():
    assert _power("permit").status == "interpreted"
    with pytest.raises(CompilerError) as error:
        _power("require")
    assert "cannot support the force" in error.value.diagnostics[0].message


def test_generic_checks_are_opt_in():
    source = ingest_source("selection", POWER.encode())
    proposal = {
        "schema_version": "yuho.extraction-proposal/v1",
        "source_sha256": source.sha256,
        "roots": ["eff"],
        "nodes": [
            {
                "id": "eff",
                "kind": "effect",
                "evidence": _ev([POWER]),
                "value": "permit",
                "reason": None,
                "term": [],
                "meaning": [],
            }
        ],
        "links": [],
    }
    extractor = ReplayExtractor(json.dumps(proposal).encode())
    assert (
        extract(source, extractor).artifact
        == extract(source, extractor, generic=True).artifact
    )
