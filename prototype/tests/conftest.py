import json
from pathlib import Path

import pytest
from yuho.validate import load_artifact

FIXTURES = Path(__file__).with_name("fixtures")


@pytest.fixture
def raw_artifact():
    def read(name: str = "conditional") -> dict:
        return json.loads((FIXTURES / f"{name}.json").read_bytes())

    return read


@pytest.fixture
def artifact():
    def read(name: str = "conditional"):
        return load_artifact((FIXTURES / f"{name}.json").read_bytes())

    return read
