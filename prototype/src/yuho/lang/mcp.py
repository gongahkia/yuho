"""Serve checked `.yh` provisions to AI agents over the Model Context Protocol."""

from pathlib import Path

from mcp.server.fastmcp import FastMCP

from .compile import Checked, check_file, check_text
from .english import english
from .evaluate import decide, is_offence, survey
from .export import (
    case_from,
    decision_data,
    facts_from,
    findings_data,
    statute_data,
    survey_data,
)
from .ground import Grounding
from .ladder import ladder
from .library import Act, acts
from .tree import named


def build(library: Path) -> FastMCP:
    app = FastMCP(
        "yuho",
        instructions=(
            "Statutes encoded as rules in the Yuho language. Each provision is its conditions, exceptions, "
            "effects and penalty, and in a strict Act every string is the Act's own wording. Find a "
            "provision with list_sections (pass search). To apply one section to facts, call "
            "decide_section: it returns the outcome, any liability and penalty, and next_question, the "
            "next fact to find out. Ask the user that question in the statute's words, add the answer to "
            "given or without, and call again until settled is true. To see every offence a set of facts "
            "bears on, and what each still needs, call assess_facts. Facts are about one person, the "
            "one a section is applied to; where a section speaks of someone else (its roles, such as "
            "the person abetted), pass that person and their facts in decide_section's others. "
            "A fact left out stays unknown; "
            "never guess one. You decide which facts a story states; the rules decide what follows. "
            "The result is a reading of the encoded text, not legal advice, most encodings were drafted "
            "by a model and not reviewed by a lawyer, and the saved text may not be the law in force: "
            "cite the section and tell the user to check it."
        ),
    )

    def act_of(name: str | None) -> Act:
        found = acts(library)
        if name is None and len(found) == 1:
            return next(iter(found.values()))
        if name not in found:
            raise ValueError(f"Name one of these Acts: {', '.join(found)}.")
        return found[name]

    def load(act: Act, section: str) -> tuple[Checked, Grounding]:
        path = act.files.get(section)
        if path is None:
            raise ValueError(
                f"No encoded section {section}. Call list_sections for those available."
            )
        checked = check_file(path)
        grounding = next(g for g in checked.groundings if g.statute.section == section)
        return checked, grounding

    @app.tool()
    def list_acts() -> list[dict[str, object]]:
        """List the encoded Acts, with where each one's text came from."""
        return [
            {
                "act": name,
                "title": act.title,
                "sections": len(act.provisions),
                **{k: v for k, v in act.info.items() if k != "title"},
            }
            for name, act in acts(library).items()
        ]

    @app.tool()
    def list_sections(
        act: str | None = None, search: str = "", limit: int = 60
    ) -> list[dict[str, object]]:
        """List an Act's encoded sections, with whether each passes its check.

        `search` keeps the sections whose number, title or quoted words contain every word given,
        such as "theft dwelling". At most `limit` are returned.
        """
        chosen = act_of(act)
        listed: list[dict[str, object]] = []
        wanted = search.lower().split()
        for section, statute in chosen.provisions.items():
            if len(listed) >= limit:
                break
            if wanted:
                quoted = (
                    getattr(part, "text", None) for part in named(statute).values()
                )
                words = " ".join(
                    [section, statute.title, *(t.value for t in quoted if t)]
                ).lower()
                if not all(word in words for word in wanted):
                    continue
            checked = check_file(chosen.files[section])
            listed.append(
                {
                    "section": section,
                    "title": statute.title,
                    "kind": "offence" if is_offence(statute) else statute.kind,
                    "checked": checked.ok,
                    "tests": len(statute.tests),
                    "illustrations_run": sum(
                        i.expect is not None for i in statute.illustrations
                    ),
                }
            )
        return listed

    @app.tool()
    def get_section(section: str, act: str | None = None) -> dict[str, object]:
        """Return one section's conditions, effects, penalties, exceptions and tests, each with the words it quotes."""
        chosen = act_of(act)
        _, grounding = load(chosen, section)
        general = any(p.kind == "general_exception" for p in chosen.provisions.values())
        return {
            **statute_data(grounding),
            "in_english": english(grounding.statute, general),
            "statute_text": grounding.source.text,
        }

    @app.tool()
    def decide_section(
        section: str,
        given: list[str] | None = None,
        without: list[str] | None = None,
        act: str | None = None,
        raise_general_exceptions: list[str] | None = None,
        others: dict[str, dict[str, list[str]]] | None = None,
    ) -> dict[str, object]:
        """Apply a section to facts: the outcome, liability, penalty, and the next fact to find out.

        For an offence, `general_exceptions_not_considered` lists defences of the Act nobody has
        raised. Pass their section numbers in `raise_general_exceptions` to have one weighed and
        asked about.

        `given` names what is so and `without` what is not, each as `name` or `section.name`; anything
        left out stays unknown. Outcomes: applies, does_not_apply, excepted, undetermined, breached,
        complied. `follow_on` holds sections that build on this one, such as the offence for a breach.
        Ask the user `next_question` and call again until `settled` is true.

        The facts are about one person: the one the section is applied to. Where the section
        speaks of someone else (get_section lists its `roles`, such as the person abetted), say
        who that is and what is so of them in `others`:
        `{"A": {"as": ["principal"], "given": ["378.moves_property"], "without": []}}`.
        A condition that depends on that person is then decided on their facts; with nobody
        named it is asked as a plain fact.
        """
        chosen = act_of(act)
        checked, grounding = load(chosen, section)
        facts = facts_from(chosen.provisions, section, given or [], without or [])
        raised = frozenset(raise_general_exceptions or [])
        case = case_from(chosen.provisions, section, others or {})
        decision = decide(
            chosen.provisions, section, facts, frozenset(), True, raised, case
        )
        return {
            **decision_data(decision),
            "checked_against_statute": checked.ok and grounding.matches,
            "ladder_mermaid": ladder(grounding, decision.result, chosen.provisions)[1],
        }

    @app.tool()
    def assess_facts(
        given: list[str] | None = None,
        without: list[str] | None = None,
        act: str | None = None,
        limit: int = 12,
    ) -> dict[str, object]:
        """A checklist across the whole Act: every offence these facts bear on, and what each still needs.

        `given` names what is so and `without` what is not, each as `section.name`, such as
        `378.moves_property`: take the names from get_section. Offences come made out first, then
        excused, then undetermined with the fewest facts missing; `missing` lists the facts still to
        find out, in the statute's words. An offence no stated fact touches is left out. Use
        decide_section to go through one offence question by question.
        """
        chosen = act_of(act)
        facts = facts_from(chosen.provisions, "", given or [], without or [])
        return survey_data(survey(chosen.provisions, facts), limit)

    @app.tool()
    def check(
        yh: str, statute_text: str = "", act: str | None = None
    ) -> dict[str, object]:
        """Check a drafted .yh provision by the language's rules and run its tests.

        With the section's text, every string must also be the Act's wording. A person
        must still review a draft that passes."""
        others = act_of(act).provisions if act else None
        text = statute_text.encode() if statute_text.strip() else None
        checked = check_text(yh, "draft.yh", text, others, strict=text is not None)
        return {
            "ok": checked.ok,
            "findings": findings_data(checked),
            "statutes": [statute_data(g) for g in checked.groundings],
        }

    return app


def main(library: Path) -> None:
    build(library).run()
