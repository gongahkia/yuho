import json
from copy import deepcopy
from hashlib import sha256

import pytest
from yuho.analysis import analyze
from yuho.ast import (
    All,
    Artifact,
    Atom,
    Conditional,
    Effect,
    Issue,
    Link,
    Node,
    Reference,
)
from yuho.diagnostics import CompilerError
from yuho.extract import _resolve_candidate, ground_proposal, prepare_selection
from yuho.graph import project, project_for_rendering, source_map
from yuho.mermaid import to_mermaid
from yuho.review_compiler import compile_review
from yuho.review_parser import parse_review
from yuho.rule_draft import Draft, guarded, leaf
from yuho.rule_draft import test_group as group_tests
from yuho.source import Anchor, ingest_source
from yuho.validate import load_artifact, validate_artifact

EXPECTED = {
    "conditional": (
        "interpreted",
        [
            ("rule", "expiry", "when"),
            ("rule", "return", "then"),
        ],
    ),
    "nested": (
        "interpreted",
        [
            ("rule", "criteria", "when"),
            ("rule", "permit", "then"),
            ("criteria", "open", "member"),
            ("criteria", "alternatives", "member"),
            ("alternatives", "food", "member"),
            ("alternatives", "no_drinks", "member"),
            ("no_drinks", "drinks", "operand"),
        ],
    ),
    "exception": (
        "interpreted",
        [
            ("qualified", "display", "qualifies"),
            ("qualified", "unless", "modifier"),
            ("unless", "exempt", "exception_when"),
            ("unless", "display", "exception_to"),
        ],
    ),
    "definition": ("interpreted", []),
    "reference": (
        "interpreted",
        [
            ("qualified", "issue", "qualifies"),
            ("qualified", "limit", "modifier"),
            ("limit", "section_four", "subject_to"),
        ],
    ),
    "partial": ("partial", []),
}


@pytest.mark.parametrize("name", EXPECTED)
def test_expected_graph_relations_and_provenance(artifact, name):
    validated = artifact(name)
    graph = project(validated)
    status, expected_edges = EXPECTED[name]
    assert graph.status == status
    assert graph.roots == tuple(f"n_{node_id}" for node_id in validated.artifact.roots)
    by_id = {n.id: n.ast_id for n in graph.nodes}
    assert len(by_id) == len(validated.artifact.nodes)
    assert [
        (by_id[e.source], by_id[e.target], e.kind) for e in graph.edges
    ] == expected_edges

    mapping = source_map(graph)
    assert len(mapping["nodes"]) == len(graph.nodes)
    assert len(mapping["edges"]) == len(graph.edges)
    assert mapping["sources"][0]["sha256"] == validated.artifact.sources[0].sha256
    for entry in [*mapping["nodes"], *mapping["edges"]]:
        assert entry["ast_id"] in by_id.values() and entry["anchors"]
        assert all(a["end"] > a["start"] for a in entry["anchors"])


def test_selected_labels_and_exact_anchoring(artifact):
    synthetic = artifact("exception")
    graph = project(synthetic)
    source = synthetic.artifact.sources[0]
    exception = next(e for e in graph.edges if e.kind == "exception_to")
    assert [source.recover_text(anchor) for anchor in exception.anchors] == [
        "An operator must display a permit",
        "unless",
    ]
    assert exception.target == "n_display"
    assert {n.ast_id: n.label for n in project(artifact("nested")).nodes}[
        "drinks"
    ] == "(b) it … serve drinks"
    assert (
        project(artifact("definition")).nodes[0].label
        == "“Café” means a place that serves tea"
    )
    assert (
        project(artifact("reference")).nodes[-1].label == "outside selection: section 4"
    )
    assert [n.label.split(":")[0] for n in project(artifact("partial")).nodes] == [
        "PERMIT",
        "AMBIGUOUS",
        "UNSUPPORTED",
    ]


def test_dependency_labels_recover_the_exact_exclusion_citations():
    result = analyze(
        b"Whoever, except in the case provided for by section 91A, 92B or 93, "
        b"voluntarily causes grievous hurt, shall be punished with imprisonment "
        b"for a term which may extend to 4 years, and shall also be liable to "
        b"fine or to caning."
    )
    graph = project_for_rendering(result.validated)
    source = graph.sources[0]
    references = {
        source.recover_text(node.anchors[0]): node.label
        for node in graph.nodes
        if node.kind == "reference"
    }
    assert references == {
        section: f"Check section {section} for the exclusion"
        for section in ("91A", "92B", "93")
    }
    assert graph.edges == project(result.validated).edges


def test_dependency_without_a_citation_cue_retain_context(raw_artifact):
    data = raw_artifact("reference")
    source = data["sources"][0]
    source["text"] = source["text"].replace("section 4", "amount  4")
    source["sha256"] = sha256(source["text"].encode()).hexdigest()
    data["nodes"][-1]["anchors"][0]["start"] += len("amount  ")
    graph = project_for_rendering(load_artifact(json.dumps(data).encode()))
    citation = graph.nodes[-1]
    assert graph.sources[0].recover_text(citation.anchors[0]) == "4"
    assert citation.label == "More context needed: 4"


@pytest.mark.parametrize(
    ("phrase", "caption"),
    [
        ("sections 2A\r\n to 10(2)", "Check sections 2A to 10(2)"),
        ("section 121, 121A, 121B or 121C", "Check section 121, 121A, 121B or 121C"),
        ("sections 125, 126, and 127", "Check sections 125, 126, and 127"),
        ("sections 24", "Check sections 24"),
        ("this Chapter", "Check this Chapter"),
        ("Chapter 16", "Check Chapter 16"),
        ("section 4 of that Act", "More context needed: section 4 of that Act"),
        (
            "section 2 of having possession",
            "More context needed: section 2 of having possession",
        ),
    ],
)
def test_dependency_caption_names_explicit_citations(raw_artifact, phrase, caption):
    data = raw_artifact("reference")
    source = data["sources"][0]
    source["text"] = source["text"].replace("section 4", phrase)
    source["sha256"] = sha256(source["text"].encode()).hexdigest()
    qualified, effect, limit, reference = data["nodes"]
    stop = reference["anchors"][0]["end"]
    delta = len(phrase.encode()) - len("section 4")
    for entry in (
        qualified,
        qualified["target"],
        *qualified["modifiers"],
        effect,
        limit,
        limit["reference"],
        reference,
    ):
        for anchor in entry["anchors"]:
            for boundary in ("start", "end"):
                if anchor[boundary] >= stop:
                    anchor[boundary] += delta
    validated = load_artifact(json.dumps(data).encode())
    graph = project_for_rendering(validated)
    citation = graph.nodes[-1]
    assert graph.sources[0].recover_text(citation.anchors[0]) == phrase
    assert citation.label == caption
    assert graph.edges == project(validated).edges


@pytest.mark.parametrize(
    ("term", "expected"), [("permit id", True), ("permit id card", False)]
)
def test_withheld_definition_attaches_only_to_the_exact_unresolved_term(
    raw_artifact, term, expected
):
    data = raw_artifact("reference")
    source = data["sources"][0]
    old = source["text"]
    # Keep the fixture's offsets and add the withheld definition after it.
    definition = f"“{term}” means a permit."
    source["text"] = old.replace("section 4", "Permit ID") + "\n" + definition
    raw = source["text"].encode()
    source["sha256"] = sha256(raw).hexdigest()
    reference = data["nodes"][-1]
    reference["resolution"] = "unresolved"
    data["status"] = "partial"
    data["roots"].append("definition_issue")
    data["nodes"].append(
        {
            "id": "definition_issue",
            "kind": "issue",
            "status": "ambiguous",
            "anchors": [
                {
                    "source_id": "selection",
                    "start": len(old.encode()) + 1,
                    "end": len(raw),
                }
            ],
            "reason": "The scope of the definition is unclear.",
        }
    )
    graph = project_for_rendering(load_artifact(json.dumps(data).encode()))
    assert [edge for edge in graph.edges if edge.kind == "refers_to"] == []
    notes = [edge for edge in graph.edges if edge.kind == "scope_note"]
    assert len(notes) == int(expected)
    if expected:
        (note,) = notes
        assert note.source == f"n_{reference['id']}"
        assert note.target == "n_definition_issue"
        assert graph.sources[0].recover_text(note.anchors[0]) == definition


@pytest.mark.parametrize(
    ("separator", "overlapping_rules", "expected"),
    [(",", False, 1), (";", False, 0), (",", True, 0)],
)
def test_scope_note_requires_one_rule_with_adjacent_evidence(
    raw_artifact, separator, overlapping_rules, expected
):
    data = raw_artifact("conditional")
    source = data["sources"][0]
    opening, effect = source["text"].split(", ")
    withheld = "or the licence was suspended"
    source["text"] = f"{opening}{separator} {withheld}, {effect}"
    source["sha256"] = sha256(source["text"].encode()).hexdigest()
    issue_start = len(opening) + len(separator) + 1
    issue_end = issue_start + len(withheld)
    issue_span = {"source_id": "selection", "start": issue_start, "end": issue_end}
    rule, _, obligation = data["nodes"]
    end = obligation["anchors"][0]
    end.update(start=issue_end + 2, end=len(source["text"]) - 1)
    rule["then"]["anchors"][-1] = end
    rule["anchors"] = [rule["condition"]["anchors"][0], end]
    if overlapping_rules:
        duplicate, test, outcome = deepcopy(data["nodes"])
        duplicate["id"] = "competing_rule"
        duplicate["condition"]["to"] = test["id"] = "other_condition"
        duplicate["then"]["to"] = outcome["id"] = "other_obligation"
        data["roots"].append(duplicate["id"])
        data["nodes"].extend((duplicate, test, outcome))
    data["status"] = "partial"
    data["roots"].append("scope_issue")
    data["nodes"].append(
        {
            "id": "scope_issue",
            "kind": "issue",
            "status": "ambiguous",
            "anchors": [issue_span],
            "reason": "The application of this alternative is unclear.",
        }
    )
    validated = load_artifact(json.dumps(data).encode())
    semantic = project(validated)
    display = project_for_rendering(validated)
    assert display.roots == semantic.roots
    assert display.nodes[: len(semantic.nodes)] == semantic.nodes
    assert display.edges[: len(semantic.edges)] == semantic.edges
    assert len(display.nodes) - len(semantic.nodes) == expected
    assert len(display.edges) - len(semantic.edges) == 2 * expected
    if expected:
        note, alternative = display.edges[-2:]
        branch = display.nodes[-1]
        assert (branch.kind, branch.label) == ("unresolved_alternative", withheld)
        assert (alternative.source, alternative.target, alternative.kind) == (
            "n_rule",
            branch.id,
            "unresolved_alternative",
        )
        assert (note.source, note.target, note.kind) == (
            branch.id,
            "n_scope_issue",
            "scope_note",
        )
        assert note.anchors == alternative.anchors == branch.anchors
        assert validated.artifact.sources[0].recover_text(note.anchors[0]) == withheld


@pytest.mark.parametrize("connective", ["and", "and possibly"])
def test_scope_note_uses_the_alternative_bracketing_its_connective(connective):
    first = "If a permit arrives"
    promise = "a deposit is promised"
    payment = "a payment is received"
    receipt = "the clerk must issue a receipt"
    raw = f"{first} or {promise}, {connective} {payment}, {receipt}.".encode()
    selection = prepare_selection(ingest_source("selection", raw))
    draft = Draft()
    alternative = group_tests(
        draft, "all", [leaf(draft, promise), leaf(draft, payment)]
    )
    tests = group_tests(draft, "any", [leaf(draft, first), alternative])
    rule = guarded(
        draft, tests, draft.node("effect", receipt, value="require"), (receipt,)
    )
    issue = draft.node(
        "issue", connective, value="ambiguous", reason="The scope is unresolved."
    )
    proposal = draft.proposal(selection, rule, issue)
    with pytest.raises(CompilerError, match="GROUP_SCOPE_UNVERIFIED"):
        ground_proposal(selection, proposal)
    # Historical graphs can carry an explicit split alongside a scope note.
    validated, _ = _resolve_candidate(selection, proposal)
    view = project_for_rendering(validated)
    (note,) = (edge for edge in view.edges if edge.kind == "scope_note")
    assert note.source == "n_" + (alternative[0] if connective == "and" else rule)
    assert note.target == "n_" + issue
    assert view.sources[0].recover_text(note.anchors[0]) == connective


@pytest.mark.parametrize("space", [" ", "\u00a0"])
def test_unresolved_conduct_is_drawn_next_to_its_supported_alternative(space):
    raw = (
        "61. Whoever, being aware of facts that make any group a prohibited group, "
        f"intentionally joins that group,{space}or continues in it, is said to be a member of "
        "a prohibited group."
    ).encode()
    validated = analyze(raw).validated
    changed = validated.artifact.model_copy(
        update={
            "nodes": tuple(
                n.model_copy(
                    update={
                        "reason": "The reach of the requirement of intention is unclear."
                    }
                )
                if isinstance(n, Issue)
                else n
                for n in validated.artifact.nodes
            )
        }
    )
    assert (
        project_for_rendering(validate_artifact(changed)).edges
        == project_for_rendering(validated).edges
    )
    native = project(validated)
    view = project_for_rendering(validated)
    assert view.status == "partial" and view.roots == native.roots
    assert view.edges[: len(native.edges)] == native.edges
    source = view.sources[0]
    nodes = {node.id: node for node in view.nodes}
    (route,) = [edge for edge in view.edges if edge.kind == "unresolved_alternative"]
    assert {
        nodes[e.target].label
        for e in view.edges
        if e.kind == "member" and e.source == route.source
    } == {
        "being aware of facts that make any group a prohibited group",
        "intentionally joins that group",
    }
    branch = nodes[route.target]
    assert (
        branch.label == source.recover_text(branch.anchors[0]) == "or continues in it"
    )
    (note,) = [e for e in view.edges if e.source == branch.id]
    assert note.kind == "scope_note" and note.anchors == nodes[note.target].anchors
    assert tuple(map(source.recover_text, nodes[note.target].anchors)) == (
        "intentionally",
        "or continues in it",
    )
    assert f'{route.id}@-.-|"unresolved alternative"|' in to_mermaid(view)


@pytest.mark.parametrize("connector", [b"or", b"\r\n  OR"])
def test_withheld_clause_exposes_the_connective_outside_its_span(connector):
    validated = analyze(
        b"57. Whoever falsely personates another, and in such assumed character "
        b"makes any admission or statement, or confesses judgment, or causes any "
        b"process to be issued, or becomes bail or security, "
        + connector
        + b" does any other act "
        b"in any suit or criminal prosecution, shall be punished with imprisonment "
        b"for a term which may extend to 2 years, or with fine, or with both."
    ).validated
    native = project(validated)
    view = project_for_rendering(validated)
    assert view.status == "partial" and view.roots == native.roots
    assert view.edges[: len(native.edges)] == native.edges
    (note,) = [edge for edge in view.edges if edge.kind == "scope_note"]
    (route,) = [edge for edge in view.edges if edge.kind == "unresolved_alternative"]
    nodes = {node.id: node for node in view.nodes}
    atom = nodes[route.source]
    assert atom.kind == "atom"
    assert atom.label.startswith("in such assumed character")
    assert route.target == note.source
    branch, disjunction = map(view.sources[0].recover_text, route.anchors)
    assert branch.endswith("becomes bail or security")
    assert nodes[route.target].label == branch
    assert disjunction == connector.decode().strip()
    assert route.anchors[:1] == note.anchors
    assert nodes[note.target].anchors == note.anchors


@pytest.mark.parametrize("cited_occurrences", [1, 2])
def test_shared_conditions_render_once_without_losing_citation_targets(
    cited_occurrences,
):
    public_subject = "if the person to be detained, or the person released"
    private_subject = "if the person to be detained or released"
    charge = "is charged with an offence punishable with"
    public_case = f"{public_subject}, {charge} a fine"
    private_detail = (
        "imprisonment for not more than three years where the offence is aggravated "
        "by repeated conduct and no exemption applies"
    )
    private_case = f"{private_subject}, {charge} {private_detail}"
    raw = (
        "A person obstructs a gate, or attempts to obstruct it —\n"
        "(a) shall be punished with a fine;\n"
        f"(b) {public_case}, shall close it and shall also be liable to fine;\n"
        f"(c) {private_case}, shall report it.\n"
        "An unrelated issue. See the conduct."
    ).encode()
    source = ingest_source("selection", raw)

    def span(phrase: str) -> Anchor:
        data = phrase.encode()
        start = raw.index(data)
        return Anchor(source_id=source.id, start=start, end=start + len(data))

    roots = []
    nodes: list[Node] = []
    conduct = span("obstructs a gate")
    for key, tier, penalty, effect_id in (
        ("public", public_case, "shall close it", "close"),
        ("fine", public_case, "shall also be liable to fine", "pay"),
        ("private", private_case, "shall report it", "public_shared"),
    ):
        case = span(tier)
        sanction = span(penalty)
        test = Atom(id=f"{key}_conduct", kind="atom", anchors=(conduct,))
        dependency = Reference(
            id=f"{key}_dependency",
            kind="reference",
            resolution="outside_selection",
            anchors=(case,),
        )
        limit = Atom(
            id=f"{key}_case",
            kind="atom",
            anchors=(case,),
            references=(Link(to=dependency.id, anchors=(case,)),),
        )
        guard = All(
            id=f"{key}_tests",
            kind="all",
            anchors=(conduct, case),
            members=(
                Link(to=test.id, anchors=(conduct,)),
                Link(to=limit.id, anchors=(case, case)),
            ),
        )
        effect = Effect(
            id=effect_id, kind="effect", mode="require", anchors=(sanction,)
        )
        rule = Conditional(
            id=key,
            kind="conditional",
            anchors=(conduct, case, sanction),
            condition=Link(to=guard.id, anchors=guard.anchors),
            then=Link(to=effect.id, anchors=effect.anchors),
        )
        nodes.extend((rule, guard, test, limit, dependency, effect))
        roots.append(rule.id)
    for key, phrase in (
        ("attempt", "or attempts to obstruct it"),
        ("opening", "shall be punished with a fine"),
        ("other", "An unrelated issue"),
    ):
        nodes.append(
            Issue(
                id=key,
                kind="issue",
                status="ambiguous",
                reason="Scope unclear.",
                anchors=(span(phrase),),
            )
        )
        roots.append(key)
    citation = (span("the conduct"),)
    refs = tuple(
        Reference(
            id=f"reference_{key}",
            kind="reference",
            resolution="local",
            anchors=citation,
            target=Link(to=f"{key}_conduct", anchors=(*citation, span(passage))),
        )
        for key, passage in (("fine", public_case), ("private", private_case))[
            :cited_occurrences
        ]
    )
    nodes.extend(refs)
    nodes.append(
        Effect(
            id="reader",
            kind="effect",
            mode="state",
            anchors=(span("See the conduct"),),
            references=tuple(Link(to=ref.id, anchors=ref.anchors) for ref in refs),
        ),
    )
    roots.append("reader")
    validated = validate_artifact(
        Artifact(
            schema_version="yuho.semantic-ast/v1",
            status="partial",
            sources=(source,),
            roots=tuple(roots),
            nodes=tuple(nodes),
        )
    )
    original = project(validated)
    view = project_for_rendering(validated)
    original_links = [edge for edge in original.edges if edge.kind == "refers_to"]
    visible_links = [edge for edge in view.edges if edge.kind == "refers_to"]
    assert [(e.id, e.ast_id, e.target, e.anchors) for e in visible_links] == [
        (e.id, e.ast_id, e.target, e.anchors) for e in original_links
    ]
    if cited_occurrences == 2:
        assert view.roots == original.roots
        assert [e.source for e in visible_links] == ["n_reference_fine"] * 2
        assert tuple(source.recover_text(e.anchors[-1]) for e in visible_links) == (
            public_case,
            private_case,
        )
        (mention,) = [e for e in view.edges if e.source == "n_reader"]
        assert mention.target == "n_reference_fine" and mention.anchors == citation
        assert len(view.edges) == len(original.edges) - 1
        assert [(n.id, n.anchors) for n in view.nodes] == [
            (n.id, n.anchors) for n in original.nodes if n.id != "n_reference_private"
        ]
        return
    assert visible_links == original_links
    (heading,) = [node for node in view.nodes if node.kind == "shared_conditions"]
    assert heading.id != "n_public_shared"
    assert [
        (edge.target, edge.anchors) for edge in view.edges if edge.kind == "shared_test"
    ] == [("n_fine_conduct", (conduct,))]
    subject_node, charge_node = [
        node for node in view.nodes if node.kind == "case_wording"
    ]
    assert subject_node.label == public_subject
    assert charge_node.label == charge
    assert tuple(map(source.recover_text, subject_node.anchors)) == (
        public_subject,
        private_subject,
    )
    assert tuple(map(source.recover_text, charge_node.anchors)) == (charge, charge)
    assert [
        (edge.source, edge.target) for edge in view.edges if edge.kind == "case_wording"
    ] == [(heading.id, subject_node.id), (subject_node.id, charge_node.id)]
    assert {
        edge.target: source.recover_text(edge.anchors[0])
        for edge in view.edges
        if edge.kind == "shared_case" and edge.source == charge_node.id
    } == {"n_public": public_case, "n_private": private_case}
    public_test = next(
        edge for edge in view.edges if edge.kind == "when" and edge.source == "n_public"
    )
    assert tuple(map(source.recover_text, public_test.anchors)) == (public_case,) * 2
    assert (
        next(node for node in view.nodes if node.id == "n_private_case").label
        == private_detail
    )
    assert {
        node.label
        for node in view.nodes
        if node.kind == "reference" and node.id.endswith("_dependency")
    } == {"Check the underlying offence and its available punishment"}
    assert [
        (edge.source, edge.target) for edge in view.edges if edge.kind == "then"
    ] == [
        ("n_public", "n_close"),
        ("n_public", "n_pay"),
        ("n_private", "n_public_shared"),
    ]
    attempt, opening = [edge for edge in view.edges if edge.kind == "scope_note"]
    (route,) = [edge for edge in view.edges if edge.kind == "unresolved_alternative"]
    assert (route.source, route.target) == (heading.id, attempt.source)
    assert attempt.target == "n_attempt" and route.anchors == attempt.anchors
    assert source.recover_text(attempt.anchors[0]) == "or attempts to obstruct it"
    assert (opening.source, opening.target, opening.label) == (
        heading.id,
        "n_opening",
        "relationship unresolved",
    )
    assert source.recover_text(opening.anchors[0]) == "shall be punished with a fine"
    assert next(node.label for node in view.nodes if node.id == opening.target) == (
        "Opening punishment (relationship to later tiers unresolved): shall be punished with a fine"
    )
    assert view == project_for_rendering(validated)
    assert project(validated) == original
    assert f'{attempt.id}@-.-|"scope unresolved"|' in to_mermaid(view)
    assert f'{opening.id}@-.-|"relationship unresolved"|' in to_mermaid(view)


def test_shared_conditions_require_identical_source_ranges():
    validated = compile_review(
        parse_review(
            b"IF\n  The licence is current\nTHEN\n  REQUIRE\n    Issue a notice\n\n"
            b"IF\n  The licence is current\nTHEN\n  REQUIRE\n    Publish the register\n"
        )
    )
    original = project(validated)
    copies = [node for node in original.nodes if node.label == "The licence is current"]
    assert len(copies) == 2 and copies[0].anchors != copies[1].anchors
    assert project_for_rendering(validated) == original


@pytest.mark.parametrize("condition_has_local_reference", [False, True])
def test_cited_rules_reuse_a_shared_test_without_merging_their_destinations(
    condition_has_local_reference,
):
    common = "The officer issues written notice"
    raw = (
        f"{common}. The premises are open. The hearing is public. "
        "May make a compliance direction. May give an emergency direction. "
        "Apply to the first direction or the second direction. The register identifies the issuer."
    ).encode()
    selection = prepare_selection(ingest_source("selection", raw))
    draft = Draft()
    entry = draft.node("effect", "The register identifies the issuer", value="state")
    branches = []
    for criterion, consequence in (
        ("The premises are open", "May make a compliance direction"),
        ("The hearing is public", "May give an emergency direction"),
    ):
        notice = leaf(draft, common)
        if condition_has_local_reference:
            citation = "The officer"
            ref = draft.node("reference", citation, value="local")
            draft.link(notice[0], "mentions", ref, citation)
            draft.link(ref, "refers_to", entry, citation)
        tests = group_tests(draft, "all", [notice, leaf(draft, criterion)])
        effect = draft.node("effect", consequence, value="permit")
        branches.append(guarded(draft, tests, effect, (consequence,)))
    dependency = draft.node(
        "effect", "Apply to the first direction or the second direction", value="state"
    )
    for target, wording in zip(
        branches, ("the first direction", "the second direction"), strict=True
    ):
        ref = draft.node("reference", wording, value="local")
        draft.link(dependency, "mentions", ref, wording)
        draft.link(ref, "refers_to", target, wording)
    proposal = draft.proposal(selection, entry, *branches, dependency)
    with pytest.raises(CompilerError, match="GROUP_SCOPE_UNVERIFIED"):
        ground_proposal(selection, proposal)
    # These isolated sentences supply synthetic graph topology for projection.
    validated, _ = _resolve_candidate(selection, proposal)
    original = project(validated)
    view = project_for_rendering(validated)
    assert len([node for node in original.nodes if node.label == common]) == 2
    citations = [edge for edge in view.edges if edge.kind == "refers_to"]
    assert citations == [edge for edge in original.edges if edge.kind == "refers_to"]
    assert view.roots == original.roots
    if condition_has_local_reference:
        assert view.edges == original.edges
        return
    (shared,) = [node for node in view.nodes if node.label == common]
    incoming = [edge for edge in view.edges if edge.target == shared.id]
    assert len(incoming) == 2 and all(edge.kind == "member" for edge in incoming)
    assert all(edge.anchors == shared.anchors for edge in incoming)
    assert [edge.target for edge in citations] == [f"n_{key}" for key in branches]


def test_vehicle_punishment_and_licence_discretion_share_one_guard():
    raw = (
        "63.—(1) Whoever voluntarily assists in concealing or disposing of or making away "
        "with property which she knows or has reason to believe to be stolen property or "
        "property obtained in whole or in part through any criminal offence involving fraud "
        "or dishonesty, shall be punished with imprisonment for a term which may extend to "
        "4 years, or with fine, or with both.\r\n"
        "(2) If the property mentioned in subsection (1) is a motor vehicle or any component "
        "part of a motor vehicle as defined in section 39A(3), a person convicted of an "
        "offence under this section —\r\n"
        "  (a) shall be punished with imprisonment for a term which may extend to 6 years, "
        "and shall also be liable to fine; and\r\n"
        "  (b) may be disqualified for such period as the court may order from the date of "
        "her release from imprisonment from holding or obtaining a driving licence under "
        "the Transport Act 2005."
    ).encode()
    validated = analyze(raw).validated
    original = project(validated)
    view = project_for_rendering(validated)
    assert view.status == "partial"
    (source,) = view.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in view.nodes}
    (shared,) = [node for node in view.nodes if node.kind == "shared_conditions"]
    shared_targets = [
        nodes[edge.target]
        for edge in view.edges
        if edge.kind == "shared_test" and edge.source == shared.id
    ]
    assert [node.kind for node in shared_targets] == ["atom", "any"]
    penalty, licence = [
        nodes[edge.target]
        for edge in view.edges
        if edge.kind == "then" and edge.source == shared.id
    ]
    assert penalty.kind == "sanction_group" and penalty.label == "APPLY TOGETHER"
    assert licence.label.startswith("PERMIT: may be disqualified")
    assert [
        nodes[edge.target].label
        for edge in view.edges
        if edge.kind == "sanction" and edge.source == penalty.id
    ] == [
        "REQUIRE: shall be punished with imprisonment for a term which may extend to 6 years",
        "STATE: shall also be liable to fine",
    ]

    first, second = [e for e in view.edges if e.kind == "scope_note"]
    assert nodes[first.source].label.endswith("4 years, or with fine, or with both")
    assert second.source == penalty.id and first.target == second.target
    assert first.anchors == second.anchors
    assert source.recover_text(first.anchors[0]) == "(2)"
    (citation,) = [e for e in view.edges if e.kind == "refers_to"]
    assert citation in original.edges
    assert {(e.target, e.anchors) for e in original.edges if e.kind == "refers_to"} == {
        (citation.target, citation.anchors)
    }

    # A withheld fragment elsewhere does not establish a relationship between the penalties.
    unrelated = Anchor(source_id=source.id, start=0, end=3)
    artifact = validated.artifact
    relocated = validate_artifact(
        artifact.model_copy(
            update={
                "nodes": tuple(
                    node.model_copy(update={"anchors": (unrelated,)})
                    if isinstance(node, Issue)
                    else node
                    for node in artifact.nodes
                )
            }
        )
    )
    assert not any(
        e.kind == "scope_note" for e in project_for_rendering(relocated).edges
    )


def test_additional_penalty_cites_same_rule_after_sharing_its_guard():
    raw = (
        "41.—(1) Whoever does any act with the intention of causing death and under "
        "such circumstances that if she by that act caused death she would be guilty of "
        "murder, shall be punished with imprisonment for a term which may extend to 9 "
        "years, and shall also be liable to fine; and if hurt is caused to any person by "
        "such act, the offender shall be punished with —\n"
        "  (a) imprisonment for life and shall also be liable to caning; or\n"
        "  (b) imprisonment for a term which may extend to 11 years, and shall also be "
        "liable to fine, or to caning or to both.\n"
        "(2) When any person offending under this section is under sentence of imprisonment "
        "for life, she may, if hurt is caused, be punished with death."
    ).encode()
    validated = analyze(raw).validated
    original = project(validated)
    view = project_for_rendering(validated)
    assert view.status == "partial"
    (source,) = view.sources
    nodes = {node.id: node for node in view.nodes}
    (citation,) = [e for e in original.edges if e.kind == "refers_to"]
    assert [e for e in view.edges if e.kind == "refers_to"] == [citation]
    shared = nodes[citation.target]
    assert shared.kind == "shared_conditions"
    (case,) = [e for e in view.edges if e.kind == "shared_case"]
    assert case.source == shared.id
    (when,) = [e for e in view.edges if e.kind == "when" and e.source == case.target]
    assert (
        source.recover_text(when.anchors[0])
        == "if hurt is caused to any person by such act"
    )
    penalties = [
        e.target
        for e in view.edges
        if e.kind == "then" and e.source in {case.target, shared.id}
    ]
    notes = [e for e in view.edges if e.kind == "scope_note"]
    assert [e.source for e in notes] == penalties
    assert notes[0].target == notes[1].target
    assert all(source.recover_text(e.anchors[0]) == "; and" for e in notes)


def test_shared_heading_does_not_turn_a_branch_citation_into_a_cycle():
    validated = analyze(
        b"71. Whoever commits depredation, or makes preparations to commit depredation, "
        b"on the territories of any power in alliance or at peace with the Government, "
        b"shall be punished with imprisonment for a term which may extend to 3 years, and "
        b"shall also be liable to a fine, and any property used, or intended to be used, "
        b"in committing such depredation, or acquired by such depredation, shall be forfeited."
    ).validated
    original = project(validated)
    view = project_for_rendering(validated)
    assert view.status == "interpreted"
    (citation,) = [edge for edge in original.edges if edge.kind == "refers_to"]
    assert citation.target in original.roots
    assert view.roots == original.roots and view.edges == original.edges
    assert not any(node.kind == "shared_conditions" for node in view.nodes)


def test_adjacent_punishments_need_a_link_to_the_earlier_condition():
    validated = analyze(
        b"75. Whoever is engaged or hired, or offers or attempts to be hired or engaged, "
        b"to do or assist in doing any of the acts specified in section 9B, shall be "
        b"punished with imprisonment for a term which may extend to 3 years, or with fine, "
        b"or with both; and whoever, being so engaged or hired as aforesaid, goes armed, or "
        b"engages or offers to go armed, with any deadly weapon, or with anything which "
        b"used as a weapon of offence is likely to cause death, shall be punished with "
        b"imprisonment for a term which may extend to 4 years, or with fine, or with both."
    ).validated
    view = project_for_rendering(validated)
    assert view.status == "partial"
    first, second = [e for e in view.edges if e.kind == "scope_note"]
    assert first.target == second.target and first.source != second.source
    assert view.sources[0].recover_text(first.anchors[0]) == "and whoever"
    assert {e.source for e in (first, second)} == {
        e.target for e in view.edges if e.kind == "then"
    }
    fabricated = validated.artifact.model_copy(
        update={
            "nodes": tuple(
                n.model_copy(update={"target": None, "resolution": "outside_selection"})
                if isinstance(n, Reference) and n.target is not None
                else n
                for n in validated.artifact.nodes
            )
        }
    )
    detached = project_for_rendering(validate_artifact(fabricated))
    assert not any(e.kind == "scope_note" for e in detached.edges)


def test_explicit_alternative_is_projected(raw_artifact):
    data = raw_artifact("conditional")
    source = data["sources"][0]
    start = len(source["text"].encode()) + 1
    source["text"] += " Otherwise, the holder may keep a copy."
    source["sha256"] = sha256(source["text"].encode()).hexdigest()
    end = len(source["text"].encode())
    text_anchor = {
        "source_id": "selection",
        "start": start + len("Otherwise, "),
        "end": end,
    }
    cue_anchor = {
        "source_id": "selection",
        "start": start,
        "end": start + len("Otherwise"),
    }
    data["nodes"][0]["anchors"][0]["end"] = end
    data["nodes"][0]["otherwise"] = {"to": "copy", "anchors": [cue_anchor]}
    data["nodes"].append(
        {"id": "copy", "kind": "effect", "mode": "permit", "anchors": [text_anchor]}
    )
    graph = project(load_artifact(json.dumps(data).encode()))
    assert [
        (e.source, e.target, e.kind) for e in graph.edges if e.kind == "otherwise"
    ] == [
        ("n_rule", "n_copy", "otherwise"),
    ]


def test_reading_view_shows_shared_regulatory_power_before_distinct_options():
    raw = (
        "(1) A Board may make rules for carrying out this Part and, without limiting "
        "such general power, may make rules for all or any of the following purposes:\r\n"
        "  (a) accrediting café operators;\r\n"
        "  (b) maintaining registers.\r\n"
        "(2) Without limiting subsection (1), A Board may make rules to provide for "
        "the recognition of operators, including any requirements —\r\n"
        "  (a) relating to notices required by section 4; and\r\n"
        "  (b) that operators keep a register."
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    graph = project_for_rendering(result.validated)
    full = project(result.validated)
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    assert result.diagram == to_mermaid(graph)
    assert result.diagram.startswith("flowchart LR\n")
    assert "@-.->" in result.diagram
    assert result.source_map == source_map(graph)
    (heading,) = [node for node in graph.nodes if node.kind == "scope"]
    assert [source.recover_text(anchor) for anchor in heading.anchors] == [
        "A Board may make rules",
        "for all or any of the following purposes",
    ]
    assert heading.id in graph.roots and "all or any" in heading.label
    by_id = {node.id: node for node in graph.nodes}
    purpose_edges = [
        edge
        for edge in graph.edges
        if edge.kind == "scope" and edge.source == heading.id
    ]
    assert [by_id[e.target].label for e in purpose_edges] == [
        "accrediting café operators",
        "maintaining registers",
    ]
    for edge in purpose_edges:
        assert (
            source.recover_text(by_id[edge.target].anchors[0])
            == by_id[edge.target].label
        )
        assert by_id[edge.target].ast_id == edge.ast_id
        assert by_id[edge.target].id not in graph.roots
        assert set(heading.anchors).issubset(edge.anchors)
    (citation,) = [
        edge
        for edge in graph.edges
        if edge.kind == "refers_to" and edge.source == heading.id
    ]
    assert (
        source.recover_text(citation.anchors[0])
        == "without limiting such general power"
    )
    assert citation.target == full.roots[0]
    scopes = [
        edge
        for edge in graph.edges
        if edge.kind == "scope" and edge.source != heading.id
    ]
    assert len(scopes) == 2
    assert scopes[0].source == scopes[1].source
    assert scopes[0].source in graph.roots
    assert len(full.nodes) == len(graph.nodes) + 3
    assert len(full.edges) == len(graph.edges) + 3
    for edge, expected in zip(
        scopes, ("relating to notices", "that operators"), strict=True
    ):
        option = by_id[edge.target]
        original = next(node for node in full.nodes if node.id == option.id)
        assert set(original.anchors) == set(option.anchors)
        assert source.recover_text(option.anchors[0]).startswith(expected)
        assert expected in option.label
        assert by_id[edge.source].label.startswith("PERMIT: A Board may")
        assert edge.target not in graph.roots
        reference = next(node for node in full.nodes if node.ast_id == edge.ast_id)
        assert all(anchor in edge.anchors for anchor in reference.anchors)
    assert any(node.label == "Check section 4" for node in graph.nodes)

    # An option with two distinct local targets needs both citation paths.
    owner = next(
        node for node in artifact.nodes if node.id == by_id[scopes[0].target].ast_id
    )
    ref = next(node for node in artifact.nodes if node.id == scopes[0].ast_id)
    assert isinstance(owner, Effect) and isinstance(ref, Reference) and ref.target
    extra = ref.model_copy(
        update={
            "id": "another_reference",
            "target": ref.target.model_copy(update={"to": artifact.roots[0]}),
        }
    )
    expanded = owner.model_copy(
        update={
            "references": (
                *owner.references,
                owner.references[0].model_copy(update={"to": extra.id}),
            )
        }
    )
    with_second_link = artifact.model_copy(
        update={
            "nodes": (
                *(expanded if node.id == owner.id else node for node in artifact.nodes),
                extra,
            ),
        }
    )
    display = project_for_rendering(validate_artifact(with_second_link))
    assert [
        (edge.ast_id, edge.target)
        for edge in display.edges
        if edge.source == f"n_{ref.id}" and edge.kind == "refers_to"
    ] == [
        (ref.id, f"n_{ref.target.to}"),
        (extra.id, f"n_{artifact.roots[0]}"),
    ]
    assert not any(
        edge.kind == "scope" and edge.target == scopes[0].target
        for edge in display.edges
    )


def test_reading_view_keeps_the_substantive_penalty_limit_in_a_long_label():
    terms = (
        "a fine not exceeding $37,500 or imprisonment for a term "
        "not exceeding 24 months or both"
    )
    raw = (
        "(1) The Board may make regulations for carrying out this Division and, "
        "without limiting such general power, may make regulations for the following purposes:\n"
        "  (a) licensing operators;\n"
        "  (b) prescribing forms.\n"
        "(2) Regulations made under this section may provide that a contravention of "
        "a specified provision shall be an offence and may provide penalties for "
        + terms
        + "."
    ).encode()
    result = analyze(raw)
    assert result.validated.artifact.status == "interpreted"
    (penalty,) = [
        node
        for node in project_for_rendering(result.validated).nodes
        if "may provide penalties for" in node.label
    ]
    assert penalty.label.endswith(terms)
    assert len(penalty.label) <= 160


def test_reading_view_keeps_the_opening_qualifier_when_showing_trailing_evidence():
    raw = (
        "Where —\n"
        "  (a) the inspector, after reviewing the reports received from the registrar "
        "and reviewing the delivery index, did not examine the annex that is in the "
        "possession or under the control of the operator; and\n"
        "  (b) the inspection ends,\n"
        "the inspector must submit a report."
    ).encode()
    result = analyze(raw)
    assert result.validated.artifact.status == "interpreted"
    base = project(result.validated)
    rendered = project_for_rendering(result.validated)
    (opening,) = (n for n in base.nodes if n.label.startswith("the inspector,"))
    (displayed,) = (n for n in rendered.nodes if n.id == opening.id)
    assert "did not examine" in displayed.label
    assert displayed.label.endswith("under the control of the operator")
    assert displayed.label.startswith(opening.label.removesuffix("…"))
    assert displayed.anchors == opening.anchors


STALL = (
    "“stall” means a pitch, table, cart or kiosk in a market from which goods are "
    "offered for sale to the public on any day on which the market is open, but only "
    "while the vendor who holds the permit for it is present"
)
AWNING = (
    ", and any awning, shelf, crate, barrow or rack that the vendor has fixed to it or "
    "placed beside it for the purpose of displaying, storing or weighing those goods, "
    "whether or not the market is open at the time and whether or not the vendor is present"
)


def _defined(text: str):
    data = text.encode()
    start = data.index(b" means ") + len(b" means ")

    def span(first: int, last: int) -> dict[str, object]:
        return {"source_id": "selection", "start": first, "end": last}

    node = {
        "id": "d",
        "kind": "definition",
        "anchors": [span(0, len(data))],
        "mode": "means",
        "term": [span(0, start - len(b" means "))],
        "meaning": [span(start, len(data))],
    }
    source = {
        "id": "selection",
        "text": text,
        "sha256": sha256(data).hexdigest(),
        "metadata": {},
    }
    document = {
        "schema_version": "yuho.semantic-ast/v1",
        "sources": [source],
        "status": "interpreted",
        "roots": ["d"],
        "nodes": [node],
    }
    return project_for_rendering(load_artifact(json.dumps(document).encode()))


def test_long_definition_is_wrapped_not_cut():
    (node,) = _defined(STALL).nodes
    assert node.label == STALL and node.wrap and "<br/>" in to_mermaid(_defined(STALL))


def test_very_long_definition_shows_its_whole_meaning_below():
    graph = _defined(STALL + AWNING)
    head, *cards = graph.nodes
    assert head.label == "“stall” means: Full wording shown below"
    assert {card.kind for card in cards} == {"wording"}
    assert (
        " ".join(card.label for card in cards) == (STALL + AWNING).split(" means ")[1]
    )
    assert not any(node.label.endswith("…") for node in graph.nodes)
