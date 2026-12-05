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
    assert quotes(flat, issue) == ["if the seal is broken", flat]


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


@pytest.mark.parametrize("gap", ["\r\n  ", " "])
@pytest.mark.parametrize(
    "actor",
    [
        "A custodian who holds the café permit under this section",
        "A custodian whose licence is current under this section",
        "The custodian on whom a notice is served under this section",
    ],
)
def test_restrictive_actor_guards_every_effect_and_owns_its_reference(gap, actor):
    head = actor + "\u00a0must"
    s = f"7.—(2) {head} —{gap}(a) sign the entry; and{gap}(b) if notified, sign the entry."
    ast, nodes = compile_text(s)
    assert ast.status == "interpreted"
    first, second = (nodes[r] for r in ast.roots)
    assert first.kind == second.kind == "conditional"
    first_guard = nodes[first.condition.to]
    relative, local = (nodes[m.to] for m in nodes[second.condition.to].members)
    assert quotes(s, local) == ["if notified"]
    article, name, restriction = actor.split(" ", 2)
    noun = f"{article} {name}"
    for root, guard in ((first, first_guard), (second, relative)):
        effect = nodes[root.then.to]
        assert quotes(s, effect) == [noun, "must", "sign the entry"]
        assert quotes(s, root.then) == ["must", "sign the entry"]
        assert not effect.references
        assert quotes(s, guard) == [restriction]
        (link,) = guard.references
        ref = nodes[link.to]
        assert quotes(s, ref) == quotes(s, link) == ["this section"]
        assert ref.resolution == "outside_selection"
    assert quotes(s, first)[-1] == "(a) sign the entry; and"
    assert quotes(s, second)[-1] == "(b) if notified, sign the entry."
    assert (
        nodes[first.then.to].anchors[-1].end < nodes[second.then.to].anchors[-1].start
    )


def test_long_action_preserves_the_visible_qualified_actor():
    actor = "A holder of a licence for the operation of a café"
    restriction = "who has received the written notice from the registrar"
    action = "submit the complete register together with the records of all the inspections of the premises carried out during the previous financial year"
    result = analyze(
        f"{actor} {restriction} must — (a) {action}; and (b) retain the original.".encode()
    )
    effects = [n for n in result.source_map["nodes"] if n["kind"] == "effect"]
    assert len(effects) == 2
    assert effects[0]["label"] == f"REQUIRE: {actor} … must … {action}"
    assert actor in effects[1]["label"]
    assert restriction in result.diagram


@pytest.mark.parametrize("gap", ["\r\n  ", " "])
def test_repeated_citation_keeps_distinct_condition_and_effect_owners(gap):
    s = f"7.—(1) An inspector who receives a notice under section 8 may —{gap}(a) keep the receipt; and{gap}(b) issue a direction under section 8."
    ast, nodes = compile_text(s)
    assert ast.status == "interpreted"
    first, second = (nodes[r] for r in ast.roots)
    for rule in (first, second):
        condition = nodes[rule.condition.to]
        (link,) = condition.references
        assert link.anchors[0].start == s.encode().index(b"section 8")
    (link,) = nodes[second.then.to].references
    assert link.anchors[0].start == s.encode().rindex(b"section 8")


def test_proviso_can_name_its_scope_after_provided_that():
    proviso = "provided that, for all the paragraphs, the commissioner"
    s = f"The keeper must — (a) record the date; and (b) issue a receipt, {proviso}"
    ast, nodes = compile_text(s)
    assert ast.status == "unsupported"
    (issue,) = nodes.values()
    assert quotes(s, issue) == [proviso, s]
    assert "complete criterion" in issue.reason


def test_alternative_actions_stay_in_one_permission():
    text = "The court may — (a) adjourn the hearing; or (b) discharge the witness."
    ast, nodes = compile_text(text)
    assert ast.status == "interpreted"
    (effect,) = (nodes[root] for root in ast.roots)
    assert effect.kind == "effect" and effect.mode == "permit"
    assert quotes(text, effect) == [
        "The court may",
        "(a) adjourn the hearing; or (b) discharge the witness.",
    ]


@pytest.mark.parametrize("gap", ["\r\n  ", " "])
def test_unfinished_local_condition_retains_complete_siblings(gap):
    s = f"The café keeper must —{gap}(a) seal the copy;{gap}(b) if requested, seal the copy; and{gap}(c) if the barometer"
    ast, nodes = compile_text(s)
    assert ast.status == "partial"
    first, second, issue = (nodes[r] for r in ast.roots)
    assert first.anchors[-1].start == s.encode().index(b"seal the copy")
    assert nodes[second.then.to].anchors[-1].start == s.encode().rindex(
        b"seal the copy"
    )
    assert quotes(s, nodes[second.condition.to]) == ["if requested"]
    assert quotes(s, issue) == ["(c) if the barometer"]
    assert issue.status == "unsupported" and "no identifiable action" in issue.reason


@pytest.mark.parametrize(
    ("join", "tail"),
    [
        ("and", "unless the licence"),
        ("and", "if both paragraphs"),
        ("and", "if the preceding duty"),
        ("and", "if this section applies"),
        ("or", "if the barometer"),
        ("and", "sign the original, if the clerk"),
    ],
)
def test_incomplete_list_without_independent_scope_withholds_all(join, tail):
    s = f"The keeper must — (a) seal the copy; {join} (b) {tail}"
    ast, nodes = compile_text(s)
    (issue,) = nodes.values()
    assert ast.status == "unsupported"
    assert quotes(s, issue) == [tail, s]


@pytest.mark.parametrize("gap", ["\r\n  ", " "])
def test_qualified_actor_still_governs_the_retained_duty_in_a_partial_result(gap):
    s = f"A keeper who receives a café notice must —{gap}(a) record the date; and{gap}(b) if the cabinet"
    ast, nodes = compile_text(s)
    assert ast.status == "partial"
    rule, issue = (nodes[r] for r in ast.roots)
    assert quotes(s, nodes[rule.condition.to]) == ["who receives a café notice"]
    assert quotes(s, nodes[rule.then.to]) == ["A keeper", "must", "record the date"]
    assert quotes(s, issue) == ["(b) if the cabinet"]


@pytest.mark.parametrize("gap", ["\r\n  ", " "])
@pytest.mark.parametrize(
    ("scope", "complete"),
    [("both", True), ("all", True), ("these", False), ("some", False)],
)
def test_common_proviso_distinguishes_explicit_scope_from_missing_criterion(
    gap, scope, complete
):
    proviso = f"provided, for\u00a0{scope} paragraphs, that the complainant"
    s = f"A keeper who receives a notice must —{gap}(a) record the date; and{gap}(b) issue a receipt,{gap}{proviso}"
    ast, nodes = compile_text(s)
    assert ast.status == "unsupported"
    (issue,) = nodes.values()
    assert (
        "applies to all paragraphs" in issue.reason
        if complete
        else "scope cannot be established" in issue.reason
    )
    assert quotes(s, issue) == (
        [proviso, s] if complete else [f"issue a receipt,{gap}{proviso}", s]
    )


def test_both_paragraphs_does_not_resolve_the_scope_of_a_three_paragraph_list():
    s = "A keeper must — (a) record the date; (b) file a copy; and (c) issue a receipt, provided, for both paragraphs, that the complainant"
    ast, nodes = compile_text(s)
    assert ast.status == "unsupported"
    (issue,) = nodes.values()
    assert "scope cannot be established" in issue.reason


@pytest.mark.parametrize(
    "subject",
    [
        "The holder who the permit",
        "The holder whose licence",
        "The inspector who files a report and the keeper",
        "The holder who may apply",
    ],
)
def test_unsupported_actor_warning_identifies_the_lead(subject):
    s = f"{subject} must — (a) sign the entry; and (b) file the copy."
    ast, nodes = compile_text(s)
    (issue,) = nodes.values()
    assert ast.status == "unsupported"
    assert quotes(s, issue) == [subject, s]
    assert "single shared actor" in issue.reason


def test_specifying_a_form_stays_inside_the_submission():
    action = "submit a record in such form and manner as the registrar may specify"
    s = f"The holder who receives a permit must — (a) sign the record; and (b) {action}."
    ast, nodes = compile_text(s)
    assert ast.status == "interpreted"
    assert sum(n.kind == "effect" for n in nodes.values()) == 2
    assert quotes(s, nodes[nodes[ast.roots[1]].then.to])[-1] == action
    s = s.replace("a record in", "a record and the clerk must seal it in")
    ast, nodes = compile_text(s)
    assert ast.status == "unsupported"
    (issue,) = nodes.values()
    assert "clerk must seal it" in quotes(s, issue)[0]
