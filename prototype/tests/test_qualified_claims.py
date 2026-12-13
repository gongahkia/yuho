import pytest
from yuho.analysis import analyze, render_analysis
from yuho.ast import Atom, Effect, ExceptionModifier, Not, Qualified
from yuho.diagnostics import CompilerError
from yuho.extract import Evidence, ground_proposal, prepare_selection
from yuho.rule_draft import Draft, except_when, leaf
from yuho.source import ingest_source


@pytest.mark.parametrize(
    ("force", "mode", "altered"),
    [
        ("must not", "prohibit", "permit"),
        ("may", "permit", "prohibit"),
        ("must", "require", "permit"),
    ],
)
def test_exception_preserves_the_legal_force_of_its_target(force, mode, altered):
    action = f"The officer {force} open the sealed register"
    condition = "the court grants leave"
    cue = f"unless {condition}"
    text = f"{action} {cue}."
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)

    def proposal(value, test_words=condition):
        draft = Draft()
        effect = draft.node("effect", action, value=value)
        root = except_when(
            draft,
            effect,
            cue,
            leaf(draft, test_words),
            target_evidence=(action,),
            excerpts=(text,),
        )
        return draft.proposal(selection, root)

    assert ground_proposal(selection, proposal(mode)).artifact.status == "interpreted"
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION.*written legal force"):
        ground_proposal(selection, proposal(altered))
    with pytest.raises(
        CompilerError, match="EVIDENCE_ASSERTION.*governing qualification"
    ):
        ground_proposal(selection, proposal(mode, "the court"))

    result = analyze(source.original_bytes())
    graph = result.validated.artifact
    nodes = {node.id: node for node in graph.nodes}
    root = nodes[graph.roots[0]]
    assert isinstance(root, Qualified)
    effect = nodes[root.target.to]
    assert isinstance(effect, Effect) and effect.mode == mode
    modifier = nodes[root.modifiers[0].to]
    assert isinstance(modifier, ExceptionModifier) and modifier.target.to == effect.id
    assert source.recover_text(nodes[modifier.condition.to].anchors[0]) == condition


def test_necessary_condition_limits_permission_without_creating_an_affirmative_trigger():
    raw = "The magistrate may reopen the hearing only if the suspect gives consent.".encode()
    artifact = analyze(raw).validated.artifact
    nodes = {node.id: node for node in artifact.nodes}
    root = nodes[artifact.roots[0]]
    assert isinstance(root, Qualified)
    modifier = nodes[root.modifiers[0].to]
    assert isinstance(modifier, ExceptionModifier)
    test = nodes[modifier.condition.to]
    assert isinstance(test, Not)
    criterion = nodes[test.operand.to]
    assert isinstance(criterion, Atom)
    assert (
        artifact.sources[0].recover_text(criterion.anchors[0])
        == "the suspect gives consent"
    )


@pytest.mark.parametrize(
    ("preposition", "authority", "clipped"),
    [
        (
            "with",
            "the written consent of the Public Prosecutor for taking a copy",
            (
                "the written consent",
                "consent of the Public Prosecutor for taking a copy",
                "the written consent of the Public Prosecutor",
            ),
        ),
        (
            "under",
            "a written order of\r\nthe court",
            ("a written order", "order of\r\nthe court"),
        ),
    ],
)
def test_exception_can_cite_its_preposition_on_the_owning_link(
    preposition, authority, clipped
):
    effect = "The custodian must not open the café register"
    phrase = f"{preposition}\u00a0{authority}"
    cue = f"except {phrase}"
    raw = f"{effect}\r\n{cue}.".encode()
    source = ingest_source("selection", raw)
    selection = prepare_selection(source)

    def proposal(atom, link, *, mode="prohibit"):
        draft = Draft()
        action = draft.node("effect", effect, value=mode)
        test = draft.node("atom", atom)
        root = except_when(
            draft,
            action,
            cue,
            (test, (link,)),
            target_evidence=(effect,),
            excerpts=(raw.decode(),),
        )
        return draft.proposal(selection, root)

    for wording, link in (
        (authority, preposition),
        (authority, cue),
        (phrase, preposition),
    ):
        result = render_analysis(ground_proposal(selection, proposal(wording, link)))
        nodes = result.source_map["nodes"]
        edges = result.source_map["edges"]
        edge_map = next(e for e in edges if e["kind"] == "exception_when")
        atom_map = next(n for n in nodes if n["id"] == edge_map["target"])
        assert " ".join(atom_map["label"].replace("<br/>", " ").split()) == (
            " ".join(wording.split())
        )
        for item, quoted in ((atom_map, wording), (edge_map, link)):
            (span,) = item["anchors"]
            start = raw.index(quoted.encode())
            assert (span["start"], span["end"]) == (
                start,
                start + len(quoted.encode()),
            )

    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
        ground_proposal(selection, proposal(authority, "except"))
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
        ground_proposal(selection, proposal(authority, cue, mode="permit"))
    for fragment in clipped:
        with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
            ground_proposal(selection, proposal(fragment, cue))


def test_exception_cannot_borrow_its_preposition_from_another_sentence():
    action = "The officer must not file the record"
    authority = "the consent of the court"
    exception = f"except with {authority}"
    raw = f"{action} {exception}.\nThe clerk must file the receipt with the register.".encode()
    selection = prepare_selection(ingest_source("selection", raw))
    previous = next(s.id for s in selection.segments[1:] if s.text.startswith(action))
    other = next(s.id for s in selection.segments[1:] if s.text.startswith("The clerk"))
    draft = Draft()
    effect = draft.node("effect", action, value="prohibit")
    atom = draft.node("atom", authority)
    second = draft.node(
        "effect", "The clerk must file the receipt with the register", value="require"
    )
    local = except_when(
        draft,
        effect,
        Evidence(segment=previous, excerpt=exception),
        (atom, (Evidence(segment=other, excerpt="with"),)),
        target_evidence=(action,),
    )
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
        ground_proposal(selection, draft.proposal(selection, local, second))


@pytest.mark.parametrize(
    ("action", "authority"),
    [
        ("No proceedings shall be commenced", "the written consent of a magistrate"),
        (
            "The clerk must not remove the seal",
            "the consent in writing of the judge or their deputy",
        ),
        (
            "A notice shall not be published",
            "the consent of the other party or the order of the court",
        ),
    ],
)
def test_without_named_authority_lifts_the_written_prohibition(action, authority):
    cue = f"without {authority}"
    text = f"{action} {cue}."
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)

    def proposal(test_words, force="prohibit", condition_link="without"):
        draft = Draft()
        effect = draft.node("effect", action, value=force)
        atom = draft.node("atom", test_words)
        root = except_when(
            draft,
            effect,
            cue,
            (atom, (condition_link,)),
            target_evidence=(action,),
            excerpts=(text,),
        )
        return draft.proposal(selection, root)

    assert (
        ground_proposal(selection, proposal(authority)).artifact.status == "interpreted"
    )
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
        ground_proposal(selection, proposal(authority, force="permit"))
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
        ground_proposal(
            selection, proposal(authority.rsplit(" ", 1)[0], condition_link=cue)
        )
    result = analyze(text.encode())
    artifact = result.validated.artifact
    by_id = {node.id: node for node in artifact.nodes}
    rule = by_id[artifact.roots[0]]
    assert isinstance(rule, Qualified)
    effect, modifier = by_id[rule.target.to], by_id[rule.modifiers[0].to]
    assert isinstance(effect, Effect) and effect.mode == "prohibit"
    assert isinstance(modifier, ExceptionModifier) and modifier.target.to == effect.id
    atom = by_id[modifier.condition.to]
    assert isinstance(atom, Atom)
    assert source.recover_text(atom.anchors[0]) == authority


@pytest.mark.parametrize(
    "text",
    [
        "The officer may inspect the document without the approval of the court.",
        "The officer must not copy the record without the consent of the court or the seal is broken.",
    ],
)
def test_without_alone_does_not_prove_a_consent_exception(text):
    result = analyze(text.encode()).validated.artifact
    assert not any(isinstance(node, ExceptionModifier) for node in result.nodes)


@pytest.mark.parametrize(
    ("context", "rule", "purpose", "mode"),
    [
        (
            "In a criminal trial,",
            "the café receipt is admissible",
            "only to prove service",
            "state",
        ),
        (
            "In a prosecution for perjury,",
            "the transcript may be tendered in evidence",
            "to prove a date",
            "permit",
        ),
        (
            "For the purposes of this section,",
            "the certificate is to be received by the court as prima facie evidence",
            "of the entry",
            "require",
        ),
        (
            "In criminal proceedings,",
            "the recording must not be received in evidence",
            "against the defendant",
            "prohibit",
        ),
    ],
)
def test_evidentiary_use_keeps_each_material_limit(context, rule, purpose, mode):
    text = f"{context}\r\n{rule}\u00a0{purpose}."
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)

    def replay(wording):
        draft = Draft()
        root = draft.node("effect", wording, value=mode)
        return ground_proposal(selection, draft.proposal(selection, root))

    full = text[:-1]
    assert replay(full).artifact.status == "interpreted"
    for fragment, omitted in (
        (f"{context}\r\n{rule}", purpose),
        (f"{rule}\u00a0{purpose}", context.rstrip(",")),
    ):
        with pytest.raises(
            CompilerError, match="EVIDENCE_ASSERTION.*governing limits"
        ) as error:
            replay(fragment)
        assert any(omitted in d.message for d in error.value.diagnostics)
    with pytest.raises(CompilerError) as both:
        replay(rule)
    assert context.rstrip(",") in str(both.value)
    assert purpose in str(both.value)
    result = analyze(source.original_bytes())
    assert result.validated.artifact.status == "interpreted"
    effect = next(n for n in result.validated.artifact.nodes if isinstance(n, Effect))
    assert effect.mode == mode
    assert source.recover_text(effect.anchors[0]).removesuffix(".") == full
    assert {link["kind"] for link in result.source_map["edges"]} == {
        "setting",
        "evidential_scope",
    }
    for link in result.source_map["edges"]:
        (anchor,) = link["anchors"]
        required = context.rstrip(",") if link["kind"] == "setting" else purpose
        assert text.encode()[anchor["start"] : anchor["end"]].decode() == required
