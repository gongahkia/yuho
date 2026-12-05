import json

from yuho.experiment_reading import review_reading
from yuho.experiment_score_v5 import compare
from yuho.validate import load_artifact


def load(value):
    return load_artifact(json.dumps(value).encode())


def test_retained_partial_claim_has_its_own_review(raw_artifact):
    original = raw_artifact("partial")
    gold = load(original)
    copy = next(node for node in original["nodes"] if node["id"] == "copy")
    copy["mode"] = "prohibit"
    changed = load(original)

    assert compare(gold, changed)["critical_errors"] == []
    review = review_reading(gold, changed)
    assert review["critical_differences"] == {"modality": 1}
    assert review["claims"] == [
        {
            "prediction_node": "copy",
            "reference_node": "copy",
            "critical_differences": ["modality"],
            "needs_review": True,
        }
    ]


def test_removed_exception_marks_only_the_affected_claim(raw_artifact):
    original = raw_artifact("exception")
    gold = load(original)
    original["roots"] = ["display", "copy"]
    original["nodes"] = [
        node for node in original["nodes"] if node["id"] in original["roots"]
    ]
    review = review_reading(gold, load(original))
    assert {
        claim["prediction_node"]: claim["critical_differences"]
        for claim in review["claims"]
    } == {"display": ["scope"], "copy": []}


def test_different_warning_prose_requires_review_even_when_v5_agrees(raw_artifact):
    original = raw_artifact("partial")
    gold = load(original)
    warning = next(node for node in original["nodes"] if node["kind"] == "issue")
    warning["reason"] = "The qualifier applies only to traders."
    changed = load(original)

    assert compare(gold, changed)["exact_match"] is True
    review = review_reading(gold, changed)
    assert review["critical_differences"] == {}
    (changed_warning,) = (
        warning for warning in review["warnings"] if warning["needs_review"]
    )
    assert changed_warning["wording_matches"] is False
    assert changed_warning["reason"] != changed_warning["reference_reason"]
    assert not any(
        warning["needs_review"] for warning in review_reading(None, changed)["warnings"]
    )
