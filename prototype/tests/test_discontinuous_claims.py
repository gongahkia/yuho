import pytest
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source


@pytest.mark.parametrize(
    ("guard", "effect", "removed"),
    [
        (
            "If the inspector has stated the grounds and purpose of the visit",
            "the keeper must admit the inspector.",
            "and purpose",
        ),
        (
            "When the clerk takes custody",
            "the clerk must keep all records (other than sealed records) in the office.",
            "(other than sealed records)",
        ),
        (
            "If the keeper has knowingly altered the log",
            "the keeper is guilty of an offence.",
            "knowingly",
        ),
        (
            "Where an appeal is filed",
            "the clerk must send a copy within 7 days or such further time as the court allows after receipt.",
            "or such further time as the court allows",
        ),
    ],
)
def test_wording_on_a_parent_does_not_plug_a_hole_in_its_child(guard, effect, removed):
    text = f"72.—(1)\u00a0{guard}, {effect}\r\n(2)  The judge may inspect the register."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    mode = "state" if "guilty" in effect else "require"

    def replay(omit):
        def words(part):
            if not omit:
                return (part,)
            return tuple(s.strip() for s in part.split(removed))

        draft = Draft()
        test = draft.node("atom", guard, excerpts=words(guard))
        result = draft.node("effect", effect, value=mode, excerpts=words(effect))
        rule = draft.node("conditional", f"{guard}, {effect}")
        draft.link(rule, "when", test, *words(guard))
        draft.link(rule, "then", result, *words(effect))
        other = draft.node(
            "effect", "The judge may inspect the register.", value="permit"
        )
        return draft.proposal(selection, rule, other)

    assert ground_proposal(selection, replay(False)).artifact.status == "interpreted"
    with pytest.raises(CompilerError) as failure:
        ground_proposal(selection, replay(True))
    start = text.encode().index(removed.encode())
    message = failure.value.diagnostics[0].message
    assert removed in message
    assert f"[{start}, {start + len(removed.encode())})" in message


def test_selection_of_its_own_guard_can_interrupt_a_duty():
    subject = "The keeper"
    condition = "if the court directs"
    action = "must file a copy."
    text = f"{subject}, {condition}, {action}"
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    test = draft.node("atom", condition)
    duty = draft.node("effect", subject, excerpts=(subject, action), value="require")
    root = draft.node("conditional", text)
    draft.link(root, "when", test, condition)
    draft.link(root, "then", duty, subject, action)
    assert (
        ground_proposal(selection, draft.proposal(selection, root)).artifact.status
        == "interpreted"
    )
