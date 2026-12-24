import importlib.util
from pathlib import Path

from yuho.extract import prepare_selection
from yuho.repair import check
from yuho.review_overlay import load_review_overlay
from yuho.source import ingest_source

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "verifier"
TIERS = {
    "depot.faithful": "model reading",
    "power.faithful": "verified",
    "power.may-read-as-must": "stopped",
    "refund.faithful": "verified",
    "refund.qualifier-moved": "model reading",  # attachment is the known limit
    "stall.all-instead-of-any": "stopped",
    "stall.faithful": "verified",
    "stall.rebuttal-dropped": "stopped",
}


def test_example_readings_reach_their_documented_tiers():
    spec = importlib.util.spec_from_file_location(
        "verifier_example", EXAMPLE / "run.py"
    )
    run = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run)
    found = {}
    for reading in sorted(EXAMPLE.glob("*.json")):
        text = (EXAMPLE / f"{reading.name.split('.')[0]}.txt").read_bytes()
        selection = prepare_selection(ingest_source("selection", text))
        attempt = check(selection, reading.read_bytes())
        found[reading.stem] = attempt.tier
        assert (run.document(attempt) is None) == (attempt.tier == "stopped")
        if attempt.tier == "model reading":
            prediction, reviewed, attribution = load_review_overlay(
                run.document(attempt)
            )
            assert prediction.artifact.status == "ambiguous"
            assert reviewed.artifact.status == "interpreted"
            assert attribution["reviewer_kind"] == "model"
    assert found == TIERS
