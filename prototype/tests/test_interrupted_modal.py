import pytest
from yuho.analysis import analyze
from yuho.ast import Atom, Conditional, Effect


@pytest.mark.parametrize(
    ("modal", "condition", "mode", "gap"),
    [
        ("may", "if he or she thinks fit", "permit", " "),
        ("must", "when the Board consents", "require", "\r\n  "),
        ("shall", "where the seal is broken", "require", "\u00a0"),
    ],
)
def test_interrupted_modal_preserves_actor_condition_and_action(
    modal, condition, mode, gap
):
    actor = "The café keeper"
    action = "appoint a deputy"
    sentence = f"{actor} {modal},{gap}{condition},{gap}{action}."
    raw = f"9.—(3)\u00a0{sentence}".encode()
    result = analyze(raw)
    ast = result.validated.artifact
    (source,) = ast.sources
    by_id = {node.id: node for node in ast.nodes}
    assert ast.status == "interpreted"
    assert source.original_bytes() == raw
    (rule,) = (by_id[key] for key in ast.roots)
    assert isinstance(rule, Conditional)
    test, effect = by_id[rule.condition.to], by_id[rule.then.to]
    assert isinstance(test, Atom) and isinstance(effect, Effect)
    assert effect.mode == mode
    assert [source.recover_text(a) for a in rule.anchors] == [sentence]
    assert [source.recover_text(a) for a in test.anchors] == [condition]
    assert [source.recover_text(a) for a in effect.anchors] == [actor, modal, action]
    edges = {edge["kind"]: edge for edge in result.source_map["edges"]}
    for kind, words in (("when", [condition]), ("then", [modal, action])):
        assert [
            raw[a["start"] : a["end"]].decode() for a in edges[kind]["anchors"]
        ] == words


@pytest.mark.parametrize("gap", [" ", "\r\n  "])
def test_interrupted_modal_disambiguates_repeated_words_and_citations(gap):
    cite = "subsection\u00a0(2)"
    raw = (
        f"(3) The mayor may,{gap}if the Board certifies the record under {cite},"
        f"{gap}appoint a deputy under {cite}."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    condition, effect = nodes[rule.condition.to], nodes[rule.then.to]
    assert rule.then.anchors[0].start == raw.index(b"may,")
    for owner, start in (
        (condition, raw.index(cite.encode())),
        (effect, raw.rindex(cite.encode())),
    ):
        (link,) = owner.references
        ref = nodes[link.to]
        assert link.anchors == ref.anchors
        assert ref.resolution == "outside_selection"
        assert (ref.anchors[0].start, ref.anchors[0].end) == (
            start,
            start + len(cite.encode()),
        )


@pytest.mark.parametrize(
    "text",
    [
        "The registrar may, if any, appoint a deputy.",
        "The registrar may, if the seal is in, appoint a deputy.",
        "The registrar may, if the seal is broken, under the regulations.",
        "The registrar may, if the seal is broken, appoint the.",
        "The registrar may, if the seal is broken, appoint a deputy",
        "The registrar may if the seal is broken, appoint a deputy.",
        "The registrar may, if the seal is broken, appoint a deputy unless the Board objects.",
        "The registrar may, if the seal is broken, appoint a deputy and the clerk files a copy.",
        "The registrar may, if the seal is broken, appoint a deputy. The clerk must keep a copy.",
        "The registrar may, if the seal is broken or the copy is missing and the Board objects, appoint a deputy.",
        "The registrar must not, if the seal is broken, appoint a deputy.",
        "No registrar may, if the seal is broken, appoint a deputy.",
        "An offender shall, if the court is satisfied, be liable to a fine.",
        "The accused may, if the court is satisfied, be held in custody.",
        "A document shall, if the prosecutor consents, be deemed to be admissible.",
        "The court may, if the accused is present / the seal is broken, issue a summons.",
        "The court may, if the prosecutor consents, issue a summons under.",
    ],
)
def test_interrupted_modal_withholds_incomplete_or_unsupported_scope(text):
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status in {"ambiguous", "unsupported"}
    assert artifact.sources[0].original_bytes() == text.encode()
