"""The scope of a conjunction is independent of the force of each conjunct."""

import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.source import ingest_source


def _links(result):
    nodes = {n["id"]: n["label"] for n in result.source_map["nodes"]}
    return [
        (nodes[e["source"]], e["kind"], nodes[e["target"]])
        for e in result.source_map["edges"]
    ]


@pytest.mark.parametrize("guard", ["", "When the register is lost"])
@pytest.mark.parametrize("join", ["and", "or"])
@pytest.mark.parametrize("space", [" ", "\r\n", "\u00a0"])
@pytest.mark.parametrize(
    "first,relation",
    [
        ("The board must", "duty"),
        ("The board may", "permission"),
        ("The board shall not", "prohibition"),
    ],
)
def test_each_bearer_keeps_its_own_force(guard, join, space, first, relation):
    if guard:
        first = first[0].lower() + first[1:]
    left = first + " reject the claim"
    right = "the applicant need not file a copy."
    combined = f"{left} {join}{space}{right}"
    words = (f"{guard}, " if guard else "") + combined
    raw = words.encode()
    view = analyze(raw)
    links = _links(view)
    assert (join.upper(), relation, first) in links
    assert (first, "action", "reject the claim") in links
    assert (join.upper(), "no_duty", "the applicant need not") in links
    assert ("the applicant need not", "action", "file a copy.") in links
    assert ((join.upper(), "when", guard) in links) == bool(guard)
    for item in [*view.source_map["nodes"], *view.source_map["edges"]]:
        (a,) = item["anchors"]
        words = raw[a["start"] : a["end"]].decode()
        if item in view.source_map["nodes"]:
            assert words.casefold() == item["label"].casefold()
        else:
            node = next(
                n for n in view.source_map["nodes"] if n["id"] == item["target"]
            )
            assert words == node["label"]


@pytest.mark.parametrize("edit", ["force", "effect", "edge"])
@pytest.mark.parametrize("unresolved", [True, False])
def test_exact_parent_words_do_not_supply_a_common_force_or_a_missing_exemption(
    edit, unresolved
):
    guard = "If the holder signs the receipt"
    left = "the clerk must register the claim"
    right = "the owner need not supply the original."
    outcome = f"{left} and {right}"
    claim = f"{guard}, {outcome}"
    extra = "The café is on a hill."
    source = ingest_source(
        "selection", (claim + (f" {extra}" if unresolved else "")).encode()
    )
    selection = prepare_selection(source)

    def replay(change=None, mode="state"):
        d = Draft()
        node = d.node("effect", left if change == "effect" else outcome, value=mode)
        link = left if change == "edge" else outcome
        root = guarded(d, leaf(d, guard), node, (link,), excerpts=(claim,))
        roots = [root]
        if unresolved:
            roots.append(
                d.node(
                    "issue", extra, value="unsupported", reason="Its role is unclear."
                )
            )
        return ground_proposal(selection, d.proposal(selection, *roots))

    replay()
    for mode in ["require", "permit", "prohibit"] if edit == "force" else ["state"]:
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*need not"):
            replay(edit, mode)


def test_an_end_limit_belongs_at_least_to_the_nearest_direction():
    guard = "If the claimant disputes the date"
    end = "until an examiner has checked the café register."
    raw = (
        f"{guard}, the claimant must attend in person and "
        f"the registrar need not make a decision {end}"
    ).encode()
    view = analyze(raw)
    links = _links(view)
    assert ("AND", "when", guard) in links
    assert ("the registrar need not", "until", end) in links
    assert not any(e[0] == "the claimant must" and e[1] == "until" for e in links)
    (note,) = (e for e in links if e[1] == "scope_note")
    assert note[0] == end
    assert "first" in note[2]
    for part in [*view.source_map["nodes"], *view.source_map["edges"]]:
        if part["kind"] == "scope_note":
            assert [raw[a["start"] : a["end"]].decode() for a in part["anchors"]] == [
                "and",
                end,
            ]


def test_shared_bearer_keeps_the_original_occurrence():
    actor = "The café caterer"
    raw = f"{actor} must return the pass and need not wait for a reply.".encode()
    result = analyze(raw)
    assert ("AND", "duty", actor + " must") in _links(result)
    assert ("need not", "actor", actor) in _links(result)
    (edge,) = (e for e in result.source_map["edges"] if e["kind"] == "actor")
    (a,) = edge["anchors"]
    assert (a["start"], a["end"]) == (0, len(actor.encode()))


@pytest.mark.parametrize(
    "object_text", ["a form filed before noon", "the exhibit copied after the inquiry"]
)
def test_a_time_may_describe_the_object_rather_than_the_new_action(object_text):
    action = f"return {object_text}."
    raw = f"The porter must retain the list and the clerk need not {action}".encode()
    links = _links(analyze(raw))
    assert ("the clerk need not", "action", action) in links
    assert any(a == action and b == "scope_note" for a, b, _ in links)
    assert not any(b in {"before", "after"} for _, b, _ in links)


def test_an_unresolved_limit_does_not_erase_a_duty_or_become_a_ban():
    raw = b"The examiner must sign the decision and cannot alter the register."
    result = analyze(raw)
    links = _links(result)
    assert ("AND", "duty", "The examiner must") in links
    assert ("AND", "stated_limit", "cannot") in links
    assert any(a == "cannot" and b == "scope_note" for a, b, _ in links)
    assert not any(b == "prohibition" for _, b, _ in links)


@pytest.mark.parametrize(
    "words",
    [
        "The officer may slip on ice and need not fall.",
        "A pipe may leak and the monitor need not detect a change.",
    ],
)
def test_a_possible_event_and_a_negative_modal_do_not_confer_permission(words):
    result = analyze(words.encode())
    assert not any(n["label"].startswith("PERMIT:") for n in result.source_map["nodes"])
    assert not any(r == "permission" for _, r, _ in _links(result))
    selection = prepare_selection(ingest_source("selection", words.encode()))
    d = Draft()
    rule = d.node("effect", words, value="permit")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*need not"):
        ground_proposal(selection, d.proposal(selection, rule))


@pytest.mark.parametrize(
    "text",
    [
        "A person must record whether the officer need not attend.",
        "The clerk must report that the officer must file a copy and the applicant need not attend.",
        "The notice must include the words “The keeper must attend and the porter need not apply”.",
        "The witness says that the agent must appeal and the applicant need not attend.",
        "A seal may break and the applicant need not file a report.",
        "The officer may have seen the return and the visitor need not attend.",
    ],
)
def test_apparent_coordination_inside_a_report_or_observation_supplies_no_new_duty(
    text,
):
    result = analyze(text.encode())
    assert not {"duty", "no_duty", "permission"} & {e[1] for e in _links(result)}
