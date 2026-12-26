"""The decision rules of docs/specification.md, written out as plainly as possible.

This is the definition the evaluator is held to. It keeps no trace, asks no questions and
caches nothing: it only says what the outcome is.
"""

from collections.abc import Mapping

from yuho.lang.evaluate import is_offence
from yuho.lang.tree import Element, Member, Ref, Statute, elements_of

Truth = bool | None
Key = tuple[str, str]
Act = Mapping[str, Statute]
HOLDS = {"applies", "breached", "complied"}


def k_not(value: Truth) -> Truth:
    return None if value is None else not value


def k_and(values: list[Truth]) -> Truth:
    return False if False in values else None if None in values else True


def k_or(values: list[Truth]) -> Truth:
    return True if True in values else None if None in values else False


def built_on(act: Act, section: str, target: str) -> bool:
    """Whether a provision is the target, or refers to it without `not` or `breach`."""
    if section == target:
        return True
    return any(
        built_on(act, ref.section, target)
        for element in elements_of(act[section].elements)
        for ref in element.refers
        if ref.section in act and not ref.negated and not ref.breach
    )


def provision(
    act: Act, section: str, facts: Mapping[Key, bool], charge: str | None = None
) -> tuple[str, dict[str, Truth]]:
    """A provision's outcome before any general exception, and the value of each named part.

    `charge` is the offence charged, while a general exception is being weighed for it.
    """
    statute = act[section]
    values: dict[str, Truth] = {}

    def refers(ref: Ref) -> Truth:
        target = act[ref.section]
        asks_charge = (
            charge is not None
            and statute.kind == "general_exception"
            and is_offence(target)
            and not ref.breach
            and ref.name is None
        )
        if asks_charge:  # "except murder": is murder what is charged
            value: Truth = built_on(act, str(charge), ref.section)
        else:
            outcome, parts = provision(act, ref.section, facts, charge)
            if ref.breach:
                unknown = outcome in {"applies", "undetermined"}
                value = True if outcome == "breached" else None if unknown else False
            else:
                value = None if outcome == "undetermined" else outcome in HOLDS
                if ref.name is not None:
                    value = k_and([value, parts.get(ref.name)])
        return k_not(value) if ref.negated else value

    def member(node: Member) -> Truth:
        if isinstance(node, Element):
            value = facts.get((section, node.name))
            if (
                value is None
                and node.refers
                and all(r.section in act for r in node.refers)
            ):
                value = k_or([refers(ref) for ref in node.refers])
            values[node.name] = value
            return value
        parts = [member(inner) for inner in node.members]
        value = k_or(parts) if node.combinator == "any_of" else k_and(parts)
        if node.name:
            values[node.name] = value
        return value

    met = k_and([member(node) for node in statute.elements])
    excepted = contested = False
    for exception in statute.exceptions:
        own = (
            k_and([member(node) for node in exception.members])
            if exception.members
            else None
        )
        if (section, exception.label) in facts:
            own = facts[section, exception.label]
        value = own
        if (
            exception.unless and own is not False
        ):  # the proviso takes the exception away
            value = k_and(
                [own, k_not(k_and([member(node) for node in exception.unless]))]
            )
        values[exception.label] = value
        names = {exception.label, *(e.name for e in elements_of(exception.trees))}
        raised = own is True or any((section, name) in facts for name in names)
        excepted |= value is True
        contested |= value is None and raised
    if met is False:
        return "does_not_apply", values
    if excepted:
        return "excepted", values
    if met is None or contested:
        return "undetermined", values
    duties = []
    for effect in statute.effects:
        if effect.force in {"obligation", "prohibition"}:
            done = facts.get((section, effect.name))
            values[effect.name] = done
            kept = None if done is None else done == (effect.force == "obligation")
            duties.append(kept)
    if False in duties:
        return "breached", values
    return ("complied" if duties and None not in duties else "applies"), values


def outcome(
    act: Act,
    section: str,
    facts: Mapping[Key, bool],
    weigh: frozenset[str] = frozenset(),
) -> str:
    """The outcome of the provision charged: its own, then the Act's general exceptions."""
    own, _ = provision(act, section, facts)
    if not is_offence(act[section]) or own not in HOLDS | {"undetermined"}:
        return own
    weighed = [
        provision(act, number, facts, section)[0]
        for number, other in act.items()
        if other.kind == "general_exception"
        and (number in weigh or any(key[0] == number for key in facts))
    ]
    if "applies" in weighed:
        return "excepted"
    return "undetermined" if "undetermined" in weighed else own
