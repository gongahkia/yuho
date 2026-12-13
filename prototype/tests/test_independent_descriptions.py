from hashlib import sha256

import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source
from yuho.written_provisions import written_provisions

_PROOF = "The date of arrival must be proved by direct evidence."
_FILING = "The custodian must retain the manifest."
_OFFENCE = "A pilot who hides a log commits an offence."
_PENALTY = "On conviction of that offence, the pilot is liable to a fine of $80."


def _words(raw, item):
    return [raw[a["start"] : a["end"]].decode() for a in item["anchors"]]


@pytest.mark.parametrize("gap", [0, 1, 2])
@pytest.mark.parametrize("sep", [" ", "\r\n", "\u00a0"])
@pytest.mark.parametrize(
    "fact", ["An alcove contains a café.", "The harbour is quiet."]
)
def test_an_uninterpreted_fact_has_its_own_click_and_no_borrowed_legal_force(
    gap, sep, fact
):
    parts = [_PROOF, _FILING]
    parts.insert(gap, fact)
    raw = sep.join(parts).encode()
    view = analyze(raw).source_map
    assert view["status"] == "partial"
    assert view["sources"][0]["sha256"] == sha256(raw).hexdigest()
    nodes = {n["id"]: n for n in view["nodes"]}
    (issue,) = (n for n in nodes.values() if n["kind"] == "issue")
    assert _words(raw, issue) == [fact]
    assert fact in issue["label"]
    assert issue["id"] in view["roots"]
    assert len(view["roots"]) == 3
    edges = {
        (nodes[e["source"]]["label"], e["kind"]): _words(raw, e) for e in view["edges"]
    }
    assert edges == {
        ("REQUIRE: must be proved", "subject"): ["The date of arrival"],
        ("REQUIRE: must be proved", "method"): ["by direct evidence."],
        ("REQUIRE: The custodian must", "action"): ["retain the manifest."],
    }


@pytest.mark.parametrize("numbered", [True, False])
@pytest.mark.parametrize("extra", ["A bell has a clapper.", _FILING])
@pytest.mark.parametrize("before", [True, False])
def test_extra_sentence_does_not_move_or_hide_a_conviction(numbered, extra, before):
    clauses = [_OFFENCE, _PENALTY]
    clauses.insert(0 if before else 2, extra)
    if numbered:
        clauses = [f"({i}) {c}" for i, c in enumerate(clauses, 1)]
    raw = "\r\n".join(clauses).encode()
    view = analyze(raw).source_map
    names = {n["id"]: n["label"] for n in view["nodes"]}
    (link,) = (e for e in view["edges"] if e["kind"] == "on_conviction")
    assert names[link["source"]].endswith("STATE: commits an offence.")
    assert names[link["target"]].endswith("STATE: the pilot is liable")
    assert _words(raw, link) == ["On conviction of that offence"]
    assert len(view["roots"]) == 2


def test_separate_occurrences_are_not_located_by_the_first_matching_spelling():
    fact = "The façade is white."
    raw = f"{fact} {_PROOF} {fact}".encode()
    view = analyze(raw).source_map
    issues = [n for n in view["nodes"] if n["kind"] == "issue"]
    assert len(issues) == 2
    assert [n["anchors"][0]["start"] for n in issues] == [
        0,
        len(raw) - len(fact.encode()),
    ]
    assert all(_words(raw, n) == [fact] for n in issues)


@pytest.mark.parametrize(
    "qualifier",
    [
        "The duty is suspended.",
        "A decision removes the obligation.",
        "An order cancels the requirement.",
        "The foregoing provision is inapplicable.",
        "The previous rule is void.",
        "A waiver covers the custodian.",
        "A qualifying condition is necessary.",
        "The custodian is exempt.",
        "An application is a defence.",
        "A tribunal rescinds a decision.",
        "The permit is revoked.",
        "An authority cancels a licence.",
        "The applicant is immune.",
        "The ban is lifted.",
        "The applicant is ineligible.",
        "The inspector is disqualified.",
        "A complaint constitutes a bar.",
        "The judge reverses a decision.",
        "The restriction is unlawful.",
        "A notice means a letter.",
        "The ceiling is reduced by half.",
        "That date is final.",
        "The harbour is.",
        "The harbour is quiet",
        "The landing is safe unless the bay is closed.",
        "The authority says that the duty has ended.",
        "A reminder that the ship is ready.",
    ],
)
def test_possible_limits_are_not_discarded_as_facts(qualifier):
    source = ingest_source("selection", f"{_FILING} {qualifier}".encode())
    assert not written_provisions(source)


@pytest.mark.parametrize(
    ("limit", "relation", "scope"),
    [
        ("The section applies only to adults.", "limited_to", "only to adults."),
        ("This duty does not apply to a pilot.", "excluded_cases", "to a pilot."),
    ],
)
def test_a_recognised_limit_keeps_its_own_scope(limit, relation, scope):
    raw = f"{_FILING} {limit}".encode()
    view = analyze(raw).source_map
    assert any(
        e["kind"] == relation and _words(raw, e) == [scope] for e in view["edges"]
    )


def test_never_attach_conviction_through_a_gap_or_to_another_actor():
    for words in (
        f"{_OFFENCE} A light is green. {_PENALTY}",
        f"{_FILING} {_OFFENCE} {_PENALTY.replace('pilot', 'owner')}",
        f"(1) {_OFFENCE}\n(2) {_PENALTY} The fine is doubled.",
    ):
        source = ingest_source("selection", words.encode())
        assert not written_provisions(source)
        assert not any(
            e["kind"] == "on_conviction"
            for e in analyze(words.encode()).source_map["edges"]
        )


def test_descriptive_subsection_used_by_another_is_not_isolated():
    words = "(1) The display is green. (2) The registrar must comply with subsection (1), except that no photograph is necessary."
    assert not written_provisions(ingest_source("selection", words.encode()))


@pytest.mark.parametrize("include_fact", [True, False])
def test_compact_replay_cannot_use_context_to_change_an_adjacent_rule(include_fact):
    fact = "A ship carries a brass lantern."
    selection = prepare_selection(
        ingest_source("selection", f"{fact} {_PROOF}".encode())
    )

    def replay(voice, proof):
        d = Draft()
        roots = [d.node("effect", fact, value=voice)] if include_fact else []
        roots.append(d.node("effect", proof, value="require"))
        return ground_proposal(selection, d.proposal(selection, *roots))

    replay("state", _PROOF)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*by direct evidence"):
        replay("state", _PROOF.split(" by")[0])
    if include_fact:
        for force in ["permit", "require", "prohibit"]:
            with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*descript"):
                replay(force, _PROOF)


@pytest.mark.parametrize(
    ("claim", "mode", "scope"),
    [
        (_PROOF, "permit", "must be proved"),
        (_PROOF.split(" by")[0], "require", "by direct evidence"),
    ],
)
def test_withheld_fact_does_not_license_wrong_force_or_missing_means(
    claim, mode, scope
):
    fact = "A steamer has a blue funnel."
    raw = f"{fact} {_PROOF}".encode()
    selection = prepare_selection(ingest_source("selection", raw))

    def replay(words, force, warning):
        d = Draft()
        item = d.node("issue", warning, value="unsupported", reason="Unresolved.")
        rule = d.node("effect", words, value=force)
        return ground_proposal(selection, d.proposal(selection, item, rule))

    replay(_PROOF, "require", fact)
    with pytest.raises(CompilerError, match=f"EVIDENCE_SCOPE.*{scope}"):
        replay(claim, mode, fact)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        replay(_PROOF, "require", "a blue funnel")
