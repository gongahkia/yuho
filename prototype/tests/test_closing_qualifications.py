import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.source import ingest_source


def roles(text):
    raw = text.encode()
    result = analyze(raw)
    nodes = {n["id"]: n for n in result.source_map["nodes"]}
    return [
        (
            nodes[e["source"]]["label"],
            e["kind"],
            nodes[e["target"]]["label"],
            [raw[a["start"] : a["end"]].decode() for a in e["anchors"]],
        )
        for e in result.source_map["edges"]
    ]


def clause(tail, space=" "):
    return (
        "A keeper commits an offence if — (a) the keeper uses the café seal; or "
        f"(b) the keeper issues a certificate,{space}{tail}"
    )


@pytest.mark.parametrize("space", [" ", "\n", "\r\n  ", "\u00a0"])
@pytest.mark.parametrize(
    "tail",
    [
        "without the consent of the board.",
        "during a period of suspension.",
        "unless the board directs otherwise.",
        "with intent to deceive a visitor.",
        "after the authority has expired.",
    ],
)
def test_an_open_attachment_is_not_assigned_by_position_or_layout(space, tail):
    entries = roles(clause(tail, space))
    assert [to for _, k, to, _ in entries if k == "list_member"] == [
        "the keeper uses the café seal",
        "the keeper issues a certificate",
    ]
    assert ("Alternatives", "possible_qualification", tail, [tail]) in entries
    [(where, note, words)] = [(f, t, q) for f, k, t, q in entries if k == "scope_note"]
    assert where == tail and "whole list" in note and "last" in note
    assert words == [tail]


@pytest.mark.parametrize(
    "tail",
    [
        "in either case without leave.",
        "in both cases, with the intention of deceiving a visitor.",
        "in each case after the licence expires.",
    ],
)
def test_an_explicit_common_restriction_qualifies_the_options_together(tail):
    entries = roles(clause(tail))
    assert ("Alternatives", "applies_to_all", tail, [tail]) in entries
    assert not any(
        k == "scope_note" or (k == "list_member" and tail in to)
        for _, k, to, _ in entries
    )


@pytest.mark.parametrize(
    "letter,owner",
    [("a", "the keeper uses the café seal"), ("b", "the keeper issues a certificate")],
)
def test_specific_paragraph_reference_belongs_to_its_named_item(letter, owner):
    tail = f"in the case of paragraph ({letter}) only, without the board's leave."
    entries = roles(clause(tail))
    assert (owner, "qualification", tail, [tail]) in entries
    assert not any(k == "scope_note" for _, k, _, _ in entries)


def test_a_named_condition_in_a_conjunction_is_not_distributed_by_guesswork():
    tail = "in both cases, after the hearing."
    wording = clause(tail).replace(
        "; or (b)", "; (b) the keeper signs a notice; and (c)"
    )
    entries = roles(wording)
    assert len([1 for _, k, _, _ in entries if k == "list_member"]) == 3
    assert not any(k == "applies_to_all" for _, k, _, _ in entries)
    assert any(k == "scope_note" and q == [tail] for _, k, _, q in entries)


@pytest.mark.parametrize(
    "last",
    [
        "the keeper issues a certificate without the consent of the board.",
        "after the hearing, the keeper issues a certificate.",
        "the keeper, without the board's leave, issues a certificate.",
    ],
)
def test_an_integrated_description_is_kept_intact(last):
    entries = roles(
        "A keeper commits an offence if — (a) the seal is lost; or (b) " + last
    )
    assert any(k == "list_member" and to == last for _, k, to, _ in entries)
    assert not any(k == "applies_to_all" for _, k, _, _ in entries)


def test_uncertain_attachment_does_not_allow_omitting_the_qualifier():
    tail = "without the consent of the board."
    text = clause(tail)
    head, rest = text.split(" if ")
    selection = prepare_selection(ingest_source("selection", text.encode()))

    def replay(test):
        draft = Draft()
        effect = draft.node("effect", head, value="state")
        root = guarded(
            draft, leaf(draft, "if " + test), effect, (head,), excerpts=(text,)
        )
        return ground_proposal(selection, draft.proposal(selection, root))

    replay(rest)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*without the consent"):
        replay(rest.removesuffix(", " + tail))


def test_a_clipped_option_does_not_generate_an_empty_branch():
    raw = "A resident commits an offence if — (a) the resident enters a hall; or (b) , without leave."
    entries = roles(raw)
    assert any(k == "scope_note" and "complete" in t for _, k, t, _ in entries)
    assert not any(k == "list_member" for _, k, _, _ in entries)
    assert all(t and all(q) for _, _, t, q in entries)


def test_a_complex_final_phrase_must_not_be_pinned_to_the_last_option():
    words = "without the permission of A, B or C."
    entries = roles(clause(words))
    assert any(k == "scope_note" and q == [words] for _, k, t, q in entries)
    assert not any(k == "list_member" and words in t for _, k, t, _ in entries)


def test_an_unknown_reference_does_not_single_out_a_visible_item():
    words = "in the case of paragraph (c) only, without the consent of the owner."
    entries = roles(clause(words))
    assert any(k == "scope_note" and q == [words] for _, k, _, q in entries)
    assert not any(k in {"qualification", "applies_to_all"} for _, k, _, _ in entries)
