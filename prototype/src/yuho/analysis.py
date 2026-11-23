"""Produce one offline analysis and bundle its exact source and derived artifacts."""

import json
from dataclasses import dataclass
from hashlib import sha256
from os import fsync, link
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .diagnostics import CompilerError, Diagnostic
from .extract import GROUNDING_VERSION, extract
from .graph import project, source_map
from .mermaid import to_mermaid
from .rules import RULES_VERSION, RulesExtractor
from .source import SourceMetadata, ingest_source
from .validate import MAX_ARTIFACT_BYTES, ValidatedArtifact


@dataclass(frozen=True, slots=True)
class Analysis:
    validated: ValidatedArtifact
    diagram: str
    source_map: dict[str, object]


def analyze(data: bytes, *, metadata: SourceMetadata | None = None) -> Analysis:
    source = ingest_source("selection", data, metadata)
    validated = extract(source, RulesExtractor())
    graph = project(validated)
    return Analysis(validated, to_mermaid(graph), source_map(graph))


def _json(value: object) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def publish_bundle(path: Path, analysis: Analysis) -> None:
    artifact = analysis.validated.artifact
    document = (artifact.model_dump_json() + "\n").encode("utf-8")
    if len(document) > MAX_ARTIFACT_BYTES:
        raise CompilerError(
            Diagnostic("RESOURCE_LIMIT", "Extracted artifact exceeds 1 MiB.")
        )
    files = {
        "source.txt": artifact.sources[0].original_bytes(),
        "ast.json": document,
        "diagram.mmd": analysis.diagram.encode("utf-8"),
        "source-map.json": _json(analysis.source_map),
    }
    manifest = {
        "schema_version": "yuho.analysis-bundle/v1",
        "status": artifact.status,
        "mode": "rules",
        "rules_version": RULES_VERSION,
        "grounding_version": GROUNDING_VERSION,
        "files": {
            name: {"bytes": len(payload), "sha256": sha256(payload).hexdigest()}
            for name, payload in files.items()
        },
    }
    files["manifest.json"] = _json(manifest)
    # Publish a complete, owner-only archive without overwriting a concurrent result.
    with NamedTemporaryFile(dir=path.parent, prefix=".yuho-") as staged:
        with ZipFile(staged, "w") as bundle:
            for name, payload in files.items():
                entry = ZipInfo(name)
                entry.create_system = 3
                entry.external_attr = 0o100600 << 16
                bundle.writestr(entry, payload, compress_type=ZIP_DEFLATED)
        staged.flush()
        fsync(staged.fileno())
        link(staged.name, path)
