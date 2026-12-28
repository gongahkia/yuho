"""Say a provision in plain English, keeping the Act's words in quotation marks."""

from .evaluate import describe, is_offence
from .tree import (
    ANY_OFFENCE,
    Bind,
    Cite,
    Element,
    Exception_,
    Expect,
    Fact,
    Group,
    Member,
    Ref,
    Statute,
    Text,
)

_KIND = {
    "actus_reus": "conduct",
    "mens_rea": "state of mind",
    "circumstance": "circumstance",
    "condition": "condition",
}
_FORCE = {
    "obligation": "This must be done",
    "prohibition": "This must not be done",
    "permission": "This may be done",
    "consequence": "This follows",
}
_OUTCOME = {
    "made_out": "the offence is made out",
    "not_made_out": "the offence is not made out",
    "applies": "the provision applies",
    "does_not_apply": "the provision does not apply",
    "excepted": "an exception applies",
    "undetermined": "it cannot be decided on these facts",
    "breached": "the duty is breached",
    "complied": "the duty is complied with",
}


def _expected(expect: Expect) -> str:
    who = f"for {expect.who}, " if expect.who else ""
    if expect.outcome is not None:
        said = _OUTCOME[expect.outcome]
        return who + (
            f"under section {expect.section}, {said}" if expect.section else said
        )
    part = str(expect.name).replace("_", " ")
    where = f" (section {expect.section})" if expect.section else ""
    return f"{who}{part}{where} is {'so' if expect.value else 'not so'}"


def _words(text: Text) -> str:
    return f"“{text.value}”" + (f" (section {text.source})" if text.source else "")


def _cited(cites: tuple[Cite, ...]) -> str:
    def one(cite: Cite) -> str:
        part = f", “{cite.name.replace('_', ' ')}”" if cite.name else ""
        return f"section {cite.section}{part}"

    return f" (see {' and '.join(one(c) for c in cites)})" if cites else ""


def _refer(refs: tuple[Ref, ...], joined: str = "or", includes: bool = False) -> str:
    def one(ref: Ref) -> str:
        where = f"section {ref.section}"
        whom = f", for the {ref.of.replace('_', ' ')}" if ref.of else ""
        if ref.section == ANY_OFFENCE:
            said = f"an offence is made out against the {str(ref.of).replace('_', ' ')}"
            return f"it is not the case that {said}" if ref.negated else said
        if ref.breach:
            said = f"{where} is breached"
        elif ref.part:
            said = f"the “{str(ref.name).replace('_', ' ')}” of {where} is so"
        elif ref.name:
            said = f"{where} applies through its “{ref.name.replace('_', ' ')}”"
        else:
            said = f"{where} applies"
        said += whom
        return f"it is not the case that {said}" if ref.negated else said

    if not refs:
        return ""
    said = f" {joined} ".join(one(r) for r in refs)
    if includes:  # one way only
        return f" (so where {said}; it may be so otherwise, as a fact of its own)"
    return f" (decided where {said})"


def _members(members: tuple[Member, ...], depth: int, lines: list[str]) -> None:
    pad = "  " * depth
    for member in members:
        if isinstance(member, Group):
            word = "all" if member.combinator == "all_of" else "any one"
            name = f" ({member.name.replace('_', ' ')})" if member.name else ""
            lines.append(f"{pad}- {word} of these{name}:")
            _members(member.members, depth + 1, lines)
        else:
            _element(member, pad, lines)


def _element(element: Element, pad: str, lines: list[str]) -> None:
    lines.append(
        f"{pad}- {_KIND[element.kind]}: {_words(element.text)}"
        f"{_refer(element.refers, element.joined, element.includes)}{_cited(element.cites)}"
    )
    if element.note:
        lines.append(f"{pad}  That is: {element.note}")


def _exception(exception: Exception_, lines: list[str]) -> None:
    label = exception.label.replace("_", " ")
    if exception.text is not None:
        lines.append(f"  - {label}: {_words(exception.text)}")
    else:
        lines.append(f"  - {label}, when all of these are so:")
        _members(exception.members, 2, lines)
    if exception.note:
        lines.append(f"    That is: {exception.note}")
    if exception.unless:
        lines.append("    But the exception is lost when all of these are so:")
        _members(exception.unless, 3, lines)


def _facts(facts: tuple[Fact, ...]) -> str:
    """The facts as a list, each other person's after their name."""

    def listed(who: str) -> str:
        return ", ".join(
            f"{f.name.replace('_', ' ')}"
            + (f" (section {f.section})" if f.section else "")
            for f in facts
            if f.who == who
        )

    people = dict.fromkeys(f.who for f in facts)
    return "; ".join(
        f"of {who}: {listed(who)}" if who else listed(who) for who in people
    )


def _filled(binds: tuple[Bind, ...]) -> str:
    """Who fills which role, as a sentence opening."""

    def one(bind: Bind) -> str:
        role = f"the {bind.role.replace('_', ' ')}"
        where = f" of section {bind.section}" if bind.section else ""
        whose = f" for {bind.of}" if bind.of else ""
        return f"{bind.who} is {role}{where}{whose}"

    return "".join(f"{one(bind)}. " for bind in binds)


def english(statute: Statute, general: bool = False) -> str:
    """The provision as a reader would be told it. The quoted words are the Act's.

    `general` says the Act has general exceptions, which excuse any offence in it.
    """
    offence = is_offence(statute)
    members = statute.elements
    if len(members) == 1 and isinstance(members[0], Group) and not members[0].name:
        if members[0].combinator == "all_of":  # the block already means "all of these"
            members = members[0].members
    lines = [f"Section {statute.section}: {statute.title}", ""]
    if statute.note:
        lines += [statute.note, ""]
    if statute.kind == "general_exception":
        opening = "This is a general exception. When it applies, what was done is not an offence under the Act. It applies"
    elif offence:
        opening = "This is an offence. It is made out"
    else:
        opening = "This provision applies"
    if statute.roles:
        lines.append("It speaks of others besides the person it applies to:")
        for role in statute.roles:
            lines.append(f"  - the {role.name.replace('_', ' ')}: {_words(role.text)}")
            if role.note:
                lines.append(f"    That is: {role.note}")
        lines.append("")
    if statute.elements:
        lines.append(f"{opening} when all of these are so:")
        _members(members, 1, lines)
    else:
        lines.append(f"{opening} in every case.")
    if statute.exceptions:
        lines += ["", "Unless one of these exceptions applies:"]
        for exception in statute.exceptions:
            _exception(exception, lines)
    if offence and general:
        lines += [
            "",
            "A general exception of the Act, if one applies, also excuses it.",
        ]
    if statute.effects:
        lines += ["", "Where it applies:"]
        for effect in statute.effects:
            lines.append(f"  - {_FORCE[effect.force]}: {_words(effect.text)}")
            if effect.note:
                lines.append(f"    That is: {effect.note}")
    if statute.factors:
        lines += ["", "Which penalty follows depends on:"]
        for factor in statute.factors:
            lines.append(
                f"  - {factor.name.replace('_', ' ')}: {_words(factor.text)}{_cited(factor.cites)}"
            )
            if factor.note:
                lines.append(f"    That is: {factor.note}")
    for penalty in statute.penalties:
        needs = " and ".join(
            " or ".join(
                f"“{o.name.replace('_', ' ')}” {'is met' if o.so else 'is not so'}"
                for o in s.options
            )
            for s in penalty.selectors
        )
        where = (
            " in any other case"
            if penalty.otherwise
            else f" where {needs}"
            if needs
            else ""
        )
        lines += ["", f"Penalty{where}: {describe(penalty)}."]
    if statute.definitions:
        lines += ["", "Words the section explains:"]
        for definition in statute.definitions:
            lines.append(
                f"  - {definition.term.replace('_', ' ')}: {_words(definition.text)}"
            )
    if statute.illustrations:
        lines += ["", "The section's illustrations:"]
        for number, illustration in enumerate(statute.illustrations, 1):
            lines.append(
                f"  ({illustration.label or number}) {_words(illustration.text)}"
            )
            if illustration.expect is not None:
                given = _facts(illustration.given) or "nothing"
                without = (
                    f"; not so: {_facts(illustration.without)}"
                    if illustration.without
                    else ""
                )
                assumed = ", ".join(
                    part
                    for part in (
                        _facts(illustration.assume),
                        "; ".join(
                            f"not {_facts((f,))}" for f in illustration.assume_not
                        ),
                    )
                    if part
                )
                assuming = (
                    f" Assuming, though it does not say so: {assumed}."
                    if assumed
                    else ""
                )
                lines.append(
                    f"      Read as: {_filled(illustration.binds)}{given}{without}.{assuming} "
                    f"So {_expected(illustration.expect)}."
                )
    return "\n".join(lines) + "\n"
