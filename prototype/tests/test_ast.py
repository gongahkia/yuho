import json

import pytest
from pydantic import ValidationError
from yuho.ast import (
    SANCTION_GROUP_SCHEMA_VERSION,
    SCHEMA_VERSION,
    TEMPORAL_SCHEMA_VERSION,
    Artifact,
    Conditional,
    Effect,
)
from yuho.diagnostics import CompilerError
from yuho.validate import load_artifact


def test_tagged_models_are_immutable_and_round_trip(artifact):
    value = artifact().artifact
    assert isinstance(value.nodes[0], Conditional)
    assert isinstance(value.nodes[-1], Effect)
    assert isinstance(value.nodes, tuple)
    assert value.nodes[-1].mode == "require"
    with pytest.raises(ValidationError):
        value.nodes[-1].id = "other"
    assert load_artifact(value.model_dump_json().encode()).artifact == value
    assert value.schema_version == SCHEMA_VERSION
    assert Artifact.model_json_schema()["properties"]["schema_version"]["enum"] == [
        SCHEMA_VERSION,
        SANCTION_GROUP_SCHEMA_VERSION,
        TEMPORAL_SCHEMA_VERSION,
    ]


@pytest.mark.parametrize(
    "change",
    ["extra", "missing", "coerced", "unknown_variant", "missing_tag", "bad_id"],
)
def test_schema_rejects_invalid_input(raw_artifact, change):
    data = raw_artifact()
    if change == "extra":
        data["nodes"][1]["unknown"] = True
    elif change == "missing":
        del data["nodes"][0]["condition"]
    elif change == "coerced":
        data["nodes"][1]["anchors"][0]["start"] = "3"
    elif change == "unknown_variant":
        data["nodes"][1]["kind"] = "offence"
    elif change == "missing_tag":
        del data["nodes"][1]["kind"]
    else:
        data["nodes"][1]["id"] = 'attack["x"]'
    with pytest.raises(CompilerError, match="SCHEMA_INVALID") as error:
        load_artifact(json.dumps(data).encode())
    assert error.value.diagnostics[0].path[:1] == ("nodes",)


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        (b'{"schema_version":"v0"}', "SCHEMA_VERSION"),
        (b'{"schema_version": NaN}', "JSON_INVALID"),
        (b'{"id":0,"id":1}', "DUPLICATE_FIELD"),
        (b'{"outer":{"kind":"atom","kind":"effect"}}', "DUPLICATE_FIELD"),
        (b"{\xff}", "ARTIFACT_UTF8"),
        (b"{", "JSON_INVALID"),
        (b"[" * 3000 + b"]" * 3000, "RESOURCE_LIMIT"),
    ],
)
def test_invalid_artifact_envelopes(payload, code):
    with pytest.raises(CompilerError, match=code):
        load_artifact(payload)
