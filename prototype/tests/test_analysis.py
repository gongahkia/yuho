import json
from hashlib import sha256
from itertools import permutations
from zipfile import ZipFile

import pytest
from yuho.analysis import analyze
from yuho.ast import (
    All,
    Any,
    Conditional,
    Definition,
    Effect,
    Issue,
    Not,
    Qualified,
    Reference,
    SanctionGroup,
)
from yuho.cli import main
from yuho.diagnostics import CompilerError
from yuho.enrich import enrich
from yuho.extract import ground_proposal, prepare_selection
from yuho.layout import MAX_RULE_CHARACTERS
from yuho.rule_draft import Draft, guarded, leaf
from yuho.rules import RulesExtractor
from yuho.validate import load_artifact


def test_omission_penalty_tiers_use_their_own_category_and_sanctions():
    categories = (
        "  (a) in the case of an individual, be punished with imprisonment for a term "
        "which may extend to {term}, or with fine which may extend to ${fine}, or with both; or\r\n"
        "  (b) in any other case, be punished with fine which may extend to $11,000.\r\n"
    )
    raw = (
        "8.—(1)\u00a0 A person who, being legally bound to give any notice or to furnish information "
        "on any subject to any public servant, as such, intentionally omits to give such notice or "
        "to furnish such information in the manner and at the time required by law, shall —\r\n"
        + categories.format(term="two months", fine="2,500")
        + "(2) If the notice or information required to be given respects the commission of an "
        "offence, or is required for the purpose of preventing the commission of an offence or "
        "in order to the apprehension of an offender, any person who is guilty of an offence "
        "under subsection (1) shall —\r\n"
        + categories.format(term="8\u00a0months", fine="7,000")
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    assert artifact.sources[0].original_bytes() == raw
    by_id = {node.id: node for node in artifact.nodes}
    assert all(isinstance(by_id[root], Conditional) for root in artifact.roots)
    conditions = {
        node.then.to: node.condition
        for node in by_id.values()
        if isinstance(node, Conditional)
    }
    assert len(artifact.penalties) == 4
    expected = [
        ("in the case of an individual", "one_or_both", ("2", "2500")),
        ("in any other case", "single", ("11000",)),
        ("in the case of an individual", "one_or_both", ("8", "7000")),
        ("in any other case", "single", ("11000",)),
    ]
    local_cites = [node for node in by_id.values() if isinstance(node, Reference)]
    assert len(local_cites) == 2
    assert all(
        node.resolution == "local" and node.target == local_cites[0].target
        for node in local_cites
    )
    for penalty, (category, choice, values) in zip(
        artifact.penalties, expected, strict=True
    ):
        assert (
            artifact.sources[0].recover_text(conditions[penalty.owner].anchors[-1])
            == category
        )
        assert penalty.choice == choice
        owned = {
            q.anchor: str(q.value)
            for q in artifact.quantities
            if q.owner == penalty.owner
        }
        assert (
            tuple(
                owned[s.quantity_anchor] for s in penalty.sanctions if s.quantity_anchor
            )
            == values
        )
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact


def test_mistake_defence_does_not_qualify_prosecutions_burden():
    raw = (
        "5.—(1) Unless otherwise provided by written law, nothing is an offence which is done by "
        "any person who by reason of a mistake of fact or in ignorance of a fact in good faith "
        "believes herself to be bound by law to do it or justified by law in doing it.\r\n"
        "(2) To avoid doubt, where a person alleges a mistake of fact or ignorance of a fact that "
        "may negate the fault element of the offence that the person is charged with, the "
        "prosecution must prove the fault element in order to establish liability under the offence.\r\n"
        "    Explanation 1.—Where the physical and fault elements of an offence are proven, "
        "and the accused person proves the defence under subsection\u00a0(1), the accused person "
        "is not guilty of that offence.\r\n"
        "    Explanation 2.—Further questions of scope arise on the café facts.\r\n"
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "partial"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    by_id = {node.id: node for node in artifact.nodes}
    qualified, burden, finding, issue = (by_id[root] for root in artifact.roots)
    assert isinstance(qualified, Qualified)
    assert isinstance(burden, Conditional) and isinstance(finding, Conditional)
    proof = by_id[burden.then.to]
    assert isinstance(proof, Effect) and proof.mode == "require"
    assert source.recover_text(proof.anchors[0]).startswith(
        "the prosecution must prove"
    )
    refs = [node for node in by_id.values() if isinstance(node, Reference)]
    assert [
        (source.recover_text(node.anchors[0]), node.resolution) for node in refs
    ] == [
        ("written law", "outside_selection"),
        ("subsection\u00a0(1)", "local"),
    ]
    assert refs[1].target and refs[1].target.to == qualified.id
    assert isinstance(issue, Issue)
    assert source.recover_text(issue.anchors[0]).strip() == (
        "Explanation 2.—Further questions of scope arise on the café facts."
    )


def test_fault_substitution_is_separate_from_the_objective_definition():
    raw = (
        "71A.—(1)\u00a0Whoever omits to do an act that a reasonable person would do, "
        "or does an act that a reasonable person would not do, is said to do so negligently.\r\n"
        "(2)\u00a0Where doing an act negligently is a fault element of an offence, "
        "that fault element is also established where that act is done intentionally, "
        "recklessly, or with wilful blindness."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    definition, substitution = (nodes[root] for root in artifact.roots)
    assert isinstance(definition, Conditional) and isinstance(substitution, Conditional)
    objective = nodes[definition.condition.to]
    assert isinstance(objective, Any)
    assert [source.recover_text(member.anchors[0]) for member in objective.members] == [
        "omits to do an act that a reasonable person would do",
        "does an act that a reasonable person would not do",
    ]
    assert source.recover_text(definition.then.anchors[0]) == (
        "is said to do so negligently"
    )
    scope = nodes[substitution.condition.to]
    assert isinstance(scope, All)
    applicability, alternatives = scope.members
    assert source.recover_text(applicability.anchors[0]) == (
        "Where doing an act negligently is a fault element of an offence"
    )
    choices = nodes[alternatives.to]
    assert isinstance(choices, Any)
    assert [
        tuple(source.recover_text(anchor) for anchor in member.anchors)
        for member in choices.members
    ] == [
        ("that act is done", "intentionally"),
        ("that act is done", "recklessly"),
        ("that act is done", "with wilful blindness"),
    ]
    assert source.recover_text(substitution.then.anchors[0]) == (
        "that fault element is also established"
    )

    for altered in (
        raw.replace(b"Where doing an act negligently", b"Where doing an act rashly"),
        raw.replace(b"recklessly, or", b"recklessly, and"),
        raw + b"\r\n(3) However, subsection (2) does not apply to a corporate actor.",
    ):
        withheld = analyze(altered).validated.artifact
        assert withheld.status in {"ambiguous", "unsupported"}
        assert all(isinstance(node, Issue) for node in withheld.nodes)


def test_awareness_definition_keeps_timing_and_certainty_inside_awareness():
    raw = (
        "(1) Whoever does any act with awareness that a circumstance exists, will exist "
        "or is virtually certain (barring an unforeseen intervention) to exist, "
        "is said to do that act knowingly in respect of that circumstance.\n"
        "(2) Where doing an act knowingly is a fault element of an offence, "
        "that fault element is also established where that act is done intentionally."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    definition, substitution = (nodes[root] for root in artifact.roots)
    assert isinstance(definition, Conditional) and isinstance(substitution, Conditional)
    assert source.recover_text(definition.then.anchors[0]).endswith(
        "in respect of that circumstance"
    )
    awareness = nodes[definition.condition.to]
    assert isinstance(awareness, Any)
    lead = "does any act with awareness that a circumstance"
    assert [
        tuple(source.recover_text(anchor) for anchor in member.anchors)
        for member in awareness.members
    ] == [
        (f"{lead} exists",),
        (lead, "will exist"),
        (lead, "is virtually certain (barring an unforeseen intervention) to exist"),
    ]
    scope = nodes[substitution.condition.to]
    assert isinstance(scope, All)
    assert [
        tuple(source.recover_text(anchor) for anchor in member.anchors)
        for member in scope.members
    ] == [
        ("Where doing an act knowingly is a fault element of an offence",),
        ("that act is done", "intentionally"),
    ]


def test_risk_definition_keeps_the_reasonableness_condition_local():
    raw = (
        "19.—(1) Whoever does an act knowing that there is a real risk that an effect will be caused "
        "is said to do that act recklessly in respect of that effect, "
        "if it would have been unreasonable to have taken that risk.\r\n"
        "(2) Where doing an act recklessly is a fault element of an offence, "
        "that fault element is also established where that act is done intentionally or knowingly."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    definition, substitution = (nodes[root] for root in artifact.roots)
    assert isinstance(definition, Conditional) and isinstance(substitution, Conditional)
    risk = nodes[definition.condition.to]
    assert isinstance(risk, All)
    assert [source.recover_text(member.anchors[0]) for member in risk.members] == [
        "does an act knowing that there is a real risk that an effect will be caused",
        "if it would have been unreasonable to have taken that risk",
    ]
    assert source.recover_text(definition.then.anchors[0]).endswith(
        "recklessly in respect of that effect"
    )
    scope = nodes[substitution.condition.to]
    assert isinstance(scope, All)
    assert isinstance(nodes[scope.members[1].to], Any)
    assert all(
        "unreasonable" not in source.recover_text(anchor)
        for anchor in substitution.condition.anchors
    )


def test_comparative_punishment_preserves_attempt_and_destination_scope():
    raw = (
        "77A.\u00a0Whoever corruptly uses or attempts to use any such licence "
        "as a true licence, knowing it to be false in a material point, "
        "shall be punished in the same manner as if she falsified a licence."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    assert not artifact.penalties
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    condition = nodes[rule.condition.to]
    assert isinstance(condition, All)
    routes, fault = condition.members
    assert source.recover_text(fault.anchors[0]) == (
        "knowing it to be false in a material point"
    )
    actions = nodes[routes.to]
    assert isinstance(actions, Any)
    for route, verb in zip(actions.members, ("uses", "attempts to use"), strict=True):
        assert tuple(source.recover_text(a) for a in route.anchors) == (
            "Whoever corruptly",
            verb,
            "any such licence as a true licence",
        )
        (link,) = nodes[route.to].references
        antecedent = nodes[link.to]
        assert isinstance(antecedent, Reference)
        assert antecedent.resolution == "outside_selection"
        assert source.recover_text(antecedent.anchors[0]) == "any such licence"
    effect = nodes[rule.then.to]
    assert isinstance(effect, Effect) and effect.mode == "require"
    (link,) = effect.references
    destination = nodes[link.to]
    assert isinstance(destination, Reference)
    assert destination.resolution == "outside_selection"
    assert source.recover_text(destination.anchors[0]) == "she falsified a licence"

    for ending in (
        b"a licence, subject to section 42.",
        b"a licence with a fine of $300.",
    ):
        withheld = analyze(raw.replace(b"a licence.", ending)).validated.artifact
        assert withheld.status in {"ambiguous", "unsupported"}


def test_comparative_punishment_requires_the_absence_of_an_express_penalty():
    raw = (
        "Whoever is a party to a licensing scheme shall, if no express provision "
        "is made in this Part for the punishment of such a scheme, be punished in "
        "the same manner as if the person had abetted the offence."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    assert not artifact.penalties
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    condition = nodes[rule.condition.to]
    assert isinstance(condition, All)
    assert [source.recover_text(member.anchors[0]) for member in condition.members] == [
        "Whoever is a party to a licensing scheme",
        "if no express provision is made in this Part for the punishment of such a scheme",
    ]
    assert [source.recover_text(anchor) for anchor in rule.then.anchors] == [
        "shall",
        "be punished in the same manner as if the person had abetted the offence",
    ]
    assert [
        (source.recover_text(node.anchors[0]), node.resolution)
        for node in nodes.values()
        if isinstance(node, Reference)
    ] == [
        ("this Part", "outside_selection"),
        ("the person had abetted the offence", "outside_selection"),
    ]


def test_certification_keeps_legal_eligibility_distinct_from_conduct_and_fault():
    raw = (
        "51B.\u00a0Whoever issues or signs any electronic permit required by law to be given "
        "or signed, or relating to any fact of which such electronic permit is by law "
        "admissible in evidence, knowing or believing that such electronic permit is "
        "false in a material point, shall be punished in the same manner as if she gave false evidence."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    assert not artifact.penalties
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    condition = nodes[rule.condition.to]
    assert isinstance(condition, All)
    action, eligibility, fault = (nodes[link.to] for link in condition.members)
    assert (
        isinstance(action, Any)
        and isinstance(eligibility, Any)
        and isinstance(fault, Any)
    )
    assert [source.recover_text(link.anchors[1]) for link in action.members] == [
        "issues",
        "signs",
    ]
    assert [source.recover_text(link.anchors[1]) for link in eligibility.members] == [
        "required by law to be given or signed",
        "relating to any fact of which such electronic permit is by law admissible in evidence",
    ]
    assert [source.recover_text(link.anchors[0]) for link in fault.members] == [
        "knowing",
        "believing",
    ]
    outcome = nodes[rule.then.to]
    assert isinstance(outcome, Effect)
    (comparison,) = (nodes[link.to] for link in outcome.references)
    assert (
        isinstance(comparison, Reference)
        and comparison.resolution == "outside_selection"
    )
    assert source.recover_text(comparison.anchors[0]) == "she gave false evidence"
    extra = raw.replace(b"in evidence,", b"in evidence, except by court order,")
    assert analyze(extra).validated.artifact.status in {"ambiguous", "unsupported"}


def test_false_declaration_keeps_recipient_authority_falsity_and_materiality_separate():
    raw = (
        "Whoever, in any report made or signed by her, which report any tribunal, "
        "or any public officer or other person, is bound or authorised by law to receive "
        "as evidence of any fact, makes any representation which is false, and which she "
        "either knows or believes to be false or does not believe to be true, touching "
        "any point material to the object for which the report is made or used, shall "
        "be punished in the same manner as if she gave false evidence."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    condition = nodes[rule.condition.to]
    assert isinstance(condition, All)
    conduct, recipients, fault, materiality = condition.members
    assert (
        source.recover_text(conduct.anchors[-1])
        == "makes any representation which is false"
    )
    expected = [
        (
            "any tribunal",
            "is bound or authorised by law to receive as evidence of any fact",
        ),
        (
            "any public officer",
            "is bound or authorised by law to receive as evidence of any fact",
        ),
        (
            "other person",
            "is bound or authorised by law to receive as evidence of any fact",
        ),
    ]
    recipient_group = nodes[recipients.to]
    assert isinstance(recipient_group, Any)
    assert [
        tuple(source.recover_text(anchor) for anchor in link.anchors)
        for link in recipient_group.members
    ] == expected
    fault_group = nodes[fault.to]
    assert isinstance(fault_group, Any)
    assert [
        tuple(source.recover_text(anchor) for anchor in link.anchors)
        for link in fault_group.members
    ] == [
        ("knows", "to be false"),
        ("believes", "to be false"),
        ("does not believe to be true",),
    ]
    assert source.recover_text(materiality.anchors[0]) == (
        "touching any point material to the object for which the report is made or used"
    )


def test_judicial_authority_has_two_forms_with_a_shared_activity_condition():
    raw = (
        "14B. The words “court of justice” denote a judge who is empowered by law to act "
        "judicially alone, or a body of judges which is empowered by law to act judicially "
        "as a body, when such judge or body of judges is acting judicially."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    assert source.recover_text(rule.condition.anchors[0]) == (
        "when such judge or body of judges is acting judicially"
    )
    definition = nodes[rule.then.to]
    assert isinstance(definition, Definition)
    assert [source.recover_text(anchor) for anchor in definition.meaning] == [
        "a judge who is empowered by law to act judicially alone",
        "or a body of judges which is empowered by law to act judicially as a body",
    ]
    assert [nodes[link.to].resolution for link in definition.references] == [
        "outside_selection",
        "outside_selection",
    ]


def test_definition_of_physical_element_excludes_the_local_fault_element():
    raw = (
        "11A.—(1) A fault element of an offence refers to any state of mind, proof of which "
        "is needed to establish liability under that offence, including but not limited to "
        "intention, recklessness and negligence.\r\n"
        "(2) A physical element of an offence refers to any fact, proof of which is needed "
        "to establish liability under that offence, and that is not a fault element of that offence."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    mental, physical = (nodes[root] for root in artifact.roots)
    assert isinstance(mental, Definition) and isinstance(physical, Qualified)
    assert source.recover_text(mental.meaning[1]) == (
        "including but not limited to intention, recklessness and negligence"
    )
    exclusion = nodes[physical.modifiers[0].to]
    predicate = nodes[exclusion.condition.to]
    assert (
        source.recover_text(predicate.anchors[0]) == "a fault element of that offence"
    )
    (reference,) = (nodes[link.to] for link in predicate.references)
    assert isinstance(reference, Reference) and reference.target.to == mental.id
    assert source.recover_text(physical.anchors[0]) == "and that is not"


def test_voluntary_causation_requires_the_effect_and_limits_the_time_condition():
    raw = (
        '7B. A person is said to cause an effect "voluntarily" when she causes it '
        "by means whereby she intended to cause it or by means which, at the time of "
        "using those means, she knew or had reason to believe to be likely to cause it."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional) and rule.otherwise is None
    condition = nodes[rule.condition.to]
    assert isinstance(condition, All)
    cause, fault = (nodes[link.to] for link in condition.members)
    assert source.recover_text(cause.anchors[0]) == "she causes it"
    assert isinstance(fault, Any)
    intention, awareness = (nodes[link.to] for link in fault.members)
    assert source.recover_text(intention.anchors[0]) == (
        "by means whereby she intended to cause it"
    )
    assert isinstance(awareness, All)
    time, knowledge_or_reason = (nodes[link.to] for link in awareness.members)
    assert source.recover_text(time.anchors[0]) == "at the time of using those means"
    assert isinstance(knowledge_or_reason, Any)
    for link, mental_state in zip(
        knowledge_or_reason.members, ("she knew", "had reason to believe"), strict=True
    ):
        assert [source.recover_text(a) for a in nodes[link.to].anchors] == [
            "by means which",
            mental_state,
            "to be likely to cause it",
        ]


def test_due_care_classification_has_no_converse():
    raw = (
        "4. Nothing is said to be believed in good faith that is believed without "
        "due care and attention."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional) and rule.otherwise is None
    assert source.recover_text(rule.condition.anchors[0]) == (
        "believed without due care and attention"
    )
    effect = nodes[rule.then.to]
    assert isinstance(effect, Effect) and effect.mode == "state"
    assert source.recover_text(effect.anchors[0]) == (
        "Nothing is said to be believed in good faith"
    )


def test_property_offence_links_explanations_to_the_element_they_clarify():
    raw = (
        "14. Whoever, with intent to cause, or knowing that she is likely to cause, "
        "wrongful loss or damage to the public or any person, causes the destruction of "
        "any property, or any such change in any property, or in the situation thereof, "
        'as destroys or diminishes its value or utility, or affects it injuriously, commits "mischief".\r\n'
        " Explanation 1.—It is not essential to the offence of mischief that the offender "
        "should intend to cause loss or damage to the owner of the property injured or "
        "destroyed. It is sufficient if she intends to cause, or knows that she is likely to "
        "cause, wrongful loss or damage to any person by injuring any property, whether it "
        "belongs to that person or not.\r\n"
        " Explanation 2.—Mischief may be committed by an act affecting property belonging "
        "to the person who commits the act, or to that person and others jointly.\r\n"
        "Illustration\r\n A damages her own vehicle."
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    assert result.illustrations is not None
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    offence, owner, sufficiency, affected_property = (
        nodes[root] for root in artifact.roots
    )
    assert isinstance(offence, Conditional) and isinstance(sufficiency, Conditional)
    criteria = nodes[offence.condition.to]
    assert isinstance(criteria, All)
    fault, conduct = (nodes[member.to] for member in criteria.members)
    assert isinstance(fault, Any) and isinstance(conduct, Any)
    destruction, change = (nodes[member.to] for member in conduct.members)
    assert (
        source.recover_text(destruction.anchors[0])
        == "causes the destruction of any property"
    )
    assert isinstance(change, All)
    target, consequence = (nodes[member.to] for member in change.members)
    assert isinstance(target, Any) and isinstance(consequence, Any)
    assert len(target.members) == 2 and len(consequence.members) == 3
    for statement, element in (
        (owner, fault.id),
        (nodes[sufficiency.then.to], fault.id),
        (affected_property, offence.then.to),
    ):
        assert isinstance(statement, Effect) and statement.mode == "state"
        (reference,) = (nodes[link.to] for link in statement.references)
        assert isinstance(reference, Reference) and reference.target.to == element
    sufficient_if = nodes[sufficiency.condition.to]
    assert isinstance(sufficient_if, Any)
    for outcome in sufficient_if.members:
        clause = nodes[outcome.to]
        assert source.recover_text(clause.anchors[-1]) == (
            "whether it belongs to that person or not"
        )


def test_listed_offence_outcomes_link_to_the_matching_locally_scoped_definitions():
    raw = (
        "9.—(1) Whoever commits sabotage by doing any act which causes, or which "
        "she knows is likely to cause, an interruption to —\r\n"
        "  (a) the operation of a rescue service; or\r\n"
        "  (b) the activities of a harbour authority,\r\n"
        "shall be punished with imprisonment for a term which may extend to 8 years, "
        "or with fine, or with both.\r\n"
        "(2) In subsection (1) —\r\n"
        "“rescue service” means —\r\n"
        "  (a) a firefighting service; or\r\n"
        "  (b) a lifeguard service;\r\n"
        "“harbour authority” means a statutory harbour board."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    rule, *definitions = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, All)
    _, mode, target = (nodes[link.to] for link in guard.members)
    assert isinstance(mode, Any) and isinstance(target, Any)
    assert [
        source.recover_text(nodes[link.to].anchors[1]) for link in mode.members
    ] == ["which causes", "which she knows is likely to cause"]
    for branch, definition, word in zip(
        target.members,
        definitions,
        ("rescue service", "harbour authority"),
        strict=True,
    ):
        assert isinstance(definition, Definition)
        (use,) = (nodes[link.to] for link in nodes[branch.to].references)
        assert isinstance(use, Reference) and use.target.to == definition.id
        assert source.recover_text(use.anchors[0]) == word
        (scope,) = (nodes[link.to] for link in definition.references)
        assert isinstance(scope, Reference) and scope.target.to == rule.id
        assert source.recover_text(scope.anchors[0]) == "subsection (1)"
    (penalty,) = artifact.penalties
    assert penalty.owner == rule.then.to and penalty.choice == "one_or_both"
    wrong_scope = raw.replace(b"(2) In subsection (1)", b"(2) In subsection (3)")
    assert analyze(wrong_scope).validated.artifact.status != "interpreted"


def test_preparation_has_a_shared_victim_and_purposes_remain_alternatives():
    raw = (
        "7. Whoever commits robbery, having made preparation for causing death or hurt "
        "or restraint, or fear of death or of hurt or of restraint, to any person in order "
        "to commit such robbery, or in order to effect their escape after committing such "
        "robbery, or in order to retain property taken by such robbery, shall be punished "
        "with imprisonment for a term which may extend to 10 years, and shall also be liable "
        "to a fine not exceeding $30,000."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    for root in artifact.roots:
        penalty = nodes[root]
        assert isinstance(penalty, Conditional)
        guard = nodes[penalty.condition.to]
        assert isinstance(guard, All)
        conduct, preparation, purposes = (nodes[link.to] for link in guard.members)
        assert source.recover_text(conduct.anchors[0]) == "Whoever commits robbery"
        assert isinstance(preparation, Any) and isinstance(purposes, Any)
        assert len(purposes.members) == 3
        for branch in preparation.members:
            wording = nodes[branch.to].anchors
            assert (
                source.recover_text(wording[0]) == "having made preparation for causing"
            )
            assert source.recover_text(wording[-1]) == "to any person"
    assert [p.sanctions[0].kind for p in artifact.penalties] == ["imprisonment", "fine"]


def test_listed_methods_share_the_object_and_preserve_a_multiword_method():
    raw = (
        "8. Whoever commits sabotage by damaging, moving or rendering useless, any safety "
        "device shall be punished with imprisonment for a term which may extend to "
        "5 years, or with fine, or with both."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    trigger = nodes[rule.condition.to]
    assert isinstance(trigger, All)
    _, methods = (nodes[link.to] for link in trigger.members)
    assert isinstance(methods, Any)
    assert [
        [source.recover_text(a) for a in nodes[branch.to].anchors]
        for branch in methods.members
    ] == [
        ["by", "damaging", "any safety device"],
        ["by", "moving", "any safety device"],
        ["by", "rendering useless", "any safety device"],
    ]
    (penalty,) = artifact.penalties
    assert penalty.owner == rule.then.to and penalty.choice == "one_or_both"


@pytest.mark.parametrize("separator", [b"; ", b";\r\n"])
def test_intervening_penalty_tier_withholds_its_scope_and_keeps_other_branches(
    separator,
):
    raw = (
        (
            "41. Whoever, being a public servant, intending to facilitate, or knowing it to "
            "be likely that she will thereby facilitate, the commission of an offence, the "
            "commission of which it is her duty as such public servant to prevent, voluntarily "
            "conceals, by any act or illegal omission, the existence of a design to commit such "
            "offence, or makes any representation which she knows to be false respecting such "
            "design, shall, if the offence is committed, be punished with imprisonment for a "
            "term which may extend to one‑half of the longest term provided for that offence, "
            "or with such fine as is provided for the offence, or with both; or, if the offence "
            "is punishable with death or imprisonment for life, be punished with imprisonment "
            "for a term which may extend to 12 years, and also be liable to fine; or if the "
            "offence is not committed, shall be punished with imprisonment for a term which may "
            "extend to one‑fourth part of the longest term provided for that offence, or with "
            "such fine as is provided for the offence, or with both; or, if the offence not "
            "committed is punishable with death or imprisonment for life, be punished with "
            "imprisonment for a term which may extend to 6 years, and also be liable to fine."
        )
        .encode()
        .replace(b"; ", separator)
    )
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "partial"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    committed, unresolved, ordinary, fixed, fine = (
        nodes[root] for root in artifact.roots
    )
    assert isinstance(committed, Conditional) and isinstance(unresolved, Issue)
    assert source.recover_text(unresolved.anchors[0]).startswith(
        "or, if the offence is punishable"
    )
    assert source.recover_text(unresolved.anchors[0]).endswith(
        "12 years, and also be liable to fine;"
    )
    assert isinstance(ordinary, Qualified)
    non_committed = nodes[ordinary.target.to]
    assert isinstance(non_committed, Conditional)
    scopes = []
    for branch in (committed, non_committed):
        effect = nodes[branch.then.to]
        assert isinstance(effect, Effect) and effect.mode == "require"
        (term, choice) = (nodes[ref.to] for ref in effect.references)
        assert source.recover_text(choice.anchors[0]).endswith("or with both")
        assert (
            source.recover_text(term.anchors[0])
            == "of the longest term provided for that offence"
        )
        assert (
            effect.anchors[-1].start
            < term.anchors[0].start
            < choice.anchors[0].start
            < effect.anchors[-1].end
        )
        scopes.append(term.anchors[0])
    assert (
        scopes[0].end
        < unresolved.anchors[0].start
        < unresolved.anchors[0].end
        < scopes[1].start
    )
    assert isinstance(fixed, Conditional) and isinstance(fine, Conditional)
    assert source.recover_text(nodes[fixed.then.to].anchors[-1]).endswith("6 years")
    assert nodes[fine.then.to].mode == "state"
    assert (
        source.recover_text(nodes[fine.then.to].anchors[-1]) == "also be liable to fine"
    )

    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    issue = next(node for node in proposal.nodes if node.kind == "issue")
    (quote,) = issue.evidence
    narrower = issue.model_copy(
        update={"evidence": (quote.model_copy(update={"excerpt": quote.excerpt[:-1]}),)}
    )
    modified = proposal.model_copy(
        update={
            "nodes": tuple(
                narrower if node.id == issue.id else node for node in proposal.nodes
            )
        }
    )
    with pytest.raises(CompilerError, match="Withhold the unresolved qualifier"):
        ground_proposal(selection, modified)


def test_different_act_and_effect_have_distinct_conditions_for_liability():
    act = (
        "61. When an act is abetted and a different act is done, the abettor is liable "
        "for the act done, in the same manner, and to the same extent, as if she had "
        "directly abetted it:\r\nProvided that the act done was a probable consequence "
        "of the abetment, and was committed under the influence of the instigation, "
        "or with the aid or in pursuance of the conspiracy which constituted the abetment."
    ).encode()
    effect = (
        "62. When an act is abetted with the intention on the part of the abettor of causing "
        "a particular effect, and an act for which the abettor is liable in consequence of "
        "the abetment causes a different effect from that intended by the abettor, the "
        "abettor is liable for the effect caused, in the same manner, and to the same extent, "
        "as if she had abetted the act with the intention of causing that effect, provided "
        "that she knew that the act abetted was likely to cause that effect."
    ).encode()
    for raw, criterion, consequence in (
        (
            act,
            "was a probable consequence of the abetment",
            "as if she had directly abetted it",
        ),
        (
            effect,
            "she knew that the act abetted was likely to cause that effect",
            "with the intention of causing that effect",
        ),
    ):
        artifact = analyze(raw).validated.artifact
        assert artifact.status == "interpreted"
        (source,) = artifact.sources
        nodes = {node.id: node for node in artifact.nodes}
        (root,) = (nodes[identifier] for identifier in artifact.roots)
        assert isinstance(root, Conditional)
        guard = nodes[root.condition.to]
        assert isinstance(guard, All)
        assert any(
            criterion in source.recover_text(link.anchors[0]) for link in guard.members
        )
        assert source.recover_text(nodes[root.then.to].anchors[0]).endswith(consequence)
        if raw is act:
            connection = nodes[guard.members[-1].to]
            assert isinstance(connection, Any) and len(connection.members) == 3


def test_offence_abetment_keeps_the_counterfactual_separate_from_actual_capacity():
    raw = (
        "63. A person abets an offence who abets either the commission of an offence, "
        "or the commission of an act which would be an offence, if committed by a person "
        "capable by law of committing an offence with the same intention or knowledge as "
        "that of the abettor.\r\n"
        "Explanation 1.—The abetment of the illegal omission of an act may amount to an "
        "offence, although the abettor may not herself be bound to do that act.\r\n"
        "Explanation 2.—To constitute the offence of abetment, it is not necessary that "
        "the act abetted should be committed, or that the effect requisite to constitute "
        "the offence should be caused.\r\n"
        "Illustrations\r\n  (a) An example of an act that was not completed.\r\n"
        "Explanation 3.—It is not necessary that the person abetted should be capable "
        "by law of committing an offence, or that she should have the same guilty intention "
        "or knowledge as that of the abettor, or any guilty intention or knowledge.\r\n"
        "Explanation 4.—The abetment of an offence being an offence, the abetment of such "
        "an abetment is also an offence.\r\n"
        "Explanation 5.—It is not necessary to the commission of the offence of abetment by "
        "conspiracy that the abettor should concert the offence with the person who commits "
        "it. It is sufficient if she engages in the conspiracy in pursuance of which the "
        "offence is committed."
    ).encode()
    result = analyze(raw)
    assert result.illustrations is not None
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    rule, duty, completion, capacity, recursion, conspiracy, enough = (
        nodes[root] for root in artifact.roots
    )
    assert isinstance(rule, Conditional)
    branches = nodes[rule.condition.to]
    assert isinstance(branches, Any)
    actual, counterfactual = (nodes[link.to] for link in branches.members)
    assert source.recover_text(actual.anchors[-1]) == "the commission of an offence"
    assert source.recover_text(counterfactual.anchors[-1]).startswith(
        "if committed by a person capable by law"
    )
    assert isinstance(capacity, Effect)
    assert source.recover_text(capacity.anchors[0]).startswith(
        "It is not necessary that the person abetted should be capable by law"
    )
    for note in (duty, completion, capacity, conspiracy):
        (ref,) = (nodes[link.to] for link in note.references)
        assert ref.target.to == rule.id
    assert isinstance(recursion, Conditional) and isinstance(enough, Conditional)
    assert source.recover_text(enough.condition.anchors[0]).endswith(
        "in pursuance of which the offence is committed"
    )
    (ref,) = (nodes[link.to] for link in nodes[enough.then.to].references)
    assert ref.target.to == conspiracy.id


def test_abetment_explanations_attach_to_their_respective_routes():
    raw = (
        "12.—(1) A person abets the doing of a thing who —\r\n"
        "  (a) instigates any person to do that thing;\r\n"
        "  (b) engages with one or more other person or persons in any conspiracy for the "
        "doing of that thing, if an act or illegal omission takes place in pursuance of that "
        "conspiracy, and in order to the doing of that thing; or\r\n"
        "  (c) intentionally aids, by any act or illegal omission, the doing of that thing.\r\n"
        "(2) A person may abet the doing of a thing despite the existence of facts of which "
        "she is unaware which make the doing of the thing impossible.\r\n"
        "Explanation 1.—A person who, by intentional misrepresentation, or by intentional "
        "concealment of a material fact which she is bound to disclose, voluntarily causes or "
        "procures, or attempts to cause or procure, a thing to be done, is said to instigate "
        "the doing of that thing.\r\n"
        "Illustration\r\n  A makes a representation to B.\r\n"
        "Explanation 2.—Whoever, either prior to or at the time of the commission of an "
        "act, does anything in order to facilitate the commission of that act, and thereby "
        "facilitates the commission thereof, is said to aid the doing of that act."
    ).encode()
    result = analyze(raw)
    assert result.illustrations is not None
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    main, possibility, misrepresentation, facilitation = (
        nodes[root] for root in artifact.roots
    )
    assert isinstance(main, Conditional) and isinstance(possibility, Effect)
    ways = nodes[main.condition.to]
    assert isinstance(ways, Any)
    instigates, conspires, aids = (nodes[link.to] for link in ways.members)
    assert isinstance(conspires, All)
    assert [
        source.recover_text(link.anchors[0]).split()[0] for link in conspires.members
    ] == [
        "engages",
        "if",
        "in",
    ]
    for explanation, way in ((misrepresentation, instigates), (facilitation, aids)):
        assert isinstance(explanation, Conditional)
        effect = nodes[explanation.then.to]
        (link,) = (nodes[ref.to] for ref in effect.references)
        assert link.target.to == way.id
    facilitation_elements = nodes[facilitation.condition.to]
    assert isinstance(facilitation_elements, All)
    assert source.recover_text(facilitation_elements.members[-1].anchors[0]).startswith(
        "thereby facilitates"
    )


def test_territorial_abetment_distinguishes_a_foreign_act_from_foreign_assistance():
    outer = (
        "12A. A person abets an offence within the meaning of this Act who, in North Isles, "
        "abets the commission of any act outside North Isles which would constitute an "
        "offence if committed in North Isles."
    ).encode()
    inner = (
        "12B. A person abets an offence within the meaning of this Act who abets an offence "
        "committed in North Isles notwithstanding that any or all of the acts constituting "
        "the abetment were done outside North Isles."
    ).encode()
    abroad = analyze(outer).validated.artifact
    domestic = analyze(inner).validated.artifact
    assert abroad.status == domestic.status == "interpreted"
    source = abroad.sources[0]
    foreign_nodes = {node.id: node for node in abroad.nodes}
    (foreign_rule,) = (foreign_nodes[root] for root in abroad.roots)
    assert isinstance(foreign_rule, Conditional)
    conditions = foreign_nodes[foreign_rule.condition.to]
    assert isinstance(conditions, All)
    assert [source.recover_text(link.anchors[0]) for link in conditions.members] == [
        "in North Isles",
        "abets the commission of any act outside North Isles",
        "which would constitute an offence if committed in North Isles",
    ]
    source = domestic.sources[0]
    local_nodes = {node.id: node for node in domestic.nodes}
    local_rule, clarification = (local_nodes[root] for root in domestic.roots)
    assert isinstance(local_rule, Conditional) and isinstance(clarification, Effect)
    assert source.recover_text(local_rule.condition.anchors[0]) == (
        "abets an offence committed in North Isles"
    )
    assert source.recover_text(clarification.anchors[0]).startswith(
        "notwithstanding that any or all"
    )
    (ref,) = (local_nodes[link.to] for link in clarification.references)
    assert isinstance(ref, Reference) and ref.target.to == local_rule.id


def test_conspiracy_keeps_the_agreement_and_its_qualifications_distinct():
    raw = (
        "12.—(1) When a person agrees with another person to commit an offence or cause "
        "an offence to be committed, such an agreement is designated a criminal conspiracy.\r\n"
        "(2) A person may be a party to a criminal conspiracy despite the existence of "
        "facts of which she is unaware which make the commission of the offence impossible.\r\n"
        "(3) A person may be a party to a criminal conspiracy even though any other person "
        "who agrees to commit the offence that is the subject of the conspiracy or to cause "
        "that offence to be committed does not intend to carry out that agreement.\r\n"
        "(4) A person may be a party to a criminal conspiracy in North Isles to commit an "
        "offence outside North Isles, which would constitute an offence if committed in North Isles.\r\n"
        "(5) A person may be a party to a criminal conspiracy to commit an offence in North "
        "Isles even though any or all of the acts constituting the criminal conspiracy were "
        "done outside North Isles.\r\n"
        "Explanation.—It is immaterial whether the offence is the ultimate object of such "
        "agreement, or is merely incidental to that object."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    core, impossible, other_party, foreign, domestic, explanation = (
        nodes[root] for root in artifact.roots
    )
    assert isinstance(core, Conditional) and isinstance(foreign, Conditional)
    alternatives = nodes[core.condition.to]
    assert isinstance(alternatives, Any)
    assert [source.recover_text(link.anchors[1]) for link in alternatives.members] == [
        "to commit an offence",
        "cause an offence to be committed",
    ]
    criteria = nodes[foreign.condition.to]
    assert isinstance(criteria, All)
    assert [source.recover_text(link.anchors[0]) for link in criteria.members] == [
        "to commit an offence outside North Isles",
        "which would constitute an offence if committed in North Isles",
    ]
    for qualification in (
        impossible,
        other_party,
        nodes[foreign.then.to],
        domestic,
        explanation,
    ):
        assert isinstance(qualification, Effect)
        (ref,) = (nodes[link.to] for link in qualification.references)
        assert isinstance(ref, Reference) and ref.target.to == core.id
    assert (
        analyze(
            raw.replace(b"if committed in North Isles", b"if committed in South Isles")
        ).validated.artifact.status
        != "interpreted"
    )


def test_public_authority_disclosure_routes_qualify_only_the_directed_act():
    def restriction(actor, authority, concession):
        return (
            "There is no right of private defence against an act which does not cause "
            "the defender to reasonably believe that death or grievous hurt would result, "
            f"if done, or attempted to be done, {actor} a public servant acting in good faith "
            f"under the actual or apparent authority of {authority} office, though that "
            f"{concession} may not be strictly justifiable by law."
        )

    raw = (
        "67.—(1) " + restriction("by", "her", "act") + "\r\n"
        "(2) "
        + restriction("by the direction of", "the public servant’s", "direction")
        + "\r\n"
        "Explanation 1.—A person is not deprived of the right of private defence against "
        "an act done, or attempted to be done, by a public servant, as such, unless she knows, "
        "or has reason to believe, that the person doing the act is such public servant.\r\n"
        "Explanation 2.—A person (X) is not deprived of the right of private defence against "
        "an act done, or attempted to be done, by the direction of a public servant, unless X "
        "knows, or has reason to believe, that the person doing the act (Y) is acting by such "
        "direction; or unless Y states the authority under which Y acts, or, if Y has authority "
        "in writing, unless Y produces such authority, if demanded."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    direct, direct_concession, directed, directed_concession = (
        nodes[root] for root in artifact.roots
    )
    for qualified, concession, route_count in (
        (direct, direct_concession, 2),
        (directed, directed_concession, 4),
    ):
        assert isinstance(qualified, Qualified) and isinstance(concession, Effect)
        rule = nodes[qualified.target.to]
        assert isinstance(rule, Conditional)
        assert "reasonably believe that death or grievous hurt would result" in (
            source.recover_text(rule.condition.anchors[0])
        )
        (clause,) = (nodes[link.to] for link in qualified.modifiers)
        absence = nodes[clause.condition.to]
        assert isinstance(absence, Not)
        pathways = nodes[absence.operand.to]
        assert isinstance(pathways, Any) and len(pathways.members) == route_count
        (reference,) = (nodes[link.to] for link in concession.references)
        assert reference.target.to == qualified.id
        if route_count == 4:
            writing = nodes[pathways.members[-1].to]
            assert isinstance(writing, All)
            assert [
                source.recover_text(link.anchors[0]) for link in writing.members
            ] == [
                "if Y has authority in writing",
                "Y produces such authority, if demanded",
            ]


def test_intoxication_wrongfulness_limitation_applies_to_only_one_defence():
    raw = (
        "61.—(1) Except as provided in this section and in section 62, intoxication "
        "shall not constitute a defence to any criminal charge.\r\n"
        "(2) Intoxication is a defence to any criminal charge if by reason of the "
        "intoxication the person charged, at the time of the act or omission complained "
        "of —\r\n"
        "  (a) did not know what she was doing; or\r\n"
        "  (b) did not know that such act or omission was wrong,\r\n"
        "and the state of intoxication was caused without the knowledge or against the "
        "will of the person charged with the offence.\r\n"
        "(2A) Subsection (2)(b) only applies if the person charged, at the time of the "
        "act or omission complained of, did not know that the act or omission —\r\n"
        "  (a) was wrong by the ordinary standards of reasonable and honest persons; and\r\n"
        "  (b) was wrong as contrary to law.\r\n"
        "(3) Intoxication is a defence to any criminal charge if by reason of the "
        "intoxication the person charged was of unsound mind as determined in accordance "
        "with section 60."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    default, conduct, wrongfulness, unsound = (nodes[root] for root in artifact.roots)
    assert isinstance(default, Qualified) and isinstance(wrongfulness, Qualified)
    assert isinstance(conduct, Conditional) and isinstance(unsound, Conditional)
    rule = nodes[wrongfulness.target.to]
    assert isinstance(rule, Conditional)
    for route in (conduct, rule):
        guard = nodes[route.condition.to]
        assert isinstance(guard, All)
        involuntary = nodes[guard.members[1].to]
        assert isinstance(involuntary, Any)
        assert [
            source.recover_text(nodes[link.to].anchors[1])
            for link in involuntary.members
        ] == ["without the knowledge", "against the will"]
    (restriction,) = (nodes[link.to] for link in wrongfulness.modifiers)
    assert (
        source.recover_text(restriction.anchors[0])
        == "Subsection (2)(b) only applies if"
    )
    negative = nodes[restriction.condition.to]
    assert isinstance(negative, Not)
    eligibility = nodes[negative.operand.to]
    assert "was wrong by the ordinary standards" in source.recover_text(
        eligibility.anchors[1]
    )
    assert source.recover_text(eligibility.anchors[2]) == "was wrong as contrary to law"
    assert "unsound mind" in source.recover_text(unsound.condition.anchors[0])
    assert "against the will" not in source.recover_text(unsound.condition.anchors[0])


def test_property_defence_entry_and_leaving_link_to_the_local_ways():
    raw = (
        "63.—(1) The right of private defence of property extends, under the restrictions "
        "mentioned in sections 15 and 16A, to the voluntary causing of death to the wrongdoer "
        "when the defender reasonably believes that there was a danger to property (either her "
        "own or that of any other person) arising from any of the following descriptions:\r\n"
        "  (a) robbery;\r\n"
        "  (b) house-breaking committed after 8 p.m. and before 6 a.m. and if the wrongdoer —\r\n"
        "    (i) effects her entrance into the house or any part of it in any of the six ways "
        "described in subsection (2); or\r\n"
        "    (ii) being in the house or any part of it for the purpose of committing an offence, "
        "or having committed an offence therein, the wrongdoer leaves the house or any part of "
        "it in any of these six ways;\r\n"
        "  (c) mischief by fire committed on any building, tent, container or vessel, which "
        "building, tent, container or vessel is used as a human dwelling, or as a place for "
        "the custody of property;\r\n"
        "  (d) theft, mischief or house-breaking, under such circumstances where the defender "
        "reasonably believes that death or grievous hurt will be the consequence, if such "
        "right of private defence is not exercised.\r\n"
        "(2) For the purposes of subsection (1)(b), the six ways of entry or leaving by a "
        "wrongdoer are as follows:\r\n"
        "  (a) if the wrongdoer enters or leaves by the first stated route;\r\n"
        "  (b) if the wrongdoer enters or leaves by the second stated route;\r\n"
        "  (c) if the wrongdoer enters or leaves by the third stated route;\r\n"
        "  (d) if the wrongdoer enters or leaves by the fourth stated route;\r\n"
        "  (e) if the wrongdoer enters or leaves by the fifth stated route;\r\n"
        "  (f) if the wrongdoer enters or leaves by the sixth stated route."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    right, definition = (nodes[root] for root in artifact.roots)
    assert isinstance(right, Qualified) and isinstance(definition, Conditional)
    assert isinstance(nodes[definition.condition.to], Any)
    ways = nodes[definition.condition.to]
    assert len(ways.members) == 6
    rule = nodes[right.target.to]
    catalogue = nodes[nodes[rule.condition.to].members[1].to]
    assert isinstance(catalogue, Any) and len(catalogue.members) == 4
    night = nodes[catalogue.members[1].to]
    assert isinstance(night, All)
    assert [source.recover_text(link.anchors[0]) for link in night.members[1:3]] == [
        "after 8 p.m.",
        "before 6 a.m.",
    ]
    branches = nodes[night.members[-1].to]
    assert isinstance(branches, Any)
    entry, leaving = (nodes[link.to] for link in branches.members)
    assert isinstance(leaving, All)
    for route in (entry, nodes[leaving.members[1].to]):
        (ref,) = (nodes[link.to] for link in route.references)
        assert isinstance(ref, Reference) and ref.target.to == ways.id
    lexical_condition = nodes[nodes[catalogue.members[-1].to].members[-1].to]
    assert source.recover_text(lexical_condition.anchors[0]).endswith(
        "if such right of private defence is not exercised"
    )


def test_property_defence_till_events_end_the_right_instead_of_starting_it():
    raw = (
        "60.—(1) The right of private defence of property starts when the defender "
        "reasonably believes that there was a danger to property (either her own or that of "
        "any other person) arising from any act which is an offence falling under the "
        "definition of theft, robbery, mischief or criminal trespass, or which is an "
        "attempt to commit such an offence.\r\n"
        "(2) The right of private defence of property against theft continues till —\r\n"
        "  (a) the offender has effected her retreat with the property;\r\n"
        "  (b) the assistance of a public authority is obtained; or\r\n"
        "  (c) the property has been recovered.\r\n"
        "(3) The right of private defence of property against robbery continues as long as "
        "the offender causes or attempts to cause to any person death or hurt or wrongful "
        "restraint, or as long as the fear of instant death or of instant hurt or of instant "
        "personal restraint continues.\r\n"
        "(4) The right of private defence of property against criminal trespass or mischief "
        "continues as long as the offender continues in the commission of criminal trespass "
        "or mischief.\r\n"
        "(5) The right of private defence of property against house‑breaking continues as "
        "long as such house‑breaking continues."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    starts, theft, robbery, trespass, housebreaking = (
        nodes[root] for root in artifact.roots
    )
    assert isinstance(starts, Conditional) and isinstance(theft, Qualified)
    (end,) = (nodes[link.to] for link in theft.modifiers)
    assert source.recover_text(end.anchors[0]) == "till"
    stops = nodes[end.condition.to]
    assert isinstance(stops, Any)
    assert [source.recover_text(link.anchors[0]) for link in stops.members] == [
        "the offender has effected her retreat with the property",
        "the assistance of a public authority is obtained",
        "the property has been recovered",
    ]
    assert isinstance(robbery, Conditional)
    alternative = nodes[robbery.condition.to]
    assert isinstance(alternative, Any) and len(alternative.members) == 2
    assert all(isinstance(rule, Conditional) for rule in (trespass, housebreaking))
    statements = [
        nodes[theft.target.to],
        *(nodes[rule.then.to] for rule in (robbery, trespass, housebreaking)),
    ]
    for effect in statements:
        (link,) = effect.references
        ref = nodes[link.to]
        assert isinstance(ref, Reference) and ref.target.to == starts.id


@pytest.mark.parametrize(
    ("opening", "limited", "qualification", "recipient"),
    [
        (
            "If the offence is not of any of the descriptions mentioned in section 42",
            "the right of private defence of the body does not extend to the voluntary "
            "causing of death to the assailant",
            "under",
            "assailant",
        ),
        (
            "If the offence, the committing or the attempt to commit of which occasions "
            "the exercise of the right of private defence, is theft, mischief, or criminal "
            "trespass, not of any of the descriptions mentioned in section 42",
            "that right does not extend to the voluntary causing of death",
            "subject to",
            "wrongdoer",
        ),
    ],
)
def test_nonfatal_defence_permission_keeps_both_cited_limits(
    opening, limited, qualification, recipient
):
    raw = (
        f"44. {opening}, {limited}, but does extend, {qualification} the restrictions "
        f"mentioned in sections 30 and 31A, to the voluntary causing to the {recipient} "
        "of any harm other than death."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    excluded, permitted = (nodes[root] for root in artifact.roots)
    assert isinstance(excluded, Conditional) and isinstance(permitted, Qualified)
    nonfatal = nodes[permitted.target.to]
    assert isinstance(nonfatal, Conditional)
    for rule in (excluded, nonfatal):
        condition = nodes[rule.condition.to]
        assert source.recover_text(condition.anchors[0]) == opening
        (dependency,) = (nodes[link.to] for link in condition.references)
        assert dependency.resolution == "outside_selection"
        assert source.recover_text(dependency.anchors[0]) == "section 42"
    (subject_to,) = (nodes[link.to] for link in permitted.modifiers)
    dependency = nodes[subject_to.reference.to]
    assert (
        source.recover_text(dependency.anchors[0])
        == "the restrictions mentioned in sections 30 and 31A"
    )
    assert dependency.resolution == "outside_selection"
    assert source.recover_text(nodes[excluded.then.to].anchors[0]) == limited
    assert source.recover_text(nodes[nonfatal.then.to].anchors[-1]).endswith(
        "of any harm other than death"
    )


@pytest.mark.parametrize("guardian", [True, False])
def test_benefit_proviso_keeps_each_purpose_inside_its_own_exclusion(guardian):
    if guardian:
        lead = (
            "62. Nothing, which is done in good faith for the benefit of a person below 11 "
            "years of age, or of unsound mind, by or by consent, either express or implied, "
            "of the guardian or other person having lawful charge of that person, is an "
            "offence by reason of any harm which it may cause, or be intended by the doer "
            "to cause, or be known by the doer to be likely to cause, to that person:\r\n"
        )
        injury = (
            "the voluntary causing of grievous hurt, or to the attempting to cause grievous "
            "hurt, unless it be for the purpose of preventing death or grievous hurt, "
            "or the curing of any grievous disease or infirmity"
        )
        suffix = ""
    else:
        lead = (
            "64. Nothing is an offence by reason of any harm which it may cause to a person "
            "for whose benefit it is done in good faith, even without that person’s consent, "
            "if the circumstances are such that it is impossible for that person to signify "
            "consent, or if that person is incapable of giving consent, and has no guardian "
            "or other person in lawful charge of her from whom it is possible to obtain "
            "consent in time for the thing to be done with benefit:\r\n"
        )
        injury = (
            "the voluntary causing of hurt, or to the attempting to cause hurt, for any "
            "purpose other than the preventing of death or hurt"
        )
        suffix = (
            "\r\n  Illustrations\r\n    (a) An example.\r\n"
            "    (b) [Deleted by Act 7 of 2010]\r\n"
            "Explanation.—Mere pecuniary benefit is not benefit within the meaning of sections "
            "61, 62 and 64."
        )
    raw = (
        lead + "Provided that this exception shall not extend to —\r\n"
        "  (a) the intentional causing of death, or to the attempting to cause death;\r\n"
        "  (b) the doing of anything which the person doing it knows to be likely to "
        "cause death, for any purpose other than the preventing of death or grievous hurt, "
        "or the curing of any grievous disease or infirmity;\r\n"
        f"  (c) {injury};\r\n"
        "  (d) the abetment of any offence, to the committing of which offence it would not extend."
        + suffix
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    rule, *explanations = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Qualified)
    (exception,) = (nodes[link.to] for link in rule.modifiers)
    exclusions = nodes[exception.condition.to]
    assert isinstance(exclusions, Any) and len(exclusions.members) == 4
    risk, hurt = (nodes[branch.to] for branch in exclusions.members[1:3])
    assert isinstance(risk, All) and isinstance(hurt, All)
    risk_purpose, hurt_purpose = (
        nodes[branch.members[1].to] for branch in (risk, hurt)
    )
    assert isinstance(risk_purpose, Not) and isinstance(hurt_purpose, Not)
    assert isinstance(nodes[risk_purpose.operand.to], Any)
    if guardian:
        assert isinstance(nodes[hurt_purpose.operand.to], Any)
        assert source.recover_text(hurt_purpose.anchors[0]).startswith("unless")
        assert not explanations and result.illustrations is None
        selection = prepare_selection(source)
        proposal = RulesExtractor().propose(selection)
        operand = next(
            node for node in proposal.nodes if node.id == hurt_purpose.operand.to
        )
        alternative = operand.model_copy(update={"kind": "all"})
        altered = proposal.model_copy(
            update={
                "nodes": tuple(
                    alternative if node.id == operand.id else node
                    for node in proposal.nodes
                )
            }
        )
        with pytest.raises(CompilerError, match="Qualifier 'unless'"):
            ground_proposal(selection, altered)
    else:
        assert source.recover_text(hurt_purpose.operand.anchors[0]) == (
            "the preventing of death or hurt"
        )
        (meaning,) = explanations
        assert isinstance(meaning, Effect) and result.illustrations is not None
        assert "Deleted by Act 7 of 2010" in result.illustrations.diagram
        assert "Mere pecuniary benefit" in source.recover_text(meaning.anchors[0])
        references = [nodes[link.to] for link in meaning.references]
        assert [ref.resolution for ref in references] == [
            "outside_selection",
            "outside_selection",
            "local",
        ]
        assert references[-1].target.to == rule.id
        unproven = raw.replace(b"[Deleted by Act 7 of 2010]", b"[Editor's note]")
        assert analyze(unproven).validated.artifact.status == "unsupported"


def _general_consent_text() -> bytes:
    return (
        "44. A consent is not such a consent as is intended by any section of this Act —\n"
        "  (a) if the consent is given by a person —\n"
        "    (i) under fear of injury or wrongful restraint to the person or to some other person; or\n"
        "    (ii) under a misconception of fact,\n"
        "  and the person doing the act knows, or has reason to believe, that the consent "
        "was given in consequence of such fear or misconception;\n"
        "  (b) if the consent is given by a person who, from unsoundness of mind, mental "
        "incapacity, intoxication, or the influence of any drug or other substance, is "
        "unable to understand the nature and consequence of that to which she gives her consent; or\n"
        "  (c) unless the contrary appears from the context, if the consent is given by "
        "a person who is below 11 years of age."
    ).encode()


def test_invalidating_consent_keeps_awareness_and_context_on_their_own_routes():
    raw = _general_consent_text()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    fear_or_mistake, incapacity, age = (nodes[root] for root in artifact.roots)
    assert isinstance(fear_or_mistake, Conditional)
    guard = nodes[fear_or_mistake.condition.to]
    assert isinstance(guard, All)
    grounds, awareness = (nodes[link.to] for link in guard.members)
    assert isinstance(grounds, Any) and len(grounds.members) == 2
    assert isinstance(awareness, Any) and len(awareness.members) == 2
    assert [source.recover_text(link.anchors[1]) for link in awareness.members] == [
        "knows",
        "has reason to believe",
    ]
    assert isinstance(incapacity, Conditional)
    incapacity_tests = nodes[incapacity.condition.to]
    assert isinstance(incapacity_tests, Any) and len(incapacity_tests.members) == 4
    assert all(
        "unable to understand" in source.recover_text(link.anchors[-1])
        for link in incapacity_tests.members
    )
    assert isinstance(age, Qualified)
    minor = nodes[age.target.to]
    assert isinstance(minor, Conditional)
    assert source.recover_text(minor.condition.anchors[0]).endswith(
        "below 11 years of age"
    )
    (exception,) = (nodes[link.to] for link in age.modifiers)
    assert (
        source.recover_text(exception.condition.anchors[0])
        == "the contrary appears from the context"
    )

    ambiguous_indent = raw.replace(b"\n  and the person", b"\n    and the person")
    assert analyze(ambiguous_indent).validated.artifact.status != "interpreted"


@pytest.mark.parametrize("specific_first", [False, True])
@pytest.mark.parametrize("captions", [False, True])
def test_consent_limit_requires_matching_citation_and_corroborating_examples(
    specific_first,
    captions,
):
    focused = (
        "61B.—(1) Despite section 44(a)(ii), a consent for the purposes of an act which is "
        "the physical element of a sexual offence is not a consent given by a person under "
        "a misconception of fact only if it is directly related to —\r\n"
        "  (a) the nature of the act, namely that it is not of a sexual nature;\r\n"
        "  (b) the purpose of the act, namely that it is not for a sexual purpose; or\r\n"
        "  (c) the identity of the person doing the act,\r\n"
        "and the person doing the act knows or has reason to believe that the consent "
        "was given in consequence of such misconception.\r\n"
        "(2) In subsection (1) —\r\n"
        "“sexual” has the meaning given by section 17(3);\r\n"
        "“sexual offence” means any offence where the physical element of the offence "
        "under this Code or any other written law involves an act of a sexual nature "
        "and includes but is not limited to any offence under sections 34 to 39."
    ).encode()
    examples = (
        "\r\nIllustrations\r\n"
        "  (a) If C has a misconception about the identity of D, C’s consent is not a valid consent.\r\n"
        "  (b) C has a misconception as to the nature of the act. C’s consent is not a valid consent.\r\n"
        "  (c) C has a misconception about the purpose of the act. C’s consent is not a valid consent.\r\n"
        "  (d) C is mistaken about D’s attributes and not D’s identity. C’s consent is a valid consent."
    ).encode()
    general = _general_consent_text()
    if captions:
        general = (
            "  Consent given under fear or misconception, by person of unsound mind,\r\n"
            "    etc., and by child\r\n"
        ).encode() + general
        focused = b"Consent given under misconception in sexual offences\r\n" + focused
    separator = b"\r\n\r\n"
    parts = (
        (focused + examples, general)
        if specific_first
        else (general, focused + examples)
    )
    raw = separator.join(parts)
    result = analyze(raw)
    artifact = result.validated.artifact
    source = artifact.sources[0]
    assert source.original_bytes() == raw and artifact.status == "interpreted"
    assert result.illustrations is not None
    assert (
        sum(
            node["kind"] == "example"
            for node in result.illustrations.source_map["nodes"]
        )
        == 4
    )
    assert "and by child" not in result.illustrations.diagram
    nodes = {node.id: node for node in artifact.nodes}
    citation = next(
        node
        for node in artifact.nodes
        if isinstance(node, Reference)
        and source.recover_text(node.anchors[0]).startswith("Despite")
    )
    assert citation.resolution == "local" and citation.target is not None
    assert (
        source.recover_text(citation.target.anchors[-1])
        == "under a misconception of fact"
    )
    general_rule = nodes[citation.target.to]
    assert isinstance(general_rule, Conditional)
    qualified = [
        nodes[root] for root in artifact.roots if isinstance(nodes[root], Qualified)
    ]
    narrow, general_limit, _ = qualified
    assert general_limit.target.to == general_rule.id
    assert source.recover_text(general_limit.anchors[0]).startswith(
        "Despite section 44"
    )
    assert source.recover_text(narrow.anchors[0]) == "only if"
    narrowed_rule = nodes[narrow.target.to]
    assert isinstance(narrowed_rule, Conditional)
    assert source.recover_text(narrowed_rule.then.anchors[0]).startswith(
        "A consent is not such a consent"
    )
    for unresolved in (
        focused + examples,
        separator.join((focused, general) if specific_first else (general, focused)),
        raw.replace(b"not a valid consent", b"a valid consent", 1),
        raw.replace(b"44(a)(ii)", b"45(a)(ii)"),
        raw.replace(b"44(a)(ii)", b"44(a)(i)"),
    ):
        assert analyze(unresolved).validated.artifact.status != "interpreted"
    if captions:
        unexpected = raw.replace(b"and by child", b"and an exception applies")
        assert analyze(unexpected).validated.artifact.status != "interpreted"


def _dispersal_explanation_text() -> bytes:
    return (
        "67. Whoever knowingly joins or continues in any assembly of 6 or more persons "
        "likely to cause a disturbance of the public peace, after such assembly has been "
        "lawfully commanded to disperse, shall be punished with imprisonment for a term "
        "which may extend to 2 years, or with fine, or with both.\r\n"
        "Explanation.— If the assembly is an unlawful assembly within the meaning of "
        "section 34, the offender will be punishable under section 37."
    ).encode()


def _sentencing_limit_text() -> bytes:
    return (
        "85A.—(1) Where anything which is an offence is made up of parts, any of which "
        "parts is itself an offence, the person who committed the offence shall not be "
        "punished with the punishment of more than one of such offences unless it is "
        "expressly provided.\r\n"
        "(2) Where —\r\n"
        "  (a) anything is an offence falling within two or more separate definitions "
        "of any law in force for the time being by which offences are defined or punished; or\r\n"
        "  (b) several acts, of which one or more than one would by itself or themselves "
        "constitute an offence, constitute when combined a different offence,\r\n"
        "the person who committed the offence shall not be punished with a more severe "
        "punishment than the court which tries her could award for any one of such offences.\r\n"
        "Illustrations\r\n"
        "  (a) If both allegations relate to one act, C considers the sentencing limit."
    ).encode()


@pytest.mark.parametrize("limit_first", [False, True])
def test_sentencing_limits_remain_conditional_with_offence_context(limit_first):
    offence, limit = _dispersal_explanation_text(), _sentencing_limit_text()
    assert analyze(limit).validated.artifact.status == "interpreted"
    raw = b"\r\n\r\n".join((limit, offence) if limit_first else (offence, limit))
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "partial" and artifact.sources[0].original_bytes() == raw
    assert result.illustrations is not None
    nodes = {node.id: node for node in artifact.nodes}
    case, reference, issue, qualified, cap = (nodes[key] for key in artifact.roots)
    assert isinstance(case, Conditional) and isinstance(reference, Conditional)
    assert isinstance(issue, Issue) and isinstance(qualified, Qualified)
    assert isinstance(cap, Conditional)
    predicates = nodes[cap.condition.to]
    assert isinstance(predicates, Any) and len(predicates.members) == 2
    penalty = nodes[cap.then.to]
    assert isinstance(penalty, Effect) and penalty.mode == "prohibit"
    (link,) = [
        edge
        for edge in result.source_map["edges"]
        if edge["kind"] == "sentencing_context"
    ]
    assert (link["source"], link["target"]) == (f"n_{issue.id}", f"n_{cap.id}")
    assert "sentencing limit if applicable" in result.diagram
    assert not any(
        e["kind"] == "sentencing_context" for e in analyze(offence).source_map["edges"]
    )
    other = "68.\u00a0A contract applies unless the agreement is cancelled in a specified manner.".encode()
    raw = b"\r\n\r\n".join((limit, other) if limit_first else (other, limit))
    fallback = analyze(raw)
    model = fallback.validated.artifact
    assert model.status == "partial" and model.sources[0].original_bytes() == raw
    (unavailable,) = [node for node in model.nodes if isinstance(node, Issue)]
    assert unavailable.status == "unsupported"
    assert model.sources[0].recover_bytes(unavailable.anchors[0]) == other
    assert any(
        isinstance(node, Effect) and node.mode == "prohibit" for node in model.nodes
    )
    assert not any(
        edge["kind"] == "sentencing_context" for edge in fallback.source_map["edges"]
    )


def _cited_dispersal_text() -> bytes:
    return (
        b"37. Whoever joins or continues in an unlawful assembly, knowing that such "
        b"unlawful assembly has been commanded in the manner prescribed by law to "
        b"disperse, shall be punished with imprisonment for a term which may extend "
        b"to 3 years, or with fine, or with both."
    )


@pytest.mark.parametrize("referral_first", [True, False])
def test_dispersal_explanation_links_only_to_the_exact_cited_provision(referral_first):
    general, referred = _dispersal_explanation_text(), _cited_dispersal_text()
    raw = b"\r\n\r\n".join(
        (general, referred) if referral_first else (referred, general)
    )
    model = analyze(raw).validated.artifact
    assert model.status == "partial" and model.sources[0].original_bytes() == raw
    source = model.sources[0]
    nodes = {node.id: node for node in model.nodes}
    citation = next(
        node
        for node in model.nodes
        if isinstance(node, Reference)
        and source.recover_text(node.anchors[0]) == "section 37"
    )
    assert citation.resolution == "local" and citation.target
    target = nodes[citation.target.to]
    assert isinstance(target, Conditional)
    assert (
        "knowing that such unlawful assembly has been commanded"
        in source.recover_text(target.condition.anchors[-1])
    )
    assert "3 years" in source.recover_text(target.then.anchors[0])
    assert any(isinstance(node, Issue) for node in model.nodes)
    wrong = analyze(raw.replace(b"37. Whoever", b"38. Whoever")).validated.artifact
    assert wrong.status == "partial"
    assert not any(
        isinstance(node, Reference) and node.resolution == "local"
        for node in wrong.nodes
    )


@pytest.mark.parametrize("order", tuple(permutations(range(3))))
def test_dispersal_citation_and_sentencing_limit_compose(order):
    sections = (
        _dispersal_explanation_text(),
        _cited_dispersal_text(),
        _sentencing_limit_text(),
    )
    raw = b"\r\n\r\n".join(sections[i] for i in order)
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "partial" and artifact.sources[0].original_bytes() == raw
    mapping = result.source_map
    (citation,) = [edge for edge in mapping["edges"] if edge["kind"] == "refers_to"]
    (limit,) = [
        edge for edge in mapping["edges"] if edge["kind"] == "sentencing_context"
    ]
    assert [raw[span["start"] : span["end"]] for span in citation["anchors"]] == [
        b"section 37",
        sections[1].split(b"37. ", 1)[1],
    ]
    assert (
        b"more severe punishment"
        in raw[limit["anchors"][0]["start"] : limit["anchors"][0]["end"]]
    )
    assert any(
        edge["kind"] == "scope_note" and edge["target"] == limit["source"]
        for edge in mapping["edges"]
    )
    assert result.illustrations is not None
    assert (
        sum(n["kind"] == "example" for n in result.illustrations.source_map["nodes"])
        == 1
    )


def _unlawful_assembly_definition_text() -> bytes:
    return (
        "34. An assembly of 6 or more persons is designated an “unlawful assembly”, "
        "if the common object of the persons composing that assembly is —\r\n"
        "  (a) to resist the execution of any legal process; or\r\n"
        "  (b) to commit an offence.\r\n"
        "Explanation.— An assembly which was not unlawful when it assembled may "
        "subsequently become an unlawful assembly."
    ).encode()


def test_dispersal_explanation_links_definition_and_punishment_separately():
    definition = _unlawful_assembly_definition_text()
    punishment = _cited_dispersal_text()
    raw = b"\r\n\r\n".join(
        (
            punishment,
            _sentencing_limit_text(),
            definition,
            _dispersal_explanation_text(),
        )
    )
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "partial" and artifact.sources[0].original_bytes() == raw
    source = artifact.sources[0]
    citations = {
        source.recover_text(node.anchors[0]): node.target
        for node in artifact.nodes
        if isinstance(node, Reference) and node.target
    }
    assert source.recover_bytes(citations["section 34"].anchors[-1]) == definition[4:]
    assert source.recover_bytes(citations["section 37"].anchors[-1]) == punishment[4:]
    assert citations["section 34"].to != citations["section 37"].to
    assert "sentencing limit if applicable" in result.diagram

    without_punishment = analyze(definition + b"\n\n" + _dispersal_explanation_text())
    n = without_punishment.validated.artifact
    refs = {
        n.sources[0].recover_text(node.anchors[0]): node
        for node in n.nodes
        if isinstance(node, Reference)
    }
    assert refs["section 34"].resolution == "local"
    assert refs["section 37"].resolution == "outside_selection"


@pytest.mark.parametrize("bad_piece", ["heading", "wording", "sentencing"])
def test_dispersal_context_keeps_supported_provisions_with_a_bad_companion(bad_piece):
    offence, punishment = _dispersal_explanation_text(), _cited_dispersal_text()
    definition, limit = _unlawful_assembly_definition_text(), _sentencing_limit_text()
    if bad_piece == "heading":
        punishment = punishment.replace(b"37.", b"38.", 1)
    elif bad_piece == "wording":
        punishment = punishment.replace(b"knowing that", b"even when unaware that")
    else:
        limit = limit.replace(b"more severe punishment", b"more severe restraint")
    raw = b"\r\n\r\n".join((offence, limit, punishment, definition))
    result = analyze(raw)
    model = result.validated.artifact
    assert model.status == "partial" and model.sources[0].original_bytes() == raw
    source = model.sources[0]
    refs = {
        source.recover_text(node.anchors[0]): node
        for node in model.nodes
        if isinstance(node, Reference)
    }
    assert refs["section 34"].resolution == "local"
    assert refs["section 37"].resolution == (
        "local" if bad_piece == "sentencing" else "outside_selection"
    )
    (unsupported,) = [
        node
        for node in model.nodes
        if isinstance(node, Issue) and node.status == "unsupported"
    ]
    expected = (
        limit.split(b"\r\nIllustrations")[0]
        if bad_piece == "sentencing"
        else punishment
    )
    assert source.recover_bytes(unsupported.anchors[0]) == expected
    assert any(
        edge["kind"] == "sentencing_context" for edge in result.source_map["edges"]
    ) == (bad_piece != "sentencing")


def test_harm_and_risk_consent_protect_different_reasons_under_shared_limits():
    raw = (
        "61. Nothing, which is not intended to cause death or grievous hurt, and which "
        "is not known by the doer to be likely to cause death or grievous hurt, is an "
        "offence by reason of any harm which it may cause, or be intended by the doer "
        "to cause, to any person above 21\u00a0years of age, who has given consent, whether "
        "express or implied, to suffer that harm; or by reason of any harm which it may "
        "be known by the doer to be likely to cause to any such person who has consented "
        "to take the risk of that harm."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    branches = [nodes[root] for root in artifact.roots]
    for rule, scope, reason in zip(
        branches,
        ("to suffer that harm", "to take the risk of that harm"),
        (
            "be intended by the doer to cause",
            "be known by the doer to be likely to cause",
        ),
        strict=True,
    ):
        assert isinstance(rule, Conditional)
        guard = nodes[rule.condition.to]
        assert isinstance(guard, All)
        words = [source.recover_text(link.anchors[0]) for link in guard.members]
        assert words[0].startswith("which is not intended")
        assert words[1].startswith("which is not known")
        assert words[2] == "to any person above 21\u00a0years of age"
        assert words[3].endswith(scope)
        effect = nodes[rule.then.to]
        assert isinstance(effect, Effect) and effect.mode == "state"
        assert source.recover_text(effect.anchors[-1]).endswith(reason)


def test_accident_defence_has_a_separate_prosecution_burden_and_shared_definition():
    safeguards = (
        "by accident or misfortune in the doing of a lawful act in a lawful manner, "
        "by lawful means, and with proper care and caution"
    )
    raw = (
        f"61.—(1) Nothing is an offence which is done {safeguards}.\r\n"
        "(2) To avoid doubt, where —\r\n"
        f"  (a) a person alleges any act is done {safeguards}; and\r\n"
        "  (b) the doing of the act allegedly by accident or misfortune may negate "
        "the fault element of the offence that the person is charged with,\r\n"
        "the prosecution must prove the fault element in order to establish liability "
        "under the offence.\r\n"
        "Explanation.—A lawful act in this section is any act which is not an offence "
        "under this Act or any written law and which is not otherwise prohibited by law."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    protection, burden, definition = (nodes[root] for root in artifact.roots)
    assert isinstance(protection, Conditional) and isinstance(burden, Conditional)
    assert isinstance(definition, Definition)
    assert source.recover_text(definition.meaning[0]).endswith(
        "and which is not otherwise prohibited by law"
    )
    defence = nodes[protection.condition.to]
    assert isinstance(defence, All) and len(defence.members) == 5
    assert isinstance(nodes[defence.members[0].to], Any)
    trigger = nodes[burden.condition.to]
    assert isinstance(trigger, All) and len(trigger.members) == 2
    assert "may negate the fault element" in source.recover_text(
        trigger.members[1].anchors[0]
    )
    obligation = nodes[burden.then.to]
    assert isinstance(obligation, Effect) and obligation.mode == "require"
    assert source.recover_text(obligation.anchors[0]).startswith(
        "the prosecution must prove the fault element"
    )
    for condition in (defence.members[1], trigger.members[0]):
        predicate = nodes[condition.to]
        (reference,) = (nodes[ref.to] for ref in predicate.references)
        assert isinstance(reference, Reference) and reference.target.to == definition.id


def test_resulting_mutiny_reserves_the_extra_fine_for_noncapital_finite_sentence():
    raw = (
        "58. Whoever abets the committing of mutiny by an officer or any serviceman "
        "in the Northern Isles Armed Forces or any visiting forces lawfully present "
        "in Northern Isles shall, if mutiny is committed in consequence of that abetment, "
        "be punished with death or with imprisonment for life, or with imprisonment "
        "for a term which may extend to 12 years, and shall, if she is not sentenced to "
        "death or imprisonment for life, also be liable to a fine."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    base, additional = (nodes[root] for root in artifact.roots)
    assert isinstance(base, Conditional) and isinstance(additional, Conditional)
    for rule in (base, additional):
        guard = nodes[rule.condition.to]
        assert isinstance(guard, All)
        assert source.recover_text(guard.members[1].anchors[0]) == (
            "if mutiny is committed in consequence of that abetment"
        )
        assert len(guard.members) == (2 if rule is base else 3)
    sentence = nodes[base.then.to]
    assert isinstance(sentence, Effect) and sentence.mode == "require"
    recovered = source.recover_text(sentence.anchors[-1])
    assert recovered == (
        "be punished with death or with imprisonment for life, or with imprisonment "
        "for a term which may extend to 12 years"
    )
    fine = nodes[additional.then.to]
    assert isinstance(fine, Effect) and fine.mode == "state"
    guard = nodes[additional.condition.to]
    assert source.recover_text(guard.members[-1].anchors[0]) == (
        "if she is not sentenced to death or imprisonment for life"
    )


def test_merchant_vessel_concession_keeps_ignorance_out_of_the_fine_trigger():
    raw = (
        "55. The master or person in charge of a merchant vessel, on board of which "
        "any deserter from the Coastal Armed Forces or any visiting forces lawfully "
        "present in Coastal is concealed, shall, though ignorant of such concealment, "
        "be punished with a fine not exceeding $2,750, if she might have known of such "
        "concealment, but for some neglect of her duty as such master or person in charge, "
        "or but for some want of discipline on board of the vessel."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    fine, concession = (nodes[root] for root in artifact.roots)
    assert isinstance(fine, Conditional)
    guard = nodes[fine.condition.to]
    assert isinstance(guard, All)
    assert "ignorant" not in " ".join(source.recover_text(a) for a in guard.anchors)
    alternatives = nodes[guard.members[-1].to]
    assert isinstance(alternatives, Any)
    assert all(
        source.recover_text(link.anchors[0])
        == "if she might have known of such concealment"
        for link in alternatives.members
    )
    assert isinstance(concession, Effect) and concession.mode == "state"
    (link,) = concession.references
    assert nodes[link.to].target.to == fine.id
    (max_fine,) = artifact.quantities
    assert max_fine.value == 2750 and max_fine.owner == fine.then.to


def test_public_servant_disobedience_keeps_each_relief_purpose_under_its_fault():
    raw = (
        "44. Whoever, being a public servant, knowingly disobeys any direction of the law "
        "as to the way in which she is to conduct herself as such public servant, intending "
        "thereby to save, or knowing it to be likely that she will thereby save, any person "
        "from legal punishment, or subject her to a lesser punishment than that to which she "
        "is liable, or with intent to save, or knowing that she is likely thereby to save, "
        "any property from forfeiture or any charge to which it is liable by law, shall be "
        "punished with imprisonment for a term which may extend to 8\u00a0months, or with "
        "fine, or with both."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = [nodes[id_] for id_ in artifact.roots]
    assert isinstance(root, Conditional)
    guard = nodes[root.condition.to]
    assert isinstance(guard, All)
    _, conduct, purpose = [nodes[link.to] for link in guard.members]
    assert source.recover_text(conduct.anchors[0]).startswith("knowingly disobeys")
    assert isinstance(purpose, Any)
    assert [source.recover_text(link.anchors[0]) for link in purpose.members] == [
        "intending thereby to save",
        "knowing it to be likely that she will thereby save",
        "with intent to save",
        "knowing that she is likely thereby to save",
        "intending thereby to",
        "knowing it to be likely that she will thereby",
    ]
    assert all(
        source.recover_text(link.anchors[-1]).startswith(
            "subject her to a lesser punishment"
        )
        for link in purpose.members[-2:]
    )
    (penalty,) = artifact.penalties
    (maximum,) = artifact.quantities
    assert penalty.choice == "one_or_both" and maximum.value == 8
    assert penalty.owner == maximum.owner == root.then.to


@pytest.mark.parametrize("limit_first", [None, False, True])
def test_attempt_retains_hurt_qualification_across_an_illustration_and_subheading(
    limit_first,
):
    raw = (
        "85A.—(1) Whoever does any act with the intention of causing death and under such "
        "circumstances that if she by that act caused death she would be guilty of murder, "
        "shall be punished with imprisonment for a term which may extend to 13 years, and "
        "shall also be liable to fine; and if hurt is caused to any person by such act, "
        "the offender shall be punished with —\r\n"
        "  (a) imprisonment for life and shall also be liable to caning; or\r\n"
        "  (b) imprisonment for a term which may extend to 19\u00a0years, and shall also "
        "be liable to fine, or to caning or to both.\r\n"
        "  Illustrations\r\n"
        "      (a) A is liable under this section.\r\n"
        "Other offences by convicts\r\n"
        "(2) When any person offending under this section is under sentence of "
        "imprisonment for life, she may, if hurt is caused, be punished with death."
    ).encode()
    if limit_first is not None:
        limit = _sentencing_limit_text()
        raw = b"\r\n\r\n".join((limit, raw) if limit_first else (raw, limit))
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "partial"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    assert result.illustrations is not None
    nodes = {node.id: node for node in artifact.nodes}
    ordinary, injury, special, unresolved, *limits = [
        nodes[root] for root in artifact.roots
    ]
    assert isinstance(ordinary, Conditional) and isinstance(injury, Conditional)
    assert isinstance(special, Conditional) and isinstance(unresolved, Issue)
    assert source.recover_text(unresolved.anchors[0]) == "; and"
    injury_guard = nodes[injury.condition.to]
    assert isinstance(injury_guard, All)
    assert source.recover_text(injury_guard.members[-1].anchors[0]) == (
        "if hurt is caused to any person by such act"
    )
    outcomes = nodes[injury.then.to]
    assert isinstance(outcomes, SanctionGroup) and outcomes.mode == "one_of"
    fixed = nodes[outcomes.members[1].to]
    assert isinstance(fixed, SanctionGroup) and fixed.mode == "all_of"
    extra = nodes[fixed.members[-1].to]
    assert isinstance(extra, SanctionGroup) and extra.mode == "one_or_more"
    discretionary = nodes[special.then.to]
    assert isinstance(discretionary, Effect) and discretionary.mode == "permit"
    assert [source.recover_text(a) for a in discretionary.anchors] == [
        "may",
        "be punished with death",
    ]
    if limit_first is None:
        assert not limits
        opaque = raw.replace(b"Other offences by convicts", b"An unresolved condition")
        assert analyze(opaque).validated.artifact.status == "unsupported"
    else:
        assert len(limits) == 2
        (link,) = [
            edge
            for edge in result.source_map["edges"]
            if edge["kind"] == "sentencing_context"
        ]
        assert link["source"] == f"n_{unresolved.id}"
        assert link["target"] == f"n_{limits[-1].id}"
        (illustration,) = [
            node
            for node in result.illustrations.source_map["nodes"]
            if node["kind"] == "example" and "A is liable" in node["label"]
        ]
        (anchor,) = illustration["anchors"]
        assert (
            b"A is liable under this section." in raw[anchor["start"] : anchor["end"]]
        )


def test_classification_of_an_unintended_death_keeps_the_defence_counterfactual():
    raw = (
        "47.—(1) If a person, by doing anything which she intends or knows to be likely "
        "to cause death, commits culpable homicide by causing the death of any person "
        "whose death she neither intends nor knows herself to be likely to cause, the "
        "culpable homicide committed by the offender is of the description of which it "
        "would have been if she had caused the death of the person whose death she "
        "intended or knew herself to be likely to cause.\r\n"
        "(2) To avoid doubt, in the circumstances mentioned in subsection (1), the "
        "accused person may rely on any defence or exception in law as though the "
        "accused person had caused the death of the person whose death she intended "
        "or knew herself to be likely to cause."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    nodes = {node.id: node for node in artifact.nodes}
    comparison, defence = [nodes[root] for root in artifact.roots]
    assert isinstance(comparison, Conditional) and isinstance(defence, Conditional)
    premises = nodes[comparison.condition.to]
    assert isinstance(premises, All)
    fault, actual = [nodes[item.to] for item in premises.members]
    assert isinstance(fault, Any)
    assert [source.recover_text(link.anchors[2]) for link in fault.members] == [
        "intends",
        "knows to be likely",
    ]
    assert "whose death she neither intends nor knows" in source.recover_text(
        actual.anchors[0]
    )
    (cite,) = [nodes[link.to] for link in nodes[defence.condition.to].references]
    assert isinstance(cite, Reference) and cite.target.to == comparison.id
    relief = nodes[defence.then.to]
    assert isinstance(relief, Effect) and relief.mode == "permit"
    assert "as though" in source.recover_text(relief.anchors[0])


def test_residual_sentence_excludes_the_first_conduct_class_under_the_same_offence():
    raw = (
        "14B. Whoever commits the offence shall\u00a0—\r\n"
        "  (a) if the offence consists of the killing of any person, be punished with death; or\r\n"
        "  (b) in any other case, be punished with imprisonment for life or with "
        "imprisonment for a term which may extend to 14\u00a0years."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    first, residual = [nodes[root] for root in artifact.roots]
    assert isinstance(first, Conditional) and isinstance(residual, Conditional)
    for rule in (first, residual):
        criteria = nodes[rule.condition.to]
        assert isinstance(criteria, All)
        assert (
            source.recover_text(criteria.members[0].anchors[0])
            == "Whoever commits the offence"
        )
    criterion = nodes[nodes[residual.condition.to].members[-1].to]
    assert isinstance(criterion, Not)
    assert source.recover_text(criterion.anchors[0]) == "in any other case"
    assert source.recover_text(criterion.operand.anchors[0]) == (
        "the offence consists of the killing of any person"
    )
    assert source.recover_text(residual.then.anchors[-1]).endswith("14\u00a0years")


@pytest.mark.parametrize("or_gap", [b", or ", b", or\r\n  ", b",\r\n  or "])
def test_compounding_exception_applies_to_each_local_gratification_tier(or_gap):
    raw = (
        "34B. Whoever gives or causes, or offers or agrees to give or cause, any "
        "gratification to any person, or to restore or cause the restoration of any "
        "property to any person, in consideration of that person’s concealing an offence, "
        "or of her screening any person from legal punishment for any offence, or of "
        "her not proceeding against any person for the purpose of bringing them to legal "
        "punishment, shall —\r\n"
        "  (a) if the offence is punishable with death, be punished with imprisonment for "
        "a term which may extend to 8 years, and shall also be liable to fine;\r\n"
        "  (b) if the offence is punishable with imprisonment for life, or with imprisonment "
        "which may extend to 18 years, shall be punished with imprisonment for a term which "
        "may extend to 5 years, and shall also be liable to fine; and\r\n"
        "  (c) if the offence is punishable with imprisonment not extending to 18 years, "
        "shall be punished with imprisonment for a term which may extend to one‑third "
        "part of the longest term of imprisonment provided for that offence, or with fine, "
        "or with both.\r\n"
        "Exceptions.—Sections 34A and 34B do not extend to any case in which the offence "
        "may lawfully be compounded."
    ).encode()
    raw = raw.replace(b", or ", or_gap)
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "partial"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    *rules, withheld = [nodes[root] for root in artifact.roots]
    assert isinstance(withheld, Issue)
    assert " ".join(source.recover_text(withheld.anchors[0]).split()).startswith(
        "or to restore"
    )
    assert len(rules) == 5 and all(isinstance(rule, Qualified) for rule in rules)
    for rule in rules:
        (modifier,) = [nodes[link.to] for link in rule.modifiers]
        test = nodes[modifier.condition.to]
        refs = [nodes[link.to] for link in test.references]
        assert source.recover_text(test.anchors[0]).endswith(
            "may lawfully be compounded"
        )
        assert refs[-2].resolution == "outside_selection"
        assert source.recover_text(refs[-2].anchors[0]) == "Sections 34A"
        assert refs[-1].target.to == rule.target.to
    unnumbered = analyze(raw[len(b"34B. ") :]).validated.artifact
    assert unnumbered.status == "partial"
    assert not any(isinstance(node, Qualified) for node in unnumbered.nodes)


def test_screening_preserves_both_acts_and_the_relative_sentence_dependency():
    raw = (
        "32. Whoever, knowing or having reason to believe that an offence has been committed, "
        "causes any evidence of the commission of that offence to disappear with the intention "
        "of screening the offender from legal punishment, or with that intention gives any "
        "information respecting the offence which she knows or believes to be false, shall —\r\n"
        "  (a) if the offence which she knows or believes to have been committed is punishable "
        "with death, be punished with imprisonment for a term which may extend to 8 years, "
        "and shall also be liable to fine;\r\n"
        "  (b) if the offence is punishable with imprisonment for life or with imprisonment "
        "which may extend to 18\u00a0years, shall be punished with imprisonment for a term which "
        "may extend to 6 years, and shall also be liable to fine; and\r\n"
        "  (c) if the offence is punishable with imprisonment for any term not extending to "
        "18\u00a0years, shall be punished with imprisonment for a term which may extend to "
        "one‑third part of the longest term of the imprisonment provided for the offence, "
        "or with fine, or with both."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    assert len(artifact.roots) == 5
    relative = nodes[artifact.roots[-1]]
    assert isinstance(relative, Conditional)
    tier = nodes[relative.condition.to]
    assert isinstance(tier, All)
    common, scope = (nodes[link.to] for link in tier.members)
    assert source.recover_text(scope.anchors[0]).endswith(
        "not extending to 18\u00a0years"
    )
    assert isinstance(common, All)
    knowledge_of_offence, alternatives = (nodes[link.to] for link in common.members)
    assert isinstance(knowledge_of_offence, Any) and isinstance(alternatives, Any)
    removal, report = (nodes[link.to] for link in alternatives.members)
    assert isinstance(removal, All) and isinstance(report, All)
    purpose = nodes[report.members[0].to]
    (ref,) = (nodes[link.to] for link in purpose.references)
    assert ref.target.to == removal.members[-1].to
    assert isinstance(nodes[report.members[-1].to], Any)
    effect = nodes[relative.then.to]
    assert isinstance(effect, Effect)
    (ref,) = (nodes[link.to] for link in effect.references)
    assert ref.resolution == "outside_selection"
    assert (
        source.recover_text(ref.anchors[0])
        == "the longest term of the imprisonment provided for the offence"
    )
    assert "one‑third part" in source.recover_text(effect.anchors[0])


def test_harbouring_preserves_awareness_timing_and_alternative_purposes():
    raw = (
        "34. Whoever, knowing or having reason to believe that any persons are about to "
        "commit or have recently committed burglary or aggravated burglary, harbours them "
        "or any of them with the intention of facilitating the commission of such burglary "
        "or aggravated burglary or of screening them or any of them from punishment, shall "
        "be punished with imprisonment for a term which may extend to 6\u00a0years, and shall "
        "also be liable to fine.\r\n"
        "Explanation.— For the purpose of this section it is immaterial whether the burglary "
        "or aggravated burglary is intended to be committed or has been committed within or "
        "without North Isles."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    custody, fine, territory = [nodes[root] for root in artifact.roots]
    assert isinstance(territory, Effect)
    assert {nodes[ref.to].target.to for ref in territory.references} == {
        custody.id,
        fine.id,
    }
    for rule in (custody, fine):
        assert isinstance(rule, Conditional)
        guard = nodes[rule.condition.to]
        assert isinstance(guard, All)
        awareness, _, purpose = [nodes[link.to] for link in guard.members]
        assert isinstance(awareness, Any) and isinstance(purpose, Any)
        assert {
            tuple(source.recover_text(a) for a in link.anchors[::2])
            for link in awareness.members
        } == {
            (basis, timing)
            for basis in ("knowing", "having reason to believe")
            for timing in ("are about to commit", "have recently committed")
        }
        assert [
            source.recover_text(link.anchors[-1]).split()[1] for link in purpose.members
        ] == ["facilitating", "screening"]
    incompatible = raw.replace(
        b"the burglary or aggravated burglary", b"the theft or aggravated theft"
    )
    assert analyze(incompatible).validated.artifact.status != "interpreted"


def test_custody_authority_links_offence_and_conviction_to_their_own_clauses():
    raw = (
        "30A.—(1) Whoever, being in an office that gives her legal authority to commit "
        "persons for trial or to confinement, or to keep persons in confinement —\r\n"
        "  (a) corruptly or with intent to cause injury to any person, commits the person "
        "or any other person for trial or to confinement, or keeps the person or any other "
        "person in confinement, in the exercise of that authority; and\r\n"
        "  (b) knowing that in doing so she is acting contrary to law,\r\n"
        "shall be guilty of an offence.\r\n"
        "(2) Any person convicted of an offence under subsection (1) shall be punished "
        "with imprisonment for a term that may extend to 13\u00a0months, or with fine, or with both."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    offence, sentence = [nodes[root] for root in artifact.roots]
    assert isinstance(offence, Conditional) and isinstance(sentence, Conditional)
    guard = nodes[offence.condition.to]
    assert isinstance(guard, All)
    powers, action, exercise, fault, knowledge = [
        nodes[link.to] for link in guard.members
    ]
    for element, count in ((powers, 3), (action, 3), (fault, 2)):
        assert isinstance(element, Any) and len(element.members) == count
    assert source.recover_text(knowledge.anchors[0]).endswith("acting contrary to law")
    (exercise_ref,) = [nodes[ref.to] for ref in exercise.references]
    (conviction_ref,) = [
        nodes[ref.to] for ref in nodes[sentence.condition.to].references
    ]
    assert (
        exercise_ref.target.to == powers.id and conviction_ref.target.to == offence.id
    )
    assert source.recover_text(sentence.then.anchors[0]).endswith(
        "or with fine, or with both"
    )
    (quantity,) = artifact.quantities
    assert quantity.value == 13 and quantity.owner == sentence.then.to
    (penalty,) = artifact.penalties
    assert penalty.owner == quantity.owner and penalty.choice == "one_or_both"
    imprisonment, fine = penalty.sanctions
    assert imprisonment.quantity_anchor == quantity.anchor and fine.kind == "fine"


def test_residual_resistance_keeps_separate_targets_and_marks_unclear_fault_scope():
    raw = (
        "19D. Whoever, in any case not provided for in section 7 or 9A, or in any other "
        "law for the time being in force, intentionally offers any resistance or illegal "
        "obstruction to the lawful apprehension of herself or of any other person, or "
        "escapes or attempts to escape from any custody in which she is lawfully detained, "
        "or rescues or attempts to rescue any other person from any custody in which that "
        "person is lawfully detained, shall be punished with imprisonment for a term "
        "which may extend to 11\u00a0months, or with fine, or with both."
    ).encode()
    result = analyze(raw)
    artifact = enrich(result.validated.artifact)
    assert artifact.status == "partial"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    by_id = {node.id: node for node in artifact.nodes}
    rule, escape, rescue = [by_id[root] for root in artifact.roots]
    assert isinstance(rule, Conditional)
    assert isinstance(escape, Issue) and isinstance(rescue, Issue)
    assert source.recover_text(escape.anchors[0]).startswith("or escapes")
    assert source.recover_text(rescue.anchors[0]).startswith("or rescues")
    notes = [
        edge for edge in result.source_map["edges"] if edge["kind"] == "scope_note"
    ]
    branches = [
        edge
        for edge in result.source_map["edges"]
        if edge["kind"] == "unresolved_alternative"
    ]
    assert [(edge["source"], edge["ast_id"], edge["anchors"]) for edge in branches] == [
        (f"n_{rule.id}", issue.id, [issue.anchors[0].model_dump(mode="json")])
        for issue in (escape, rescue)
    ]
    assert notes == [
        {
            "id": f"e_{issue.id}_note",
            "ast_id": issue.id,
            "source": branch["target"],
            "target": f"n_{issue.id}",
            "kind": "scope_note",
            "anchors": branch["anchors"],
        }
        for issue, branch in zip((escape, rescue), branches, strict=True)
    ]
    assert all(
        f'{note["id"]}@-.-|"scope unresolved"|' in result.diagram for note in notes
    )
    guard = by_id[rule.condition.to]
    assert isinstance(guard, All)
    scope, routes = [by_id[link.to] for link in guard.members]
    assert len(scope.references) == 2
    assert isinstance(routes, Any)
    assert [
        {source.recover_text(member.anchors[-1]) for member in by_id[link.to].members}
        for link in routes.members
    ] == [{"of herself"}, {"of any other person"}]
    (penalty,) = artifact.penalties
    assert penalty.owner == rule.then.to and penalty.choice == "one_or_both"

    for route, completed, custody in (
        (b"escape", b"escapes", "from any custody in which she is lawfully detained"),
        (
            b"rescue",
            b"rescues",
            "any other person from any custody in which that person is lawfully detained",
        ),
    ):
        attempt = b"attempts to " + route
        phrase = completed + b" or " + attempt
        one = raw.replace(phrase, b"intentionally " + phrase)
        both = one.replace(b" or " + attempt, b" or\r\n  intentionally " + attempt)
        assert (
            sum(isinstance(n, Issue) for n in analyze(one).validated.artifact.nodes)
            == 2
        )
        expanded = analyze(both).validated.artifact
        assert expanded.status == "partial"
        assert expanded.sources[0].original_bytes() == both
        expanded_nodes = {n.id: n for n in expanded.nodes}
        rule, issue = (expanded_nodes[root] for root in expanded.roots)
        assert isinstance(rule, Conditional) and isinstance(issue, Issue)
        scope, actions = (
            expanded_nodes[member.to]
            for member in expanded_nodes[rule.condition.to].members
        )
        assert len(scope.references) == 2
        pair = expanded_nodes[actions.members[-1].to]
        alternatives, place = (expanded_nodes[member.to] for member in pair.members)
        recover = expanded.sources[0].recover_text
        assert pair.kind == "all" and alternatives.kind == "any"
        assert recover(place.anchors[0]) == custody
        assert [recover(member.anchors[0]) for member in alternatives.members] == [
            "intentionally " + completed.decode(),
            "intentionally " + attempt.decode(),
        ]


def test_negligent_escape_preserves_the_public_servants_duty_for_each_category():
    raw = (
        "23. Whoever, being a public servant, legally bound as such public servant to "
        "keep in confinement any person charged with or convicted of any offence or "
        "lawfully committed to custody, negligently suffers such person to escape from "
        "confinement, shall be punished with imprisonment for a term which may extend "
        "to 6\u00a0months, or with fine, or with both."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    (rule,) = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Conditional)
    test = nodes[rule.condition.to]
    assert isinstance(test, All)
    actor, duty, escape = (nodes[link.to] for link in test.members)
    assert source.recover_text(actor.anchors[0]) == "being a public servant"
    assert source.recover_text(escape.anchors[0]).startswith("negligently suffers")
    assert isinstance(duty, Any)
    alternatives = [nodes[link.to] for link in duty.members]
    assert [
        [source.recover_text(anchor) for anchor in branch.anchors[1:]]
        for branch in alternatives
    ] == [
        ["charged with", "any offence"],
        ["convicted of", "any offence"],
        ["lawfully committed to custody"],
    ]
    assert all(
        source.recover_text(branch.anchors[0]).startswith(
            "legally bound as such public servant"
        )
        for branch in alternatives
    )
    (penalty,) = artifact.penalties
    (quantity,) = artifact.quantities
    assert penalty.owner == quantity.owner == rule.then.to
    assert penalty.choice == "one_or_both" and quantity.value == 6


def test_concealment_keeps_the_alternative_means_and_fault_on_both_sanctions():
    raw = (
        "18. Whoever by any act, or by any illegal omission, conceals the existence of "
        "a design to commit theft, intending by such concealment to facilitate, or knowing "
        "it to be likely that such concealment will facilitate, the commission of such "
        "theft, shall be punished with imprisonment for a term which may extend to "
        "9\u00a0months, and shall also be liable to fine."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    for index, root in enumerate(artifact.roots):
        rule = nodes[root]
        assert isinstance(rule, Conditional)
        guard = nodes[rule.condition.to]
        assert isinstance(guard, All)
        means, concealment, fault = (nodes[link.to] for link in guard.members)
        assert isinstance(means, Any) and isinstance(fault, Any)
        assert [source.recover_text(link.anchors[0]) for link in means.members] == [
            "by any act",
            "by any illegal omission",
        ]
        assert source.recover_text(concealment.anchors[0]).endswith(
            "design to commit theft"
        )
        assert [source.recover_text(link.anchors[0]) for link in fault.members] == [
            "intending by such concealment to facilitate",
            "knowing it to be likely that such concealment will facilitate",
        ]
        assert all(
            source.recover_text(link.anchors[1]) == "the commission of such theft"
            for link in fault.members
        )
        effect = nodes[rule.then.to]
        assert isinstance(effect, Effect)
        assert effect.mode == ("require" if index == 0 else "state")
    assert len(artifact.roots) == 2
    prison = nodes[artifact.roots[0]]
    assert isinstance(prison, Conditional)
    (term,) = artifact.quantities
    assert term.value == 9 and term.owner == prison.then.to


def test_relative_custody_fractions_keep_the_shared_basis_and_fine_choice():
    raw = (
        "19. Whoever, intending to facilitate, or knowing it to be likely that she will "
        "thereby facilitate, the commission of an offence punishable with imprisonment, "
        "voluntarily conceals, by any act or illegal omission, the existence of a design "
        "to commit such offence, or makes any representation which she knows to be false "
        "respecting such design, shall, if the offence is committed, be punished with "
        "imprisonment for a term which may extend to one-half, and if the offence is not "
        "committed, to one-sixth of the longest term provided for that offence; or with "
        "such fine as is provided for the offence, or with both."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    assert not artifact.quantities and not artifact.penalties
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    for root, occurrence, fraction in zip(
        artifact.roots,
        ("if the offence is committed", "if the offence is not committed"),
        ("to one-half", "to one-sixth"),
        strict=True,
    ):
        rule = nodes[root]
        assert isinstance(rule, Conditional)
        guard = nodes[rule.condition.to]
        assert isinstance(guard, All)
        common, branch = (nodes[link.to] for link in guard.members)
        assert isinstance(common, All)
        assert all(isinstance(nodes[part.to], Any) for part in common.members)
        assert source.recover_text(branch.anchors[0]) == occurrence
        effect = nodes[rule.then.to]
        assert isinstance(effect, Effect) and effect.mode == "require"
        assert [source.recover_text(a) for a in effect.anchors][-3:] == [
            fraction,
            "of the longest term provided for that offence",
            "or with such fine as is provided for the offence, or with both",
        ]
        assert [nodes[ref.to].resolution for ref in effect.references] == [
            "outside_selection",
            "outside_selection",
        ]


@pytest.mark.parametrize("separator", ["; ", ";\r\n  "])
def test_intervening_fixed_sentence_requires_explicit_commission(separator):
    raw = (
        "51. Whoever, being a public servant, intending to facilitate, or knowing it "
        "to be likely that she will thereby facilitate, the commission of an offence, "
        "the commission of which it is her duty as such public servant to prevent, "
        "voluntarily conceals, by any act or illegal omission, the existence of a design "
        "to commit such offence, or makes any representation which she knows to be false "
        "respecting such design, shall, if that offence is committed, be punished with "
        "imprisonment for a term which may extend to one-third of the longest term "
        "provided for that offence, or with such fine as is provided for that offence, "
        f"or with both{separator}"
        "or, if that offence is punishable with death or imprisonment for life, "
        "be punished with imprisonment for a term which may extend to 12 years, "
        f"and also be liable to fine{separator}"
        "or, if that offence is not committed, shall be punished with imprisonment for "
        "a term which may extend to one-sixth of the longest term provided for that "
        f"offence, or with such fine as is provided for the offence, or with both{separator}"
        "or, if that offence not committed is punishable with death or imprisonment "
        "for life, be punished with imprisonment for a term which may extend to "
        "4 years, and also be liable to fine."
    ).encode()
    result = analyze(raw)
    assert result.validated.artifact.status == "partial"
    nodes = {node["id"]: node for node in result.source_map["nodes"]}
    (branch,) = [
        edge
        for edge in result.source_map["edges"]
        if edge["kind"] == "unresolved_alternative"
    ]
    assert nodes[branch["source"]]["kind"] == "shared_conditions"
    (span,) = branch["anchors"]
    excerpt = raw[span["start"] : span["end"]]
    assert excerpt.startswith(b"or, if that offence is punishable")
    assert excerpt.endswith(b"and also be liable to fine;")
    assert b"12 years" in excerpt
    (note,) = [
        edge
        for edge in result.source_map["edges"]
        if edge["source"] == branch["target"]
    ]
    assert note["kind"] == "scope_note" and note["anchors"] == branch["anchors"]

    explicit = raw.replace(
        b"if that offence is punishable", b"if that offence committed is punishable"
    )
    artifact = enrich(analyze(explicit).validated.artifact)
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    assert source.original_bytes() == explicit
    ast_nodes = {node.id: node for node in artifact.nodes}
    for quantity, word in zip(
        artifact.quantities, ("committed", "not committed"), strict=True
    ):
        (rule,) = [
            node
            for node in artifact.nodes
            if isinstance(node, Conditional) and node.then.to == quantity.owner
        ]
        guard = ast_nodes[rule.condition.to]
        assert isinstance(guard, All)
        assert source.recover_text(guard.members[-1].anchors[0]).startswith(
            f"if that offence {word} is punishable"
        )
    assert [quantity.value for quantity in artifact.quantities] == [12, 4]


def test_residual_abetment_applies_both_conditions_to_additional_liability():
    raw = (
        "24. Whoever abets the commission of an offence punishable with death or "
        "imprisonment for life shall, if that offence is not committed in consequence of "
        "the abetment, and no express provision is made by this Act or by any other "
        "written law for the punishment of such abetment, be punished with imprisonment "
        "for a term that may extend to 18 years, and shall also be liable to fine or to caning."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    custody, additional = (nodes[root] for root in artifact.roots)
    for rule in (custody, additional):
        assert isinstance(rule, Conditional)
        guard = nodes[rule.condition.to]
        assert isinstance(guard, All)
        _, occurrence, fallback = (nodes[link.to] for link in guard.members)
        assert source.recover_text(occurrence.anchors[0]) == (
            "if that offence is not committed in consequence of the abetment"
        )
        assert [
            source.recover_text(nodes[ref.to].anchors[0]) for ref in fallback.references
        ] == [
            "this Act",
            "any other written law",
        ]
    assert source.recover_text(nodes[custody.then.to].anchors[-1]).endswith("18 years")
    assert artifact.schema_version == "yuho.semantic-ast/v10"
    choice, imprisonment = artifact.penalties
    assert choice.owner == additional.then.to and choice.choice == "one_of"
    assert [value.kind for value in choice.sanctions] == ["fine", "caning"]
    assert imprisonment.owner == custody.then.to and imprisonment.choice == "single"
    (term,) = imprisonment.sanctions
    assert term.kind == "imprisonment"
    assert source.recover_text(term.quantity_anchor) == "may extend to 18 years"
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact
    older = artifact.model_copy(
        update={"schema_version": "yuho.semantic-ast/v6", "penalties": (choice,)}
    )
    assert load_artifact(older.model_dump_json().encode()).artifact == older

    guard = nodes[custody.condition.to]
    alternative = Any.model_validate({**guard.model_dump(), "kind": "any"})
    changed = artifact.model_copy(
        update={
            "nodes": tuple(
                alternative if node.id == guard.id else node for node in artifact.nodes
            )
        }
    )
    assert enrich(changed).penalties == (choice,)
    with pytest.raises(CompilerError, match="Penalty annotations"):
        load_artifact(changed.model_dump_json().encode())


def test_reciprocal_number_readings_share_the_express_context_exception():
    raw = (
        "3. Unless the contrary appears from the context, words importing the plural "
        "number include the singular number and words importing the singular number "
        "include the plural number."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    assert len(artifact.roots) == 2
    for root, (number, included) in zip(
        artifact.roots, (("plural", "singular"), ("singular", "plural")), strict=True
    ):
        statement = nodes[root]
        assert isinstance(statement, Qualified)
        assert source.recover_text(statement.anchors[0]) == "Unless"
        assert source.recover_text(nodes[statement.target.to].anchors[0]) == (
            f"words importing the {number} number include the {included} number"
        )
        (exception,) = (nodes[link.to] for link in statement.modifiers)
        test = nodes[exception.condition.to]
        (context,) = (nodes[link.to] for link in test.references)
        assert context.resolution == "outside_selection"
        assert source.recover_text(context.anchors[0]) == (
            "the contrary appears from the context"
        )


def test_punishment_inventory_does_not_assign_a_sentence_to_an_offence():
    raw = (
        "51. The punishments to which offenders are liable under the provisions of this "
        "Act are —\r\n  (a) imprisonment;\r\n  (b) fine;\r\n  (c) caning.\r\n"
        "  Explanation.—Caning shall be with a rattan."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    assert not artifact.penalties
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    inventory, method = (nodes[root] for root in artifact.roots)
    assert isinstance(inventory, Definition)
    assert [source.recover_text(anchor) for anchor in inventory.meaning] == [
        "imprisonment",
        "fine",
        "caning",
    ]
    assert isinstance(method, Effect) and method.mode == "require"
    (reference,) = (nodes[link.to] for link in method.references)
    assert isinstance(reference, Reference) and reference.target.to == inventory.id
    assert source.recover_text(reference.target.anchors[-1]) == "caning"


def test_intent_and_knowledge_share_the_outcome_and_both_sanctions():
    raw = (
        "7. Whoever commits sabotage by flooding or fire, intending to cause, or knowing "
        "it to be likely that she will thereby cause, damage to any equipment ordinarily "
        "used for navigation or rescue, shall be punished with imprisonment for life, "
        "or with imprisonment for a term which may extend to 12\u00a0years, and shall also "
        "be liable to a fine not exceeding $20,000."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    prison, fine = (nodes[root] for root in artifact.roots)
    for rule in (prison, fine):
        assert isinstance(rule, Conditional)
        criteria = nodes[rule.condition.to]
        assert isinstance(criteria, All)
        conduct, fault = (nodes[member.to] for member in criteria.members)
        (reference,) = (nodes[link.to] for link in conduct.references)
        assert isinstance(reference, Reference)
        assert source.recover_text(reference.anchors[0]) == "sabotage"
        assert reference.resolution == "outside_selection"
        assert isinstance(fault, Any)
        intent, knowledge = (nodes[member.to] for member in fault.members)
        assert intent.anchors[1] == knowledge.anchors[1]
        assert source.recover_text(intent.anchors[1]) == (
            "damage to any equipment ordinarily used for navigation or rescue"
        )
    sentences, additional = artifact.penalties
    assert sentences.owner == prison.then.to and sentences.choice == "one_of"
    assert [item.life for item in sentences.sanctions] == [True, False]
    assert additional.owner == fine.then.to and additional.choice == "single"
    assert [item.kind for item in additional.sanctions] == ["fine"]
    assert nodes[fine.then.to].mode == "state"

    different_actions = raw.replace(b"thereby cause,", b"thereby conceal,")
    assert analyze(different_actions).validated.artifact.status == "ambiguous"
    larger_second_action = raw.replace(b"thereby cause,", b"thereby cause or conceal")
    assert analyze(larger_second_action).validated.artifact.status == "ambiguous"


@pytest.mark.parametrize(
    "citations", ["", " punishable under sections\u00a010A or 11B"]
)
def test_omission_to_report_keeps_knowledge_duty_and_intent_distinct(citations):
    raw = (
        f"82A. Whoever knowing or having reason to believe that an offence{citations} "
        "has been committed intentionally omits to provide any information about that offence "
        "which they are legally bound to provide, shall be punished with imprisonment for a "
        "term which may extend to 3\u00a0months, or with fine, or with both."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    condition = nodes[rule.condition.to]
    assert isinstance(condition, All)
    awareness, duty, intent = condition.members
    choices = nodes[awareness.to]
    assert isinstance(choices, Any)
    assert [
        tuple(source.recover_text(anchor) for anchor in route.anchors)
        for route in choices.members
    ] == [
        (mode, f"that an offence{citations} has been committed")
        for mode in ("knowing", "having reason to believe")
    ]
    assert (
        source.recover_text(duty.anchors[-1])
        == "which they are legally bound to provide"
    )
    assert source.recover_text(intent.anchors[-1]).startswith(
        "intentionally omits to provide"
    )
    references = [
        source.recover_text(node.anchors[0])
        for node in nodes.values()
        if isinstance(node, Reference) and node.resolution == "outside_selection"
    ]
    assert references == (["sections\u00a010A or 11B"] * 2 if citations else []) + [
        "legally bound to provide"
    ]
    (penalty,) = artifact.penalties
    (term,) = artifact.quantities
    assert penalty.choice == "one_or_both"
    assert term.owner == penalty.owner == rule.then.to and term.value == 3
    assert term.unit == "month"
    altered = raw.replace(b"intentionally omits", b"unless notified, omits")
    assert analyze(altered).validated.artifact.status in {"ambiguous", "unsupported"}


def test_false_reporting_composes_a_territorial_definition_without_changing_the_trigger():
    sentence = (
        "Whoever, knowing or having reason to believe that an offence has been committed, "
        "provides any information about that offence which she knows or believes to be false, "
        "shall be punished with imprisonment for a term which may extend to 4 months, "
        "or with fine, or with both."
    )
    raw = (
        sentence
        + "\r\nExplanation. – In sections\u00a012 and 13 and in this section “offence” "
        "includes any act committed outside North Coast which if committed in North Coast "
        "would be punishable under any of the following sections, namely, 6, 7A or 8."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    operative, extension = (nodes[root] for root in artifact.roots)
    assert isinstance(operative, Conditional) and isinstance(extension, Conditional)
    assert source.recover_text(operative.anchors[0]) == sentence
    assert all(
        "North Coast" not in source.recover_text(anchor)
        for anchor in operative.condition.anchors
    )
    condition = nodes[extension.condition.to]
    assert isinstance(condition, All)
    foreign, hypothetical = condition.members
    assert (
        source.recover_text(foreign.anchors[0])
        == "any act committed outside North Coast"
    )
    assert source.recover_text(hypothetical.anchors[0]).startswith(
        "if committed in North Coast would be punishable"
    )
    (listed,) = (nodes[link.to] for link in nodes[hypothetical.to].references)
    assert isinstance(listed, Reference) and listed.resolution == "outside_selection"
    assert source.recover_text(listed.anchors[0]).endswith("namely, 6, 7A or 8")
    definition = nodes[extension.then.to]
    assert isinstance(definition, Definition) and definition.mode == "includes"
    outside, here = (nodes[link.to] for link in definition.references)
    assert isinstance(outside, Reference) and outside.resolution == "outside_selection"
    assert source.recover_text(outside.anchors[0]) == "sections\u00a012 and 13"
    assert isinstance(here, Reference) and here.resolution == "local"
    assert here.target.to == operative.id
    assert source.recover_text(here.target.anchors[-1]) == (
        "that an offence has been committed"
    )
    altered = raw.replace(
        b"if committed in North Coast", b"if committed in South Coast"
    )
    assert analyze(altered).validated.artifact.status in {"ambiguous", "unsupported"}


@pytest.mark.parametrize(
    ("actor", "employment", "scope", "laws"),
    [
        (
            "public servant",
            "when acting or purporting to act in the course of their employment, ",
            "the law in force in North Coast",
            ["the law in force in North Coast"],
        ),
        (
            "person",
            "",
            "Chapter\u00a05A (Public order) or Chapter 7B (Licensing)",
            ["Chapter\u00a05A (Public order)", "Chapter 7B (Licensing)"],
        ),
    ],
)
def test_local_deeming_keeps_actual_and_hypothetical_territory_distinct(
    actor, employment, scope, laws
):
    raw = (
        f"12B. Every {actor} who, being a citizen or a permanent resident of North Coast, "
        f"{employment}commits an act or omission outside North Coast that if committed in "
        f"North Coast would constitute an offence under {scope}, is deemed to have committed "
        "that act or omission in North Coast."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, All)
    subject, status, *context, conduct, hypothetical = guard.members
    assert source.recover_text(subject.anchors[0]) == f"Every {actor}"
    residence = nodes[status.to]
    assert isinstance(residence, Any)
    assert [source.recover_text(link.anchors[0]) for link in residence.members] == [
        "a citizen",
        "a permanent resident",
    ]
    assert [source.recover_text(link.anchors[0]) for link in context] == (
        [employment.removesuffix(", ")] if employment else []
    )
    assert (
        source.recover_text(conduct.anchors[0])
        == "commits an act or omission outside North Coast"
    )
    assert source.recover_text(hypothetical.anchors[0]).startswith(
        "if committed in North Coast would constitute an offence"
    )
    assert [
        source.recover_text(node.anchors[0])
        for node in nodes.values()
        if isinstance(node, Reference) and node.resolution == "outside_selection"
    ] == laws
    consequence = nodes[rule.then.to]
    assert isinstance(consequence, Effect) and consequence.mode == "state"
    assert source.recover_text(consequence.anchors[0]) == (
        "is deemed to have committed that act or omission in North Coast"
    )
    altered = raw.replace(
        b"if committed in North Coast", b"if committed in South Coast"
    )
    assert analyze(altered).validated.artifact.status in {"ambiguous", "unsupported"}


def test_foreign_trial_rule_presupposes_authority_to_try_the_offence():
    raw = (
        "Any person liable by law to be tried for an offence committed beyond the limits "
        "of North Coast, shall be dealt with according to the provisions of this Act for any "
        "act committed beyond North Coast, in the same manner as if such act had been committed "
        "within North Coast."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, All)
    assert [source.recover_text(link.anchors[0]) for link in guard.members] == [
        "Any person liable by law to be tried",
        "for an offence committed beyond the limits of North Coast",
    ]
    effect = nodes[rule.then.to]
    assert isinstance(effect, Effect) and effect.mode == "require"
    assert source.recover_text(effect.anchors[0]).endswith(
        "as if such act had been committed within North Coast"
    )
    assert [
        source.recover_text(node.anchors[0])
        for node in nodes.values()
        if isinstance(node, Reference) and node.resolution == "outside_selection"
    ] == ["liable by law to be tried", "this Act"]


@pytest.mark.parametrize(
    "scope", ["this Code", "Chapters\u00a02 and 3A", "sections 9, 10 and 11"]
)
def test_shared_definition_scope_preserves_each_term_and_a_local_exclusion(scope):
    raw = (
        f"8A. In {scope} —\r\n"
        "“protected record” means a café register;\r\n"
        "“filing” includes a record delivered by electronic or other means, "
        "except protected record."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    record, qualified = (nodes[root] for root in artifact.roots)
    assert isinstance(record, Definition) and isinstance(qualified, Qualified)
    filing = nodes[qualified.target.to]
    assert isinstance(filing, Definition)
    assert [node.mode for node in (record, filing)] == ["means", "includes"]
    assert source.recover_text(record.term[0]) == "“protected record”"
    assert source.recover_text(record.meaning[0]) == "a café register"
    assert source.recover_text(filing.term[0]) == "“filing”"
    assert (
        source.recover_text(filing.meaning[0])
        == "a record delivered by electronic or other means"
    )
    for definition in (record, filing):
        (authority,) = (nodes[link.to] for link in definition.references)
        assert (
            isinstance(authority, Reference)
            and authority.resolution == "outside_selection"
        )
        assert source.recover_text(authority.anchors[0]) == scope
    (local,) = (
        node
        for node in nodes.values()
        if isinstance(node, Reference) and node.resolution == "local"
    )
    assert local.target.to == record.id
    assert [source.recover_text(a) for a in local.target.anchors] == [
        "protected record",
        "“protected record”",
    ]
    altered = raw.replace(
        b"except protected record.", b"except protected record or notices."
    )
    assert analyze(altered).validated.artifact.status in {"ambiguous", "unsupported"}


def test_membership_retains_joining_and_flags_intent_scope_for_continuing():
    raw = (
        "32A. Whoever, being aware of facts that make any group a prohibited group, "
        "intentionally joins that group, or continues in it, is said to be a member of a prohibited group."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "partial"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    rule, issue = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Conditional) and isinstance(issue, Issue)
    assert source.recover_text(issue.anchors[0]) == "or continues in it"
    assert issue.status == "ambiguous" and "intentionally" in issue.reason
    guard = nodes[rule.condition.to]
    assert isinstance(guard, All)
    assert [source.recover_text(link.anchors[0]) for link in guard.members] == [
        "being aware of facts that make any group a prohibited group",
        "intentionally joins that group",
    ]
    explicit = raw.replace(b"or continues", b"or intentionally continues")
    resolved = analyze(explicit).validated.artifact
    assert resolved.status == "interpreted"
    nodes = {node.id: node for node in resolved.nodes}
    (rule_id,) = resolved.roots
    rule = nodes[rule_id]
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, All)
    either = nodes[guard.members[1].to]
    assert isinstance(either, Any)
    assert [
        resolved.sources[0].recover_text(link.anchors[0]) for link in either.members
    ] == [
        "intentionally joins that group",
        "or intentionally continues in it",
    ]


def test_repeated_sale_qualification_grounds_each_route():
    raw = (
        "76. Whoever, knowing any drug or medical preparation to have been adulterated "
        "in such a manner as to lessen its efficacy, to change its operation, or to render "
        "it noxious, sells the same as unadulterated, or offers or exposes it for sale as "
        "unadulterated, or issues it from any dispensary for medicinal purposes as "
        "unadulterated, or causes it to be used for medicinal purposes by any person "
        "not knowing of the adulteration, shall be punished with imprisonment for a "
        "term which may extend to 4 years, or with fine, or with both."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    (rule_id,) = artifact.roots
    rule = nodes[rule_id]
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, All)
    alternatives = nodes[guard.members[1].to]
    assert isinstance(alternatives, Any) and len(alternatives.members) == 4
    assert [
        source.recover_text(item.anchors[0]) for item in alternatives.members[:2]
    ] == [
        "sells the same as unadulterated",
        "offers or exposes it for sale as unadulterated",
    ]
    mixed = raw.replace(b"sells the same as unadulterated", b"sells the same")
    assert analyze(mixed).validated.artifact.status != "interpreted"
    ambiguous = mixed.replace(
        b"exposes it for sale as unadulterated", b"exposes it for sale"
    )
    result = analyze(ambiguous)
    assert result.validated.artifact.status == "partial"
    mapping = result.source_map
    nodes = {node["id"]: node for node in mapping["nodes"]}
    (route,) = [
        edge for edge in mapping["edges"] if edge["kind"] == "unresolved_alternative"
    ]
    assert nodes[route["source"]]["kind"] == "any"
    assert (
        nodes[route["target"]]["label"]
        == "sells the same, or offers or exposes it for sale"
    )
    (note,) = [edge for edge in mapping["edges"] if edge["source"] == route["target"]]
    assert note["kind"] == "scope_note"
    qualifier, alternative = nodes[note["target"]]["anchors"]
    assert ambiguous[qualifier["start"] : qualifier["end"]] == b"as unadulterated"
    assert qualifier["start"] > alternative["end"]


def test_injury_classification_keeps_the_explanation_an_independent_route():
    raw = (
        "Whoever causes physical pain, illness, or infirmity to any person is said to cause injury.\r\n"
        "Explanation. – A person is said to cause injury if she causes another person to be unconscious."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    rule, explanation = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Conditional) and isinstance(explanation, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, Any)
    assert [source.recover_text(link.anchors[1]) for link in guard.members] == [
        "physical pain",
        "illness",
        "infirmity",
    ]
    assert source.recover_text(explanation.condition.anchors[0]) == (
        "if she causes another person to be unconscious"
    )
    assert source.recover_text(explanation.then.anchors[0]) == (
        "A person is said to cause injury"
    )


def test_classification_keeps_the_number_and_causal_conduct_cumulative():
    raw = (
        "Where 4 or more people disturb the public peace by fighting in a public place, "
        'they are said to "commit a public disturbance".'
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, All)
    assert [source.recover_text(link.anchors[0]) for link in guard.members] == [
        "4 or more people",
        "disturb the public peace by fighting in a public place",
    ]
    altered = raw.replace(b"in a public place,", b"in a public place except in a park,")
    assert analyze(altered).validated.artifact.status in {"ambiguous", "unsupported"}


def test_movement_classification_applies_the_same_result_to_both_routes():
    raw = (
        "31C. Whoever by force compels, or by fraudulent means induces any person "
        "to go from any place, is said to abduct that person."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, Any)
    assert [
        tuple(source.recover_text(a) for a in link.anchors) for link in guard.members
    ] == [
        ("Whoever", route, "any person to go from any place")
        for route in ("by force compels", "by fraudulent means induces")
    ]
    assert source.recover_text(rule.then.anchors[0]) == "is said to abduct that person"


@pytest.mark.parametrize(
    ("act", "requested", "required"),
    [
        (
            "sign any statement made by her",
            "to sign that statement",
            "sign that statement",
        ),
        (
            "bind herself by an oath to state the truth",
            "so to bind herself",
            "so bind herself",
        ),
    ],
)
def test_refusal_requires_a_matching_demand_and_competent_official(
    act, requested, required
):
    raw = (
        f"31D. Whoever refuses to {act}, when required {requested} by a public officer "
        f"legally competent to require that she shall {required}, shall be punished "
        "with imprisonment for a term which may extend to 5 months, or with fine, or with both."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, All)
    assert [
        tuple(source.recover_text(anchor) for anchor in link.anchors)
        for link in guard.members
    ] == [
        (f"Whoever refuses to {act}",),
        (f"when required {requested}", "a public officer"),
        ("a public officer", f"legally competent to require that she shall {required}"),
    ]
    (penalty,) = artifact.penalties
    assert penalty.owner == rule.then.to and penalty.choice == "one_or_both"
    altered = raw.replace(b"require that she shall", b"require that he shall")
    assert analyze(altered).validated.artifact.status in {"ambiguous", "unsupported"}


def test_assistance_penalties_preserve_the_scope_of_the_enhanced_demand():
    cases = (
        "  (a) in the case of an individual, be punished with imprisonment for a term "
        "which may extend to {months} months, or with fine, or with both; or\r\n"
        "  (b) in any other case, be punished with fine which may extend to {fine}."
    )
    raw = (
        "61.—(1) A person who, being bound by law to render or furnish assistance to any public "
        "officer in the execution of the public officer's public duty, intentionally omits to "
        "give such assistance, shall —\r\n"
        + cases.format(months=2, fine="$950")
        + "\r\n(2) If such assistance is demanded of the person mentioned in subsection\u00a0(1) by "
        "a public officer legally competent to make such demand for the purposes of executing "
        "any process lawfully issued by a court, or of preventing the commission of an offence, "
        "or of suppressing a riot or an affray, or of apprehending a person charged with or "
        "guilty of an offence, or of having escaped from lawful custody, the person who is "
        "guilty of an offence under that subsection shall —\r\n"
        + cases.format(months=7, fine="$1,150")
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "partial"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    *rules, issue = (nodes[root] for root in artifact.roots)
    assert all(isinstance(rule, Conditional) for rule in rules)
    assert isinstance(issue, Issue)
    assert (
        source.recover_text(issue.anchors[0])
        == "or of having escaped from lawful custody"
    )
    for index, (rule, value) in enumerate(zip(rules, (2, 950, 7, 1150), strict=True)):
        penalty = artifact.penalties[index]
        quantity = next(q for q in artifact.quantities if q.owner == penalty.owner)
        assert penalty.owner == rule.then.to and quantity.value == value
        condition = nodes[rule.condition.to]
        assert isinstance(condition, All)
        if index >= 2:
            enhanced = nodes[condition.members[0].to]
            assert isinstance(enhanced, All)
            demand, purposes, guilt = (nodes[link.to] for link in enhanced.members)
            assert isinstance(purposes, Any) and len(purposes.members) == 4
            assert any(
                source.recover_text(anchor).startswith("of apprehending")
                for link in purposes.members
                for anchor in link.anchors
            )
            assert len(demand.references) == 2
            (prerequisite,) = (nodes[ref.to] for ref in guilt.references)
            assert (
                isinstance(prerequisite, Reference)
                and prerequisite.resolution == "local"
            )
            assert source.recover_text(prerequisite.anchors[0]) == "that subsection"


def test_refusal_to_answer_reuses_the_person_penalty_categories():
    raw = (
        "A person who, being legally bound to state the truth on any subject to any public "
        "officer, refuses to answer any question demanded of the person touching that "
        "subject by that public officer, in the exercise of the legal powers of such "
        "public officer, shall —\r\n"
        "  (a) in the case of an individual, be punished with imprisonment for a term "
        "which may extend to 2 months, or with fine, or with both; or\r\n"
        "  (b) in any other case, be punished with fine which may extend to $900."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    individual, other = (nodes[root] for root in artifact.roots)
    assert isinstance(individual, Conditional) and isinstance(other, Conditional)
    for rule, category in [
        (individual, "in the case of an individual"),
        (other, "in any other case"),
    ]:
        assert source.recover_text(rule.condition.anchors[-1]) == category
    assert [(p.owner, p.choice) for p in artifact.penalties] == [
        (individual.then.to, "one_or_both"),
        (other.then.to, "single"),
    ]


def test_false_information_preserves_later_definitions_across_an_illustration():
    operative = (
        "52.—(1) A person who, being legally bound to furnish information on any subject "
        "to any public officer, as such, furnishes, as true, information on the subject "
        "which the person knows or has reason to believe to be false, shall —\r\n"
        "  (a) in the case of an individual, be punished with imprisonment for a term "
        "which may extend to 7 months, or with fine, or with both; or\r\n"
        "  (b) in any other case, be punished with fine which may extend to $1,600.\r\n"
        "(2) If the information which the person mentioned in subsection (1) is legally "
        "bound to furnish respects the commission of an offence, or is required for the "
        "purpose of preventing the commission of an offence, or in order to the apprehension "
        "of an offender, the person who is guilty of an offence under that subsection shall —\r\n"
        "  (a) in the case of an individual, be punished with imprisonment for a term "
        "which may extend to 4 years, or with fine, or with both; or\r\n"
        "  (b) in any other case, be punished with fine."
    )
    raw = (
        operative
        + "\r\n  Illustration\r\n    The officer accepts a report about the café.\r\n"
        "    Explanation.—In this section and section\u00a051, “offence” includes any act "
        "committed outside North Coast, which if committed in North Coast would be punishable under "
        "any of the following sections, namely, 3, 7A and 12, and “offender” includes any "
        "person who is alleged to have been guilty of any such act."
    ).encode()
    analysis = analyze(raw)
    artifact = enrich(analysis.validated.artifact)
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw and analysis.illustrations
    assert "café" in analysis.illustrations.diagram and "café" not in analysis.diagram
    nodes = {node.id: node for node in artifact.nodes}
    *penalties, extension, offender = (nodes[root] for root in artifact.roots)
    assert all(isinstance(rule, Conditional) for rule in penalties)
    assert isinstance(extension, Conditional) and isinstance(offender, Definition)
    assert [p.owner for p in artifact.penalties] == [rule.then.to for rule in penalties]
    assert [(q.value, q.unit) for q in artifact.quantities] == [
        (7, "month"),
        (1600, "dollar"),
        (4, "year"),
    ]
    assert source.recover_text(offender.term[0]) == "“offender”"
    assert source.recover_text(offender.meaning[0]).startswith(
        "any person who is alleged"
    )
    (antecedent,) = (
        nodes[link.to]
        for link in offender.references
        if source.recover_text(link.anchors[0]) == "any such act"
    )
    assert isinstance(antecedent, Reference) and antecedent.target.to == extension.id
    highlighted = analyze(operative.encode()).validated.artifact
    assert highlighted.status == "interpreted" and len(highlighted.roots) == 4


def test_court_service_switches_the_applicable_penalty():
    raw = (
        "52A. Whoever absconds in order to avoid being arrested on a warrant, or to avoid "
        "being served with a summons, a notice, or an order proceeding from any public officer, "
        "legally competent, as such public officer, to issue such warrant, summons, notice or order, "
        "shall be punished with imprisonment for a term which may extend to 2 months, or with fine, "
        "or with both; or, if the summons, notice or order is to attend in person or by agent, "
        "or to produce a document or an electronic record before a court of justice, "
        "with imprisonment for a term which may extend to 8 months, or with fine, or with both."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    ordinary, court = (nodes[root] for root in artifact.roots)
    assert isinstance(ordinary, Qualified) and isinstance(court, Conditional)
    assert source.recover_text(ordinary.anchors[0]) == "or,"
    (modifier,) = (nodes[link.to] for link in ordinary.modifiers)
    switching = nodes[modifier.condition.to]
    assert isinstance(switching, All)
    service, hearing = switching.members
    assert source.recover_text(service.anchors[0]).startswith("to avoid being served")
    assert source.recover_text(hearing.anchors[0]).endswith("before a court of justice")
    test = nodes[court.condition.to]
    assert isinstance(test, All)
    assert test.members[-2].anchors == service.anchors
    assert test.members[-1].anchors == hearing.anchors
    regular = nodes[ordinary.target.to]
    assert [(q.owner, q.value, q.unit) for q in artifact.quantities] == [
        (regular.then.to, 2, "month"),
        (court.then.to, 8, "month"),
    ]
    assert artifact.schema_version == "yuho.semantic-ast/v7"
    assert [(p.owner, p.choice) for p in artifact.penalties] == [
        (regular.then.to, "one_or_both"),
        (court.then.to, "one_or_both"),
    ]
    for penalty in artifact.penalties:
        assert [sanction.kind for sanction in penalty.sanctions] == [
            "imprisonment",
            "fine",
        ]
    assert source.recover_text(artifact.penalties[1].anchor).startswith(
        "with imprisonment for a term which may extend to 8 months"
    )
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact
    prior = artifact.model_copy(
        update={"schema_version": "yuho.semantic-ast/v3", "penalties": ()}
    )
    assert load_artifact(prior.model_dump_json().encode()).artifact == prior
    incomplete = artifact.model_copy(update={"penalties": artifact.penalties[:1]})
    with pytest.raises(CompilerError) as invalid:
        load_artifact(incomplete.model_dump_json().encode())
    assert {diagnostic.code for diagnostic in invalid.value.diagnostics} == {
        "PENALTY_EVIDENCE"
    }


def test_codewide_exceptions_apply_even_when_they_are_not_repeated():
    raw = (
        "4A. Throughout this Act every definition of an offence, every penal provision, "
        "and every illustration of every such definition or penal provision, shall be understood "
        "subject to the exceptions contained in the Chapters entitled “General Defences” and "
        "“Public Duties”, though those exceptions are not repeated in such definition, "
        "penal provision or illustration."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    rule, clarification = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Qualified) and isinstance(clarification, Effect)
    assert source.recover_text(rule.anchors[0]).startswith("subject to the exceptions")
    modifier = nodes[rule.modifiers[0].to]
    cited = nodes[modifier.reference.to]
    assert isinstance(cited, Reference) and cited.resolution == "outside_selection"
    assert source.recover_text(cited.anchors[0]).endswith(
        "“General Defences” and “Public Duties”"
    )
    (reference,) = (nodes[link.to] for link in clarification.references)
    assert isinstance(reference, Reference) and reference.target.to == rule.id
    assert source.recover_text(clarification.anchors[0]).startswith(
        "though those exceptions are not repeated"
    )


def test_adopted_definitions_keep_the_local_exception_and_the_foreign_override_separate():
    raw = (
        "Every definition of a word or expression which is explained in sections\u00a012B to 14 "
        "(except the definitions of “file” and “write” in sections 13 and 13A, respectively) "
        "applies to any offence in this Act or in any other written law unless that written law "
        "expressly provides for a definition or explanation of that same word or expression."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    local, other = (nodes[root] for root in artifact.roots)
    assert isinstance(local, Qualified) and isinstance(other, Qualified)
    assert source.recover_text(local.anchors[0]) == "except"
    assert source.recover_text(other.anchors[0]) == "unless"
    wrapped = nodes[other.target.to]
    assert (
        isinstance(wrapped, Qualified)
        and source.recover_text(wrapped.anchors[0]) == "except"
    )
    for domain in (local, wrapped):
        exclusion = nodes[domain.modifiers[0].to]
        test = nodes[exclusion.condition.to]
        assert isinstance(test, Any)
        assert [
            tuple(source.recover_text(anchor) for anchor in option.anchors[1:])
            for option in test.members
        ] == [("“file”", "sections 13"), ("“write”", "13A")]


def test_converse_is_a_separate_explicit_statement():
    raw = (
        "A person is said to have “reason to accept” a thing, if they have sufficient "
        "cause to believe that thing, but not otherwise."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional) and rule.otherwise
    assert source.recover_text(rule.condition.anchors[0]).startswith(
        "if they have sufficient"
    )
    assert source.recover_text(rule.otherwise.anchors[0]) == "but not otherwise"


def test_inclusive_term_keeps_scope_and_split_label_evidence():
    raw = (
        "An offence described in this Act or in any written law for the time being in force "
        "as being punishable with imprisonment for a specified term or upwards includes an "
        "offence for which the specified term is the maximum term of imprisonment."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    (definition, *references) = artifact.nodes
    assert isinstance(definition, Definition) and definition.mode == "includes"
    assert [source.recover_text(anchor) for anchor in definition.term] == [
        "An offence described",
        "as being punishable with imprisonment for a specified term or upwards",
    ]
    assert source.recover_text(definition.meaning[0]) == (
        "an offence for which the specified term is the maximum term of imprisonment"
    )
    assert [source.recover_text(ref.anchors[0]) for ref in references] == [
        "this Act",
        "any written law for the time being in force",
    ]


def test_introductory_relational_definition_needs_no_the_words_prefix():
    raw = (
        "33B. “Renewal period”, in relation to any notice under this Act, "
        "means the period stated in the notice."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    definition = next(node for node in artifact.nodes if isinstance(node, Definition))
    assert [source.recover_text(anchor) for anchor in definition.meaning] == [
        "in relation to any notice under this Act",
        "the period stated in the notice",
    ]


def test_contextual_definition_links_the_two_exceptions_and_the_borrowed_meaning():
    raw = (
        "15.—(1) Except in the Chapters and sections mentioned in subsections\u00a0(2) and (3), "
        "“offence” denotes a thing made punishable by this Act.\r\n"
        "(2) In Chapters 5, 6A and 7, and in sections 30 and 31, “offence” denotes a thing "
        "punishable under this Act or under any other written law for the time being in force.\r\n"
        "(3) In sections 32 and 33, “offence” has the same meaning when the thing punishable "
        "under any other law for the time being in force is punishable under such law with "
        "imprisonment for a term of 9 months or upwards, whether with or without fine."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    basic, broader, conditional = (nodes[root] for root in artifact.roots)
    assert isinstance(basic, Qualified) and isinstance(broader, Definition)
    assert isinstance(conditional, Conditional)
    modifier = nodes[basic.modifiers[0].to]
    domains = nodes[modifier.condition.to]
    assert isinstance(domains, Any)
    for option, target in zip(domains.members, (broader, conditional), strict=True):
        (link,) = nodes[option.to].references
        reference = nodes[link.to]
        assert isinstance(reference, Reference) and reference.target.to == target.id
    condition = nodes[conditional.condition.to]
    assert isinstance(condition, All)
    assert "9 months or upwards, whether with or without fine" in source.recover_text(
        condition.members[-1].anchors[0]
    )
    effect = nodes[conditional.then.to]
    (same,) = (nodes[link.to] for link in effect.references)
    assert isinstance(same, Reference) and same.target.to == broader.id
    assert source.recover_text(same.target.anchors[-1]) == (
        "a thing punishable under this Act or under any other written law for the time being in force"
    )


@pytest.mark.parametrize(
    ("raw", "participation", "comparison"),
    [
        (
            "8. When a criminal act is done by several persons, in furtherance of the common "
            "intention of all, each of such persons is liable for that act in the same manner "
            "as if the act were done by them alone.",
            "in furtherance of the common intention of all",
            "as if the act were done by them alone",
        ),
        (
            "Whenever an act, which is criminal only by reason of its being done with a "
            "criminal knowledge or intention, is done by several persons, each of such persons "
            "who joins in the act with such knowledge or intention, is liable for the act in "
            "the same manner as if the act were done by that person alone with that knowledge "
            "or intention.",
            "who joins in the act with such knowledge or intention",
            "as if the act were done by that person alone with that knowledge or intention",
        ),
    ],
)
def test_joint_liability_keeps_the_comparison_under_its_own_participation_test(
    raw, participation, comparison
):
    compiled = analyze(raw.encode()).validated.artifact
    assert compiled.status == "interpreted"
    (source,) = compiled.sources
    assert source.original_bytes() == raw.encode()
    nodes = {node.id: node for node in compiled.nodes}
    (root,) = compiled.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, All)
    assert source.recover_text(guard.members[-1].anchors[0]) == participation
    effect = nodes[rule.then.to]
    assert isinstance(effect, Effect) and effect.mode == "state"
    assert source.recover_text(effect.anchors[-1]).endswith(comparison)
    assert not enrich(compiled).penalties
    changed = raw.replace(
        "in the same manner", "except in cases prescribed by law, in the same manner"
    )
    assert analyze(changed.encode()).validated.artifact.status in {
        "ambiguous",
        "unsupported",
    }


def test_composed_offence_retains_attempt_but_only_deems_the_caused_effect():
    raw = (
        "Wherever the causing of a certain effect, or an attempt to cause that effect, "
        "by an act or by an omission, is an offence, it is to be understood that the causing "
        "of that effect partly by an act and partly by an omission is the same offence."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, Any)
    assert [source.recover_text(link.anchors[0]) for link in guard.members] == [
        "Wherever the causing of a certain effect",
        "an attempt to cause that effect",
    ]
    assert source.recover_text(rule.then.anchors[0]).endswith(
        "the causing of that effect partly by an act and partly by an omission is the same offence"
    )


def test_inclusion_that_preserves_generality_links_to_the_base_definition():
    raw = (
        "5A.—(1) The term “service record” denotes a document that records hours.\r\n"
        "(2) Without limiting the generality of subsection\u00a0(1), “service record” includes "
        "an electronic time sheet."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    basic, added = (nodes[root] for root in artifact.roots)
    assert isinstance(basic, Definition) and basic.mode == "means"
    assert isinstance(added, Definition) and added.mode == "includes"
    assert source.recover_text(basic.meaning[0]) == "a document that records hours"
    assert source.recover_text(added.meaning[0]) == "an electronic time sheet"
    (reference,) = (nodes[link.to] for link in added.references)
    assert isinstance(reference, Reference) and reference.target.to == basic.id
    assert source.recover_text(reference.anchors[0]) == "subsection\u00a0(1)"


def test_an_unidentified_act_does_not_become_a_prerequisite_for_series_causation():
    consequence = (
        "that person is regarded to have caused that effect by that series of acts "
        "even if it is not known which of the acts in that series caused that effect"
    )
    raw = (
        "13A.—(1) The word “act” denotes as well a series of acts as a single act; "
        "the word “omission” denotes as well a series of omissions as a single omission.\r\n"
        "(2) To avoid doubt, where a person does a series of acts, one or more of which "
        f"caused a certain effect,\r\n{consequence}."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    act, omission, causation = (nodes[root] for root in artifact.roots)
    assert isinstance(act, Definition) and isinstance(omission, Definition)
    assert isinstance(causation, Conditional) and causation.otherwise is None
    assert source.recover_text(causation.condition.anchors[0]) == (
        "where a person does a series of acts, one or more of which caused a certain effect"
    )
    assert source.recover_text(causation.then.anchors[0]) == consequence
    premise = nodes[causation.condition.to]
    (reference,) = (nodes[link.to] for link in premise.references)
    assert isinstance(reference, Reference) and reference.target.to == act.id

    # Merely quoting the concessive consequence does not ground its premise.
    draft = Draft()
    effect = draft.node("effect", consequence, value="state")
    root = guarded(draft, leaf(draft, "a single act"), effect, (consequence,))
    selected = prepare_selection(source)
    with pytest.raises(CompilerError) as invalid:
        ground_proposal(selected, draft.proposal(selected, root))
    assert {diagnostic.code for diagnostic in invalid.value.diagnostics} == {
        "UNACCOUNTED_QUALIFIER"
    }


def test_intervening_condition_applies_to_both_ordinary_penalties():
    raw = (
        "52A.—(1) A person who, knowing that by an order promulgated by a public officer "
        "lawfully empowered to promulgate such order the person is directed to abstain from a "
        "certain act, or to take certain order with certain property in the person’s possession "
        "or under the person’s management, disobeys such direction, shall, if such disobedience "
        "causes or tends to cause obstruction, annoyance or injury, or risk of obstruction, "
        "annoyance or injury, to any person lawfully employed\u00a0—\r\n"
        "  (a) in the case of an individual, be punished with imprisonment for a term which "
        "may extend to 2 months, or with fine, or with both; or\r\n"
        "  (b) in any other case, be punished with fine which may extend to $1,450.\r\n"
        "(2) If such disobedience mentioned in subsection\u00a0(1) causes or tends to cause danger "
        "to human life, health or safety, or causes or tends to cause a riot or an affray, "
        "the person who is guilty of an offence under that subsection shall\u00a0—\r\n"
        "  (a) in the case of an individual, be punished with imprisonment for a term which "
        "may extend to 8 months, or with fine, or with both; or\r\n"
        "  (b) in any other case, be punished with fine which may extend to $3,200.\r\n"
        "Explanation.—It is not necessary that the offender should intend to produce harm, "
        "or contemplate their disobedience as likely to produce harm. It is sufficient that "
        "they know of the order which they disobey, and that their disobedience produces, or "
        "is likely to produce, harm."
    ).encode()
    plain = analyze(raw).validated.artifact
    artifact = enrich(plain)
    assert (
        artifact.status == "interpreted"
        and artifact.schema_version == "yuho.semantic-ast/v9"
    )
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    *rules, intent, sufficiency = (nodes[root] for root in artifact.roots)
    assert len(rules) == 4 and all(isinstance(rule, Conditional) for rule in rules)
    assert [p.owner for p in artifact.penalties] == [rule.then.to for rule in rules]
    assert [q.value for q in artifact.quantities] == [2, 1450, 8, 3200]
    assert all(
        isinstance(note, Effect) and note.mode == "state"
        for note in (intent, sufficiency)
    )
    ordinary = []
    for rule in rules[:2]:
        category_guard = nodes[rule.condition.to]
        liability = nodes[category_guard.members[0].to]
        ordinary.append(liability)
        assert isinstance(liability, All)
        assert source.recover_text(liability.members[-1].anchors[0]).startswith(
            "if such disobedience causes or tends to cause obstruction"
        )
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact
    prior = artifact.model_copy(
        update={
            "schema_version": "yuho.semantic-ast/v8",
            "penalties": artifact.penalties[2:],
        }
    )
    assert load_artifact(prior.model_dump_json().encode()).artifact == prior
    alternatives = {
        node.id: Any(id=node.id, kind="any", anchors=node.anchors, members=node.members)
        for node in ordinary
    }
    altered = plain.model_copy(
        update={"nodes": tuple(alternatives.get(node.id, node) for node in plain.nodes)}
    )
    assert enrich(altered).penalties == artifact.penalties[2:]


def test_penalty_paragraphs_after_conduct_keep_consecutive_category_ownership():
    raw = (
        "12B.—(1) A person who in any manner —\r\n"
        "  (a) intentionally prevents the serving on herself, or on any other person, of any "
        "summons, notice or order, proceeding from any public officer legally competent, "
        "as such public officer, to issue such summons, notice or order;\r\n"
        "  (b) intentionally prevents the lawful affixing to any place of any such summons, "
        "notice or order, or intentionally removes any such summons, notice or order from "
        "any place to which it is lawfully affixed; or\r\n"
        "  (c) intentionally prevents the lawful making of any proclamation, under the authority "
        "of any public officer legally competent, as such public officer, to direct such "
        "proclamation to be made,\r\n"
        "shall —\r\n"
        "  (d) in the case of an individual, be punished with imprisonment for a term which "
        "may extend to 3 months, or with fine, or with both; or\r\n"
        "  (e) in any other case, be punished with fine which may extend to $1,200.\r\n"
        "(2) If the summons, notice, order, or proclamation is to attend in person or by "
        "agent before a court, or to produce a document or an electronic record before a court, "
        "any person who is guilty of an offence under subsection\u00a0(1) shall —\r\n"
        "  (a) in the case of an individual, be punished with imprisonment for a term which "
        "may extend to 9 months, or with fine, or with both; or\r\n"
        "  (b) in any other case, be punished with fine which may extend to $1,600."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    assert artifact.schema_version == "yuho.semantic-ast/v8"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    rules = [nodes[root] for root in artifact.roots]
    assert all(isinstance(rule, Conditional) for rule in rules)
    assert [p.owner for p in artifact.penalties] == [rule.then.to for rule in rules]
    assert [q.value for q in artifact.quantities] == [3, 1200, 9, 1600]
    base = nodes[rules[0].condition.to]
    assert isinstance(base, All)
    actions = nodes[base.members[0].to]
    assert isinstance(actions, Any) and len(actions.members) == 4
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact
    prior = artifact.model_copy(
        update={
            "schema_version": "yuho.semantic-ast/v5",
            "penalties": artifact.penalties[2:],
        }
    )
    assert load_artifact(prior.model_dump_json().encode()).artifact == prior
    out_of_order = raw.replace(b"(e) in any other case", b"(f) in any other case")
    assert analyze(out_of_order).validated.artifact.status in {
        "ambiguous",
        "unsupported",
    }


@pytest.mark.parametrize(
    ("header", "scope", "references"),
    [
        (
            "902B.\u00a0",
            "sections\u00a0901A and 902B",
            [("sections\u00a0901A", "outside_selection"), ("and 902B", "local")],
        ),
        (
            "",
            "sections\u00a0901A and 902B",
            [("sections\u00a0901A", "unresolved"), ("and 902B", "unresolved")],
        ),
        ("", "this section", [("this section", "local")]),
    ],
)
def test_comparative_punishment_keeps_explanation_scope_separate(
    header, scope, references
):
    raw = (
        f"{header}Whoever corruptly uses or attempts to use as true any such electronic licence "
        "knowing the same to be false in any material point, shall be punished in the same "
        "manner as if she falsified a licence.\r\n"
        "\u00a0\u00a0Explanation. – An electronic licence that is inadmissible solely because "
        "of a procedural irregularity, is an electronic licence within the meaning of "
        f"{scope}."
    ).encode()
    artifact = enrich(analyze(raw).validated.artifact)
    assert artifact.status == "interpreted"
    assert not artifact.penalties
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    offence, explanation = (nodes[root] for root in artifact.roots)
    assert isinstance(offence, Conditional) and isinstance(explanation, Conditional)
    assert all(
        "inadmissible" not in source.recover_text(anchor)
        for anchor in offence.condition.anchors
    )
    assert source.recover_text(explanation.condition.anchors[0]) == (
        "An electronic licence that is inadmissible solely because of a procedural irregularity"
    )
    effect = nodes[explanation.then.to]
    assert isinstance(effect, Effect) and effect.mode == "state"
    for link, (wording, resolution) in zip(effect.references, references, strict=True):
        reference = nodes[link.to]
        assert isinstance(reference, Reference) and reference.resolution == resolution
        assert source.recover_text(reference.anchors[0]) == wording
        if resolution == "local":
            assert reference.target.to == offence.id
            assert source.recover_text(reference.target.anchors[-1]) == (
                "any such electronic licence"
            )
        else:
            assert reference.target is None
    assert any(
        isinstance(node, Reference)
        and node.resolution == "outside_selection"
        and source.recover_text(node.anchors[0]) == "any such electronic licence"
        for node in nodes.values()
    )
    for altered in (
        raw.replace(b"An electronic licence", b"A record").replace(
            b"is an electronic licence within", b"is a record within"
        ),
        raw[:-1] + b", subject to section 906.",
    ):
        assert analyze(altered).validated.artifact.status in {
            "ambiguous",
            "unsupported",
        }


def test_schedule_links_available_rows_and_leaves_section_dependencies_open():
    raw = (
        "THE SCHEDULE\r\nSection 4B(2) and (3)\r\n"
        "Specified offences deemed to be\r\ncommitted in Singapore\r\n"
        "1. A café licence offence under section 1.\r\n"
        "2. A records offence under sections 2 and 3.\r\n"
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "partial"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    by_id = {node.id: node for node in artifact.nodes}
    issue, heading, first, second = (by_id[root] for root in artifact.roots)
    assert isinstance(issue, Issue)
    assert isinstance(heading, Effect)
    refs = [by_id[link.to] for link in heading.references]
    assert all(isinstance(ref, Reference) for ref in refs)
    first_ref, second_ref, definitions, amendment = refs
    for number, entry, ref in (("1.", first, first_ref), ("2.", second, second_ref)):
        assert ref.resolution == "local" and ref.target and ref.target.to == entry.id
        assert ref.target.anchors == entry.anchors
        assert source.recover_text(entry.anchors[0]) == number
    assert (
        source.recover_bytes(first.anchors[1])
        == "A café licence offence under section 1.".encode()
    )
    assert definitions.resolution == amendment.resolution == "outside_selection"
    (note,) = [
        edge for edge in result.source_map["edges"] if edge["kind"] == "scope_note"
    ]
    assert (note["source"], note["target"]) == (f"n_{heading.id}", f"n_{issue.id}")
    assert note["anchors"] == [issue.anchors[0].model_dump(mode="json")]


@pytest.mark.parametrize(
    ("text", "status"),
    [
        (
            "If the café permit is current,\r\n  the clerk must send the notice.\r\n",
            "interpreted",
        ),
        ("The clerk may not issue a permit.", "ambiguous"),
    ],
)
def test_analyze_writes_a_reproducible_complete_bundle(tmp_path, text, status):
    source = tmp_path / "input.txt"
    data = text.encode()
    source.write_bytes(data)
    first = tmp_path / "first.zip"
    second = tmp_path / "second.zip"
    assert main(["analyze", str(source), "--output", str(first)]) == 0
    assert main(["analyze", str(source), "--output", str(second)]) == 0
    assert first.read_bytes() == second.read_bytes()
    with ZipFile(first) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["status"] == status
        assert set(manifest["files"]) | {"manifest.json"} == set(bundle.namelist())
        for name, info in manifest["files"].items():
            payload = bundle.read(name)
            assert info == {
                "bytes": len(payload),
                "sha256": sha256(payload).hexdigest(),
            }
        assert bundle.read("source.txt") == data
        assert (
            load_artifact(bundle.read("ast.json")).artifact.sources[0].original_bytes()
            == data
        )
        assert json.loads(bundle.read("source-map.json"))["status"] == status
        assert bundle.read("diagram.mmd").startswith(b"flowchart TD\n")
    assert first.stat().st_mode & 0o077 == 0


def test_analyze_does_not_overwrite_or_publish_invalid_input(tmp_path):
    source = tmp_path / "source.txt"
    source.write_bytes(b"The clerk must file the notice.")
    archive = tmp_path / "report.zip"
    archive.write_bytes(b"existing")
    assert main(["analyze", str(source), "--output", str(archive)]) == 2
    assert archive.read_bytes() == b"existing"
    source.write_bytes(b"\xff")
    invalid = tmp_path / "invalid.zip"
    assert main(["analyze", str(source), "--output", str(invalid)]) == 1
    assert not invalid.exists()
    assert not list(tmp_path.glob(".yuho-*"))


def test_analyze_can_use_a_provision_label_without_changing_source(tmp_path):
    source = tmp_path / "source.txt"
    data = (
        b"(2) The holder must give notice.\r\n"
        b"(3) The clerk shall issue a certificate under section 8."
    )
    source.write_bytes(data)
    for context, resolution in (
        ([], "unresolved"),
        (["--provision", "9(2)"], "outside_selection"),
    ):
        archive = tmp_path / f"{resolution}.zip"
        assert main(["analyze", str(source), "--output", str(archive), *context]) == 0
        with ZipFile(archive) as bundle:
            assert bundle.read("source.txt") == data
            artifact = load_artifact(bundle.read("ast.json")).artifact
            (stored_source,) = artifact.sources
            assert stored_source.original_bytes() == data
            if context:
                assert stored_source.metadata.provision == "9(2)"
            else:
                assert stored_source.metadata is None
            (reference,) = (
                node for node in artifact.nodes if isinstance(node, Reference)
            )
            assert reference.resolution == resolution


def test_introduced_definition_group_preserves_exact_terms_and_meanings():
    raw = (
        "10.\u00a0The word “café” denotes a licensed café; "
        "“operator” includes any agent, whether paid or not."
    ).encode()
    artifact = analyze(raw).validated.artifact
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    assert artifact.status == "interpreted"
    assert [
        (
            node.mode,
            source.recover_text(node.term[0]),
            source.recover_text(node.meaning[0]),
        )
        for node in artifact.nodes
        if node.kind == "definition"
    ] == [
        ("means", "“café”", "a licensed café"),
        ("includes", "“operator”", "any agent, whether paid or not"),
    ]


def test_introduced_definitions_keep_borrowed_meaning_and_context_exception():
    data = (
        'The expression "licence" has the same meaning as in the Permits Act 2000; '
        '"agent" denotes a representative, unless the contrary appears from the context.'
    ).encode()
    artifact = analyze(data).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    first, second = (nodes[key] for key in artifact.roots)
    assert first.kind == "definition" and second.kind == "qualified"
    (source,) = artifact.sources
    reference = nodes[first.references[0].to]
    assert reference.kind == "reference" and reference.resolution == "outside_selection"
    assert source.recover_text(reference.anchors[0]) == "Permits Act 2000"
    assert nodes[second.target.to].kind == "definition"
    assert source.recover_text(second.modifiers[0].anchors[0]) == (
        "unless the contrary appears from the context"
    )


def test_relational_definition_keeps_its_own_exclusion():
    raw = (
        "The word “holder”, in relation to a café permit, means the named applicant, "
        "but does not include an agent; “permit” denotes any signed licence."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    qualified, other = (nodes[key] for key in artifact.roots)
    assert qualified.kind == "qualified" and other.kind == "definition"
    definition = nodes[qualified.target.to]
    exception = nodes[qualified.modifiers[0].to]
    assert definition.kind == "definition"
    assert exception.kind == "exception" and exception.target.to == definition.id
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    assert [source.recover_text(anchor) for anchor in definition.meaning] == [
        "in relation to a café permit",
        "the named applicant",
    ]
    assert source.recover_text(exception.condition.anchors[0]) == "an agent"


@pytest.mark.parametrize("join", ["\r\n  ", " "])
def test_labelled_inclusive_definition_keeps_each_meaning_linked(join):
    raw = join.join(
        (
            "29. The word “record” includes, in addition to a written record\u00a0—",
            "(a) any café voucher; and",
            "(b) any photograph.",
        )
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (node,) = artifact.nodes
    assert node.kind == "definition" and node.mode == "includes"
    assert [artifact.sources[0].recover_text(anchor) for anchor in node.meaning] == [
        "in addition to a written record",
        "any café voucher",
        "any photograph.",
    ]


@pytest.mark.parametrize(
    "tail",
    [
        "if the registrar consents.",
        "subject to section 4.",
        "; the registrar may approve another operator.",
        "other than the licensee.",
        "or a holder, other than the licensee.",
    ],
)
def test_introduced_definition_does_not_choose_unresolved_scope(tail):
    assert analyze(
        f'The word "agent" means a representative {tail}'.encode()
    ).validated.artifact.status in {"unsupported", "ambiguous"}


def test_punishment_for_conduct_attaches_alternative_exceptions_to_the_rule():
    raw = (
        "8. Whoever, except in the case provided for by section\u00a09A or 10, "
        "wrongfully detains a holder, shall be punished with a fine."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = (nodes[key] for key in artifact.roots)
    assert root.kind == "qualified"
    modifier = nodes[root.modifiers[0].to]
    assert modifier.kind == "exception" and modifier.target.to == root.target.to
    group = nodes[modifier.condition.to]
    assert group.kind == "any"
    (source,) = artifact.sources
    assert [
        (node.resolution, source.recover_text(node.anchors[0]))
        for node in artifact.nodes
        if node.kind == "reference"
    ] == [("outside_selection", "section\u00a09A"), ("outside_selection", "10")]


def test_punishment_nests_express_alternatives_under_its_additional_condition():
    artifact = analyze(
        b"Whoever detains a holder, if the permit is expired or the office is closed, "
        b"shall be punished with a fine."
    ).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    assert rule.kind == "conditional"
    outer = nodes[rule.condition.to]
    assert outer.kind == "all"
    assert [nodes[link.to].kind for link in outer.members] == ["atom", "any"]
    assert (
        artifact.sources[0].recover_text(outer.members[1].anchors[0]).startswith("if ")
    )


@pytest.mark.parametrize(
    "trigger",
    [
        "detains a holder or seizes a permit",
        "detains a holder, if the permit is expired and the office is closed or the clerk is absent,",
        "detains a holder during a restricted period",
    ],
)
def test_conduct_punishment_withholds_unclear_scope(trigger):
    text = f"Whoever {trigger} shall be punished with a fine."
    assert analyze(text.encode()).validated.artifact.status in {
        "ambiguous",
        "unsupported",
    }


@pytest.mark.parametrize(
    ("wording", "alternatives"),
    [
        ("knowing that the café permit will be displayed", ()),
        (
            "knowing or having reason to believe that the café permit will be displayed",
            ("knowing", "having reason to believe"),
        ),
        (
            "intending or knowing it to be likely that the café permit will be displayed",
            ("intending", "knowing it to be likely"),
        ),
    ],
)
def test_punishment_requires_conduct_and_the_express_fault_condition(
    wording, alternatives
):
    conduct = "Whoever issues or transfers a permit"
    raw = f"{conduct}, {wording}, shall be punished with a fine.".encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    assert rule.kind == "conditional"
    group = nodes[rule.condition.to]
    assert group.kind == "all" and len(group.members) == 2
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    assert source.recover_text(group.members[0].anchors[0]) == conduct
    assert source.recover_text(group.members[1].anchors[0]) == wording
    condition = nodes[group.members[1].to]
    if alternatives:
        assert condition.kind == "any"
        assert [
            tuple(source.recover_text(anchor) for anchor in member.anchors)
            for member in condition.members
        ] == [
            (predicate, "that the café permit will be displayed")
            for predicate in alternatives
        ]
    else:
        assert condition.kind == "atom"


@pytest.mark.parametrize(
    "text",
    [
        "Whoever knowingly issues a permit with intent to deceive, knowing that it is invalid, shall be punished with a fine.",
        "Whoever issues a permit, intending to deceive or knowing that it is invalid, shall be punished with a fine.",
        "Whoever issues a permit, knowing that it is invalid unless renewed, shall be punished with a fine.",
    ],
)
def test_punishment_withholds_fault_when_additional_scope_is_unresolved(text):
    assert analyze(text.encode()).validated.artifact.status in {
        "ambiguous",
        "unsupported",
    }


def test_compound_penalty_separates_liability_for_an_additional_sanction():
    raw = (
        "Whoever commits trespass shall be punished with imprisonment for a term of "
        "not less than 1\u00a0year and not more than 4\u00a0years and shall also be liable to caning."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    annotated = enrich(artifact)
    assert annotated.schema_version == "yuho.semantic-ast/v4"
    (source,) = annotated.sources
    assert source.original_bytes() == raw
    effects = {node.id: node for node in annotated.nodes if node.kind == "effect"}
    imprisonment, caning = annotated.penalties
    assert imprisonment.sanctions[0].kind == "imprisonment"
    assert caning.sanctions[0].kind == "caning"
    assert effects[imprisonment.owner].mode == "require"
    assert effects[caning.owner].mode == "state"
    assert [
        (q.owner, q.comparison, q.value, q.unit, source.recover_text(q.anchor))
        for q in annotated.quantities
    ] == [
        (imprisonment.owner, "ge", 1, "year", "not less than 1\u00a0year"),
        (imprisonment.owner, "le", 4, "year", "not more than 4\u00a0years"),
    ]
    assert load_artifact(annotated.model_dump_json().encode()).artifact == annotated


def test_timed_sentence_keeps_each_sanction_with_its_own_guard():
    general = (
        "Whoever commits trespass shall be punished with imprisonment for a term of "
        "not less than 1 year and not more than 3 years and shall also be punished with caning with not less than 2 strokes"
    )
    special = (
        "if the trespass is committed after 9 p.m. and before 5 a.m. the offender "
        "shall be punished with imprisonment for a term of not less than 2 years and not more than 4 years "
        "and shall also be punished with caning with not less than 4 strokes"
    )
    artifact = analyze(f"{general}; and {special}.".encode()).validated.artifact
    assert artifact.status == "interpreted"
    annotated = enrich(artifact)
    source = annotated.sources[0]
    by_id = {node.id: node for node in artifact.nodes}
    groups = []
    for key in artifact.roots:
        root = by_id[key]
        assert root.kind == "conditional" and root.otherwise is None
        amounts = [
            (q.value, q.unit) for q in annotated.quantities if q.owner == root.then.to
        ]
        groups.append((source.recover_text(root.condition.anchors[0]), amounts))
    general_test = "Whoever commits trespass"
    timed_test = "if the trespass is committed after 9 p.m. and before 5 a.m."
    assert groups == [
        (general_test, [(1, "year"), (3, "year")]),
        (general_test, [(2, "stroke")]),
        (timed_test, [(2, "year"), (4, "year")]),
        (timed_test, [(4, "stroke")]),
    ]


def test_single_imprisonment_term_with_additional_fine_retains_both_sanctions():
    artifact = analyze(
        b"Whoever commits trespass shall be punished with imprisonment for two years, and shall also be liable to a fine of $500."
    ).validated.artifact
    annotated = enrich(artifact)
    assert [p.sanctions[0].kind for p in annotated.penalties] == [
        "imprisonment",
        "fine",
    ]
    assert [q.value for q in annotated.quantities] == [2, 500]


@pytest.mark.parametrize(
    "tail",
    [
        "and shall also be liable to caning unless the court orders otherwise",
        "or shall also be liable to caning",
        "and shall also be punished with caning with not less than 1.5 strokes",
    ],
)
def test_compound_sentence_abstains_on_unhandled_sanction_scope(tail):
    text = f"Whoever commits trespass shall be punished with imprisonment for a term of not less than 1 year and not more than 2 years {tail}."
    assert analyze(text.encode()).validated.artifact.status in {
        "ambiguous",
        "unsupported",
    }


@pytest.mark.parametrize("target", ["b", "c"])
def test_only_if_exception_qualifies_the_cited_paragraph_alone(target):
    raw = (
        "6.—(1) Nothing is an offence which is done by a person who, at the time of doing it, "
        "by reason of unsoundness of mind, is —\r\n"
        "  (a) incapable of knowing the nature of the act;\r\n"
        "  (b) incapable of knowing that what the person is doing is wrong; or\r\n"
        "  (c) completely deprived of any power to control their actions.\r\n"
        f"(2) Subsection (1)({target}) applies only if the person is incapable of knowing that their act —\r\n"
        "  (a) is wrong by the ordinary standards of reasonable and honest persons; and\r\n"
        "  (b) is wrong as contrary to law."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    roots = [nodes[key] for key in artifact.roots]
    affected = "abc".index(target)
    assert [root.kind for root in roots] == [
        "qualified" if i == affected else "conditional" for i in range(3)
    ]
    qualified = roots[affected]
    modifier = nodes[qualified.modifiers[0].to]
    requirement = nodes[modifier.condition.to]
    assert requirement.kind == "not" and nodes[requirement.operand.to].kind == "all"
    (reference,) = (node for node in artifact.nodes if node.kind == "reference")
    assert reference.target.to == qualified.target.to == modifier.target.to
    assert source.recover_text(reference.anchors[0]) == f"Subsection (1)({target})"


def test_compulsion_proviso_stays_on_same_rule_as_opening_exclusions():
    provision = (
        "Except murder and offences against the State punishable with death, nothing is an offence "
        "which is done by a person who is compelled to do it by threats, which, at the time of doing it, "
        "reasonably cause the apprehension that instant death to that person or any other person "
        "will otherwise be the consequence:\r\n"
        "Provided that the person doing the act did not of their own accord, or from a reasonable "
        "apprehension of harm to themself short of instant death, place themself in the situation "
        "by which they became subject to such constraint."
    )
    artifact = analyze(provision.encode()).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = (nodes[key] for key in artifact.roots)
    assert root.kind == "qualified"
    rule = nodes[root.target.to]
    exclusion = nodes[root.modifiers[0].to]
    assert rule.kind == "conditional" and exclusion.target.to == rule.id
    guard = nodes[rule.condition.to]
    assert guard.kind == "all"
    assert source.recover_text(guard.members[1].anchors[0]).startswith("Provided that")
    excluded = nodes[exclusion.condition.to]
    assert excluded.kind == "any"
    assert [source.recover_text(item.anchors[0]) for item in excluded.members] == [
        "murder",
        "offences against the State punishable with death",
    ]
    changed = provision.replace(
        "did not of their own accord", "did of their own accord"
    )
    assert analyze(changed.encode()).validated.artifact.status in {
        "ambiguous",
        "unsupported",
    }


def test_no_offence_declaration_keeps_alternative_legal_grounds():
    raw = (
        "Nothing is an offence which is done by a person who is bound by law to do it "
        "or justified by law in doing it."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    (rule,) = (nodes[key] for key in artifact.roots)
    assert rule.kind == "conditional" and rule.otherwise is None
    group = nodes[rule.condition.to]
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    assert group.kind == "any"
    assert [source.recover_text(link.anchors[-1]) for link in group.members] == [
        "bound by law to do it",
        "justified by law in doing it",
    ]
    then = nodes[rule.then.to]
    assert then.kind == "effect" and then.mode == "state"
    assert source.recover_text(then.anchors[0]) == "Nothing is an offence"


def test_no_offence_for_a_child_requires_age_and_maturity_in_the_qualified_range():
    age = "which is done by a child of or above 11\u00a0years and below 13"
    maturity = (
        "who has not attained sufficient maturity of understanding to judge of the "
        "nature and consequence of their conduct on that occasion"
    )
    raw = f"Nothing is an offence {age}, {maturity}.".encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    assert rule.kind == "conditional"
    guard = nodes[rule.condition.to]
    assert guard.kind == "all"
    assert [source.recover_text(link.anchors[0]) for link in guard.members] == [
        age,
        maturity,
    ]


def test_reason_limited_declaration_keeps_the_limitation_on_the_consequence():
    reason = (
        "Nothing is an offence by reason that it causes, or that it is intended to cause, "
        "or that it is known to be likely to cause, any harm"
    )
    condition = "if that harm is so slight that no person of ordinary sense and temper would complain of such harm"
    result = analyze(f"{reason}, {condition}.".encode())
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    rule = next(node for node in artifact.nodes if node.kind == "conditional")
    assert rule.otherwise is None
    assert source.recover_text(rule.condition.anchors[0]) == condition
    assert source.recover_text(rule.then.anchors[0]) == reason


@pytest.mark.parametrize(
    "grounds",
    [
        "which is done by a child below 10 years of age unless the court orders otherwise",
        "which is done by a child of or above 12 years and below 10, who has not attained sufficient maturity of understanding to judge of the nature and consequence of their conduct on that occasion",
        "which is done by a person who is bound by law to do it and justified by law in doing it",
    ],
)
def test_no_offence_rules_abstain_on_unhandled_grounds(grounds):
    artifact = analyze(f"Nothing is an offence {grounds}.".encode()).validated.artifact
    assert artifact.status in {"ambiguous", "unsupported"}


@pytest.mark.parametrize(
    ("eligibility", "means", "offence"),
    [
        (
            "that is prescribed as a compoundable offence",
            "collecting",
            "having committed the offence",
        ),
        (
            "as may be prescribed as being an offence which may be compounded",
            "accepting",
            "committing that offence",
        ),
    ],
)
def test_fixed_compounding_cap_retains_scope_and_prescription(
    eligibility, means, offence
):
    cap = f"by {means} from a person reasonably suspected of {offence} a sum not exceeding $2,750."
    data = f"7. The Inspector may compound any offence under this Act {eligibility} {cap}".encode()
    artifact = analyze(data).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == data
    by_id = {node.id: node for node in artifact.nodes}
    (rule,) = (by_id[root] for root in artifact.roots)
    assert isinstance(rule, Conditional)
    guard = by_id[rule.condition.to]
    assert isinstance(guard, All)
    assert [
        source.recover_text(by_id[link.to].anchors[0]) for link in guard.members
    ] == [eligibility, f"a person reasonably suspected of {offence}"]
    effect = by_id[rule.then.to]
    assert isinstance(effect, Effect) and effect.mode == "permit"
    assert source.recover_text(effect.anchors[-1]) == cap[:-1]
    (reference,) = (node for node in artifact.nodes if isinstance(node, Reference))
    assert reference.resolution == "outside_selection"
    assert source.recover_text(reference.anchors[0]) == eligibility


def test_composition_payment_and_financial_scope_survive_trailing_fragment():
    data = (
        "8.—(1) The registrar may compound any offence under this Act that is prescribed "
        "as a compoundable offence by collecting from the person reasonably suspected "
        "of having committed the offence a sum not exceeding the lower of the following:\r\n"
        "  (a) one third of the maximum fine for that offence;\r\n"
        "  (b) $3,000.\r\n"
        "(2) On payment of the sum of money, no further proceedings may be taken against "
        "that person for that offence.\r\n"
        "(3) The agents of the Board are, in relation to their collection and enforcement "
        "of payment of composition sums under this section, deemed to be public officers "
        "for the purposes of the Public Finance Act 2011, and section 8 of that Act applies "
        "to these persons even though they do not hold public office.\r\n"
        "  [5B"
    ).encode()
    artifact = analyze(data).validated.artifact
    assert artifact.status == "partial"
    (source,) = artifact.sources
    assert source.original_bytes() == data
    by_id = {node.id: node for node in artifact.nodes}
    permission, payment, deeming, issue = (by_id[root] for root in artifact.roots)
    assert isinstance(permission, Conditional) and isinstance(payment, Conditional)
    assert isinstance(deeming, Conditional)
    assert source.recover_text(deeming.condition.anchors[0]).startswith(
        "in relation to their collection"
    )
    references = {
        source.recover_text(node.anchors[0]): node
        for node in artifact.nodes
        if isinstance(node, Reference)
    }
    assert references["the sum of money"].target.to == permission.id
    assert references["section 8 of that Act"].resolution == "outside_selection"
    assert isinstance(issue, Issue) and source.recover_text(issue.anchors[0]) == "[5B"
    assert (
        "not exceeding the lower of one third of the maximum fine"
        in analyze(data).diagram
    )


@pytest.mark.parametrize(("join", "group"), [("and", All), ("or", Any)])
def test_listed_conditions_share_a_dedented_duty(join, group):
    raw = (
        "52A. Where an operator —\r\n"
        f"  (a) receives a request under section 19(2); {join}\r\n"
        "  (b) has a copy of the café record,\r\n"
        "the operator must, without undue delay, store the record."
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    by_id = {node.id: node for node in artifact.nodes}
    (rule,) = (by_id[root] for root in artifact.roots)
    assert isinstance(rule, Conditional)
    assert isinstance(by_id[rule.condition.to], group)
    assert len(by_id[rule.condition.to].members) == 2
    effect = by_id[rule.then.to]
    assert source.recover_text(effect.anchors[0]).endswith("store the record")
    flattened = raw.replace(b"\r\nthe operator must", b"\r\n  the operator must")
    assert analyze(flattened).validated.artifact.status != "interpreted"


def test_requirement_for_locally_retained_copy_links_to_the_duty():
    raw = (
        "8.—(1) Where —\n"
        "  (a) a viewer requests a record under section 19; and\n"
        "  (b) the custodian refuses the request,\n"
        "the custodian must hold a copy for the prescribed period.\n"
        "(2) The custodian must ensure that the copy it holds for the purposes of "
        "subsection (1) is a legible reproduction."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    references = {
        source.recover_text(node.anchors[0]): node
        for node in artifact.nodes
        if isinstance(node, Reference)
    }
    assert references["section 19"].resolution == "outside_selection"
    assert references["the prescribed period"].resolution == "outside_selection"
    assert references["subsection (1)"].target.to == artifact.roots[0]


@pytest.mark.parametrize("join", [";", "; or"])
def test_valid_payment_routes_and_recovery_share_the_same_routes(join):
    raw = (
        "71.—(1) Nothing in section 6 or 7 operates so as to render unlawful or invalid "
        "any payment of a fee in any of the following ways:\n"
        f"  (a) payment by card{join}\n"
        "  (b) payment into a designated account.\n"
        "(2) Where the fee or part thereof has been paid in any of the ways set out "
        "in subsection (1), section 9 does not operate to give a right of recovery of "
        "so much of the fee as has been so paid."
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    by_id = {node.id: node for node in artifact.nodes}
    routes, recovery = (by_id[root] for root in artifact.roots)
    assert isinstance(routes, Conditional) and isinstance(recovery, Conditional)
    assert isinstance(by_id[routes.condition.to], Any)
    (local,) = (
        node
        for node in artifact.nodes
        if isinstance(node, Reference) and node.resolution == "local"
    )
    assert local.target.to == routes.condition.to
    assert "so much of the fee as has been so paid" in result.diagram


def test_failure_to_comply_defences_keep_proof_and_conviction_separate():
    raw = (
        "7.—(1) Any person who fails to comply with a requirement imposed on her under "
        "section 8A or 9 shall be guilty of an offence and shall be liable on conviction "
        "to a fine not exceeding $1,500 or to imprisonment for a term not exceeding "
        "2 years or to both.\n"
        "(2) If a person is charged with an offence under subsection (1) in respect "
        "of a requirement to produce a document, it is a defence for the person to prove that —\n"
        "  (a) the recorder held the original; and\n"
        "  (b) the person could not obtain a copy.\n"
        "(3) If a person is charged with an offence under subsection (1) in respect of a requirement —\n"
        "  (a) to file an index; or\n"
        "  (b) to certify a record,\n"
        "it is a defence for the person to prove that the person had a reasonable "
        "excuse for failing to comply with the requirement.\n"
        "(4) Failure to comply with a requirement imposed under section 8A or 9 is "
        "not an offence if the person imposing the requirement has failed to act "
        "in accordance with that section."
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    by_id = {node.id: node for node in artifact.nodes}
    offence, document, information, sentence = (by_id[root] for root in artifact.roots)
    assert isinstance(offence, Qualified)
    assert isinstance(document, Conditional) and isinstance(information, Conditional)
    production_proof = by_id[document.then.to]
    assert isinstance(production_proof, Conditional)
    assert isinstance(by_id[production_proof.condition.to], All)
    assert isinstance(sentence, Conditional)
    sanctions = by_id[sentence.then.to]
    assert isinstance(sanctions, SanctionGroup) and sanctions.mode == "one_or_more"
    assert "not exceeding $1,500" in result.diagram
    assert "not exceeding 2 years" in result.diagram
    different_scope = raw.replace(b"under section 8A or 9 is", b"under section 8A is")
    assert analyze(different_scope).validated.artifact.status != "interpreted"


def test_direct_and_onward_information_routes_share_only_the_conviction_penalty():
    fault = (
        "knowing the information to be false or misleading in a material particular "
        "or being reckless as to whether the information is false or misleading in a material particular"
    )
    raw = (
        "51.—(1) A person who provides information to the inspector under section 8B "
        f"in connection with an audit, {fault} shall be guilty of an offence.\n"
        "(2) A person who provides information that is false or misleading in a material "
        "particular to another person —\n"
        "  (a) knowing that the information is to be used for the purpose of providing "
        "information to the registrar in connection with any duty imposed by this Act; and\n"
        f"  (b) {fault},\n"
        "shall be guilty of an offence.\n"
        "(3) A person who is guilty of an offence under subsection (1) or (2) shall be "
        "liable on conviction to a fine not exceeding $6,000 or to imprisonment for a "
        "term not exceeding 7 months or to both."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    by_id = {node.id: node for node in artifact.nodes}
    direct, indirect, conviction = (by_id[root] for root in artifact.roots)
    assert all(isinstance(rule, Conditional) for rule in (direct, indirect, conviction))
    onward_scope = by_id[indirect.condition.to]
    assert isinstance(onward_scope, All)
    pieces = [source.recover_text(link.anchors[0]) for link in onward_scope.members]
    assert any("is to be used for the purpose" in text for text in pieces)
    assert any("to another person" in text for text in pieces)
    links = [
        node.target.to
        for node in artifact.nodes
        if isinstance(node, Reference) and node.resolution == "local"
    ]
    assert links == [direct.id, indirect.id]


def test_record_defects_are_deemed_a_failure_of_making_and_keeping():
    raw = (
        "29.—(1) An operator must make, and keep for the period prescribed "
        "(called in this section the ledger period), ledgers containing the prescribed particulars for —\n"
        "  (a) every member; and\n"
        "  (b) every former member.\n"
        "(2) An operator must ensure that a ledger made and kept under subsection (1) is, "
        "during the ledger period prescribed for the ledger, readily accessible to the member.\n"
        "(3) An operator is taken to have failed to comply with subsection (1) if the operator "
        "makes or keeps a ledger that is incomplete or inaccurate, whether or not the operator "
        "knew that the ledger was incomplete or inaccurate.\n"
        "(4) Different ledger periods may be prescribed for different classes of members, "
        "and for different types of ledgers.\n"
        '(5) In this section, "ledger", for a member, means an account of the member’s activity.'
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    by_id = {node.id: node for node in artifact.nodes}
    make_keep, period, access, defect, _, term = (
        by_id[node] for node in artifact.roots
    )
    assert isinstance(access, Conditional) and isinstance(defect, Conditional)
    assert isinstance(period, Definition) and isinstance(term, Definition)
    effect = by_id[defect.then.to]
    assert isinstance(effect, Effect)
    (ref,) = (by_id[link.to] for link in effect.references)
    assert isinstance(ref, Reference) and ref.target.to == make_keep.id
    assert "whether or not the operator knew" in result.diagram


def test_notice_lists_inserted_allegations_and_attaches_pay_duty_to_issuance():
    raw = (
        "83.—(1) An inspector may issue a compliance notice to an operator requiring "
        "the operator to pay an administrative penalty of the prescribed amount, for —\n"
        "  (a) each occasion of an alleged failure to file a return under section 7;\n"
        "  (aa) each occasion of an alleged failure to comply with any requirement, "
        "in a notification under section 6 that applies to the operator, concerning "
        "the furnishing of information about one record; or\n"
        "  (b) each occasion of an alleged provision by the operator of inaccurate "
        "particulars to the inspector, inadvertently or without intent to mislead.\n"
        "(2) A compliance notice must —\n"
        "  (a) specify the amount; and\n"
        "  (b) specify the date.\n"
        "(3) Different amounts of administrative penalty may be prescribed for different contraventions.\n"
        "(4) Any operator who is issued a compliance notice under subsection (1) must pay "
        "the amount to the inspector within the time, in such mode of payment and at such "
        "place as is specified in that notice."
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    by_id = {node.id: node for node in artifact.nodes}
    grant, *_, pay = (by_id[node] for node in artifact.roots)
    assert isinstance(grant, Conditional) and isinstance(pay, Conditional)
    grounds = by_id[grant.condition.to]
    assert isinstance(grounds, Any) and len(grounds.members) == 3
    assert "concerning the furnishing of information about one record" in result.diagram
    assert "without intent to mislead" in result.diagram
    (local,) = (
        node
        for node in artifact.nodes
        if isinstance(node, Reference) and node.resolution == "local"
    )
    assert local.target.to == grant.id


def test_electronic_retention_targets_local_conditions_and_section_exclusions():
    raw = (
        "38.—(1) Where a rule of law requires any log to be retained, or provides for certain "
        "consequences if it is not, that requirement is satisfied by retaining the log in the "
        "form of an electronic record if the following conditions are satisfied:\n"
        "  (a) the entries remain available for reference;\n"
        "  (b) the electronic record is retained in the format in which it was sent, or in "
        "a format which can be demonstrated to represent accurately the entries originally sent;\n"
        "  (c) such information (if any) as enables the identification of the sender is retained; and\n"
        "  (d) any additional requirements relating to electronic logs specified by the public "
        "agency which has supervision over the underlying duty are complied with.\n"
        "(2) An obligation to retain the log in accordance with subsection (1)(c) does not extend "
        "to any information necessarily and automatically generated solely for the purpose of "
        "enabling a record to be received.\n"
        "(3) A person may satisfy the requirement mentioned in subsection (1) by using the services "
        "of any other person, if the conditions in paragraphs (a) to (d) of that subsection are "
        "complied with.\n"
        "(4) Nothing in this section applies to —\n"
        "  (a) any rule of law which expressly provides for the retention of logs electronically; or\n"
        "  (b) any rule of law requiring logs to be retained (or which provides for consequences if "
        "not) that the Commissioner, by order in the Gazette, excludes from the application of "
        "this section in respect of that type of log."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    by_id = {node.id: node for node in artifact.nodes}
    applicability, exempt, service = (by_id[root] for root in artifact.roots)
    assert isinstance(applicability, Qualified)
    assert isinstance(exempt, Conditional) and isinstance(service, Conditional)
    local = {
        source.recover_text(node.anchors[0]): by_id[node.target.to]
        for node in artifact.nodes
        if isinstance(node, Reference) and node.target
    }
    specific_condition = local["subsection (1)(c)"]
    assert source.recover_text(specific_condition.anchors[0]).startswith(
        "such information"
    )
    shared_conditions = local["paragraphs (a) to (d) of that subsection"]
    assert isinstance(shared_conditions, All)
    assert len(shared_conditions.members) == 4
    assert specific_condition.id in {link.to for link in shared_conditions.members}
    assert local["subsection (1)"] == applicability


@pytest.mark.parametrize("inserted", [False, True])
def test_long_physical_subsections_keep_local_references_and_exact_source(inserted):
    parts = ["(1) The clerk must file the café record."]
    if inserted:
        parts.append("(1A) The clerk must file the amended café record.")
        parts.append("(1B) The clerk must record the amendment date.")
    cited = "1A" if inserted else "1"
    parts.append(f"(2) The registrar shall issue a receipt under subsection ({cited}).")
    parts.extend(
        f"({index}) The clerk must retain ledger {index} "
        + "for the historical record " * 12
        + "permanently."
        for index in range(3, 13)
    )
    source = ("27.—" + "\r\n".join(parts)).encode()
    assert len(source.decode()) > MAX_RULE_CHARACTERS
    result = analyze(source)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    assert len(artifact.roots) == len(parts)
    (retained,) = artifact.sources
    assert retained.original_bytes() == source
    (reference,) = (node for node in artifact.nodes if node.kind == "reference")
    assert reference.resolution == "local"
    assert reference.target.to == artifact.roots[1 if inserted else 0]
    assert retained.recover_text(reference.anchors[0]) == f"subsection ({cited})"
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact


def test_long_subsection_beyond_budget_keeps_an_independent_duty():
    first = "(1) The clerk must file the café record."
    long = (
        "(2) The registrar must retain "
        + "the ledger " * MAX_RULE_CHARACTERS
        + "permanently."
    )
    data = f"27.—{first}\n{long}".encode()
    artifact = analyze(data).validated.artifact
    assert artifact.status == "partial"
    (source,) = artifact.sources
    assert source.original_bytes() == data
    effect, issue = artifact.nodes
    assert effect.kind == "effect" and issue.kind == "issue"
    assert (
        source.recover_text(effect.anchors[0]) == "The clerk must file the café record"
    )
    assert source.recover_text(issue.anchors[0]) == long


def test_long_partial_propagates_withheld_dependencies_through_inserted_labels():
    parts = [
        "(1) The clerk must file the café record.",
        "(1A) The registrar must retain "
        + "the ledger " * MAX_RULE_CHARACTERS
        + "permanently.",
        "(2) The registrar shall issue a receipt under subsection (1A).",
        "(3) The inspector shall record the receipt under subsection (2).",
        "(4) The clerk shall issue a notice under subsection (1).",
        "(5) The clerk may publish a notice for the purposes of this\u00a0section.",
    ]
    raw = ("27.—" + "\r\n".join(parts)).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "partial"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    assert [
        source.recover_text(node.anchors[0])
        for node in artifact.nodes
        if node.kind == "issue"
    ] == [*parts[1:4], parts[5]]
    (reference,) = (node for node in artifact.nodes if node.kind == "reference")
    assert source.recover_text(reference.anchors[0]) == "subsection (1)"
    assert reference.resolution == "local" and reference.target.to == artifact.roots[0]


@pytest.mark.parametrize(
    "qualifier",
    [
        " unless the clerk has recorded the exemption.",
        " and subsection (1) does not apply.",
    ],
)
def test_long_partial_withholds_earlier_duties_when_qualifier_scope_is_uncertain(
    qualifier,
):
    raw = (
        "27.—(1) The clerk must file the café record.\n"
        "(2) The registrar must retain "
        + "the ledger " * MAX_RULE_CHARACTERS
        + "permanently"
        + qualifier
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "unsupported"
    assert all(node.kind == "issue" for node in artifact.nodes)


def test_long_unresolved_offence_keeps_exact_scoped_definitions():
    raw = (
        "60.—(1) Whoever —\r\n"
        "  (a) alters the record of the café by inserting an entry "
        + "containing a description of its ordinary activities "
        * 22
        + "that is inaccurate; or\r\n"
        "  (b) alters the record of the agency by inserting an entry "
        + "containing a description of its usual activities "
        * 11
        + "that is inaccurate,\r\n"
        "shall be punished with imprisonment for a term which may extend to 2 years, or with fine, or with both.\r\n"
        "(2) In subsection (1) —\r\n"
        "“record” means any of the following documents:\r\n"
        "  (a) a register kept by the licensing officer on paper for use in inspections;\r\n"
        "  (b) the corresponding electronic register maintained at the principal place of business;\r\n"
        "“agency” includes a council established under section 15A."
    ).encode()
    assert len(raw.decode()) > MAX_RULE_CHARACTERS
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "partial"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    issue, record, agency = (nodes[key] for key in artifact.roots)
    assert issue.kind == "issue" and source.recover_text(issue.anchors[0]).startswith(
        "Whoever"
    )
    assert record.mode == "means" and agency.mode == "includes"
    assert source.recover_text(record.anchors[0]) == "In subsection (1) —"
    assert [source.recover_text(anchor) for anchor in record.meaning] == [
        "any of the following documents:",
        "a register kept by the licensing officer on paper for use in inspections;",
        "the corresponding electronic register maintained at the principal place of business;",
    ]
    ref = nodes[record.references[0].to]
    assert (
        ref.resolution == "unresolved"
        and source.recover_text(ref.anchors[0]) == "subsection (1)"
    )
    external = nodes[agency.references[-1].to]
    assert external.resolution == "outside_selection"
    assert source.recover_text(external.anchors[0]) == "section 15A"

    veto = analyze(
        raw + "\r\n(3) Despite subsection (2), an agency is excluded.".encode()
    ).validated.artifact
    assert veto.status == "unsupported"


@pytest.mark.parametrize(
    "actor,instrument", [("A Board", "rules"), ("The Commissioner", "regulations")]
)
def test_delegated_rulemaking_keeps_penalties_inside_permission(actor, instrument):
    text = (
        f"71.—(4) {actor} may make {instrument} for carrying out this Act and, without limiting such general power, "
        f"may make {instrument} for any of the following purposes:\r\n"
        "  (a) the licensing of café inspectors;\r\n"
        "  (b) the accreditation of inspection schemes specified in section 9A.\r\n"
        f"(4A) Without limiting subsection (4), {actor} may make {instrument} to provide for mutual recognition of "
        "an inspector certified outside the district (called in this section a visiting inspector) "
        "where the visiting inspector —\r\n"
        "  (a) holds a current certificate; and\r\n"
        "  (b) meets the relevant requirements.\r\n"
        f"(5) {instrument.capitalize()} made under this section may provide that a contravention of a specified provision "
        "shall be an offence and shall be punishable with a fine not exceeding $3,000 or with imprisonment for a term "
        "not exceeding 2\u00a0months or with both."
    )
    raw = text.encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    general, licensing, schemes, definition, recognition, offence = [
        nodes[key] for key in artifact.roots
    ]
    assert general.mode == licensing.mode == schemes.mode == offence.mode == "permit"
    assert definition.kind == "definition"
    assert nodes[schemes.references[-1].to].resolution == "outside_selection"
    assert nodes[recognition.condition.to].kind == "all"
    assert len(nodes[recognition.condition.to].members) == 3
    assert [nodes[link.to].target.to for link in offence.references] == [
        general.id,
        recognition.id,
    ]
    assert source.recover_text(offence.anchors[-1]).endswith(
        "2\u00a0months or with both"
    )
    wrong = analyze(
        raw.replace(b"certificate; and", b"certificate; or")
    ).validated.artifact
    assert wrong.status != "interpreted"


@pytest.mark.parametrize(
    "actor,instrument", [("The Authority", "rules"), ("A Commissioner", "regulations")]
)
def test_rulemaking_keeps_optional_subjects_and_shared_recognition_scope(
    actor, instrument
):
    raw = (
        f"54.—(4) {actor} may make {instrument} for the carrying out of this Division and, "
        f"without affecting such general power, may make {instrument} for all or any of the following purposes:\r\n"
        "  (a) the accreditation of café operators;\r\n"
        "  (b) prescribing notices that must be given by operators.\r\n"
        f"(5) Without limiting subsection (4), {actor} may, in making {instrument} for "
        "the accreditation of café operators —\r\n"
        "  (a) prescribe the fees; and\r\n"
        "  (b) provide for facilities by approved operators, and for the imposition or variation of "
        "conditions relating to the facilities as the Registrar may think fit.\r\n"
        f"(6) Without limiting subsection (4), {actor} may make {instrument} to provide for "
        "the recognition of operators or records, including any requirements —\r\n"
        "  (a) relating to notices;\r\n"
        "  (b) that —\r\n"
        "    (i) operators have been licensed; or\r\n"
        "    (ii) records have been accepted,\r\n"
        "  under a scheme established elsewhere; or\r\n"
        "  (c) that operators have been recognised under a mutual agreement with another jurisdiction.\r\n"
        f"(7) {instrument.capitalize()} made under this section may provide that a contravention "
        "of a specified provision shall be an offence and may provide penalties for a fine "
        "not exceeding $4,000 or imprisonment for a term not exceeding 5\u00a0months or both."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    permissions = [nodes[root] for root in artifact.roots]
    assert all(node.kind == "effect" and node.mode == "permit" for node in permissions)
    evidence = [
        tuple(source.recover_text(anchor) for anchor in node.anchors)
        for node in permissions
    ]
    shared = "under a scheme established elsewhere"
    alternatives = [parts[-2] for parts in evidence if parts[-1] == shared]
    assert alternatives == [
        "operators have been licensed",
        "records have been accepted",
    ]
    assert any(
        f"in making {instrument} for the accreditation of café operators" in parts
        and parts[-1].endswith("Registrar may think fit")
        for parts in evidence
    )
    delegated = next(
        node
        for node, parts in zip(permissions, evidence, strict=True)
        if parts[-1].endswith("Registrar may think fit")
    )
    relation = nodes[delegated.references[-1].to]
    assert relation.resolution == "local"
    assert source.recover_text(relation.anchors[0]) == "relating to the facilities"
    facilities = nodes[relation.target.to]
    assert (
        source.recover_text(facilities.anchors[-1])
        == "provide for facilities by approved operators"
    )
    context = f"in making {instrument} for the accreditation of café operators"
    grant = next(
        node
        for node, parts in zip(permissions, evidence, strict=True)
        if parts == (f"{actor} may", context)
    )
    explicit, counterpart = (nodes[link.to] for link in grant.references)
    assert source.recover_text(explicit.anchors[0]) == "subsection (4)"
    assert source.recover_text(counterpart.anchors[0]) == context
    assert counterpart.target.to == permissions[1].id
    assert (
        source.recover_text(permissions[1].anchors[-1])
        == "the accreditation of café operators"
    )
    duplicate = analyze(
        raw.replace(
            b"prescribing notices that must be given by operators",
            "the accreditation of café operators".encode(),
        )
    ).validated.artifact
    (duplicate_source,) = duplicate.sources
    duplicate_grant = next(
        node
        for node in duplicate.nodes
        if node.kind == "effect"
        and tuple(duplicate_source.recover_text(anchor) for anchor in node.anchors)
        == (
            f"{actor} may",
            context,
        )
    )
    assert len(duplicate_grant.references) == 1
    assert evidence[-2][-1].endswith("shall be an offence")
    assert evidence[-1][-2] == "may provide penalties for"
    assert evidence[-1][-1].endswith("5\u00a0months or both")
    assert all(
        nodes[ref.to].resolution == "local" for ref in permissions[-1].references
    )
    agreement = next(
        node
        for node in artifact.nodes
        if node.kind == "reference"
        and source.recover_text(node.anchors[0])
        == "a mutual agreement with another jurisdiction"
    )
    assert agreement.resolution == "outside_selection"
    ambiguous_layout = raw.replace(b"  under a scheme", b"    under a scheme")
    partial = analyze(ambiguous_layout).validated.artifact
    assert partial.status == "partial"
    (variant_source,) = partial.sources
    assert variant_source.original_bytes() == ambiguous_layout
    (issue,) = [node for node in partial.nodes if node.kind == "issue"]
    assert issue.status == "ambiguous"
    assert variant_source.recover_text(issue.anchors[0]) == (
        "that —\r\n    (i) operators have been licensed; or\r\n"
        "    (ii) records have been accepted,\r\n    under a scheme established elsewhere; or"
    )
    assert any(
        node.kind == "effect"
        and node.mode == "permit"
        and variant_source.recover_text(node.anchors[-1]).endswith(
            "5\u00a0months or both"
        )
        for node in partial.nodes
    )


def test_rulemaking_preserves_scope_and_withholds_only_the_trailing_fragment():
    body = (
        "64.—(2) A Board may make such rules as are necessary or expedient for the purposes of this Part.\r\n"
        "(2A) Without limiting subsection (2), A Board may make rules —\r\n"
        "  (a) exempting classes of café operators from this Part or any provision of this Part;\r\n"
        "  (b) prescribing —\r\n"
        "    (i) the form for applying under section 5; and\r\n"
        "    (ii) the fee for applying under section 5; and\r\n"
        "  (c) specifying changes to section 6 where several applications relate to the same licence."
    ).encode()
    raw = body + b"\r\n  [107"
    artifact = analyze(raw).validated.artifact
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    assert artifact.status == "partial"
    nodes = {node.id: node for node in artifact.nodes}
    rule, *purposes, fragment = (nodes[root] for root in artifact.roots)
    assert rule.kind == "conditional"
    condition = nodes[rule.condition.to]
    assert condition.kind == "all"
    alternatives, scope = (nodes[link.to] for link in condition.members)
    assert alternatives.kind == "any"
    assert [
        source.recover_text(nodes[link.to].anchors[0]) for link in alternatives.members
    ] == [
        "necessary",
        "expedient",
    ]
    assert source.recover_text(scope.anchors[0]) == "for the purposes of this Part"
    assert len(purposes) == 4
    assert all(node.kind == "effect" and node.mode == "permit" for node in purposes)
    assert source.recover_text(purposes[-1].anchors[-1]).endswith(
        "where several applications relate to the same licence"
    )
    assert all(nodes[node.references[0].to].target.to == rule.id for node in purposes)
    assert fragment.kind == "issue" and fragment.status == "unsupported"
    assert source.recover_text(fragment.anchors[0]) == "[107"
    assert analyze(body).validated.artifact.status == "interpreted"
    unverified = analyze(raw + b" and a licence is required.").validated.artifact
    assert unverified.status != "interpreted"


def test_separate_regulation_power_survives_uncertain_prohibition_scope():
    power = "The Board may make rules for supervising café licences"
    prohibition = (
        "a licence must not be used under any circumstances or under any conditions "
        "which may be prohibited by the Board by rules made under this Part"
    )
    raw = f"7. {power} and {prohibition}.".encode()
    artifact = analyze(raw).validated.artifact
    (source,) = artifact.sources
    assert source.original_bytes() == raw and artifact.status == "partial"
    nodes = {node.id: node for node in artifact.nodes}
    permit, issue = (nodes[root] for root in artifact.roots)
    assert permit.kind == "effect" and permit.mode == "permit"
    assert source.recover_text(permit.anchors[0]) == power
    assert issue.kind == "issue" and issue.status == "ambiguous"
    assert source.recover_text(issue.anchors[0]) == prohibition


def test_inserted_regulatory_subject_links_to_the_enforcement_alternative():
    raw = (
        "18.—(6) The Board may, in addition to the powers conferred by other provisions "
        "of this Part, make rules for carrying out this Part.\r\n"
        "(7) Without limiting subsection (6), the rules may —\r\n"
        "  (a) provide for café permits;\r\n"
        "  (aa) prescribe registers; and\r\n"
        "  (b) exempt operators, either unconditionally or subject to the prescribed conditions.\r\n"
        "(7A) The Board may, in making any rules under this Part, provide that any contravention "
        "of the provisions of the rules shall be an offence punishable with a fine not exceeding —\r\n"
        "  (a) $4,000 in the case of a first conviction; and\r\n"
        "  (b) $7,500 in the case of a second or further conviction.\r\n"
        "(7B) The Board may, in making any rules mentioned in subsection (7)(aa), prescribe any "
        "contravention of any provision of those rules as a contravention to which section 20 applies, "
        "instead of providing for that contravention to be an offence mentioned in subsection (7A).\r\n"
        "(8) All rules made under this Part must be published in the Gazette and must be presented "
        "to the Assembly as soon as possible after publication."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    *powers, fines, alternative, publication, presentation = [
        nodes[key] for key in artifact.roots
    ]
    assert all(node.kind == "effect" and node.mode == "permit" for node in powers)
    assert fines.kind == alternative.kind == "effect"
    assert fines.mode == alternative.mode == "permit"
    assert [source.recover_text(anchor) for anchor in fines.anchors[-2:]] == [
        "$4,000 in the case of a first conviction",
        "$7,500 in the case of a second or further conviction",
    ]
    register_ref, offence_ref, external = (
        nodes[link.to] for link in alternative.references
    )
    assert register_ref.target.to == powers[2].id
    assert source.recover_text(powers[2].anchors[-1]) == "prescribe registers"
    assert offence_ref.target.to == fines.id
    assert external.resolution == "outside_selection"
    assert source.recover_text(external.anchors[0]) == "section 20"
    assert publication.mode == presentation.mode == "require"
    assert nodes[presentation.references[0].to].target.to == publication.id
    bad_citation = raw.replace(b"subsection (7)(aa)", b"subsection (7)(ab)")
    assert analyze(bad_citation).validated.artifact.status != "interpreted"
    bad_order = raw.replace(b"  (aa) prescribe", b"  (ba) prescribe")
    assert analyze(bad_order).validated.artifact.status != "interpreted"


def test_long_sentencing_rule_keeps_section_wide_exclusion_and_unresolved_terms():
    first = "31.—(1) Where the holder is convicted, the court may sentence the holder to a fine."
    second = "(2) This section does not apply where the licence is for a café."
    last = (
        "(3) In this section —\n“holder” means "
        + "a person with a qualifying permit or " * 70
        + "an operator."
    )
    raw = f"{first}\r\n{second}\r\n{last}".encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "partial"
    nodes = {node.id: node for node in artifact.nodes}
    rule, issue = (nodes[key] for key in artifact.roots)
    assert rule.kind == "qualified" and issue.kind == "issue"
    (original,) = artifact.sources
    qualifier = nodes[rule.modifiers[0].to]
    assert qualifier.kind == "exception" and qualifier.target.to == rule.target.to
    assert (
        original.recover_text(qualifier.condition.anchors[0])
        == "the licence is for a café"
    )
    assert original.recover_text(issue.anchors[0]) == last
    assert original.original_bytes() == raw

    # An additional restriction outside the known scope must keep the rule withheld.
    new_limit = "\r\n(4) Subsection (1) does not apply to a club."
    unresolved = analyze(raw + new_limit.encode()).validated.artifact
    assert unresolved.status == "unsupported"


def test_financial_penalty_layers_and_unresolved_ceiling_categories():
    raw = (
        "88.—(8) Subject to subsection (8A), the Board may, if it is satisfied that —\r\n"
        "  (a) a licensee has knowingly or recklessly contravened section 19A; or\r\n"
        "  (b) an agent has negligently contravened —\r\n"
        "    (i) section 20; or\r\n"
        "    (ii) section 24(2),\r\n"
        "require, by written notice, the licensee or agent to pay a financial penalty.\r\n"
        "(8A) Subsection (8) does not apply to a breach which is an offence under this Act.\r\n"
        "(9) A financial penalty imposed on a licensee under subsection (8)(a) must not exceed the maximum "
        "amount to be prescribed, which in no case may be more than the following:\r\n"
        "  (a) in the case of a contravention on or after the appointed date by a licensee whose annual "
        "turnover exceeds $5 million — 8% of that turnover;\r\n"
        "  (b) in any other case — $700,000.\r\n"
        "(9A) A financial penalty imposed on an agent under subsection (8)(b)(ii) must not exceed "
        "the maximum amount to be prescribed, which in no case may be more than the following:\r\n"
        "  (a) in the case of an individual — $80,000;\r\n"
        "  (b) in the case of a person whose annual turnover exceeds $2 million — 2% of that turnover;\r\n"
        "  (c) in any other case — $900,000.\r\n"
        "(10) For the purposes of subsections (9)(a) and (9A)(b), the annual turnover is the amount "
        "ascertained from the latest audited accounts when a penalty is imposed.\r\n"
        "(11) The Board must, in determining the amount of a financial penalty imposed under subsection (8), "
        "have regard to, and give such weight as the Board considers appropriate to, all of the following matters:\r\n"
        "  (a) the period of non-compliance at the café;\r\n"
        "  (b) any direction given under section 28 or 31(4)."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "partial"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    (issue,) = (node for node in artifact.nodes if node.kind == "issue")
    withheld = source.recover_text(issue.anchors[0])
    assert (
        "$80,000" in withheld
        and "2% of that turnover" in withheld
        and "$900,000" in withheld
    )
    assert "must not exceed" not in withheld
    (exception,) = (node for node in artifact.nodes if node.kind == "exception")
    assert source.recover_text(exception.condition.anchors[0]) == (
        "a breach which is an offence under this Act"
    )
    authority = nodes[exception.target.to]
    assert nodes[authority.then.to].mode == "permit"
    assert nodes[authority.condition.to].kind == "any"
    effects = [
        (node.mode, tuple(source.recover_text(anchor) for anchor in node.anchors))
        for node in artifact.nodes
        if node.kind == "effect"
    ]
    assert (
        effects.count(
            ("require", ("must not exceed the maximum amount to be prescribed",))
        )
        == 2
    )
    assert (
        "require",
        (
            "the maximum amount to be prescribed",
            "which in no case may be more than",
            "8% of that turnover",
        ),
    ) in effects
    assert any(
        mode == "permit"
        and "give such weight as the Board considers appropriate to" in evidence
        for mode, evidence in effects
    )
    assert (
        len(
            [
                mode
                for mode, evidence in effects
                if mode == "require" and "have regard to" in evidence
            ]
        )
        == 2
    )
    refs = [
        (source.recover_text(n.anchors[0]), n.resolution)
        for n in artifact.nodes
        if n.kind == "reference"
    ]
    assert ("section 24(2)", "outside_selection") in refs
    assert ("section 28 or 31(4)", "outside_selection") in refs
    assert ("(9A)(b)", "unresolved") in refs


@pytest.mark.parametrize(
    "second_label", ["(1)", "(1B)", "(2A)", "(3)", "  (2)", "28.\n(2)"]
)
def test_long_selection_with_unclear_numbering_is_not_repartitioned(second_label):
    text = (
        "27.—(1) The clerk must file the record.\n"
        f"{second_label} The registrar must retain "
        + "the ledger " * MAX_RULE_CHARACTERS
        + "permanently."
    )
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "unsupported"
    (source,) = artifact.sources
    (issue,) = artifact.nodes
    assert source.recover_text(issue.anchors[0]) == text
