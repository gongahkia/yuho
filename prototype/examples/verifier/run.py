"""Replay proposed readings of four fictional provisions through the verifier.

usage: uv run --project prototype --locked --python 3.12 python prototype/examples/verifier/run.py NEW_DIR
"""

import sys
from pathlib import Path

from yuho.ast import Artifact
from yuho.diagnostics import CompilerError
from yuho.extract import ReplayExtractor, extract
from yuho.review_overlay import ReviewAttribution, build_review_overlay
from yuho.source import ingest_source
from yuho.validate import load_artifact

HERE = Path(__file__).parent
MODEL = ReviewAttribution(
    reviewer="Replayed reading",
    reviewer_kind="model",
    reviewed_on="2026-12-24",
    review_status="provisional",
)


def _bytes(artifact: Artifact) -> bytes:
    return (artifact.model_dump_json() + "\n").encode("utf-8")


def check(text: bytes, reading: bytes) -> tuple[str, str, bytes | None]:
    """Return the tier a reading reaches, why, and the JSON the workbench opens."""
    source = ingest_source("selection", text)
    try:
        verified = extract(source, ReplayExtractor(reading), generic=True).artifact
        if verified.status == "interpreted":  # every group is proven by the wording
            return "verified", "proven by the wording", _bytes(verified)
        unproven = extract(  # keep groups the wording neither proves nor contradicts
            source, ReplayExtractor(reading), generic=True, unproven=True
        ).artifact
    except CompilerError as error:
        return "stopped", error.diagnostics[0].message, None
    if unproven == verified:
        return "stopped", "The written connectives contradict this grouping.", None
    overlay = build_review_overlay(
        load_artifact(_bytes(verified)), load_artifact(_bytes(unproven)), MODEL
    )
    return "model reading", "grouping not proven, shown with a label", overlay


def main(out: Path) -> None:
    out.mkdir(parents=True)  # fail fast instead of overwriting an earlier run
    for reading in sorted(HERE.glob("*.json")):
        text = (HERE / f"{reading.name.split('.')[0]}.txt").read_bytes()
        tier, reason, document = check(text, reading.read_bytes())
        if document is not None:
            (out / reading.name).write_bytes(document)
        print(f"{reading.stem:26} {tier.upper():14} {reason}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
