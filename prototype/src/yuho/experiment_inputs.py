"""Versioned input records and local preflight for the T2B experiment."""

import re
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, ValidationError, model_validator

from .diagnostics import CompilerError, Diagnostic
from .extract import MAX_PROPOSAL_BYTES, Segment, Selection, prepare_selection
from .source import (
    MAX_SOURCE_BYTES,
    Digest,
    Identifier,
    Record,
    Source,
    SourceMetadata,
    ingest_source,
)
from .validate import (
    MAX_ARTIFACT_BYTES,
    ValidatedArtifact,
    decode_document_json,
    load_artifact,
)

MANIFEST_VERSION = "yuho.experiment/v1"
REFERENCE_VERSION = "yuho.experiment-reference/v1"
SEGMENTATION_VERSIONS = {
    "direct": "yuho.whole-selection/v1",
    "segmented": "yuho.physical-lines/v1",
}
Cue = Literal["direct", "segmented"]
Variant = Literal["raw", "layout"]
Mode = Literal["rules", "replay", "openai"]
ReviewStatus = Literal[
    "provisional", "independently_reviewed", "adjudicated", "unresolved"
]
REVIEWED = {"independently_reviewed", "adjudicated"}
Label = Annotated[str, Field(min_length=1, max_length=512, pattern=r"\S")]
ModelID = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")]
MAX_EXCERPT_BYTES = 8 * 1024


class File(Record):
    path: Label
    sha256: Digest


class Approval(Record):
    source_use: bool
    provider_transfer: bool
    reviewer: Label | None = None
    reviewed_on: date | None = None
    basis: Label | None = None

    @model_validator(mode="after")
    def review_required(self) -> "Approval":
        if self.provider_transfer and not (
            self.source_use and self.reviewer and self.reviewed_on and self.basis
        ):
            raise ValueError(
                "provider transfer requires documented source use and review"
            )
        return self


class Origin(Record):
    kind: Literal["statutory", "synthetic"]
    act: Label
    provision: Label
    locator: Label
    snapshot: Label
    captured_on: date
    capture_method: Label
    context: None = None
    approval: Approval


class VariantInput(Record):
    source: File
    reference: File | None = None
    replay: dict[Cue, File] = Field(default_factory=dict)


class Case(Record):
    id: Identifier
    partition: Identifier
    origin: Origin
    raw: VariantInput
    layout: VariantInput | None = None


class LiveSettings(Record):
    approved_models: tuple[ModelID, ...] = Field(min_length=1, max_length=2)
    budget_microusd: int = Field(gt=0, le=2_000_000)
    max_requests: int = Field(ge=3, le=100)
    max_output_tokens: int = Field(ge=256, le=4096)
    reasoning_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None


class Manifest(Record):
    schema_version: Literal["yuho.experiment/v1"]
    id: Identifier
    cases: tuple[Case, ...] = Field(min_length=1, max_length=12)
    live: LiveSettings | None = None

    @model_validator(mode="after")
    def unique_ids(self) -> "Manifest":
        if len({case.id for case in self.cases}) != len(self.cases):
            raise ValueError("case identifiers must be unique")
        if self.live and len(set(self.live.approved_models)) != len(
            self.live.approved_models
        ):
            raise ValueError("approved model IDs must be unique")
        return self


class Reference(Record):
    schema_version: Literal["yuho.experiment-reference/v1"]
    source_sha256: Digest
    status: ReviewStatus
    annotation: File | None = None
    reviewer: Label | None = None
    reviewed_on: date | None = None
    independent_of_predictions: bool = False
    notes: Label | None = None

    @model_validator(mode="after")
    def require_origin(self) -> "Reference":
        if self.status in REVIEWED and not (
            self.annotation
            and self.reviewer
            and self.reviewed_on
            and self.independent_of_predictions
        ):
            raise ValueError(
                "reviewed references require an AST and recorded independent review"
            )
        return self


@dataclass(frozen=True, slots=True)
class PreparedCase:
    case: Case
    variant: Variant
    source: Source
    reference: Reference | None
    gold: ValidatedArtifact | None
    replay: dict[Cue, bytes]


def experiment_error(code: str, message: str) -> CompilerError:
    return CompilerError(Diagnostic(code, message))


def read_bounded(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise experiment_error("EXPERIMENT_SIZE", f"{path.name} exceeds {limit} bytes.")
    return data


def _read_file(root: Path, file: File, limit: int) -> bytes:
    path = (root / file.path).resolve()
    if Path(file.path).is_absolute() or not path.is_relative_to(root):
        raise experiment_error(
            "EXPERIMENT_PATH", "Input files must stay within the manifest directory."
        )
    if not path.is_file():
        raise experiment_error(
            "EXPERIMENT_PATH", f"Missing regular input file {file.path!r}."
        )
    data = read_bounded(path, limit)
    if sha256(data).hexdigest() != file.sha256:
        raise experiment_error(
            "EXPERIMENT_DIGEST", f"Input digest changed for {file.path!r}."
        )
    return data


def load_record[T: Record](kind: type[T], data: bytes) -> T:
    decode_document_json(data)
    try:
        return kind.model_validate_json(data)
    except ValidationError as error:
        raise CompilerError(
            *(
                Diagnostic("EXPERIMENT_SCHEMA", item["msg"], item["loc"])
                for item in error.errors(include_input=False, include_url=False)
            )
        ) from None


def layout_key(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def selection_for(source: Source, cue: Cue) -> Selection:
    selection = prepare_selection(source)
    if cue == "direct":
        return Selection(source, (Segment("s0", 0, source.text),))
    return selection


def prepare_cases(
    path: Path, manifest: Manifest, mode: Mode, cues: tuple[Cue, ...]
) -> tuple[PreparedCase, ...]:
    root = path.resolve().parent
    prepared: list[PreparedCase] = []
    for case in manifest.cases:
        approval = case.origin.approval
        if case.origin.kind == "statutory" and not (
            approval.source_use
            and approval.reviewer
            and approval.reviewed_on
            and approval.reviewed_on <= date.today()
            and approval.basis
        ):
            raise experiment_error(
                "EXPERIMENT_SOURCE_USE",
                f"{case.id}: statutory acquisition and retention require documented approval.",
            )
        variants: tuple[tuple[Variant, VariantInput], ...] = (("raw", case.raw),)
        if case.layout is not None:
            variants += (("layout", case.layout),)
        raw: Source | None = None
        for variant, entry in variants:
            data = _read_file(
                root, entry.source, min(MAX_EXCERPT_BYTES, MAX_SOURCE_BYTES)
            )
            source = ingest_source(
                "selection",
                data,
                SourceMetadata(
                    statute=case.origin.act,
                    provision=case.origin.provision,
                    url=case.origin.locator
                    if case.origin.locator.startswith("https://")
                    else None,
                    jurisdiction="SG" if case.origin.kind == "statutory" else None,
                ),
            )
            prepare_selection(source)
            if variant == "raw":
                raw = source
            elif raw is not None and (
                layout_key(raw.text) != layout_key(source.text)
                or raw.sha256 == source.sha256
            ):
                raise experiment_error(
                    "EXPERIMENT_LAYOUT",
                    f"{case.id}: layout must change only whitespace and differ from raw.",
                )
            reference = None
            gold = None
            if entry.reference:
                reference = load_record(
                    Reference, _read_file(root, entry.reference, 8192)
                )
                if reference.source_sha256 != source.sha256:
                    raise experiment_error(
                        "REFERENCE_SOURCE",
                        f"{case.id}: reference names a different source.",
                    )
                if reference.annotation:
                    artifact = load_artifact(
                        _read_file(root, reference.annotation, MAX_ARTIFACT_BYTES)
                    )
                    if (
                        len(artifact.artifact.sources) != 1
                        or artifact.artifact.sources[0].sha256 != source.sha256
                    ):
                        raise experiment_error(
                            "REFERENCE_SOURCE",
                            f"{case.id}: annotation AST names a different source.",
                        )
                    if reference.status in REVIEWED:
                        gold = artifact
            replay = {}
            if mode == "replay":
                for cue in cues:
                    if cue not in entry.replay:
                        raise experiment_error(
                            "REPLAY_MISSING",
                            f"{case.id}/{variant}/{cue} has no saved proposal.",
                        )
                    replay[cue] = _read_file(
                        root, entry.replay[cue], MAX_PROPOSAL_BYTES
                    )
            prepared.append(
                PreparedCase(case, variant, source, reference, gold, replay)
            )
    return tuple(prepared)
