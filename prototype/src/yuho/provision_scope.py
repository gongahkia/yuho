"""Bind a complete source derivation to its proposed statement and owner links."""

from itertools import pairwise

from .ast import Artifact, Atom, Conditional, Effect, EnrichedArtifact, Issue
from .claim_scope import check_claim_scope
from .diagnostics import CompilerError, Diagnostic
from .layout import MAX_RULE_CHARACTERS
from .ownership import SourceRanges, contains, overlaps, sentence_body
from .provision_parts import Description, Proposition, Provision
from .rule_passage import Passage
from .source import Anchor
from .temporal_scope import sentence_regions
from .written_provisions import joint_propositions, written_provisions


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
) -> tuple[Provision, ...]:
    """Admit only complete derivations, including the evidence on each link."""
    if len(artifact.sources) != 1 or not all(
        isinstance(n, (Conditional, Atom, Effect, Issue)) for n in artifact.nodes
    ):
        return ()
    rules = written_provisions(artifact.sources[0])
    return _bind(artifact, artifact.roots, rules, diagnose)


def check_joint_sentences(
    artifact: Artifact | EnrichedArtifact,
) -> dict[tuple[int, int], frozenset[str]]:
    # Failure to bind another sentence must not switch off the checks on
    # these claims. A local match cannot certify the rest of the selection.
    source = artifact.sources[0]
    if (
        len(artifact.roots) < 2
        or len(source.text) > MAX_RULE_CHARACTERS
        or not all(
            isinstance(n, (Conditional, Atom, Effect, Issue)) for n in artifact.nodes
        )
    ):
        return {}
    ranges = SourceRanges(source)
    nodes = {n.id: n for n in artifact.nodes}
    matched = {}
    for region in sentence_regions(source.text):
        sentence = sentence_body(region)
        span = ranges.span(sentence)
        owners = tuple(
            key
            for key in artifact.roots
            if all(contains(span, anchor) for anchor in nodes[key].anchors)
        )
        if (
            len(owners) > 1
            and (claims := joint_propositions(sentence))
            and _bind(artifact, owners, claims, diagnose=True)
        ):
            matched[span.start, span.end] = frozenset(owners)
    return matched


def _bind(
    artifact: Artifact | EnrichedArtifact,
    roots: tuple[str, ...],
    rules: tuple[Provision, ...],
    diagnose: bool,
) -> tuple[Provision, ...]:
    source = artifact.sources[0]
    claims = [r for r in rules if isinstance(r, Proposition)]
    if (
        diagnose
        and len(artifact.nodes) == 1
        and isinstance(single := artifact.nodes[0], Effect)
        and len({r.mode for r in claims}) > 1
        and single.mode != "state"
    ):
        other = next(r for r in claims if r.mode != single.mode)
        raise CompilerError(
            Diagnostic(
                "EVIDENCE_SCOPE",
                f"Keep “{other.predicate.text}” as a separate {other.mode} rule. "
                f"A single {single.mode} cannot govern both statements.",
                node_id=single.id,
                source_id=source.id,
            )
        )
    # A compact replay can omit nonoperative context. Each asserted claim
    # must still match its own complete wording and all its links below.
    if len(claims) == len(roots):
        rules = tuple(claims)
    if len(rules) != len(roots) or not rules:
        return ()
    nodes = {n.id: n for n in artifact.nodes}
    ranges = SourceRanges(source)
    errors = []
    for key, rule in zip(roots, rules, strict=True):
        root = nodes[key]
        if isinstance(rule, Description):
            if isinstance(root, Effect):
                if root.mode != "state":
                    errors.append(
                        (key, "The descriptive sentence supplies no legal force.")
                    )
                elif missing := _missing((rule.sentence,), root.anchors, ranges):
                    errors.append((key, f"The description must retain {missing}."))
            elif not isinstance(root, Issue):
                return ()
            elif root.anchors != (ranges.span(rule.sentence),):
                errors.append(
                    (key, "Mark the whole unresolved sentence at its own position.")
                )
            continue
        if isinstance(root, Conditional) and rule.condition and not root.otherwise:
            effect = nodes[root.then.to]
        elif isinstance(root, Effect) and (not rule.condition or rule.earlier):
            effect = root
        else:
            return ()
        if not isinstance(effect, Effect):
            return ()
        outcome = (
            (rule.sentence,)
            if isinstance(root, Effect) and rule.condition
            else rule.outcome
        )
        if rule.shared_force and ranges.covers(
            effect.anchors, ranges.span(rule.shared_force[0])
        ):
            outcome = rule.shared_force
        checks: list[tuple[str, tuple[Passage, ...], tuple[Anchor, ...]]] = []
        if isinstance(root, Conditional):
            condition = nodes[root.condition.to]
            if not isinstance(condition, Atom):
                return ()
            trigger = rule.condition
            if (
                rule.conviction
                and len(trigger) > 1
                and condition.anchors == (ranges.span(rule.conviction),)
                and root.condition.anchors == condition.anchors
            ):
                # The preceding, separately verified declaration carries the
                # event. Conviction of that same offence is the additional test.
                trigger = (rule.conviction,)
            checks = [
                ("condition", trigger, condition.anchors),
                ("condition link", trigger, root.condition.anchors),
                ("consequence link", outcome, root.then.anchors),
            ]
            parent = ranges.span(rule.sentence)
            if not all(contains(parent, anchor) for anchor in root.anchors):
                return ()
            for phrase in (*rule.condition, *outcome):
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
        checks.append(("consequence", outcome, effect.anchors))
        if effect.mode != rule.mode:
            if rule.directions:
                left, right = rule.directions
                message = (
                    f"Keep the separate forces of “{left.text}” and “{right.text}”."
                )
            else:
                message = f"The legal force of “{rule.predicate.text}” must remain {rule.mode}."
            errors.append((effect.id, message))
        for role, expected, actual in checks:
            if missing := _missing(expected, actual, ranges):
                errors.append(
                    (
                        key,
                        f"The {role} for “{rule.predicate.text[:90]}” must retain {missing}.",
                    )
                )
    if not errors:
        return rules
    if not diagnose:
        return ()
    if (
        len(artifact.nodes) == 1
        and isinstance(single := artifact.nodes[0], Effect)
        and claims
        and single.mode == claims[0].mode
        and ranges.covers(single.anchors, ranges.span(claims[0].predicate))
    ):
        # One excerpt can keep the predicate but lose a limit on each side.
        # Preserve the enclosing assertion diagnosis with every omitted part.
        lost = []
        for detail in claims[0].details:
            span = ranges.span(detail.wording)
            if any(overlaps(a, span) for a in single.anchors):
                continue
            if words := _missing((detail.wording,), single.anchors, ranges):
                lost.append(f"{detail.relation} {words}")
        if lost:
            try:
                check_claim_scope(artifact, source, ())
            except CompilerError as error:
                omission = Diagnostic(
                    "EVIDENCE_SCOPE",
                    "Keep the " + " and the ".join(lost) + ".",
                    node_id=single.id,
                    source_id=source.id,
                )
                raise CompilerError(*error.diagnostics, omission) from error
    node, message = errors[0]
    raise CompilerError(
        Diagnostic("EVIDENCE_SCOPE", message, node_id=node, source_id=source.id)
    )
