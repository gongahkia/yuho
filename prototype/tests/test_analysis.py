import json
from hashlib import sha256
from zipfile import ZipFile

import pytest

from yuho.cli import main
from yuho.validate import load_artifact


@pytest.mark.parametrize(
    ("text", "status"),
    [
        (
            "If the café permit is current,\r\n  the clerk must send the notice.\r\n",
            "interpreted",
        ),
        ("The clerk may not issue a permit.", "ambiguous"),
    ],
)
def test_analyze_writes_a_reproducible_complete_bundle(tmp_path, text, status):
    source = tmp_path / "input.txt"
    data = text.encode()
    source.write_bytes(data)
    first = tmp_path / "first.zip"
    second = tmp_path / "second.zip"
    assert main(["analyze", str(source), "--output", str(first)]) == 0
    assert main(["analyze", str(source), "--output", str(second)]) == 0
    assert first.read_bytes() == second.read_bytes()
    with ZipFile(first) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["status"] == status
        assert set(manifest["files"]) | {"manifest.json"} == set(bundle.namelist())
        for name, info in manifest["files"].items():
            payload = bundle.read(name)
            assert info == {
                "bytes": len(payload),
                "sha256": sha256(payload).hexdigest(),
            }
        assert bundle.read("source.txt") == data
        assert (
            load_artifact(bundle.read("ast.json")).artifact.sources[0].original_bytes()
            == data
        )
        assert json.loads(bundle.read("source-map.json"))["status"] == status
        assert bundle.read("diagram.mmd").startswith(b"flowchart TD\n")
    assert first.stat().st_mode & 0o077 == 0


def test_analyze_does_not_overwrite_or_publish_invalid_input(tmp_path):
    source = tmp_path / "source.txt"
    source.write_bytes(b"The clerk must file the notice.")
    archive = tmp_path / "report.zip"
    archive.write_bytes(b"existing")
    assert main(["analyze", str(source), "--output", str(archive)]) == 2
    assert archive.read_bytes() == b"existing"
    source.write_bytes(b"\xff")
    invalid = tmp_path / "invalid.zip"
    assert main(["analyze", str(source), "--output", str(invalid)]) == 1
    assert not invalid.exists()
    assert not list(tmp_path.glob(".yuho-*"))
