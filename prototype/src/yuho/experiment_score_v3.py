"""Score occurrences disambiguated by containment and exact source evidence."""

from typing import Any

from .experiment_score_v2 import compare as compare_v2
from .validate import ValidatedArtifact

SCORING_VERSION = "yuho.experiment-scoring/v3"


def compare(
    gold: ValidatedArtifact | None, actual: ValidatedArtifact
) -> dict[str, Any]:
    return compare_v2(gold, actual, align_containment=True)
