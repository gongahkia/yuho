import pytest
from yuho.analysis import analyze
from yuho.ast import Conditional, Effect
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.rule_draft import test_group as group_test
from yuho.source import ingest_source

_BEARER = "A café licensee who omits a renewal entry"
_FIRST = "for a first offence"
_REPEAT = "for a second or subsequent offence"
_BASE = "a fine not exceeding $400 or imprisonment for two months or both"
_LATER = "a fine not exceeding $900"
_CONTINUATION = "if the failure continues"
_DAILY = "a further fine of $20 for each day until the licence entry is restored"


def _text(*, first=_FIRST, join="; and\r\n\t", markers=True):
    a, b = ("(a) ", "(b) ") if markers else ("", "")
    lead = "—\r\n\t" if markers else " "
    first_words = f"{first}, to " if first else "to "
    return (
        f"{_BEARER} shall be liable on conviction{lead}{a}{first_words}{_BASE}"
        f"{join}{b}{_REPEAT}, to {_LATER} and, {_CONTINUATION}, to {_DAILY}."
    )


@pytest.mark.parametrize("markers", [True, False])
def test_first_repeat_and_daily_effects_keep_separate_written_conditions(markers):
    raw = _text(markers=markers).encode()
    reading = analyze(raw)
    artifact = reading.validated.artifact
    assert artifact.status == "interpreted"
    assert reading.source_map == analyze(raw).source_map
    nodes = {node.id: node for node in artifact.nodes}
    source = artifact.sources[0]
    first, repeat, daily = (nodes[key] for key in artifact.roots)
    assert all(isinstance(node, Conditional) for node in (first, repeat, daily))
    assert [source.recover_text(a) for a in first.condition.anchors] == [
        _BEARER,
        "on conviction",
        _FIRST,
    ]
    assert [source.recover_text(a) for a in repeat.condition.anchors][-1] == _REPEAT
    assert [source.recover_text(a) for a in daily.condition.anchors][-2:] == [
        _REPEAT,
        _CONTINUATION,
    ]
    assert source.recover_text(first.then.anchors[-1]) == _BASE
    assert source.recover_text(repeat.then.anchors[-1]) == _LATER
    assert source.recover_text(daily.then.anchors[-1]) == _DAILY


def test_first_and_subsequent_convictions_can_be_written_in_their_own_limbs():
    text = (
        f"{_BEARER} shall be punished— (i) on a first conviction, with {_BASE}; "
        f"and (ii) on any subsequent conviction, with {_LATER}."
    )
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    source = artifact.sources[0]
    for key, expected in zip(
        artifact.roots,
        ("on a first conviction", "on any subsequent conviction"),
        strict=True,
    ):
        rule = nodes[key]
        assert isinstance(rule, Conditional)
        effect = nodes[rule.then.to]
        assert isinstance(effect, Effect) and effect.mode == "require"
        assert [source.recover_text(a) for a in rule.condition.anchors] == [
            _BEARER,
            expected,
        ]


def _replay(*, change=None, unqualified=False):
    text = _text(first="" if unqualified else _FIRST)
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()

    def rule(local, sanction):
        guard = (
            group_test(
                draft, "all", [leaf(draft, part) for part in ("on conviction", *local)]
            )
            if local
            else leaf(draft, "on conviction")
        )
        effect = draft.node(
            "effect", sanction, value="state", excerpts=("shall be liable", sanction)
        )
        return guarded(draft, guard, effect, (sanction,), excerpts=(text,))

    first = rule(() if unqualified else (_FIRST,), _BASE)
    later = rule((_REPEAT,), _BASE if change == "sanction" else _LATER)
    daily = rule(
        (_FIRST if change == "tier" else _REPEAT, _CONTINUATION),
        _DAILY.split(" until ")[0] if change == "endpoint" else _DAILY,
    )
    return ground_proposal(selection, draft.proposal(selection, first, later, daily))


def test_replay_recovers_the_shared_bearer_only_after_both_tiers_are_established():
    artifact = _replay().artifact
    source = artifact.sources[0]
    for node in artifact.nodes:
        if isinstance(node, Conditional):
            assert source.recover_text(node.condition.anchors[0]) == _BEARER


@pytest.mark.parametrize("change", ["tier", "sanction", "endpoint"])
def test_replay_rejects_wrong_history_sanction_or_daily_period(change):
    with pytest.raises(
        CompilerError, match="belongs under ‘for a second or subsequent offence’"
    ):
        _replay(change=change)


def test_unqualified_base_and_repeat_penalty_do_not_establish_accumulation():
    raw = _text(first="").encode()
    reading = analyze(raw)
    assert reading.validated.artifact.status == "ambiguous"
    assert "offence-history penalties relate" in reading.diagram
    with pytest.raises(
        CompilerError, match="relationship between the penalties is unresolved"
    ):
        _replay(unqualified=True)


def test_punctuation_keeps_inline_tiers_and_the_local_sanction_connector():
    first = "a fine of not less than $150 and not exceeding $400"
    text = (
        f"{_BEARER} shall be liable on conviction, {_FIRST}, to {first} or, "
        f"{_REPEAT}, to {_LATER}."
    )
    raw = text.encode()
    reading = analyze(raw)
    assert reading.validated.artifact.status == "interpreted"
    draft = Draft()
    selection = prepare_selection(ingest_source("selection", raw))
    roots = []
    for history, penalty in ((_FIRST, first), (_REPEAT, _LATER)):
        condition = group_test(
            draft, "all", [leaf(draft, "on conviction"), leaf(draft, history)]
        )
        quoted = ("shall be liable", f"to {penalty}")
        effect = draft.node("effect", penalty, value="state", excerpts=quoted)
        roots.append(guarded(draft, condition, effect, quoted, excerpts=(text,)))
    result = ground_proposal(selection, draft.proposal(selection, *roots))
    assert result.artifact.status == "interpreted"
