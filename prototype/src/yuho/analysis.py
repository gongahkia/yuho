"""Produce one offline analysis and bundle its exact source and derived artifacts."""

import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from .archive import publish_zip
from .ast import SCHEMA_VERSION, Artifact, Issue
from .diagnostics import CompilerError, Diagnostic
from .extract import GROUNDING_VERSION, extract
from .graph import project_for_rendering, source_map
from .illustrations import (
    IllustrationGroup,
    IllustrationView,
    find_illustrations,
    interleaved_illustration_spans,
    prefix_before_illustrations,
    render_illustrations,
)
from .layout import (
    consent_context_starts,
    dispersal_context,
    sentencing_context_starts,
)
from .mermaid import to_mermaid
from .rules import RULES_VERSION, RulesExtractor
from .source import Anchor, Source, SourceMetadata, ingest_source
from .validate import MAX_ARTIFACT_BYTES, ValidatedArtifact, validate_artifact


@dataclass(frozen=True, slots=True)
class Analysis:
    validated: ValidatedArtifact
    diagram: str
    source_map: dict[str, object]
    illustrations: IllustrationView | None


def analyze(data: bytes, *, metadata: SourceMetadata | None = None) -> Analysis:
    source = ingest_source("selection", data, metadata)
    groups = find_illustrations(source)
    if (
        not groups
        or consent_context_starts(source.text)
        or sentencing_context_starts(source.text)
        or dispersal_context(source.text)
    ):
        validated = extract(source, RulesExtractor())
    elif (prefix := prefix_before_illustrations(source, groups)) is None:
        validated = (
            extract(source, RulesExtractor())
            if interleaved_illustration_spans(source, groups)
            else _illustration_issue(
                source,
                "The rule text and illustrations could not be separated. Select the rule text to analyze it.",
            )
        )
    elif not prefix.decode().strip():
        validated = _illustration_issue(
            source, "The selection contains illustrations only."
        )
    else:
        rules_source = ingest_source(source.id, prefix, metadata)
        extracted = extract(rules_source, RulesExtractor()).artifact
        validated = validate_artifact(
            extracted.model_copy(update={"sources": (source,)})
        )
    return render_analysis(validated, groups=groups)


def _illustration_issue(source: Source, reason: str) -> ValidatedArtifact:
    issue = Issue(
        id="illustration_scope",
        kind="issue",
        status="unsupported",
        reason=reason,
        anchors=(
            Anchor(source_id=source.id, start=0, end=len(source.original_bytes())),
        ),
    )
    return validate_artifact(
        Artifact(
            schema_version=SCHEMA_VERSION,
            sources=(source,),
            status="unsupported",
            roots=(issue.id,),
            nodes=(issue,),
        )
    )


def render_analysis(
    validated: ValidatedArtifact, *, groups: tuple[IllustrationGroup, ...] | None = None
) -> Analysis:
    graph = project_for_rendering(validated)
    if groups is None:
        groups = tuple(
            group for source in graph.sources for group in find_illustrations(source)
        )
    return Analysis(
        validated,
        to_mermaid(graph),
        source_map(graph),
        render_illustrations(graph.sources, groups),
    )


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
    if illustrations := analysis.illustrations:
        files["illustrations.mmd"] = illustrations.diagram.encode("utf-8")
        files["illustrations.map.json"] = _json(illustrations.source_map)
    manifest: dict[str, object] = {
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
    source = artifact.sources[0]
    if source.metadata and source.metadata.provenance:
        identity = {
            "source_sha256": source.sha256,
            "context": source.metadata.model_dump(mode="json"),
            "rules_version": RULES_VERSION,
            "grounding_version": GROUNDING_VERSION,
        }
        manifest["interpretation_input_sha256"] = sha256(
            json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
    files["manifest.json"] = _json(manifest)
    publish_zip(path, files)
