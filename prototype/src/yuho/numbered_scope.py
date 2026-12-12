"""Boundaries and written dependencies in a complete numbered excerpt."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from .ast import (
    All,
    Atom,
    Artifact,
    Conditional,
    Effect,
    EnrichedArtifact,
    ExceptionModifier,
    Issue,
    Node,
    Not,
    Qualified,
    Reference,
    SubjectTo,
    containment,
)
from .citations import SUBSECTION_CITATION, SUBSECTION_ID, citation_mentions
from .coordinated import independently_scoped_action, mixed_connectives
from .diagnostics import CompilerError, Diagnostic
from .layout import (
    SECTION_HEADING,
    complete_subsections,
    inline_subsections,
    subsection_body_end,
)
from .modal import bounded_claims
from .rule_passage import Capture, Passage
from .source import Anchor, Source

_LEADING = re.compile(
    r"(?P<cue>subject\s+to\s+(?P<citation>[^,;]+)),\s*(?P<body>.+)", re.I | re.S
)
_LOCAL_HEAD = re.compile(
    r"(?:if|when|where)\b|(?:the|an?|any|every|each|such)\s+[^.;!?]+?"
    r"\s+(?:must|shall|may|is|are|does|has)\b",
    re.I,
)
_NONLIMITING = re.compile(
    r"without\s+limiting\s+(?P<citation>[^,;]+),\s*(?P<body>.+)", re.I | re.S
)
_LOCAL_NAME = re.compile(
    r"\(\s*(?:called\s+in\s+this\s+section|in\s+this\s+section\s+called)\s+"
    r"(?:the\s+)?[\w’'-]+(?:\s+[\w’'-]+){0,5}\s*\)",
    re.I,
)
_PROCEEDING_REMEDY = re.compile(
    r"in\s+(?:such|those|the)\s+proceedings,\s*"
    r"(?:(?:if|when|where)\s+[^,;.!?]+,\s*)?(?:the|a)\s+(?:court|tribunal|judge)\s+"
    r"(?:may|must|shall)\s+(?:award|grant)\s+(?:such\s+|the\s+)?"
    r"(?:damages|compensation|costs|relief|a\s+remedy)\b",
    re.I,
)
_CONDITIONAL = re.compile(
    r"(?:if|when|where)\s+(?P<test>[^,.;!?]+),\s*(?P<consequence>[^,;!?]+\.)", re.I
)
_SCOPE_CHANGE = re.compile(
    r"\b(?:alter|amend|cancel|cease|change|dispense|disapply|exempt|limit|modify|omit|"
    r"override|postpone|repeal|replace|restrict|revoke|set\s+aside|substitute|"
    r"suspend|vary|waive)\b",
    re.I,
)
_RESTRICTS = re.compile(
    r"\s+(?:do(?:es)?\s+not\s+apply|appl(?:y|ies)\s+only\s+(?:if|when|to)|"
    r"(?:is|are)\s+subject\s+to|(?:has|have)\s+no\s+effect|(?:is|are)\s+modified)\b",
    re.I,
)
_OVERRIDE_OPENING = re.compile(r"(?:despite|notwithstanding)\s+", re.I)
_NAMED_RESTRICTION = re.compile(r"the\s+(?:duty|requirement|restriction)\s+in\s+", re.I)
_THIS_SECTION = re.compile(r"this\s+section\b", re.I)
_INLINE_LIST_MARKER = re.compile(r"(?<!\S)\([a-z]+\)[^\S\r\n]+")
_SCOPED_DEFINITION = re.compile(r"for\s+the\s+purposes\s+of\s+", re.I)
_DEFINES_TERM = re.compile(
    r'\s*,\s*["“](?P<term>[^"”]+)["”]\s+(?:means|includes)\b', re.I
)
_CITED_SUBJECT = re.compile(
    r"(?:the|an?)\s+[\w\s]+?\s+(?:mentioned\s+in|referred\s+to\s+in|described\s+in)\s+",
    re.I,
)
_SUBJECT_DUTIES = re.compile(r"\s*[—–:]\s*\(a\)\s+(?:must|shall)\b", re.I)
_WIDER = re.compile(
    r"\b(?:despite|notwithstanding|instead|does\s+not\s+apply|applies\s+only|"
    r"for\s+the\s+purposes\s+of\s+subsection|"
    r"(?:this|the\s+(?:preceding|previous|foregoing|earlier))\s+"
    r"(?:section|subsection|provision|requirement|rule|duty))\b",
    re.I,
)
_DUTY_NOUN = r"(?:steps?|dut(?:y|ies)|obligations?|requirements?|restrictions?)"
_CITED_DUTY = rf"(?:the\s+(?:[\w’-]+\s+){{0,2}}{_DUTY_NOUN}\s+(?:in|under|of)\s+)?"
_SCOPE_CUE = r"(?P<cue>(?:do(?:es)?\s+not\s+apply\s+(?P<excluding>to|if|when|where)|appl(?:y|ies)\s+only\s+(?:if|when|where)))"
_DIRECT_RESTRICTION = re.compile(
    rf"{_CITED_DUTY}(?P<targets>{SUBSECTION_CITATION.pattern})\s+{_SCOPE_CUE}"
    r"\s+(?P<condition>[^.!?;]+)\.",
    re.I,
)
_CLASS_EXEMPTION = re.compile(
    r"(?P<condition>(?:an?|any|the)\s+[^,.;!?]+?)\s+"
    rf"(?P<cue>is\s+exempt\s+from|falls\s+outside)\s+{_CITED_DUTY}"
    rf"(?P<targets>{SUBSECTION_CITATION.pattern})\.",
    re.I,
)
_RELIEF_VERB = r"(?:waive|suspend|postpone|disapply|dispense\s+with)"
_RELIEF_PARTICIPLE = r"(?:waived|suspended|postponed|disapplied|dispensed\s+with)"
_DISCRETIONARY_TARGET = (
    rf"(?:(?:(?:an?|the|any|each)\s+|(?:either|both|any|all)\s+(?:of\s+the\s+)?)?"
    rf"{_DUTY_NOUN}\s+(?:in|under|of)\s+)?"
)
_CITED_POWER = re.compile(
    r"(?:(?:if|when|where)\s+[^,.;!?]+,\s*)?(?:the|an?|any)\s+"
    r"[\w’'-]+(?:\s+[\w’'-]+){0,5}?\s+"
    rf"(?P<cue>may\s+{_RELIEF_VERB})\s+{_DISCRETIONARY_TARGET}"
    rf"(?P<targets>{SUBSECTION_CITATION.pattern})"
    r"(?=\.$|\s+(?:by|if|when|where|only\s+if|until|for|on)\b)[^.!?;]*\.",
    re.I,
)
_PAIRED_POWER = re.compile(
    rf"(?P<target_words>(?:either|both)(?:\s+of\s+the)?\s+{_DUTY_NOUN})"
    rf"\s+(?P<cue>may\s+be\s+{_RELIEF_PARTICIPLE})"
    r"(?=\.$|\s+(?:by|if|when|where|only\s+if|until|for|on)\b)[^.!?;]*\.",
    re.I,
)
_LEADING_RELIEF_GUARD = re.compile(
    r"(?P<guard>(?:if|when|where)\s+(?P<test>[^,]+)),\s*", re.I
)
_TRAILING_RELIEF_GUARD = re.compile(
    r"\s+(?P<guard>(?:(?P<only>only)\s+if|if|when|where)\s+(?P<test>[^,;.!?]+))\.$",
    re.I,
)
_WHOLE_DUTIES = re.compile(
    r"(?:(?:the|all|both|either|any)(?:\s+of\s+the)?\s+)?"
    r"(?:steps|duties|obligations|requirements|restrictions)\s+(?:in|under|of)",
    re.I,
)
_SINGLE_DUTY = re.compile(
    r"(?:(?:the|an?|any|each|either)\s+)?"
    r"(?:step|duty|obligation|requirement|restriction)\s+(?:in|under|of)",
    re.I,
)


@dataclass(frozen=True, slots=True)
class NumberedCitation:
    wording: Passage
    label: str

    @property
    def local_number(self) -> str | None:
        match = re.match(SUBSECTION_ID, self.label, re.I)
        return match[0][1:-1].upper() if match else None


@dataclass(frozen=True, slots=True)
class NumberedQualification:
    cue: Passage
    citation: NumberedCitation
    consequence: Passage


@dataclass(frozen=True, slots=True)
class NumberedPart:
    label: str
    region: Passage
    clause: Passage
    qualification: NumberedQualification | None
    references: tuple[NumberedCitation, ...]
    overrides: tuple[NumberedCitation, ...]
    wider: bool
    section_override: bool
    nonlimiting: NumberedCitation | None

    @property
    def locally_stated(self) -> bool:
        body = self.qualification.consequence if self.qualification else self.clause
        if self.nonlimiting and (lead := _NONLIMITING.fullmatch(body.text)):
            body = Capture(body, lead)["body"]
            if _SCOPE_CHANGE.search(body.text):
                return False
        return not self.wider and bool(
            _LOCAL_HEAD.match(body.text) or self.proceeding_remedy
        )

    @property
    def proceeding_remedy(self) -> bool:
        return bool(
            _PROCEEDING_REMEDY.match(self.clause.text)
            and not _SCOPE_CHANGE.search(self.clause.text)
        )

    @property
    def isolated_mixed_condition(self) -> bool:
        if self.references or self.wider or _SCOPE_CHANGE.search(self.clause.text):
            return False
        match = _CONDITIONAL.fullmatch(self.clause.text)
        if not match or not mixed_connectives(match["test"]):
            return False
        claims = bounded_claims(match["consequence"])
        return (
            len(claims) == 1
            and claims[0][1] in {"require", "prohibit", "permit"}
            and independently_scoped_action(claims[0][0]["body"])
        )

    @property
    def other_references(self) -> tuple[NumberedCitation, ...]:
        if self.qualification is None:
            return self.references
        # The leading qualification limits this clause. Its own citation does
        # not change the rule in the cited subsection.
        start = self.qualification.consequence.start
        return tuple(ref for ref in self.references if ref.wording.start >= start)

    def may_restrict(self, reference: NumberedCitation, target: NumberedPart) -> bool:
        if reference == self.nonlimiting:
            return False
        if reference in self.overrides:
            return True
        start = reference.wording.start - self.clause.start
        before = self.clause.text[:start]
        after = self.clause.text[start + len(reference.wording.text) :]
        if _CITED_SUBJECT.fullmatch(before) and _SUBJECT_DUTIES.match(after):
            return False
        if _SCOPED_DEFINITION.fullmatch(before) and (
            definition := _DEFINES_TERM.match(after)
        ):
            term = " ".join(definition["term"].casefold().split())
            target_text = " ".join(target.clause.text.casefold().split())
            return term in target_text
        return True


@dataclass(frozen=True, slots=True)
class SubsectionRestriction:
    mode: Literal["exclude", "only_if", "power"]
    wording: Passage
    cue: Passage
    targets: tuple[NumberedCitation, ...]
    condition: Passage | None = None
    paired: bool = False
    nominal: bool = False
    target_scope: Literal["all_rules", "duties", "specific_duty", "unresolved_duty"] = (
        "all_rules"
    )

    def relief(self) -> tuple[Passage, Passage | None, Passage | None, bool]:
        """Return the permission wording, its test and cue, and necessity."""
        text = self.wording.text
        tail = self.cue.start + len(self.cue.text) - self.wording.start
        if match := _TRAILING_RELIEF_GUARD.search(text, tail):
            capture = Capture(self.wording, match)
            return (
                self.wording.slice(0, len(text[: match.start()].rstrip(", "))),
                capture["test"],
                capture["guard"],
                bool(match["only"]),
            )
        if match := _LEADING_RELIEF_GUARD.match(text):
            capture = Capture(self.wording, match)
            return (
                self.wording.slice(match.end(), -1),
                capture["test"],
                capture["guard"],
                False,
            )
        return self.wording.slice(0, -1), None, None, False


def subsection_restrictions(
    parts: tuple[NumberedPart, ...],
) -> dict[str, SubsectionRestriction]:
    restrictions = {}
    for index, part in enumerate(parts):
        if part.qualification:
            continue
        text = part.clause.text
        if match := _PAIRED_POWER.fullmatch(text):
            capture = Capture(part.clause, match)
            targets = (
                tuple(
                    NumberedCitation(capture["target_words"], f"({earlier.label})")
                    for earlier in parts[:index]
                )
                if index == 2
                and not re.search(
                    r"\brestrictions?\Z", capture["target_words"].text, re.I
                )
                else ()
            )
            restrictions[part.label] = SubsectionRestriction(
                "power",
                part.clause,
                capture["cue"],
                targets,
                paired=True,
                target_scope="duties",
            )
            continue
        match = (
            _DIRECT_RESTRICTION.fullmatch(text)
            or _CLASS_EXEMPTION.fullmatch(text)
            or _CITED_POWER.fullmatch(text)
        )
        if not match:
            continue
        capture = Capture(part.clause, match)
        target_words = capture["targets"]
        targets = tuple(
            ref
            for ref in part.references
            if target_words.start <= ref.wording.start
            and ref.wording.start + len(ref.wording.text)
            <= target_words.start + len(target_words.text)
        )
        if not targets or any(
            ref.label.upper() != f"({ref.local_number})"
            or ref.local_number == part.label
            for ref in targets
        ):
            continue
        start = 0 if match.re is _DIRECT_RESTRICTION else match.end("cue")
        description = text[start : match.start("targets")].strip()
        target_scope: Literal[
            "all_rules", "duties", "specific_duty", "unresolved_duty"
        ] = "all_rules"
        if description:
            if _WHOLE_DUTIES.fullmatch(description):
                target_scope = "duties"
            elif _SINGLE_DUTY.fullmatch(description):
                target_scope = "specific_duty"
            else:
                target_scope = "unresolved_duty"
        paired = bool(re.match(r"(?:both|either)\b", description, re.I))
        if match.re is _CITED_POWER:
            restriction = SubsectionRestriction(
                "power",
                part.clause,
                capture["cue"],
                targets,
                paired=paired,
                target_scope=target_scope,
            )
        else:
            class_exemption = match.re is _CLASS_EXEMPTION
            excluding = None if class_exemption else match["excluding"]
            restriction = SubsectionRestriction(
                "exclude" if excluding or class_exemption else "only_if",
                part.clause,
                capture["cue"],
                targets,
                capture["condition"],
                paired=paired,
                nominal=class_exemption
                or bool(excluding and excluding.casefold() == "to"),
                target_scope=target_scope,
            )
        restrictions[part.label] = restriction
    return restrictions


def _citations(
    passage: Passage, section: str, statute: str | None
) -> tuple[NumberedCitation, ...]:
    return tuple(
        NumberedCitation(passage.slice(end - len(wording), end), label)
        for end, wording, label in citation_mentions(passage.text, section, statute)
    )


def _qualification(
    clause: Passage, section: str, statute: str | None
) -> NumberedQualification | None:
    lead = _LEADING.fullmatch(clause.text)
    if not lead:
        return None
    parts = Capture(clause, lead)
    span = parts["citation"]
    cites = _citations(span, section, statute)
    if len(cites) == 1 and cites[0].wording == span:
        return NumberedQualification(parts["cue"], cites[0], parts["body"])
    if len(cites) == 2:
        number, authority = cites
        if (
            number.label == authority.label
            and number.wording.start == span.start
            and authority.wording.start + len(authority.wording.text)
            == span.start + len(span.text)
            and re.fullmatch(
                r"\s+of\s+(?:the\s+)?",
                span.text[
                    len(number.wording.text) : authority.wording.start - span.start
                ],
                re.I,
            )
        ):
            return NumberedQualification(
                parts["cue"], NumberedCitation(span, authority.label), parts["body"]
            )
    return None


def _overrides(
    clause: Passage, references: tuple[NumberedCitation, ...]
) -> tuple[NumberedCitation, ...]:
    text = clause.text
    opening = _OVERRIDE_OPENING.match(text)
    lead = opening or _NAMED_RESTRICTION.match(text)
    start = lead.end() if lead else 0
    citation = SUBSECTION_CITATION.match(text, start)
    if citation and (opening or _RESTRICTS.match(text, citation.end())):
        end = clause.start + citation.end()
        return tuple(
            reference
            for reference in references
            if reference.local_number and reference.wording.start < end
        )
    return ()


def numbered_parts(
    source: Source, *, stop: int | None = None, nested_lists: bool = False
) -> tuple[str, tuple[NumberedPart, ...]]:
    passage = Passage(0, source.text[:stop]).slice(0)
    if passage.text.startswith("\ufeff"):
        passage = passage.slice(1)
    metadata = source.metadata
    heading = SECTION_HEADING.match(passage.text)
    if heading:
        section = heading[1].upper()
        passage = passage.slice(heading.end())
    else:
        provision = (
            re.match(r"(\d+[A-Z]*)(?=\(|$)", metadata.provision or "", re.I)
            if metadata
            else None
        )
        section = provision[1].upper() if provision else ""
    if not passage.text.startswith("("):
        return section, ()
    statute = metadata.statute if metadata else None
    marks = complete_subsections(passage.text)
    if not marks and (nested_lists or not _INLINE_LIST_MARKER.search(passage.text)):
        marks = inline_subsections(passage.text)
    if not marks:
        return section, ()
    ends = [*(m.start() for m in marks[1:]), len(passage.text)]
    parts = []
    for mark, end in zip(marks, ends, strict=True):
        stop = subsection_body_end(passage.text, mark.end(), end)
        clause = passage.slice(mark.end(), stop)
        region = passage.slice(mark.start(), stop)
        qualification = _qualification(clause, section, statute)
        refs = _citations(clause, section, statute)
        nonlimiting = None
        if nonlimit := _NONLIMITING.fullmatch(clause.text):
            citation = Capture(clause, nonlimit)["citation"]
            nonlimiting = next((ref for ref in refs if ref.wording == citation), None)
        overrides = _overrides(clause, refs)
        remainder = qualification.consequence.text if qualification else clause.text
        wider = bool(not overrides and _WIDER.search(_LOCAL_NAME.sub("", remainder)))
        section_wording = _THIS_SECTION.match(clause.text)
        section_override = bool(
            section_wording and _RESTRICTS.match(clause.text, section_wording.end())
        )
        parts.append(
            NumberedPart(
                mark[1].upper(),
                region,
                clause,
                qualification,
                refs,
                overrides,
                wider,
                section_override,
                nonlimiting,
            )
        )
    return section, tuple(parts)


def check_numbered_scope(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> None:
    """Verify ownership of literal leading qualifications and withheld overrides."""
    section, parts = numbered_parts(source)
    restrictions = subsection_restrictions(parts)
    if not any(
        part.qualification
        or part.section_override
        or part.isolated_mixed_condition
        or part.label in restrictions
        or any(ref.local_number for ref in part.references)
        for part in parts
    ):
        return
    by_id = {node.id: node for node in artifact.nodes}
    roots = tuple(by_id[key] for key in artifact.roots)
    offsets = [0]
    for char in source.text:
        offsets.append(offsets[-1] + len(char.encode()))

    def bounds(passage: Passage) -> tuple[int, int]:
        return offsets[passage.start], offsets[passage.start + len(passage.text)]

    def contains(anchors: tuple[Anchor, ...], passage: Passage) -> bool:
        start, end = bounds(passage)
        return any(
            a.source_id == source.id and a.start <= start and end <= a.end
            for a in anchors
        )

    def overlaps(anchors: tuple[Anchor, ...], passage: Passage) -> bool:
        start, end = bounds(passage)
        return any(
            a.source_id == source.id and a.start < end and start < a.end
            for a in anchors
        )

    def reject(message: str) -> None:
        raise CompilerError(Diagnostic("EVIDENCE_SCOPE", message, source_id=source.id))

    def statements(node: Node) -> tuple[Anchor, ...]:
        return node.anchors + tuple(
            anchor
            for role, link in containment(node)
            if role in {"then", "otherwise", "qualifies", "sanction"}
            for anchor in statements(by_id[link.to])
        )

    def base(node: Node) -> Node:
        while isinstance(node, Qualified):
            node = by_id[node.target.to]
        return node

    def duty(node: Node) -> bool:
        node = base(node)
        if isinstance(node, Conditional):
            return duty(by_id[node.then.to]) and (
                node.otherwise is None or duty(by_id[node.otherwise.to])
            )
        return isinstance(node, Effect) and node.mode in {"require", "prohibit"}

    def attached_modifiers(node: Node) -> Iterator[Node]:
        while isinstance(node, Qualified):
            yield from (by_id[link.to] for link in node.modifiers)
            node = by_id[node.target.to]

    def tested_wording(test: Node, wording: Passage) -> bool:
        return contains(test.anchors, wording) and (
            not isinstance(test, Not) or bool(re.search(r"\bnot\b", wording.text, re.I))
        )

    def mandatory_test(test: Node, wording: Passage) -> bool:
        if isinstance(test, All):
            return any(mandatory_test(by_id[link.to], wording) for link in test.members)
        return tested_wording(test, wording)

    def power_effect(owner: Node, scope: SubsectionRestriction) -> Effect | None:
        wording, test, guard, necessary = scope.relief()
        if test is not None and guard is not None:
            if necessary:
                if not isinstance(owner, Qualified):
                    return None
                matches = []
                for modifier in attached_modifiers(owner):
                    if isinstance(modifier, ExceptionModifier) and contains(
                        modifier.anchors, guard
                    ):
                        check = by_id[modifier.condition.to]
                        matches.append(
                            isinstance(check, Not)
                            and tested_wording(by_id[check.operand.to], test)
                        )
                if matches != [True]:
                    return None
                owner = base(owner)
            else:
                if not (
                    isinstance(owner, Conditional)
                    and contains(owner.condition.anchors, guard)
                    and tested_wording(by_id[owner.condition.to], test)
                ):
                    return None
                owner = base(by_id[owner.then.to])
        if (
            isinstance(owner, Effect)
            and owner.mode == "permit"
            and contains(owner.anchors, wording)
        ):
            return owner
        return None

    def valid_restriction(
        modifier: Node, scope: SubsectionRestriction, designation: NumberedCitation
    ) -> bool:
        if scope.mode == "power" and isinstance(modifier, SubjectTo):
            ref = by_id[modifier.reference.to]
            if (
                not isinstance(ref, Reference)
                or ref.target is None
                or not contains(ref.anchors, designation.wording)
            ):
                return False
            return power_effect(by_id[ref.target.to], scope) is not None
        if scope.mode == "power" or not isinstance(modifier, ExceptionModifier):
            return False
        test = by_id[modifier.condition.to]
        if scope.mode == "only_if":
            if not isinstance(test, Not):
                return False
            test = by_id[test.operand.to]
        # A negative test can be written literally as part of an exclusion.
        return bool(
            scope.condition
            and tested_wording(test, scope.condition)
            and (not scope.nominal or isinstance(test, Atom))
        )

    if restrictions:
        operative = {
            part.label: tuple(
                root
                for root in roots
                if not isinstance(root, Issue)
                and overlaps(statements(base(root)), part.clause)
            )
            for part in parts
        }
        for scope in restrictions.values():
            if contains(excluded, scope.wording):
                continue
            targets = {target.local_number: target for target in scope.targets}
            if scope.paired and len(targets) != 2 and any(operative.values()):
                reject(
                    "The paired override has no identifiable pair of earlier duties."
                )
            cue = scope.cue
            if scope.nominal and re.search(r"\bapply\s+to\Z", cue.text, re.I):
                cue = cue.slice(0, cue.text.lower().rindex("to"))
            for label, owners in operative.items():
                designation = targets.get(label)
                if (
                    designation is not None
                    and owners
                    and scope.target_scope != "all_rules"
                ):
                    if (
                        scope.target_scope == "unresolved_duty"
                        or scope.target_scope == "specific_duty"
                        and len(owners) != 1
                        or not all(duty(owner) for owner in owners)
                    ):
                        reject(
                            f"The written override does not identify those rules in subsection ({label}) as its duties."
                        )
                for owner in owners:
                    matches = [
                        m for m in attached_modifiers(owner) if contains(m.anchors, cue)
                    ]
                    if designation is None:
                        if matches:
                            reject(f"The override does not name subsection ({label}).")
                        continue
                    if scope.paired and not (
                        isinstance(effect := base(owner), Effect)
                        and effect.mode in {"require", "prohibit"}
                    ):
                        reject(
                            "The paired override must target two identifiable duties."
                        )
                    if (
                        not matches
                        and scope.mode == "only_if"
                        and scope.condition is not None
                        and isinstance(rule := base(owner), Conditional)
                        and mandatory_test(by_id[rule.condition.to], scope.condition)
                    ):
                        continue
                    if len(matches) != 1 or not valid_restriction(
                        matches[0], scope, designation
                    ):
                        reject(
                            f"Attach the written override to the rule in subsection ({label})."
                        )

    retained = {
        part.label: tuple(
            root
            for root in roots
            if not isinstance(root, Issue) and overlaps(statements(root), part.clause)
        )
        for part in parts
    }
    withheld = {
        part.label
        for part in parts
        if any(
            isinstance(root, Issue) and contains(root.anchors, part.clause)
            for root in roots
        )
    }
    by_number = {part.label: part for part in parts}
    for part in parts:
        if contains(excluded, part.clause):
            continue

        if part.isolated_mixed_condition and (
            part.label not in withheld or retained[part.label]
        ):
            reject(
                f"The condition in subsection ({part.label}) mixes unresolved conjunction and disjunction."
            )
        if part.label in withheld:
            if part.section_override and any(retained.values()):
                reject(
                    f"The unresolved override in subsection ({part.label}) can reach the whole section."
                )
            if any(
                retained.get(citation.local_number or "") for citation in part.overrides
            ):
                reject(
                    f"Withhold the duty that subsection ({part.label}) may override."
                )
            if any(
                retained.get(number) and part.may_restrict(citation, by_number[number])
                for citation in part.other_references
                if (number := citation.local_number) is not None
            ):
                reject(
                    f"A withheld citation in subsection ({part.label}) may affect the cited duty."
                )
        qualification = part.qualification
        if qualification is None:
            continue
        citation = qualification.citation
        number = citation.local_number
        # A lettered destination can be projected into a shared branch. Its
        # ownership is established by the paragraph-specific extractor.
        if number is not None and citation.label.upper() != f"({number})":
            continue
        for owner in retained[part.label]:
            modifiers = (
                tuple(by_id[link.to] for link in owner.modifiers)
                if isinstance(owner, Qualified)
                else ()
            )
            references = [
                by_id[modifier.reference.to]
                for modifier in modifiers
                if isinstance(modifier, SubjectTo)
                and contains(
                    modifier.anchors + modifier.reference.anchors, qualification.cue
                )
                and contains(by_id[modifier.reference.to].anchors, citation.wording)
            ]
            if len(references) != 1 or not isinstance(references[0], Reference):
                reject(
                    f"Keep the written 'subject to' dependency on the statement in subsection ({part.label})."
                )
            reference = references[0]
            assert isinstance(reference, Reference)
            if number and reference.target is not None:
                destination = by_number.get(number)
                if destination is None or not overlaps(
                    by_id[reference.target.to].anchors, destination.region
                ):
                    reject(
                        f"The local reference in subsection ({part.label}) must cite its actual numbered target."
                    )
            if number in withheld and reference.resolution != "unresolved":
                reject(
                    f"The cited subsection ({number}) is withheld in this selection."
                )
            if (
                number
                and number not in retained
                or section
                and citation.label[:1].isdigit()
                and citation.label.upper() != section
            ) and reference.resolution == "local":
                reject(
                    f"The cited provision in subsection ({part.label}) is outside this selection."
                )
