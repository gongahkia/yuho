"""Lower authored review notation to the grounded semantic AST."""

import re
from dataclasses import dataclass
from typing import Literal, TypeGuard

from .ast import (
    SCHEMA_VERSION,
    All,
    Any,
    Artifact,
    Atom,
    Conditional,
    Definition,
    Effect,
    ExceptionModifier,
    Link,
    Mode,
    Node,
    Not,
    Qualified,
    Reference,
    SubjectTo,
)
from .diagnostics import CompilerError, Diagnostic
from .enrich import enrich, review_penalty_group
from .review_parser import (
    COMPARISON_KEYWORDS,
    GROUP_KEYWORDS,
    SCOPE_KEYWORD,
    ReviewConditional,
    ReviewLine,
    ReviewNode,
    ReviewSyntax,
    is_source_reference,
    split_source_references,
)
from .source import Anchor
from .validate import MAX_NODES, ValidatedArtifact, validate_artifact

_MODES: dict[str, Mode] = {
    "REQUIRE": "require",
    "PERMIT": "permit",
    "PROHIBIT": "prohibit",
    "STATE": "state",
}
_DEFINITIONS: dict[str, Literal["means", "includes", "excludes"]] = {
    "MEANS": "means",
    "INCLUDES": "includes",
    "EXCLUDES": "excludes",
}
_CONNECTIVES = frozenset({"AND", "OR"})
_QUALIFIERS = frozenset({"UNLESS", "ONLY IF", "SUBJECT TO"})
_PHRASE_OPERATORS = COMPARISON_KEYWORDS | _CONNECTIVES
_GROUPING = {
    "Both of the following hold": "AND",
    "All of the following": "AND",
    "One of the following holds": "OR",
    "Any of the following": "OR",
}
_REFERENCE_TARGET = re.compile(r"Reference target [1-9][0-9]*")


@dataclass(frozen=True, slots=True)
class _Definition:
    term: ReviewLine
    clause: ReviewLine
    mode: Literal["means", "includes", "excludes"]


type _Statement = ReviewNode | _Definition


def _anchor(node: _Statement) -> Anchor:
    if isinstance(node, _Definition):
        return node.term.anchor
    return node.condition.anchor if isinstance(node, ReviewConditional) else node.anchor


def _error(node: _Statement, message: str) -> CompilerError:
    anchor = _anchor(node)
    return CompilerError(
        Diagnostic(
            "REVIEW_LOWERING",
            message,
            ("bytes", anchor.start, anchor.end),
            source_id=anchor.source_id,
        )
    )


def _span(first: Anchor, last: Anchor) -> Anchor:
    return Anchor(source_id=first.source_id, start=first.start, end=last.end)


def _test_span(body: tuple[ReviewNode, ...]) -> Anchor:
    last = body[-1]
    while isinstance(last, ReviewLine) and last.children:
        last = last.children[-1]
    return _span(_anchor(body[0]), _anchor(last))


def _test_operator(node: ReviewNode) -> str | None:
    if isinstance(node, ReviewLine) and node.keyword in _CONNECTIVES:
        return node.keyword
    return None


def _is_exception_wording(node: ReviewNode) -> TypeGuard[ReviewLine]:
    return isinstance(node, ReviewLine) and node.text.strip() == "Exception wording"


def _phrase_span(
    body: tuple[ReviewNode, ...],
    anchor: Anchor,
    *,
    allow_operators: bool = True,
    penalty_group: ReviewLine | None = None,
) -> Anchor:
    """Keep the written wording, including options and bounds, in one span."""
    pending = list(reversed(body))
    last = anchor
    operators = _PHRASE_OPERATORS if allow_operators else frozenset()
    while pending:
        item = pending.pop()
        if _is_exception_wording(item):
            raise _error(item, "Place Exception wording after the UNLESS test.")
        if is_source_reference(item):
            raise _error(item, "Place the source reference directly under its clause.")
        if not allow_operators and _reference_directive(item) is not None:
            raise _error(
                item, "Put one scope marker after the citation at the same indentation."
            )
        if not isinstance(item, ReviewLine) or (
            item.keyword is not None
            and item.keyword not in operators
            and item is not penalty_group
        ):
            message = (
                "Expected prose, a connective, or a comparison here."
                if allow_operators
                else "Expected one reference in prose."
            )
            raise _error(item, message)
        last = item.anchor
        pending.extend(reversed(item.children))
    return _span(anchor, last)


def _statement_groups(
    body: tuple[ReviewNode, ...],
) -> list[tuple[_Statement, list[ReviewLine]]]:
    groups: list[tuple[_Statement, list[ReviewLine]]] = []
    for node in body:
        if (
            isinstance(node, ReviewLine)
            and node.keyword is not None
            and node.keyword in _DEFINITIONS
        ):
            term, qualifiers = groups[-1] if groups else (None, [])
            if (
                not isinstance(term, ReviewLine)
                or term.keyword is not None
                or term.children
                or qualifiers
            ):
                raise _error(node, "Put the definition's term on the preceding line.")
            groups[-1] = (_Definition(term, node, _DEFINITIONS[node.keyword]), [])
            continue
        if not isinstance(node, ReviewLine) or node.keyword not in _QUALIFIERS:
            groups.append((node, []))
            continue
        if not groups:
            raise _error(
                node, "A qualifier needs a preceding statement at this indentation."
            )
        statement, qualifiers = groups[-1]
        if isinstance(statement, ReviewLine) and statement.keyword == "AND":
            raise _error(node, "Align the qualifier with its statement inside AND.")
        qualifiers.append(node)
    return groups


def _reference_target(node: ReviewLine) -> str | None:
    match = _REFERENCE_TARGET.fullmatch(node.text.strip())
    return match[0] if match else None


def _reference_directive(node: ReviewNode) -> str | None:
    if not isinstance(node, ReviewLine) or node.keyword is not None:
        return None
    text = node.text.strip()
    if text in {"Outside this selection", "Unresolved in this selection"}:
        return text
    if text == "See Reference target" or text.startswith("See Reference target "):
        if _REFERENCE_TARGET.fullmatch(text.removeprefix("See ")) is None:
            raise _error(node, "Use See Reference target followed by its number.")
        return text
    return None


class _Lowerer:
    def __init__(self) -> None:
        self.nodes: list[Node] = []
        self.penalty_groups: dict[str, ReviewLine] = {}
        self.reference_targets: dict[str, tuple[Anchor, Link]] = {}
        self.pending_references: list[tuple[int, Reference, ReviewNode, str]] = []

    def _id(self) -> str:
        if len(self.nodes) == MAX_NODES:
            raise CompilerError(Diagnostic("RESOURCE_LIMIT", "Too many nodes."))
        return f"review_{len(self.nodes) + 1}"

    def _add(self, node: Node) -> Link:
        self.nodes.append(node)
        return Link(to=node.id, anchors=node.anchors)

    def mark_target(self, label: str, head: ReviewLine, target: Link) -> Link:
        previous = self.reference_targets.get(label)
        if previous is None:
            self.reference_targets[label] = (head.anchor, target)
        elif previous[0] != head.anchor:
            raise _error(head, f"Duplicate {label}.")
        # A test can be lowered more than once for shared IF consequences.
        return target

    def reference(self, head: ReviewLine) -> Link:
        if not head.children:
            raise _error(head, "Expected an indented statutory citation.")
        *body, last = head.children
        directive = _reference_directive(last)
        if directive is None:
            body.append(last)
        elif not body or not isinstance(last, ReviewLine) or last.children:
            raise _error(
                last, "Put the scope marker on its own line after the citation."
            )
        wording = _phrase_span(tuple(body), _anchor(body[0]), allow_operators=False)
        reference = Reference(
            id=self._id(),
            kind="reference",
            anchors=(wording,),
            resolution=(
                "outside_selection"
                if directive == "Outside this selection"
                else "unresolved"
            ),
        )
        if directive is not None and directive.startswith("See "):
            self.pending_references.append(
                (len(self.nodes), reference, last, directive.removeprefix("See "))
            )
        link = self._add(reference)
        evidence: tuple[Anchor, ...] = (head.anchor, wording)
        if directive:
            evidence += (_anchor(last),)
        return Link(to=link.to, anchors=evidence)

    def clause(
        self, body: tuple[ReviewNode, ...]
    ) -> tuple[tuple[ReviewNode, ...], tuple[Link, ...]]:
        wording, annotations = split_source_references(body)
        references = []
        for node in annotations:
            if not isinstance(node, ReviewLine) or not is_source_reference(node):
                raise _error(
                    node, "Place source references at the end of their clause."
                )
            references.append(self.reference(node))
        return wording, tuple(references)

    def resolve_references(self) -> None:
        for index, reference, directive, label in self.pending_references:
            entry = self.reference_targets.get(label)
            if entry is None:
                raise _error(directive, f"No local declaration for {label}.")
            evidence, target = entry
            anchors = tuple(
                sorted((evidence, _anchor(directive)), key=lambda a: a.start)
            )
            self.nodes[index] = reference.model_copy(
                update={
                    "resolution": "local",
                    "target": Link(to=target.to, anchors=anchors),
                }
            )

    def test(
        self,
        body: tuple[ReviewNode, ...],
        context: tuple[Anchor, ...] = (),
        group: ReviewLine | None = None,
    ) -> Link:
        if not body:
            raise CompilerError(Diagnostic("REVIEW_LOWERING", "Expected a test."))
        for item in body:
            if _is_exception_wording(item):
                raise _error(item, "Place Exception wording after the UNLESS test.")
        boundary = next(
            (i for i, item in enumerate(body) if _test_operator(item)), len(body)
        )
        if boundary == 0:
            raise _error(body[0], "Expected a test before the connective.")
        operand = self.predicate(body[:boundary], context)
        operators = body[boundary:]
        connective = _test_operator(operators[0]) if operators else None
        if group is not None:
            label = group.text.strip()
            if connective != _GROUPING[label] or (
                label == "Both of the following hold" and len(operators) != 1
            ):
                raise _error(group, "The written group needs matching connectives.")
        if connective is None:
            return operand

        members = [operand]
        anchors = [group.anchor] if group else []
        for item in operators:
            if not isinstance(item, ReviewLine) or item.keyword != connective:
                raise _error(item, "Group mixed AND and OR tests with indentation.")
            right = self.test(item.children, context)
            anchors.append(item.anchor)
            members.append(Link(to=right.to, anchors=(item.anchor, *right.anchors)))
        return self.logical_test(connective, tuple(anchors), tuple(members))

    def logical_test(
        self,
        connective: str,
        anchors: tuple[Anchor, ...],
        members: tuple[Link, ...],
    ) -> Link:
        if connective == "AND":
            return self._add(
                All(
                    id=self._id(),
                    kind="all",
                    anchors=anchors,
                    members=members,
                )
            )
        return self._add(
            Any(
                id=self._id(),
                kind="any",
                anchors=anchors,
                members=members,
            )
        )

    def explicit_test_group(
        self, group: ReviewLine, context: tuple[Anchor, ...]
    ) -> Link:
        if group.keyword == "BOTH" and len(group.children) != 2:
            raise _error(group, "BOTH needs exactly two tests.")
        if len(group.children) < 2:
            raise _error(group, f"{group.keyword} needs at least two tests.")
        members = [
            Link(to=self.test((child,), context).to, anchors=(_test_span((child,)),))
            for child in group.children
        ]
        connective = "OR" if group.keyword == "ANY" else "AND"
        return self.logical_test(connective, (group.anchor,), tuple(members))

    def predicate(
        self, body: tuple[ReviewNode, ...], context: tuple[Anchor, ...]
    ) -> Link:
        first = body[0]
        if isinstance(first, ReviewLine) and (label := _reference_target(first)):
            if len(body) != 1 or not first.children:
                raise _error(first, "A reference target needs one indented test.")
            return self.mark_target(label, first, self.test(first.children, context))
        if isinstance(first, ReviewLine) and first.keyword in GROUP_KEYWORDS:
            if len(body) != 1:
                raise _error(body[1], "Use a connective after the test group.")
            return self.explicit_test_group(first, context)
        if isinstance(first, ReviewLine) and first.keyword in COMPARISON_KEYWORDS:
            if len(body) != 1:
                raise _error(body[1], "Use a connective after the comparison test.")
            wording, references = self.clause(first.children)
            if not wording:
                raise _error(first, "Expected wording for the comparison test.")
            return self._add(
                Atom(
                    id=self._id(),
                    kind="atom",
                    anchors=(*context, _phrase_span(wording, first.anchor)),
                    references=references,
                )
            )
        if isinstance(first, ReviewLine) and first.keyword == "NOT":
            if len(body) != 1:
                raise _error(body[1], "Use a connective after the NOT test.")
            operand = self.test(first.children, context)
            return self._add(
                Not(id=self._id(), kind="not", anchors=(first.anchor,), operand=operand)
            )

        prose = []
        for index, item in enumerate(body):
            if is_source_reference(item):
                raise _error(
                    item, "Place the source reference under the test it cites."
                )
            if not isinstance(item, ReviewLine) or item.keyword is not None:
                raise _error(item, "Expected prose or a NOT test.")
            if item.children and index != len(body) - 1:
                raise _error(item, "Use a connective after the nested test.")
            prose.append(item)
        last = prose[-1]
        phrase = _span(prose[0].anchor, last.anchor)
        nested, references = self.clause(last.children)
        if nested:
            if len(prose) == 1 and last.text.strip() in _GROUPING:
                if references:
                    raise _error(
                        last, "Attach the source reference to the test it cites."
                    )
                return self.test(nested, context, group=last)
            head = nested[0]
            if (
                not isinstance(head, ReviewLine)
                or head.keyword not in COMPARISON_KEYWORDS
            ):
                if references:
                    raise _error(
                        last, "Attach the source reference to the test it cites."
                    )
                return self.test(nested, (*context, phrase))
            for item in nested[1:]:
                if not isinstance(item, ReviewLine) or item.keyword not in _CONNECTIVES:
                    raise _error(item, "Expected a connective between comparisons.")
                if len(item.children) != 1:
                    raise _error(item, "Expected one comparison after the connective.")
                right = item.children[0]
                if (
                    not isinstance(right, ReviewLine)
                    or right.keyword not in COMPARISON_KEYWORDS
                ):
                    raise _error(
                        item, "Place a separate test outside the comparison block."
                    )
            phrase = _phrase_span(nested, phrase)
        return self._add(
            Atom(
                id=self._id(),
                kind="atom",
                anchors=(*context, phrase),
                references=references,
            )
        )

    def branches(self, head: ReviewLine) -> tuple[Link, ...]:
        if not head.children:
            raise _error(head, "Expected a consequence.")
        (first, qualifiers), *rest = _statement_groups(head.children)
        results = list(self.statement(first, qualifiers))
        for item, _ in rest:
            if not isinstance(item, ReviewLine) or item.keyword != "AND":
                raise _error(item, "Use AND for an additional consequence.")
            for result in self.branches(item):
                results.append(
                    Link(to=result.to, anchors=(item.anchor, *result.anchors))
                )
        return tuple(results)

    def modifier(self, node: ReviewLine, target: Link) -> Link:
        cue = (node.anchor,)
        if node.keyword == "SUBJECT TO":
            reference = self.reference(node)
            return self._add(
                SubjectTo(
                    id=self._id(),
                    kind="subject_to",
                    anchors=cue,
                    reference=reference,
                )
            )
        body = node.children
        evidence: tuple[Anchor, ...] = cue
        if (
            node.keyword == "UNLESS"
            and body
            and _is_exception_wording(note := body[-1])
        ):
            if not note.children:
                raise _error(note, "Indent the quoted exception wording.")
            body = body[:-1]
            if not body:
                raise _error(note, "Write the UNLESS test before Exception wording.")
            evidence += (_phrase_span(note.children, _anchor(note.children[0])),)
        test = self.test(body)
        condition = Link(to=test.to, anchors=(_test_span(body),))
        if node.keyword == "ONLY IF":
            condition = self._add(
                Not(id=self._id(), kind="not", anchors=cue, operand=condition)
            )
        return self._add(
            ExceptionModifier(
                id=self._id(),
                kind="exception",
                anchors=evidence,
                condition=condition,
                target=Link(to=target.to, anchors=evidence),
            )
        )

    def statement(
        self, node: _Statement, qualifiers: list[ReviewLine]
    ) -> tuple[Link, ...]:
        targets = self.unqualified_statement(node)
        if not qualifiers:
            return targets
        qualified = []
        cues = tuple(qualifier.anchor for qualifier in qualifiers)
        for target in targets:
            modifiers = tuple(
                self.modifier(qualifier, target) for qualifier in qualifiers
            )
            qualified.append(
                self._add(
                    Qualified(
                        id=self._id(),
                        kind="qualified",
                        anchors=cues,
                        target=target,
                        modifiers=modifiers,
                    )
                )
            )
        return tuple(qualified)

    def unqualified_statement(self, node: _Statement) -> tuple[Link, ...]:
        if isinstance(node, _Definition):
            clause = node.clause
            body, references = self.clause(clause.children)
            if not body:
                raise _error(clause, "Expected wording for the definition.")
            meaning = _phrase_span(body, _anchor(body[0]))
            return (
                self._add(
                    Definition(
                        id=self._id(),
                        kind="definition",
                        anchors=(clause.anchor,),
                        mode=node.mode,
                        term=(node.term.anchor,),
                        meaning=(meaning,),
                        references=references,
                    )
                ),
            )
        if isinstance(node, ReviewLine):
            label = _reference_target(node)
            if label or node.keyword == SCOPE_KEYWORD:
                groups = _statement_groups(node.children)
                if len(groups) != 1:
                    name = "A reference target" if label else "SCOPE"
                    raise _error(node, f"{name} needs one indented statement.")
                ((statement, qualifiers),) = groups
                targets = self.statement(statement, qualifiers)
                if len(targets) != 1:
                    message = (
                        "Label an individual statement within the rule."
                        if label
                        else "SCOPE needs one AST statement. Group an individual consequence."
                    )
                    raise _error(node, message)
                (target,) = targets
                if label:
                    return (self.mark_target(label, node, target),)
                return (Link(to=target.to, anchors=(node.anchor, *target.anchors)),)
            if node.keyword is None or node.keyword not in _MODES:
                raise _error(node, "Expected a definition, effect, or IF rule.")
            body, references = self.clause(node.children)
            if not body:
                raise _error(node, "Expected wording for the effect.")
            group = review_penalty_group(node)
            evidence = _phrase_span(body, _anchor(body[0]), penalty_group=group)
            anchors: tuple[Anchor, ...] = (node.anchor, evidence)
            if group:
                anchors += (group.anchor,)
            effect = Effect(
                id=self._id(),
                kind="effect",
                anchors=anchors,
                mode=_MODES[node.keyword],
                references=references,
            )
            if group:
                self.penalty_groups[effect.id] = group
            return (self._add(effect),)

        consequences = self.branches(node.then)
        otherwise = None
        if node.otherwise:
            alternatives = self.branches(node.otherwise)
            if len(consequences) != 1 or len(alternatives) != 1:
                raise _error(node, "An IF with ELSE needs one statement per branch.")
            (alternate,) = alternatives
            otherwise = Link(
                to=alternate.to, anchors=(node.otherwise.anchor, *alternate.anchors)
            )

        rules = []
        for result in consequences:
            condition = self.test(node.condition.children)
            rule = Conditional(
                id=self._id(),
                kind="conditional",
                anchors=(node.condition.anchor, node.then.anchor),
                condition=Link(
                    to=condition.to, anchors=(node.condition.anchor, *condition.anchors)
                ),
                then=Link(to=result.to, anchors=(node.then.anchor, *result.anchors)),
                otherwise=otherwise,
            )
            rules.append(self._add(rule))
        return tuple(rules)


def compile_review(syntax: ReviewSyntax) -> ValidatedArtifact:
    lowerer = _Lowerer()
    roots = tuple(
        rule.to
        for node, qualifiers in _statement_groups(syntax.roots)
        for rule in lowerer.statement(node, qualifiers)
    )
    lowerer.resolve_references()
    artifact = Artifact(
        schema_version=SCHEMA_VERSION,
        sources=(syntax.source,),
        status="interpreted",
        roots=roots,
        nodes=tuple(lowerer.nodes),
    )
    enriched = enrich(artifact)
    penalty_owners = {penalty.owner for penalty in enriched.penalties}
    for owner, group in lowerer.penalty_groups.items():
        if owner not in penalty_owners:
            raise _error(
                group, "A penalty group needs one fine and one imprisonment sanction."
            )
    return validate_artifact(enriched)
