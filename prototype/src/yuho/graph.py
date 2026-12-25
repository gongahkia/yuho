import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cache
from itertools import count, pairwise

from .actor_roster import offence_roster_paths, roster_opening
from .alternative_triggers import UnresolvedTrailingChoice
from .ast import (
    All,
    Atom,
    Conditional,
    Definition,
    Effect,
    ExceptionModifier,
    Interpretation,
    Issue,
    Link,
    Node,
    Qualified,
    Reference,
    SanctionGroup,
    SubjectTo,
    TemporalModifier,
    containment,
    cross_links,
)
from .citations import citation_context_label
from .clause_scope import source_clauses
from .coordinated import actor_restriction_anchor, restricted_power
from .layout import (
    SENTENCING_CAP_EFFECT,
    dispersal_context,
    schedule_entries,
    sentencing_context_starts,
)
from .numbered_scope import numbered_parts, subsection_restrictions
from .operative_scope import OPERATIVE_CUE, LimitedPower, SplitDuties
from .ownership import SourceRanges, contains
from .partial_duties import PARTIAL_DUTY_CUE, PartialDuties
from .provision_parts import Dependency, Description, Detail, Provision
from .provision_scope import bind_provisions
from .rule_passage import Passage
from .sentencing_scope import penalty_interaction_notes, sanction_liability_lead
from .single_rule import selection_rule
from .source import Anchor, Source
from .validate import ValidatedArtifact

_EDGE_LABELS = {
    "when": "when",
    "then": "then",
    "otherwise": "otherwise (stated)",
    "member": "member",
    "sanction": "sanction",
    "operand": "negates",
    "qualifies": "qualified statement",
    "temporal_event": "timed by",
    "modifier": "modified by",
    "exception_when": "exception condition",
    "exception_to": "exception to",
    "subject_to": "subject to",
    "mentions": "mentions",
    "refers_to": "refers to",
}
_LABEL_LIMIT = 160
_CASE_LABEL_LIMIT = 320
_WORDING_CARDS_PER_NODE = 8
_WORDING_CARDS_TOTAL = 48
_LIST_OPENING = re.compile(r"[—–:]\s*\n[^\S\r\n]*\((a|1)\)[^\S\r\n]+\Z")
_LIST_NEXT = re.compile(r";[^\S\r\n]*\r?\n[^\S\r\n]*\((b|2)\)[^\S\r\n]+")
_PUNISHMENT = re.compile(r"shall\s+be\s+punished\s+with\b", re.I)
_OR_IF = re.compile(r"\s*or(?:\s*,)?\s+(?P<condition>if)\b", re.I)
_QUOTED_DEFINITION = re.compile(
    r'[“"](?P<term>[^”"\r\n]+)[”"]\s+(?:means|includes|does\s+not\s+include)\b',
    re.I,
)
_LEADING_ROUTE_QUALIFIER = re.compile(r"(?:intentionally|knowingly)\b", re.I)
_TRAILING_ROUTE_QUALIFIER = re.compile(r"\bas[^\S\r\n]+[a-z][a-z-]*\Z", re.I)
_CASE_SUBJECT = re.compile(
    r"(?P<opening>if\s+(?P<subject>the\s+[a-z-]+)"
    r"(?:\s+to\s+be\s+[a-z-]+)?"
    r"(?:,?\s+or\s+(?:(?P=subject)\s+)?(?:attempted\s+to\s+be\s+)?[a-z-]+)*)"
    r",?\s+(?P<detail>(?:is|are|has|have)\s+.+)",
    re.I | re.S,
)
_CASE_PUNISHABLE = re.compile(
    r"(?P<opening>(?:is|are|has|have)\s+.+?\boffence\s+punishable\s+with)"
    r"\s+(?P<detail>.+)",
    re.I | re.S,
)
_CITATION_NUMBER = r"[1-9]\d{0,3}[A-Z]*(?:\([0-9A-Z]+\))*"
_SECTION_REFERENCE = re.compile(
    rf"sections?\s+{_CITATION_NUMBER}"
    rf"(?:\s+to\s+{_CITATION_NUMBER}|"
    rf"(?:\s*,\s*{_CITATION_NUMBER})*(?:\s*,?\s+(?:or|and)\s+{_CITATION_NUMBER})?)",
    re.I,
)
_CHAPTER_REFERENCE = re.compile(r"(?:this chapter|chapter\s+[1-9]\d{0,3}[A-Z]*)", re.I)
_CITATION_PREFIX = re.compile(
    rf"\bsections?\s+(?:{_CITATION_NUMBER}(?:\s*,\s*|\s+(?:or|and)\s+))*\Z",
    re.I,
)
_OFFENCE_PUNISHMENT = re.compile(
    r"\b(?:charged\s+with|liable\s+to\s+be\s+apprehended\s+for)\s+"
    r"(?:or\s+liable\s+to\s+be\s+apprehended\s+for\s+)?"
    r"an\s+offence\s+punishable\s+with\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class GraphNode:
    id: str
    ast_id: str
    kind: str
    label: str
    anchors: tuple[Anchor, ...]
    wrap: bool = False


@dataclass(frozen=True, slots=True)
class GraphEdge:
    id: str
    source: str
    target: str
    ast_id: str
    kind: str
    label: str
    anchors: tuple[Anchor, ...]


@dataclass(frozen=True, slots=True)
class DiagramGraph:
    status: Interpretation
    roots: tuple[str, ...]
    nodes: tuple[GraphNode, ...]
    edges: tuple[GraphEdge, ...]
    sources: tuple[Source, ...]


@dataclass(frozen=True, slots=True)
class _PermitOption:
    owner: Effect
    parent: Effect
    reference: Reference
    mention_id: str
    citation: tuple[Anchor, ...]


type _TestKey = tuple[
    str,
    tuple[Anchor, ...],
    str | None,
    tuple[object, ...],
    tuple[tuple[str, tuple[Anchor, ...], _TestKey], ...],
]
type _GuardKey = tuple[tuple[Anchor, ...], _TestKey]
type _TierKey = tuple[tuple[_GuardKey, ...], tuple[Anchor, ...]]


@dataclass(frozen=True, slots=True)
class _Case:
    rule: Conditional
    tests: tuple[Link, ...]
    keys: tuple[_GuardKey, ...]


@dataclass(frozen=True, slots=True)
class _SharedConditions:
    node: GraphNode
    rules: tuple[Conditional, ...]


@dataclass(frozen=True, slots=True)
class _CaseWording:
    edge: GraphEdge
    atom: GraphNode
    text: str
    offset: int


def project(validated: ValidatedArtifact) -> DiagramGraph:
    artifact = validated.artifact
    sources = {source.id: source.original_bytes() for source in artifact.sources}
    by_id = {node.id: node for node in artifact.nodes}
    nodes: list[GraphNode] = []
    edges: list[GraphEdge] = []
    pending = list(reversed(artifact.roots))
    while pending:
        node = by_id[pending.pop()]
        node_id = f"n_{node.id}"
        anchors = node.anchors
        if isinstance(node, Definition):
            anchors = (*anchors, *node.term, *node.meaning)
        nodes.append(
            GraphNode(node_id, node.id, node.kind, _label(node, sources), anchors)
        )
        owned = containment(node)
        for index, (role, link) in enumerate((*owned, *cross_links(node)), start=1):
            label = _EDGE_LABELS[role]
            if role == "mentions" and len(link.anchors) == 1:
                (span,) = link.anchors
                wording = sources[span.source_id][span.start : span.end].decode()
                label = citation_context_label(wording) or label
            edges.append(
                GraphEdge(
                    f"e_{node.id}_{index}",
                    node_id,
                    f"n_{link.to}",
                    node.id,
                    role,
                    label,
                    link.anchors,
                )
            )
        pending.extend(link.to for _, link in reversed(owned))
    return DiagramGraph(
        artifact.status,
        tuple(f"n_{key}" for key in artifact.roots),
        tuple(nodes),
        tuple(edges),
        artifact.sources,
    )


def _permit_options(
    root_ids: tuple[str, ...], by_id: dict[str, Node]
) -> list[_PermitOption]:
    roots = set(root_ids)
    options = []
    for owner_id in root_ids:
        owner = by_id[owner_id]
        if not isinstance(owner, Effect) or owner.mode != "permit":
            continue
        local = [
            link
            for link in owner.references
            if isinstance(ref := by_id[link.to], Reference) and ref.target is not None
        ]
        if len(local) != 1:
            continue
        # A sole local reference lets this option sit below its power without a return path.
        mention = local[0]
        ref = by_id[mention.to]
        assert isinstance(ref, Reference) and ref.target is not None
        parent = by_id[ref.target.to]
        if (
            parent.id not in roots
            or not isinstance(parent, Effect)
            or parent.mode != "permit"
        ):
            continue
        options.append(
            _PermitOption(
                owner,
                parent,
                ref,
                f"e_{owner.id}_{owner.references.index(mention) + 1}",
                tuple(
                    dict.fromkeys((*ref.anchors, *mention.anchors, *ref.target.anchors))
                ),
            )
        )
    return options


def _conjoined_alternative_at(
    graph: DiagramGraph, raw: bytes, cue: Anchor
) -> str | None:
    if raw[cue.start : cue.end].lower() != b"and":
        return None
    kinds = {node.id: node.kind for node in graph.nodes}
    alternatives = {
        edge.target
        for edge in graph.edges
        if edge.kind == "member"
        and kinds[edge.source] == "any"
        and kinds[edge.target] == "all"
    }
    members: dict[str, list[GraphEdge]] = defaultdict(list)
    for edge in graph.edges:
        if edge.kind == "member" and edge.source in alternatives:
            members[edge.source].append(edge)

    owners = {
        owner
        for owner, edges in members.items()
        for left, right in pairwise(edges)
        if any(
            anchor.source_id == cue.source_id
            and anchor.end <= cue.start
            and not raw[anchor.end : cue.start].replace(b",", b"").decode().strip()
            for anchor in left.anchors
        )
        and any(
            anchor.source_id == cue.source_id
            and cue.end <= anchor.start
            and not raw[cue.end : anchor.start].decode().strip()
            for anchor in right.anchors
        )
    }
    return next(iter(owners)) if len(owners) == 1 else None


def _scope_notes(
    graph: DiagramGraph,
    roots: tuple[Node, ...],
    sources: dict[str, bytes],
    shared: tuple[_SharedConditions, ...],
    case_ids: dict[str, str],
    by_id: dict[str, Node],
    interactions: dict[str, tuple[str, ...]],
) -> tuple[GraphEdge, ...]:
    def separated_only_by_commas(data: bytes, start: int, end: int) -> bool:
        return start <= end and not data[start:end].decode().replace(",", "").strip()

    issues = sorted(
        (
            root
            for root in roots
            if isinstance(root, Issue)
            and root.status == "ambiguous"
            and len(root.anchors) == 1
        ),
        key=lambda issue: (issue.anchors[0].source_id, issue.anchors[0].start),
    )
    runs: list[list[Issue]] = []
    for issue in issues:
        (span,) = issue.anchors
        if runs:
            (prior,) = runs[-1][-1].anchors
            if prior.source_id == span.source_id and separated_only_by_commas(
                sources[span.source_id], prior.end, span.start
            ):
                runs[-1].append(issue)
                continue
        runs.append([issue])

    rules = [root for root in roots if isinstance(root, Conditional)]
    notes: list[GraphEdge] = []
    for run in runs:
        first, last = run[0].anchors[0], run[-1].anchors[0]
        data = sources[first.source_id]
        if len(run) == 1 and (
            penalties := interactions.get(run[0].id)
            or _related_penalties(first, data, shared, by_id)
            or _adjacent_penalties(first, data, rules, by_id)
        ):
            (issue,) = run
            notes.extend(
                GraphEdge(
                    f"e_{issue.id}_note_{index}",
                    f"n_{penalty}",
                    f"n_{issue.id}",
                    issue.id,
                    "scope_note",
                    "relationship unresolved",
                    issue.anchors,
                )
                for index, penalty in enumerate(penalties, 1)
            )
            continue
        owners = set()
        for rule in rules:
            spans = [span for span in rule.anchors if span.source_id == first.source_id]
            if any(
                separated_only_by_commas(data, span.end, first.start) for span in spans
            ) and any(
                separated_only_by_commas(data, last.end, span.start) for span in spans
            ):
                owners.add(case_ids.get(rule.id, f"n_{rule.id}"))
        # An expressly coordinated alternative can follow shared tests before
        # a list of cases, even when the individual cases are farther away.
        if all(
            re.match(r"or\s", data[span.start : span.end].decode(), re.I)
            for (span,) in (issue.anchors for issue in run)
        ):
            shared_owners = {
                group.node.id
                for group in shared
                if any(
                    span.source_id == first.source_id
                    and separated_only_by_commas(data, span.end, first.start)
                    for span in group.node.anchors
                )
                and all(
                    any(
                        span.source_id == first.source_id and span.start >= last.end
                        for span in rule.anchors
                    )
                    for rule in group.rules
                )
            }
            if len(shared_owners) == 1:
                owners = shared_owners
        if len(owners) == 1 and len(run) == 1:
            if branch := _conjoined_alternative_at(graph, data, first):
                owners = {branch}
        opening_item = False
        if not owners and len(run) == 1:
            if owner := _opening_item_parent(data, first, shared):
                opening_item = True
                owners.add(owner)
            elif owner := _intervening_case_parent(data, first, shared, by_id):
                owners.add(owner)
        if len(owners) == 1:
            (owner,) = owners
            notes.extend(
                GraphEdge(
                    f"e_{issue.id}_note",
                    owner,
                    f"n_{issue.id}",
                    issue.id,
                    "scope_note",
                    "relationship unresolved" if opening_item else "scope unresolved",
                    issue.anchors,
                )
                for issue in run
            )
    return tuple(notes)


def _related_penalties(
    issue: Anchor,
    data: bytes,
    shared: tuple[_SharedConditions, ...],
    by_id: dict[str, Node],
) -> tuple[str, str] | None:
    cue = data[issue.start : issue.end].decode()
    inline = bool(re.fullmatch(r";\s*and", cue, re.I))
    if not inline and not (
        re.fullmatch(r"\([1-9]\d*[A-Z]?\)", cue)
        and not data[: issue.start].rsplit(b"\n", 1)[-1].strip()
    ):
        return None

    pairs: set[tuple[str, str]] = set()
    for group in shared:
        for branch in group.rules:
            if not isinstance(by_id[branch.then.to], SanctionGroup):
                continue
            if not any(
                a.source_id == issue.source_id
                and issue.end <= a.start
                and not data[issue.end : a.start].decode().strip()
                and re.match(r"(?:if|when)\b", data[a.start : a.end].decode(), re.I)
                for a in branch.condition.anchors
            ):
                continue
            if inline:
                # A connector between two penalties under the same shared tests.
                pairs.update(
                    (base.then.to, branch.then.to)
                    for base in group.rules
                    if base.id != branch.id
                    and isinstance(by_id[base.then.to], SanctionGroup)
                    and any(
                        a.source_id == issue.source_id and a.end == issue.start
                        for a in base.then.anchors
                    )
                )
            else:
                # A new subsection with a guard that expressly cites the earlier rule.
                older = _cited_penalty(branch, by_id)
                if (
                    older
                    and all(
                        a.source_id == issue.source_id and a.end <= issue.start
                        for a in older.anchors
                    )
                    and _PUNISHMENT.match(
                        data[older.anchors[0].start : older.anchors[0].end].decode()
                    )
                ):
                    pairs.add((older.to, branch.then.to))
    return next(iter(pairs)) if len(pairs) == 1 else None


def _adjacent_penalties(
    issue: Anchor, data: bytes, rules: list[Conditional], by_id: dict[str, Node]
) -> tuple[str, str] | None:
    cue = data[issue.start : issue.end].decode().casefold()
    if cue == "explanation.":
        before, after = r"\.\s*", r"[—–]\s*"
    elif re.fullmatch(r"and\s+whoever", cue):
        before, after = r";\s*", r",\s*"
    elif re.fullmatch(r"\([1-9]\d*[a-z]?\)", cue):
        before, after = r"\.\s*", r"\s*"
    else:
        return None

    def matches(anchors: tuple[Anchor, ...], *, preceding: bool) -> bool:
        for anchor in anchors:
            if anchor.source_id != issue.source_id:
                continue
            if preceding and anchor.end <= issue.start:
                if re.fullmatch(before, data[anchor.end : issue.start].decode()):
                    return True
            elif not preceding and issue.end <= anchor.start:
                if re.fullmatch(after, data[issue.end : anchor.start].decode()):
                    return True
        return False

    bases = [rule for rule in rules if matches(rule.then.anchors, preceding=True)]
    extensions = [
        rule for rule in rules if matches(rule.condition.anchors, preceding=False)
    ]
    if len(bases) != 1 or len(extensions) != 1 or bases == extensions:
        return None
    (base,), (extension,) = bases, extensions
    base_effect, extension_effect = by_id[base.then.to], by_id[extension.then.to]
    if not _is_punishment(base_effect, data, issue.source_id):
        return None
    if cue == "explanation.":
        first, second = by_id[base.condition.to], by_id[extension.condition.to]
        if (
            isinstance(first, All)
            and isinstance(second, All)
            and len(second.members) > len(first.members)
            and tuple(link.anchors for link in first.members)
            == tuple(link.anchors for link in second.members[: len(first.members)])
            and isinstance(extension_effect, Effect)
            and extension_effect.mode == "state"
            and extension_effect.anchors[0].source_id == issue.source_id
            and re.match(
                r"the\s+offender\s+will\s+be\s+punishable\s+under\b",
                data[
                    extension_effect.anchors[0].start : extension_effect.anchors[0].end
                ].decode(),
                re.I,
            )
        ):
            return base.then.to, extension.then.to
        return None
    if not _is_punishment(extension_effect, data, issue.source_id):
        return None
    base_tests = _condition_nodes(base, by_id)
    for key in _condition_nodes(extension, by_id):
        node = by_id[key]
        if (
            isinstance(node, Reference)
            and node.target
            and (node.target.to == base.id or node.target.to in base_tests)
        ):
            return base.then.to, extension.then.to
    return None


def _is_punishment(node: Node, data: bytes, source_id: str) -> bool:
    anchor = node.anchors[0]
    return anchor.source_id == source_id and (
        isinstance(node, SanctionGroup)
        or isinstance(node, Effect)
        and node.mode == "require"
        and _PUNISHMENT.match(data[anchor.start : anchor.end].decode()) is not None
    )


def _condition_nodes(rule: Conditional, by_id: dict[str, Node]) -> set[str]:
    keys: set[str] = set()
    pending = [rule.condition.to]
    while pending:
        key = pending.pop()
        keys.add(key)
        pending.extend(link.to for _, link in containment(by_id[key]))
    return keys


def _show_unresolved_alternatives(
    graph: DiagramGraph, roots: tuple[Node, ...], sources: dict[str, bytes]
) -> DiagramGraph:
    nodes = {node.id: node for node in graph.nodes}
    existing_notes = {
        edge.ast_id: edge
        for edge in graph.edges
        if edge.kind == "scope_note" and edge.label == "scope unresolved"
    }
    members = [
        (edge.source, atom.anchors[0])
        for edge in graph.edges
        if edge.kind == "member"
        and nodes[edge.source].kind in {"all", "any"}
        and (atom := nodes[edge.target]).kind == "atom"
        and len(atom.anchors) == 1
    ]
    guard_parents = {
        edge.target: edge.source
        for edge in graph.edges
        if edge.kind in {"when", "member", "shared_test"}
    }

    def belongs_to(parent: str, owner: str) -> bool:
        while parent != owner and parent in guard_parents:
            parent = guard_parents[parent]
        return parent == owner

    added: list[GraphEdge] = []
    replaced_notes: dict[str, GraphEdge] = {}
    suffixes = count(len(nodes))
    for issue in roots:
        if (
            not isinstance(issue, Issue)
            or issue.status != "ambiguous"
            or len(issue.anchors) != 1
        ):
            continue
        (branch,) = issue.anchors
        data = sources[branch.source_id]
        wording = data[branch.start : branch.end].decode()
        note = existing_notes.get(issue.id)
        candidates = set()
        for parent, neighbour in members:
            if neighbour.source_id != branch.source_id or (
                note and not belongs_to(parent, note.source)
            ):
                continue
            clause = data[neighbour.start : neighbour.end].decode()
            cue = None
            if (
                note is not None
                and re.match(r"or\s", wording, re.I)
                and neighbour.end <= branch.start
                and re.fullmatch(r"[,\s]*", data[neighbour.end : branch.start].decode())
            ):
                cue = _LEADING_ROUTE_QUALIFIER.match(clause)
            elif (
                nodes[parent].kind == "any"
                and branch.end <= neighbour.start
                and re.fullmatch(
                    r",\s*or\s+", data[branch.end : neighbour.start].decode(), re.I
                )
            ):
                cue = _TRAILING_ROUTE_QUALIFIER.search(clause)
            # Only a unique adjacent, explicitly qualified member can own this route.
            if cue:
                start = neighbour.start + len(clause[: cue.start()].encode())
                candidates.add(
                    (
                        parent,
                        Anchor(
                            source_id=branch.source_id,
                            start=start,
                            end=start + len(cue[0].encode()),
                        ),
                    )
                )
        warning_anchors: tuple[Anchor, ...]
        connective = None
        if len(candidates) == 1:
            ((parent, qualifier),) = candidates
            warning_anchors = (qualifier, branch)
        elif (
            not candidates
            and note
            and (
                re.match(r"or(?:\s|,)", wording, re.I)
                or (
                    connective := _bracketed_disjunction(
                        nodes[note.source], branch, data
                    )
                )
            )
        ):
            # The scope note already identifies the owner of this express route.
            parent = note.source
            warning_anchors = issue.anchors
        else:
            continue
        issue_id = f"n_{issue.id}"
        route_id = f"{issue_id}_route"
        while route_id in nodes:
            route_id = f"n_unresolved_route_{next(suffixes)}"
        route_anchors: tuple[Anchor, ...] = (
            (branch, connective) if connective else issue.anchors
        )
        if wording.endswith(",") and (
            tail := _shared_alternative_tail(graph, branch, data)
        ):
            route_anchors = (*route_anchors, tail)
            wording = wording[:-1] + " … " + data[tail.start : tail.end].decode()
        label = " ".join(wording.split())
        if len(label) > _CASE_LABEL_LIMIT:
            label = label[: _CASE_LABEL_LIMIT - 1] + "…"
        nodes[route_id] = GraphNode(
            route_id, issue.id, "unresolved_alternative", label, route_anchors
        )
        nodes[issue_id] = replace(nodes[issue_id], anchors=warning_anchors)
        added.append(
            GraphEdge(
                f"e_{issue.id}_route",
                parent,
                route_id,
                issue.id,
                "unresolved_alternative",
                "unresolved alternative",
                route_anchors,
            )
        )
        if note:
            replaced_notes[note.id] = replace(
                note, source=route_id, anchors=warning_anchors
            )
        else:
            added.append(
                GraphEdge(
                    f"e_{issue.id}_note",
                    route_id,
                    issue_id,
                    issue.id,
                    "scope_note",
                    "scope unresolved",
                    warning_anchors,
                )
            )
    return replace(
        graph,
        nodes=tuple(nodes.values()),
        edges=(*[replaced_notes.get(edge.id, edge) for edge in graph.edges], *added),
    )


def _bracketed_disjunction(
    owner: GraphNode, branch: Anchor, data: bytes
) -> Anchor | None:
    if owner.kind not in {"all", "any", "atom"}:
        return None
    spans = [a for a in owner.anchors if a.source_id == branch.source_id]
    before = max((a.end for a in spans if a.end <= branch.start), default=-1)
    after = min((a.start for a in spans if a.start >= branch.end), default=-1)
    if before < 0 or after < 0:
        return None
    gaps = []
    for start, end in ((before, branch.start), (branch.end, after)):
        text = data[start:end].decode()
        match = re.fullmatch(r"\s*,?\s*(?:(or)\s+)?", text, re.I)
        if match is None:
            return None
        if match[1]:
            offset = start + len(text[: match.start(1)].encode())
            gaps.append(
                Anchor(source_id=branch.source_id, start=offset, end=offset + 2)
            )
    return gaps[0] if gaps else None


def _shared_alternative_tail(
    graph: DiagramGraph, branch: Anchor, data: bytes
) -> Anchor | None:
    # A retained predicate may already cite the object of both alternatives.
    tails = set()
    for node in graph.nodes:
        if node.kind != "atom" or len(node.anchors) != 2:
            continue
        lead, tail = node.anchors
        if (
            lead.source_id == branch.source_id == tail.source_id
            and lead.end <= branch.start < branch.end <= tail.start
            and re.fullmatch(rb"[,\s]*", data[lead.end : branch.start])
            and not data[branch.end : tail.start].decode().strip()
        ):
            tails.add(tail)
    return next(iter(tails)) if len(tails) == 1 else None


def _link_bracketed_scope(
    graph: DiagramGraph,
    roots: tuple[Node, ...],
    sources: dict[str, bytes],
    by_id: dict[str, Node],
) -> DiagramGraph:
    # Use the smallest uniquely supported owner of a gap in retained wording.
    nodes = {node.id: node for node in graph.nodes}
    linked = {edge.target for edge in graph.edges if edge.kind == "scope_note"}
    members: dict[str, list[GraphNode]] = defaultdict(list)
    for edge in graph.edges:
        if edge.kind == "member" and nodes[edge.target].kind == "atom":
            members[edge.source].append(nodes[edge.target])
    unresolved: dict[tuple[str, str], set[str]] = defaultdict(set)
    for node in graph.nodes:
        if (
            isinstance(reference := by_id[node.ast_id], Reference)
            and reference.resolution == "unresolved"
            and len(reference.anchors) == 1
        ):
            (anchor,) = reference.anchors
            wording = sources[anchor.source_id][anchor.start : anchor.end].decode()
            unresolved[anchor.source_id, " ".join(wording.casefold().split())].add(
                node.id
            )
    notes = []
    for issue in roots:
        if (
            not isinstance(issue, Issue)
            or issue.status != "ambiguous"
            or len(issue.anchors) != 1
            or (key := f"n_{issue.id}") in linked
        ):
            continue
        (withheld,) = issue.anchors
        data = sources[withheld.source_id]
        wording = data[withheld.start : withheld.end].decode()

        def adjacent(anchors: tuple[Anchor, ...], *, before: bool) -> bool:
            for anchor in anchors:
                if anchor.source_id != withheld.source_id:
                    continue
                if before and anchor.end <= withheld.start:
                    gap = data[anchor.end : withheld.start].decode()
                elif not before and withheld.end <= anchor.start:
                    gap = data[withheld.end : anchor.start].decode()
                else:
                    continue
                if re.fullmatch(r"\s*(?:,\s*)?(?:or\s+)?", gap, re.I):
                    return True
            return False

        owners = {
            node.id
            for node in graph.nodes
            if node.kind == "atom"
            and adjacent(node.anchors, before=True)
            and adjacent(node.anchors, before=False)
        }
        if not owners:
            owners = {
                parent
                for parent, siblings in members.items()
                if any(adjacent(node.anchors, before=True) for node in siblings)
                and any(adjacent(node.anchors, before=False) for node in siblings)
            }
        if (
            not owners
            and re.match(r"or\s", wording, re.I)
            and any(
                node.kind == "atom" and adjacent(node.anchors, before=False)
                for node in graph.nodes
            )
        ):
            owners = {
                parent
                for parent, siblings in members.items()
                if nodes[parent].kind == "any"
                and any(adjacent(node.anchors, before=True) for node in siblings)
            }
        if not owners:
            owners = {
                edge.source
                for edge in graph.edges
                if edge.kind == "qualifies"
                and nodes[edge.target].kind == "effect"
                and adjacent(nodes[edge.target].anchors, before=True)
                and adjacent(edge.anchors, before=False)
                and any(
                    a.source_id == withheld.source_id
                    and re.fullmatch(r"only\s+if", data[a.start : a.end].decode(), re.I)
                    for a in edge.anchors
                )
            }
        if not owners and (definition := _QUOTED_DEFINITION.match(wording)):
            term = " ".join(definition["term"].casefold().split())
            owners = unresolved.get((withheld.source_id, term), set())
        if not owners and re.search(
            r"\bWhoever\s*\Z", data[: withheld.start].decode(), re.I
        ):
            # An initial withheld predicate can share the object that follows it.
            owners = {
                parent
                for parent, siblings in members.items()
                if nodes[parent].kind == "any"
                and len(siblings) > 1
                and all(adjacent(node.anchors, before=False) for node in siblings)
            }
        if not owners and (entries := schedule_entries(data.decode())):
            # Keep a warning about the schedule's heading on the schedule itself.
            heading_end = len(data.split(b"\n", 1)[0])
            if heading_end <= withheld.start < withheld.end <= entries[0].start:
                owners = {
                    node.id
                    for node in graph.nodes
                    if node.kind == "effect"
                    and any(
                        anchor.source_id == withheld.source_id
                        and anchor.end <= heading_end
                        for anchor in node.anchors
                    )
                }
        if len(owners) == 1:
            (owner,) = owners
            notes.append(
                GraphEdge(
                    f"e_{issue.id}_note",
                    owner,
                    key,
                    issue.id,
                    "scope_note",
                    "scope unresolved",
                    issue.anchors,
                )
            )
    return replace(graph, edges=(*graph.edges, *notes))


def _link_sentencing_context(
    graph: DiagramGraph, roots: tuple[Node, ...], by_id: dict[str, Node]
) -> DiagramGraph:
    if len(graph.sources) != 1:
        return graph
    (source,) = graph.sources
    text = source.text
    if (dispersal := dispersal_context(text)) and dispersal.limit is not None:
        limit_start, offence_start = dispersal.limit, dispersal.offence
        starts = dispersal.starts
    elif paired := sentencing_context_starts(text):
        limit_start, offence_start = paired
        starts = paired
    else:
        return graph

    def bounds(start: int) -> tuple[int, int]:
        end = min((offset for offset in starts if offset > start), default=len(text))
        return len(text[:start].encode()), len(text[:end].encode())

    limit_left, limit_right = bounds(limit_start)
    offence_left, offence_right = bounds(offence_start)
    visible = {node.id for node in graph.nodes}
    limits = [
        rule
        for rule in roots
        if isinstance(rule, Conditional)
        and isinstance(effect := by_id[rule.then.to], Effect)
        and effect.mode == "prohibit"
        and f"n_{rule.id}" in visible
        and len(effect.anchors) == 1
        and limit_left <= effect.anchors[0].start < effect.anchors[0].end <= limit_right
        and re.fullmatch(
            SENTENCING_CAP_EFFECT, source.recover_text(effect.anchors[0]), re.I
        )
    ]
    if len(limits) != 1:
        return graph
    (limit,) = limits
    notes = Counter(
        edge.ast_id
        for edge in graph.edges
        if edge.kind == "scope_note"
        and edge.label == "relationship unresolved"
        and offence_left <= edge.anchors[0].start < edge.anchors[0].end <= offence_right
    )
    edges = tuple(
        GraphEdge(
            f"e_{issue}_sentencing",
            f"n_{issue}",
            f"n_{limit.id}",
            limit.id,
            "sentencing_context",
            "sentencing limit if applicable",
            limit.then.anchors,
        )
        for issue, occurrences in notes.items()
        if occurrences == 2
    )
    return replace(graph, edges=(*graph.edges, *edges))


def _cited_penalty(branch: Conditional, by_id: dict[str, Node]) -> Link | None:
    guard = by_id[branch.condition.to]
    tests = guard.members if isinstance(guard, All) else (branch.condition,)
    targets = {
        ref.target.to
        for test in tests
        if isinstance(atom := by_id[test.to], Atom)
        for mention in atom.references
        if isinstance(ref := by_id[mention.to], Reference) and ref.target is not None
    }
    if len(targets) != 1:
        return None
    base = by_id[next(iter(targets))]
    while isinstance(base, Qualified):
        base = by_id[base.target.to]
    return base.then if isinstance(base, Conditional) else None


def _opening_item_parent(
    data: bytes, issue: Anchor, shared: tuple[_SharedConditions, ...]
) -> str | None:
    before = data[: issue.start].decode()
    opening = _LIST_OPENING.search(before)
    following = _LIST_NEXT.match(data[issue.end :].decode())
    if (
        not opening
        or not following
        or (opening[1], following[1]) not in {("a", "b"), ("1", "2")}
    ):
        return None
    lead_end = len(before[: opening.start()].encode())
    next_start = issue.end + len(following[0].encode())
    parents = [
        group.node.id
        for group in shared
        if any(
            a.source_id == issue.source_id and a.end <= lead_end
            for a in group.node.anchors
        )
        and any(
            a.source_id == issue.source_id and a.start == next_start
            for rule in group.rules
            for a in rule.anchors
        )
        and all(
            any(
                a.source_id == issue.source_id and a.start >= next_start
                for a in rule.anchors
            )
            for rule in group.rules
        )
    ]
    return parents[0] if len(parents) == 1 else None


def _intervening_case_parent(
    data: bytes,
    issue: Anchor,
    shared: tuple[_SharedConditions, ...],
    by_id: dict[str, Node],
) -> str | None:
    wording = data[issue.start : issue.end].decode()
    following = data[issue.end :].decode()
    if not _OR_IF.match(wording) or not wording.endswith(";"):
        return None
    next_case = _OR_IF.match(following)
    if next_case is None:
        return None
    next_start = issue.end + len(following[: next_case.start("condition")].encode())
    if not any(
        anchor.source_id == issue.source_id and anchor.start == next_start
        for node in by_id.values()
        if isinstance(node, Conditional)
        for anchor in node.condition.anchors
    ):
        return None
    owners = {
        group.node.id
        for group in shared
        for rule in group.rules
        for anchor in rule.then.anchors
        if anchor.source_id == issue.source_id
        and anchor.end < issue.start
        and data[anchor.end : issue.start].decode().strip() == ";"
    }
    return next(iter(owners)) if len(owners) == 1 else None


def _test_anchors(tests: tuple[Link, ...]) -> tuple[Anchor, ...]:
    return tuple(dict.fromkeys(anchor for test in tests for anchor in test.anchors))


def _share_conditions(
    graph: DiagramGraph,
    roots: tuple[Node, ...],
    by_id: dict[str, Node],
    sources: dict[str, bytes],
    roster_events: frozenset[str] = frozenset(),
) -> tuple[DiagramGraph, tuple[_SharedConditions, ...], dict[str, str]]:
    cited = {link.to for node in by_id.values() for _, link in cross_links(node)}

    @cache
    def test_key(key: str) -> _TestKey:
        node = by_id[key]
        resolution = node.resolution if isinstance(node, Reference) else None
        citations: tuple[object, ...] = cross_links(node)
        if key in roster_events:
            # Repeated roster lead-ins cite the same written reference through owned nodes.
            citations = tuple(
                (role, link.anchors, ref.resolution, ref.target)
                if isinstance(ref := by_id[link.to], Reference)
                else (role, link)
                for role, link in cross_links(node)
            )
        return (
            node.kind,
            node.anchors,
            resolution,
            citations,
            tuple(
                (role, link.anchors, test_key(link.to))
                for role, link in containment(node)
            ),
        )

    @cache
    def has_citation(key: str) -> bool:
        return key in cited or any(
            has_citation(link.to) for _, link in containment(by_id[key])
        )

    def links_back(family: list[_Case], heading: str) -> bool:
        pending = [case.rule.id for case in family if case.rule.id != heading]
        visited: set[str] = set()
        while pending:
            key = pending.pop()
            if key == heading:
                return True
            if key in visited:
                continue
            visited.add(key)
            node = by_id[key]
            pending.extend(
                link.to for _, link in (*containment(node), *cross_links(node))
            )
        return False

    families: dict[_GuardKey, list[_Case]] = defaultdict(list)
    for rule in roots:
        if (
            not isinstance(rule, Conditional)
            or rule.otherwise is not None
            or (rule.id in cited and not isinstance(by_id[rule.then.to], SanctionGroup))
            or rule.condition.to in cited
        ):
            continue
        guard = by_id[rule.condition.to]
        tests = guard.members if isinstance(guard, All) else (rule.condition,)
        keys = tuple((test.anchors, test_key(test.to)) for test in tests)
        families[keys[0]].append(_Case(rule, tests, keys))

    nodes = {node.id: node for node in graph.nodes}
    edges = {edge.id: edge for edge in graph.edges}
    outgoing: dict[str, list[GraphEdge]] = defaultdict(list)
    for edge in graph.edges:
        outgoing[edge.source].append(edge)
    headings: dict[str, GraphNode] = {}
    suffixes = count(len(nodes))
    shared: list[_SharedConditions] = []
    case_ids: dict[str, str] = {}
    for family in families.values():
        cited_cases = [case for case in family if case.rule.id in cited]
        if cited_cases:
            # A cited rule can become the common heading only when every test
            # of that rule stays on the heading and its own consequence stays attached.
            candidate = cited_cases[0]
            if (
                len(cited_cases) != 1
                or any(
                    case.keys[: len(candidate.keys)] != candidate.keys
                    for case in family
                )
                or links_back(family, candidate.rule.id)
            ):
                family = [case for case in family if case.rule.id not in cited]
                cited_cases = []
        if (
            len(
                {
                    (case.rule.condition.anchors, case.rule.then.anchors)
                    for case in family
                }
            )
            < 2
        ):
            continue
        first = family[0]
        common_tests = []
        for index, aligned in enumerate(
            zip(*(case.keys for case in family), strict=False)
        ):
            if any(key != aligned[0] for key in aligned[1:]):
                break
            # Preserve the specific ID of a cited occurrence.
            retained = [
                case.tests[index]
                for case in family
                if has_citation(case.tests[index].to)
            ]
            if len(retained) > 1:
                break
            common_tests.append(retained[0] if retained else first.tests[index])
        common = tuple(common_tests)
        if not common:
            continue
        prefix = len(common)
        first_id = f"n_{first.rule.id}"
        if cited_cases:
            (cited_case,) = cited_cases
            if len(cited_case.tests) != prefix:
                continue
            heading_id = f"n_{cited_case.rule.id}"
            when = next(edge for edge in outgoing[heading_id] if edge.kind == "when")
            del edges[when.id]
        else:
            heading_id = f"{first_id}_shared"
            while heading_id in nodes:
                heading_id = f"n_shared_{next(suffixes)}"
        heading = GraphNode(
            heading_id,
            cited_cases[0].rule.id if cited_cases else first.rule.id,
            "shared_conditions",
            "Shared conditions" if len(common) == 1 else "ALL shared conditions",
            _test_anchors(common),
        )
        nodes[heading.id] = heading
        headings[first_id] = heading
        shared.append(_SharedConditions(heading, tuple(case.rule for case in family)))
        for test in common:
            edge = GraphEdge(
                f"e_{test.to}_shared",
                heading.id,
                f"n_{test.to}",
                test.to,
                "shared_test",
                "requires",
                test.anchors,
            )
            edges[edge.id] = edge

        # Visually regroup equal remaining tests while retaining every stated effect.
        tiers: dict[str | _TierKey, list[_Case]] = defaultdict(list)
        for case in family:
            tier_key = (
                case.rule.id
                if any(has_citation(test.to) for test in case.tests[prefix:])
                else (case.keys[prefix:], case.rule.condition.anchors)
            )
            tiers[tier_key].append(case)
        for tier in tiers.values():
            representative = tier[0]
            rule = representative.rule
            remainder = representative.tests[prefix:]
            target = heading.id
            if remainder:
                target = f"n_{rule.id}"
                evidence = _test_anchors(remainder)
                edge = GraphEdge(
                    f"e_{rule.id}_case",
                    heading.id,
                    target,
                    rule.id,
                    "shared_case",
                    "case",
                    tuple(dict.fromkeys((*evidence, *rule.condition.anchors))),
                )
                edges[edge.id] = edge
                nodes[target] = replace(
                    nodes[target],
                    anchors=tuple(dict.fromkeys((*evidence, *rule.anchors))),
                )
                guard_id = f"n_{rule.condition.to}"
                when = next(edge for edge in outgoing[target] if edge.kind == "when")
                if len(remainder) == 1:
                    test_id = remainder[0].to
                    edges[when.id] = replace(
                        when, target=f"n_{test_id}", anchors=remainder[0].anchors
                    )
                    test_node = by_id[test_id]
                    if isinstance(test_node, Atom):
                        nodes[f"n_{test_id}"] = replace(
                            nodes[f"n_{test_id}"],
                            label=_label(test_node, sources, _CASE_LABEL_LIMIT),
                        )
                else:
                    nodes[guard_id] = replace(nodes[guard_id], anchors=evidence)
                    retained_targets = {f"n_{test.to}" for test in remainder}
                    for member in outgoing[guard_id]:
                        if member.target not in retained_targets:
                            del edges[member.id]
                    edges[when.id] = replace(when, anchors=evidence)
            for case in tier:
                case_ids[case.rule.id] = target
                then = next(
                    edge
                    for edge in outgoing[f"n_{case.rule.id}"]
                    if edge.kind == "then"
                )
                edges[then.id] = replace(then, source=target)

    # Keep the separate rules when they have modifiers or are citation targets.
    # Their repeated tests can still use the same displayed evidence.
    repeated: dict[tuple[bool, _GuardKey], str] = {}
    reused = False
    for root in roots:
        qualified = isinstance(root, Qualified)
        guarded_rule = by_id[root.target.to] if isinstance(root, Qualified) else root
        if not isinstance(guarded_rule, Conditional):
            continue
        if not qualified and (
            guarded_rule.id not in cited
            or guarded_rule.id in case_ids
            or isinstance(by_id[guarded_rule.then.to], SanctionGroup)
        ):
            continue
        guard = by_id[guarded_rule.condition.to]
        if not isinstance(guard, All):
            continue
        members = (edge for edge in outgoing[f"n_{guard.id}"] if edge.kind == "member")
        for test, member in zip(guard.members, members, strict=True):
            if has_citation(test.to):
                continue
            condition = by_id[test.to]
            if not qualified and (
                not isinstance(condition, Atom)
                or any(cross_links(by_id[link.to]) for link in condition.references)
            ):
                continue
            key = (qualified, (test.anchors, test_key(test.to)))
            canonical_target = repeated.setdefault(key, member.target)
            if canonical_target != member.target:
                edges[member.id] = replace(member, target=canonical_target)
                reused = True

    if not shared and not reused:
        return graph, (), {}

    visible_roots = tuple(
        headings[root].id if root in headings else root
        for root in graph.roots
        if root in headings or root[2:] not in case_ids
    )
    successors: dict[str, list[str]] = defaultdict(list)
    for edge in edges.values():
        successors[edge.source].append(edge.target)
    visible = set(visible_roots)
    pending = list(visible_roots)
    while pending:
        for child in successors[pending.pop()]:
            if child not in visible:
                visible.add(child)
                pending.append(child)
    heading_ids = {heading.id for heading in headings.values()}
    ordered_nodes = []
    for original in graph.nodes:
        if shared_heading := headings.get(original.id):
            ordered_nodes.append(shared_heading)
        if original.id not in heading_ids:
            ordered_nodes.append(nodes[original.id])
    return (
        replace(
            graph,
            roots=visible_roots,
            nodes=tuple(node for node in ordered_nodes if node.id in visible),
            edges=tuple(edge for edge in edges.values() if edge.source in visible),
        ),
        tuple(shared),
        case_ids,
    )


def _share_case_wording(graph: DiagramGraph, sources: dict[str, bytes]) -> DiagramGraph:
    nodes = {node.id: node for node in graph.nodes}
    edges = {edge.id: edge for edge in graph.edges}
    outgoing: dict[str, list[GraphEdge]] = defaultdict(list)
    for edge in graph.edges:
        outgoing[edge.source].append(edge)
    cited = {
        edge.target
        for edge in graph.edges
        if edge.kind in {"refers_to", "exception_to"}
    }
    cases: dict[str, list[_CaseWording]] = defaultdict(list)
    for edge in graph.edges:
        if edge.kind != "shared_case":
            continue
        when = next(link for link in outgoing[edge.target] if link.kind == "when")
        atom = nodes[when.target]
        if atom.kind != "atom":
            continue
        if atom.id not in cited and len(atom.anchors) == 1:
            (anchor,) = atom.anchors
            text = sources[anchor.source_id][anchor.start : anchor.end].decode()
            cases[edge.source].append(_CaseWording(edge, atom, text, 0))

    suffixes = count(len(nodes))

    def factor(
        parent: str,
        options: list[_CaseWording],
        pattern: re.Pattern[str],
        key: Callable[[re.Match[str]], str],
    ) -> list[tuple[str, list[_CaseWording]]]:
        clusters: dict[tuple[str, str], list[tuple[_CaseWording, re.Match[str]]]] = (
            defaultdict(list)
        )
        for case in options:
            match = pattern.fullmatch(case.text[case.offset :])
            if match:
                clusters[case.atom.anchors[0].source_id, key(match)].append(
                    (case, match)
                )
        shared = []
        for cluster in clusters.values():
            if len(cluster) < 2:
                continue
            while True:
                suffix = next(suffixes)
                node_id, edge_id = (
                    f"n_case_wording_{suffix}",
                    f"e_case_wording_{suffix}",
                )
                if node_id not in nodes and edge_id not in edges:
                    break
            first, match = cluster[0]
            anchors = []
            remaining = []
            for case, parts in cluster:
                (anchor,) = case.atom.anchors
                start = anchor.start + len(case.text[: case.offset].encode())
                end = start + len(parts["opening"].encode())
                anchors.append(Anchor(source_id=anchor.source_id, start=start, end=end))
                detail = parts["detail"]
                label = (
                    detail
                    if len(detail) <= _CASE_LABEL_LIMIT
                    else detail[: _CASE_LABEL_LIMIT - 1] + "…"
                )
                nodes[case.atom.id] = replace(case.atom, label=label)
                edges[case.edge.id] = replace(case.edge, source=node_id)
                remaining.append(
                    replace(case, offset=case.offset + parts.start("detail"))
                )
            evidence = tuple(anchors)
            nodes[node_id] = GraphNode(
                node_id,
                first.atom.ast_id,
                "case_wording",
                " ".join(match["opening"].split()),
                evidence,
            )
            edges[edge_id] = GraphEdge(
                edge_id,
                parent,
                node_id,
                first.atom.ast_id,
                "case_wording",
                "shared wording",
                evidence,
            )
            shared.append((node_id, remaining))
        return shared

    def subject_key(match: re.Match[str]) -> str:
        opening = " ".join(match["opening"].casefold().replace(",", "").split())
        subject = " ".join(match["subject"].casefold().split())
        return opening.replace(f" or {subject} ", " or ")

    for parent, options in cases.items():
        for subject, remaining in factor(parent, options, _CASE_SUBJECT, subject_key):
            factor(
                subject,
                remaining,
                _CASE_PUNISHABLE,
                lambda match: " ".join(match["opening"].split()),
            )
    return replace(graph, nodes=tuple(nodes.values()), edges=tuple(edges.values()))


def _dependency_caption(
    reference: Reference,
    sources: dict[str, bytes],
    *,
    is_exclusion: bool,
    echoes_owner: bool,
) -> str:
    fragments = tuple(
        " ".join(sources[a.source_id][a.start : a.end].decode().split())
        for a in reference.anchors
    )
    if len(fragments) == 1:
        (phrase,) = fragments
        (anchor,) = reference.anchors
        citation = (
            phrase
            if _SECTION_REFERENCE.fullmatch(phrase)
            or _CHAPTER_REFERENCE.fullmatch(phrase)
            else None
        )
        if re.fullmatch(_CITATION_NUMBER, phrase, re.I):
            data = sources[anchor.source_id]
            line_start = data.rfind(b"\n", 0, anchor.start) + 1
            if _CITATION_PREFIX.search(data[line_start : anchor.start].decode()):
                citation = f"section {phrase}"
        if citation:
            suffix = " for the exclusion" if is_exclusion else ""
            if len(citation) + len(suffix) + len("Check ") <= _LABEL_LIMIT:
                return f"Check {citation}{suffix}"
        if phrase.casefold() in {"good faith", "in good faith"}:
            return "Check the meaning of ‘good faith’"
        if _OFFENCE_PUNISHMENT.search(phrase):
            return "Check the underlying offence and its available punishment"
        if re.search(r"\bunder sentence of\b", phrase, re.I):
            return "Check the sentence imposed"
        if re.search(
            r"\bby virtue of a commutation of such a sentence\b", phrase, re.I
        ):
            return "Check the sentence and any commutation"
    if echoes_owner:
        return "More context needed"
    caption = "More context needed: " + " … ".join(fragments)
    return (
        caption if len(caption) <= _LABEL_LIMIT else caption[: _LABEL_LIMIT - 1] + "…"
    )


def _label_dependencies(
    graph: DiagramGraph, by_id: dict[str, Node], sources: dict[str, bytes]
) -> DiagramGraph:
    owners = {
        edge.target: edge.source
        for edge in graph.edges
        if edge.kind in {"mentions", "subject_to"}
    }
    members: dict[str, list[str]] = defaultdict(list)
    pending = []
    for edge in graph.edges:
        if edge.kind == "exception_when":
            pending.append(edge.target)
        elif edge.kind in {"member", "operand"}:
            members[edge.source].append(edge.target)
    exclusions: set[str] = set()
    while pending:
        current = pending.pop()
        if current not in exclusions:
            exclusions.add(current)
            pending.extend(members[current])
    visible = {node.id: node for node in graph.nodes}
    labelled = []
    for node in graph.nodes:
        reference = by_id[node.ast_id]
        if (
            node.kind == "reference"
            and isinstance(reference, Reference)
            and reference.resolution == "outside_selection"
        ):
            owner = visible[owners[node.id]] if node.id in owners else None
            node = replace(
                node,
                label=_dependency_caption(
                    reference,
                    sources,
                    is_exclusion=owner is not None and owner.id in exclusions,
                    echoes_owner=owner is not None and node.anchors == owner.anchors,
                ),
            )
        labelled.append(node)
    return replace(graph, nodes=tuple(labelled))


def _share_local_citations(graph: DiagramGraph) -> DiagramGraph:
    nodes = {node.id: node for node in graph.nodes}
    destinations = {
        edge.source: edge.target for edge in graph.edges if edge.kind == "refers_to"
    }
    mentions: dict[tuple[str, tuple[Anchor, ...], tuple[Anchor, ...]], list[GraphEdge]]
    mentions = defaultdict(list)
    for edge in graph.edges:
        if edge.kind == "mentions" and edge.target in destinations:
            mentions[edge.source, nodes[edge.target].anchors, edge.anchors].append(edge)

    shared: dict[str, str] = {}
    redundant: set[str] = set()
    for group in mentions.values():
        if len(group) < 2 or len({destinations[edge.target] for edge in group}) != len(
            group
        ):
            continue
        first, *others = group
        for edge in others:
            shared[edge.target] = first.target
            redundant.add(edge.id)
    if not shared:
        return graph

    return replace(
        graph,
        nodes=tuple(node for node in graph.nodes if node.id not in shared),
        edges=tuple(
            replace(edge, source=shared[edge.source]) if edge.source in shared else edge
            for edge in graph.edges
            if edge.id not in redundant
        ),
    )


def _provision_graph(
    validated: ValidatedArtifact, rules: tuple[Provision, ...]
) -> DiagramGraph:
    artifact = validated.artifact
    ranges = SourceRanges(artifact.sources[0])
    nodes: list[GraphNode] = []
    edges: list[GraphEdge] = []
    roots: list[str] = []
    targets: dict[tuple[str, str], list[GraphNode]] = defaultdict(list)
    references: list[tuple[GraphNode, Dependency]] = []
    by_id = {n.id: n for n in artifact.nodes}

    def detail(parent: GraphNode, item: Detail, number: str) -> None:
        part = ranges.span(item.wording)
        anchors: tuple[Anchor, ...] = (part,)
        if item.cue and item.cue != item.wording:
            anchors = (*anchors, ranges.span(item.cue))
        key = f"n_role_{len(nodes)}"
        text = " ".join((item.label or item.wording.text).split())
        evidence = anchors if item.label else (part,)
        node = GraphNode(key, parent.ast_id, "wording", text, evidence, True)
        nodes.append(node)
        edges.append(
            GraphEdge(
                f"e_role_{len(edges)}",
                parent.id,
                key,
                parent.ast_id,
                "list_member"
                if item.relation.startswith("(")
                else item.relation.replace(" ", "_"),
                item.relation,
                anchors,
            )
        )
        if item.relation.startswith("(") or item.relation == "time limit":
            targets[number, item.relation].append(node)
        if item.question:
            words, question = item.question
            phrases = words if isinstance(words, tuple) else (words,)
            disputed = tuple(ranges.span(phrase) for phrase in phrases)
            note = GraphNode(
                f"n_role_{len(nodes)}",
                parent.ast_id,
                "scope_note",
                question,
                disputed,
                True,
            )
            nodes.append(note)
            edges.append(
                GraphEdge(
                    f"e_role_{len(edges)}",
                    key,
                    note.id,
                    parent.ast_id,
                    "scope_note",
                    "scope unclear",
                    disputed,
                )
            )
        for child in item.children:
            detail(node, child, number)

    for index, (root, rule) in enumerate(zip(artifact.roots, rules, strict=True)):
        number = f"({rule.number}) " if rule.number else ""
        if isinstance(rule, Description):
            leaf = by_id[root]
            label = number + _label(leaf, {ranges.source.id: ranges.raw})
            if isinstance(leaf, Issue):
                label += " “" + " ".join(rule.sentence.text.split()) + "”"
            roots.append(f"n_provision_{index}")
            nodes.append(
                GraphNode(roots[-1], root, leaf.kind, label, leaf.anchors, True)
            )
            continue
        heading = " ".join(rule.predicate.text.split())
        label = (
            f"{number}{heading.upper()}"
            if rule.directions
            else f"{number}{rule.mode.upper()}: {heading}"
        )
        owner = GraphNode(
            f"n_provision_{index}",
            root,
            "proposition",
            label,
            (ranges.span(rule.predicate),),
            True,
        )
        nodes.append(owner)
        if rule.earlier:
            for target_index in rule.earlier.indices:
                edges.append(
                    GraphEdge(
                        f"e_role_{len(edges)}",
                        owner.id,
                        f"n_provision_{target_index}",
                        root,
                        "limits_earlier",
                        "limits",
                        (ranges.span(rule.earlier.wording),),
                    )
                )
        link = (
            ("only on conviction", rule.conviction) if rule.conviction else rule.follows
        )
        if link:
            relation, wording = link
            edges.append(
                GraphEdge(
                    f"e_role_{len(edges)}",
                    roots[-1],
                    owner.id,
                    root,
                    "on_conviction" if rule.conviction else relation.replace(" ", "_"),
                    relation,
                    (ranges.span(wording),),
                )
            )
        else:
            roots.append(owner.id)
        if rule.number and not link:
            targets[rule.number, ""].append(owner)
        if rule.number and rule.mode in {"require", "prohibit"}:
            # A duty may be triggered by a request. The permission to make
            # that request cannot itself supply the obligation breached.
            targets[rule.number, "obligation"].append(owner)
        if rule.reference:
            references.append((owner, rule.reference))
        for item in rule.details:
            detail(owner, item, rule.number)
    for owner, reference in references:
        matches = targets[reference.number, reference.target]
        if len(matches) == 1 and matches[0] != owner:
            target = matches[0]
            edges.append(
                GraphEdge(
                    f"e_role_{len(edges)}",
                    owner.id,
                    target.id,
                    owner.ast_id,
                    "refers_to"
                    if reference.relation == "exception to"
                    else reference.relation.replace(" ", "_"),
                    reference.relation,
                    (ranges.span(reference.wording),),
                )
            )
    return DiagramGraph(
        artifact.status, tuple(roots), tuple(nodes), tuple(edges), artifact.sources
    )


def project_for_rendering(validated: ValidatedArtifact) -> DiagramGraph:
    if rules := bind_provisions(validated.artifact):
        return _provision_graph(validated, rules)
    graph = project(validated)
    artifact = validated.artifact
    by_id = {node.id: node for node in artifact.nodes}
    sources = {source.id: source.original_bytes() for source in graph.sources}
    removed_refs: set[str] = set()
    changed_edges: dict[str, GraphEdge | None] = {}
    subjects: dict[str, tuple[str, tuple[Anchor, ...]]] = {}
    siblings: dict[tuple[str, Anchor, tuple[Anchor, ...]], list[_PermitOption]] = (
        defaultdict(list)
    )
    for option in _permit_options(artifact.roots, by_id):
        owner, parent, ref = option.owner, option.parent, option.reference
        count = len(parent.anchors)
        if (
            len(owner.anchors) > count
            and owner.anchors[:count] == parent.anchors
            and set(ref.anchors).issubset(parent.anchors)
        ):
            subjects[owner.id] = (parent.id, owner.anchors[count:])
            removed_refs.add(ref.id)
            changed_edges[option.mention_id] = None
            reference_id = f"e_{ref.id}_1"
            changed_edges[reference_id] = GraphEdge(
                reference_id,
                f"n_{parent.id}",
                f"n_{owner.id}",
                ref.id,
                "scope",
                "may cover",
                option.citation,
            )
        elif len(owner.anchors) >= 2:
            siblings[parent.id, owner.anchors[0], option.citation].append(option)

    headings: dict[str, GraphNode] = {}
    for options in siblings.values():
        if len(options) < 2:
            continue
        opening = _shared_opening(options)
        tails = [option.owner.anchors[len(opening) :] for option in options]
        if len(set(tails)) < 2:
            continue
        first = options[0]
        heading_id = f"n_{first.reference.id}"
        headings[first.owner.id] = GraphNode(
            heading_id,
            first.reference.id,
            "scope",
            _source_caption("permit", opening, sources),
            opening,
        )
        for option, tail in zip(options, tails, strict=True):
            owner, ref = option.owner, option.reference
            subjects[owner.id] = (first.reference.id, tail)
            removed_refs.add(ref.id)
            changed_edges[option.mention_id] = GraphEdge(
                option.mention_id,
                heading_id,
                f"n_{owner.id}",
                owner.id,
                "scope",
                "may cover",
                tuple(dict.fromkeys((*opening, *option.citation))),
            )
            if option is not first:
                changed_edges[f"e_{ref.id}_1"] = None

    heading_refs = {heading.ast_id for heading in headings.values()}
    uses: dict[str, Counter[Anchor]] = defaultdict(Counter)
    for group_id, subject in subjects.values():
        uses[group_id].update(set(subject))
    nodes = []
    for node in graph.nodes:
        if heading := headings.get(node.ast_id):
            nodes.append(heading)
        if node.ast_id in removed_refs:
            continue
        if node.kind == "effect":
            effect = by_id[node.ast_id]
            assert isinstance(effect, Effect)
            if scoped := subjects.get(node.ast_id):
                parent_id, subject = scoped
                # Show the clause specific to this option first when opening its source evidence.
                focus = next(
                    (anchor for anchor in subject if uses[parent_id][anchor] == 1),
                    subject[0],
                )
                index = node.anchors.index(focus)
                node = replace(
                    node,
                    label=_source_caption(
                        "" if parent_id in heading_refs else effect.mode,
                        subject,
                        sources,
                    ),
                    anchors=(focus, *node.anchors[:index], *node.anchors[index + 1 :]),
                )
            elif len(node.anchors) > 1 and node.label.endswith("…"):
                node = replace(
                    node, label=_source_caption(effect.mode, node.anchors, sources)
                )
        elif node.kind == "atom" and len(node.anchors) > 1 and node.label.endswith("…"):
            # Retain the visible opening and use the longer case budget for later evidence.
            node = replace(
                node, label=_label(by_id[node.ast_id], sources, _CASE_LABEL_LIMIT)
            )
        nodes.append(node)
    edges = tuple(
        replacement
        for edge in graph.edges
        if (replacement := changed_edges.get(edge.id, edge)) is not None
    )
    reading_view = replace(
        graph,
        roots=tuple(
            headings[root[2:]].id if root[2:] in headings else root
            for root in graph.roots
            if root[2:] in headings or root[2:] not in subjects
        ),
        nodes=tuple(nodes),
        edges=edges,
    )
    roots = tuple(by_id[key] for key in artifact.roots)
    roster = (
        offence_roster_paths(artifact, artifact.sources[0])
        if len(artifact.sources) == 1
        else None
    )
    roster_events: frozenset[str] = frozenset()
    if roster:
        model, paths, roster_issue = roster
        ranges = SourceRanges(artifact.sources[0])
        event_spans = {(ranges.span(event),) for event in model.events}
        roster_events = frozenset(
            member.to
            for path in paths
            if isinstance(guard := by_id[path.offence.condition.to], All)
            for member in guard.members
            if member.anchors in event_spans
        )
    reading_view, shared, case_ids = _share_conditions(
        reading_view, roots, by_id, sources, roster_events
    )
    if shared:
        reading_view = _share_case_wording(reading_view, sources)
    roster_interactions = {}
    if roster:
        scope = tuple(
            ranges.span(part)
            for part in (
                *model.basis,
                *(model.events[:1] if len(model.events) > 1 else ()),
            )
        )
        if scope:
            offences = {path.offence.id for path in paths}
            roles = {"when", "shared_case"} if model.event else {"then"}
            reading_view = replace(
                reading_view,
                edges=tuple(
                    replace(
                        edge,
                        label=edge.label if model.event else "then (alternative route)",
                        anchors=tuple(dict.fromkeys((*edge.anchors, *scope))),
                    )
                    if edge.ast_id in offences and edge.kind in roles
                    else edge
                    for edge in reading_view.edges
                ),
            )
        conviction_edges: list[GraphEdge] = []
        for path in paths:
            owned = {penalty.id for penalty in path.penalties}
            penalty_headings = {
                rule.id: group.node.id
                for group in shared
                if all(rule.id in owned for rule in group.rules)
                for rule in group.rules
            }
            targets = dict.fromkeys(
                penalty_headings.get(
                    penalty.id, case_ids.get(penalty.id, f"n_{penalty.id}")
                )
                for penalty in path.penalties
            )
            if model.conviction:
                for index, target in enumerate(targets, 1):
                    conviction_edges.append(
                        GraphEdge(
                            f"e_{path.offence.id}_conviction_{index}",
                            f"n_{path.offence.then.to}",
                            target,
                            path.offence.id,
                            "sentencing_context",
                            "on conviction for this offence",
                            (ranges.span(model.conviction),),
                        )
                    )
            if roster_issue and model.withheld_penalty:
                conviction_edges.append(
                    GraphEdge(
                        f"e_{path.offence.id}_penalty_unresolved",
                        f"n_{path.offence.then.to}",
                        f"n_{roster_issue.id}",
                        roster_issue.id,
                        "scope_note",
                        "shared penalty unresolved",
                        roster_issue.anchors,
                    )
                )
        if roster_issue and model.interaction:
            roster_interactions[roster_issue.id] = tuple(
                penalty.then.to for path in paths for penalty in path.penalties
            )
        reading_view = replace(
            reading_view, edges=(*reading_view.edges, *conviction_edges)
        )
    if graph.status == "partial":
        interactions = {
            issue: penalties
            for source in artifact.sources
            for issue, penalties in penalty_interaction_notes(artifact, source).items()
        }
        interactions.update(roster_interactions)
        notes = _scope_notes(
            reading_view, roots, sources, shared, case_ids, by_id, interactions
        )
        opening_penalties = {
            edge.target: wording
            for edge in notes
            if edge.label == "relationship unresolved"
            for anchor in edge.anchors
            if _PUNISHMENT.match(
                wording := sources[anchor.source_id][anchor.start : anchor.end].decode()
            )
        }
        reading_view = replace(
            reading_view,
            edges=(*reading_view.edges, *notes),
            nodes=tuple(
                replace(
                    node,
                    label="Opening punishment (relationship to later tiers unresolved): "
                    + " ".join(opening_penalties[node.id].split()),
                )
                if node.id in opening_penalties
                else node
                for node in reading_view.nodes
            ),
        )
        reading_view = _link_bracketed_scope(reading_view, roots, sources, by_id)
        reading_view = _show_unresolved_alternatives(reading_view, roots, sources)
        reading_view = _link_sentencing_context(reading_view, roots, by_id)
    reading_view = _show_numbered_powers(reading_view, by_id)
    reading_view = _label_dependencies(
        _share_local_citations(reading_view), by_id, sources
    )
    reading_view = _show_operative_scopes(reading_view, by_id, roots, sources)
    return _show_complete_wording(reading_view, by_id, sources, set(subjects))


def _show_numbered_powers(graph: DiagramGraph, by_id: dict[str, Node]) -> DiagramGraph:
    """Show a shared relief power on its eligible duties using the AST links."""
    qualified = [
        (node, by_id[node.modifiers[0].to])
        for node in by_id.values()
        if isinstance(node, Qualified) and len(node.modifiers) == 1
    ]
    if not any(isinstance(modifier, SubjectTo) for _, modifier in qualified):
        return graph
    cues = {
        Anchor(
            source_id=source.id,
            start=len(source.text[: scope.cue.start].encode()),
            end=len(source.text[: scope.cue.start + len(scope.cue.text)].encode()),
        )
        for source in graph.sources
        for scope in subsection_restrictions(numbered_parts(source)[1]).values()
        if scope.mode == "power"
    }
    redirects: dict[str, str] = {}
    hidden: set[str] = set()
    links = []
    available = {node.id for node in graph.nodes}
    for owner, modifier in qualified:
        if not isinstance(modifier, SubjectTo) or not cues.intersection(
            modifier.anchors
        ):
            continue
        reference = by_id[modifier.reference.to]
        if not isinstance(reference, Reference) or reference.target is None:
            continue
        power_node = by_id[reference.target.to]
        if isinstance(power_node, Conditional):
            power_node = by_id[power_node.then.to]
        if isinstance(power_node, Qualified):
            power_node = by_id[power_node.target.to]
        if not isinstance(power_node, Effect) or power_node.mode != "permit":
            continue
        wrapper, duty, power = (
            f"n_{owner.id}",
            f"n_{owner.target.to}",
            f"n_{power_node.id}",
        )
        if not {wrapper, duty, power, f"n_{reference.id}"} <= available:
            continue
        redirects[wrapper] = duty
        hidden.update((wrapper, f"n_{modifier.id}", f"n_{reference.id}"))
        links.append(
            GraphEdge(
                f"e_{reference.id}_1",
                power,
                duty,
                modifier.id,
                "scope",
                "may modify",
                tuple(dict.fromkeys((*reference.anchors, *modifier.reference.anchors))),
            )
        )
    if not links:
        return graph

    def endpoint(key: str) -> str:
        while key in redirects:
            key = redirects[key]
        return key

    power_citations = {
        (link.source, endpoint(link.target), anchor)
        for link in links
        for anchor in link.anchors
    }
    mirrored_refs = {
        f"n_{node.id}": endpoint(f"n_{node.target.to}")
        for node in by_id.values()
        if isinstance(node, Reference) and node.target is not None
    }
    hidden.update(
        edge.target
        for edge in graph.edges
        if edge.kind == "mentions"
        and (destination := mirrored_refs.get(edge.target)) is not None
        and all(
            (edge.source, destination, anchor) in power_citations
            for anchor in edge.anchors
        )
    )
    return replace(
        graph,
        roots=tuple(endpoint(root) for root in graph.roots),
        nodes=tuple(node for node in graph.nodes if node.id not in hidden),
        edges=tuple(
            replace(edge, source=endpoint(edge.source), target=endpoint(edge.target))
            for edge in (
                *(
                    edge
                    for edge in graph.edges
                    if edge.source not in hidden
                    and (edge.target not in hidden or edge.target in redirects)
                ),
                *links,
            )
        ),
    )


def _show_operative_scopes(
    graph: DiagramGraph,
    by_id: dict[str, Node],
    roots: tuple[Node, ...],
    raw: dict[str, bytes],
) -> DiagramGraph:
    nodes = {node.id: node for node in graph.nodes}
    edges = {edge.id: edge for edge in graph.edges}
    serial = count(1)

    def card(
        owner: GraphNode, kind: str, label: str, evidence: Anchor, link: str
    ) -> GraphNode:
        while True:
            suffix = next(serial)
            node_id, edge_id = f"n_operative_{suffix}", f"e_operative_{suffix}"
            if node_id not in nodes and edge_id not in edges:
                break
        result = GraphNode(node_id, owner.ast_id, kind, label, (evidence,))
        nodes[node_id] = result
        edges[edge_id] = GraphEdge(
            edge_id, owner.id, node_id, owner.ast_id, kind, link, (evidence,)
        )
        return result

    for source in graph.sources:
        if (
            len(roots) == 1
            and isinstance(rule := roots[0], Conditional)
            and isinstance(effect := by_id[rule.then.to], Effect)
            and effect.mode == "permit"
            and (frame := selection_rule(source))
            and (request := frame.request)
        ):
            ranges = SourceRanges(source)
            extent = ranges.span(frame.effect[0])
            if ranges.covers(effect.anchors, extent) and ranges.covers(
                rule.then.anchors, extent
            ):
                owner = nodes[f"n_{effect.id}"]
                nodes[owner.id] = replace(
                    owner,
                    label=f"PERMIT: {request.permission.text}",
                    anchors=(ranges.span(request.permission),),
                )
                if request.method:
                    card(
                        owner,
                        "request_detail",
                        request.method.text,
                        ranges.span(request.method),
                        "filing method",
                    )
                matter = ranges.span(request.matter)
                detail = card(
                    owner,
                    "request_detail",
                    request.matter.text,
                    matter,
                    "appeal terms" if request.appeal else "relief sought",
                )
                for key, edge in edges.items():
                    if (
                        edge.source == owner.id
                        and edge.kind == "mentions"
                        and all(contains(matter, anchor) for anchor in edge.anchors)
                    ):
                        edges[key] = replace(edge, source=detail.id)
        if (
            len(roots) == 1
            and isinstance(issue := roots[0], Issue)
            and (opening := roster_opening(source))
            and opening.inline
            and issue.reason == opening.inline.reason
        ):
            ranges = SourceRanges(source)
            if ranges.covers(issue.anchors, ranges.span(opening.body)):
                owner = nodes[f"n_{issue.id}"]
                for phrase, label in opening.withheld_wording():
                    card(
                        owner, "withheld_quote", phrase.text, ranges.span(phrase), label
                    )
        _, numbered = (
            numbered_parts(source)
            if any(isinstance(root, Issue) for root in roots)
            else ("", ())
        )
        if not numbered and not (
            OPERATIVE_CUE.search(source.text)
            or PARTIAL_DUTY_CUE.search(source.text)
            or (
                any(isinstance(root, Issue) for root in roots)
                and re.search(r"\bif\b", source.text, re.I)
                and re.search(r"\band\b", source.text, re.I)
                and re.search(r"\bor\b", source.text, re.I)
            )
        ):
            continue
        clauses = [
            clause
            for clause in source_clauses(source)
            if isinstance(
                clause,
                (LimitedPower, SplitDuties, PartialDuties, UnresolvedTrailingChoice),
            )
        ]
        if not clauses and not numbered:
            continue
        offsets = [0]
        for char in source.text:
            offsets.append(offsets[-1] + len(char.encode()))

        def span(part: Passage) -> Anchor:
            return Anchor(
                source_id=source.id,
                start=offsets[part.start],
                end=offsets[part.start + len(part.text)],
            )

        def covers(anchors: tuple[Anchor, ...], evidence: Anchor) -> bool:
            start = evidence.start
            for anchor in sorted(anchors, key=lambda item: item.start):
                if anchor.source_id != source.id or anchor.end <= start:
                    continue
                if (
                    anchor.start >= evidence.end
                    or raw[source.id][start : anchor.start].decode().strip()
                ):
                    return False
                start = max(start, anchor.end)
                if start >= evidence.end:
                    return True
            return False

        issues = {
            subsection.label: held[0]
            for subsection in numbered
            if len(
                held := [
                    node
                    for node in roots
                    if isinstance(node, Issue)
                    and covers(node.anchors, span(subsection.clause))
                    and all(
                        a.source_id == source.id
                        and span(subsection.region).start
                        <= a.start
                        < a.end
                        <= span(subsection.region).end
                        for a in node.anchors
                    )
                ]
            )
            == 1
        }
        for subsection in numbered:
            subsection_issue = issues.get(subsection.label)
            if subsection_issue is None:
                continue
            # An issue cannot own a semantic reference. Show its exact citation
            # as withheld context on that issue, with the same source bytes.
            cites = {
                ref.wording: "cites withheld subsection"
                for ref in subsection.references
                if ref.local_number in issues
            }
            if subsection.qualification:
                cites[subsection.qualification.cue] = "written qualification"
            for citation in subsection.overrides:
                cites[citation.wording] = "scope of override unresolved"
            issue_owner = nodes[f"n_{subsection_issue.id}"]
            for quote, label in cites.items():
                card(issue_owner, "withheld_quote", quote.text, span(quote), label)

        for clause in clauses:
            whole = span(clause.wording)
            if isinstance(clause, (PartialDuties, UnresolvedTrailingChoice)):
                context: tuple[tuple[Passage | None, str], ...]
                if isinstance(clause, PartialDuties):
                    withheld = span(clause.withheld)
                    reason = clause.reason
                    context = (
                        (clause.trigger, "opening condition"),
                        (clause.first, "withheld first statement"),
                        (clause.connective, "written connective"),
                        (clause.second, "withheld second statement"),
                        (clause.qualifier, "unresolved qualification"),
                    )
                else:
                    withheld = whole
                    quoted_statement = clause.wording.slice(
                        0, clause.condition.start - clause.wording.start
                    )
                    reason = "The wording uses both 'and' and 'or' without establishing which tests form an alternative."
                    context = (
                        (quoted_statement, "withheld statement"),
                        (clause.condition, "unresolved qualification"),
                    )
                matching_issues = [
                    node
                    for node in roots
                    if isinstance(node, Issue)
                    and covers(node.anchors, withheld)
                    and all(
                        a.source_id == source.id
                        and whole.start <= a.start < a.end <= whole.end
                        for a in node.anchors
                    )
                ]
                if len(matching_issues) != 1:
                    continue
                (issue,) = matching_issues
                issue_node = nodes[f"n_{issue.id}"]
                nodes[issue_node.id] = replace(
                    issue_node, label=issue.status.upper() + ": " + reason
                )
                # This context is a quotation under the warning, never an effect.
                for part, label in context:
                    if part is not None and covers(issue.anchors, span(part)):
                        card(issue_node, "withheld_quote", part.text, span(part), label)
                continue
            if isinstance(clause, LimitedPower):
                matching = [
                    nodes[f"n_{node.id}"]
                    for node in roots
                    if isinstance(node, Effect)
                    and node.mode == "permit"
                    and f"n_{node.id}" in nodes
                    and all(
                        covers(node.anchors, span(part)) for part in clause.evidence
                    )
                    and all(
                        a.source_id == source.id
                        and whole.start <= a.start < a.end <= whole.end
                        for a in node.anchors
                    )
                ]
                if len(matching) != 1:
                    continue
                (owner,) = matching
                grant = span(clause.grant)
                nodes[owner.id] = replace(
                    owner,
                    label="PERMIT: " + clause.grant.text,
                    anchors=tuple(dict.fromkeys((grant, *owner.anchors))),
                )
                card(
                    owner,
                    "power_approval",
                    clause.approval.text,
                    span(clause.approval),
                    "approval",
                )
                card(
                    owner,
                    "power_instrument",
                    clause.instrument.text,
                    span(clause.instrument),
                    "instrument",
                )
                options = card(
                    owner,
                    "power_choice",
                    "Alternative actions",
                    span(clause.choice),
                    "actions",
                )
                for option in clause.options:
                    card(options, "power_option", option.text, span(option), "option")
                if clause.limits:
                    card(
                        owner,
                        "power_limit",
                        clause.limits.text,
                        span(clause.limits),
                        "limits every option",
                    )
                continue

            # Older replay artifacts can cite words from the preceding duty
            # when attempting to recover the implicit actor of the second.
            common, actor, first, second, exception = map(
                span,
                (
                    clause.trigger,
                    clause.actor,
                    clause.first,
                    clause.second,
                    clause.proviso,
                ),
            )
            guarded = [
                by_id[node.then.to]
                for node in roots
                if isinstance(node, Conditional)
                and node.otherwise is None
                and isinstance(test := by_id[node.condition.to], Atom)
                and covers(test.anchors, common)
                and all(
                    a.source_id == source.id
                    and common.start <= a.start < a.end <= common.end
                    for a in test.anchors
                )
            ]
            if not any(
                isinstance(node, Effect) and covers(node.anchors, first)
                for node in guarded
            ):
                continue
            for qualified in guarded:
                if not isinstance(qualified, Qualified) or not covers(
                    qualified.target.anchors, second
                ):
                    continue
                effect = by_id[qualified.target.to]
                if not (
                    isinstance(effect, Effect)
                    and effect.mode == "require"
                    and (display := nodes.get(f"n_{effect.id}"))
                    and covers(effect.anchors, second)
                    and any(
                        isinstance(modifier := by_id[link.to], ExceptionModifier)
                        and covers(modifier.anchors, exception)
                        for link in qualified.modifiers
                    )
                ):
                    continue
                shared = tuple(
                    anchor
                    for anchor in display.anchors
                    if anchor.source_id == source.id
                    and first.start <= anchor.start < first.end
                    and anchor.end > actor.end
                )
                if not shared or not all(
                    a.source_id == source.id
                    and (
                        first.start <= a.start < a.end <= first.end
                        or second.start <= a.start < a.end <= whole.end
                    )
                    for a in effect.anchors
                ):
                    continue
                wording = (
                    (actor, second)
                    if clause.inherits_actor and covers(shared, actor)
                    else (second,)
                )
                nodes[display.id] = replace(
                    display,
                    label="REQUIRE: "
                    + " … ".join(source.recover_text(a) for a in wording),
                    anchors=tuple(dict.fromkeys((second, *display.anchors))),
                )
    return replace(graph, nodes=tuple(nodes.values()), edges=tuple(edges.values()))


def _wording_cards(
    anchors: tuple[Anchor, ...], sources: dict[str, bytes], limit: int
) -> list[tuple[Anchor, str]]:
    chunks: list[tuple[Anchor, str]] = []
    for anchor in anchors:
        text = sources[anchor.source_id][anchor.start : anchor.end].decode()
        offset = anchor.start
        while text:
            if len(chunks) == limit:
                return []
            stop = min(len(text), _CASE_LABEL_LIMIT)
            if stop < len(text) and not text[stop].isspace():
                stop = text.rfind(" ", 0, stop) + 1 or stop
            section, text = text[:stop], text[stop:]
            start = offset + len(
                section[: len(section) - len(section.lstrip())].encode()
            )
            end = offset + len(section.rstrip().encode())
            offset += len(section.encode())
            if start < end:
                chunks.append(
                    (
                        Anchor(source_id=anchor.source_id, start=start, end=end),
                        section.strip(),
                    )
                )
    return chunks


def _show_complete_wording(
    graph: DiagramGraph,
    by_id: dict[str, Node],
    sources: dict[str, bytes],
    scoped: set[str],
) -> DiagramGraph:
    ids = {node.id for node in graph.nodes} | {edge.id for edge in graph.edges}
    nodes = []
    edges = list(graph.edges)
    serial = count(1)
    budget = _WORDING_CARDS_TOTAL
    for node in graph.nodes:
        original = by_id[node.ast_id]
        if (
            node.kind == "effect"
            and isinstance(original, Effect)
            and node.ast_id not in scoped
        ):
            mode = f"{original.mode.upper()}: "
            candidate = node.label in {
                _label(original, sources),
                _source_caption(original.mode, original.anchors, sources),
            } and not _compound_lower(
                original.mode, _caption_parts(original.anchors, sources)
            )
        elif node.kind == "atom" and isinstance(original, Atom):
            mode = ""
            candidate = node.label in {
                _label(original, sources),
                _label(original, sources, _CASE_LABEL_LIMIT),
            }
        elif node.kind == "definition" and isinstance(original, Definition):
            mode, candidate = "", node.label == _label(original, sources)
        elif node.kind in {
            "power_approval",
            "power_instrument",
            "power_option",
            "power_limit",
            "request_detail",
            "withheld_quote",
        }:
            mode, candidate = "", True
        else:
            nodes.append(node)
            continue
        if not candidate:
            nodes.append(node)
            continue
        evidence = node.anchors
        complete = mode + " … ".join(
            sources[a.source_id][a.start : a.end].decode() for a in evidence
        )
        if mode and len(complete) > _LABEL_LIMIT and len(evidence) > 1:
            # Adjacent excerpts with only intervening whitespace can read
            # continuously without an artificial ellipsis.
            first = evidence[0]
            parts = [sources[first.source_id][first.start : first.end].decode()]
            for left, right in pairwise(evidence):
                separator = (
                    " "
                    if left.source_id == right.source_id
                    and left.end <= right.start
                    and not sources[left.source_id][left.end : right.start]
                    .decode()
                    .strip()
                    else " … "
                )
                parts.extend(
                    (
                        separator,
                        sources[right.source_id][right.start : right.end].decode(),
                    )
                )
            complete = mode + "".join(parts)
        if isinstance(original, Definition) and node.kind == "definition":
            # a cut meaning can drop the condition that limits the definition
            evidence = original.meaning
            meaning = " … ".join(
                sources[a.source_id][a.start : a.end].decode() for a in evidence
            )
            complete = _label(original, sources, 1 << 30)
            mode = complete.removesuffix(meaning).rstrip() + ": "
        if len(complete) <= _CASE_LABEL_LIMIT:
            nodes.append(
                replace(node, label=complete, wrap=len(complete) > _LABEL_LIMIT)
            )
            continue
        chunks = _wording_cards(evidence, sources, min(budget, _WORDING_CARDS_PER_NODE))
        if not chunks:
            nodes.append(
                replace(node, label=mode + "Read the full wording in source evidence")
            )
            continue
        nodes.append(replace(node, label=mode + "Full wording shown below"))
        budget -= len(chunks)
        for anchor, text in chunks:
            while True:
                suffix = next(serial)
                node_id, edge_id = f"n_wording_{suffix}", f"e_wording_{suffix}"
                if node_id not in ids and edge_id not in ids:
                    break
            nodes.append(
                GraphNode(node_id, node.ast_id, "wording", text, (anchor,), wrap=True)
            )
            edges.append(
                GraphEdge(
                    edge_id,
                    node.id,
                    node_id,
                    node.ast_id,
                    "wording",
                    "wording",
                    (anchor,),
                )
            )
    return replace(graph, nodes=tuple(nodes), edges=tuple(edges))


def _shared_opening(options: list[_PermitOption]) -> tuple[Anchor, ...]:
    opening = []
    # Leave one span for the individual subject even if its full text is shared.
    for aligned in zip(
        *(option.owner.anchors[:-1] for option in options), strict=False
    ):
        if any(anchor != aligned[0] for anchor in aligned[1:]):
            break
        opening.append(aligned[0])
    return tuple(opening)


def _caption_parts(anchors: tuple[Anchor, ...], sources: dict[str, bytes]) -> list[str]:
    return [
        " ".join(sources[anchor.source_id][anchor.start : anchor.end].decode().split())
        for anchor in anchors
    ]


def _compound_lower(mode: str, parts: list[str]) -> re.Match[str] | None:
    if (
        mode == "permit"
        and len(parts) == 4
        and re.search(r"\bmay compound\b", parts[0], re.I)
    ):
        return re.search(
            r"\bnot exceeding the lower of(?= the following:$)", parts[1], re.I
        )
    return None


def _source_caption(
    mode: str, anchors: tuple[Anchor, ...], sources: dict[str, bytes]
) -> str:
    parts = _caption_parts(anchors, sources)
    if lower := _compound_lower(mode, parts):
        # The suspect's description is already a condition in the diagram.
        caption = f"PERMIT: {parts[0]} … {lower[0]} {parts[2]} and {parts[3]}"
        if len(caption) <= _CASE_LABEL_LIMIT:
            return caption
        parts[1] = lower[0]
    prefix = f"{mode.upper()}: " if mode else ""
    separator = " … "
    if len(anchors) == 3 and actor_restriction_anchor(
        anchors[0], anchors[1], sources[anchors[0].source_id]
    ):
        caption = prefix + separator.join(parts)
        if len(caption) <= _CASE_LABEL_LIMIT:
            return caption
        if len(prefix + separator.join(parts[:2])) > _CASE_LABEL_LIMIT - 48:
            caption = prefix + separator.join(("[actor in source]", *parts[1:]))
        return (
            caption
            if len(caption) <= _CASE_LABEL_LIMIT
            else caption[: _CASE_LABEL_LIMIT - 1].rsplit(" ", 1)[0] + "…"
        )
    if len(parts) == 2 and (power := restricted_power(parts[0])):
        # A clipped actor can make a duty look universal. Keep the qualification visible.
        caption = prefix + separator.join(parts)
        if (
            len(caption) > _CASE_LABEL_LIMIT
            and len(prefix + parts[0] + separator) > _CASE_LABEL_LIMIT - 48
        ):
            predicate = parts[0][power.start("modal") :]
            caption = (
                f"{prefix}[qualified actor in source] {predicate}{separator}{parts[1]}"
            )
        if len(caption) <= _CASE_LABEL_LIMIT:
            return caption
        return caption[: _CASE_LABEL_LIMIT - 1].rsplit(" ", 1)[0] + "…"
    room = _LABEL_LIMIT - len(prefix) - len(separator) * (len(parts) - 1)
    if room < len(parts):
        return (prefix + separator.join(parts))[: _LABEL_LIMIT - 1] + "…"
    # Keep the final subject intact where the earlier fragments can still provide context.
    last = len(parts) - 1
    indices = sorted(range(len(parts)), key=lambda idx: len(parts[idx]))
    if last and len(parts[last]) + sum(min(len(p), 24) for p in parts[:last]) <= room:
        room -= len(parts[last])
        indices.remove(last)
    remaining = len(indices)
    for index in indices:
        part = parts[index]
        cap = room // remaining
        if len(part) > cap:
            # Joining the two ends of a source span can hide a negation or qualification.
            marker = "…" if index == last else ""
            end = cap - len(marker)
            head = part[:end]
            if part[end] != " ":
                head = head.rpartition(" ")[0] or head
            parts[index] = head.rstrip() + marker
        room -= len(parts[index])
        remaining -= 1
    return prefix + separator.join(parts)


def _label(node: Node, sources: dict[str, bytes], limit: int = _LABEL_LIMIT) -> str:
    def excerpt(anchors: tuple[Anchor, ...]) -> str:
        return " … ".join(
            sources[a.source_id][a.start : a.end].decode("utf-8") for a in anchors
        )

    match node:
        case TemporalModifier():
            label = f"TIMING: {excerpt(node.anchors)}"
        case Atom():
            label = excerpt(node.anchors)
        case Effect(mode=mode):
            label = f"{mode.upper()}: {excerpt(node.anchors)}"
        case SanctionGroup(mode=mode):
            label = {
                "one_of": "ONE OPTION",
                "all_of": "APPLY TOGETHER",
                "one_or_more": "ONE OR ANY COMBINATION",
            }[mode]
            scope = node.anchors[0]
            first = node.members[0].anchors[0]
            lead = sources[scope.source_id][scope.start : first.start].decode()
            if sanction_liability_lead(lead):
                label = f"LIABILITY: {label}"
        case Definition(mode=mode):
            label = f"{excerpt(node.term)} {mode} {excerpt(node.meaning)}"
        case Reference(resolution=resolution):
            text = excerpt(node.anchors)
            label = (
                text
                if resolution == "local"
                else f"{resolution.replace('_', ' ')}: {text}"
            )
        case Issue(status=status, reason=reason):
            label = f"{status.upper()}: {reason}"
        case _:
            label = (
                "IF"
                if node.kind == "conditional"
                else node.kind.replace("_", " ").upper()
            )
    # Only display labels are shortened. The source map retains all evidence.
    return label if len(label) <= limit else label[: limit - 1] + "…"


def source_map(graph: DiagramGraph) -> dict[str, object]:
    return {
        "schema_version": "yuho.source-map/v1",
        "status": graph.status,
        "roots": graph.roots,
        "sources": [
            source.model_dump(mode="json", exclude={"text"}) for source in graph.sources
        ],
        "nodes": [
            {
                "id": n.id,
                "ast_id": n.ast_id,
                "kind": n.kind,
                "label": n.label,
                "anchors": [a.model_dump(mode="json") for a in n.anchors],
            }
            for n in graph.nodes
        ],
        "edges": [
            {
                "id": e.id,
                "ast_id": e.ast_id,
                "source": e.source,
                "target": e.target,
                "kind": e.kind,
                "anchors": [a.model_dump(mode="json") for a in e.anchors],
            }
            for e in graph.edges
        ],
    }
