import pytest
from yuho.analysis import analyze, render_analysis
from yuho.ast import All, Conditional, Effect
from yuho.diagnostics import CompilerError
from yuho.extract import Evidence, ground_proposal, prepare_selection
from yuho.graph import project_for_rendering
from yuho.rule_draft import Draft
from yuho.rules import RulesExtractor
from yuho.source import ingest_source

_EVENT = "If a café licence notice is displayed contrary to section 7"
_PRINT = "in the case of a notice in print"
_SCREEN = "in the case of a notice on a screen"
_OWNER = "each proprietor of the press"
_EDITOR = "the editor who approved the display"
_VERDICT = "shall be guilty of an offence"
_FINE = "a fine not exceeding $900"


def _source(newline=" "):
    return (
        f"{_EVENT} —{newline}(a) {_PRINT} — {_OWNER}; or{newline}"
        f"(b) {_SCREEN} — {_EDITOR},{newline}{_VERDICT} "
        f"and shall be liable on conviction to {_FINE}."
    ).encode()


@pytest.mark.parametrize("newline", (" ", "\r\n"))
def test_shared_condition_and_conviction_are_distinct_and_clickable(newline):
    raw = _source(newline)
    reading = analyze(raw)
    artifact = reading.validated.artifact
    assert artifact.status == "interpreted"
    assert reading.diagram.count(_EVENT) == 1
    assert reading.diagram.count("on conviction for this offence") == 2
    edges = reading.source_map["edges"]
    convictions = [edge for edge in edges if edge["kind"] == "sentencing_context"]
    assert len(convictions) == 2
    for edge in convictions:
        assert len(edge["anchors"]) == 1
        span = edge["anchors"][0]
        assert raw[span["start"] : span["end"]] == b"on conviction"
    nodes = {node.id: node for node in artifact.nodes}
    source = artifact.sources[0]
    branches = []
    for root in artifact.roots:
        rule = nodes[root]
        assert isinstance(rule, Conditional)
        assert isinstance(nodes[rule.condition.to], All)
        effect = nodes[rule.then.to]
        assert isinstance(effect, Effect)
        branches.append(
            (
                tuple(source.recover_text(anchor) for anchor in rule.condition.anchors),
                source.recover_text(effect.anchors[-1]),
            )
        )
    assert branches == [
        ((_EVENT, _PRINT, _OWNER), _VERDICT),
        ((_EVENT, _SCREEN, _EDITOR), _VERDICT),
        ((_PRINT, _OWNER, "on conviction"), _FINE),
        ((_SCREEN, _EDITOR, "on conviction"), _FINE),
    ]


@pytest.mark.parametrize(
    "original, changed",
    [
        (_PRINT, _SCREEN),
        (_OWNER, _EDITOR),
        ("on conviction", _EVENT),
    ],
)
def test_replay_rejects_swapping_cases_actors_or_the_conviction_trigger(
    original, changed
):
    selection = prepare_selection(ingest_source("selection", _source()))
    intact = RulesExtractor().propose(selection)
    match = next(
        node
        for node in intact.nodes
        if node.kind == "atom" and node.evidence[0].excerpt == original
    )
    changed_evidence = (Evidence(segment="s0", excerpt=changed),)
    nodes = tuple(
        node.model_copy(update={"evidence": changed_evidence})
        if node.id == match.id
        else node
        for node in intact.nodes
    )
    altered = intact.model_copy(update={"nodes": nodes})
    with pytest.raises(CompilerError, match="each actor’s local qualification"):
        ground_proposal(selection, altered)


def test_unknown_actor_exception_is_withheld():
    raw = _source().replace(_EDITOR.encode(), (_EDITOR + " unless reinstated").encode())
    result = analyze(raw)
    assert result.validated.artifact.status == "ambiguous"
    assert (
        "connection between the shared offence condition and the listed actors"
        in result.diagram
    )


@pytest.mark.parametrize(
    "opening",
    (
        "It is an offence for any of the following persons to close the gate:",
        "Each of the following persons commits an offence by closing the gate:",
    ),
)
def test_shared_conduct_and_separately_scoped_actor_qualifications(opening):
    result = analyze(
        (
            f"{opening} (a) a conservator whose shift has started and whose lantern is lit; or "
            "(b) the trainer, after the final whistle. "
            "Upon conviction for that offence the offender shall be liable to a fine not exceeding $20."
        ).encode()
    )
    assert result.validated.artifact.status == "interpreted"
    assert "whose shift has started and whose lantern is lit" in result.diagram
    assert "after the final whistle" in result.diagram
    assert result.diagram.count("on conviction for this offence") == 2
    assert result.diagram.count("the gate") == 1


def test_actor_paths_survive_a_withheld_shared_penalty():
    result = analyze(_source().replace(_FINE.encode(), b"the penalty set by the Board"))
    assert result.validated.artifact.status == "partial"
    assert result.diagram.count(_VERDICT) == 2
    assert "The shared penalty is unresolved." in result.diagram
    assert "shared penalty unresolved" in result.diagram


def test_offence_before_actor_list_and_conviction_in_next_sentence():
    raw = (
        "The following persons commit an offence when a register is altered:\r\n"
        "(i) the clerk who signed the entry;\r\n"
        "(ii) a supervisor who countersigned the entry.\r\n"
        "A person convicted of that offence is liable to a fine of up to $500."
    ).encode()
    result = analyze(raw)
    assert result.validated.artifact.status == "interpreted"
    assert result.diagram.count("when a register is altered") == 1
    assert "who signed the entry" in result.diagram
    assert "who countersigned the entry" in result.diagram
    assert result.diagram.count("a fine of up to $500") == 2
    for edge in result.source_map["edges"]:
        if edge["kind"] == "sentencing_context":
            (span,) = edge["anchors"]
            assert raw[span["start"] : span["end"]] == b"convicted of that offence"


def test_conjunctive_roster_without_distributive_force_is_withheld():
    raw = b"If a register is altered: (a) the clerk; and (b) the supervisor commit an offence."
    result = analyze(raw)
    assert result.validated.artifact.status == "ambiguous"
    assert (
        "connection between the shared offence condition and the listed actors"
        in result.diagram
    )


_INLINE_EVENT = "If a café door is sealed"
_INLINE_LOCAL = "who refused entry"
_INLINE = (
    f"{_INLINE_EVENT},\r\nthe owner and any employee of the bakery {_INLINE_LOCAL} "
    "shall each be guilty of an offence and shall each be liable on conviction "
    "to a fine not exceeding $200"
)


def test_inline_distributive_force_and_qualification_have_owned_clicks():
    raw = _INLINE.encode()
    reading = analyze(raw)
    artifact = reading.validated.artifact
    assert artifact.status == "interpreted"
    assert reading.diagram.count(_INLINE_EVENT) == 1
    assert reading.diagram.count("on conviction for this offence") == 2
    cases = [
        edge for edge in reading.source_map["edges"] if edge["kind"] == "shared_case"
    ]
    assert len(cases) == 2
    recovered = [
        [raw[span["start"] : span["end"]].decode() for span in edge["anchors"]]
        for edge in cases
    ]
    assert all("and" in evidence for evidence in recovered)
    assert "the owner" in recovered[0] and _INLINE_LOCAL not in recovered[0]
    assert (
        "any employee of the bakery" in recovered[1] and _INLINE_LOCAL in recovered[1]
    )


def test_distinct_relative_qualifiers_with_an_explicit_boundary():
    result = analyze(
        b"If the log is missing, a keeper who signed the ledger, and "
        b"a clerk whose report was filed shall each be guilty of an offence."
    )
    assert result.validated.artifact.status == "interpreted"
    assert "who signed the ledger" in result.diagram
    assert "whose report was filed" in result.diagram


def test_singular_first_class_and_distributive_verb_resolve_attachment():
    result = analyze(
        b"A tracker whose licence is valid and an examiner each commit an offence "
        b"if they destroy the entry."
    )
    assert result.validated.artifact.status == "interpreted"
    assert result.diagram.count("if they destroy the entry") == 1
    assert "whose licence is valid" in result.diagram


def test_joint_necessary_condition_is_not_rewritten_as_a_sufficient_one():
    result = analyze(
        b"A tracker and an examiner commit an offence only if they jointly remove the seal."
    )
    assert result.validated.artifact.status == "ambiguous"
    assert "joint conduct a necessary condition" in result.diagram
    assert len(result.validated.artifact.roots) == 1


def test_postposed_condition_and_inline_alternatives_keep_disjunctive_scope():
    result = analyze(
        b"Either an owner or a tenant commits an offence when a record is removed."
    )
    assert result.validated.artifact.status == "interpreted"
    assert result.diagram.count("when a record is removed") == 1
    assert result.diagram.count("commits an offence") == 2


def test_explicit_either_or_brackets_both_actor_relatives():
    result = analyze(
        b"Either a tracker who checks a seal or an examiner whose permit bears a mark "
        b"commits an offence by destroying the form."
    )
    assert result.validated.artifact.status == "interpreted"
    assert result.diagram.count("by destroying the form") == 1
    assert "who checks a seal" in result.diagram
    assert "whose permit bears a mark" in result.diagram


@pytest.mark.parametrize(
    ("words", "diagnostic"),
    (
        (
            "the keeper and the contractor shall jointly be guilty",
            "expressly ties these actors to joint liability",
        ),
        (
            "the keeper and the contractor who signed the ledger shall each be guilty",
            "does not establish which actor class the qualification governs",
        ),
        (
            "the keeper and an inspector, who signed the ledger, shall each be guilty",
            "does not establish which actor class the qualification governs",
        ),
        (
            "the keeper who notified a supervisor and an inspector shall each be guilty",
            "does not establish which actor class the qualification governs",
        ),
        (
            "the keeper and the contractor shall be guilty",
            "does not establish whether the actor classes are liable independently",
        ),
    ),
)
def test_inline_source_does_not_invent_independent_paths(words, diagnostic):
    result = analyze(f"If the door is sealed, {words} of an offence.".encode())
    assert result.validated.artifact.status == "ambiguous"
    assert diagnostic in result.diagram
    assert len(result.validated.artifact.roots) == 1


def test_inline_replay_rejects_dropping_officer_qualification_from_its_own_path():
    source = ingest_source("selection", _INLINE.encode())
    selection = prepare_selection(source)
    intact = RulesExtractor().propose(selection)
    atom = next(
        node
        for node in intact.nodes
        if node.kind == "atom" and node.evidence[0].excerpt == _INLINE_LOCAL
    )
    widened = atom.model_copy(
        update={
            "evidence": (Evidence(segment="s0", excerpt="any employee of the bakery"),)
        }
    )
    nodes = tuple(widened if node.id == atom.id else node for node in intact.nodes)
    with pytest.raises(CompilerError, match="each actor’s local qualification"):
        ground_proposal(selection, intact.model_copy(update={"nodes": nodes}))


def _clicks(raw, reading, kind):
    labels = {
        edge.id: edge.label for edge in project_for_rendering(reading.validated).edges
    }
    return [
        (
            labels[edge["id"]],
            [raw[a["start"] : a["end"]].decode() for a in edge["anchors"]],
        )
        for edge in reading.source_map["edges"]
        if edge["kind"] == kind
    ]


@pytest.mark.parametrize("separator", (" ", "\r\n", "\u00a0"))
def test_ambiguous_scope_quotes_the_pair_without_choosing_an_owner(separator):
    earlier = "Any manager or steward of a café"
    last = "or any other worker"
    relative = "who breaks a seal issued under subsection (4)"
    raw = separator.join(("(7)", earlier, last, relative, _VERDICT + ".")).encode()
    reading = analyze(raw)
    assert reading.validated.artifact.status == "ambiguous"
    assert "cover both earlier roles" in reading.diagram
    assert "extend beyond the last role" in reading.diagram
    assert not _clicks(raw, reading, "then")
    assert _clicks(raw, reading, "withheld_quote") == [
        ("first two alternatives", ["Any manager or steward"]),
        ("description after the pair", ["of a café"]),
        ("last alternative", [last]),
        ("qualification in question", [relative]),
        ("offence wording", [_VERDICT]),
    ]
    for node in reading.source_map["nodes"]:
        if node["kind"] == "withheld_quote":
            (span,) = node["anchors"]
            assert raw[span["start"] : span["end"]].decode() == node["label"]


def test_a_new_determiner_does_not_prove_the_final_restriction_is_local():
    raw = (
        b"A keeper or a registrar or any other officer who holds a key "
        b"commits an offence by removing the record."
    )
    reading = analyze(raw)
    assert reading.validated.artifact.status == "ambiguous"
    assert "who holds a key" in reading.diagram
    assert "by removing the record" in reading.diagram
    assert not _clicks(raw, reading, "then")


def test_joint_warning_shows_both_actors_and_the_necessary_cue():
    raw = b"A guard and a clerk commit an offence only if they jointly open the vault."
    reading = analyze(raw)
    assert _clicks(raw, reading, "withheld_quote") == [
        ("subject wording", ["A guard and a clerk"]),
        ("offence wording", ["commit an offence"]),
        ("condition or conduct", ["only if they jointly open the vault"]),
    ]


def test_shared_determiner_keeps_the_whole_subject_and_excuse():
    subject = "Any senior or junior inspector"
    conduct = "who, without reasonable excuse, breaches section 8"
    raw = f"{subject} {conduct} commits an offence.".encode()
    reading = analyze(raw)
    assert reading.validated.artifact.status == "interpreted"
    assert _clicks(raw, reading, "member") == [
        ("member", [subject]),
        ("member", [conduct]),
    ]
    assert len(_clicks(raw, reading, "then")) == 1


_PARALLEL = (
    "A café manager who conceals a notice, or a clerk who destroys a receipt "
    "or conceals it shall be guilty of an offence "
    "and shall be liable on conviction to a fine not exceeding $300."
)


def test_parallel_conduct_uses_the_actor_join_and_own_conviction():
    raw = _PARALLEL.encode()
    reading = analyze(raw)
    assert reading.validated.artifact.status == "interpreted"
    links = [
        quotes
        for label, quotes in _clicks(raw, reading, "then")
        if "alternative route" in label
    ]
    assert links == [[_VERDICT, "or"], [_VERDICT, "or"]]
    assert len(_clicks(raw, reading, "sentencing_context")) == 2
    for edge in reading.source_map["edges"]:
        if (
            edge["kind"] == "then"
            and len(edge["anchors"]) == 2
            and raw[edge["anchors"][-1]["start"] : edge["anchors"][-1]["end"]] == b"or"
        ):
            assert edge["anchors"][-1]["start"] == raw.index(b"or a clerk")


@pytest.mark.parametrize(
    "original,altered",
    [
        ("who conceals a notice", "who destroys a receipt"),
        ("who destroys a receipt", "who conceals a notice"),
        ("on conviction", "who destroys a receipt"),
    ],
)
def test_parallel_replay_checks_each_relative_and_the_conviction(original, altered):
    raw = _PARALLEL.replace(" or conceals it", "").encode()
    selection = prepare_selection(ingest_source("selection", raw))
    proposal = RulesExtractor().propose(selection)
    ground_proposal(selection, proposal)
    target = next(
        n
        for n in proposal.nodes
        if n.kind == "atom" and n.evidence[0].excerpt == original
    )
    changed = target.model_copy(
        update={"evidence": (Evidence(segment="s0", excerpt=altered),)}
    )
    nodes = tuple(changed if n.id == target.id else n for n in proposal.nodes)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, proposal.model_copy(update={"nodes": nodes}))


@pytest.mark.parametrize(
    ("subject", "drop", "diagnostic"),
    [
        (
            "Any senior or junior inspector who, without reasonable excuse, breaches section 8",
            ", without reasonable excuse,",
            "complete qualifying conduct",
        ),
        (
            "Any manager or steward of a café or any other worker who breaks a seal",
            "or any other worker",
            "last alternative",
        ),
        (
            "Any manager or steward of a café or any other worker who breaks a seal",
            "of a café",
            "description after the pair",
        ),
    ],
)
def test_whole_offence_replay_cannot_skip_a_material_phrase(subject, drop, diagnostic):
    text = f"{subject} {_VERDICT}."
    selection = prepare_selection(ingest_source("selection", text.encode()))

    def replay(excerpts):
        draft = Draft()
        root = draft.node("effect", text, value="state", excerpts=excerpts)
        return ground_proposal(selection, draft.proposal(selection, root))

    assert replay((text,)).artifact.status == "interpreted"
    with pytest.raises(CompilerError, match=diagnostic):
        replay(tuple(part.strip() for part in text.split(drop)))


@pytest.mark.parametrize("punctuation", ["", "."])
def test_one_qualified_guard_keeps_the_unresolved_reach_of_a_relative(punctuation):
    lead = "Any manager or steward of a café"
    last = "or any other worker"
    conduct = "who removes a record"
    subject = f"{lead} {last} {conduct}"
    outcome = _VERDICT + punctuation
    sentence = f"{subject} {_VERDICT}."
    raw = f"(8)\r\n{sentence}".encode()
    selection = prepare_selection(ingest_source("selection", raw))

    def replay(guard, link, result=outcome, mode="state"):
        draft = Draft()
        test = draft.node("atom", subject, excerpts=guard)
        effect = draft.node("effect", result, value=mode)
        root = draft.node("conditional", sentence)
        draft.link(root, "when", test, *link)
        draft.link(root, "then", effect, result)
        return ground_proposal(selection, draft.proposal(selection, root))

    intact = (subject,)
    view = render_analysis(replay(intact, intact))
    assert view.validated.artifact.status == "ambiguous"
    assert _clicks(raw, view, "withheld_quote") == _clicks(
        raw, analyze(raw), "withheld_quote"
    )
    assert "extend beyond the last role" in view.diagram
    assert "applies to the last role" in view.diagram
    assert not _clicks(raw, view, "then")
    for guard, link in (((lead, conduct), intact), (intact, (lead, conduct))):
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*last alternative"):
            replay(guard, link)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        replay(intact, intact, "guilty of an offence")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        replay(intact, intact, mode="permit")
