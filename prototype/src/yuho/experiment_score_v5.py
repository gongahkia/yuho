"""Align repeated local citations using their already paired destinations."""

from typing import Any

from .experiment_score_v2 import compare as compare_v2
from .validate import ValidatedArtifact

SCORING_VERSION = "yuho.experiment-scoring/v5"


def compare(
    gold: ValidatedArtifact | None, actual: ValidatedArtifact
) -> dict[str, Any]:
    return compare_v2(
        gold,
        actual,
        align_containment=True,
        align_siblings=True,
        align_local_references=True,
    )
