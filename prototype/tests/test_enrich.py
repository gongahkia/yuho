from decimal import Decimal

import pytest
from yuho.analysis import analyze
from yuho.ast import (
    ALTERNATIVE_ENRICHED_SCHEMA_VERSION,
    CANING_SENTENCE_SCHEMA_VERSION,
    CONDITIONAL_LIST_SANCTION_SCHEMA_VERSION,
    ENRICHED_SANCTION_GROUP_SCHEMA_VERSION,
    ENRICHED_SCHEMA_VERSION,
    EXTENDED_ENRICHED_SCHEMA_VERSION,
    LEGACY_ENRICHED_SCHEMA_VERSION,
    SANCTION_GROUP_SCHEMA_VERSION,
    SCHEMA_VERSION,
    SCOPED_ENRICHED_SCHEMA_VERSION,
    SHARED_CANING_SCHEMA_VERSION,
    STATUTORY_PENALTY_SCHEMA_VERSION,
    All,
    Any,
    Artifact,
    Atom,
    Conditional,
    ConditionalSanction,
    Effect,
    Link,
    Reference,
    SanctionGroup,
)
from yuho.cli import main
from yuho.diagnostics import CompilerError
from yuho.enrich import enrich
from yuho.extract import ground_proposal, load_proposal, prepare_selection
from yuho.graph import project
from yuho.mermaid import to_mermaid
from yuho.rules import RulesExtractor
from yuho.source import Anchor, ingest_source
from yuho.validate import load_artifact, validate_artifact


def _artifact(text: str) -> Artifact:
    raw = text.encode("utf-8")
    return Artifact(
        schema_version=SCHEMA_VERSION,
        sources=(ingest_source("selection", raw),),
        status="interpreted",
        roots=("rule",),
        nodes=(
            Effect(
                id="rule",
                kind="effect",
                mode="require",
                anchors=(Anchor(source_id="selection", start=0, end=len(raw)),),
            ),
        ),
    )


def test_conviction_liability_preserves_optional_sanctions_in_group():
    wording = "shall on conviction be liable to imprisonment for a term not exceeding 4 years, or to fine, or to both"
    source = ingest_source("selection", wording.encode())
    scope = Anchor(source_id=source.id, start=0, end=len(wording))
    options = ("imprisonment for a term not exceeding 4 years", "fine")
    leaves = tuple(
        Effect(
            id=f"p{index}",
            kind="effect",
            mode="state",
            anchors=(
                Anchor(
                    source_id=source.id,
                    start=wording.index(text),
                    end=wording.index(text) + len(text),
                ),
            ),
        )
        for index, text in enumerate(options, 1)
    )
    group = SanctionGroup(
        id="group",
        kind="sanction_group",
        mode="one_or_more",
        anchors=(scope,),
        members=tuple(Link(to=node.id, anchors=node.anchors) for node in leaves),
    )
    core = Artifact(
        schema_version=SANCTION_GROUP_SCHEMA_VERSION,
        sources=(source,),
        status="interpreted",
        roots=(group.id,),
        nodes=(group, *leaves),
    )
    typed = enrich(validate_artifact(core).artifact)
    assert [p.sanctions[0].kind for p in typed.penalties] == ["imprisonment", "fine"]
    assert typed.quantities[0].owner == leaves[0].id
    required = leaves[0].model_copy(update={"mode": "require"})
    with pytest.raises(CompilerError, match="SANCTION_GROUP_EVIDENCE"):
        validate_artifact(
            core.model_copy(update={"nodes": (group, required, leaves[1])})
        )


def test_life_or_capped_term_has_separately_guarded_fine():
    offence = (
        "Whoever, while exercising the powers of a café inspector, commits the offence"
    )
    cap = "not exceeding 15\u00a0years"
    test = "if she is not sentenced to imprisonment for life"
    sentence = f"{offence}, shall be punished with imprisonment for life, or with imprisonment for a term {cap}, and shall, {test}, also be liable to a fine of $1,500."
    raw = f"3A.\u00a0\u00a0{sentence}\r\n".encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    assert artifact.schema_version == SCOPED_ENRICHED_SCHEMA_VERSION
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    prison, fine = artifact.penalties
    assert prison.choice == "one_of"
    life, term = prison.sanctions
    assert life.kind == term.kind == "imprisonment"
    assert life.life and life.quantity_anchor is None
    assert not term.life and term.quantity_anchor is not None
    assert source.recover_text(term.quantity_anchor) == cap
    (sanction,) = fine.sanctions
    assert sanction.kind == "fine" and sanction.quantity_anchor is not None
    assert source.recover_text(sanction.quantity_anchor) == "$1,500"
    nodes = {node.id: node for node in artifact.nodes}
    fine_rule = next(
        node
        for node in artifact.nodes
        if isinstance(node, Conditional) and node.then.to == fine.owner
    )
    assert isinstance(nodes[fine_rule.condition.to], All)
    assert [source.recover_text(a) for a in fine_rule.condition.anchors] == [
        offence,
        test,
    ]
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact
    shifted = artifact.model_copy(
        update={"penalties": (prison, fine.model_copy(update={"owner": prison.owner}))}
    )
    with pytest.raises(CompilerError, match="PENALTY_EVIDENCE"):
        validate_artifact(shifted)


def test_life_alternative_rule_does_not_ignore_a_following_proviso():
    raw = (
        "Whoever commits robbery shall be punished with imprisonment for life or for a term not exceeding 20 years, "
        "and shall, if he is not sentenced to imprisonment for life, also be liable to fine; "
        "provided that this punishment does not apply to a person under 18."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status in {"ambiguous", "unsupported"}
    assert not artifact.penalties


def test_sentence_choices_link_additional_liability_to_its_exact_cited_paragraphs():
    text = (
        "17B.—(1) Whoever commits the landmark offence within the meaning of section\u00a028A(c) shall be punished with death.\r\n"
        "(2) Whoever commits the landmark offence within the meaning of section\u00a028A(d) or (f) shall be punished with death "
        "or imprisonment for life and shall, if the person is not punished with death, also be liable to caning."
    )
    raw = text.encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    assert artifact.sources[0].original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    mandatory, alternative, extra = [nodes[root] for root in artifact.roots]
    assert all(
        isinstance(node, Conditional) for node in (mandatory, alternative, extra)
    )
    choices = nodes[alternative.then.to]
    assert isinstance(choices, SanctionGroup) and choices.mode == "one_of"
    death, life = [nodes[member.to] for member in choices.members]
    assert isinstance(death, Effect) and isinstance(life, Effect)
    typed = enrich(artifact)
    assert any(
        penalty.owner == life.id and penalty.sanctions[0].life
        for penalty in typed.penalties
    )
    assert load_artifact(typed.model_dump_json().encode()).artifact == typed
    guard = nodes[extra.condition.to]
    assert isinstance(guard, All)
    branches, sentence = [nodes[member.to] for member in guard.members]
    assert isinstance(branches, Any) and isinstance(sentence, Atom)
    assert len(branches.members) == 2
    for link, label in zip(branches.members, ("(d)", "(f)"), strict=True):
        branch = nodes[link.to]
        assert isinstance(branch, Atom)
        citation = nodes[branch.references[0].to]
        assert (
            isinstance(citation, Reference)
            and citation.resolution == "outside_selection"
        )
        assert [
            raw[anchor.start : anchor.end].decode() for anchor in citation.anchors
        ] == ["section\u00a028A", label]
    exclusion = nodes[sentence.references[0].to]
    assert isinstance(exclusion, Reference) and exclusion.target.to == death.id
    added = nodes[extra.then.to]
    assert isinstance(added, Effect) and added.mode == "state"
    duplicate = text.replace("28A(d) or (f)", "28A(d) or (c)").encode()
    assert analyze(duplicate).validated.artifact.status != "interpreted"


def test_shared_sentencing_verb_keeps_each_condition_and_cap_with_its_own_item():
    raw = (
        "19A. Whoever, being a public servant, legally bound as such public servant "
        "to apprehend or to keep in confinement any person in any case not provided "
        "for in section 4, 6A or 9, or in any other law for the time being in force, "
        "omits to apprehend that person, or suffers her to escape from confinement, "
        "shall be punished\u00a0—\r\n"
        "  (a) if she does so intentionally, with imprisonment for a term which may extend "
        "to 5\u00a0years, or with fine, or with both; or\r\n"
        "  (b) if she does so negligently, with imprisonment for a term which may extend "
        "to 7\u00a0months, or with fine, or with both."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    assert artifact.schema_version == CONDITIONAL_LIST_SANCTION_SCHEMA_VERSION
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact
    nodes = {node.id: node for node in artifact.nodes}
    first, second = [nodes[id_] for id_ in artifact.roots]
    assert isinstance(first, Conditional) and isinstance(second, Conditional)
    for rule, penalty, cap, test in zip(
        (first, second),
        artifact.penalties,
        ("5\u00a0years", "7\u00a0months"),
        ("if she does so intentionally", "if she does so negligently"),
        strict=True,
    ):
        assert penalty.owner == rule.then.to
        assert penalty.choice == "one_or_both"
        assert source.recover_text(rule.condition.anchors[-1]) == test
        term, fine = penalty.sanctions
        assert term.quantity_anchor and source.recover_text(
            term.quantity_anchor
        ).endswith(cap)
        assert fine.kind == "fine" and fine.quantity_anchor is None
    wrong_scope = {
        first.id: first.model_copy(update={"condition": second.condition}),
        second.id: second.model_copy(update={"condition": first.condition}),
    }
    swapped = artifact.model_copy(
        update={
            "nodes": tuple(wrong_scope.get(node.id, node) for node in artifact.nodes)
        }
    )
    with pytest.raises(CompilerError, match="PENALTY_EVIDENCE"):
        validate_artifact(swapped)


def test_shared_shall_types_only_the_term_owned_by_the_exact_lettered_guard():
    raw = (
        "32. Whoever, knowing or having reason to believe that an offence has been committed, "
        "causes any evidence of the commission of that offence to disappear with the intention "
        "of screening the offender from legal punishment, or with that intention gives any "
        "information respecting the offence which she knows or believes to be false, shall\u00a0—\r\n"
        "  (a) if the offence which she knows or believes to have been committed is punishable "
        "with death, be punished with imprisonment for a term which may extend to 8\u00a0years, "
        "and shall also be liable to fine;\r\n"
        "  (b) if the offence is punishable with imprisonment for life or with imprisonment "
        "which may extend to 18 years, shall be punished with imprisonment for a term which "
        "may extend to 6 years, and shall also be liable to fine; and\r\n"
        "  (c) if the offence is punishable with imprisonment for any term not extending to "
        "18 years, shall be punished with imprisonment for a term which may extend to "
        "one‑third part of the longest term of the imprisonment provided for the offence, "
        "or with fine, or with both."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.schema_version == STATUTORY_PENALTY_SCHEMA_VERSION
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact
    rows = {node.id: node for node in artifact.nodes}
    first, fine, later = [rows[root] for root in artifact.roots[:3]]
    assert isinstance(first, Conditional) and isinstance(later, Conditional)
    assert isinstance(fine, Conditional)
    by_owner = {penalty.owner: penalty for penalty in artifact.penalties}
    penalty = by_owner[first.then.to]
    assert penalty.choice == "single"
    (term,) = penalty.sanctions
    assert term.quantity_anchor is not None
    assert source.recover_text(term.quantity_anchor) == "may extend to 8\u00a0years"
    assert source.recover_text(penalty.anchor).startswith(
        "be punished with imprisonment"
    )
    assert by_owner[fine.then.to].sanctions[0].kind == "fine"
    old = artifact.model_copy(
        update={
            "schema_version": EXTENDED_ENRICHED_SCHEMA_VERSION,
            "penalties": tuple(fact for fact in artifact.penalties if fact != penalty),
        }
    )
    assert load_artifact(old.model_dump_json().encode()).artifact == old
    replacements = {
        first.id: first.model_copy(update={"condition": later.condition}),
        later.id: later.model_copy(update={"condition": first.condition}),
    }
    shifted = artifact.model_copy(
        update={
            "nodes": tuple(replacements.get(node.id, node) for node in artifact.nodes)
        }
    )
    with pytest.raises(CompilerError, match="PENALTY_EVIDENCE"):
        validate_artifact(shifted)


@pytest.mark.parametrize("combination", ("with any combination", "any combination"))
def test_grouped_sentences_keep_their_own_liability_and_caps(combination):
    raw = (
        "21. Whoever commits culpable homicide not amounting to murder shall\u00a0—\r\n"
        "  (a) if the act by which death is caused is done with the intention of causing "
        "death, or of causing such bodily injury as is likely to cause death, be punished with —\r\n"
        "    (i) imprisonment for life, and shall also be liable to caning; or\r\n"
        "    (ii) imprisonment for a term which may extend to 18\u00a0years, and shall also "
        "be liable to fine or to caning; or\r\n"
        "  (b) if the act is done with the knowledge that it is likely to cause death, "
        "but without any intention to cause death, or to cause such bodily injury as is "
        "likely to cause death, be punished with imprisonment for a term which may "
        f"extend to 13\u00a0years, or with fine, or with caning, or {combination} "
        "of such punishments."
    ).encode()
    core = analyze(raw).validated.artifact
    assert core.schema_version == SANCTION_GROUP_SCHEMA_VERSION
    selection = prepare_selection(core.sources[0])
    proposal = RulesExtractor().propose(selection)
    assert proposal.schema_version == "yuho.extraction-proposal/v3"
    restored = load_proposal(proposal.model_dump_json().encode())
    assert ground_proposal(selection, restored).artifact == core
    with pytest.raises(CompilerError, match="PROPOSAL_VERSION"):
        ground_proposal(
            selection,
            restored.model_copy(
                update={"schema_version": "yuho.extraction-proposal/v1"}
            ),
        )
    artifact = enrich(core)
    assert artifact.schema_version == ENRICHED_SANCTION_GROUP_SCHEMA_VERSION
    assert artifact.sources[0].original_bytes() == raw
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact
    nodes = {node.id: node for node in artifact.nodes}
    intention, knowledge = [nodes[root] for root in artifact.roots]
    assert isinstance(intention, Conditional) and isinstance(knowledge, Conditional)
    options, combinations = nodes[intention.then.to], nodes[knowledge.then.to]
    assert isinstance(options, SanctionGroup) and options.mode == "one_of"
    assert (
        isinstance(combinations, SanctionGroup) and combinations.mode == "one_or_more"
    )
    life, term = [nodes[item.to] for item in options.members]
    assert isinstance(life, SanctionGroup) and isinstance(term, SanctionGroup)
    assert life.mode == term.mode == "all_of"
    choice = nodes[term.members[1].to]
    assert isinstance(choice, SanctionGroup) and choice.mode == "one_of"
    for link in choice.members:
        item = nodes[link.to]
        assert isinstance(item, Effect) and item.mode == "state"
    by_owner = {penalty.owner: penalty.sanctions[0] for penalty in artifact.penalties}
    assert len(by_owner) == 8 and by_owner[life.members[0].to].life
    assert by_owner[life.members[1].to].kind == "caning"
    assert {q.owner: q.value for q in artifact.quantities} == {
        term.members[0].to: Decimal(18),
        combinations.members[0].to: Decimal(13),
    }
    forged = options.model_copy(update={"mode": "all_of"})
    changed = core.model_copy(
        update={
            "nodes": tuple(
                forged if item.id == options.id else item for item in core.nodes
            )
        }
    )
    with pytest.raises(CompilerError, match="SANCTION_GROUP_EVIDENCE"):
        validate_artifact(changed)
    with pytest.raises(CompilerError, match="SCHEMA_VERSION"):
        validate_artifact(core.model_copy(update={"schema_version": SCHEMA_VERSION}))
    assert load_artifact(core.model_dump_json().encode()).artifact == core


def test_shared_mandatory_caning_gets_its_own_sanction():
    raw = (
        "90A. Whoever commits extortion by putting any person in fear of death "
        "or of grievous hurt to that person or to any other, shall be punished "
        "with imprisonment for a term of not less than 3\u00a0years and not more "
        "than 11\u00a0years and with caning."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    assert artifact.schema_version == SHARED_CANING_SCHEMA_VERSION
    nodes = {node.id: node for node in artifact.nodes}
    (rule,) = (nodes[key] for key in artifact.roots)
    assert isinstance(rule, Conditional)
    group = nodes[rule.then.to]
    assert isinstance(group, SanctionGroup) and group.mode == "all_of"
    prison, caning = [nodes[member.to] for member in group.members]
    assert isinstance(caning, Effect) and caning.mode == "require"
    penalties = {item.owner: item for item in artifact.penalties}
    assert set(penalties) == {prison.id, caning.id}
    (sanction,) = penalties[caning.id].sanctions
    assert sanction.kind == "caning"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    assert source.recover_text(penalties[caning.id].anchor) == "with caning"
    assert source.recover_text(sanction.anchor) == "caning"
    assert {(quantity.owner, quantity.value) for quantity in artifact.quantities} == {
        (prison.id, Decimal(3)),
        (prison.id, Decimal(11)),
    }
    old = artifact.model_copy(
        update={
            "schema_version": ENRICHED_SANCTION_GROUP_SCHEMA_VERSION,
            "penalties": (penalties[prison.id],),
        }
    )
    assert load_artifact(old.model_dump_json().encode()).artifact == old
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact
    with pytest.raises(CompilerError, match="PENALTY_EVIDENCE"):
        validate_artifact(artifact.model_copy(update={"penalties": old.penalties}))


def test_standalone_caning_owns_its_stroke_minimum():
    raw = (
        "91. If at the time of committing or attempting to commit robbery, "
        "the offender is armed with or uses any deadly weapon, or causes grievous "
        "hurt to any person, or attempts to cause death or grievous hurt to any "
        "person, such offender, and any other person jointly concerned in committing "
        "or attempting to commit such robbery, shall be punished with caning with "
        "not less than 13\u00a0strokes, in addition to any other punishment to which he "
        "may be liable under any other section of this Code."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    assert artifact.schema_version == CANING_SENTENCE_SCHEMA_VERSION
    (penalty,) = artifact.penalties
    (caning,) = penalty.sanctions
    (minimum,) = artifact.quantities
    assert caning.kind == "caning" and caning.quantity_anchor == minimum.anchor
    assert minimum.owner == penalty.owner
    assert minimum.value == Decimal(13) and minimum.unit == "stroke"
    assert minimum.comparison == "ge"
    assert (
        artifact.sources[0].recover_text(caning.anchor)
        == "caning with not less than 13\u00a0strokes"
    )
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact
    old_anchor = minimum.anchor.model_copy(
        update={"end": minimum.anchor.start + len(b"not less than 13")}
    )
    old = artifact.model_copy(
        update={
            "schema_version": ENRICHED_SCHEMA_VERSION,
            "penalties": (),
            "quantities": (
                minimum.model_copy(update={"unit": "number", "anchor": old_anchor}),
            ),
        }
    )
    assert load_artifact(old.model_dump_json().encode()).artifact == old


def test_sentence_condition_belongs_to_the_fine_alternative_only():
    criterion = "if she is not sentenced to imprisonment for life"
    raw = (
        "14A. Whoever, except in the case provided for by section 3B, voluntarily causes grievous hurt, "
        "shall be punished with imprisonment for life or for a term not exceeding 11\u00a0years, "
        f"and shall also be liable to caning or {criterion}, liable to a fine of $3,000.\r\n"
    ).encode()
    result = enrich(analyze(raw).validated.artifact)
    assert result.status == "interpreted"
    assert result.schema_version == ALTERNATIVE_ENRICHED_SCHEMA_VERSION
    prison, choice = result.penalties
    assert choice.choice == "one_of" and prison.owner != choice.owner
    caning, fine = choice.sanctions
    assert caning.kind == "caning" and not isinstance(caning, ConditionalSanction)
    assert isinstance(fine, ConditionalSanction) and fine.kind == "fine"
    (source,) = result.sources
    assert source.original_bytes() == raw
    assert source.recover_text(fine.condition_anchor) == criterion
    assert fine.quantity_anchor is not None
    assert source.recover_text(fine.quantity_anchor) == "$3,000"
    assert load_artifact(result.model_dump_json().encode()).artifact == result
    changed = choice.model_copy(
        update={
            "sanctions": (
                caning,
                fine.model_copy(update={"condition_anchor": caning.anchor}),
            )
        }
    )
    with pytest.raises(CompilerError, match="PENALTY_EVIDENCE"):
        validate_artifact(result.model_copy(update={"penalties": (prison, changed)}))


@pytest.mark.parametrize(
    ("phrase", "value", "unit", "comparison", "qualifier"),
    [
        ("more than three hours", "3", "hour", "gt", None),
        ("NO MORE THAN 3 hours", "3", "hour", "le", None),
        ("twenty‑one months", "21", "month", None, None),
        ("not less than two working days", "2", "day", "ge", "working"),
        ("2 or more persons", "2", "person", "ge", None),
        ("less than 2.5 years", "2.5", "year", "lt", None),
        ("up to $1,500.25", "1500.25", "dollar", "le", None),
        ("exactly four", "4", "number", "eq", None),
        ("not exceed one month", "1", "month", "le", None),
        ("do not exceed 44 hours per week", "44", "hour", "le", None),
    ],
)
def test_quantities_preserve_normalized_value_and_exact_evidence(
    phrase, value, unit, comparison, qualifier
):
    base = _artifact(f"The café must record {phrase}.")
    result = enrich(base)
    (quantity,) = result.quantities
    assert (
        quantity.value,
        quantity.unit,
        quantity.comparison,
        quantity.unit_qualifier,
    ) == (
        Decimal(value),
        unit,
        comparison,
        qualifier,
    )
    assert quantity.owner == "rule"
    assert base.sources[0].recover_text(quantity.anchor) == phrase
    assert load_artifact(result.model_dump_json().encode()).artifact == result


def test_explicit_continuous_window_and_weekly_limit_are_distinct():
    result = enrich(
        _artifact(
            "The employer must schedule no more than 44 hours per week "
            "and no more than 88 hours in any continuous period of 2 weeks."
        )
    )
    weekly, continuous = result.quantities
    assert weekly.period and continuous.period
    assert (weekly.period.value, weekly.period.unit, weekly.period.wording) == (
        1,
        "week",
        "per",
    )
    assert (
        continuous.period.value,
        continuous.period.unit,
        continuous.period.wording,
    ) == (
        2,
        "week",
        "continuous",
    )
    assert result.sources[0].recover_text(continuous.period.anchor) == (
        "in any continuous period of 2 weeks"
    )


@pytest.mark.parametrize(
    "text",
    [
        "Section 23 applies.",
        "The change starts on 1 June 2026.",
        "The deadline is one hundred and two days.",
        "The range is 2–5 years.",
        "The range is three to five years.",
        "The record uses a fraction of 1/2 hour.",
        "The deposit must not exceed one‑quarter of the fee.",
        "The deposit must not exceed one quarter of the fee.",
        "The deposit must not exceed 50% of the fee.",
        "The deposit is no more than 50 per cent of the fee.",
        "The interval does not exceed 1 ⁄ 2 hour.",
    ],
)
def test_unsupported_forms_and_section_numbers_remain_untyped(text):
    assert enrich(_artifact(text)).quantities == ()


def test_saved_v2_quantities_validate_with_their_original_recognizer():
    current = enrich(_artifact("The interval must not exceed one month."))
    (quantity,) = current.quantities
    old = quantity.model_copy(
        update={
            "anchor": quantity.anchor.model_copy(
                update={"start": quantity.anchor.start + len("not exceed ")}
            ),
            "comparison": None,
        }
    )
    legacy = current.model_copy(
        update={
            "schema_version": LEGACY_ENRICHED_SCHEMA_VERSION,
            "quantities": (old,),
        }
    )
    assert load_artifact(legacy.model_dump_json().encode()).artifact == legacy
    assert enrich(legacy) == current
    with pytest.raises(CompilerError, match="QUANTITY_EVIDENCE"):
        validate_artifact(current.model_copy(update={"quantities": (old,)}))


def test_enrichment_rejects_wrong_value_and_preserves_compiled_graph(tmp_path):
    base = _artifact("The notice must be kept for at least three years.")
    original = tmp_path / "original.json"
    original.write_text(base.model_dump_json())
    output = tmp_path / "typed.json"
    assert main(["enrich", str(original), "--output", str(output)]) == 0
    validated = load_artifact(output.read_bytes())
    result = enrich(base)
    assert validated.artifact == result
    assert to_mermaid(project(validated)) == to_mermaid(
        project(validate_artifact(base))
    )
    wrong = result.quantities[0].model_copy(update={"value": Decimal(4)})
    with pytest.raises(CompilerError, match="QUANTITY_EVIDENCE"):
        validate_artifact(result.model_copy(update={"quantities": (wrong,)}))


def test_penalty_both_permission_keeps_distinct_options_and_quantity_anchors():
    result = enrich(
        _artifact(
            "The person shall be punished with imprisonment for a term which may "
            "extend to one year, or with a fine not exceeding $1,500, or with both."
        )
    )
    (penalty,) = result.penalties
    imprisonment, fine = penalty.sanctions
    assert penalty.choice == "one_or_both"
    assert (imprisonment.kind, fine.kind) == ("imprisonment", "fine")
    amounts = {quantity.anchor: quantity for quantity in result.quantities}
    assert imprisonment.quantity_anchor is not None and fine.quantity_anchor is not None
    assert amounts[imprisonment.quantity_anchor].unit == "year"
    assert amounts[fine.quantity_anchor].value == Decimal(1500)
    assert result.sources[0].recover_text(penalty.anchor).endswith("or with both")
    assert load_artifact(result.model_dump_json().encode()).artifact == result


@pytest.mark.parametrize(
    ("wording", "choice", "kinds", "life"),
    [
        ("imprisonment for life", "single", ("imprisonment",), True),
        ("jail for two months", "single", ("imprisonment",), False),
        ("a fine of $200", "single", ("fine",), False),
        (
            "imprisonment for one year and a fine",
            "both_required",
            ("imprisonment", "fine"),
            False,
        ),
    ],
)
def test_explicit_penalty_choices(wording, choice, kinds, life):
    (penalty,) = enrich(
        _artifact(f"The person shall be punished with {wording}.")
    ).penalties
    assert penalty.choice == choice
    assert tuple(s.kind for s in penalty.sanctions) == kinds
    assert penalty.sanctions[0].life == life


@pytest.mark.parametrize(
    "text",
    [
        "The clerk shall retain the fine print.",
        "The person shall be punished with imprisonment for life or with fine.",
        "The person shall be punished with imprisonment unless the court orders a fine.",
        "The person shall be punished with fine; or in any other case with imprisonment.",
        "The person shall be punished with imprisonment for life, or with imprisonment for two years, or with both.",
    ],
)
def test_penalty_choices_do_not_invent_an_option_or_its_scope(text):
    assert enrich(_artifact(text)).penalties == ()


def test_penalty_requires_exact_evidence_across_its_choices():
    text = "The person shall be punished with imprisonment for one year, or with fine, or with both."
    base = _artifact(text)
    node = base.nodes[0]
    one = Anchor(
        source_id="selection", start=text.index("shall"), end=text.index(" with")
    )
    rest = Anchor(
        source_id="selection", start=text.index("imprisonment"), end=len(text)
    )
    split = base.model_copy(
        update={"nodes": (node.model_copy(update={"anchors": (one, rest)}),)}
    )
    result = enrich(split)
    (penalty,) = result.penalties
    assert penalty.choice == "one_or_both"
    forged = penalty.model_copy(update={"choice": "both_required"})
    with pytest.raises(CompilerError, match="PENALTY_EVIDENCE"):
        validate_artifact(result.model_copy(update={"penalties": (forged,)}))
    absent = rest.model_copy(update={"end": text.index(", or with both")})
    omitted = base.model_copy(
        update={"nodes": (node.model_copy(update={"anchors": (one, absent)}),)}
    )
    assert enrich(omitted).penalties == ()
