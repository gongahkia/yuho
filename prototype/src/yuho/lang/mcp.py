"""Serve checked `.yh` provisions to AI agents over the Model Context Protocol."""

from pathlib import Path

from mcp.server.fastmcp import FastMCP

from .compile import Checked, check_file, check_text
from .english import english
from .evaluate import decide, is_offence
from .export import decision_data, facts_from, findings_data, statute_data
from .ground import Grounding
from .ladder import ladder
from .library import Act, acts


def build(library: Path) -> FastMCP:
    app = FastMCP(
        "yuho",
        instructions=(
            "Singapore statutes encoded as rules. Every condition, duty and penalty quotes the Act and has "
            "been checked against the section's text. To apply a section to facts, call decide: it returns "
            "the outcome, any liability and penalty, and next_question, the next fact to find out. Ask the "
            "user that question in the statute's words, add the answer to given or without, and call decide "
            "again until settled is true. A fact left out stays unknown; never guess one. The result is a "
            "reading of the encoded text, not legal advice, and the saved text may not be the law in force: "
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
        grounding = next(
            (g for g in checked.groundings if g.statute.section == section), None
        )
        if grounding is None:
            raise ValueError(f"Section {section} has no statute text beside it.")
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
    def list_sections(act: str | None = None) -> list[dict[str, object]]:
        """List an Act's encoded sections, with whether each passes its check against the statute's words."""
        chosen, listed = act_of(act), []
        for section, statute in chosen.provisions.items():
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
    ) -> dict[str, object]:
        """Apply a section to facts: the outcome, liability, penalty, and the next fact to find out.

        For an offence, `general_exceptions_not_considered` lists defences of the Act nobody has
        raised. Pass their section numbers in `raise_general_exceptions` to have one weighed and
        asked about.

        `given` names what is so and `without` what is not, each as `name` or `section.name`; anything
        left out stays unknown. Outcomes: applies, does_not_apply, excepted, undetermined, breached,
        complied. `follow_on` holds sections that build on this one, such as the offence for a breach.
        Ask the user `next_question` and call again until `settled` is true.
        """
        chosen = act_of(act)
        checked, grounding = load(chosen, section)
        facts = facts_from(chosen.provisions, section, given or [], without or [])
        raised = frozenset(raise_general_exceptions or [])
        decision = decide(chosen.provisions, section, facts, frozenset(), True, raised)
        return {
            **decision_data(decision),
            "checked_against_statute": checked.ok,
            "ladder_mermaid": ladder(grounding, decision.result, chosen.provisions)[1],
        }

    @app.tool()
    def check(yh: str, statute_text: str, act: str | None = None) -> dict[str, object]:
        """Check a drafted .yh provision against the section's text. A person must still review a draft that passes."""
        others = act_of(act).provisions if act else None
        checked = check_text(yh, "draft.yh", statute_text.encode(), others)
        return {
            "ok": checked.ok,
            "findings": findings_data(checked),
            "statutes": [statute_data(g) for g in checked.groundings],
        }

    return app


def main(library: Path) -> None:
    build(library).run()
