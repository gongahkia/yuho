import pytest
from yuho.analysis import analyze, render_analysis
from yuho.ast import Effect, Qualified
from yuho.diagnostics import CompilerError
from yuho.extract import Evidence, ground_proposal, prepare_selection
from yuho.graph import project, project_for_rendering
from yuho.rule_draft import Draft
from yuho.rules import RulesExtractor
from yuho.source import Anchor, Source, ingest_source
from yuho.validate import validate_artifact


def anchor(source: Source, wording: str) -> Anchor:
    raw = source.original_bytes()
    data = wording.encode()
    start = raw.index(data)
    return Anchor(source_id=source.id, start=start, end=start + len(data))


@pytest.mark.parametrize("repeat_actor", [False, True])
def test_exception_stays_with_the_second_duty(repeat_actor):
    trigger = (
        "Where the supervisor is notified that the person held in the station near the "
        "railway depot has asked for a certified copy of the custody register and the "
        "recorded reasons for detention"
    )
    actor = "the clerk of the café district"
    first = actor + " must log the request"
    second = (actor + " " if repeat_actor else "") + "must issue the certified copy"
    exception = "unless the court order is in force"
    raw = f"{trigger}, {first} and,\r\n{exception}, {second}.".encode()
    selected = prepare_selection(ingest_source("selection", raw))
    proposal = RulesExtractor().propose(selected)
    validated = ground_proposal(selected, proposal)
    assert validated.artifact.status == "interpreted"
    graph = project_for_rendering(validated)
    assert any(n.label == trigger for n in graph.nodes)
    (edge,) = (e for e in graph.edges if e.kind == "exception_to")
    effect_id = edge.target[2:]
    assert next(n.label for n in graph.nodes if n.id == edge.target).endswith(second)
    assert all(e.target != edge.target or e.kind != "then" for e in graph.edges)
    (qualified,) = (n for n in validated.artifact.nodes if isinstance(n, Qualified))
    assert qualified.target.to == effect_id
    effect_evidence = Evidence(segment="s0", excerpt=second + ".")
    with_period = proposal.model_copy(
        update={
            "nodes": tuple(
                n.model_copy(update={"evidence": (*n.evidence[:-1], effect_evidence)})
                if n.id == effect_id
                else n
                for n in proposal.nodes
            ),
            "links": tuple(
                link.model_copy(
                    update={"evidence": (*link.evidence[:-1], effect_evidence)}
                )
                if link.owner == qualified.id and link.role == "qualifies"
                else link
                for link in proposal.links
            ),
        }
    )
    assert ground_proposal(selected, with_period).artifact.status == "interpreted"

    borrowed = first.removesuffix(" the request")
    dropped = f"{actor} must log"
    wrong = Evidence(segment="s0", excerpt=dropped if repeat_actor else borrowed)
    # Simulate the old proposal which quoted a predicate to recover its actor.
    poison = proposal.model_copy(
        update={
            "nodes": tuple(
                n.model_copy(update={"evidence": (wrong, n.evidence[-1])})
                if n.id == effect_id
                else n
                for n in proposal.nodes
            )
        }
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*second"):
        ground_proposal(selected, poison)
    earlier_byte_range = anchor(selected.source, borrowed)
    saved = validated.artifact.model_copy(
        update={
            "nodes": tuple(
                n.model_copy(update={"anchors": (earlier_byte_range, n.anchors[-1])})
                if n.id == effect_id
                else n
                for n in validated.artifact.nodes
            )
        }
    )
    legacy = validate_artifact(saved)
    assert "must log" in next(
        n.label for n in project(legacy).nodes if n.id == edge.target
    )
    display = render_analysis(legacy)
    shown = next(n for n in display.source_map["nodes"] if n["id"] == edge.target)
    assert "must log" not in shown["label"]
    assert shown["label"].endswith(second)
    assert shown["anchors"][0] == anchor(selected.source, second).model_dump(
        mode="json"
    )
    assert display.validated.artifact == saved


@pytest.mark.parametrize("indent,gap", [("  ", " "), ("", "\t")])
def test_approval_instrument_options_and_limits_stay_on_the_power(indent, gap):
    approval = "with the written consent of the examining magistrate"
    instrument = "by a notice published in the port register"
    first = "prohibit the handling of drums and damaged cargo in the bonded shed"
    second = "restrict the use of the dépôt gate for transferring secured cargo"
    limits = "within the inspection zone and during the hours specified in the notice"
    text = (
        f"The harbour inspector may, {approval}, {instrument} —\r\n"
        f"{indent}(a){gap}{first}; or\r\n"
        f"{indent}(b){gap}{second},\r\n{limits}."
    )
    compiled = analyze(text.encode())
    assert compiled.validated.artifact.status == "interpreted"
    graph = project_for_rendering(compiled.validated)
    (effect,) = compiled.validated.artifact.nodes
    assert isinstance(effect, Effect) and effect.mode == "permit"
    nodes = {n.id: n for n in graph.nodes}
    mapped = {
        (edge.kind, nodes[edge.target].label, nodes[edge.source].kind)
        for edge in graph.edges
    }
    assert mapped == {
        ("power_approval", approval, "effect"),
        ("power_instrument", instrument, "effect"),
        ("power_choice", "Alternative actions", "effect"),
        ("power_option", first, "power_choice"),
        ("power_option", second, "power_choice"),
        ("power_limit", limits, "effect"),
    }
    for edge in graph.edges:
        assert edge.anchors == nodes[edge.target].anchors
        assert graph.sources[0].recover_text(edge.anchors[0]) == (
            "or" if edge.kind == "power_choice" else nodes[edge.target].label
        )
    assert compiled.diagram == analyze(text.encode()).diagram
    assert compiled.source_map == analyze(text.encode()).source_map

    selected = prepare_selection(graph.sources[0])
    (proposal_effect,) = RulesExtractor().propose(selected).nodes
    draft = Draft()
    for missing in (approval, instrument, "or", first, limits):
        altered = tuple(
            evidence
            for evidence in proposal_effect.evidence
            if evidence.excerpt != missing
        )
        root = draft.node("effect", altered[0], value="permit", excerpts=altered)
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*common effect"):
            ground_proposal(selected, draft.proposal(selected, root))
        draft = Draft()

    flat = analyze(" ".join(text.split()).encode())
    assert not any(n["kind"] == "power_limit" for n in flat.source_map["nodes"])


def test_long_lexical_clause_has_exact_wording_cards_with_its_owner():
    words = (
        "The inspector must retain the original register from the café counter, "
        + "including the entries copied during the annual review, " * 8
        + "excluding patient records marked <confidential> for destruction."
    )
    source = ingest_source("selection", words.encode())
    selected = prepare_selection(source)
    draft = Draft()
    effect = draft.node("effect", words, value="require")
    validated = ground_proposal(selected, draft.proposal(selected, effect))
    product = render_analysis(validated)
    graph = project_for_rendering(validated)
    assert graph.nodes[0].label == "REQUIRE: Full wording shown below"
    assert "excluding patient records" in product.diagram
    assert "<confidential>" not in product.diagram
    assert "<br/>" in product.diagram
    quotes = []
    for edge in graph.edges:
        assert edge.source == graph.nodes[0].id and edge.kind == "wording"
        quote = next(n for n in graph.nodes if n.id == edge.target)
        assert quote.ast_id == effect
        (evidence,) = quote.anchors
        assert edge.anchors == quote.anchors
        quotes.append(source.recover_text(evidence))
    assert " ".join(quotes) == words
