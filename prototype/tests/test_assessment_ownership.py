import pytest
from yuho.analysis import analyze
from yuho.assessment_ownership import has_assessment_wording
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.rule_draft import test_group as group
from yuho.source import ingest_source


def ground(text, draft, *roots):
    source = ingest_source("snippet", text.encode())
    selection = prepare_selection(source)
    return ground_proposal(selection, draft.proposal(selection, *roots)).artifact


def rule(draft, condition, effect, text, mode="permit"):
    action = draft.node("effect", effect, value=mode)
    return guarded(draft, (condition[0], (text,)), action, (effect,), excerpts=(text,))


@pytest.mark.parametrize("layout", [" ", "\r\n  "])
@pytest.mark.parametrize(
    "change",
    [
        "verbatim",
        "grouped",
        "wrong-join",
        "lost-holder",
        "swapped-edges",
        "clipped",
        "bare-group",
    ],
)
def test_assessed_list_requires_the_written_join_and_every_attribution(layout, change):
    effect, head = (
        "Copies may be filed on paper or electronically",
        "it appears to the examiner",
    )
    a, b, c = "the café is closed", "the receipt is signed", "the seal is legible"
    scope = f"{head} that —{layout}(a) {a};{layout}(b) {b}; and{layout}(c) {c}"
    text = f"8A.—(2) {effect}, if {scope}."
    d = Draft()
    if change in {"verbatim", "clipped"}:
        test = leaf(d, scope if change == "verbatim" else scope[: scope.index("; and")])
    else:
        children = []
        for part, edge in zip(
            (a, b, c),
            (b, a, c) if change == "swapped-edges" else (a, b, c),
            strict=True,
        ):
            evidence = (
                (part,) if change == "lost-holder" and part == c else (head, part)
            )
            children.append((d.node("atom", part, excerpts=evidence), (edge,)))
        test = group(
            d,
            "any" if change == "wrong-join" else "all",
            children,
            excerpts=(a, b, c) if change == "bare-group" else (scope,),
        )
    root = rule(d, test, effect, text)
    if change in {"verbatim", "grouped"}:
        artifact = ground(text, d, root)
        assert artifact.status == "interpreted"
        assert artifact.sources[0].original_bytes() == text.encode()
    else:
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*assessment"):
            ground(text, d, root)


@pytest.mark.parametrize(
    "change", ["intact", "no-holder", "no-hypothetical", "bypass", "borrow"]
)
def test_opinion_is_local_to_the_hypothetical_condition(change):
    independent = "a sample has been registered"
    effect = "the reviewer may discuss the discrepancy"
    holder = "the panel is of the opinion that"
    body = "the discrepancy, if confirmed, would change the rating"
    assessed = f"{holder} {body}"
    text = f"When {independent}, {effect}, if {assessed}."
    d = Draft()
    if change == "no-hypothetical":
        words = (f"{holder} the discrepancy", "would change the rating")
        judgment = d.node("atom", assessed, excerpts=words), (assessed,)
    else:
        judgment = leaf(d, body if change == "no-holder" else assessed)
    first = d.node(
        "atom",
        independent,
        excerpts=(independent, holder) if change == "borrow" else (independent,),
    )
    test = group(
        d,
        "any" if change == "bypass" else "all",
        [(first, (independent,)), judgment],
        excerpts=(text,),
    )
    root = rule(d, test, effect, text)
    if change == "intact":
        assert ground(text, d, root).status == "interpreted"
    else:
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*assessment"):
            ground(text, d, root)


@pytest.mark.parametrize(
    "change", ["intact", "wrong-join", "lost-standard", "lost-holder", "whole"]
)
def test_proof_has_its_stated_bearer_and_standard(change):
    charge, effect = "a custodian is charged", "it is a defence"
    proof = "for the custodian to prove, on the balance of probabilities, that"
    a, b = "the sample was sealed", "a duplicate was retained"
    scope = f"{proof} — (a) {a}; and (b) {b}"
    text = f"If {charge}, {effect} {scope}."
    d = Draft()
    if change == "whole":
        proof_test = leaf(d, scope)
    else:
        pieces = {
            "lost-standard": ("for the custodian to prove", b),
            "lost-holder": ("on the balance of probabilities", b),
        }.get(change, (proof, b))
        proof_test = group(
            d,
            "any" if change == "wrong-join" else "all",
            [
                (d.node("atom", a, excerpts=(proof, a)), (a,)),
                (d.node("atom", b, excerpts=pieces), (b,)),
            ],
            excerpts=(scope,),
        )
    test = group(d, "all", [leaf(d, charge), proof_test], excerpts=(text,))
    root = rule(d, test, effect, text, "state")
    if change in {"intact", "whole"}:
        assert ground(text, d, root).status == "interpreted"
    else:
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*assessment"):
            ground(text, d, root)


@pytest.mark.parametrize("leading", [True, False])
@pytest.mark.parametrize("change", ["intact", "overextended", "wrong-join"])
def test_expressly_separate_alternative_keeps_its_own_test(leading, change):
    effect, head = "Copies are admissible", "it appears to the magistrate"
    assessed = f"{head} that the record is complete"
    independent = "the custodian is present"
    parts = [f"if {assessed}", f"if {independent}"]
    if not leading:
        parts.reverse()
    text = f"{effect} {' or '.join(parts)}."
    d = Draft()
    bare = d.node(
        "atom",
        independent,
        excerpts=(head, independent) if change == "overextended" else (independent,),
    )
    test = group(
        d,
        "all" if change == "wrong-join" else "any",
        [leaf(d, assessed), (bare, (independent,))],
        excerpts=(text,),
    )
    root = rule(d, test, effect, text, "state")
    if change == "intact":
        assert ground(text, d, root).status == "interpreted"
    else:
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*assessment"):
            ground(text, d, root)


@pytest.mark.parametrize("withhold", [True, False])
@pytest.mark.parametrize("borrowed", [True, False])
def test_assessment_cannot_govern_an_independent_statement(withhold, borrowed):
    effect, other = "Copies are admissible", "Samples may be retained"
    assessed = "it appears to the examiner that the copy is legible"
    sentence = f"{effect} if {assessed}."
    text = f"{sentence} {other}."
    d = Draft()
    if withhold:
        owner = d.node(
            "issue",
            sentence,
            value="unsupported",
            reason="The copying rule is withheld.",
        )
    else:
        owner = rule(d, leaf(d, assessed), effect, sentence, "state")
    independent = (
        rule(d, leaf(d, assessed), other, text)
        if borrowed
        else d.node("effect", other, value="permit")
    )
    if borrowed:
        diagnostic = "UNRESOLVED_OVERLAP" if withhold else "EVIDENCE_SCOPE.*assessment"
        with pytest.raises(CompilerError, match=diagnostic):
            ground(text, d, owner, independent)
    else:
        assert ground(text, d, owner, independent).status == (
            "partial" if withhold else "interpreted"
        )


@pytest.mark.parametrize(
    "text",
    [
        "The reviewer must determine if the examiner believes that the seal is broken.",
        "The label must read “if the clerk believes that the sample is valid”.",
        "A witness believes that the sample is genuine.",
        "Copies may be filed if it appears to the clerk that —\n  (a) the seal is present; and\n    (b) the receipt is signed.",
        "Copies may be filed if it appears to the clerk that — (a) the seal is present; and (c) the receipt is signed.",
        "Copies may be filed if it appears to the clerk that the seal is present unless the registrar objects.",
    ],
)
def test_unbounded_or_merely_reported_words_do_not_supply_an_assessment(text):
    assert not has_assessment_wording(text)


@pytest.mark.parametrize("change", ["intact", "bypass", "wrong-join", "lost-relative"])
def test_repeated_that_over_counterfactual_alternatives(change):
    effect = "A defective filing is not ground for cancellation"
    head = "it appears to the committee before which the matter is heard"
    first = "other evidence supports the entry"
    last = "if the original were located, it would not affect the finding"
    scope = f"{head} that {first}, or that, {last}"
    text = f"11. {effect} if {scope}."
    d = Draft()
    first_head = head.split(" before")[0] if change == "lost-relative" else head
    last_words = (last,) if change == "bypass" else (head, last)
    test = group(
        d,
        "all" if change == "wrong-join" else "any",
        [
            (d.node("atom", first, excerpts=(first_head, first)), (first,)),
            (d.node("atom", last, excerpts=last_words), (last,)),
        ],
        excerpts=(scope,),
    )
    root = rule(d, test, effect, text, "state")
    if change == "intact":
        assert ground(text, d, root).status == "interpreted"
    else:
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*assessment"):
            ground(text, d, root)


@pytest.mark.parametrize(
    "change",
    ["intact", "force", "clipped-action", "whole-source-atom", "whole-source-effect"],
)
def test_available_order_has_its_full_state_effect(change):
    effect = "An order is available"
    assessed = "the registrar determines that the return has been filed"
    text = f"{effect} if {assessed}."
    d = Draft()
    test = leaf(d, text if change == "whole-source-atom" else assessed)
    action = {"whole-source-effect": text, "clipped-action": "is available"}.get(
        change, effect
    )
    root = rule(d, test, action, text, "prohibit" if change == "force" else "state")
    if change == "intact":
        assert ground(text, d, root).status == "interpreted"
    else:
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*assessment"):
            ground(text, d, root)


@pytest.mark.parametrize(
    "change", ["intact", "unconditional-offence", "borrowed-permission"]
)
def test_relative_modal_is_not_the_assessed_consequence(change):
    relative, offence = "may adjourn a hearing", "commits an offence"
    assessed = "the examiner determines that the seal is broken"
    text = f"An officer who {relative} {offence} if {assessed}."
    d = Draft()
    if change == "intact":
        root = rule(d, leaf(d, assessed), offence, text, "state")
        assert ground(text, d, root).status == "interpreted"
    else:
        root = d.node("effect", offence, value="state")
        extras = (
            (rule(d, leaf(d, assessed), relative, text),)
            if change == "borrowed-permission"
            else ()
        )
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*assessment"):
            ground(text, d, root, *extras)


def test_leading_prerequisite_cannot_be_dropped():
    effect, prerequisite = "the reviewer may release the papers", "a request is filed"
    assessed = "the panel is of the opinion that the papers are complete"
    text = f"When {prerequisite}, {effect} if {assessed}."
    d = Draft()
    root = rule(d, leaf(d, assessed), effect, text)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*assessment"):
        ground(text, d, root)


@pytest.mark.parametrize("time", [False, True])
def test_independent_modifier_cannot_borrow_the_assessment(time):
    effect, assessed = (
        "Copies are admissible",
        "it appears to the examiner that the copy is legible",
    )
    sentence = f"{effect} if {assessed}."
    action = "The clerk must retain the record"
    event = "the inspector returns"
    cue = ("until " if time else "unless ") + event
    text = f"{sentence} {action} {cue}."
    d = Draft()
    owner = rule(d, leaf(d, assessed), effect, sentence, "state")
    other = d.node("effect", action, value="require")
    wrapper = d.node("qualified", f"{action} {cue}")
    mod = d.node(
        "temporal" if time else "exception", cue, value="until" if time else None
    )
    d.link(wrapper, "qualifies", other, action)
    d.link(wrapper, "modifier", mod, cue)
    d.link(
        mod,
        "temporal_event" if time else "exception_when",
        d.node("atom", event, excerpts=(event, assessed)),
        event,
    )
    if not time:
        d.link(mod, "exception_to", other, cue)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*assessment"):
        ground(text, d, owner, wrapper)


_DEFENCE = "It is a defence in a prosecution for a breach of subsection (2) or (4)"
_PROOF = (
    "for a café keeper to prove to the satisfaction of the court that "
    "the keeper did not see and could not reasonably have seen the notice"
)


@pytest.mark.parametrize("gap", [" ", "\u00a0", "\r\n"])
def test_prosecution_scope_is_distinct_from_the_complete_proof(gap):
    raw = f"(5)  {_DEFENCE}{gap}{_PROOF}.\n".encode()
    result = analyze(raw)
    assert result.validated.artifact.status == "interpreted"
    edges = result.source_map["edges"]
    assert {
        edge["kind"]: [raw[a["start"] : a["end"]].decode() for a in edge["anchors"]]
        for edge in edges
        if edge["kind"] in {"when", "then"}
    } == {"when": [_PROOF], "then": [_DEFENCE]}
    assert "subsection (2) or (4)" in result.diagram
    assert "the satisfaction of the court" in result.diagram


@pytest.mark.parametrize(
    ("drop", "diagnostic"),
    [
        ("or (4)", "prosecution scope"),
        ("to the satisfaction of the court", "decision maker"),
        ("and could not reasonably have seen", "complete fact"),
    ],
)
def test_defence_replay_preserves_the_prosecution_and_proof(drop, diagnostic):
    text = f"{_DEFENCE} {_PROOF}."

    def quote(*parts):
        draft = Draft()
        root = draft.node("effect", text, value="state", excerpts=parts)
        return ground(text, draft, root)

    assert quote(text).status == "interpreted"
    with pytest.raises(CompilerError, match=diagnostic):
        quote(*(part.strip() for part in text.split(drop)))


def test_charge_within_the_proof_identifies_the_bearer():
    charge = "charged with failing to return a ticket"
    proof = (
        f"for a driver {charge} to prove that the ticket was lost or that it was stolen"
    )
    text = f"It is a defence {proof}."
    result = analyze(text.encode())
    assert result.validated.artifact.status == "interpreted"
    assert charge in result.diagram
    draft = Draft()
    parts = tuple(part.strip() for part in proof.split(charge))
    condition = draft.node("atom", proof, excerpts=parts), parts
    root = rule(draft, condition, "It is a defence", text, "state")
    with pytest.raises(CompilerError, match="person bearing proof"):
        ground(text, draft, root)


def test_defence_inside_a_notice_is_not_independently_asserted():
    raw = f"The clerk must display the words “{_DEFENCE} {_PROOF}.”".encode()
    assert "STATE: It is a defence" not in analyze(raw).diagram
