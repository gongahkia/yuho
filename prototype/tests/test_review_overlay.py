import json

import pytest
from pydantic import ValidationError
from yuho.analysis import analyze
from yuho.cli import main
from yuho.diagnostics import CompilerError
from yuho.review_overlay import (
    ReviewAttribution,
    build_review_overlay,
    load_review_overlay,
)
from yuho.source import SourceMetadata
from yuho.validate import load_artifact


def test_overlay_round_trip_preserves_the_prediction_and_separate_review(tmp_path):
    result = analyze("The clerk may issue a café receipt.".encode()).validated
    original = result.artifact.model_dump_json().encode()
    changed = json.loads(original)
    changed["nodes"][0]["mode"] = "state"
    review = json.dumps(changed, ensure_ascii=False).encode()
    first = tmp_path / "prediction.json"
    second = tmp_path / "review.json"
    overlay = tmp_path / "overlay.json"
    first.write_bytes(original)
    second.write_bytes(review)

    assert (
        main(
            [
                "review-overlay",
                str(first),
                str(second),
                "--reviewer",
                "Independent reader",
                "--reviewer-kind",
                "model",
                "--reviewed-on",
                "2026-11-23",
                "--review-status",
                "independently_reviewed",
                "--independent-of-predictions",
                "--output",
                str(overlay),
            ]
        )
        == 0
    )
    prediction, reviewed, attribution = load_review_overlay(overlay.read_bytes())
    assert first.read_bytes() == original and second.read_bytes() == review
    assert prediction == result
    assert reviewed == load_artifact(review)
    assert attribution["reviewer_kind"] == "model"
    assert attribution["review_status"] == "independently_reviewed"


def test_overlay_checks_source_context_even_when_text_hashes_match():
    data = b"The clerk may issue a receipt."
    first = analyze(data, metadata=SourceMetadata(provision="4")).validated
    second = analyze(data, metadata=SourceMetadata(provision="5")).validated
    assert first.artifact.sources[0].sha256 == second.artifact.sources[0].sha256
    attribution = ReviewAttribution(
        reviewer="Reader",
        reviewed_on="2026-11-23",
        reviewer_kind="human",
        review_status="provisional",
    )
    with pytest.raises(CompilerError, match="REVIEW_CONTEXT"):
        build_review_overlay(first, second, attribution)
    forged = json.loads(build_review_overlay(first, first, attribution))
    forged["reviewed"]["sources"][0]["metadata"]["provision"] = "5"
    with pytest.raises(CompilerError, match="REVIEW_CONTEXT"):
        load_review_overlay(json.dumps(forged).encode())


@pytest.mark.parametrize(
    ("status", "kind", "independent"),
    [
        ("independently_reviewed", "model", False),
        ("adjudicated", "model", True),
    ],
)
def test_overlay_requires_supported_attribution(status, kind, independent):
    with pytest.raises(ValidationError):
        ReviewAttribution(
            reviewer="Reader",
            reviewed_on="2026-11-23",
            reviewer_kind=kind,
            review_status=status,
            independent_of_predictions=independent,
        )
