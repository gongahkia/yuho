"""Lower authored review notation to the grounded semantic AST."""

from .ast import (
    SCHEMA_VERSION,
    All,
    Any,
    Artifact,
    Atom,
    Conditional,
    Effect,
    Link,
    Mode,
    Node,
    Not,
)
from .diagnostics import CompilerError, Diagnostic
from .review_parser import (
    COMPARISON_KEYWORDS,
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


def _test_operator(node: ReviewNode) -> str | None:
    if isinstance(node, ReviewLine) and node.keyword in _CONNECTIVES:
        return node.keyword
    return None


def _phrase_span(body: tuple[ReviewNode, ...], anchor: Anchor) -> Anchor:
    """Keep the written wording, including options and bounds, in one span."""
    pending = list(reversed(body))
    last = anchor
    while pending:
        item = pending.pop()
        if not isinstance(item, ReviewLine) or (
            item.keyword is not None
            and item.keyword not in COMPARISON_KEYWORDS
            and item.keyword not in _CONNECTIVES
        ):
            raise _error(item, "Expected prose, a connective, or a comparison here.")
        last = item.anchor
        pending.extend(reversed(item.children))
    return _span(anchor, last)


class _Lowerer:
    def __init__(self) -> None:
        self.nodes: list[Node] = []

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
        if connective == "AND":
            return self._add(
                All(
                    id=self._id(),
                    kind="all",
                    anchors=tuple(anchors),
                    members=tuple(members),
                )
            )
        return self._add(
            Any(
                id=self._id(),
                kind="any",
                anchors=tuple(anchors),
                members=tuple(members),
            )
        )

    def predicate(
        self, body: tuple[ReviewNode, ...], context: tuple[Anchor, ...]
    ) -> Link:
        first = body[0]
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
        first, *rest = head.children
        results = list(self.statement(first))
        for item in rest:
            if not isinstance(item, ReviewLine) or item.keyword != "AND":
                raise _error(item, "Use AND for an additional consequence.")
            for result in self.branches(item):
                results.append(
                    Link(to=result.to, anchors=(item.anchor, *result.anchors))
                )
        return tuple(results)

    def statement(self, node: ReviewNode) -> tuple[Link, ...]:
        if isinstance(node, ReviewLine):
            if node.keyword is None or node.keyword not in _MODES:
                raise _error(node, "Expected IF, REQUIRE, PERMIT, PROHIBIT, or STATE.")
            if not node.children:
                raise _error(node, "Expected wording for the effect.")
            evidence = _phrase_span(node.children, node.anchor)
            effect = Effect(
                id=self._id(),
                kind="effect",
                anchors=(evidence,),
                mode=_MODES[node.keyword],
            )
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
    roots = tuple(rule.to for node in syntax.roots for rule in lowerer.statement(node))
    artifact = Artifact(
        schema_version=SCHEMA_VERSION,
        sources=(syntax.source,),
        status="interpreted",
        roots=roots,
        nodes=tuple(lowerer.nodes),
    )
    return validate_artifact(artifact)
