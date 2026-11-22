"""Lower authored review notation to the grounded semantic AST."""

from .ast import (
    SCHEMA_VERSION,
    All,
    Any,
    Artifact,
    Atom,
    Conditional,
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
    ReviewConditional,
    ReviewLine,
    ReviewNode,
    ReviewSyntax,
)
from .source import Anchor
from .validate import MAX_NODES, ValidatedArtifact, validate_artifact

_MODES: dict[str, Mode] = {
    "REQUIRE": "require",
    "PERMIT": "permit",
    "PROHIBIT": "prohibit",
    "STATE": "state",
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


def _anchor(node: ReviewNode) -> Anchor:
    return node.condition.anchor if isinstance(node, ReviewConditional) else node.anchor


def _error(node: ReviewNode, message: str) -> CompilerError:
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
) -> list[tuple[ReviewNode, list[ReviewLine]]]:
    groups: list[tuple[ReviewNode, list[ReviewLine]]] = []
    for node in body:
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


class _Lowerer:
    def __init__(self) -> None:
        self.nodes: list[Node] = []
        self.penalty_groups: dict[str, ReviewLine] = {}

    def _id(self) -> str:
        if len(self.nodes) == MAX_NODES:
            raise CompilerError(Diagnostic("RESOURCE_LIMIT", "Too many nodes."))
        return f"review_{len(self.nodes) + 1}"

    def _add(self, node: Node) -> Link:
        self.nodes.append(node)
        return Link(to=node.id, anchors=node.anchors)

    def test(
        self,
        body: tuple[ReviewNode, ...],
        context: tuple[Anchor, ...] = (),
        group: ReviewLine | None = None,
    ) -> Link:
        if not body:
            raise CompilerError(Diagnostic("REVIEW_LOWERING", "Expected a test."))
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
        members = []
        for child in group.children:
            if (
                context
                and isinstance(child, ReviewLine)
                and child.keyword in COMPARISON_KEYWORDS
            ):
                evidence = _phrase_span(child.children, child.anchor)
                member = self._add(
                    Atom(id=self._id(), kind="atom", anchors=(*context, evidence))
                )
            else:
                member = self.test((child,), context)
                evidence = _test_span((child,))
            members.append(Link(to=member.to, anchors=(evidence,)))
        connective = "OR" if group.keyword == "ANY" else "AND"
        return self.logical_test(connective, (group.anchor,), tuple(members))

    def predicate(
        self, body: tuple[ReviewNode, ...], context: tuple[Anchor, ...]
    ) -> Link:
        first = body[0]
        if isinstance(first, ReviewLine) and first.keyword in GROUP_KEYWORDS:
            if len(body) != 1:
                raise _error(body[1], "Use a connective after the test group.")
            return self.explicit_test_group(first, context)
        if isinstance(first, ReviewLine) and first.keyword == "NOT":
            if len(body) != 1:
                raise _error(body[1], "Use a connective after the NOT test.")
            operand = self.test(first.children, context)
            return self._add(
                Not(id=self._id(), kind="not", anchors=(first.anchor,), operand=operand)
            )

        prose = []
        for index, item in enumerate(body):
            if not isinstance(item, ReviewLine) or item.keyword is not None:
                raise _error(item, "Expected prose or a NOT test.")
            if item.children and index != len(body) - 1:
                raise _error(item, "Use a connective after the nested test.")
            prose.append(item)
        last = prose[-1]
        phrase = _span(prose[0].anchor, last.anchor)
        nested = last.children
        if nested:
            if len(prose) == 1 and last.text.strip() in _GROUPING:
                return self.test(nested, context, group=last)
            head = nested[0]
            if (
                not isinstance(head, ReviewLine)
                or head.keyword not in COMPARISON_KEYWORDS
            ):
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
        return self._add(Atom(id=self._id(), kind="atom", anchors=(*context, phrase)))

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
            if not node.children:
                raise _error(node, "Expected an indented reference.")
            wording = _phrase_span(
                node.children, _anchor(node.children[0]), allow_operators=False
            )
            reference = self._add(
                Reference(
                    id=self._id(),
                    kind="reference",
                    anchors=(wording,),
                    resolution="unresolved",
                )
            )
            return self._add(
                SubjectTo(
                    id=self._id(),
                    kind="subject_to",
                    anchors=cue,
                    reference=Link(to=reference.to, anchors=(*cue, wording)),
                )
            )
        test = self.test(node.children)
        condition = Link(to=test.to, anchors=(_test_span(node.children),))
        if node.keyword == "ONLY IF":
            condition = self._add(
                Not(id=self._id(), kind="not", anchors=cue, operand=condition)
            )
        return self._add(
            ExceptionModifier(
                id=self._id(),
                kind="exception",
                anchors=cue,
                condition=condition,
                target=Link(to=target.to, anchors=cue),
            )
        )

    def statement(
        self, node: ReviewNode, qualifiers: list[ReviewLine]
    ) -> tuple[Link, ...]:
        targets = self.unqualified_statement(node)
        if not qualifiers:
            return targets
        qualified = []
        cues = tuple(qualifier.anchor for qualifier in qualifiers)
        for target in targets:
            modifiers = tuple(self.modifier(qualifier, target) for qualifier in qualifiers)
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

    def unqualified_statement(self, node: ReviewNode) -> tuple[Link, ...]:
        if isinstance(node, ReviewLine):
            if node.keyword is None or node.keyword not in _MODES:
                raise _error(node, "Expected IF, REQUIRE, PERMIT, PROHIBIT, or STATE.")
            if not node.children:
                raise _error(node, "Expected wording for the effect.")
            group = review_penalty_group(node)
            evidence = _phrase_span(
                node.children, _anchor(node.children[0]), penalty_group=group
            )
            anchors = (node.anchor, evidence)
            if group:
                anchors += (group.anchor,)
            effect = Effect(
                id=self._id(),
                kind="effect",
                anchors=anchors,
                mode=_MODES[node.keyword],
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
