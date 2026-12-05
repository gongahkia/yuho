"""Pair an automatic reading with an attributed, source-aligned review."""

import json
from typing import Final, Literal

from pydantic import ValidationError, model_validator

from .diagnostics import CompilerError, Diagnostic
from .experiment_inputs import REVIEWED, Label, ReviewStatus
from .source import CalendarDate, Record
from .validate import (
    MAX_ARTIFACT_BYTES,
    ValidatedArtifact,
    decode_document_json,
    load_artifact,
)

REVIEW_OVERLAY_VERSION: Final = "yuho.review-overlay/v1"


class ReviewAttribution(Record):
    reviewer: Label
    reviewer_kind: Literal["model", "human"]
    reviewed_on: CalendarDate
    review_status: ReviewStatus
    independent_of_predictions: bool = False

    @model_validator(mode="after")
    def review_support(self) -> "ReviewAttribution":
        if self.review_status in REVIEWED and not self.independent_of_predictions:
            raise ValueError(
                "Record independence for an independently reviewed or adjudicated reading."
            )
        if self.review_status == "adjudicated" and self.reviewer_kind != "human":
            raise ValueError("An adjudicated reading requires human attribution.")
        return self


class _ReviewOverlay(ReviewAttribution):
    schema_version: Literal["yuho.review-overlay/v1"]
    prediction: dict[str, object]
    reviewed: dict[str, object]


def _check_sources(prediction: ValidatedArtifact, reviewed: ValidatedArtifact) -> None:
    if prediction.artifact.sources != reviewed.artifact.sources:
        raise CompilerError(
            Diagnostic(
                "REVIEW_CONTEXT",
                "The reviewed artifact must name the prediction's exact sources and context.",
            )
        )


def build_review_overlay(
    prediction: ValidatedArtifact,
    reviewed: ValidatedArtifact,
    attribution: ReviewAttribution,
) -> bytes:
    _check_sources(prediction, reviewed)
    envelope = _ReviewOverlay(
        schema_version=REVIEW_OVERLAY_VERSION,
        prediction=prediction.artifact.model_dump(mode="json"),
        reviewed=reviewed.artifact.model_dump(mode="json"),
        **attribution.model_dump(),
    )
    payload = (envelope.model_dump_json() + "\n").encode("utf-8")
    if len(payload) > MAX_ARTIFACT_BYTES:
        raise CompilerError(
            Diagnostic("RESOURCE_LIMIT", "Review overlay exceeds 1 MiB.")
        )
    decode_document_json(payload)
    return payload


def load_review_overlay(
    data: bytes,
) -> tuple[ValidatedArtifact, ValidatedArtifact, dict[str, object]]:
    try:
        overlay = _ReviewOverlay.model_validate(decode_document_json(data))
    except ValidationError as error:
        raise CompilerError(
            Diagnostic(
                "REVIEW_SCHEMA",
                error.errors(include_url=False, include_input=False)[0]["msg"],
            )
        ) from None
    prediction = load_artifact(
        json.dumps(
            overlay.prediction, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    )
    reviewed = load_artifact(
        json.dumps(overlay.reviewed, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    )
    _check_sources(prediction, reviewed)
    attribution = overlay.model_dump(
        exclude={"prediction", "reviewed", "schema_version"}
    )
    return prediction, reviewed, attribution
