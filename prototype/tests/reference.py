"""The decision rules of docs/specification.md, written out as plainly as possible.

This is the definition the evaluator is held to. It keeps no trace, asks no questions and
caches nothing: it only says what the outcome is.
"""

from collections.abc import Mapping

from yuho.lang.evaluate import Case, is_offence
from yuho.lang.tree import (
    ANY_OFFENCE,
    Element,
    Member,
    Ref,
    Statute,
    elements_of,
    groups_of,
    punishments_of,
)

Truth = bool | None
Key = tuple[str, str]
Act = Mapping[str, Statute]
HOLDS = {"applies", "breached", "complied"}
NOBODY = Case()
LOOP = (
    object()
)  # a reference that cannot be followed: nobody fills the role, or it comes back


def k_not(value: Truth) -> Truth:
    return None if value is None else not value


def k_and(values: list[Truth]) -> Truth:
    return False if False in values else None if None in values else True


def k_or(values: list[Truth]) -> Truth:
    return True if True in values else None if None in values else False


def broken(statute: Statute, outcome: str, parts: Mapping[str, Truth], name) -> Truth:
    """Whether a duty of the provision is broken; with a name, that duty and no other."""
    if name is None:
        unknown = outcome in {"applies", "undetermined"}
        return True if outcome == "breached" else None if unknown else False
    if outcome not in HOLDS:
        return None if outcome == "undetermined" else False  # no duty arises
    force = next(e.force for e in statute.effects if e.name == name)
    done = parts.get(name)
    return None if done is None else done != (force == "obligation")


def built_on(act: Act, section: str, target: str) -> bool:
    """Whether a provision is the target, or refers to it without `not` or `breach`."""
    if section == target:
        return True
    return any(
        built_on(act, ref.section, target)
        for element in elements_of(act[section].elements)
        for ref in element.refers
        if ref.section in act
        and not element.includes
        and not ref.negated
        and not ref.breach
        and not ref.part
        and not ref.of
    )


def provision(
    act: Act,
    section: str,
    unnamed: Mapping[Key, bool],
    charge: str | None = None,
    case: Case = NOBODY,
    who: str = "",
    path: tuple[tuple[str, str], ...] = (),
) -> tuple[str, dict[str, Truth]]:
    """A provision's outcome before any general exception, and the value of each named part.

    `charge` is the offence charged, while a general exception is being weighed for it.
    `unnamed` are the facts of the unnamed person, `case` everyone else's, and `who` the
    person this is decided for. `path` is what is being decided, outermost first.
    """
    statute = act[section]
    facts = unnamed if not who else case.people.get(who, {})
    values: dict[str, Truth] = {}
    here = (*path, (who, section))

    def theirs(ref: Ref):
        """A provision decided for whoever fills a role, on that person's facts."""
        them = case.roles.get((who, section, str(ref.of)))
        if them is None:
            return LOOP
        if (
            ref.section == ANY_OFFENCE
        ):  # any offence of the Act; one being decided is unknown
            found: list[Truth] = []
            for number, other in act.items():
                if is_offence(other) and (them, number) not in here:
                    made = provision(act, number, unnamed, None, case, them, here)[0]
                    found.append(None if made == "undetermined" else made in HOLDS)
                elif is_offence(other):
                    found.append(None)
            value = k_or(found)
        elif (them, ref.section) in here:
            return LOOP
        else:
            made, parts = provision(act, ref.section, unnamed, None, case, them, here)
            if ref.part:
                value = parts.get(ref.name)
            elif ref.breach:
                value = broken(act[ref.section], made, parts, ref.name)
            else:
                value = None if made == "undetermined" else made in HOLDS
                if ref.name is not None:
                    value = k_and([value, parts.get(ref.name)])
        return k_not(value) if ref.negated else value

    def refers(ref: Ref):
        if ref.of:
            return theirs(ref)
        target = act[ref.section]
        if ref.part and ref.section == section:  # a part of this very provision
            trees = (
                *statute.elements,
                *(m for e in statute.exceptions for m in e.trees),
            )
            nodes = [*elements_of(trees), *groups_of(trees)]
            value = member(next(n for n in nodes if n.name == ref.name), False)
            return k_not(value) if ref.negated else value
        looped = (who, ref.section) in here  # reached again through someone else
        if ref.part and looped:
            return LOOP
        if ref.part:  # the named part alone, whatever becomes of the provision
            found = provision(act, ref.section, unnamed, charge, case, who, here)
            value = found[1].get(ref.name)
            return k_not(value) if ref.negated else value
        asks_charge = (
            charge is not None
            and statute.kind == "general_exception"
            and is_offence(target)
            and not ref.breach
            and ref.name is None
        )
        if asks_charge:  # "except murder": is murder what is charged
            value: Truth = built_on(act, str(charge), ref.section)
        elif looped:
            return LOOP
        else:
            outcome, parts = provision(
                act, ref.section, unnamed, charge, case, who, here
            )
            if ref.breach:
                value = broken(target, outcome, parts, ref.name)
            else:
                value = None if outcome == "undetermined" else outcome in HOLDS
                if ref.name is not None:
                    value = k_and([value, parts.get(ref.name)])
        return k_not(value) if ref.negated else value

    def member(node: Member, keep: bool = True) -> Truth:
        if isinstance(node, Element):
            value = facts.get((section, node.name))
            known = [r.section in (*act, ANY_OFFENCE) for r in node.refers]
            if value is None and True in known:  # one not encoded is unknown
                found = [
                    refers(ref) if there else None
                    for ref, there in zip(node.refers, known, strict=True)
                ]
                join = k_and if node.joined == "and" else k_or
                value = None if LOOP in found else join(found)
                if node.includes and value is not True:
                    value = None  # `includes` can show the condition, never rule it out
            if keep:
                values[node.name] = value
            return value
        parts = [member(inner, keep) for inner in node.members]
        value = k_or(parts) if node.combinator == "any_of" else k_and(parts)
        if node.name and keep:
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
        lost = (
            k_and([member(node) for node in exception.unless])
            if exception.unless
            else False
        )  # its parts are valued whatever becomes of the exception
        if own is not False:  # the proviso takes the exception away
            value = k_and([own, k_not(lost)])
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


def penalties(
    act: Act,
    section: str,
    unnamed: Mapping[Key, bool],
    weigh: frozenset[str] = frozenset(),
    case: Case = NOBODY,
    who: str = "",
) -> list[tuple[int, Truth]]:
    """The penalty blocks that follow, by position: so, or unknown while what selects it is.

    A factor is a fact that grades the penalty. It is no part of the outcome.
    """
    if outcome(act, section, unnamed, weigh, case, who) not in HOLDS:
        return []
    return _blocks(act, section, unnamed, case, who, ())


def taken(
    act: Act,
    section: str,
    unnamed: Mapping[Key, bool],
    weigh: frozenset[str] = frozenset(),
    case: Case = NOBODY,
    who: str = "",
) -> list[tuple[str, int, Truth]]:
    """Penalties taken from another person's offences: the offence, its block, so or unknown.

    Where a penalty that follows holds `refers offence of role`, every offence that has
    effect for whoever fills the role lends its penalties.
    """
    found: list[tuple[str, int, Truth]] = []
    for position, follows in penalties(act, section, unnamed, weigh, case, who):
        found += _lent(act, section, position, follows, unnamed, case, who, ())
    return found


def _lent(act, section, position, follows, unnamed, case, who, path):
    """What one penalty block takes from the offences of the people its roles name."""
    here = (*path, (who, section))
    found: list[tuple[str, int, Truth]] = []
    for punishment in punishments_of(act[section].penalties[position].members):
        them = case.roles.get((who, section, str(punishment.of)))
        if not punishment.of or them is None:
            continue
        for number, other in act.items():
            if not is_offence(other) or (them, number) in here:
                continue  # one that is still being decided lends nothing
            if provision(act, number, unnamed, None, case, them, here)[0] not in HOLDS:
                continue
            for block, chosen in _blocks(act, number, unnamed, case, them, here):
                found.append((number, block, k_and([follows, chosen])))
                more = _lent(act, number, block, chosen, unnamed, case, them, here)
                found += [(n, b, k_and([follows, v])) for n, b, v in more]
    return found


def _blocks(act, section, unnamed, case, who, path) -> list[tuple[int, Truth]]:
    """The penalty blocks of a provision that has effect, each so or unknown."""
    statute = act[section]
    facts = unnamed if not who else case.people.get(who, {})
    values = dict(provision(act, section, unnamed, None, case, who, path)[1])
    for factor in statute.factors:
        values[factor.name] = facts.get((section, factor.name))

    def when(
        penalty,
    ) -> Truth:  # every selector holds; a selector holds if any alternative does
        return k_and(
            [
                k_or(
                    [
                        values.get(o.name) if o.so else k_not(values.get(o.name))
                        for o in s.options
                    ]
                )
                for s in penalty.selectors
            ]
        )

    found: list[tuple[int, Truth]] = []
    for position, penalty in enumerate(statute.penalties):
        chosen = (
            k_not(k_or([when(p) for p in statute.penalties if p.selectors]))
            if penalty.otherwise  # "in any other case": no penalty with a `when` follows
            else when(penalty)
        )
        if chosen is not False:
            found.append((position, chosen))
    return found


def outcome(
    act: Act,
    section: str,
    unnamed: Mapping[Key, bool],
    weigh: frozenset[str] = frozenset(),
    case: Case = NOBODY,
    who: str = "",
) -> str:
    """The outcome of the provision charged: its own, then the Act's general exceptions.

    Only the facts of the person charged raise a general exception.
    """
    facts = unnamed if not who else case.people.get(who, {})
    own, _ = provision(act, section, unnamed, None, case, who)
    if not is_offence(act[section]) or own not in HOLDS | {"undetermined"}:
        return own
    weighed = [
        provision(act, number, unnamed, section, case, who)[0]
        for number, other in act.items()
        if other.kind == "general_exception"
        and (number in weigh or any(key[0] == number for key in facts))
    ]
    if "applies" in weighed:
        return "excepted"
    return "undetermined" if "undetermined" in weighed else own
