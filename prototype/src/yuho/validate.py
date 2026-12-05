import json
import re
from collections import deque
from dataclasses import dataclass, replace
from hashlib import sha256

from pydantic import ValidationError

from .ast import (
    ALTERNATIVE_ENRICHED_SCHEMA_VERSION,
    BRANCHED_ENRICHED_SCHEMA_VERSION,
    CANING_SENTENCE_SCHEMA_VERSION,
    CONDITIONAL_LIST_SANCTION_SCHEMA_VERSION,
    ENRICHED_SANCTION_GROUP_SCHEMA_VERSION,
    ENRICHED_SCHEMA_VERSION,
    ENRICHED_TEMPORAL_SCHEMA_VERSION,
    EXTENDED_ENRICHED_SCHEMA_VERSION,
    INLINE_SANCTION_SCHEMA_VERSION,
    INTERRUPTED_ENRICHED_SCHEMA_VERSION,
    LEGACY_ENRICHED_SCHEMA_VERSION,
    LETTERED_ENRICHED_SCHEMA_VERSION,
    SANCTION_GROUP_SCHEMA_VERSION,
    SCHEMA_VERSION,
    SCOPED_ENRICHED_SCHEMA_VERSION,
    SHARED_CANING_SCHEMA_VERSION,
    STATEMENTS,
    STATUTORY_PENALTY_SCHEMA_VERSION,
    TEMPORAL_SCHEMA_VERSION,
    TESTS,
    All,
    Any,
    Artifact,
    Atom,
    Definition,
    Effect,
    EnrichedArtifact,
    ExceptionModifier,
    Issue,
    Node,
    Qualified,
    Reference,
    SanctionGroup,
    SubjectTo,
    TemporalModifier,
    containment,
    cross_links,
)
from .diagnostics import CompilerError, Diagnostic
from .enrich import infer_penalties, infer_quantities
from .source import MAX_SOURCE_BYTES, Anchor, recover_span

MAX_ARTIFACT_BYTES = 1024 * 1024
MAX_SOURCES = 16
MAX_NODES = 256
MAX_LINKS = 1024
MAX_ANCHORS = 2048
MAX_DEPTH = 32
MAX_JSON_DEPTH = 16

_TARGET_TYPES = {
    "member": TESTS,
    "sanction": (Effect, SanctionGroup),
    "operand": TESTS,
    "when": TESTS,
    "exception_when": TESTS,
    "then": STATEMENTS,
    "otherwise": STATEMENTS,
    "qualifies": STATEMENTS,
    "exception_to": STATEMENTS,
    "refers_to": (*STATEMENTS, *TESTS),
    "modifier": (ExceptionModifier, SubjectTo, TemporalModifier),
    "temporal_event": (Atom,),
    "mentions": (Reference,),
    "subject_to": (Reference,),
}


@dataclass(frozen=True, slots=True)
class ValidatedArtifact:
    artifact: Artifact | EnrichedArtifact


class _DuplicateKey(ValueError):
    pass


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey(f"Duplicate JSON field {key!r}.")
        result[key] = value
    return result


def _reject_constant(value: str) -> object:
    raise ValueError(f"Nonstandard JSON constant {value}.")


def decode_document_json(data: bytes) -> object:
    if len(data) > MAX_ARTIFACT_BYTES:
        raise CompilerError(Diagnostic("RESOURCE_LIMIT", "Artifact exceeds 1 MiB."))
    try:
        text = data.decode("utf-8")
        fields = json.loads(
            text, object_pairs_hook=_unique_object, parse_constant=_reject_constant
        )
    except UnicodeDecodeError:
        raise CompilerError(
            Diagnostic("ARTIFACT_UTF8", "Artifact JSON must be valid UTF-8.")
        ) from None
    except _DuplicateKey as error:
        raise CompilerError(Diagnostic("DUPLICATE_FIELD", str(error))) from None
    except RecursionError:
        raise CompilerError(
            Diagnostic("RESOURCE_LIMIT", "Artifact JSON nesting is too deep.")
        ) from None
    except ValueError as error:
        raise CompilerError(Diagnostic("JSON_INVALID", str(error))) from None
    _check_json_depth(fields)
    return fields


def load_artifact(data: bytes) -> ValidatedArtifact:
    fields = decode_document_json(data)
    version = (
        fields.get("schema_version") if isinstance(fields, dict) else SCHEMA_VERSION
    )
    enriched_versions = (
        LEGACY_ENRICHED_SCHEMA_VERSION,
        ENRICHED_SCHEMA_VERSION,
        EXTENDED_ENRICHED_SCHEMA_VERSION,
        SCOPED_ENRICHED_SCHEMA_VERSION,
        ALTERNATIVE_ENRICHED_SCHEMA_VERSION,
        BRANCHED_ENRICHED_SCHEMA_VERSION,
        LETTERED_ENRICHED_SCHEMA_VERSION,
        INTERRUPTED_ENRICHED_SCHEMA_VERSION,
        INLINE_SANCTION_SCHEMA_VERSION,
        CONDITIONAL_LIST_SANCTION_SCHEMA_VERSION,
        STATUTORY_PENALTY_SCHEMA_VERSION,
        ENRICHED_SANCTION_GROUP_SCHEMA_VERSION,
        SHARED_CANING_SCHEMA_VERSION,
        CANING_SENTENCE_SCHEMA_VERSION,
        ENRICHED_TEMPORAL_SCHEMA_VERSION,
    )
    if (
        isinstance(fields, dict)
        and "schema_version" in fields
        and version
        not in (
            SCHEMA_VERSION,
            TEMPORAL_SCHEMA_VERSION,
            SANCTION_GROUP_SCHEMA_VERSION,
            *enriched_versions,
        )
    ):
        raise CompilerError(
            Diagnostic(
                "SCHEMA_VERSION",
                f"Expected {SCHEMA_VERSION}, {SANCTION_GROUP_SCHEMA_VERSION}, {TEMPORAL_SCHEMA_VERSION} or one of {', '.join(enriched_versions)}.",
                ("schema_version",),
            )
        )
    # JSON mode strictly checks scalars while accepting JSON arrays for immutable tuples.
    try:
        model = EnrichedArtifact if version in enriched_versions else Artifact
        artifact = model.model_validate_json(data)
    except ValidationError as error:
        raise CompilerError(
            *(
                Diagnostic("SCHEMA_INVALID", e["msg"], e["loc"])
                for e in error.errors(include_input=False, include_url=False)
            )
        ) from None
    return validate_artifact(artifact)


def _check_json_depth(fields: object) -> None:
    pending = [(fields, 1)]
    while pending:
        value, depth = pending.pop()
        if isinstance(value, (dict, list)):
            if depth > MAX_JSON_DEPTH:
                raise CompilerError(
                    Diagnostic(
                        "RESOURCE_LIMIT", "Artifact JSON nesting exceeds 16 levels."
                    )
                )
            children = value.values() if isinstance(value, dict) else value
            pending.extend((child, depth + 1) for child in children)


_SANCTION_DISJUNCTION = re.compile(
    r"(?:,?\s+or\s+(?:(?:with|to)\s+)?|;[^\S\r\n]+or[^\S\r\n]*\r?\n[ \t]*"
    r"\((?:[b-z]|ii|iii|iv|v|vi|vii|viii|ix|x)\)[^\S\r\n]+)",
    re.I,
)


def _sanction_group_matches_source(
    group: SanctionGroup, nodes: dict[str, Node], sources: dict[str, bytes]
) -> bool:
    if len(group.anchors) != 1 or len(group.members) < 2:
        return False
    (scope,) = group.anchors
    raw = sources[scope.source_id]
    members = []
    effects = []
    all_liabilities = True
    for link in group.members:
        node = nodes[link.to]
        if (
            len(link.anchors) != 1
            or node.anchors != link.anchors
            or isinstance(node, Effect)
            and node.mode not in ("require", "state")
        ):
            return False
        (part,) = link.anchors
        if (
            part.source_id != scope.source_id
            or not scope.start <= part.start < part.end <= scope.end
        ):
            return False
        members.append(part)
        if isinstance(node, Effect):
            effects.append((node, part))
        all_liabilities &= isinstance(node, Effect) and node.mode == "state"

    lead = raw[scope.start : members[0].start].decode()
    if lead and not (
        all_liabilities
        and re.fullmatch(
            r"shall\s+(?:(?:also|on\s+conviction)\s+be\s+liable|"
            r"be\s+liable\s+on\s+conviction)\s+to\s+",
            lead,
            re.I,
        )
    ):
        return False
    if not lead and any(
        (node.mode == "state")
        != bool(
            re.match(
                r"shall\s+also\s+be\s+liable\s+to\b",
                raw[part.start : part.end].decode(),
                re.I,
            )
        )
        for node, part in effects
    ):
        return False
    between = (
        re.compile(r",?\s+and\s+", re.I)
        if group.mode == "all_of"
        else _SANCTION_DISJUNCTION
    )
    if any(
        left.end >= right.start
        or not between.fullmatch(raw[left.end : right.start].decode())
        for left, right in zip(members, members[1:])
    ):
        return False
    tail = raw[members[-1].end : scope.end].decode()
    if group.mode != "one_or_more":
        return not tail
    return bool(
        re.fullmatch(
            r",?\s+or\s+(?:with\s+)?any\s+combination\s+of\s+such\s+punishments",
            tail,
            re.I,
        )
        or (
            len(members) == 2
            and re.fullmatch(r",?\s+or\s+(?:to\s+|with\s+)?both", tail, re.I)
        )
    )


def validate_artifact(artifact: Artifact | EnrichedArtifact) -> ValidatedArtifact:
    if (
        len(artifact.sources) > MAX_SOURCES
        or len(artifact.nodes) > MAX_NODES
        or len(artifact.roots) > MAX_NODES
    ):
        raise CompilerError(
            Diagnostic("RESOURCE_LIMIT", "Too many sources, nodes or roots.")
        )

    diagnostics: list[Diagnostic] = []
    sources: dict[str, bytes] = {}
    source_ids: set[str] = set()
    for index, source in enumerate(artifact.sources):
        path = ("sources", index)
        if source.id in source_ids:
            diagnostics.append(
                Diagnostic(
                    "DUPLICATE_ID", "Duplicate source ID.", path, source_id=source.id
                )
            )
            continue
        source_ids.add(source.id)
        try:
            data = source.original_bytes()
        except CompilerError as error:
            diagnostics.extend(replace(d, path=path) for d in error.diagnostics)
            continue
        sources[source.id] = data
        if sha256(data).hexdigest() != source.sha256:
            diagnostics.append(
                Diagnostic(
                    "SOURCE_DIGEST",
                    "SHA-256 does not match retained text.",
                    path,
                    source_id=source.id,
                )
            )
    if sum(map(len, sources.values())) > MAX_SOURCE_BYTES:
        raise CompilerError(
            Diagnostic(
                "RESOURCE_LIMIT", "Retained source text exceeds 128 KiB in total."
            )
        )

    nodes: dict[str, Node] = {}
    for index, node in enumerate(artifact.nodes):
        if node.id in nodes:
            diagnostics.append(
                Diagnostic(
                    "DUPLICATE_ID", "Duplicate node ID.", ("nodes", index), node.id
                )
            )
        else:
            nodes[node.id] = node

    children: dict[str, list[str]] = {node_id: [] for node_id in nodes}
    incoming: dict[str, int] = dict.fromkeys(nodes, 0)
    anchored: dict[str, list[Anchor]] = {node_id: [] for node_id in nodes}
    link_count = anchor_count = 0

    def issue(
        code: str, message: str, node_id: str | None = None, *fields: str
    ) -> None:
        path = ("nodes", node_id, *fields) if node_id is not None else tuple(fields)
        diagnostics.append(Diagnostic(code, message, path, node_id))

    def check_anchors(node_id: str, anchors: tuple[Anchor, ...], field: str) -> None:
        nonlocal anchor_count
        anchor_count += len(anchors)
        if anchor_count > MAX_ANCHORS:
            raise CompilerError(
                Diagnostic("RESOURCE_LIMIT", "Too many source anchors.")
            )
        if not anchors:
            issue(
                "UNANCHORED",
                "A material node or relationship requires source evidence.",
                node_id,
                field,
            )
        for index, anchor in enumerate(anchors):
            path = ("nodes", node_id, field, index)
            if anchor.source_id not in source_ids:
                diagnostics.append(
                    Diagnostic(
                        "SOURCE_ID",
                        "Unknown source ID.",
                        path,
                        node_id,
                        anchor.source_id,
                    )
                )
            elif anchor.source_id in sources:
                try:
                    excerpt = recover_span(
                        anchor.source_id, sources[anchor.source_id], anchor
                    )
                except CompilerError as error:
                    diagnostics.extend(
                        replace(d, path=path, node_id=node_id)
                        for d in error.diagnostics
                    )
                else:
                    if not excerpt.decode("utf-8").strip():
                        diagnostics.append(
                            Diagnostic(
                                "SPAN_EMPTY",
                                "Material evidence must contain non-whitespace text.",
                                path,
                                node_id,
                                anchor.source_id,
                            )
                        )
                    else:
                        anchored[node_id].append(anchor)

    for node in nodes.values():
        check_anchors(node.id, node.anchors, "anchors")
        if isinstance(node, Definition):
            check_anchors(node.id, node.term, "term")
            check_anchors(node.id, node.meaning, "meaning")
        if isinstance(node, (All, Any)) and len(node.members) < 2:
            issue(
                "OPERATOR_ARITY",
                f"{node.kind.upper()} needs at least two members.",
                node.id,
                "members",
            )
        if isinstance(node, Reference) and (
            (node.resolution == "local") != (node.target is not None)
        ):
            issue(
                "REFERENCE_RESOLUTION",
                "Only a local reference has a target, and it must have one.",
                node.id,
            )
        if isinstance(node, Qualified):
            if not node.modifiers:
                issue(
                    "MODIFIER_REQUIRED",
                    "A qualified statement needs at least one modifier.",
                    node.id,
                )
            for modifier_link in node.modifiers:
                modifier = nodes.get(modifier_link.to)
                if isinstance(modifier, TemporalModifier) and not isinstance(
                    nodes.get(node.target.to), Effect
                ):
                    issue(
                        "TEMPORAL_TARGET",
                        "A temporal qualification must target an effect.",
                        node.id,
                    )
                if (
                    isinstance(modifier, ExceptionModifier)
                    and modifier.target.to != node.target.to
                ):
                    issue(
                        "EXCEPTION_TARGET",
                        "An exception must target its owning qualification's statement.",
                        modifier.id,
                    )

        for owns, links in ((True, containment(node)), (False, cross_links(node))):
            link_count += len(links)
            if link_count > MAX_LINKS:
                raise CompilerError(
                    Diagnostic("RESOURCE_LIMIT", "Too many node relationships.")
                )
            for role, link in links:
                check_anchors(node.id, link.anchors, role)
                target = nodes.get(link.to)
                if target is None:
                    issue(
                        "NODE_REFERENCE",
                        f"{role} names unknown node {link.to!r}.",
                        node.id,
                        role,
                    )
                    continue
                if not isinstance(target, _TARGET_TYPES[role]):
                    code = "EXCEPTION_TARGET" if role == "exception_to" else "LINK_KIND"
                    issue(
                        code,
                        f"{role} cannot target a {target.kind} node.",
                        node.id,
                        role,
                    )
                if owns:
                    children[node.id].append(target.id)
                    incoming[target.id] += 1

    root_ids = set(artifact.roots)
    if len(root_ids) != len(artifact.roots):
        issue("DUPLICATE_ID", "Duplicate root ID.", None, "roots")
    for root_id in artifact.roots:
        root = nodes.get(root_id)
        if root is None:
            issue("NODE_REFERENCE", f"Unknown root node {root_id!r}.", None, "roots")
        elif not isinstance(root, (*STATEMENTS, Issue)):
            issue(
                "ROOT_KIND",
                "A root must be a statement or an interpretation issue.",
                root_id,
            )
    for node_id, parents in incoming.items():
        expected = 0 if node_id in root_ids else 1
        if parents != expected:
            issue(
                "OWNERSHIP",
                f"Expected {expected} containing parent(s), found {parents}.",
                node_id,
            )

    # Topological traversal checks containment even in components disconnected from the roots.
    ready = deque(node_id for node_id, count in incoming.items() if count == 0)
    depth = dict.fromkeys(nodes, 1)
    visited = 0
    while ready:
        current = ready.popleft()
        visited += 1
        for child in children[current]:
            depth[child] = max(depth[child], depth[current] + 1)
            incoming[child] -= 1
            if incoming[child] == 0:
                ready.append(child)
    if visited != len(nodes):
        issue("CONTAINMENT_CYCLE", "Containment must be acyclic.", None, "nodes")
    if max(depth.values(), default=0) > MAX_DEPTH:
        issue(
            "RESOURCE_LIMIT", f"Containment exceeds {MAX_DEPTH} levels.", None, "nodes"
        )

    root_issues = [
        entry for key in artifact.roots if isinstance(entry := nodes.get(key), Issue)
    ]
    has_statements = any(
        isinstance(nodes.get(key), STATEMENTS) for key in artifact.roots
    )
    has_ambiguity = any(node.status == "ambiguous" for node in root_issues)
    expected_status = (
        ("partial" if root_issues else "interpreted")
        if has_statements
        else ("ambiguous" if has_ambiguity else "unsupported")
    )
    if not artifact.roots or artifact.status != expected_status:
        issue(
            "INTERPRETATION_STATE",
            "Interpretation status must agree with its statement and issue roots.",
            None,
            "status",
        )
    if artifact.status == "partial":
        withheld = [anchor for node in root_issues for anchor in anchored[node.id]]
        for node_id, evidence in anchored.items():
            if not isinstance(nodes[node_id], Issue) and any(
                a.source_id == b.source_id and a.start < b.end and b.start < a.end
                for a in evidence
                for b in withheld
            ):
                issue(
                    "UNRESOLVED_OVERLAP",
                    "Retained evidence overlaps a withheld region. Withhold the affected statement as a whole.",
                    node_id,
                )

    if diagnostics:
        raise CompilerError(*diagnostics)
    for node in nodes.values():
        if isinstance(node, TemporalModifier) and artifact.schema_version not in (
            TEMPORAL_SCHEMA_VERSION,
            ENRICHED_TEMPORAL_SCHEMA_VERSION,
        ):
            issue(
                "SCHEMA_VERSION",
                "This artifact version does not support temporal modifiers.",
                node.id,
            )
        if isinstance(node, SanctionGroup):
            if artifact.schema_version not in (
                SANCTION_GROUP_SCHEMA_VERSION,
                ENRICHED_SANCTION_GROUP_SCHEMA_VERSION,
                SHARED_CANING_SCHEMA_VERSION,
                CANING_SENTENCE_SCHEMA_VERSION,
                TEMPORAL_SCHEMA_VERSION,
                ENRICHED_TEMPORAL_SCHEMA_VERSION,
            ):
                issue(
                    "SCHEMA_VERSION",
                    "This artifact version does not support sanction groups.",
                    node.id,
                )
            elif not _sanction_group_matches_source(node, nodes, sources):
                issue(
                    "SANCTION_GROUP_EVIDENCE",
                    "The group and its members must cite the exact stated combination or alternatives.",
                    node.id,
                )
    if diagnostics:
        raise CompilerError(*diagnostics)
    if isinstance(artifact, EnrichedArtifact):
        legacy = artifact.schema_version == LEGACY_ENRICHED_SCHEMA_VERSION
        caning_sentence = artifact.schema_version in (
            CANING_SENTENCE_SCHEMA_VERSION,
            ENRICHED_TEMPORAL_SCHEMA_VERSION,
        )
        shared_caning = (
            caning_sentence or artifact.schema_version == SHARED_CANING_SCHEMA_VERSION
        )
        grouped = (
            shared_caning
            or artifact.schema_version == ENRICHED_SANCTION_GROUP_SCHEMA_VERSION
        )
        statutory = (
            grouped or artifact.schema_version == STATUTORY_PENALTY_SCHEMA_VERSION
        )
        conditional_list = (
            statutory
            or artifact.schema_version == CONDITIONAL_LIST_SANCTION_SCHEMA_VERSION
        )
        inline = (
            conditional_list
            or artifact.schema_version == INLINE_SANCTION_SCHEMA_VERSION
        )
        interrupted = (
            inline or artifact.schema_version == INTERRUPTED_ENRICHED_SCHEMA_VERSION
        )
        later_labels = (
            interrupted or artifact.schema_version == LETTERED_ENRICHED_SCHEMA_VERSION
        )
        branched = (
            later_labels or artifact.schema_version == BRANCHED_ENRICHED_SCHEMA_VERSION
        )
        alternatives = (
            branched or artifact.schema_version == ALTERNATIVE_ENRICHED_SCHEMA_VERSION
        )
        scoped = (
            alternatives or artifact.schema_version == SCOPED_ENRICHED_SCHEMA_VERSION
        )
        extended = scoped or artifact.schema_version == EXTENDED_ENRICHED_SCHEMA_VERSION
        if artifact.quantities != infer_quantities(
            artifact.nodes, sources, legacy=legacy, extended=extended
        ):
            raise CompilerError(
                Diagnostic(
                    "QUANTITY_EVIDENCE",
                    "Quantity annotations must match the exact recognized source spans.",
                    ("quantities",),
                )
            )
        if artifact.penalties != infer_penalties(
            artifact.nodes,
            sources,
            artifact.quantities,
            extended=extended,
            scoped=scoped,
            alternatives=alternatives,
            branched=branched,
            later_labels=later_labels,
            interrupted=interrupted,
            inline=inline,
            conditional_list=conditional_list,
            statutory=statutory,
            grouped=grouped,
            shared_caning=shared_caning,
            caning_sentence=caning_sentence,
        ):
            raise CompilerError(
                Diagnostic(
                    "PENALTY_EVIDENCE",
                    "Penalty annotations must match the exact recognized source spans.",
                    ("penalties",),
                )
            )
    return ValidatedArtifact(artifact)
