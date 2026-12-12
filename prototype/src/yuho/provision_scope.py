"""Bind a complete source derivation to its proposed statement and owner links."""

from itertools import pairwise

from .ast import Artifact, Atom, Conditional, Effect, EnrichedArtifact
from .diagnostics import CompilerError, Diagnostic
from .ownership import SourceRanges, contains
from .rule_passage import Passage
from .source import Anchor
from .written_provisions import Proposition, written_provisions


def _missing(
    expected: tuple[Passage, ...], actual: tuple[Anchor, ...], ranges: SourceRanges
) -> str | None:
    """Compare occurrence as well as spelling, allowing only terminal punctuation."""
    if not expected or not actual:
        return "the complete written phrase"
    spans = tuple(ranges.span(part) for part in expected)
    raw = ranges.raw
    for span in spans:
        cursor = span.start
        for anchor in actual:
            if anchor.end <= cursor or anchor.start >= span.end:
                continue
            if raw[cursor : anchor.start].decode().strip():
                break
            cursor = max(cursor, anchor.end)
        if cursor < span.end:
            stop = min(
                (a.start for a in actual if cursor < a.start < span.end),
                default=span.end,
            )
            words = raw[cursor:stop].decode().strip()
            if stop == span.end:
                words = words.rstrip(".,;")
            if words:
                start = raw.index(words.encode(), cursor, stop)
                end = start + len(words.encode())
                quote = " ".join(words.split())
                return f"“{quote[:110]}” at bytes [{start}, {end})"
    if any(not any(contains(span, a) for span in spans) for a in actual):
        return "the words in their original position"
    if any(a.end > b.start for a, b in pairwise(actual)):
        return "the original order of the words"
    return None


def bind_provisions(
    artifact: Artifact | EnrichedArtifact, *, diagnose: bool = False
) -> tuple[Proposition, ...]:
    """Admit only complete derivations, including the evidence on each link."""
    if len(artifact.sources) != 1 or not all(
        isinstance(n, (Conditional, Atom, Effect)) for n in artifact.nodes
    ):
        return ()
    source = artifact.sources[0]
    rules = written_provisions(source)
    if len(rules) != len(artifact.roots) or not rules:
        return ()
    nodes = {n.id: n for n in artifact.nodes}
    ranges = SourceRanges(source)
    errors = []
    for key, rule in zip(artifact.roots, rules, strict=True):
        root = nodes[key]
        checks: list[tuple[str, tuple[Passage, ...], tuple[Anchor, ...]]] = []
        if isinstance(root, Conditional) and rule.condition and not root.otherwise:
            condition = nodes[root.condition.to]
            effect = nodes[root.then.to]
            if not isinstance(condition, Atom) or not isinstance(effect, Effect):
                return ()
            checks = [
                ("condition", rule.condition, condition.anchors),
                ("condition link", rule.condition, root.condition.anchors),
                ("consequence link", rule.outcome, root.then.anchors),
            ]
            parent = ranges.span(rule.sentence)
            if not all(contains(parent, anchor) for anchor in root.anchors):
                return ()
            for phrase in (*rule.condition, *rule.outcome):
                target = ranges.span(
                    phrase.slice(0, -1) if phrase.text.endswith(".") else phrase
                )
                if not ranges.covers(root.anchors, target):
                    errors.append(
                        (
                            key,
                            "A conditional must cover both its complete condition and outcome.",
                        )
                    )
        elif isinstance(root, Effect) and not rule.condition:
            effect = root
        else:
            return ()
        checks.append(("consequence", rule.outcome, effect.anchors))
        if effect.mode != rule.mode:
            errors.append(
                (
                    effect.id,
                    f"The legal force of “{rule.predicate.text}” must remain {rule.mode}.",
                )
            )
        for role, expected, actual in checks:
            if missing := _missing(expected, actual, ranges):
                errors.append(
                    (
                        key,
                        f"The {role} for “{rule.predicate.text[:90]}” must retain {missing}.",
                    )
                )
    if errors:
        if diagnose:
            node, message = errors[0]
            raise CompilerError(
                Diagnostic("EVIDENCE_SCOPE", message, node_id=node, source_id=source.id)
            )
        return ()
    return rules
