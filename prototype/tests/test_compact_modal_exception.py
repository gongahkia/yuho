import pytest
from yuho.analysis import analyze
from yuho.ast import All, Atom, Effect, ExceptionModifier, Qualified
from yuho.extract import ground_proposal, prepare_selection
from yuho.graph import project
from yuho.structured_rules import propose_structured


@pytest.mark.parametrize("cue", ["unless", "except"])
def test_compact_exception_keeps_the_prohibition_and_its_authority(cue):
    effect_wording = "The custodian must not destroy any record or instrument"
    condition = "with the prior written consent of the Board under subsection\u00a0(2)"
    raw = f"17.—(3) {effect_wording} {cue} {condition}.".encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (rule,) = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Qualified)
    effect = nodes[rule.target.to]
    assert isinstance(effect, Effect) and effect.mode == "prohibit"
    assert [source.recover_text(a) for a in effect.anchors] == [effect_wording]
    modifier = nodes[rule.modifiers[0].to]
    assert isinstance(modifier, ExceptionModifier) and modifier.target.to == effect.id
    test = nodes[modifier.condition.to]
    assert isinstance(test, Atom) and [
        source.recover_text(a) for a in test.anchors
    ] == [condition]
    ref = nodes[test.references[0].to]
    assert ref.resolution == "outside_selection"
    assert [source.recover_text(a) for a in ref.anchors] == ["subsection\u00a0(2)"]
    link = next(e for e in result.source_map["edges"] if e["kind"] == "exception_to")
    assert [raw[span["start"] : span["end"]].decode() for span in link["anchors"]] == [
        f"{cue} {condition}",
        effect_wording,
    ]


@pytest.mark.parametrize(
    "tail",
    [
        "unless with the consent of.",
        "unless with consent of the Board, subject to the Court's directions.",
        "unless with the prior consent or the record is sealed.",
        "and the clerk enters the date unless with consent of the Board.",
        "unless with the approval of the prosecutor under.",
        "except with the approval of the prosecutor / the court grants leave.",
        "except with the approval of the prosecutor (the court grants leave).",
        "or inspect except with the consent of the prosecutor.",
        "and withdraw except with the consent of the prosecutor.",
    ],
)
def test_compact_exception_does_not_release_a_prohibition_with_unsettled_scope(tail):
    raw = f"The custodian must not destroy a record {tail}".encode()
    assert analyze(raw).validated.artifact.status in {"unsupported", "ambiguous"}


@pytest.mark.parametrize("gap", [" ", "\r\n  "])
def test_parallel_overrides_target_their_own_decisions(gap):
    first = "The interim order continues in force despite an objection"
    second = "The final order takes effect despite an appeal under subsection (4)"
    raw = (
        f"(5) {first}, unless the District-Judge otherwise orders; and{gap}"
        f"{second}, unless the High Court otherwise directs."
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    assert len(artifact.roots) == 2
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    for root, wording, criterion in zip(
        artifact.roots,
        (first, second),
        ("the District-Judge otherwise orders", "the High Court otherwise directs"),
        strict=True,
    ):
        rule = nodes[root]
        assert isinstance(rule, Qualified)
        effect, exception = nodes[rule.target.to], nodes[rule.modifiers[0].to]
        assert isinstance(effect, Effect) and effect.mode == "state"
        assert source.recover_text(effect.anchors[0]) == wording
        assert (
            isinstance(exception, ExceptionModifier)
            and exception.target.to == effect.id
        )
        assert (
            source.recover_text(nodes[exception.condition.to].anchors[0]) == criterion
        )
    assert (
        len(
            [
                edge
                for edge in result.source_map["edges"]
                if edge["kind"] == "exception_to"
            ]
        )
        == 2
    )


def test_mixed_alternative_overrides_are_withheld():
    raw = (
        b"The interim order continues in force despite an objection, unless the judge otherwise orders; "
        b"or the final order takes effect despite an appeal, unless the Court otherwise directs."
    )
    assert analyze(raw).validated.artifact.status in {"unsupported", "ambiguous"}


def test_license_exception_governs_the_whole_shared_object_prohibition():
    action = "A person must not carry, store or sell any restricted article"
    raw = (
        f"—(1) {action} unless the person holds a permit under subsection (2).".encode()
    )
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    by_id = {n.id: n for n in artifact.nodes}
    (rule,) = (by_id[root] for root in artifact.roots)
    assert isinstance(rule, Qualified)
    effect = by_id[rule.target.to]
    (source,) = artifact.sources
    assert isinstance(effect, Effect) and effect.mode == "prohibit"
    assert source.recover_text(effect.anchors[0]) == action
    modifier = by_id[rule.modifiers[0].to]
    assert isinstance(modifier, ExceptionModifier) and modifier.target.to == effect.id
    condition = by_id[modifier.condition.to]
    assert (
        source.recover_text(condition.anchors[0])
        == "the person holds a permit under subsection (2)"
    )
    assert by_id[condition.references[0].to].resolution == "outside_selection"


def test_shared_object_rule_does_not_merge_actions_with_separate_objects():
    raw = b"A person must not carry a knife, store a firearm or sell the ammunition unless the person holds a permit."
    assert analyze(raw).validated.artifact.status in {"unsupported", "ambiguous"}


def test_rebuttal_applies_to_the_presumption_and_not_the_admissibility_rule():
    raw = (
        b"The signed certificate purporting to be issued by the registrar "
        b"\xe2\x80\x94 (a) shall be received in evidence; and (b) is, unless the contrary "
        b"is shown, presumed to be signed by the registrar."
    )
    a = analyze(raw).validated.artifact
    assert a.status == "interpreted"
    nodes = {node.id: node for node in a.nodes}
    admission, qualified = (nodes[root] for root in a.roots)
    assert isinstance(admission, Effect) and admission.mode == "require"
    assert isinstance(qualified, Qualified)
    presumption = nodes[qualified.target.to]
    modifier = nodes[qualified.modifiers[0].to]
    assert presumption.mode == "state"
    assert (
        isinstance(modifier, ExceptionModifier) and modifier.target.to == presumption.id
    )
    assert (
        a.sources[0].recover_text(nodes[modifier.condition.to].anchors[0])
        == "the contrary is shown"
    )


def test_retention_of_preexisting_power_is_a_state_not_a_new_permission():
    raw = (
        b"(4) Any delegation under subsection (2) does not prevent the officer "
        b"from exercising the power or function delegated."
    )
    a = analyze(raw).validated.artifact
    assert a.status == "interpreted"
    nodes = {node.id: node for node in a.nodes}
    (effect,) = (nodes[root] for root in a.roots)
    assert isinstance(effect, Effect) and effect.mode == "state"
    ref = nodes[effect.references[0].to]
    assert ref.resolution == "outside_selection"


@pytest.mark.parametrize(
    "text",
    [
        "A custodian must not remove, store or sell any sealed transcript unless the custodian holds a licence in the case of sale.",
        "The signed certificate — (a) shall be received in evidence; and (b) is, unless the contrary is proved, deemed to have been.",
        "Any delegation / appointment does not prevent the officer from exercising the power delegated.",
    ],
)
def test_clipped_or_branch_specific_words_do_not_expand_scope(text):
    assert analyze(text.encode()).validated.artifact.status in {
        "ambiguous",
        "unsupported",
    }


def test_passive_consent_bar_preserves_the_prohibited_act_without_inventing_an_actor():
    prohibition = "No proceeding under subsection (1) shall be commenced"
    event = "with the consent of the prosecutor under subsection (2)"
    raw = f"(3) {prohibition} except {event}.".encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {n.id: n for n in artifact.nodes}
    (rule,) = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Qualified)
    effect = nodes[rule.target.to]
    assert isinstance(effect, Effect) and effect.mode == "prohibit"
    assert source.recover_text(effect.anchors[0]) == prohibition
    assert source.recover_text(effect.references[0].anchors[0]) == "subsection (1)"
    modifier = nodes[rule.modifiers[0].to]
    assert isinstance(modifier, ExceptionModifier) and modifier.target.to == effect.id
    condition = nodes[modifier.condition.to]
    assert source.recover_text(condition.anchors[0]) == event
    assert source.recover_text(condition.references[0].anchors[0]) == "subsection (2)"


def test_passive_bar_does_not_treat_the_accused_as_the_actor():
    raw = b"The accused may be held in custody except with the consent of the court."
    assert analyze(raw).validated.artifact.status in {"ambiguous", "unsupported"}


def test_passive_disclosure_bar_can_take_a_finite_exception():
    text = "No certified victim interview shall be disclosed unless the witness consents in writing."
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    (rule,) = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Qualified)
    effect = nodes[rule.target.to]
    assert isinstance(effect, Effect) and effect.mode == "prohibit"
    exception = nodes[rule.modifiers[0].to]
    assert isinstance(exception, ExceptionModifier) and exception.target.to == effect.id
    assert (
        artifact.sources[0].recover_text(exception.condition.anchors[0])
        == "the witness consents in writing"
    )


def test_overlapping_qualified_rules_agree_on_edge_evidence():
    text = "No transcript may be disclosed unless the court is satisfied."
    analysis = analyze(text.encode())
    selection = prepare_selection(analysis.validated.artifact.sources[0])
    candidate = propose_structured(selection)
    assert candidate is not None
    selected_edges = project(analysis.validated).edges
    alternative_edges = project(ground_proposal(selection, candidate)).edges
    assert [(e.kind, e.anchors) for e in selected_edges] == [
        (e.kind, e.anchors) for e in alternative_edges
    ]


@pytest.mark.parametrize(
    "base",
    [
        "The custodian must not release an inspection report",
        "A transcript mentioned in subsection (2) shall not be received in evidence under that subsection",
    ],
)
def test_shared_receipt_conditions_keep_the_same_recipient_and_two_items(base):
    first = "the respondent has been served with a copy"
    second = "prior written notice"
    text = f"7.—(3) {base} unless {first} together with {second}."
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    modifier = nodes[rule.modifiers[0].to]
    claim = nodes[modifier.target.to]
    assert claim.kind == "effect" and claim.mode == "prohibit"
    assert source.recover_text(rule.target.anchors[0]) == base
    all_given = nodes[modifier.condition.to]
    assert isinstance(all_given, All)
    copy, notice = [nodes[link.to] for link in all_given.members]
    assert [source.recover_text(a) for a in copy.anchors] == [first]
    assert [source.recover_text(a) for a in notice.anchors] == [
        "the respondent has been served with",
        second,
    ]
    if "that subsection" in base:
        assert [source.recover_text(ref.anchors[0]) for ref in claim.references] == [
            "subsection (2)",
            "that subsection",
        ]


def test_passive_must_not_with_authorization_does_not_invent_a_responsible_actor():
    text = "An authenticated exhibit must not be destroyed except with the permission of the court."
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    (effect,) = (n for n in artifact.nodes if isinstance(n, Effect))
    assert effect.mode == "prohibit"
    assert (
        source.recover_text(effect.anchors[0])
        == "An authenticated exhibit must not be destroyed"
    )
