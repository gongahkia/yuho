from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field

from .source import Anchor, Identifier, Record, Source

SchemaVersion = Literal[
    "yuho.semantic-ast/v1", "yuho.semantic-ast/v13", "yuho.semantic-ast/v17"
]
SCHEMA_VERSION: Literal["yuho.semantic-ast/v1"] = "yuho.semantic-ast/v1"
LEGACY_ENRICHED_SCHEMA_VERSION: Literal["yuho.semantic-ast/v2"] = "yuho.semantic-ast/v2"
ENRICHED_SCHEMA_VERSION: Literal["yuho.semantic-ast/v3"] = "yuho.semantic-ast/v3"
EXTENDED_ENRICHED_SCHEMA_VERSION: Literal["yuho.semantic-ast/v4"] = (
    "yuho.semantic-ast/v4"
)
SCOPED_ENRICHED_SCHEMA_VERSION: Literal["yuho.semantic-ast/v5"] = "yuho.semantic-ast/v5"
ALTERNATIVE_ENRICHED_SCHEMA_VERSION: Literal["yuho.semantic-ast/v6"] = (
    "yuho.semantic-ast/v6"
)
BRANCHED_ENRICHED_SCHEMA_VERSION: Literal["yuho.semantic-ast/v7"] = (
    "yuho.semantic-ast/v7"
)
LETTERED_ENRICHED_SCHEMA_VERSION: Literal["yuho.semantic-ast/v8"] = (
    "yuho.semantic-ast/v8"
)
INTERRUPTED_ENRICHED_SCHEMA_VERSION: Literal["yuho.semantic-ast/v9"] = (
    "yuho.semantic-ast/v9"
)
INLINE_SANCTION_SCHEMA_VERSION: Literal["yuho.semantic-ast/v10"] = (
    "yuho.semantic-ast/v10"
)
CONDITIONAL_LIST_SANCTION_SCHEMA_VERSION: Literal["yuho.semantic-ast/v11"] = (
    "yuho.semantic-ast/v11"
)
STATUTORY_PENALTY_SCHEMA_VERSION: Literal["yuho.semantic-ast/v12"] = (
    "yuho.semantic-ast/v12"
)
SANCTION_GROUP_SCHEMA_VERSION: Literal["yuho.semantic-ast/v13"] = (
    "yuho.semantic-ast/v13"
)
ENRICHED_SANCTION_GROUP_SCHEMA_VERSION: Literal["yuho.semantic-ast/v14"] = (
    "yuho.semantic-ast/v14"
)
SHARED_CANING_SCHEMA_VERSION: Literal["yuho.semantic-ast/v15"] = "yuho.semantic-ast/v15"
CANING_SENTENCE_SCHEMA_VERSION: Literal["yuho.semantic-ast/v16"] = (
    "yuho.semantic-ast/v16"
)
TEMPORAL_SCHEMA_VERSION: Literal["yuho.semantic-ast/v17"] = "yuho.semantic-ast/v17"
ENRICHED_TEMPORAL_SCHEMA_VERSION: Literal["yuho.semantic-ast/v18"] = (
    "yuho.semantic-ast/v18"
)
Interpretation = Literal["interpreted", "partial", "ambiguous", "unsupported"]
Mode = Literal["require", "prohibit", "permit", "state"]


class Link(Record):
    to: Identifier
    anchors: tuple[Anchor, ...]


class LocatedNode(Record):
    id: Identifier
    anchors: tuple[Anchor, ...]


class Atom(LocatedNode):
    kind: Literal["atom"]
    references: tuple[Link, ...] = ()


class All(LocatedNode):
    kind: Literal["all"]
    members: tuple[Link, ...]


class Any(LocatedNode):
    kind: Literal["any"]
    members: tuple[Link, ...]


class Not(LocatedNode):
    kind: Literal["not"]
    operand: Link


class Effect(LocatedNode):
    kind: Literal["effect"]
    mode: Mode
    references: tuple[Link, ...] = ()


SanctionGroupMode = Literal["one_of", "all_of", "one_or_more"]


class SanctionGroup(LocatedNode):
    kind: Literal["sanction_group"]
    mode: SanctionGroupMode
    members: tuple[Link, ...]


class Conditional(LocatedNode):
    kind: Literal["conditional"]
    condition: Link
    then: Link
    otherwise: Link | None = None


class Qualified(LocatedNode):
    kind: Literal["qualified"]
    target: Link
    modifiers: tuple[Link, ...]


class Definition(LocatedNode):
    kind: Literal["definition"]
    mode: Literal["means", "includes", "excludes"]
    term: tuple[Anchor, ...]
    meaning: tuple[Anchor, ...]
    references: tuple[Link, ...] = ()


class ExceptionModifier(LocatedNode):
    kind: Literal["exception"]
    condition: Link
    target: Link


TemporalRelation = Literal[
    "before", "after", "within", "by", "until", "during", "no_later_than"
]


class TemporalModifier(LocatedNode):
    kind: Literal["temporal"]
    relation: TemporalRelation
    event: Link


class SubjectTo(LocatedNode):
    kind: Literal["subject_to"]
    reference: Link


class Reference(LocatedNode):
    kind: Literal["reference"]
    resolution: Literal["local", "outside_selection", "unresolved"]
    target: Link | None = None


class Issue(LocatedNode):
    kind: Literal["issue"]
    status: Literal["ambiguous", "unsupported"]
    reason: Annotated[str, Field(min_length=1, max_length=240)]


Node = Annotated[
    Atom
    | All
    | Any
    | Not
    | Effect
    | SanctionGroup
    | Conditional
    | Qualified
    | Definition
    | ExceptionModifier
    | TemporalModifier
    | SubjectTo
    | Reference
    | Issue,
    Field(discriminator="kind"),
]


class Artifact(Record):
    schema_version: SchemaVersion
    sources: tuple[Source, ...]
    status: Interpretation
    roots: tuple[Identifier, ...]
    nodes: tuple[Node, ...]


DurationUnit = Literal["minute", "hour", "day", "week", "month", "year"]
QuantityUnit = Literal[
    "number",
    "person",
    "dollar",
    "minute",
    "hour",
    "day",
    "week",
    "month",
    "year",
    "stroke",
]
Comparison = Literal["gt", "ge", "lt", "le", "eq"]
UnitQualifier = Literal["business", "working", "calendar", "consecutive", "continuous"]
WindowWording = Literal["in", "per", "continuous"]
Magnitude = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=9)]


class TimeWindow(Record):
    value: Magnitude
    unit: DurationUnit
    wording: WindowWording
    anchor: Anchor


class Quantity(Record):
    owner: Identifier
    anchor: Anchor
    value: Magnitude
    unit: QuantityUnit
    comparison: Comparison | None = None
    unit_qualifier: UnitQualifier | None = None
    period: TimeWindow | None = None


class Sanction(Record):
    kind: Literal["fine", "imprisonment", "caning"]
    anchor: Anchor
    quantity_anchor: Anchor | None = None
    life: bool = False


class ConditionalSanction(Sanction):
    condition_anchor: Anchor


class Penalty(Record):
    owner: Identifier
    anchor: Anchor
    choice: Literal["single", "both_required", "one_or_both", "one_of"]
    sanctions: tuple[ConditionalSanction | Sanction, ...] = Field(
        min_length=1, max_length=2
    )


class EnrichedArtifact(Record):
    schema_version: Literal[
        "yuho.semantic-ast/v2",
        "yuho.semantic-ast/v3",
        "yuho.semantic-ast/v4",
        "yuho.semantic-ast/v5",
        "yuho.semantic-ast/v6",
        "yuho.semantic-ast/v7",
        "yuho.semantic-ast/v8",
        "yuho.semantic-ast/v9",
        "yuho.semantic-ast/v10",
        "yuho.semantic-ast/v11",
        "yuho.semantic-ast/v12",
        "yuho.semantic-ast/v14",
        "yuho.semantic-ast/v15",
        "yuho.semantic-ast/v16",
        "yuho.semantic-ast/v18",
    ]
    sources: tuple[Source, ...]
    status: Interpretation
    roots: tuple[Identifier, ...]
    nodes: tuple[Node, ...]
    quantities: tuple[Quantity, ...] = Field(max_length=2048)
    penalties: tuple[Penalty, ...] = Field(max_length=2048)


TESTS = (Atom, All, Any, Not)
STATEMENTS = (Effect, SanctionGroup, Conditional, Qualified, Definition)


def containment(node: Node) -> tuple[tuple[str, Link], ...]:
    match node:
        case (
            Atom(references=refs)
            | Effect(references=refs)
            | Definition(references=refs)
        ):
            return tuple(("mentions", ref) for ref in refs)
        case All(members=members) | Any(members=members):
            return tuple(("member", member) for member in members)
        case SanctionGroup(members=members):
            return tuple(("sanction", member) for member in members)
        case Not(operand=operand):
            return (("operand", operand),)
        case Conditional(condition=condition, then=then, otherwise=otherwise):
            base = (("when", condition), ("then", then))
            return base if otherwise is None else (*base, ("otherwise", otherwise))
        case Qualified(target=target, modifiers=modifiers):
            return (
                ("qualifies", target),
                *(("modifier", modifier) for modifier in modifiers),
            )
        case ExceptionModifier(condition=condition):
            return (("exception_when", condition),)
        case TemporalModifier(event=event):
            return (("temporal_event", event),)
        case SubjectTo(reference=reference):
            return (("subject_to", reference),)
        case _:
            return ()


def cross_links(node: Node) -> tuple[tuple[str, Link], ...]:
    match node:
        case ExceptionModifier(target=target):
            return (("exception_to", target),)
        case Reference(target=target) if target is not None:
            return (("refers_to", target),)
        case _:
            return ()
