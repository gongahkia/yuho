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
