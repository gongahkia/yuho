import pytest
from yuho.analysis import analyze
from yuho.ast import Conditional, Effect, Issue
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


def _replay(*, change=None, unqualified=False, note=None):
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
        return guarded(
            draft,
            guard,
            effect,
            (sanction,),
            excerpts=(sanction if unqualified else text,),
        )

    first = rule(() if unqualified else (_FIRST,), _BASE)
    later = rule(
        () if change == "widened" else (_REPEAT,),
        _BASE if change == "sanction" else _LATER,
    )
    daily = rule(
        (_FIRST if change == "tier" else _REPEAT, _CONTINUATION),
        _DAILY.split(" until ")[0] if change == "endpoint" else _DAILY,
    )
    roots = [first, later, daily]
    if note:
        roots.append(
            draft.node(
                "issue", note, value="ambiguous", reason="Review these two penalties."
            )
        )
    return ground_proposal(selection, draft.proposal(selection, *roots))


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


def test_unqualified_base_and_repeat_penalty_keep_only_the_interaction_unresolved():
    raw = _text(first="").encode()
    reading = analyze(raw)
    artifact = reading.validated.artifact
    assert artifact.status == "partial"
    assert (
        "How the general and repeat penalties combine is unresolved." in reading.diagram
    )
    source = artifact.sources[0]
    issue = next(node for node in artifact.nodes if isinstance(node, Issue))
    (anchor,) = issue.anchors
    assert source.recover_text(anchor) == "and"
    assert anchor.start == raw.index(b"; and\r\n") + 2
    assert reading.diagram.count("relationship unresolved") == 3
    assert reading.diagram.count("for a second or subsequent offence") == 2
    with pytest.raises(
        CompilerError, match="general and repeat penalties combine is unresolved"
    ):
        _replay(unqualified=True)


def test_replay_canonicalizes_the_disjoint_interaction_note():
    artifact = _replay(unqualified=True, note=";").artifact
    assert artifact.status == "partial"
    source = artifact.sources[0]
    issue = next(node for node in artifact.nodes if isinstance(node, Issue))
    assert source.recover_text(issue.anchors[0]) == "and"
    assert issue.reason == "How the general and repeat penalties combine is unresolved."


def test_interaction_issue_does_not_excuse_widening_the_repeat_trigger():
    with pytest.raises(
        CompilerError, match="belongs under ‘for a second or subsequent offence’"
    ):
        _replay(unqualified=True, note=";", change="widened")


def test_withholding_a_sanction_does_not_count_as_the_interaction_note():
    with pytest.raises(CompilerError, match="UNRESOLVED_OVERLAP"):
        _replay(unqualified=True, note=_LATER)


def test_numbered_interaction_can_be_anchored_to_a_bare_delimiter():
    raw = (
        f"{_BEARER} shall be liable on conviction—\r\n(a) to {_BASE};\r\n(b) "
        f"in the case of a second or subsequent conviction, to {_LATER}."
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "partial"
    issue = next(node for node in artifact.nodes if isinstance(node, Issue))
    (anchor,) = issue.anchors
    assert raw[anchor.start : anchor.end] == b";"
    assert result.diagram.count("relationship unresolved") == 2


def test_written_additional_fine_is_not_displayed_as_an_unresolved_interaction():
    raw = (
        f"{_BEARER} shall be liable on conviction to {_BASE} and, {_REPEAT}, "
        "to an additional fine of $250."
    ).encode()
    result = analyze(raw)
    assert result.validated.artifact.status == "interpreted"
    assert "an additional fine of $250" in result.diagram
    assert not any(isinstance(node, Issue) for node in result.validated.artifact.nodes)


@pytest.mark.parametrize("widened", [False, True])
def test_interaction_replay_inherits_written_force_and_evidence_from_its_guard_members(
    widened,
):
    text = f"{_BEARER} shall be liable on conviction to {_BASE} and, {_REPEAT}, to {_LATER}."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    general = draft.node("effect", _BASE, value="state")
    base = guarded(
        draft, leaf(draft, "on conviction"), general, (_BASE,), excerpts=(_BASE,)
    )
    if widened:
        history = leaf(draft, "on conviction")
    else:
        group = draft.node("all", _REPEAT)
        for condition in ("on conviction", _REPEAT):
            child = draft.node("atom", condition)
            draft.link(group, "member", child, condition)
        history = (group, (_REPEAT,))
    effect = draft.node("effect", _LATER, value="state")
    later = guarded(draft, history, effect, (_LATER,), excerpts=(_LATER,))
    note = draft.node("issue", "and,", value="ambiguous", reason="Combination unclear.")
    proposal = draft.proposal(selection, base, later, note)
    if widened:
        with pytest.raises(
            CompilerError, match="belongs under ‘for a second or subsequent offence’"
        ):
            ground_proposal(selection, proposal)
        return
    artifact = ground_proposal(selection, proposal).artifact
    assert artifact.status == "partial"
    nodes = {node.id: node for node in artifact.nodes}
    source = artifact.sources[0]
    later_rule = nodes[later]
    assert isinstance(later_rule, Conditional)
    assert [source.recover_text(a) for a in later_rule.condition.anchors] == [
        _BEARER,
        "on conviction",
        _REPEAT,
    ]
    assert (
        source.recover_text(nodes[effect].anchors[0])
        == "shall be liable on conviction to"
    )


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
