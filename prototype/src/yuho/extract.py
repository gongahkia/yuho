import re
from bisect import bisect_right
from dataclasses import dataclass
from importlib.resources import files
from itertools import pairwise
from typing import Literal, Protocol

from pydantic import Field, ValidationError

from .actor_roster import check_offence_roster, offence_roster, retain_qualified_roster
from .ast import (
    SANCTION_GROUP_SCHEMA_VERSION,
    SCHEMA_VERSION,
    TEMPORAL_SCHEMA_VERSION,
    All,
    Any,
    Artifact,
    Atom,
    Conditional,
    Definition,
    Effect,
    ExceptionModifier,
    Issue,
    Node,
    Not,
    Qualified,
    Reference,
    SubjectTo,
)
from .action_scope import action_scopes, check_action_scope
from .claim_scope import check_claim_scope, check_protected_conditions, written_claim
from .citations import citation_mentions, reproduced_wording
from .assessment_ownership import check_assessment_ownership
from .clause_scope import check_clause_scope
from .conduct_ownership import check_conduct_ownership
from .coordinated import actor_restriction_anchor
from .diagnostics import CompilerError, Diagnostic
from .group_derivation import same_derivation
from .generic_evidence import (
    check_coverage,
    check_exception_cue,
    check_modal_force,
    check_negation,
    group_verdicts,
    groups_under,
)
from .group_evidence import check_group_evidence
from .group_recovery import (
    check_complete_guard_atoms,
    check_unsettled_condition_ownership,
    recover_group_scope,
)
from .earlier_rules import check_earlier_limits
from .enrich import ADDITIONAL_SANCTION_CHOICE
from .illustrations import (
    find_illustrations,
    interleaved_illustration_spans,
    prefix_before_illustrations,
    terminal_illustration_prefix,
)
from .numbered_scope import check_numbered_scope, numbered_parts
from .listed_group_evidence import checked_list_groups
from .layout import MAX_RULE_CHARACTERS, inline_scope_spans, unfinished_paragraph
from .modal import EMBEDDED_QUESTION, bounded_claims
from .ownership import (
    SourceRanges,
    check_assertion_boundaries,
    check_interrupted_claims,
    check_link_quotations,
)
from .partial_lists import check_partial_lists
from .provision_scope import bind_provisions, check_joint_sentences
from .record_scope import check_record_scope, record_paragraphs
from .rule_passage import Passage
from .scope_wording import check_scope_wording
from .single_rule import check_single_rule, selection_rule
from .sentencing_scope import (
    bind_sentencing_bearers,
    check_sentencing_scope,
    sentencing_clauses,
)
from .source import Anchor, Record, Source, ingest_source, recover_span
from .temporal_scope import check_temporal_scope, sentence_regions
from .validate import (
    MAX_ANCHORS,
    MAX_LINKS,
    MAX_NODES,
    ValidatedArtifact,
    decode_document_json,
    validate_artifact,
)

ProposalVersion = Literal[
    "yuho.extraction-proposal/v1",
    "yuho.extraction-proposal/v3",
    "yuho.extraction-proposal/v4",
]
PROPOSAL_VERSION: Literal["yuho.extraction-proposal/v1"] = "yuho.extraction-proposal/v1"
SANCTION_GROUP_PROPOSAL_VERSION: Literal["yuho.extraction-proposal/v3"] = (
    "yuho.extraction-proposal/v3"
)
TEMPORAL_PROPOSAL_VERSION: Literal["yuho.extraction-proposal/v4"] = (
    "yuho.extraction-proposal/v4"
)
COMPACT_PROPOSAL_VERSION = "yuho.extraction-proposal/v2"
PROMPT_VERSION = "yuho.extraction-prompt/v5"
GROUNDING_VERSION = "yuho.source-grounding/v165"
MAX_PROPOSAL_BYTES = 256 * 1024
MAX_SEGMENTS = 128
Kind = Literal[
    "atom",
    "all",
    "any",
    "not",
    "effect",
    "conditional",
    "qualified",
    "definition",
    "exception",
    "subject_to",
    "reference",
    "issue",
]
Role = Literal[
    "mentions",
    "member",
    "operand",
    "when",
    "then",
    "otherwise",
    "qualifies",
    "modifier",
    "exception_when",
    "exception_to",
    "subject_to",
    "refers_to",
]
ProposedKind = Literal[Kind, "sanction_group", "temporal"]
ProposedRole = Literal[Role, "sanction", "temporal_event"]


class Evidence(Record):
    segment: str
    excerpt: str


class ProposedNode(Record):
    id: str
    kind: ProposedKind
    evidence: tuple[Evidence, ...]
    value: str | None
    reason: str | None
    term: tuple[Evidence, ...]
    meaning: tuple[Evidence, ...]


class ProposedLink(Record):
    owner: str
    to: str
    role: ProposedRole = Field(
        description="exception_to and refers_to are cross-links. All other roles contain the target."
    )
    evidence: tuple[Evidence, ...]


class ExtractionProposal(Record):
    schema_version: ProposalVersion
    source_sha256: str
    roots: tuple[str, ...] = Field(
        description="IDs of statements or issues with no containing parent. Every other node has exactly one containing parent."
    )
    nodes: tuple[ProposedNode, ...]
    links: tuple[ProposedLink, ...]


class CompactNode(Record):
    id: str
    kind: Kind
    evidence: tuple[int, ...]
    value: str | None
    reason: str | None
    term: tuple[int, ...]
    meaning: tuple[int, ...]


class CompactLink(Record):
    owner: str
    to: str
    role: Role
    evidence: tuple[int, ...]


class CompactExtractionProposal(Record):
    schema_version: Literal["yuho.extraction-proposal/v2"]
    source_sha256: str
    roots: tuple[str, ...]
    evidence: tuple[Evidence, ...]
    nodes: tuple[CompactNode, ...]
    links: tuple[CompactLink, ...]


@dataclass(frozen=True, slots=True)
class Segment:
    id: str
    start: int
    text: str


@dataclass(frozen=True, slots=True)
class Selection:
    source: Source
    segments: tuple[Segment, ...]


class Extractor(Protocol):
    def propose(self, selection: Selection) -> ExtractionProposal: ...


def extraction_prompt() -> str:
    resource = PROMPT_VERSION.removeprefix("yuho.").replace("/", "-") + ".txt"
    return files("yuho").joinpath(resource).read_bytes().decode("utf-8")


def prepare_selection(source: Source) -> Selection:
    if not source.text.strip():
        raise CompilerError(
            Diagnostic(
                "EMPTY_SELECTION", "Select some text to interpret.", source_id=source.id
            )
        )
    segments = [Segment("s0", 0, source.text)]
    offset = 0
    for line in source.text.splitlines(keepends=True):
        if line.strip() and line != source.text and len(segments) < MAX_SEGMENTS:
            segments.append(Segment(f"s{len(segments)}", offset, line))
        offset += len(line.encode("utf-8"))
    return Selection(source, tuple(segments))


def citation_segments(selection: Selection) -> tuple[Segment, ...]:
    """Give identical citation spellings independent addresses in a short selection."""
    text = selection.source.text
    if len(text) > MAX_RULE_CHARACTERS:
        return ()
    slices: list[Segment] = []
    for end, phrase, _ in citation_mentions(text, "", None):
        start = len(text[: end - len(phrase)].encode())
        slices.append(Segment(f"q{len(slices) + 1}", start, phrase))
        if len(slices) == MAX_SEGMENTS:
            break
    return tuple(slices)


def sentencing_segments(selection: Selection) -> tuple[Segment, ...]:
    text = selection.source.text
    clauses = sentencing_clauses(selection.source)
    parts = [clause.wording for clause in clauses]
    for clause in clauses:
        parts.extend(tier.wording for tier in clause.tiers)
        if clause.interaction:
            parts.append(clause.interaction.connector)
        if clause.supplement:
            parts.extend((clause.consequence, clause.supplement.wording))
    if roster := offence_roster(selection.source):
        parts.extend(roster.excerpts)
    return tuple(
        Segment(f"z{index}", len(text[: part.start].encode()), part.text)
        for index, part in enumerate(parts, 1)
    )


def modal_sentence_segments(selection: Selection) -> tuple[Segment, ...]:
    text = selection.source.text
    claims = bounded_claims(text)
    if (
        not claims
        and (prefix := terminal_illustration_prefix(selection.source)) is not None
    ):
        claims = bounded_claims(prefix.decode())
    return tuple(
        Segment(f"t{index}", len(text[: sentence.start()].encode()), sentence[0])
        for index, (sentence, _) in enumerate(claims, 1)
    )


def clause_segments(selection: Selection) -> tuple[Segment, ...]:
    """Offer deterministic sub-line slices for disambiguating exact quotes."""
    segments: list[Segment] = []
    lines = selection.segments[1:]
    if not lines and len(selection.source.text) <= MAX_RULE_CHARACTERS:
        lines = selection.segments[:1]
    for pattern, separators in ((r"[^,;]+", ",;"), (r"[^;]+", ";")):
        for line in lines:
            if not any(punctuation in line.text for punctuation in separators):
                continue
            for piece in re.finditer(pattern, line.text):
                if not piece[0].strip():
                    continue
                start = line.start + len(line.text[: piece.start()].encode("utf-8"))
                segments.append(Segment(f"c{len(segments) + 1}", start, piece[0]))
                if len(segments) == MAX_SEGMENTS:
                    return tuple(segments)
    return tuple(segments)


def interrupted_verb_segments(selection: Selection) -> tuple[Segment, ...]:
    """Address verbs before comma-delimited exceptions and conditions."""
    segments: list[Segment] = []
    # append new patterns to keep old segment IDs stable for saved proposals
    for parts, pattern in (
        (selection.segments[1:], r"\bis(?=,[^\S\r\n]*unless\b)"),
        (selection.segments[:1], r"\bshall(?=,\s*(?:if|where)\b)"),
        (
            selection.segments[:1],
            r"\b(?:(?:may|must)(?=,\s*(?:if|when|where)\b)|shall(?=,\s*when\b))",
        ),
    ):
        for part in parts:
            for token in re.finditer(pattern, part.text, re.IGNORECASE):
                start = part.start + len(part.text[: token.start()].encode("utf-8"))
                segments.append(Segment(f"m{len(segments) + 1}", start, token[0]))
                if len(segments) == MAX_SEGMENTS:
                    return tuple(segments)
    return tuple(segments)


def inline_scope_segments(selection: Selection) -> tuple[Segment, ...]:
    """Address repeated wording in a structurally marked single-line selection."""
    text = selection.source.text
    result: list[Segment] = []
    if (
        len(text.removeprefix("\ufeff").strip().removesuffix("."))
        <= MAX_RULE_CHARACTERS
    ):
        for start, end in inline_scope_spans(text):
            result.append(
                Segment(
                    f"n{len(result) + 1}",
                    len(text[:start].encode("utf-8")),
                    text[start:end],
                )
            )
            if len(result) == MAX_SEGMENTS:
                break
    return tuple(result)


def numbered_scope_segments(selection: Selection) -> tuple[Segment, ...]:
    """Address whole physical or flattened subsections, including their labels."""
    source = selection.source
    prefix = terminal_illustration_prefix(source)
    _, parts = numbered_parts(source, stop=len(prefix.decode()) if prefix else None)
    return tuple(
        Segment(
            f"u{index}",
            len(source.text[: part.region.start].encode()),
            part.region.text,
        )
        for index, part in enumerate(parts, 1)
    )


def record_paragraph_segments(selection: Selection) -> tuple[Segment, ...]:
    source = selection.source
    return tuple(
        Segment(
            f"v{index}",
            len(source.text[: claim.wording.start].encode()),
            claim.wording.text,
        )
        for index, claim in enumerate(record_paragraphs(source), 1)
    )


def temporal_sentence_segments(selection: Selection) -> tuple[Segment, ...]:
    source = selection.source
    return tuple(
        Segment(f"w{index}", len(source.text[: part.start].encode()), part.text)
        for index, part in enumerate(sentence_regions(source.text), 1)
    )


def action_scope_segments(selection: Selection) -> tuple[Segment, ...]:
    source = selection.source
    passages = dict.fromkeys(
        piece for scope in action_scopes(source) for piece in scope.evidence()
    )
    if not passages:
        return ()
    offsets = [0]
    for char in source.text:
        offsets.append(offsets[-1] + len(char.encode()))
    return tuple(
        Segment(f"x{index}", offsets[piece.start], piece.text)
        for index, piece in enumerate(passages, 1)
    )


def single_rule_segments(selection: Selection) -> tuple[Segment, ...]:
    if (frame := selection_rule(selection.source)) is None:
        return ()
    text = selection.source.text
    return tuple(
        Segment(f"y{index}", len(text[: part.start].encode()), part.text)
        for index, part in enumerate(frame.evidence(), 1)
    )


def schedule_number_segments(selection: Selection) -> tuple[Segment, ...]:
    """Cite a physical entry number even when the same number ends its body."""
    segments: list[Segment] = []
    for line in selection.segments[1:]:
        if match := re.match(r"[1-9]\d{0,3}\.(?=[^\S\r\n]+\S)", line.text):
            segments.append(Segment(f"r{len(segments) + 1}", line.start, match[0]))
    return tuple(segments)


def shared_citation_segments(selection: Selection) -> tuple[Segment, ...]:
    """Address the repeated section identifier that leads a shorthand citation."""
    pattern = re.compile(
        r"\bsections?[^\S\r\n]+[1-9]\d{0,3}[A-Z]*"
        r"(?=\([a-z]\)(?:[^\S\r\n]+or[^\S\r\n]+|,[^\S\r\n]*)\([a-z]\))",
        re.I,
    )
    slices: list[Segment] = []
    for line in selection.segments[1:] or selection.segments[:1]:
        for match in pattern.finditer(line.text):
            start = line.start + len(line.text[: match.start()].encode())
            slices.append(Segment(f"j{len(slices) + 1}", start, match[0]))
            if len(slices) == MAX_SEGMENTS:
                return tuple(slices)
    return tuple(slices)


def definition_term_segments(selection: Selection) -> tuple[Segment, ...]:
    """Address an unquoted defined term that repeats in its own definition."""
    pattern = re.compile(
        r"^[^\S\r\n]*(?:\([a-z]\)[^\S\r\n]+)?(?:an?[^\S\r\n]+)?"
        r"(?P<term>[^\W\d_]+(?:[ -][^\W\d_]+){0,3}?)"
        r"(?=[^\S\r\n]+(?:means|includes)[^\S\r\n]+)",
        re.I,
    )
    slices: list[Segment] = []
    for line in selection.segments[1:] or selection.segments[:1]:
        if match := pattern.match(line.text):
            start = line.start + len(line.text[: match.start("term")].encode())
            slices.append(Segment(f"d{len(slices) + 1}", start, match["term"]))
    return tuple(slices)


def load_proposal(data: bytes) -> ExtractionProposal:
    if len(data) > MAX_PROPOSAL_BYTES:
        raise CompilerError(Diagnostic("RESOURCE_LIMIT", "Proposal exceeds 256 KiB."))
    fields = decode_document_json(data)
    version = fields.get("schema_version") if isinstance(fields, dict) else None
    if isinstance(fields, dict) and version not in (
        PROPOSAL_VERSION,
        COMPACT_PROPOSAL_VERSION,
        SANCTION_GROUP_PROPOSAL_VERSION,
        TEMPORAL_PROPOSAL_VERSION,
    ):
        raise CompilerError(
            Diagnostic(
                "PROPOSAL_VERSION",
                "Unrecognised extraction proposal version.",
            )
        )
    try:
        if version == COMPACT_PROPOSAL_VERSION:
            return _expand_proposal(CompactExtractionProposal.model_validate_json(data))
        return ExtractionProposal.model_validate_json(data)
    except ValidationError as error:
        raise CompilerError(
            *(
                Diagnostic("PROPOSAL_SCHEMA", e["msg"], e["loc"])
                for e in error.errors(include_input=False, include_url=False)
            )
        ) from None


def _expand_proposal(proposal: CompactExtractionProposal) -> ExtractionProposal:
    table = proposal.evidence
    reference_count = 0
    if len(table) > MAX_ANCHORS:
        raise CompilerError(
            Diagnostic("RESOURCE_LIMIT", "Proposal has too many evidence items.")
        )

    def resolve(indices: tuple[int, ...]) -> tuple[Evidence, ...]:
        nonlocal reference_count
        reference_count += len(indices)
        if reference_count > MAX_ANCHORS:
            raise CompilerError(
                Diagnostic("RESOURCE_LIMIT", "Proposal has too many evidence spans.")
            )
        result = []
        for index in indices:
            if not 0 <= index < len(table):
                raise CompilerError(
                    Diagnostic(
                        "PROPOSAL_EVIDENCE_INDEX",
                        f"Evidence index {index} is outside the proposal evidence table.",
                    )
                )
            result.append(table[index])
        return tuple(result)

    return ExtractionProposal(
        schema_version=PROPOSAL_VERSION,
        source_sha256=proposal.source_sha256,
        roots=proposal.roots,
        nodes=tuple(
            ProposedNode(
                id=node.id,
                kind=node.kind,
                evidence=resolve(node.evidence),
                value=node.value,
                reason=node.reason,
                term=resolve(node.term),
                meaning=resolve(node.meaning),
            )
            for node in proposal.nodes
        ),
        links=tuple(
            ProposedLink(
                owner=link.owner,
                to=link.to,
                role=link.role,
                evidence=resolve(link.evidence),
            )
            for link in proposal.links
        ),
    )


@dataclass(frozen=True, slots=True)
class ReplayExtractor:
    data: bytes

    def propose(self, selection: Selection) -> ExtractionProposal:
        return load_proposal(self.data)


def extract(
    source: Source,
    extractor: Extractor,
    *,
    generic: bool = False,
    unproven: bool = False,
) -> ValidatedArtifact:
    selection = prepare_selection(source)
    return ground_proposal(
        selection, extractor.propose(selection), generic=generic, unproven=unproven
    )


# Each role maps to a field in the existing AST. Singleton roles cannot be overwritten.
_ROLE_FIELDS: dict[ProposedKind, dict[ProposedRole, tuple[str, bool]]] = {
    "atom": {"mentions": ("references", True)},
    "effect": {"mentions": ("references", True)},
    "definition": {"mentions": ("references", True)},
    "all": {"member": ("members", True)},
    "any": {"member": ("members", True)},
    "sanction_group": {"sanction": ("members", True)},
    "not": {"operand": ("operand", False)},
    "conditional": {
        "when": ("condition", False),
        "then": ("then", False),
        "otherwise": ("otherwise", False),
    },
    "qualified": {"qualifies": ("target", False), "modifier": ("modifiers", True)},
    "exception": {
        "exception_when": ("condition", False),
        "exception_to": ("target", False),
    },
    "temporal": {"temporal_event": ("event", False)},
    "subject_to": {"subject_to": ("reference", False)},
    "reference": {"refers_to": ("target", False)},
}
_VALUE_FIELDS = {
    "effect": "mode",
    "temporal": "relation",
    "sanction_group": "mode",
    "definition": "mode",
    "reference": "resolution",
    "issue": "status",
}


def ground_proposal(
    selection: Selection,
    proposal: ExtractionProposal,
    *,
    excluded: tuple[Anchor, ...] = (),
    generic: bool = False,
    unproven: bool = False,
    lenient: bool = False,
) -> ValidatedArtifact:
    """Admit an explicit branch only with a source derivation for its ownership.

    With `unproven`, a group that the wording neither proves nor contradicts is kept.
    That result is a model reading. Pair it with the verified one in a review overlay.
    With `lenient`, only the checks that read the wording alone run, so a reading
    the recognisers cannot account for is still kept unless the wording refutes it.
    """
    if unproven and not generic:
        raise ValueError("An unproven reading needs the generic refutation checks.")
    if lenient and not unproven:
        raise ValueError("A lenient reading is never a verified one.")
    from .rules import group_derivations

    result, verified = _resolve_candidate(
        selection, proposal, excluded=excluded, lenient=lenient
    )
    tried_grammar = False
    refuted: frozenset[str] = frozenset()
    admitted: frozenset[str] = frozenset()  # unproven groups kept for a model reading

    def checked(result: ValidatedArtifact) -> ValidatedArtifact:
        if generic:
            check_coverage(result.artifact, selection.source)
            check_negation(result.artifact, selection.source)
            check_exception_cue(result.artifact, selection.source)
            check_modal_force(result.artifact, selection.source)
        return result

    if lenient:
        _, refuted = group_verdicts(result.artifact, selection.source)
        if refuted:
            raise _failure(
                "GROUP_REFUTED",
                "The written connectives contradict this group. Check whether its members are joined by “and” or “or”.",
                min(refuted),
                selection.source.id,
            )
        return checked(result)
    while True:
        try:
            check_unsettled_condition_ownership(result.artifact, selection.source)
            if generic:  # connectives written between members can vouch for a group
                witnessed, refuted = group_verdicts(result.artifact, selection.source)
                verified |= witnessed | admitted
            check_group_evidence(result.artifact, selection.source, verified=verified)
        except CompilerError as error:
            diagnostic = error.diagnostics[0]
            if (
                diagnostic.code
                not in {"GROUP_SCOPE_UNVERIFIED", "UNRESOLVED_CONDITION_OWNER"}
                or not diagnostic.node_id
            ):
                raise
            owner_uncertain = diagnostic.code == "UNRESOLVED_CONDITION_OWNER"
            if not owner_uncertain and not tried_grammar:
                # The grammar reads only the source. Compare its complete interpretation,
                # including cross-links and byte positions, before trusting its group.
                for reference in group_derivations(selection):
                    try:
                        expected, _ = _resolve_candidate(
                            selection, reference, excluded=excluded
                        )
                    except CompilerError:
                        continue  # an inadmissible source derivation cannot vouch for the proposal
                    if same_derivation(result.artifact, expected.artifact):
                        return checked(result)
                tried_grammar = True
            if unproven and not owner_uncertain and not refuted:
                # Nothing written contradicts this group, and nothing proves it either.
                admitted |= groups_under(result.artifact, diagnostic.node_id)
                continue
            repaired = recover_group_scope(
                selection,
                proposal,
                result,
                diagnostic.node_id,
                quote_guard=not owner_uncertain,
                reason=diagnostic.message,
            )
            if repaired is None:
                raise
            try:
                recovered = _resolve_candidate(selection, repaired, excluded=excluded)
            except CompilerError:
                withheld = recover_group_scope(
                    selection,
                    proposal,
                    result,
                    diagnostic.node_id,
                    quote_guard=False,
                    reason=diagnostic.message,
                )
                if withheld is None or withheld == repaired:
                    raise
                repaired = withheld
                recovered = _resolve_candidate(selection, repaired, excluded=excluded)
            # Each rewrite removes a group or replaces its affected statement with an issue.
            proposal = repaired
            result, verified = recovered
        else:
            break
    return checked(result)


def _resolve_candidate(
    selection: Selection,
    proposal: ExtractionProposal,
    *,
    excluded: tuple[Anchor, ...] = (),
    lenient: bool = False,
) -> tuple[ValidatedArtifact, frozenset[str]]:
    source = selection.source
    if proposal.source_sha256 != source.sha256:
        raise CompilerError(
            Diagnostic(
                "PROPOSAL_SOURCE",
                "Proposal digest does not match this selection.",
                source_id=source.id,
            )
        )
    if (
        len(proposal.nodes) > MAX_NODES
        or len(proposal.roots) > MAX_NODES
        or len(proposal.links) > MAX_LINKS
    ):
        raise CompilerError(
            Diagnostic("RESOURCE_LIMIT", "Proposal has too many nodes, roots or links.")
        )

    segments = {segment.id: segment for segment in selection.segments}
    original = source.original_bytes()
    anchor_count = 0
    material: list[Anchor] = []

    def resolve(items: tuple[Evidence, ...], node_id: str) -> tuple[Anchor, ...]:
        nonlocal anchor_count
        anchor_count += len(items)
        if anchor_count > MAX_ANCHORS:
            raise CompilerError(
                Diagnostic("RESOURCE_LIMIT", "Proposal has too many evidence spans.")
            )
        anchors = []
        for item in items:
            segment = segments.get(item.segment)
            if segment is None and (
                kind := re.fullmatch(r"([cdjmnqrtuvwxyz])[1-9]\d*", item.segment)
            ):
                slices = {
                    "c": clause_segments,
                    "d": definition_term_segments,
                    "j": shared_citation_segments,
                    "m": interrupted_verb_segments,
                    "n": inline_scope_segments,
                    "q": citation_segments,
                    "r": schedule_number_segments,
                    "t": modal_sentence_segments,
                    "u": numbered_scope_segments,
                    "v": record_paragraph_segments,
                    "w": temporal_sentence_segments,
                    "x": action_scope_segments,
                    "y": single_rule_segments,
                    "z": sentencing_segments,
                }[kind[1]]
                segments.update({part.id: part for part in slices(selection)})
                segment = segments.get(item.segment)
            if segment is None or not item.excerpt.strip():
                raise _failure(
                    "EVIDENCE_INVALID",
                    "Evidence requires a known segment and nonblank exact excerpt.",
                    node_id,
                    source.id,
                )
            index = segment.text.find(item.excerpt)
            if index < 0:
                raise _failure(
                    "EVIDENCE_NOT_FOUND",
                    f"Exact excerpt is absent from segment {segment.id}.",
                    node_id,
                    source.id,
                )
            if segment.text.find(item.excerpt, index + 1) >= 0:
                raise _failure(
                    "EVIDENCE_AMBIGUOUS",
                    f"Excerpt has multiple matches in segment {segment.id}. Use a narrower segment or a longer excerpt.",
                    node_id,
                    source.id,
                )
            start = segment.start + len(segment.text[:index].encode("utf-8"))
            expected = item.excerpt.encode("utf-8")
            anchor = Anchor(source_id=source.id, start=start, end=start + len(expected))
            if recover_span(source.id, original, anchor) != expected:
                raise _failure(
                    "EVIDENCE_INVALID",
                    "Segment does not agree with original bytes.",
                    node_id,
                    source.id,
                )
            anchors.append(anchor)
            material.append(anchor)
        return tuple(anchors)

    kinds: dict[str, ProposedKind] = {}
    nodes: dict[str, dict[str, object]] = {}
    for node in proposal.nodes:
        if (
            node.kind == "temporal"
            and proposal.schema_version != TEMPORAL_PROPOSAL_VERSION
        ):
            raise _failure(
                "PROPOSAL_VERSION", "Temporal modifiers require proposal v4.", node.id
            )
        if (
            node.kind == "sanction_group"
            and proposal.schema_version == PROPOSAL_VERSION
        ):
            raise _failure(
                "PROPOSAL_VERSION", "Sanction groups require proposal v3.", node.id
            )
        if node.id in nodes:
            raise _failure("PROPOSAL_NODE", "Duplicate proposed node ID.", node.id)
        if (node.value is not None) != (node.kind in _VALUE_FIELDS) or (
            node.reason is not None
        ) != (node.kind == "issue"):
            raise _failure(
                "PROPOSAL_NODE",
                "Node has missing or inapplicable value or reason.",
                node.id,
            )
        if node.kind != "definition" and (node.term or node.meaning):
            raise _failure(
                "PROPOSAL_NODE",
                "Only a definition can supply term or meaning evidence.",
                node.id,
            )
        row: dict[str, object] = {
            "id": node.id,
            "kind": node.kind,
            "anchors": resolve(node.evidence, node.id),
        }
        if node.value is not None:
            row[_VALUE_FIELDS[node.kind]] = node.value
        if node.kind == "issue":
            row["reason"] = node.reason
        if node.kind == "definition":
            row.update(
                term=resolve(node.term, node.id), meaning=resolve(node.meaning, node.id)
            )
        if node.kind in ("all", "any", "sanction_group", "qualified"):
            row["modifiers" if node.kind == "qualified" else "members"] = ()
        kinds[node.id], nodes[node.id] = node.kind, row

    repeated: dict[tuple[str, str], list[dict[str, object]]] = {}
    relation_evidence: dict[str, list[Anchor]] = {}
    for link in proposal.links:
        role = (
            _ROLE_FIELDS.get(kinds[link.owner], {}).get(link.role)
            if link.owner in kinds
            else None
        )
        if role is None or link.to not in nodes:
            raise _failure(
                "PROPOSAL_LINK",
                f"Invalid endpoints or role for {link.role} link.",
                link.owner,
            )
        field, many = role
        anchors = resolve(link.evidence, link.owner)
        relation_evidence.setdefault(link.role, []).extend(anchors)
        value: dict[str, object] = {"to": link.to, "anchors": anchors}
        if many:
            repeated.setdefault((link.owner, field), []).append(value)
        elif field in nodes[link.owner]:
            raise _failure(
                "PROPOSAL_LINK", f"Duplicate singleton role {link.role}.", link.owner
            )
        else:
            nodes[link.owner][field] = value
    for (owner, field), links in repeated.items():
        nodes[owner][field] = tuple(links)

    issues = [
        node
        for node in proposal.nodes
        if node.kind == "issue" and node.id in proposal.roots
    ]
    has_statements = any(
        kinds.get(root)
        in ("effect", "sanction_group", "conditional", "qualified", "definition")
        for root in proposal.roots
    )
    status = (
        ("partial" if issues else "interpreted")
        if has_statements
        else (
            "ambiguous"
            if any(node.value == "ambiguous" for node in issues)
            else "unsupported"
        )
    )
    try:
        artifact = Artifact.model_validate(
            {
                "schema_version": (
                    TEMPORAL_SCHEMA_VERSION
                    if "temporal" in kinds.values()
                    else SANCTION_GROUP_SCHEMA_VERSION
                    if "sanction_group" in kinds.values()
                    else SCHEMA_VERSION
                ),
                "sources": (source,),
                "status": status,
                "roots": proposal.roots,
                "nodes": tuple(nodes.values()),
            }
        )
    except ValidationError as error:
        raise CompilerError(
            *(
                Diagnostic("PROPOSAL_AST", e["msg"], e["loc"])
                for e in error.errors(include_input=False, include_url=False)
            )
        ) from None
    result = validate_artifact(artifact)
    if _overlaps(material, excluded):
        raise _failure(
            "ILLUSTRATION_EVIDENCE",
            "The rule proposal cites an illustration.",
            source_id=source.id,
        )
    if lenient:  # skip every check that needs a recogniser for this drafting pattern
        return result, frozenset()
    if not excluded and bind_provisions(artifact, diagnose=True):
        return result, frozenset()
    if (
        not excluded
        and (qualified := retain_qualified_roster(artifact, source)) is not artifact
    ):
        return validate_artifact(qualified), frozenset()
    bound = bind_sentencing_bearers(artifact, source)
    if bound is not artifact:
        result = validate_artifact(bound)
    checked_groups = _check_qualifiers(result, relation_evidence, material)
    check_complete_guard_atoms(result.artifact, source)
    return result, checked_groups


def _check_independent_clauses(result: ValidatedArtifact, source: Source) -> None:
    """Check force and operative coverage wherever the clause scan is complete."""
    claims = bounded_claims(source.text)
    if not claims:
        return
    nodes = {node.id: node for node in result.artifact.nodes}
    roots = [nodes[key] for key in result.artifact.roots]
    raw = source.original_bytes()

    def byte_span(match: re.Match[str], group: str) -> tuple[int, int]:
        a, b = match.span(group)
        return len(source.text[:a].encode()), len(source.text[:b].encode())

    def covers(anchors: tuple[Anchor, ...], span: tuple[int, int]) -> bool:
        start, end = span
        for anchor in sorted(anchors, key=lambda a: a.start):
            if anchor.end <= start or anchor.start >= end:
                continue
            if raw[start : anchor.start].decode().strip():
                return False
            start = max(start, anchor.end)
        return start >= end

    def within(anchors: tuple[Anchor, ...], start: int, end: int) -> bool:
        return all(start <= a.start and a.end <= end for a in anchors)

    claimed = set()
    for sentence, mode in claims:
        has_test = "test" in sentence.re.groupindex and sentence["test"] is not None
        start, end = byte_span(sentence, "clause")
        issues = [
            root.id
            for root in roots
            if isinstance(root, Issue) and covers(root.anchors, (start, end))
        ]
        if issues:
            claimed.update(issues)
            continue
        effect_start, effect_end = byte_span(sentence, "effect")
        # A recognized without-consent bar has a separate consequence and
        # exception. Its exact force and attachment are checked in claim scope.
        written = (
            written_claim(Passage(start=sentence.start(), text=sentence[0]))
            if re.search(r"\bwithout\b", sentence["effect"], re.IGNORECASE)
            else None
        )
        action_span = None
        if written and written.qualification == "exception":
            action_start = len(source.text[: written.effect.start].encode())
            action_span = action_start, action_start + len(written.effect.text.encode())
        for root in roots:
            effect = root
            if action_span and isinstance(root, Qualified):
                target = nodes[root.target.to]
                if (
                    isinstance(target, Effect)
                    and covers(target.anchors, action_span)
                    and within(target.anchors, *action_span)
                ):
                    claimed.add(root.id)
                    break
            if has_test and isinstance(root, Conditional) and root.otherwise is None:
                test_span = byte_span(sentence, "test")
                guard = nodes[root.condition.to]
                negative = re.search(r"\b(?:is|are)\s+not\s+", sentence["test"], re.I)
                if negative:
                    checkable = isinstance(guard, Not) and isinstance(
                        nodes[guard.operand.to], Atom
                    )
                else:
                    checkable = isinstance(guard, Atom)
                if not (
                    checkable
                    and covers(guard.anchors, test_span)
                    and within(
                        guard.anchors + root.condition.anchors, start, effect_start
                    )
                    and within(root.anchors + root.then.anchors, start, end + 1)
                    and any(a.end > effect_start for a in root.then.anchors)
                ):
                    continue
                effect = nodes[root.then.to]
            elif has_test or not isinstance(root, Effect):
                continue
            if (
                isinstance(effect, Effect)
                and effect.mode == mode
                and covers(effect.anchors, (effect_start, effect_end))
                and within(effect.anchors, effect_start, effect_end + 1)
            ):
                claimed.add(root.id)
                break
        else:
            raise _failure(
                "EVIDENCE_CLAUSE",
                f"The independent clause at bytes [{start}, {end}) needs its own supported legal force and guard, or a withheld region.",
                source_id=source.id,
            )
    if set(result.artifact.roots) != claimed:
        raise _failure(
            "EVIDENCE_CLAUSE",
            "An extra statement or issue has no independent clause to support it.",
            source_id=source.id,
        )


_QUALIFIERS = re.compile(
    r"\b((?:if\s*,?\s+and\s+)?only\s+if|even\s+if|if|unless|subject\s+to|"
    r"provided\s+that|except|otherwise|however|conditional\s+(?:on|upon))\b",
    re.IGNORECASE,
)
_CUE_ROLES = {
    "if": ("when", "exception_when"),
    "unless": ("exception_to",),
    "subject to": ("subject_to",),
    "except": ("exception_to",),
    "otherwise": ("otherwise",),
    "provided that": ("when", "exception_to", "subject_to"),
}
SERIES_CAUSATION = re.compile(
    r"(?P<condition>where\s+a\s+person\s+does\s+(?P<series>a\s+series\s+of\s+"
    r"(?P<kind>acts|omissions)),\s*one\s+or\s+more\s+of\s+which\s+caused\s+a\s+certain\s+effect),\s*"
    r"(?P<effect>that\s+person\s+is\s+regarded\s+to\s+have\s+caused\s+that\s+effect\s+by\s+that\s+"
    r"series\s+of\s+(?P=kind)\s+even\s+(?P<cue>if)\s+it\s+is\s+not\s+known\s+which\s+of\s+"
    r"the\s+(?P=kind)\s+in\s+that\s+series\s+caused\s+that\s+effect)",
    re.IGNORECASE,
)
_EMBEDDED_CUES = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bas[^\S\r\n]+(?P<cue>if)\b[^\S\r\n]+\w+",
        r"\bor[^\S\r\n]+(?P<cue>otherwise)\b[^\S\r\n]+\w+",
        (
            r"\bon[^\S\r\n]+any[^\S\r\n]+(?P<cue>subject[^\S\r\n]+to)"
            r"[^\S\r\n]+any[^\S\r\n]+public[^\S\r\n]+(?:servant|officer)\b"
        ),
        r"\btransfer or (?P<cue>subject to) any charge\b",
        r"\bcapable of being (?P<cue>subject to) control\b",
        r"\beither\s+unconditionally\s+or\s+(?P<cue>subject\s+to)\s+the\s+prescribed\s+conditions\b",
        r"\((?P<cue>if) any\)",
        r"\(whether by \w+(?: \w+)* or (?P<cue>otherwise)\)",
        r"\bby[^\S\r\n]+any[^\S\r\n]+means[^\S\r\n]+\(electronic[^\S\r\n]+or[^\S\r\n]+(?P<cue>otherwise)\)",
        r"\(other than [A-Z][’']s penis, (?P<cue>if) (?:[A-Z] is )?a man\)",
        r"penis \((?P<cue>if) [A-Z] is a man\)",
        r"\(other than the penis, (?P<cue>if) the human corpse is that of a deceased man\)",
        r"\bwould, (?P<cue>if) done in [\w -]+, involve the commission\b",
        r"\bor\s+(?P<person>[A-Z])\s+(?P<cue>only\s+if)\s+(?P=person)\s+is\s+below\s+[1-9]\d?\s+years\s+of\s+age\b",
        r"\bbreasts\s+(?P<cue>if)\s+[A-Z]\s+is\s+female\b",
        r"\bbreasts\s+\((?P<cue>if)\s+the\s+person\s+is\s+a\s+female\)",
        r"\bobservation\s+\((?P<cue>however)\s+expressed\)",
        r"\b(?P<cue>otherwise) than by way of \w+",
        r"\b(?P<cue>otherwise)[^\S\r\n]+than[^\S\r\n]+on[^\S\r\n]+grave[^\S\r\n]+and[^\S\r\n]+sudden[^\S\r\n]+provocation\b",
        r"\bit is expressly (?P<cue>provided that) \w+",
        r"\boffered or (?P<cue>provided that) involves\b",
        r"\bwould (?P<cue>otherwise) have been (?:liable|entitled)\b",
        r"\bwould not (?P<cue>otherwise) be visible\b",
        r"\bwhich\s+would\s+(?P<cue>otherwise)\s+be\s+a\s+certain\s+offence\b",
        r"\bwhich\s+(?:he|she|they|the\s+person)\s+would\s+have\s+(?P<cue>if)\s+the\s+act\s+were\s+that\s+offence\b",
        r"\bnot\s+(?P<cue>otherwise)\s+prohibited\s+by\s+law\b",
        r"\bwill (?P<cue>otherwise) be the consequence of\b",
        r"\bapprehension\s+that\s+instant\s+death[^:;\r\n]*\bwill\s+(?P<cue>otherwise)\s+be\s+the\s+consequence(?=:)",
        r"\bbecame\s+(?P<cue>subject\s+to)\s+such\s+constraint\b",
        r"\bhas (?P<cue>otherwise) indicated to\b",
        r"\bhas (?P<cue>otherwise) consented in writing\b",
        r"\bmay (?P<cue>otherwise) have\b",
        r"\bwould (?P<cue>otherwise) be entitled\b",
        r"\band (?P<cue>otherwise) as (?:it|the court) thinks just\b",
        r"\bis (?P<cue>subject to) any other subsisting injunction\b",
        r"\bwhether(?: [\w’'-]+){1,16} or (?P<cue>otherwise)(?=[,;.)])",
        r"\ballowance (?P<cue>however) described\b",
        r"\b(?P<cue>otherwise) than exclusively in the course of\b",
        r"\b(?:by personation|specific|whether as to costs) or (?P<cue>otherwise)\b(?=[,;)])",
        r"\b(?:is|shall(?: not)? be) (?P<cue>subject to) (?:such provision|punishment|any (?:civil or criminal )?liability)\b",
        r", (?P<cue>if) taken as a whole, \w+",
        r"\bincluding, (?P<cue>if) applicable, a requirement\b",
        r"\bspecified in the regulations, (?P<cue>if) any(?=[.;,)]|$)",
        r"\bwhich(?: it)? would have been(?: committed)? (?P<cue>if) \w+(?: \w+){0,4} had \w+",
        r"\bwould have earned, (?P<cue>if) \w+(?: \w+){0,4} had not been dismissed\b",
        r"\bwould have (?P<cue>if) \w+ conformed to the (?:applicable )?contract\b",
        (
            r"\bthere is any likelihood of irreparable harm to [^\r\n—]+—"
            r"\r?\n[ ]+\(i\) (?P<cue>if) [^\r\n;]+;"
        ),
        (
            r"\bthere is any likelihood of irreparable harm to [^\r\n—]+—"
            r"\r?\n[ ]+\(i\) if [^\r\n;]+; or\r?\n[ ]+\(ii\) (?P<cue>if) \w+"
        ),
        r"\bwould be available to the \w+(?: \w+){0,4} (?P<cue>if) it were charged\b",
        r"\beven (?P<cue>if) that person does not live in that household\b",
        r"\brelating to extradition,[^\S\r\n]*(?:\r?\n[^\S\r\n]*)?or"
        r"(?:[^\S\r\n]+|[^\S\r\n]*\r?\n[^\S\r\n]*)(?P<cue>otherwise), liable\b",
        r"\bhas (?P<cue>otherwise) ceased to exist\b",
        r"\bcase may be\), (?P<cue>if) any(?=[.;,)]|$)",
        r"\bconditions\s+or\s+obligations\s+(?P<cue>subject\s+to)\s+which\s+"
        r"a\s+block\s+exemption\s+has\s+effect\b",
    )
)
_EMBEDDED_TEST_CUES = (
    re.compile(
        r"\bwarning\s+to\s+a\s+witness\s+that\s+(?:he|she|they|the\s+witness)\s+may\s+be\s+"
        r"prosecuted\s+for\s+perjury\s+(?P<cue>if)\s+(?:he|she|they|the\s+witness)\s+(?:gives|give)\s+false\s+evidence\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bwhich\s+such\s+public\s+(?:servant|officer)\s+ought\s+not\s+to,\s*or\s+would\s+not,\s*"
        r"do\s+or\s+omit\s+(?P<cue>if)\s+the\s+true\s+state\s+of\s+facts\s+respecting\s+"
        r"which\s+such\s+information\s+is\s+given\s+were\s+known\s+by\s+(?:him|her|them)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:judgment|judgement)\s+which,\s*(?P<cue>if)\s+"
        r"(?:not\s+appealed\s+against|confirmed\s+by\s+some\s+other\s+authority),\s*"
        r"would\s+be\s+definitive\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bwhich\s+(?:he|she|they|the\s+person)\s+would\s+not\s+do\s+or\s+omit\s+to\s+do\s+"
        r"(?P<cue>if)\s+(?:he|she|they|the\s+person)\s+were\s+not\s+so\s+deceived\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bby\s+cancellation\s+or\s+(?P<cue>otherwise)(?=[,;.)])",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bwill\s+be\s+the\s+consequence,\s*(?P<cue>if)\s+"
        r"such\s+right\s+of\s+private\s+defence\s+is\s+not\s+exercised\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bwould, (?P<cue>if) done in \w+(?: \w+){0,3}, \w+", re.IGNORECASE),
    re.compile(
        r"\bor (?:which )?provides for (?:certain )?consequences (?P<cue>if) \w+",
        re.IGNORECASE,
    ),
    re.compile(r"\bpenis, (?P<cue>if) (?:[A-Z] is )?a man(?=[,)])", re.IGNORECASE),
    re.compile(r"\bpenis \((?P<cue>if) [A-Z] is a man\)", re.IGNORECASE),
    re.compile(r"\bcauses [A-Z], (?P<cue>if) a man, to penetrate\b", re.IGNORECASE),
    re.compile(
        r"\bother than the penis, (?P<cue>if) the human corpse is that of a deceased man\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bwhich, (?P<cue>if) it occurs, will\b", re.IGNORECASE),
    re.compile(
        r"\((?P<cue>except)\s+any\s+requirements\s+that\s+have\s+been\s+waived\b[^()\r\n]*\)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\((?P<cue>except)\s+for\s+the\s+presence\s+of\s+a\s+caveat\)\s+"
        r"it\s+is\s+in\s+order\s+for\s+registration\b",
        re.IGNORECASE,
    ),
)
COMPARATIVE_PENALTY_EXCLUSION = re.compile(
    r"\bshall\s+be\s+punished\s+as\s+(?P<comparator>a\s+person\s+convicted\s+of\s+that\s+offence)\s+"
    r"would\s+be\s+liable\s+to\s+be\s+punished,\s*(?P<cue>except)\s+that\s+"
    r"(?P<exclusion>(?:he|she|that\s+person|the\s+person)\s+shall\s+not\s+be\s+punished\s+with\s+caning)\b",
    re.IGNORECASE,
)
CODE_PUNISHMENT_SCOPE = re.compile(
    r"shall\s+be\s+liable\s+to\s+punishment\s+under\s+(?P<code>this\s+(?:Code|Act))\s+and\s+not\s+(?P<cue>otherwise)\b",
    re.I,
)
_ORDER_PROVISION_LEAD = re.compile(
    r"A\s+block\s+exemption\s+order\s+may\s+provide", re.IGNORECASE
)
_ORDER_PROVISION_CUES = (
    re.compile(
        r"\bthat\s+(?P<cue>if)\s+there\s+is\s+a\s+failure\s+to\s+comply\s+with\s+"
        r"an\s+obligation\s+imposed\s+by\s+the\s+order,\s+the\s+Commission\s+may\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bthat\s+(?P<cue>if)\s+the\s+Commission\s+considers\s+that\s+[^,.;]+?\s+"
        r"section\s+\d+[A-Z]*\s+applies,\s+it\s+may\s+cancel\b",
        re.IGNORECASE,
    ),
)
DEFINITION_SEQUENCE_ALTERNATIVE = re.compile(
    r"\(or,\s+(?P<cue>if)\s+more[^\S\r\n]+than[^\S\r\n]+one,\s+(?:from\s+)?"
    r"the[^\S\r\n]+(?:first|last)[^\S\r\n]+of[^\S\r\n]+the[^\S\r\n]+(?:dates|events)\)",
    re.IGNORECASE,
)
_NEGATED_EXCEPTION_TEST = re.compile(
    r"\botherwise than as provided by\b", re.IGNORECASE
)
_EXCEPTION_OVERRIDE = re.compile(
    r"\b(?P<cue>however), (?:"
    r"subsection[^\S\r\n]+\(\d+[a-z]?\) does not apply|"
    r"if [^.\r\n]{1,300}—\r?\n[ ]+\([a-z]\) subsections[^\S\r\n]+"
    r"(?:\(\d+[a-z]?\),[^\S\r\n]+)*\(\d+[a-z]?\) and \(\d+[a-z]?\) do not apply"
    r")\b",
    re.IGNORECASE,
)
_EXCEPTION_OTHERWISE = (
    re.compile(
        r"\b(?P<trigger>unless)[^\S\r\n]+"
        r"(?P<context>(?:(?!unless\b|otherwise\b|if\b)[\w’'‑-]+[^\S\r\n]+){0,16}"
        r"(?P<cue>otherwise)\b(?:[^\S\r\n]+(?!unless\b|otherwise\b|if\b)\w+)?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bin any case (?P<trigger>not) "
        r"(?P<context>(?P<cue>otherwise) punishable by this Code)\b",
        re.IGNORECASE,
    ),
)
_BACKWARD_QUALIFIER = re.compile(
    rb"(?:this\s+(?:rule|requirement|section|subsection|provision)|"
    rb"provided\s+that|unless|except|otherwise|however)\b",
    re.IGNORECASE,
)
_PROTECTIVE_FINDING = re.compile(
    rb"does\s+not\s+take\s+or\s+misappropriate\s+it\s+dishonestly,\s+and\s+is\s+not\s+guilty\s+of\s+an\s+offence",
    re.IGNORECASE,
)
_CONTRASTED_FINDING = re.compile(
    rb";\s+but\s+he\s+is\s+guilty\s+of\s+the\s+offence\s+above\s+defined,\s+if\b",
    re.IGNORECASE,
)
_FINDER_IDENTIFICATION = re.compile(
    rb"It\s+is\s+not\s+necessary\s+that\s+the\s+finder\s+should\s+know\s+[^.;\r\n]+",
    re.IGNORECASE,
)
_SUFFICIENT_FINDER_BELIEF = re.compile(
    rb";\s*it\s+is\s+sufficient\s+if,\s*at\s+the\s+time\s+of\s+appropriating\s+it,",
    re.IGNORECASE,
)
_INTERVENING_SENTENCE_LIMB = re.compile(
    r";\s*or,?\s+if\s+(?:the|that)\s+offence\s+is\s+punishable\s+with\s+"
    r"death\s+or\s+imprisonment\s+for\s+life,\s*"
    r"be\s+punished\s+with\s+imprisonment\s+for\s+a\s+term\s+which\s+may\s+extend\s+to\s+"
    r"[1-9][0-9]{0,2}\s+years?,\s*and\s+also\s+be\s+liable\s+to\s+fine"
    r"(?P<closing>;)(?=\s*or,?\s+(?P<next>if\s+(?:the|that)\s+offence\s+is\s+not\s+committed)"
    r",\s*(?P<fresh>shall\s+be\s+punished\s+with)\s+)",
    re.I,
)


def _intervening_sentence_boundaries(
    source: Source, nodes: dict[str, Node]
) -> set[int]:
    matches = list(_INTERVENING_SENTENCE_LIMB.finditer(source.text))
    if not matches:
        return set()
    committed = set()
    non_committed = set()
    for node in nodes.values():
        if (
            not isinstance(node, Conditional)
            or not isinstance(effect := nodes[node.then.to], Effect)
            or effect.mode != "require"
            or not isinstance(guard := nodes[node.condition.to], All)
            or guard.anchors != node.condition.anchors
            or effect.anchors != node.then.anchors
            or any(anchor.source_id != source.id for anchor in effect.anchors)
            or not any(
                re.match(
                    r"(?:shall\s+)?be\s+punished\s+with\s+",
                    source.recover_text(anchor),
                    re.I,
                )
                for anchor in effect.anchors
            )
        ):
            continue
        for link in guard.members:
            state = nodes[link.to]
            if (
                not isinstance(state, Atom)
                or state.anchors != link.anchors
                or len(state.anchors) != 1
                or state.anchors[0].source_id != source.id
            ):
                continue
            (criterion,) = state.anchors
            if re.fullmatch(
                r"if\s+(?:the|that)\s+offence\s+is\s+committed",
                source.recover_text(criterion),
                re.I,
            ):
                committed.add(effect.anchors[-1].end)
            else:
                non_committed.add(
                    (criterion.start, criterion.end, effect.anchors[0].start)
                )
    boundaries: set[int] = set()
    for limb in matches:
        left, right, condition_start, condition_end, effect_start = (
            len(source.text[:position].encode())
            for position in (
                limb.start(),
                limb.end("closing"),
                limb.start("next"),
                limb.end("next"),
                limb.start("fresh"),
            )
        )
        if (
            left in committed
            and (condition_start, condition_end, effect_start) in non_committed
        ):
            boundaries.update((left + 1, right))
    return boundaries


def _purpose_unless_offsets(nodes: dict[str, Node], source: Source) -> set[int]:
    cues: set[int] = set()
    raw = source.original_bytes()
    for exception in nodes.values():
        if (
            not isinstance(exception, ExceptionModifier)
            or not any(
                anchor.source_id == source.id
                and re.fullmatch(
                    r"provided\s+that\s+this\s+exception\s+shall\s+not\s+extend\s+to",
                    source.recover_text(anchor),
                    re.I,
                )
                for anchor in exception.target.anchors
            )
            or not isinstance(choices := nodes[exception.condition.to], Any)
            or exception.condition.anchors != choices.anchors
            or choices.anchors
            != tuple(anchor for link in choices.members for anchor in link.anchors)
        ):
            continue
        for choice in choices.members:
            branch = nodes[choice.to]
            if (
                not isinstance(branch, All)
                or branch.anchors != choice.anchors
                or len(branch.members) != 2
                or not isinstance(action := nodes[branch.members[0].to], Any)
                or action.anchors != branch.members[0].anchors
                or action.anchors
                != tuple(anchor for arm in action.members for anchor in arm.anchors)
                or not isinstance(negation := nodes[branch.members[1].to], Not)
                or negation.anchors != branch.members[1].anchors
                or len(negation.anchors) != 1
                or not isinstance(purposes := nodes[negation.operand.to], Any)
                or negation.operand.anchors != purposes.anchors
                or len(purposes.anchors) != 2
                or purposes.anchors
                != tuple(anchor for arm in purposes.members for anchor in arm.anchors)
                or any(
                    not isinstance(leaf := nodes[item.to], Atom)
                    or leaf.anchors != item.anchors
                    for item in (*action.members, *purposes.members)
                )
            ):
                continue
            (cue,) = negation.anchors
            first, second = purposes.anchors
            preceding = action.anchors[-1]
            if not (
                all(
                    anchor.source_id == source.id
                    for anchor in (preceding, cue, first, second)
                )
                and preceding.end <= cue.start < cue.end <= first.start
                and first.end <= second.start
                and re.fullmatch(
                    r"unless\s+it\s+(?:be|is)\s+for\s+the\s+purpose\s+of",
                    source.recover_text(cue),
                    re.I,
                )
                and re.fullmatch(r",?\s+", raw[preceding.end : cue.start].decode())
                and raw[cue.end : first.start].decode().isspace()
                and re.fullmatch(
                    r",?\s+or\s+", raw[first.end : second.start].decode(), re.I
                )
            ):
                continue
            cues.add(cue.start)
    return cues


def _offence_if_offsets(nodes: dict[str, Node], raw: bytes) -> set[int]:
    cues = set()
    for rule in nodes.values():
        if not isinstance(rule, Conditional):
            continue
        guard, effect = nodes[rule.condition.to], nodes[rule.then.to]
        if (
            not isinstance(guard, All)
            or len(guard.members) != 3
            or any(
                len(member.anchors) != 1
                or not isinstance(nodes[member.to], Atom)
                or nodes[member.to].anchors != member.anchors
                for member in guard.members
            )
            or rule.condition.anchors
            != tuple(a for member in guard.members for a in member.anchors)
            or not isinstance(effect, Effect)
            or effect.mode != "state"
            or len(rule.then.anchors) != 1
            or rule.then.anchors != effect.anchors
        ):
            continue
        actor, failure, excuse = rule.condition.anchors
        (consequence,) = rule.then.anchors
        if (
            not actor.end
            <= consequence.start
            < consequence.end
            <= excuse.start
            < excuse.end
            <= failure.start
        ):
            continue
        if not (
            re.fullmatch(r"\s+", raw[actor.end : consequence.start].decode("utf-8"))
            and re.fullmatch(
                r"commits\s+an\s+offence",
                raw[consequence.start : consequence.end].decode("utf-8"),
                re.I,
            )
            and re.fullmatch(
                r"without\s+reasonable\s+excuse",
                raw[excuse.start : excuse.end].decode("utf-8"),
                re.I,
            )
            and re.fullmatch(r",\s*", raw[excuse.end : failure.start].decode("utf-8"))
            and re.match(
                r"fails\s+to\s+comply\s+with\s+",
                raw[failure.start : failure.end].decode("utf-8"),
                re.I,
            )
        ):
            continue
        gap = re.fullmatch(
            r"(\s+)if\s+the\s+person,\s*",
            raw[consequence.end : excuse.start].decode("utf-8"),
            re.I,
        )
        if gap:
            cues.add(consequence.end + len(gap[1].encode("utf-8")))
    return cues


def _listed_if_offsets(nodes: dict[str, Node], raw: bytes) -> set[int]:
    # A trailing if must introduce the complete list cited by the same conditional.
    cues = set()
    for rule in nodes.values():
        if (
            not isinstance(rule, Conditional)
            or not isinstance(group := nodes[rule.condition.to], Any)
            or not 2 <= len(group.members) <= 26
            or group.anchors != rule.condition.anchors
            or not isinstance(effect := nodes[rule.then.to], Effect)
            or len(effect.anchors) != 1
            or rule.then.anchors != effect.anchors
            or any(
                len(member.anchors) != 1
                or not isinstance(nodes[member.to], Atom)
                or nodes[member.to].anchors != member.anchors
                for member in group.members
            )
            or rule.condition.anchors
            != tuple(a for member in group.members for a in member.anchors)
        ):
            continue
        (consequence,) = effect.anchors
        first, *remaining = rule.condition.anchors
        gap = re.fullmatch(
            r"([^\S\r\n]+)if[^\S\r\n]*[—–:](?:[^\S\r\n]*\r?\n)+([ \t]*)\(a\)[^\S\r\n]+",
            raw[consequence.end : first.start].decode("utf-8"),
            re.IGNORECASE,
        )
        if not gap or raw[remaining[-1].end : remaining[-1].end + 1] != b".":
            continue
        for index, (left, right) in enumerate(pairwise(rule.condition.anchors), 1):
            connector = r"[^\S\r\n]+or" if index == len(remaining) else ""
            label = chr(ord("a") + index)
            separator = rf";{connector}(?:[^\S\r\n]*\r?\n)+{re.escape(gap[2])}\({label}\)[^\S\r\n]+"
            if not re.fullmatch(
                separator, raw[left.end : right.start].decode("utf-8"), re.IGNORECASE
            ):
                break
        else:
            cues.add(consequence.end + len(gap[1].encode("utf-8")))
    return cues


def _overlaps(anchors: list[Anchor], spans: tuple[Anchor, ...]) -> bool:
    return any(
        a.source_id == span.source_id and a.start < span.end and span.start < a.end
        for a in anchors
        for span in spans
    )


def _sanction_if_offsets(nodes: dict[str, Node], source: Source) -> set[int]:
    starts: set[int] = set()
    for node in nodes.values():
        if (
            not isinstance(node, Effect)
            or node.mode != "state"
            or len(node.anchors) != 1
        ):
            continue
        (anchor,) = node.anchors
        if anchor.source_id != source.id:
            continue
        wording = source.recover_text(anchor)
        match = ADDITIONAL_SANCTION_CHOICE.fullmatch(wording)
        if match and match["cue"]:
            starts.add(anchor.start + len(wording[: match.start("cue")].encode()))
    return starts


def _concessive_if_offsets(
    nodes: dict[str, Node], raw: bytes, source_id: str
) -> set[int]:
    offsets = set()
    for rule in nodes.values():
        if (
            not isinstance(rule, Conditional)
            or rule.otherwise is not None
            or not isinstance(premise := nodes[rule.condition.to], Atom)
            or not isinstance(consequence := nodes[rule.then.to], Effect)
            or consequence.mode != "state"
            or rule.condition.anchors != premise.anchors
            or rule.then.anchors != consequence.anchors
            or len(premise.anchors) != 1
            or len(consequence.anchors) != 1
        ):
            continue
        (condition,) = premise.anchors
        (effect,) = consequence.anchors
        if (
            condition.source_id != effect.source_id
            or effect.source_id != source_id
            or condition.end > effect.start
        ):
            continue
        wording = raw[condition.start : effect.end].decode()
        match = SERIES_CAUSATION.fullmatch(wording)
        if (
            match is not None
            and condition.start + len(wording[: match.end("condition")].encode())
            == condition.end
            and condition.start + len(wording[: match.start("effect")].encode())
            == effect.start
        ):
            offsets.add(condition.start + len(wording[: match.start("cue")].encode()))
    return offsets


def _unfinished_sibling_boundaries(source: Source, nodes: dict[str, Node]) -> list[int]:
    """Confirm that an earlier effect ends where the missing conjunct starts."""
    tail = unfinished_paragraph(source.text)
    if not tail:
        return []
    stop = len(source.text[: tail.start()].encode())
    previous = chr(ord(tail["label"]) - 1)
    raw = source.original_bytes()
    conditions: dict[str, set[Anchor]] = {}
    for rule in nodes.values():
        if isinstance(rule, Conditional):
            guard = nodes[rule.condition.to]
            tests = guard.members if isinstance(guard, All) else (rule.condition,)
            conditions[rule.then.to] = {
                atom.anchors[0]
                for test in tests
                if isinstance(atom := nodes[test.to], Atom)
                and len(atom.anchors) == 1
                and test.anchors == atom.anchors
            }
    for node in nodes.values():
        if (
            not isinstance(node, Effect)
            or node.mode not in {"permit", "require"}
            or len(node.anchors) not in {2, 3}
        ):
            continue
        lead, action = node.anchors[-2:]
        if len(node.anchors) == 3:
            relative = actor_restriction_anchor(node.anchors[0], lead, raw)
            if relative is None or relative not in conditions.get(node.id, set()):
                continue
        if (
            lead.source_id == action.source_id == source.id
            and action.end == stop
            and re.search(
                rf"(?:^|\s)\({previous}\)\s+[^;]*\Z",
                raw[lead.end : action.start].decode(),
            )
        ):
            return [len(source.text[: tail.start("marker")].encode())]
    return []


def _check_qualifiers(
    result: ValidatedArtifact,
    evidence: dict[str, list[Anchor]],
    material: list[Anchor],
) -> frozenset[str]:
    source = result.artifact.sources[0]
    groups = find_illustrations(source)
    examples: tuple[Anchor, ...] = ()
    if (
        groups
        and (prefix := prefix_before_illustrations(source, groups)) is not None
        and prefix.decode().strip()
        and all(anchor.end <= len(prefix) for anchor in material)
    ):
        # Only a verified illustration suffix outside all evidence is out of rule scope.
        source = ingest_source(source.id, prefix, source.metadata)
    elif groups and not _overlaps(
        material, spans := interleaved_illustration_spans(source, groups)
    ):
        examples = spans
    if (
        roster_groups := check_offence_roster(result.artifact, source, examples)
    ) is not None:
        return roster_groups
    checked_sentencing, sentencing_groups = check_sentencing_scope(
        result.artifact, source, examples
    )
    sentencing_sentences = frozenset(clause.sentence for clause in checked_sentencing)
    verified_alternatives = check_scope_wording(result.artifact, source, examples)
    check_earlier_limits(result.artifact, source, examples)
    _check_independent_clauses(result, source)
    check_numbered_scope(result.artifact, source, examples)
    check_record_scope(result.artifact, source, examples)
    single_groups = check_single_rule(result.artifact, source, examples)
    check_link_quotations(result.artifact.nodes, source)
    composed_timing, local_warnings = check_action_scope(
        result.artifact, source, examples
    )
    joint = check_joint_sentences(result.artifact) if not groups else {}
    clause_evidence = check_clause_scope(result.artifact, source, examples, joint)
    conduct_groups = check_conduct_ownership(result.artifact, source, examples)
    assessment_groups = check_assessment_ownership(result.artifact, source, examples)
    protected_qualifications, protected_conditions = check_protected_conditions(
        result.artifact, source, examples
    )
    verified: tuple[Anchor, ...] = ()
    if checked_sentencing:
        ranges = SourceRanges(source)
        verified = tuple(ranges.span(clause.wording) for clause in checked_sentencing)
    isolated = (
        *clause_evidence.isolated,
        *check_partial_lists(result.artifact, source, examples),
        *local_warnings,
    )
    literal_ranges = tuple(
        (len(source.text[:lo].encode()), len(source.text[:hi].encode()))
        for lo, hi in reproduced_wording(source.text)
    )
    if literal_ranges and any(
        isinstance(node, Reference)
        and any(
            anchor.source_id == source.id
            and any(lo <= anchor.start < anchor.end <= hi for lo, hi in literal_ranges)
            for anchor in node.anchors
        )
        for node in result.artifact.nodes
    ):
        raise _failure(
            "EVIDENCE_SCOPE",
            "Wording reproduced as an inscription or quoted in a report does not supply an operative citation.",
            source_id=source.id,
        )
    embedded_cues = {
        match.start("cue"): (match, kind)
        for patterns, kind in (
            (_EMBEDDED_CUES, None),
            (_EMBEDDED_TEST_CUES, "atom"),
            (
                (
                    COMPARATIVE_PENALTY_EXCLUSION,
                    CODE_PUNISHMENT_SCOPE,
                    EMBEDDED_QUESTION,
                ),
                "effect",
            ),
            (_ORDER_PROVISION_CUES, "order_provision"),
            ((DEFINITION_SEQUENCE_ALTERNATIVE,), "definition"),
            (
                (
                    re.compile(
                        r"\bthe\s+exchange\s+of\s+blows\s+even\s+(?P<cue>if)\s+"
                        r"the\s+blows\s+do\s+not\s+land\s+on\s+their\s+target\b",
                        re.I,
                    ),
                ),
                "definition",
            ),
        )
        for pattern in patterns
        for match in pattern.finditer(source.text)
    }
    exception_cues = {
        match.start("cue"): match
        for pattern in _EXCEPTION_OTHERWISE
        for match in pattern.finditer(source.text)
        if match["context"] != match["cue"]
    }
    exceptions = [
        node for node in result.artifact.nodes if isinstance(node, ExceptionModifier)
    ]
    nodes = {node.id: node for node in result.artifact.nodes}
    split_qualifications = [
        (link.anchors, modifier.reference.anchors)
        for node in nodes.values()
        if isinstance(node, Qualified)
        for link in node.modifiers
        if isinstance(modifier := nodes[link.to], SubjectTo)
    ]
    negative_exceptions = [
        (exception.target.anchors, test.operand.anchors)
        for exception in exceptions
        if isinstance(test := nodes[exception.condition.to], Not)
    ]
    clause_anchors: list[tuple[Anchor, str]] = [
        (anchor, node.kind)
        for node in result.artifact.nodes
        for anchor in (
            node.meaning
            if isinstance(node, Definition)
            else node.anchors
            if isinstance(node, (Atom, Effect))
            else ()
        )
        if anchor.source_id == source.id
    ]
    clause_anchors.extend(
        (node.anchors[1], "order_provision")
        for node in result.artifact.nodes
        if isinstance(node, Effect)
        and node.mode == "permit"
        and len(node.anchors) == 2
        and all(anchor.source_id == source.id for anchor in node.anchors)
        and node.anchors[0].end < node.anchors[1].start
        and _ORDER_PROVISION_LEAD.fullmatch(source.recover_text(node.anchors[0]))
    )
    withheld = tuple(
        anchor
        for node in result.artifact.nodes
        if node.kind == "issue"
        for anchor in node.anchors
    )
    raw = source.original_bytes()
    structured_if = (
        _offence_if_offsets(nodes, raw)
        | _listed_if_offsets(nodes, raw)
        | _sanction_if_offsets(nodes, source)
        | clause_evidence.verified_if
        | {
            len(source.text[: clause.conviction.start].encode())
            for clause in checked_sentencing
            if clause.conviction and re.match(r"if\b", clause.conviction.text, re.I)
        }
        | {
            len(source.text[: condition.start].encode())
            for clause in checked_sentencing
            if clause.supplement
            and (condition := clause.supplement.condition)
            and re.match(r"if\b", condition.text, re.I)
        }
        | {
            len(source.text[: condition.start].encode())
            for clause in checked_sentencing
            for tier in clause.tiers
            for local, _ in tier.branches
            for condition in local
            if re.match(r"if\b", condition.text, re.I)
        }
    )
    series_cues = {
        len(source.text[: match.start("cue")].encode())
        for match in SERIES_CAUSATION.finditer(source.text)
    }
    grounded_series = (
        _concessive_if_offsets(nodes, raw, source.id) if series_cues else set()
    )
    purpose_unless = _purpose_unless_offsets(nodes, source)
    boundaries = [0, *(m.end() for m in re.finditer(rb"[.!?](?=\s|$)", raw)), len(raw)]
    partial_boundaries = boundaries
    if result.artifact.status == "partial":
        partial_boundaries = sorted(
            {
                *boundaries,
                *_unfinished_sibling_boundaries(source, nodes),
                *_intervening_sentence_boundaries(source, nodes),
                *(
                    anchor.end + 1
                    for rule in nodes.values()
                    if isinstance(rule, Conditional)
                    and isinstance(effect := nodes[rule.then.to], Effect)
                    and effect.mode == "state"
                    for anchor in effect.anchors
                    if anchor.source_id == source.id
                    and _PROTECTIVE_FINDING.fullmatch(raw[anchor.start : anchor.end])
                    and _CONTRASTED_FINDING.match(raw, anchor.end)
                ),
                *(
                    anchor.end + 1
                    for node in nodes.values()
                    if isinstance(node, Effect) and node.mode == "state"
                    for anchor in node.anchors
                    if anchor.source_id == source.id
                    and _FINDER_IDENTIFICATION.fullmatch(raw[anchor.start : anchor.end])
                    and _SUFFICIENT_FINDER_BELIEF.match(raw, anchor.end)
                ),
            }
        )
    compound_when_starts = {
        node.condition.anchors[0].start
        for node in nodes.values()
        if isinstance(node, Conditional)
        and isinstance(guard := nodes[node.condition.to], All)
        and node.condition.anchors
        == tuple(a for link in guard.members for a in link.anchors)
        and all(
            left.end <= right.start for left, right in pairwise(node.condition.anchors)
        )
        and node.then.anchors[0].start
        < boundaries[bisect_right(boundaries, node.condition.anchors[0].start)]
        and raw[node.condition.anchors[-1].end : node.then.anchors[0].start]
        .decode("utf-8")
        .strip()
        == ","
    }
    compound_when_starts.update(
        right.start
        for node in nodes.values()
        if isinstance(node, Conditional)
        and isinstance(alternatives := nodes[node.condition.to], Any)
        and node.condition.anchors
        == tuple(anchor for branch in alternatives.members for anchor in branch.anchors)
        for branch in alternatives.members
        if isinstance(conjunction := nodes[branch.to], All)
        and branch.anchors
        == tuple(a for member in conjunction.members for a in member.anchors)
        for left, right in pairwise(branch.anchors)
        if left.end <= right.start
        and re.fullmatch(
            r",[^\S\r\n]*if[^\S\r\n]+",
            raw[left.end : right.start].decode("utf-8"),
            re.IGNORECASE,
        )
    )
    compound_when_starts.update(
        rule.condition.anchors[0].start
        for rule in nodes.values()
        if isinstance(rule, Conditional)
        and isinstance(scoped_guard := nodes[rule.condition.to], All)
        and len(rule.condition.anchors) >= 2
        and len(rule.then.anchors) >= 2
        and rule.condition.anchors
        == tuple(anchor for member in scoped_guard.members for anchor in member.anchors)
        and rule.condition.anchors[0].end
        <= rule.then.anchors[0].start
        <= rule.then.anchors[0].end
        <= rule.condition.anchors[1].start
        and re.fullmatch(
            r"[^\S\r\n]+then[^\S\r\n]+",
            raw[rule.condition.anchors[0].end : rule.then.anchors[0].start].decode(
                "utf-8"
            ),
            re.IGNORECASE,
        )
        and re.match(
            r"[^\S\r\n]*[—–:](?:[^\S\r\n]*\r?\n)+[ \t]*\(a\)[^\S\r\n]+",
            raw[rule.then.anchors[0].end :].decode("utf-8"),
        )
    )
    previous_char = previous_byte = 0
    for cue in _QUALIFIERS.finditer(source.text):
        word = " ".join(cue[0].lower().replace(",", "").split())
        start = previous_byte + len(
            source.text[previous_char : cue.start()].encode("utf-8")
        )
        end = start + len(cue[0].encode("utf-8"))
        previous_char, previous_byte = cue.end(), end
        if any(span.start <= start and end <= span.end for span in examples):
            continue
        if any(
            span.start <= start and end <= span.end for span in protected_conditions
        ):
            continue
        covering = [
            anchor for anchor in withheld if anchor.start <= start and end <= anchor.end
        ]
        if covering:
            if result.artifact.status == "partial" and not any(
                lo <= start < end <= hi for lo, hi in isolated
            ):
                # A physical line break alone cannot close the scope of a proviso.
                index = bisect_right(partial_boundaries, start)
                left, right = partial_boundaries[index - 1 : index + 1]
                if index > 1 and _BACKWARD_QUALIFIER.match(
                    raw[left:right].decode().lstrip().encode()
                ):
                    left = partial_boundaries[index - 2]
                sentence = raw[left:right].decode()
                leading = sentence[: len(sentence) - len(sentence.lstrip())]
                left += len(leading.encode())
                right = left + len(sentence.strip().encode())
                if not any(a.start <= left and right <= a.end for a in covering):
                    raise _failure(
                        "WITHHELD_QUALIFIER_SCOPE",
                        "Withhold the unresolved qualifier and the text it may affect.",
                        source_id=source.id,
                    )
            continue
        if word == "even if":
            # Checked with its predicate and owner in check_scope_wording.
            if end - len("if") not in series_cues - grounded_series:
                continue
        if any(
            a.start <= start and end <= a.end
            for role in _CUE_ROLES.get(word, ())
            for a in evidence.get(role, ())
        ):
            continue
        if word == "if" and compound_when_starts:
            # The leading cue can sit immediately before the first cited test.
            gap = re.match(r"[^\S\r\n]+", source.text[cue.end() :])
            if gap and end + len(gap[0].encode("utf-8")) in compound_when_starts:
                continue
        if word == "if" and start in structured_if:
            continue
        if word == "unless" and start in purpose_unless:
            continue
        if word == "subject to" and any(
            scope.source_id == cite.source_id == source.id
            and scope.start <= start < end <= cite.start < cite.end <= scope.end
            and raw[end : cite.start].decode("utf-8").isspace()
            for scopes, citations in split_qualifications
            for scope in scopes
            for cite in citations
        ):
            continue
        if word in {
            "if and only if",
            "only if",
            "conditional on",
            "conditional upon",
        } and any(
            any(
                a.source_id == source.id and a.start <= start and end <= a.end
                for a in target
            )
            and any(
                a.source_id == source.id
                and a.start >= end
                and re.fullmatch(r"[,\s]*", raw[end : a.start].decode("utf-8"))
                for a in operand
            )
            for target, operand in negative_exceptions
        ):
            continue
        if word == "otherwise" and (
            exclusion := _NEGATED_EXCEPTION_TEST.match(source.text, cue.start())
        ):
            exclusion_end = start + len(exclusion[0].encode("utf-8"))
            if any(
                anchor.source_id == source.id
                and anchor.start <= start
                and exclusion_end <= anchor.end
                for node in result.artifact.nodes
                if isinstance(node, Not)
                for anchor in node.operand.anchors
            ):
                continue
        # an embedded expression must be grounded in a leaf clause
        if match := embedded_cues.get(cue.start()):
            embedded, required_kind = match
            phrase_start = start - len(
                source.text[embedded.start() : cue.start()].encode("utf-8")
            )
            phrase_end = end + len(
                source.text[cue.end() : embedded.end()].encode("utf-8")
            )
            if any(
                a.start <= phrase_start
                and phrase_end <= a.end
                and (required_kind is None or kind == required_kind)
                for a, kind in clause_anchors
            ):
                continue
        if word == "however" and (
            override := _EXCEPTION_OVERRIDE.match(source.text, cue.start())
        ):
            phrase_end = start + len(override[0].encode("utf-8"))
            if any(
                anchor.source_id == source.id
                and anchor.start <= start
                and phrase_end <= anchor.end
                for node in exceptions
                for anchor in node.target.anchors
            ):
                continue
        if nested := exception_cues.get(cue.start()):
            trigger_start = start - len(
                source.text[nested.start("trigger") : cue.start()].encode("utf-8")
            )
            trigger_end = trigger_start + len(nested["trigger"].encode("utf-8"))
            context_start = start - len(
                source.text[nested.start("context") : cue.start()].encode("utf-8")
            )
            context_end = end + len(
                source.text[cue.end() : nested.end()].encode("utf-8")
            )
            # both spans must belong to the same explicitly modeled exception
            if any(
                any(
                    a.source_id == source.id
                    and a.start <= trigger_start <= trigger_end <= a.end
                    for a in node.target.anchors
                )
                and any(
                    a.source_id == source.id
                    and a.start <= context_start <= context_end <= a.end
                    for a in node.condition.anchors
                )
                for node in exceptions
            ):
                continue
        raise _failure(
            "UNACCOUNTED_QUALIFIER",
            f"Qualifier {word!r} at bytes [{start}, {end}) needs matching relationship evidence or a withheld region.",
            source_id=source.id,
        )
    check_interrupted_claims(result.artifact.nodes, source, verified)
    verified_qualifications = check_claim_scope(
        result.artifact, source, examples, verified_sentences=sentencing_sentences
    )
    check_assertion_boundaries(
        result.artifact, source, sentence_regions(source.text), (*verified, *examples)
    )
    check_temporal_scope(
        result.artifact,
        source,
        examples,
        composed_timing,
        verified_alternatives,
        verified_qualifications | protected_qualifications,
        verified_sentences=sentencing_sentences,
    )
    listed_groups = checked_list_groups(result.artifact, source)
    return (
        single_groups
        | clause_evidence.verified_groups
        | conduct_groups
        | assessment_groups
        | listed_groups
        | sentencing_groups
    )


def _failure(
    code: str, message: str, node_id: str | None = None, source_id: str | None = None
) -> CompilerError:
    return CompilerError(
        Diagnostic(code, message, node_id=node_id, source_id=source_id)
    )
