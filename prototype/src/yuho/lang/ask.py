"""Ask a person only for the facts that can still change the answer, then give the answer."""

from collections.abc import Callable, Mapping

from .evaluate import Case, Decision, Key, Question, decide, describe
from .export import liability
from .tree import Statute

_ASKS = {
    "exception": "Does this exception apply?",
    "obligation": "Was this duty carried out?",
    "prohibition": "Was this forbidden thing done?",
}
_YES, _NO, _SKIP, _STOP = (
    {"y", "yes"},
    {"n", "no"},
    {"u", "unknown", "?", "skip", ""},
    {"s", "stop", "q"},
)


def prompt(question: Question, section: str) -> str:
    where = f"  (section {question.section})" if question.section != section else ""
    lines = [
        f"\n{_ASKS.get(question.kind, 'Is this so?')}{where}",
        f"  “{question.text}”",
    ]
    if question.note:
        lines.append(f"  {question.note}")
    return "\n".join(lines) + "\n  [y]es / [n]o / [u]nknown / [s]top: "


def summary(decision: Decision) -> str:
    """The answer in plain words: outcome, liability, what follows, and what is still open."""
    result = decision.result
    lines = [f"Section {result.section} ({result.statute.title}): {result.wording()}"]
    if (liable := liability(result)) is not None:
        lines.append(f"  Liability: {liable}")
    for label in result.raised:
        lines.append(f"  Exception raised: {label}")
    for duty in result.duties:
        lines.append(
            f"  {duty.effect.force.capitalize()} “{duty.effect.text.value}”: {duty.status}"
        )
    for effect in result.statute.effects if result.holds else ():
        if effect.force in {"permission", "consequence"}:
            lines.append(
                f"  {'May' if effect.force == 'permission' else 'Then'}: “{effect.text.value}”"
            )
    for penalty, chosen in result.penalties:
        condition = "" if chosen else f" ({penalty.condition})"
        lines.append(f"  Penalty{condition}: {describe(penalty)}")
    for taken in result.taken:
        role, known = (
            taken.role.replace("_", " "),
            "" if taken.follows else " (not yet known)",
        )
        lines.append(
            f"    Section {taken.section}, made out against the {role}{known}: "
            f"{describe(taken.penalty)}"
        )
    for other in decision.follow_on:
        lines.append(
            f"  Section {other.section} ({other.statute.title}): {other.wording()}"
        )
        if (liable := liability(other)) is not None and other.outcome != "undetermined":
            lines.append(f"    Liability: {liable}")
        for penalty, chosen in other.penalties:
            condition = "" if chosen else f" ({penalty.condition})"
            lines.append(f"    Penalty{condition}: {describe(penalty)}")
    if result.open_exceptions:
        lines.append(
            f"  Not known whether an exception applies: {', '.join(result.open_exceptions)}"
        )
    if result.unresolved:
        lines.append(
            f"  Sections referred to but not encoded: {', '.join(result.unresolved)}"
        )
    if result.general and result.holds:
        lines.append(
            f"  General exceptions not considered: sections {', '.join(result.general)}"
        )
    if decision.unknown:
        names = ", ".join(
            f"{q.section}.{q.name}" if q.section != result.section else q.name
            for q in decision.unknown
        )
        lines.append(f"  Still unknown: {names}")
    return "\n".join(lines)


def interview(
    provisions: Mapping[str, Statute],
    section: str,
    answer: Callable[[str], str | None],
    facts: dict[Key, bool] | None = None,
    weigh: frozenset[str] = frozenset(),
    case: Case | None = None,
) -> Decision:
    """Ask until nothing unknown can change the answer. `answer` returns None when input ends.

    `case` holds what is already said of other people; the questions are about one person only.
    """
    facts = dict(facts or {})
    skipped: set[Key] = set()
    while True:
        decision = decide(
            provisions, section, facts, frozenset(skipped), True, weigh, case
        )
        question = decision.next
        if question is None:
            return decision
        reply = answer(prompt(question, section))
        if reply is None:
            return decision
        reply = reply.strip().casefold()
        if reply in _YES:
            facts[question.key] = True
        elif reply in _NO:
            facts[question.key] = False
        elif reply in _SKIP:
            skipped.add(question.key)
        elif reply in _STOP:
            return decision
