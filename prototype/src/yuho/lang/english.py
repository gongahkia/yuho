"""Say a provision in plain English, keeping the Act's words in quotation marks."""

from .evaluate import describe, is_offence
from .tree import Element, Exception_, Expect, Fact, Group, Member, Ref, Statute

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
    if expect.outcome is not None:
        said = _OUTCOME[expect.outcome]
        return f"under section {expect.section}, {said}" if expect.section else said
    part = str(expect.name).replace("_", " ")
    where = f" (section {expect.section})" if expect.section else ""
    return f"{part}{where} is {'so' if expect.value else 'not so'}"


def _refer(refs: tuple[Ref, ...]) -> str:
    def one(ref: Ref) -> str:
        where = f"section {ref.section}"
        if ref.breach:
            said = f"{where} is breached"
        elif ref.name:
            said = f"{where} applies through its “{ref.name.replace('_', ' ')}”"
        else:
            said = f"{where} applies"
        return f"it is not the case that {said}" if ref.negated else said

    return f" (decided where {' or '.join(one(r) for r in refs)})" if refs else ""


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
        f"{pad}- {_KIND[element.kind]}: “{element.text.value}”{_refer(element.refers)}"
    )
    if element.note:
        lines.append(f"{pad}  That is: {element.note}")


def _exception(exception: Exception_, lines: list[str]) -> None:
    label = exception.label.replace("_", " ")
    if exception.text is not None:
        lines.append(f"  - {label}: “{exception.text.value}”")
    else:
        lines.append(f"  - {label}, when all of these are so:")
        _members(exception.members, 2, lines)
    if exception.note:
        lines.append(f"    That is: {exception.note}")
    if exception.unless:
        lines.append("    But the exception is lost when all of these are so:")
        _members(exception.unless, 3, lines)


def _facts(facts: tuple[Fact, ...]) -> str:
    return ", ".join(
        f"{f.name.replace('_', ' ')}" + (f" (section {f.section})" if f.section else "")
        for f in facts
    )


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
            lines.append(f"  - {_FORCE[effect.force]}: “{effect.text.value}”")
            if effect.note:
                lines.append(f"    That is: {effect.note}")
    for penalty in statute.penalties:
        where = (
            f" where “{penalty.when.replace('_', ' ')}” is met" if penalty.when else ""
        )
        lines += ["", f"Penalty{where}: {describe(penalty)}."]
    if statute.definitions:
        lines += ["", "Words the section explains:"]
        for definition in statute.definitions:
            lines.append(
                f"  - {definition.term.replace('_', ' ')}: “{definition.text.value}”"
            )
    if statute.illustrations:
        lines += ["", "The section's illustrations:"]
        for number, illustration in enumerate(statute.illustrations, 1):
            lines.append(
                f"  ({illustration.label or number}) “{illustration.text.value}”"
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
                    f"      Read as: {given}{without}.{assuming} So {_expected(illustration.expect)}."
                )
    return "\n".join(lines) + "\n"
