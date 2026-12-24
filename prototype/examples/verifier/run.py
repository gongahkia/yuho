"""Replay proposed readings of four fictional provisions through the verifier.

usage: uv run --project prototype --locked --python 3.12 python prototype/examples/verifier/run.py NEW_DIR
"""

import sys
from pathlib import Path

from yuho.extract import prepare_selection
from yuho.repair import Attempt, ScriptedProposer, check, propose_and_verify
from yuho.review_overlay import ReviewAttribution, build_review_overlay
from yuho.source import ingest_source

HERE = Path(__file__).parent
MODEL = ReviewAttribution(
    reviewer="Replayed reading",
    reviewer_kind="model",
    reviewed_on="2026-12-24",
    review_status="provisional",
)


def document(attempt: Attempt) -> bytes | None:
    """Return the JSON the workbench opens for a shown reading."""
    if attempt.tier == "verified":
        return (attempt.verified.artifact.model_dump_json() + "\n").encode("utf-8")
    if attempt.tier == "model reading":  # paired with the withheld verified result
        return build_review_overlay(attempt.verified, attempt.reading, MODEL)
    return None


def main(out: Path) -> None:
    out.mkdir(parents=True)  # fail fast instead of overwriting an earlier run
    for reading in sorted(HERE.glob("*.json")):
        text = (HERE / f"{reading.name.split('.')[0]}.txt").read_bytes()
        selection = prepare_selection(ingest_source("selection", text))
        attempt = check(selection, reading.read_bytes())
        if (shown := document(attempt)) is not None:
            (out / reading.name).write_bytes(shown)
        detail = f"  [{attempt.groups} groups, longest box {attempt.longest} words]"
        print(
            f"{reading.stem:26} {attempt.tier.upper():14} {attempt.reason}"
            + detail * (attempt.tier != "stopped")
        )

    print("\nrepair: a refused reading goes back with its reason")
    script = [
        (HERE / f"stall.{n}.json").read_bytes()
        for n in ("rebuttal-dropped", "faithful")
    ]
    source = ingest_source("selection", (HERE / "stall.txt").read_bytes())
    for number, attempt in enumerate(
        propose_and_verify(source, ScriptedProposer(script)), 1
    ):
        print(f"round {number}  {attempt.tier.upper():14} {attempt.reason}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
