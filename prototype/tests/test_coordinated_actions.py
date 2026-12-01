"""Ownership of the lead-in and qualifications in coordinated statutory actions."""

import pytest
from yuho.analysis import analyze
from yuho.validate import load_artifact


def compile_text(text):
    result = analyze(text.encode())
    ast = load_artifact(result.validated.artifact.model_dump_json().encode()).artifact
    raw = ast.sources[0].original_bytes()
    assert raw == text.encode()
    return ast, {n.id: n for n in ast.nodes}


def quotes(text, item):
    raw = text.encode()
    return [raw[a.start : a.end].decode() for a in item.anchors]


@pytest.mark.parametrize("gap", ["\n  ", " ", "\r\n  "])
def test_leadin_with_branch_local_trigger(gap):
    text = (
        "41.—(2)\u00a0 Subject to the written direction of the Board, the officer may —"
        + gap
        + "(a) retain the café’s notice; and"
        + gap
        + "(b) when the seal is broken, return the café’s notice."
    )
    ast, nodes = compile_text(text)
    assert ast.status == "interpreted"
    first, second = (nodes[k] for k in ast.roots)
    for root in (first, second):
        modifier = nodes[root.modifiers[0].to]
        assert quotes(text, nodes[modifier.reference.to]) == [
            "the written direction of the Board"
        ]
        assert nodes[modifier.reference.to].resolution == "outside_selection"
    effect = nodes[first.target.to]
    guarded = nodes[second.target.to]
    assert quotes(text, effect) == ["the officer may", "retain the café’s notice"]
    assert quotes(text, nodes[guarded.condition.to]) == ["when the seal is broken"]
    assert quotes(text, nodes[guarded.then.to]) == [
        "the officer may",
        "return the café’s notice",
    ]
    assert effect.mode == nodes[guarded.then.to].mode == "permit"
    assert quotes(text, first.target)[-1] == "retain the café’s notice"
    assert quotes(text, second.target)[-1] == "return the café’s notice"


@pytest.mark.parametrize("gap", ["\n  ", " "])
def test_repeated_action_is_bound_to_its_own_paragraph(gap):
    text = (
        "If the file is sealed, the clerk must —"
        + gap
        + "(a) if notified, sign the copy; and"
        + gap
        + "(b) unless excused, sign the copy."
    )
    ast, nodes = compile_text(text)
    assert ast.status == "interpreted"
    first, second = (nodes[k] for k in ast.roots)
    group = nodes[first.condition.to]
    assert [quotes(text, nodes[m.to]) for m in group.members] == [
        ["If the file is sealed"],
        ["if notified"],
    ]
    guard = nodes[second.target.to]
    exception = nodes[second.modifiers[0].to]
    assert exception.target.to == guard.id
    assert quotes(text, nodes[exception.condition.to]) == ["excused"]
    assert quotes(text, nodes[guard.condition.to]) == ["If the file is sealed"]
    a, b = (nodes[r.then.to] for r in (first, guard))
    assert a.mode == b.mode == "require"
    assert [n.anchors[-1].start for n in (a, b)] == [
        text.encode().find(b"sign the copy"),
        text.encode().rfind(b"sign the copy"),
    ]


def test_closing_condition_needs_scope_evidence():
    text = "The registrar must —\r\n  (a) retain the notice; and\r\n  (b) file a copy,\r\nif the seal is broken."
    ast, nodes = compile_text(text)
    assert ast.status == "interpreted"
    assert [quotes(text, nodes[nodes[r].condition.to]) for r in ast.roots] == [
        ["if the seal is broken"]
    ] * 2
    flat = " ".join(text.split())
    ast, nodes = compile_text(flat)
    assert ast.status == "ambiguous"
    (issue,) = nodes.values()
    assert "last paragraph or the whole list" in issue.reason
    assert quotes(flat, issue) == [flat]


def test_reported_event_and_purpose_are_branch_local():
    text = "The inspector may —\n  (a) retain the permit; and\n  (b) inspect the books for the purpose of verifying the payments."
    ast, nodes = compile_text(text)
    first, second = (nodes[r] for r in ast.roots)
    assert first.kind == "effect"
    assert quotes(text, nodes[second.condition.to]) == [
        "for the purpose of verifying the payments"
    ]
    assert quotes(text, nodes[second.then.to])[-1] == "inspect the books"


@pytest.mark.parametrize(
    ("prefix", "cite", "resolution"),
    [
        ("7.—(2) ", "subsection (1)", "outside_selection"),
        ("", "section 7", "unresolved"),
    ],
)
def test_priority_preserves_the_cited_authority(prefix, cite, resolution):
    text = (
        prefix
        + f"Subject to {cite}, the clerk must — (a) retain the notice; and (b) file the order."
    )
    ast, nodes = compile_text(text)
    assert ast.status == "interpreted"
    refs = [n for n in nodes.values() if n.kind == "reference"]
    assert len(refs) == 2
    assert all(n.resolution == resolution and quotes(text, n) == [cite] for n in refs)


@pytest.mark.parametrize(
    "text",
    [
        "The clerk must — (a) file a copy; or (b) keep the original.",
        "The clerk must not — (a) file a copy; and (b) keep the original.",
        "The clerk may — (a) keep a copy; and (c) file the original.",
        "The clerk may — (a) keep a copy; and (b) if duly notified, the registrar shall return it.",
        "The clerk may — (a) determine if the seal is broken; and (b) file a report.",
        "The clerk may — (a) keep a copy; and (b) return the.",
        "The clerk may — (a) as soon as possible; and (b) within seven days.",
        "The clerk may — (a) keep a copy; and (b) file a notice. The register must also be signed.",
        "The clerk may —\n  (a) sign the copy; and\n    (b) file the original.",
        "The clerk may — (a) retain the notice; and (b) file the copy if the seal is broken.",
        "The clerk must — (a) report payments received for the purpose of education; and (b) return the records.",
        "The clerk may — (a) keep a copy; and (b) file the original, with the written approval of the Board.",
    ],
)
def test_incomplete_or_ambiguous_authority_stays_withheld(text):
    ast, _ = compile_text(text)
    assert ast.status in {"ambiguous", "unsupported"}


@pytest.mark.parametrize("gap", ["\r\n  ", " "])
def test_reporting_verb_keeps_embedded_duties_in_notice_content(gap):
    head = "A notice under subsection (1) must specify"
    text = (
        "(2) "
        + head
        + " —"
        + gap
        + "(a) the time within which the contractor must complete the repairs; and"
        + gap
        + "(b) if a permit is required, that the contractor must obtain it before the inspection."
    )
    ast, nodes = compile_text(text)
    assert ast.status == "interpreted"
    first, second = (nodes[k] for k in ast.roots)
    assert quotes(text, first) == [
        head,
        "the time within which the contractor must complete the repairs",
    ]
    assert quotes(text, nodes[second.then.to]) == [
        head,
        "that the contractor must obtain it before the inspection",
    ]
    assert quotes(text, nodes[second.condition.to]) == ["if a permit is required"]
    effects = [n for n in nodes.values() if n.kind == "effect"]
    assert len(effects) == 2 and all(n.mode == "require" for n in effects)


@pytest.mark.parametrize("gap", ["\n  ", " "])
def test_internal_deadline_does_not_become_a_closing_scope_question(gap):
    text = (
        "The inspector must —"
        + gap
        + "(a) notify the builder; and"
        + gap
        + "(b) carry out, within the time specified in the direction, the additional checks."
    )
    ast, nodes = compile_text(text)
    assert ast.status == "interpreted"
    first, second = (nodes[k] for k in ast.roots)
    assert first.kind == second.kind == "effect"
    assert (
        quotes(text, second)[-1]
        == "carry out, within the time specified in the direction, the additional checks"
    )


@pytest.mark.parametrize(
    "ending",
    [
        "the amount, when the order is served.",
        "the amount when the order is served.",
        "that the clerk acts if the notice is signed.",
        "the fee and the inspector must approve it.",
        "the date; or the fee.",
    ],
)
def test_content_with_unsettled_or_separate_obligations_stays_withheld(ending):
    text = "The notice must state — (a) the permit number; and (b) " + ending
    ast, _ = compile_text(text)
    assert ast.status in {"ambiguous", "unsupported"}


def test_unfamiliar_transitive_actions_inherit_only_their_own_conditions():
    s = "After completion of the inventory, the conservator must — (a) laminate the label; and (b) if the tray is dry, emboss its cover."
    ast, nodes = compile_text(s)
    assert ast.status == "interpreted"
    a, b = (nodes[k] for k in ast.roots)
    assert quotes(s, nodes[a.condition.to]) == ["After completion of the inventory"]
    assert [quotes(s, nodes[m.to])[0] for m in nodes[b.condition.to].members] == [
        "After completion of the inventory",
        "if the tray is dry",
    ]
    assert quotes(s, nodes[a.then.to]) == ["the conservator must", "laminate the label"]
    assert quotes(s, nodes[b.then.to]) == ["the conservator must", "emboss its cover"]


@pytest.mark.parametrize(
    "fragment",
    [
        "under the ledger",
        "pending the licence",
        "quickly the cover",
        "although the order applies",
        "near the deposit",
        "following the inspection",
        "because the cabinet is occupied",
        "was the custodian",
        "varnishes the cabinet",
    ],
)
def test_an_article_after_a_fragment_does_not_make_it_an_action(fragment):
    ast, _ = compile_text(
        f"The clerk may — (a) varnish the cabinet; and (b) {fragment}."
    )
    assert ast.status in {"unsupported", "ambiguous"}


def test_uncertain_disjunctive_attachment_preserves_the_choice():
    s = "The curator may — (a) polish the frame; or (b) varnish its cover, after the inspector consents."
    ast, nodes = compile_text(s)
    assert ast.status == "ambiguous"
    (issue,) = nodes.values()
    assert "last paragraph or the whole list" in issue.reason
