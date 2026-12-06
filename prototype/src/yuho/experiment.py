"""Run and report one fixed experiment over exact manifest selections."""

import argparse
import json
import os
import subprocess
from collections import Counter
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from time import perf_counter
from typing import Any

from .analysis import render_analysis
from .diagnostics import CompilerError
from .experiment_inputs import (
    SEGMENTATION_VERSIONS,
    Cue,
    Manifest,
    Mode,
    PreparedCase,
    experiment_error,
    load_record,
    prepare_cases,
    read_bounded,
    selection_for,
)
from .experiment_reading import READING_REVIEW_VERSION, review_reading
from .experiment_score_v5 import SCORING_VERSION, compare
from .extract import (
    COMPACT_PROPOSAL_VERSION,
    GROUNDING_VERSION,
    MAX_PROPOSAL_BYTES,
    PROMPT_VERSION,
    PROPOSAL_VERSION,
    SANCTION_GROUP_PROPOSAL_VERSION,
    TEMPORAL_PROPOSAL_VERSION,
    CompactExtractionProposal,
    ExtractionProposal,
    extraction_prompt,
    ground_proposal,
    load_proposal,
)
from .graph import project, source_map
from .mermaid import to_mermaid
from .rules import RULES_VERSION, RulesExtractor
from .validate import MAX_ARTIFACT_BYTES, ValidatedArtifact

REPORT_VERSION = "yuho.experiment-report/v1"


@dataclass(frozen=True)
class Settings:
    mode: Mode
    cues: tuple[Cue, ...]
    models: tuple[str, ...] = ()
    live: bool = False


def add_command(commands: Any) -> None:
    parser = commands.add_parser(
        "experiment", help="run a versioned extraction experiment"
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--mode", required=True, choices=("rules", "replay", "openai"))
    parser.add_argument("--cues", choices=("direct", "segmented", "both"))
    parser.add_argument("--model", action="append", default=[])
    parser.add_argument("--live", action="store_true")
    parser.add_argument(
        "--mermaid-prefix",
        type=Path,
        help="verify diagrams with Mermaid and jsdom installed at this npm prefix",
    )
    parser.add_argument("--output", type=Path, required=True)


def command(args: argparse.Namespace) -> int:
    mode: Mode = args.mode
    cues: tuple[Cue, ...] = ("segmented",)
    if args.cues == "both" or (args.cues is None and mode == "openai"):
        cues = ("direct", "segmented")
    elif args.cues == "direct":
        cues = ("direct",)
    if mode == "rules" and cues != ("segmented",):
        raise experiment_error(
            "EXPERIMENT_OPTIONS", "Rules use the unchanged T2A segmentation."
        )
    report = run(
        args.manifest,
        args.output,
        Settings(mode, cues, tuple(args.model), args.live),
        mermaid_prefix=args.mermaid_prefix,
    )
    print(f"{args.output / 'summary.md'}")
    return 1 if report["counts"].get("operational_failure") else 0


def json_bytes(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=True, indent=2, sort_keys=True) + "\n"
    ).encode()


def publish(root: Path, path: Path, data: bytes) -> dict[str, str]:
    with path.open("xb") as stream:
        stream.write(data)
    return {
        "path": path.relative_to(root).as_posix(),
        "sha256": sha256(data).hexdigest(),
    }


def _claim_live_run(claim: Path, output: Path, manifest_digest: str) -> None:
    # The experiment identifier is single-use in its private manifest directory.
    try:
        fd = os.open(claim, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise experiment_error(
            "LIVE_ALREADY_STARTED", "This experiment ID already has a live run claim."
        ) from None
    with os.fdopen(fd, "wb") as stream:
        stream.write(
            json_bytes(
                {"manifest_sha256": manifest_digest, "output": str(output.resolve())}
            )
        )
        stream.flush()
        os.fsync(stream.fileno())


def _ground_stage(error: CompilerError) -> str:
    codes = {diagnostic.code for diagnostic in error.diagnostics}
    if any(code.startswith("EVIDENCE_") for code in codes) or codes & {
        "PROPOSAL_SOURCE",
        "UNACCOUNTED_QUALIFIER",
        "WITHHELD_QUALIFIER_SCOPE",
        "GROUP_SCOPE_UNVERIFIED",
        "UNRESOLVED_CONDITION_OWNER",
    }:
        return "source_grounding"
    if any(code.startswith("PROPOSAL_") for code in codes) or "RESOURCE_LIMIT" in codes:
        return "schema_conversion"
    return "ast_validation"


def _diagnose(row: dict[str, Any], stage: str, error: CompilerError) -> None:
    row.update(
        outcome="operational_failure",
        failed_stage=stage,
        diagnostics=[asdict(item) for item in error.diagnostics],
    )


def _parse_diagrams(prefix: Path, *paths: Path) -> tuple[dict[str, str], list[bool]]:
    try:
        completed = subprocess.run(
            [
                "node",
                Path(__file__).with_name("experiment_mermaid.mjs"),
                prefix,
                *paths,
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        payload = json.loads(completed.stdout)
        versions, checks = payload["versions"], payload["checks"]
        if (
            isinstance(versions, dict)
            and set(versions) == {"node", "mermaid", "jsdom"}
            and all(isinstance(value, str) for value in versions.values())
            and isinstance(checks, list)
            and len(checks) * 2 == len(paths)
            and all(isinstance(value, bool) for value in checks)
        ):
            return versions, checks
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        pass
    raise experiment_error(
        "EXPERIMENT_MERMAID_PARSER",
        "Could not run the diagram checker. Supply an npm prefix with Mermaid and jsdom.",
    )


def _compile(
    root: Path,
    directory: Path,
    row: dict[str, Any],
    entry: PreparedCase,
    cue: Cue,
    payload: bytes,
    mermaid_prefix: Path | None,
    parser_versions: dict[str, str] | None,
) -> ValidatedArtifact | None:
    stages = row["technical"]
    files_written = row["artifacts"]
    if len(payload) <= MAX_PROPOSAL_BYTES:
        files_written["proposal"] = publish(root, directory / "proposal.json", payload)
    try:
        proposal = load_proposal(payload)
    except CompilerError as error:
        stages["proposal_schema"] = False
        _diagnose(row, "schema_conversion", error)
        return None
    stages["proposal_schema"] = True
    try:
        valid = ground_proposal(selection_for(entry.source, cue), proposal)
        data = (valid.artifact.model_dump_json() + "\n").encode("utf-8")
        if len(data) > MAX_ARTIFACT_BYTES:
            raise experiment_error(
                "EXPERIMENT_SIZE", "Extracted AST exceeds the T1 artifact byte limit."
            )
    except CompilerError as error:
        stage = _ground_stage(error)
        if stage == "source_grounding":
            stages["grounding"] = False
        if stage == "ast_validation":
            stages["grounding"], stages["ast"] = True, False
        _diagnose(row, stage, error)
        return None
    stages["grounding"], stages["ast"] = True, True
    row["ast_status"] = valid.artifact.status
    files_written["ast"] = publish(root, directory / "ast.json", data)
    try:
        graph = project(valid)
        rendered = to_mermaid(graph).encode("utf-8")
    except CompilerError as error:
        stages["mermaid"] = False
        _diagnose(row, "mermaid_rendering", error)
        return None
    stages["mermaid"] = True
    files_written["mermaid"] = publish(root, directory / "diagram.mmd", rendered)
    files_written["source_map"] = publish(
        root, directory / "source-map.json", json_bytes(source_map(graph))
    )

    try:
        product = render_analysis(valid)
    except CompilerError as error:
        stages["product_mermaid"] = False
        _diagnose(row, "product_rendering", error)
        return None
    stages["product_mermaid"] = True
    files_written["product_mermaid"] = publish(
        root, directory / "product.mmd", product.diagram.encode("utf-8")
    )
    files_written["product_source_map"] = publish(
        root, directory / "product.map.json", json_bytes(product.source_map)
    )
    diagrams = [
        ("native_mermaid_parser", "mermaid", "source_map"),
        ("product_mermaid_parser", "product_mermaid", "product_source_map"),
    ]
    if product.illustrations:
        illustrations = product.illustrations
        files_written["illustrations"] = publish(
            root, directory / "illustrations.mmd", illustrations.diagram.encode("utf-8")
        )
        files_written["illustrations_map"] = publish(
            root,
            directory / "illustrations.map.json",
            json_bytes(illustrations.source_map),
        )
        diagrams.append(
            ("illustrations_mermaid_parser", "illustrations", "illustrations_map")
        )
    row["semantic"] = compare(entry.gold, valid)
    row["reading_review"] = review_reading(entry.gold, valid)
    if mermaid_prefix is not None:
        paths = [
            root / files_written[key]["path"]
            for _, diagram, mapping in diagrams
            for key in (diagram, mapping)
        ]
        try:
            versions, checks = _parse_diagrams(mermaid_prefix, *paths)
            if versions != parser_versions:
                raise experiment_error(
                    "EXPERIMENT_MERMAID_VERSION",
                    "Mermaid parser dependencies changed during the experiment.",
                )
        except CompilerError as error:
            for stage, _, _ in diagrams:
                stages[stage] = False
            _diagnose(row, "mermaid_parser", error)
            return None
        for (stage, _, _), passed in zip(diagrams, checks, strict=True):
            stages[stage] = passed
        if not all(checks):
            _diagnose(
                row,
                "mermaid_parser",
                experiment_error(
                    "EXPERIMENT_MERMAID_DIAGRAM",
                    "Mermaid rejected a diagram or its nodes and edges differed from the source map.",
                ),
            )
            return None

    row["outcome"] = (
        "interpreted" if valid.artifact.status == "interpreted" else "abstention"
    )
    return valid


def _pair(
    left: dict[str, Any],
    right: dict[str, Any],
    predictions: dict[str, ValidatedArtifact],
) -> dict[str, Any]:
    a, b = predictions.get(left["id"]), predictions.get(right["id"])
    score = compare(a, b) if a is not None and b is not None else None
    return {
        "left": left["id"],
        "right": right["id"],
        "ast_structure_agreement": score["topology_match"] if score else None,
        "interpretation_status": [left["ast_status"], right["ast_status"]],
        "technical": [left["technical"], right["technical"]],
        "differences": score["differences"] if score else None,
        "latency_ms": [left["provider_latency_ms"], right["provider_latency_ms"]],
        "reported_token_cost_estimate_microusd": [
            row["provider"].get("reported_token_cost_estimate_microusd")
            for row in (left, right)
        ],
    }


def run(
    manifest_path: Path,
    output: Path,
    settings: Settings,
    *,
    mermaid_prefix: Path | None = None,
) -> dict[str, Any]:
    from .experiment_live import Budget, authorize, open_client, send

    raw_manifest = read_bounded(manifest_path, 128 * 1024)
    manifest = load_record(Manifest, raw_manifest)
    is_openai = settings.mode == "openai"
    if not is_openai and (settings.live or settings.models):
        raise experiment_error(
            "EXPERIMENT_OPTIONS",
            "Live and model settings are only allowed in OpenAI mode.",
        )
    if not settings.cues or len(set(settings.cues)) != len(settings.cues):
        raise experiment_error("EXPERIMENT_OPTIONS", "Choose distinct cue settings.")
    if settings.mode == "rules" and settings.cues != ("segmented",):
        raise experiment_error(
            "EXPERIMENT_OPTIONS", "Rules use the unchanged T2A segmentation."
        )
    if len(set(settings.models)) != len(settings.models):
        raise experiment_error("LIVE_MODEL", "Requested model IDs must be distinct.")
    entries = prepare_cases(manifest_path, manifest, settings.mode, settings.cues)
    parser_versions = None
    if mermaid_prefix is not None:
        parser_versions, _ = _parse_diagrams(mermaid_prefix)
    live_settings = (
        authorize(
            live=settings.live,
            settings=manifest.live,
            models=settings.models,
            cases=entries,
        )
        if is_openai
        else None
    )

    plan = [
        (
            entry,
            model,
            cue,
            Path(entry.case.id) / entry.variant / (model or settings.mode) / cue,
        )
        for entry in entries
        for model in (settings.models if is_openai else (None,))
        for cue in settings.cues
    ]
    prepared = {}
    claim = manifest_path.resolve().parent / f".yuho-live-{manifest.id}.json"
    if is_openai:
        if claim.exists():
            raise experiment_error(
                "LIVE_ALREADY_STARTED",
                "This experiment ID already has a live run claim.",
            )
        try:
            from .openai_extractor import prepare_request
        except ImportError:
            raise experiment_error(
                "LIVE_DEPENDENCY", "Install Yuho's optional openai extra."
            ) from None
        for entry, _, cue, _ in plan:
            key = (entry.source.sha256, cue)
            if key not in prepared:
                prepared[key] = prepare_request(selection_for(entry.source, cue))

    output.mkdir(mode=0o700)
    for _, _, _, relative in plan:
        (output / relative).mkdir(parents=True)
    prompt = extraction_prompt().encode("utf-8")
    manifest_artifact = publish(output, output / "manifest.json", raw_manifest)
    provenance: dict[str, object] = {
        "prompt_version": PROMPT_VERSION,
        "grounding_version": GROUNDING_VERSION,
        "proposal_version": COMPACT_PROPOSAL_VERSION if is_openai else PROPOSAL_VERSION,
        "scoring_version": SCORING_VERSION,
        "reading_review_version": READING_REVIEW_VERSION,
        "mermaid_parser": parser_versions,
        "rules_version": RULES_VERSION,
        "settings": asdict(settings),
        "manifest": manifest_artifact,
        "prompt": publish(output, output / "prompt.txt", prompt),
        "schema": publish(
            output,
            output / "proposal-schema.json",
            json_bytes(
                CompactExtractionProposal.model_json_schema()
                if is_openai
                else ExtractionProposal.model_json_schema()
            ),
        ),
    }
    if not is_openai:
        provenance["additional_proposal_versions"] = [
            SANCTION_GROUP_PROPOSAL_VERSION,
            TEMPORAL_PROPOSAL_VERSION,
        ]
    publish(output, output / "run-settings.json", json_bytes(provenance))
    if live_settings:
        _claim_live_run(claim, output, manifest_artifact["sha256"])
    budget = (
        Budget(live_settings, output / "request-journal.jsonl")
        if live_settings
        else None
    )
    rows = []
    predictions = {}
    access: dict[str, str | None] = {}
    with ExitStack() as stack:
        client = None
        for entry, model, cue, relative in plan:
            directory = output / relative
            row: dict[str, Any] = {
                "id": relative.as_posix(),
                "case": entry.case.id,
                "variant": entry.variant,
                "partition": entry.case.partition,
                "source_sha256": entry.source.sha256,
                "source": entry.case.origin.model_dump(mode="json"),
                "mode": settings.mode,
                "model": model,
                "cue": cue,
                "segmentation_version": SEGMENTATION_VERSIONS[cue],
                "reference_review": entry.reference.status if entry.reference else None,
                "reviewed_reference": entry.gold is not None,
                "ast_status": None,
                "diagnostics": [],
                "failed_stage": None,
                "semantic": None,
                "reading_review": None,
                "replay": settings.mode == "replay",
                "technical": {
                    "source": True,
                    "provider_response": None,
                    "proposal_schema": None,
                    "grounding": None,
                    "ast": None,
                    "mermaid": None,
                    "product_mermaid": None,
                    "native_mermaid_parser": None,
                    "product_mermaid_parser": None,
                    "illustrations_mermaid_parser": None,
                },
                "provider": {},
                "provider_latency_ms": None,
                "provider_total_latency_ms": None,
                "artifacts": {
                    "source": publish(
                        output, directory / "source.txt", entry.source.original_bytes()
                    )
                },
            }
            if entry.gold is not None:
                row["reference_ast_sha256"] = (
                    entry.reference.annotation.sha256
                    if entry.reference and entry.reference.annotation
                    else None
                )
            rows.append(row)
            started = perf_counter()
            try:
                if budget is not None and model is not None:
                    if client is None:
                        row["provider"]["stage"] = "client_setup"
                        budget.check(reserve=0)
                        client = stack.enter_context(open_client())
                    payload = send(
                        client,
                        budget,
                        model,
                        row["id"],
                        prepared[(entry.source.sha256, cue)],
                        row["provider"],
                        access,
                    )
                    row["technical"]["provider_response"] = True
                elif settings.mode == "replay":
                    payload = entry.replay[cue]
                else:
                    proposal = RulesExtractor().propose(
                        selection_for(entry.source, cue)
                    )
                    payload = (proposal.model_dump_json() + "\n").encode("utf-8")
            except CompilerError as error:
                if budget is not None:
                    row["technical"]["provider_response"] = False
                _diagnose(
                    row, "provider_response" if budget else "schema_conversion", error
                )
            except (Exception, KeyboardInterrupt, SystemExit) as error:
                if budget is None:
                    raise
                budget.halted = True
                row["technical"]["provider_response"] = False
                row["provider"]["exception_type"] = type(error).__name__
                interrupted = isinstance(error, (KeyboardInterrupt, SystemExit))
                code = "LIVE_INTERRUPTED" if interrupted else "LIVE_UNEXPECTED"
                message = (
                    "Live experiment was interrupted."
                    if interrupted
                    else "An unexpected local error stopped the live experiment."
                )
                _diagnose(row, "provider_response", experiment_error(code, message))
            else:
                prediction = _compile(
                    output,
                    directory,
                    row,
                    entry,
                    cue,
                    payload,
                    mermaid_prefix,
                    parser_versions,
                )
                if prediction is not None:
                    predictions[row["id"]] = prediction
            row["extract_and_compile_latency_ms"] = round(
                (perf_counter() - started) * 1000, 3
            )
            if row["provider"].get("requests"):
                requests = row["provider"]["requests"]
                latencies = [r["latency_ms"] for r in requests if "latency_ms" in r]
                if latencies:
                    row["provider_total_latency_ms"] = round(sum(latencies), 3)
                row["provider_latency_ms"] = next(
                    (
                        r.get("latency_ms")
                        for r in requests
                        if r["stage"] == "generation"
                    ),
                    None,
                )
            publish(output, directory / "result.json", json_bytes(row))

    indexed = {(r["case"], r["variant"], r["model"], r["cue"]): r for r in rows}
    pairs: dict[str, list] = {
        "raw_vs_layout": [],
        "direct_vs_segmented": [],
        "model_vs_model": [],
    }
    for (case, variant, model, cue), row in indexed.items():
        if (
            variant == "raw"
            and (mate := indexed.get((case, "layout", model, cue))) is not None
        ):
            pairs["raw_vs_layout"].append(_pair(row, mate, predictions))
        if (
            cue == "direct"
            and (mate := indexed.get((case, variant, model, "segmented"))) is not None
        ):
            pairs["direct_vs_segmented"].append(_pair(row, mate, predictions))
    for first, second in combinations(settings.models, 2):
        for (case, variant, model, cue), row in indexed.items():
            if model == first:
                pairs["model_vs_model"].append(
                    _pair(row, indexed[case, variant, second, cue], predictions)
                )
    live_summary = budget.summary() if budget else None
    if live_summary is not None:
        estimates = [
            row["provider"]["reported_token_cost_estimate_microusd"]
            for row in rows
            if "reported_token_cost_estimate_microusd" in row["provider"]
        ]
        live_summary["reported_token_cost_estimate_microusd"] = (
            None
            if not estimates and live_summary["manual_reconciliation_required"]
            else sum(estimates)
        )
    report = {
        "schema_version": REPORT_VERSION,
        "experiment": manifest.id,
        "provenance": provenance,
        "budget": live_summary,
        "counts": dict(Counter(row["outcome"] for row in rows)),
        "rows": rows,
        "comparisons": pairs,
    }
    publish(output, output / "report.json", json_bytes(report))
    publish(output, output / "summary.md", _summary(report).encode("utf-8"))
    return report


def _summary(report: dict[str, Any]) -> str:
    lines = [
        f"# Yuho experiment {report['experiment']}",
        "",
        "| Selection / configuration | Outcome | Failed stage | Diagnostics / semantic differences | Provider ms / estimated µUSD | Diagram |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["rows"]:
        semantic = row["semantic"] or {}
        codes = [diagnostic["code"] for diagnostic in row["diagnostics"]]
        differences_found = list(semantic.get("differences") or {})
        findings = [*codes, *differences_found]
        if semantic and not row["reviewed_reference"]:
            findings.append("no reviewed oracle")
        if semantic.get("critical_errors"):
            findings.append("manual review of critical differences")
        reading = row["reading_review"] or {}
        if reading.get("unmatched_reference_claims") or any(
            claim["needs_review"] for claim in reading.get("claims", ())
        ):
            findings.append("asserted claims need review")
        if reading.get("unmatched_reference_warnings") or any(
            warning["needs_review"] for warning in reading.get("warnings", ())
        ):
            findings.append("warning explanations need review")
        artifact = row["artifacts"].get("product_mermaid")
        link = f"[Mermaid]({artifact['path']})" if artifact else "—"
        cost = row["provider"].get("reported_token_cost_estimate_microusd", "—")
        latency = (
            row["provider_latency_ms"]
            if row["provider_latency_ms"] is not None
            else "—"
        )
        stage = row["failed_stage"] or "—"
        if stage == "provider_response" and row["provider"].get("stage"):
            stage += f" / {row['provider']['stage']}"
        lines.append(
            f"| {row['id']} | {row['ast_status'] or row['outcome']} | {stage} | {', '.join(findings) or '—'} | {latency} / {cost} | {link} |"
        )
    budget = report["budget"]
    if budget and budget["manual_reconciliation_required"]:
        lines += [
            "",
            f"Manual reconciliation required. Unreconciled reservation: {budget['unreconciled_microusd']} µUSD.",
        ]
    lines += [
        "",
        "Pair comparisons record agreement in structure and scope. Reviewed references are required for semantic scores.",
        "",
    ]
    return "\n".join(lines)
