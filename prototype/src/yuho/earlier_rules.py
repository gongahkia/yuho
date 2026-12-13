"""Limits that point back to a class of earlier rules without a section number."""

import re

from .ast import Artifact, Effect, EnrichedArtifact, ExceptionModifier, Issue, Mode
from .declaration_scope import application_scope
from .diagnostics import CompilerError, Diagnostic
from .modal import MODAL_VERB, complete_clause_fragment, complete_finite_test
from .numbered_scope import numbered_parts, subsection_restrictions
from .ownership import SourceRanges, contains
from .provision_parts import Detail, EarlierRules, Proposition, Provision
from .rule_passage import Capture, Passage
from .source import Anchor, Source
from .temporal_scope import sentence_regions

_DIRECTION = r"(?:preceding|earlier|previous|prior|foregoing|above)"
_KIND = r"(?:dut(?:y|ies)|requirements?|obligations?|prohibitions?|restrictions?|powers?|permissions?|provisions?)"
_REFERENCE = (
    rf"(?P<target>(?:(?P<count>both|each|all|either)\s+(?:of\s+)?)?"
    rf"(?:(?:(?:the\s+)?{_DIRECTION}|th(?:is|at|ese|ose))\s+(?P<kind>{_KIND})|"
    rf"the\s+(?P<prior>{_KIND})\s+(?:(?:mentioned|described|set\s+out|stated)\s+)?above|"
    rf"(?P<pair>both|either)\s+(?P<paired>{_KIND})))"
)
_LEAD = r"(?:(?P<front>(?:if|when|where|unless|during|after|before|until|on|upon|subject\s+to)\s+[^,;.!?]+),\s*)?"
_DENIAL = (
    r"(?P<denial>no\s+(?:(?:civil|criminal|personal)\s+)?liability\s+"
    r"(?:arises?|attaches?|is\s+incurred))\s+under\s+"
)
_MARKER = re.compile(rf"\b{_REFERENCE}\b", re.IGNORECASE)
_OPENING = re.compile(rf"{_LEAD}(?:{_DENIAL})?{_REFERENCE}\s+", re.IGNORECASE)
_RELIEF = re.compile(
    rf"(?:an?|the)\s+(?:waiver|suspension|revocation|variation|extension|expiry|"
    rf"modification|postponement)\s+of\s+{_REFERENCE}\b",
    re.IGNORECASE,
)
_CHANGE = re.compile(
    r"(?P<operation>(?:is|are|shall\s+be)\s+(?:suspended|postponed|waived|disapplied|"
    r"lifted|extinguished|revoked|varied|modified|set\s+aside|subject\s+to)|"
    r"(?:do|does)\s+not\s+(?:apply|extend)|(?:applies|apply)\s+only|(?:cease|expire|lapse)s?)"
    r"(?P<terms>\s+[^;.!?]+)?\.",
    re.IGNORECASE,
)


def has_earlier_reference(text: str) -> bool:
    return bool(_MARKER.search(text))


def _noun(match: re.Match[str]) -> str:
    return (match["kind"] or match["prior"] or match["paired"]).casefold()


def _mode(match: re.Match[str]) -> Mode | None:
    noun = _noun(match)
    if match.groupdict().get("denial") or noun.startswith(("provision", "restriction")):
        return None
    if noun.startswith(("power", "permission")):
        return "permit"
    if noun.startswith("prohibition"):
        return "prohibit"
    return "require"


def _targets(match: re.Match[str], rules: list[Provision]) -> tuple[int, ...]:
    mode = _mode(match)
    selected = tuple(
        i
        for i, rule in enumerate(rules)
        if isinstance(rule, Proposition) and rule.mode == mode
    )
    count = (match["count"] or match["pair"] or "").casefold()
    plural = _noun(match).endswith("s")
    if count == "either" or (count == "both" and len(selected) != 2):
        return ()
    if not plural and len(selected) != 1:
        return ()
    return selected


def _qualification(words: Passage) -> Detail | None:
    text = words.text.removesuffix(".")
    if (
        not text
        or MODAL_VERB.search(text)
        or re.search(r"[.;!?]|\b(?:can|could|would|will)\b", text, re.IGNORECASE)
        or not complete_clause_fragment(text)
    ):
        return None
    cue, *tail = text.casefold().split(maxsplit=1)
    if cue in {"if", "where", "when", "unless"}:
        if not tail or not complete_finite_test(tail[0]):
            return None
        return Detail("unless" if cue == "unless" else "when", words)
    if cue in {"except", "until", "during", "without", "before", "after"}:
        return Detail(cue, words) if tail else None
    if re.match(r"subject\s+to\s+\S", text, re.IGNORECASE):
        return Detail("subject to", words)
    if cue in {"for", "by", "on", "to", "upon", "at", "in", "from"}:
        return Detail("scope", words) if tail else None
    return None


def earlier_limit(body: Passage, rules: list[Provision]) -> Proposition | None:
    """Keep the change and its terms together. Only link a resolved set of owners."""
    if not (match := _OPENING.match(body.text)) or not body.text.endswith("."):
        return None
    p = Capture(body, match)
    target = p["target"]
    rest = body.slice(match.end())
    details: list[Detail] = []
    if match["front"]:
        if not (lead := _qualification(p["front"])):
            return None
        details.append(lead)
    earlier = None
    if match["denial"]:
        head = p["denial"]
        details.append(
            Detail("under", target, body.slice(match.end("denial"), match.end()))
        )
        terms = rest
    elif operation := _CHANGE.fullmatch(rest.text):
        head = Capture(rest, operation)["operation"]
        terms = rest.slice(operation.end("operation"))
        indices = _targets(match, rules)
        question = None
        earlier = EarlierRules(
            indices,
            body.slice(match.start("target"), head.start + len(head.text) - body.start),
        )
        if not indices:
            question = (target, "Which earlier rules does this wording cover?")
        details.append(Detail("affects", target, question=question))
    else:
        return None
    operation_words = " ".join(head.text.casefold().split())
    if terms.text != ".":
        if (
            operation_words.endswith("subject to")
            and complete_clause_fragment(terms.text[:-1])
            and not MODAL_VERB.search(terms.text)
        ):
            details.append(Detail("subject to", terms))
        elif qualifier := _qualification(terms):
            if (
                operation_words.endswith(("not apply", "not extend"))
                and qualifier.relation != "unless"
            ):
                details.extend(application_scope(terms, "excluded cases"))
            elif operation_words.endswith(" only"):
                details.extend(application_scope(terms, "limited to"))
            else:
                details.append(qualifier)
        else:
            return None
    elif match["denial"] or operation_words.endswith((" to", " only")):
        return None
    # A condition on the change is not a condition for the original duty.
    trigger = tuple(d.wording for d in details if d.relation == "when")
    if earlier and len(trigger) == 1:
        test = trigger[0]
        outcome = (
            body.slice(match.start("target"))
            if test.start == body.start
            else body.slice(0, test.start - body.start)
        )
        return Proposition(
            body, "state", trigger, (outcome,), head, tuple(details), earlier=earlier
        )
    return Proposition(
        body, "state", (), (body,), head, tuple(details), earlier=earlier
    )


def check_earlier_limits(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> None:
    """A generic issue cannot release a retained rule from a later restriction."""
    if not has_earlier_reference(source.text):
        return
    _, parts = numbered_parts(source)
    # A power to grant relief uses explicit reference links, checked by
    # check_numbered_scope. It does not declare a present change in force.
    powers = {
        r.wording for r in subsection_restrictions(parts).values() if r.mode == "power"
    }
    if not parts:
        _, parts = numbered_parts(source, nested_lists=True)
    regions = tuple(p.clause for p in parts) or sentence_regions(source.text)
    ranges = SourceRanges(source)
    effects = [n for n in artifact.nodes if isinstance(n, Effect)]
    for region in regions:
        if region in powers or not (
            match := _OPENING.match(region.text) or _RELIEF.match(region.text)
        ):
            continue
        extent = ranges.span(region)
        if any(contains(a, extent) for a in excluded):
            continue
        mode = _mode(match)
        affected = {
            eff.id
            for eff in effects
            if (mode is None or eff.mode == mode)
            and any(a.start < extent.start for a in eff.anchors)
        }
        if not affected:
            continue
        if any(eff.mode == "state" and eff.anchors == (extent,) for eff in effects):
            continue
        # An explicit exception may already be bound to the earlier effect.
        # Its condition and links are checked by the normal qualifier pass.
        if re.match(
            r"(?:does|do)\s+not\s+(?:apply|extend)\b",
            region.text[match.end() :],
            re.IGNORECASE,
        ):
            linked = {
                n.target.to
                for n in artifact.nodes
                if isinstance(n, ExceptionModifier) and ranges.covers(n.anchors, extent)
            }
            if affected <= linked:
                continue
        withheld = any(
            isinstance(n, Issue) and ranges.covers(n.anchors, extent)
            for n in artifact.nodes
        )
        raise CompilerError(
            Diagnostic(
                "WITHHELD_QUALIFIER_SCOPE" if withheld else "EVIDENCE_SCOPE",
                f"Keep the complete limit on “{match['target']}” with the affected rules "
                f"or withhold them too. See bytes [{extent.start}, {extent.end}).",
                source_id=source.id,
            )
        )
