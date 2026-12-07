import pytest
from yuho.analysis import analyze
from yuho.ast import Conditional, Effect, SanctionGroup
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.rule_draft import test_group as group_test
from yuho.source import ingest_source

_BEARER = "A keeper who files a false café return"
_OFFENCE = _BEARER + " commits an offence"
_BASE = (
    "is liable on conviction to fine not exceeding $500 or to imprisonment "
    "for up to 3 months or to both"
)
_CASE = "in the case of a continuing offence"
_DAILY = (
    "a further fine not exceeding $500 for every day or part thereof "
    "during which the offence continues"
)


@pytest.mark.parametrize("start", ("", " after conviction"))
def test_base_options_and_daily_fine_own_different_conditions(start):
    text = f"{_OFFENCE} and {_BASE} and, {_CASE}, to {_DAILY}{start}."
    reading = analyze(text.encode())
    artifact = reading.validated.artifact
    nodes = {node.id: node for node in artifact.nodes}
    offence, base, further = (nodes[key] for key in artifact.roots)
    source = artifact.sources[0]

    assert artifact.status == "interpreted"
    assert isinstance(offence, Effect) and offence.mode == "state"
    assert isinstance(base, Conditional) and isinstance(further, Conditional)
    assert [source.recover_text(span) for span in base.condition.anchors] == [
        _BEARER,
        "on conviction",
    ]
    assert [source.recover_text(span) for span in further.condition.anchors] == [
        _BEARER,
        "on conviction",
        _CASE,
    ]
    group = nodes[base.then.to]
    additional = nodes[further.then.to]
    assert isinstance(group, SanctionGroup) and group.mode == "one_or_more"
    assert [source.recover_text(link.anchors[0]) for link in group.members] == [
        "fine not exceeding $500",
        "imprisonment for up to 3 months",
    ]
    assert isinstance(additional, Effect) and additional.mode == "state"
    assert source.recover_text(additional.anchors[-1]) == _DAILY + start
    assert group.members[0].anchors[0].start < additional.anchors[-1].start
    assert ("after conviction" in reading.diagram) == bool(start)


def _replay(
    *,
    move=False,
    omit=False,
    clip_start=False,
    clip_choice=False,
    compound=False,
    cite_bearer=False,
    trailing_scope=False,
    omit_connector=False,
):
    additional = f"to {_DAILY} after conviction"
    ending = (
        ", and a pending review does not suspend the daily fine"
        if trailing_scope
        else ""
    )
    text = f"{_OFFENCE} and {_BASE} and, {_CASE}, {additional}{ending}."
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)
    draft = Draft()
    offence = draft.node("effect", _OFFENCE, value="state")

    def sentence(premise, words):
        guard = (
            group_test(draft, "all", [leaf(draft, part) for part in premise])
            if compound and len(premise) > 1
            else (draft.node("atom", premise[0], excerpts=premise), premise)
        )
        evidence = (
            (
                "is liable",
                words.removeprefix(
                    "is liable on conviction to "
                    if omit_connector
                    else "is liable on conviction "
                ),
            )
            if cite_bearer and words.startswith("is liable")
            else (words,)
        )
        effect_evidence = (_BEARER, *evidence) if cite_bearer else evidence
        effect = draft.node("effect", words, value="state", excerpts=effect_evidence)
        return guarded(draft, guard, effect, evidence, excerpts=(text,))

    base = sentence(
        ("on conviction", _CASE) if move else ("on conviction",),
        _BASE.removesuffix(" or to both") if clip_choice else _BASE,
    )
    further = sentence(
        ("on conviction",) if move or omit else ("on conviction", _CASE),
        f"to {_DAILY}" + ("" if clip_start else " after conviction"),
    )
    return ground_proposal(selection, draft.proposal(selection, offence, base, further))


@pytest.mark.parametrize("compound", (False, True))
@pytest.mark.parametrize("cite_bearer", (False, True))
def test_replay_can_recover_shared_bearer_for_both_verified_grounds(
    compound, cite_bearer
):
    artifact = _replay(compound=compound, cite_bearer=cite_bearer).artifact
    source = artifact.sources[0]
    rules = [node for node in artifact.nodes if isinstance(node, Conditional)]
    assert [source.recover_text(rule.condition.anchors[0]) for rule in rules] == [
        _BEARER,
        _BEARER,
    ]


@pytest.mark.parametrize("change", ("move", "omit", "clip_start", "clip_choice"))
def test_replay_rejects_changed_continuation_scope_or_sanction_limits(change):
    with pytest.raises(CompilerError, match="continuing-offence condition"):
        _replay(**{change: True})


def test_local_gate_is_verified_even_when_the_complete_sentence_is_unrecognized():
    with pytest.raises(CompilerError, match="governs only the further daily fine"):
        _replay(omit=True, trailing_scope=True)


def test_replay_can_quote_predicate_and_complete_sanctions_without_connector():
    assert (
        _replay(compound=True, cite_bearer=True, omit_connector=True).artifact.status
        == "interpreted"
    )


def test_preserves_explicit_liability_following_a_continuing_condition():
    text = (
        "An occupier convicted of tampering shall be liable to a fine of $200 and shall, "
        "if the offence continues, be liable to an additional fine of $10 for each day "
        "during which the offence continues."
    )
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    rules = [n for n in artifact.nodes if isinstance(n, Conditional)]
    assert [source.recover_text(a) for a in rules[0].condition.anchors] == [
        "An occupier convicted of tampering"
    ]
    assert [source.recover_text(a) for a in rules[1].condition.anchors] == [
        "An occupier convicted of tampering",
        "if the offence continues",
    ]


_LIST_ACTOR = "An occupier who fails to register a café"
_LIST_FORCE = "shall be liable on conviction"
_LIST_BASE = "a fine of $100"
_LIST_DAILY = "a further fine of $100 for each day"
_ENDPOINT = "until the registration is restored"


@pytest.mark.parametrize("marks", (("a", "b"), ("1", "2"), ("i", "ii")))
@pytest.mark.parametrize("space", ("\r\n\t", "\u00a0"))
def test_numbered_supplement_keeps_the_endpoint_and_its_own_occurrence(marks, space):
    first, second = marks
    text = (
        f"{_LIST_ACTOR} {_LIST_FORCE}—{space}({first}) to {_LIST_BASE} "
        f"or imprisonment for one month; and{space}({second}) "
        f"{_CASE}, to {_LIST_DAILY} {_ENDPOINT}."
    )
    raw = text.encode()
    reading = analyze(raw)
    artifact = reading.validated.artifact
    assert artifact.status == "interpreted"
    assert "LIABILITY: ONE OPTION" in reading.diagram
    assert reading.diagram.count(_ENDPOINT) == 1
    assert reading.source_map == analyze(raw).source_map
    nodes = {node.id: node for node in artifact.nodes}
    base, further = (nodes[key] for key in artifact.roots)
    assert isinstance(base, Conditional) and isinstance(further, Conditional)
    source = artifact.sources[0]
    assert [source.recover_text(a) for a in base.condition.anchors] == [
        _LIST_ACTOR,
        "on conviction",
    ]
    assert source.recover_text(further.condition.anchors[-1]) == _CASE
    assert source.recover_text(further.then.anchors[-1]) == f"{_LIST_DAILY} {_ENDPOINT}"
    base_option = nodes[base.then.to]
    assert isinstance(base_option, SanctionGroup)
    assert source.recover_text(base_option.members[0].anchors[0]) == _LIST_BASE
    assert base_option.members[0].anchors[0].start < further.then.anchors[-1].start


def _replay_list(
    *,
    move_gate=False,
    drop_gate=False,
    clip_endpoint=False,
    join="and",
    period_only=False,
):
    period = (
        "of continued noncompliance following conviction" if period_only else _ENDPOINT
    )
    marker = "" if period_only else f"{_CASE}, "
    fine = f"{_LIST_DAILY} {period}"
    text = (
        f"{_LIST_ACTOR} {_LIST_FORCE} to the following penalties: "
        f"(a) {_LIST_BASE}; {join} (b) {marker}{fine}."
    )
    draft = Draft()
    selection = prepare_selection(ingest_source("selection", text.encode()))

    def rule(words, local):
        evidence = ("shall be liable", words)
        test = leaf(draft, "on conviction")
        if local:
            test = group_test(draft, "all", [test, leaf(draft, _CASE)])
        action = draft.node(
            "effect", words, value="state", excerpts=(_LIST_ACTOR, *evidence)
        )
        return guarded(draft, test, action, evidence, excerpts=(text,))

    return ground_proposal(
        selection,
        draft.proposal(
            selection,
            rule(_LIST_BASE, move_gate),
            rule(
                _LIST_DAILY if clip_endpoint else fine,
                not (drop_gate or move_gate or period_only),
            ),
        ),
    )


def test_numbered_list_allows_faithful_split_quote():
    assert _replay_list().artifact.status == "interpreted"


@pytest.mark.parametrize("change", ("move_gate", "drop_gate", "clip_endpoint"))
def test_numbered_list_rejects_a_scope_change(change):
    with pytest.raises(CompilerError, match="governs the further fine alone"):
        _replay_list(**{change: True})


def test_numbered_disjunction_cannot_be_asserted_as_two_cumulative_penalties():
    with pytest.raises(
        CompilerError, match="do not establish a cumulative further fine"
    ):
        _replay_list(join="or")


@pytest.mark.parametrize(
    "period",
    (
        "of continued noncompliance after conviction",
        "during which the failure to comply continues after conviction",
    ),
)
def test_list_preserves_complete_wording_of_continued_conduct(period):
    text = (
        f"{_LIST_ACTOR} {_LIST_FORCE} to—(a) {_LIST_BASE}; "
        "and (b) in the case of a continuing failure to comply, "
        f"{_LIST_DAILY} {period}."
    )
    result = analyze(text.encode())
    assert result.validated.artifact.status == "interpreted"
    assert result.diagram.count(period) == 1


def test_charging_window_alone_does_not_create_a_second_prerequisite():
    artifact = _replay_list(period_only=True).artifact
    rules = [node for node in artifact.nodes if isinstance(node, Conditional)]
    assert len(rules) == 2 and rules[0].condition.anchors == rules[1].condition.anchors
    with pytest.raises(CompilerError, match="complete daily wording"):
        _replay_list(period_only=True, clip_endpoint=True)
