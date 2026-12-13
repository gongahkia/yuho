import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source


def _links(result, relation):
    names = {n["id"]: n["label"] for n in result.source_map["nodes"]}
    return [
        (names[e["source"]], names[e["target"]])
        for e in result.source_map["edges"]
        if e["kind"] == relation
    ]


@pytest.mark.parametrize("sep", [" ", "\r\n", "\u00a0"])
def test_presumption_is_rebuttable_and_its_application_is_limited(sep):
    context = "As to the time of service"
    rebuttal = "unless the contrary is proved."
    scope = "only to a record signed by both messengers."
    first = f"{context}, however, a notice in the café log shall be taken to have been served at noon {rebuttal}"
    second = f"Subsection (1) applies {scope}"
    raw = f"(1) {first}{sep}(2) {second}".encode()
    result = analyze(raw)
    head = "(1) STATE: a notice in the café log shall be taken"
    limit = "(2) STATE: Subsection (1) applies"
    assert _links(result, "subject_matter") == [(head, context)]
    assert _links(result, "exception") == [(head, rebuttal)]
    assert _links(result, "limited_to") == [(limit, scope)]
    assert _links(result, "limits") == [(limit, head)]
    (edge,) = [e for e in result.source_map["edges"] if e["kind"] == "limits"]
    (a,) = edge["anchors"]
    assert raw[a["start"] : a["end"]] == b"Subsection (1) applies"
    selection = prepare_selection(ingest_source("selection", raw))

    def replay(text):
        draft = Draft()
        return ground_proposal(
            selection,
            draft.proposal(
                selection,
                draft.node("effect", text, value="state"),
                draft.node("effect", second, value="state"),
            ),
        )

    replay(first)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*unless the contrary"):
        replay(first.removesuffix(" " + rebuttal))


def test_limitation_and_permission_have_distinct_owners():
    text = (
        "(1) The rule on public access does not extend to a visit for repair of the glass. "
        "(2) An owner of a stall may also be admitted to collect goods, unless the building is unsafe. "
        "(3) A certificate under subsection (2) has no effect on the exclusion under subsection (1)."
    )
    result = analyze(text.encode())
    assert _links(result, "excluded_cases") == [
        (
            "(1) STATE: The rule on public access does not extend",
            "to a visit for repair of the glass.",
        )
    ]
    assert _links(result, "exception") == [
        (
            "(2) PERMIT: An owner of a stall may also be admitted",
            "unless the building is unsafe.",
        )
    ]
    assert _links(result, "unaffected") == [
        (
            "(3) STATE: A certificate under subsection (2) has no effect",
            "on the exclusion under subsection (1).",
        )
    ]
    assert len([n for n in result.source_map["nodes"] if "PERMIT:" in n["label"]]) == 1


def test_express_saving_preserves_the_cited_exception_and_the_outer_application():
    text = (
        "(1) Except as provided in subsection (2), this Act binds the Board and applies to — "
        "(a) any hall let by the Board; and (b) a building used for its business. "
        "(2) Nothing in this Act renders the Board liable to prosecution. "
        "(3) To avoid doubt, no contractor is immune from prosecution merely by reason of a contract with the Board."
    )
    result = analyze(text.encode())
    head = "(1) STATE: this Act binds the Board and applies"
    assert _links(result, "exception") == [
        (head, "Except as provided in subsection (2)")
    ]
    assert _links(result, "subject_to") == [
        (head, "(2) STATE: Nothing in this Act renders")
    ]
    assert [item for _, item in _links(result, "list_member")] == [
        "any hall let by the Board",
        "a building used for its business.",
    ]
    assert "no contractor is immune" in result.diagram


@pytest.mark.parametrize(
    "words",
    [
        "A certificate states that a notice is treated as a claim.",
        "A notice recites that a duty does not extend to minors.",
        "It is alleged that a party is exempt from the rule.",
        "A statement that a person is immune from civil proceedings is false.",
        "If an appellant asks whether the exception applies to a witness, the judge must reply.",
    ],
)
def test_descriptions_of_a_rule_do_not_create_new_rules(words):
    result = analyze((words + " The clerk must seal the register.").encode())
    for role in [
        "excluded_cases",
        "legal_effect",
        "limited_to",
        "unaffected",
        "covers",
    ]:
        assert not _links(result, role)


def test_a_terminal_restriction_does_not_reverse_the_direction_of_immunity():
    text = (
        "This section does not apply to an appeal from the Court. "
        "A person is exempt from the filing fee only if the clerk certifies hardship."
    )
    view = analyze(text.encode())
    assert _links(view, "necessary_condition") == [
        ("STATE: A person is exempt", "only if the clerk certifies hardship.")
    ]
    assert not _links(view, "when")


@pytest.mark.parametrize(
    "words",
    [
        "An applicant applies to the tribunal for leave.",
        "The keeper of the order applies to the court for directions.",
        "The report is taken to the office.",
        "A patient is treated for exhaustion.",
        "The ticket is available at the counter.",
        "A clerk is considered for a new post.",
    ],
)
def test_a_procedural_or_physical_verb_is_not_a_declaration(words):
    view = analyze(words.encode())
    assert not _links(view, "legal_effect")
    assert not _links(view, "covers")


def test_neither_exception_extends_the_underlying_exemption():
    view = analyze(
        b"Neither exception in subsection (4) extends to a register bearing a red stamp unless a judge approves."
    )
    head = "STATE: Neither exception in subsection (4) extends"
    assert _links(view, "excluded_cases") == [
        (head, "to a register bearing a red stamp")
    ]
    assert _links(view, "exception") == [(head, "unless a judge approves.")]
    assert not _links(view, "covers")


def test_an_express_concession_preserves_the_underlying_award():
    text = "An award under subsection (1) remains payable even if the employee resigns."
    view = analyze(text.encode())
    assert _links(view, "still_applies") == [
        (
            "STATE: An award under subsection (1) remains payable",
            "even if the employee resigns.",
        )
    ]
    assert not _links(view, "when")


@pytest.mark.parametrize(
    "ending", ["unless the clerk", "only if the notice is", "unless the officer has"]
)
def test_a_clipped_limit_is_not_a_completed_declaration(ending):
    text = f"The application is deemed to be withdrawn {ending}."
    view = analyze(text.encode())
    assert view.validated.artifact.status != "interpreted"


@pytest.mark.parametrize(
    "context",
    [
        "Before the district judge",
        "In a café licensing appeal",
        "At a public\r\ninquiry",
        "On review",
    ],
)
@pytest.mark.parametrize(
    "subject,mode", [("no signed copy", "prohibit"), ("a certified copy", "permit")]
)
def test_the_forum_limits_the_main_rule_and_keeps_its_subject(context, subject, mode):
    main = f"{subject} may be admitted"
    raw = f"{context}, {main} as evidence of service.".encode()
    view = analyze(raw)
    head = f"{mode.upper()}: {main}"
    assert _links(view, "setting") == [(head, " ".join(context.split()))]
    assert _links(view, "scope") == [(head, "as evidence of service.")]
    edge = view.source_map["edges"][0]
    (a,) = edge["anchors"]
    assert raw[a["start"] : a["end"]].decode() == context


@pytest.mark.parametrize(
    "words",
    [
        "At a hearing, no fewer than two copies may be admitted as evidence.",
        "In an appeal, no copy may not be received in evidence.",
        "At the meeting, the clerk says no copy may be admitted as evidence.",
        "Before a judge, a report that no copy may be given in evidence is required.",
        "In an appeal, a copy may be missing.",
    ],
)
def test_an_opening_context_is_no_evidence_of_an_operative_power(words):
    view = analyze(words.encode())
    assert not any(
        n["label"].startswith(("PERMIT:", "PROHIBIT:"))
        for n in view.source_map["nodes"]
    )
