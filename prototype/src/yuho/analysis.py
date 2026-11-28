"""Produce one offline analysis and bundle its exact source and derived artifacts."""

import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from .archive import publish_zip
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
    return render_analysis(extract(source, RulesExtractor()))


def render_analysis(validated: ValidatedArtifact) -> Analysis:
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
    publish_zip(path, files)
