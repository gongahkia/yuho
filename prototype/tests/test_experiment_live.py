import json
import shutil
from datetime import date, timedelta
from pathlib import Path

import pytest
from yuho import experiment_live
from yuho.cli import main
from yuho.diagnostics import CompilerError
from yuho.experiment import Settings, run

openai = pytest.importorskip("openai")
httpx = pytest.importorskip("httpx")

MODEL = "gpt-6.1-terra"
FIXTURES = Path(__file__).resolve().parents[1] / "experiments" / "synthetic"


class UnknownTermination(BaseException):
    pass


@pytest.fixture
def live_case(tmp_path, monkeypatch):
    root = shutil.copytree(FIXTURES, tmp_path / "input")
    path = root / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["cases"] = manifest["cases"][:1]
    manifest["cases"][0].pop("layout")
    manifest["cases"][0]["origin"]["approval"] = {
        "source_use": True,
        "provider_transfer": True,
        "reviewer": "Synthetic test only",
        "reviewed_on": date.today().isoformat(),
        "basis": "Test authorization for mocked provider requests",
    }
    manifest["live"] = {
        "approved_models": [MODEL],
        "budget_microusd": 2_000_000,
        "max_requests": 12,
        "max_output_tokens": 1200,
    }
    monkeypatch.setenv("YUHO_ENABLE_LIVE", "1")
    monkeypatch.setenv("OPENAI_API_KEY", "mock-key-do-not-log")
    monkeypatch.setattr(experiment_live, "PRICE_DATE", date.today())

    def save():
        path.write_text(json.dumps(manifest))
        return path

    return save, manifest, (root / "conditional.proposal.json").read_text()


def _response(proposal, *, status="completed", response_model=MODEL, output_tokens=80):
    content = [{"type": "output_text", "text": proposal, "annotations": []}]
    if status == "refusal":
        status = "completed"
        content = [{"type": "refusal", "refusal": "mock refusal"}]
    return {
        "id": "resp_mock",
        "created_at": 0,
        "object": "response",
        "model": response_model,
        "status": status,
        "service_tier": "default",
        "output": [
            {
                "type": "message",
                "id": "msg_mock",
                "role": "assistant",
                "status": status,
                "content": content,
            }
        ],
        "usage": {
            "input_tokens": 900,
            "output_tokens": output_tokens,
            "total_tokens": 900 + output_tokens,
            "input_tokens_details": {"cached_tokens": 100},
            "output_tokens_details": {"reasoning_tokens": 30},
        },
    }


def _mock(
    monkeypatch,
    proposal,
    *,
    status="completed",
    error=None,
    count_tokens=900,
    response_model=MODEL,
    model_status=200,
    count_status=200,
    generation_status=200,
    fault=None,
    timeouts=None,
):
    calls = []

    class FailedDecode(httpx.Response):
        def json(self, **kwargs):
            raise RuntimeError("mock-key-do-not-log Authorization: Bearer test")

    def handler(req):
        body = json.loads(req.content) if req.content else {}
        calls.append((req.method, req.url.path, body))
        if timeouts is not None:
            timeouts.append(req.extensions["timeout"])
        if "/models/" in req.url.path:
            stage = "model_access"
        elif req.url.path.endswith("/input_tokens"):
            stage = "input_count"
        else:
            stage = "generation"
        if fault == (stage, "local_error"):
            return FailedDecode(200, json={})
        if fault == (stage, "interrupted"):
            raise KeyboardInterrupt("mock-key-do-not-log Authorization: Bearer test")
        if fault == (stage, "unknown"):
            raise UnknownTermination()
        if stage == "model_access":
            if model_status != 200:
                return httpx.Response(
                    model_status, json={"error": {"message": "mock-key-do-not-log"}}
                )
            return httpx.Response(
                200,
                json={
                    "id": req.url.path.rsplit("/", 1)[-1],
                    "object": "model",
                    "created": 0,
                    "owned_by": "test",
                },
            )
        if stage == "input_count":
            if count_status != 200:
                return httpx.Response(
                    count_status, json={"error": {"message": "incompatible schema"}}
                )
            return httpx.Response(
                200,
                json={"input_tokens": count_tokens, "object": "response.input_tokens"},
            )
        if error == "timeout":
            raise httpx.ReadTimeout(
                "Authorization: Bearer mock-key-do-not-log", request=req
            )
        if error == "connection":
            raise httpx.ConnectError(
                "Authorization: Bearer mock-key-do-not-log", request=req
            )
        if generation_status != 200:
            return httpx.Response(
                generation_status, json={"error": {"message": "mock-key-do-not-log"}}
            )
        return httpx.Response(
            200, json=_response(proposal, status=status, response_model=response_model)
        )

    def client():
        return openai.OpenAI(
            api_key="test",
            base_url="https://openai.invalid/v1",
            max_retries=2,  # The experiment must override even a retrying client.
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr(experiment_live, "open_client", client)
    return calls


def _journal(path):
    return [
        json.loads(line)
        for line in (path / "request-journal.jsonl").read_text().splitlines()
    ]


@pytest.mark.parametrize(
    ("stage", "outcome", "exception_type", "code", "requests"),
    [
        ("model_access", "local_error", "RuntimeError", "LIVE_UNEXPECTED", 1),
        ("input_count", "local_error", "RuntimeError", "LIVE_UNEXPECTED", 2),
        ("generation", "local_error", "RuntimeError", "LIVE_UNEXPECTED", 3),
        ("generation", "interrupted", "KeyboardInterrupt", "LIVE_INTERRUPTED", 3),
    ],
)
def test_unexpected_live_failures_are_reported(
    live_case,
    tmp_path,
    monkeypatch,
    capsys,
    stage,
    outcome,
    exception_type,
    code,
    requests,
):
    save, _, proposal = live_case
    calls = _mock(monkeypatch, proposal, fault=(stage, outcome))
    path = tmp_path / "out"
    manifest = save()
    assert (
        main(
            [
                "experiment",
                str(manifest),
                "--mode",
                "openai",
                "--live",
                "--model",
                MODEL,
                "--cues",
                "both",
                "--output",
                str(path),
            ]
        )
        == 1
    )
    budget = json.loads((path / "report.json").read_bytes())["budget"]
    rows = json.loads((path / "report.json").read_bytes())["rows"]
    assert len(calls) == budget["requests"] == requests
    assert rows[0]["outcome"] == "operational_failure"
    assert rows[0]["failed_stage"] == "provider_response"
    assert rows[0]["provider"]["stage"] == stage
    assert rows[0]["diagnostics"][0]["code"] == code
    assert rows[1]["diagnostics"][0]["code"] == "LIVE_HALTED"
    assert budget["additional_requests_permitted"] is False
    assert budget["manual_reconciliation_required"] == (stage == "generation")

    events = _journal(path)
    outcomes = [event for event in events if event["event"] == "outcome"]
    assert len(outcomes) == requests
    assert [event["outcome"] for event in outcomes] == ["received"] * (requests - 1) + [
        outcome
    ]
    record = outcomes[-1]
    assert record["exception_type"] == exception_type
    assert record["provider_outcome_known"] is False
    if stage == "generation":
        assert record["accounting_reconciled"] is False
        assert budget["reported_token_cost_estimate_microusd"] is None
        assert (
            budget["unreconciled_microusd"]
            == budget["upper_cost_held_microusd"]
            == record["reserved_microusd"]
            > 0
        )
        assert all(event["event"] != "reconciled" for event in events)
    else:
        assert record["accounting_reconciled"] is None
        assert budget["unreconciled_microusd"] == 0

    result = path / rows[0]["id"] / "result.json"
    assert json.loads(result.read_bytes()) == rows[0]
    captured = capsys.readouterr()
    assert not captured.err and "summary.md" in captured.out
    for file in (
        result,
        path / "report.json",
        path / "summary.md",
        path / "request-journal.jsonl",
    ):
        assert "mock-key-do-not-log" not in file.read_text()
        assert "Authorization:" not in file.read_text()
    assert (manifest.parent / ".yuho-live-synthetic_smoke.json").is_file()


def test_unknown_termination_keeps_the_journal_and_claim(
    live_case, tmp_path, monkeypatch
):
    save, _, proposal = live_case
    calls = _mock(monkeypatch, proposal, fault=("generation", "unknown"))
    output = tmp_path / "out"
    manifest = save()
    settings = Settings("openai", ("direct",), (MODEL,), True)
    with pytest.raises(UnknownTermination):
        run(manifest, output, settings)
    reservation, outcome = _journal(output)[-2:]
    assert reservation["event"] == "reserved" and reservation["microusd"] > 0
    assert (
        outcome["outcome"] == "unknown" and outcome["provider_outcome_known"] is False
    )
    assert outcome["reserved_microusd"] == reservation["microusd"]
    with pytest.raises(CompilerError, match="LIVE_ALREADY_STARTED"):
        run(manifest, tmp_path / "another", settings)
    assert len(calls) == 3


@pytest.mark.parametrize(
    ("blocking", "code"),
    [
        ("flag", "LIVE_OPT_IN"),
        ("environment", "LIVE_OPT_IN"),
        ("credentials", "LIVE_CREDENTIALS"),
        ("source", "LIVE_SOURCE"),
        ("model", "LIVE_MODEL"),
        ("stale", "LIVE_PRICING"),
        ("logging", "LIVE_LOGGING"),
    ],
)
def test_live_auth_prevents_even_model_lookup(
    live_case, tmp_path, monkeypatch, blocking, code
):
    save, manifest, proposal = live_case
    calls = _mock(monkeypatch, proposal)
    live = blocking != "flag"
    model = "gpt-6.2-sol" if blocking == "model" else MODEL
    if blocking == "environment":
        monkeypatch.delenv("YUHO_ENABLE_LIVE")
    if blocking == "credentials":
        monkeypatch.delenv("OPENAI_API_KEY")
    if blocking == "source":
        manifest["cases"][0]["origin"]["approval"]["provider_transfer"] = False
    if blocking == "stale":
        monkeypatch.setattr(
            experiment_live, "PRICE_DATE", date.today() - timedelta(days=31)
        )
    if blocking == "logging":
        monkeypatch.setenv("OPENAI_LOG", "debug")
    with pytest.raises(CompilerError, match=code):
        run(save(), tmp_path / "out", Settings("openai", ("direct",), (model,), live))
    assert calls == [] and not (tmp_path / "out").exists()


def test_sdk_preflight_and_generation_wire_and_usage(live_case, tmp_path, monkeypatch):
    save, manifest, proposal = live_case
    manifest["cases"][0]["layout"] = json.loads(
        (FIXTURES / "manifest.json").read_bytes()
    )["cases"][0]["layout"]
    calls = _mock(monkeypatch, proposal)
    report = run(
        save(),
        tmp_path / "out",
        Settings("openai", ("direct", "segmented"), (MODEL,), True),
    )
    assert report["budget"]["requests"] == 9
    assert report["counts"] == {
        "interpreted": 2,
        "operational_failure": 2,
    }  # Raw saved proposal cannot bind the layout digest.
    model_lookup, count, generation, *rest = calls
    assert model_lookup[0] == "GET"
    assert count[1] == "/v1/responses/input_tokens" and generation[1] == "/v1/responses"
    assert generation[2] | {} == count[2] | {
        "store": False,
        "service_tier": "default",
        "max_output_tokens": 1200,
    }
    assert "reasoning" not in count[2]
    assert generation[2]["text"]["format"]["strict"]
    assert report["provenance"]["prompt_version"] == "yuho.extraction-prompt/v5"
    assert report["provenance"]["proposal_version"] == "yuho.extraction-proposal/v2"
    assert generation[2]["text"]["format"]["name"] == "yuho_extraction_proposal_v2"
    assert (
        json.loads((tmp_path / "out" / "proposal-schema.json").read_bytes())
        == (generation[2]["text"]["format"]["schema"])
    )
    prompt = (tmp_path / "out" / "prompt.txt").read_bytes()
    assert (
        prompt
        == count[2]["instructions"].encode()
        == generation[2]["instructions"].encode()
    )
    assert b"exception_to and refers_to are cross-links" in prompt
    assert "tools" not in generation[2]
    assert len(json.loads(count[2]["input"])["segments"]) == 1
    assert (
        len(json.loads(rest[-1][2]["input"])["segments"]) == 3
    )  # s0 and two CRLF-delimited lines.
    assert (
        "reviewed" not in generation[2]["input"]
        and "reference" not in generation[2]["input"]
    )
    row = report["rows"][0]
    assert row["provider"]["returned_model"] == MODEL
    assert row["provider"]["usage"]["output_tokens_details"]["reasoning_tokens"] == 30
    assert row["provider"]["reported_token_cost_estimate_microusd"] == 1205
    assert report["budget"]["upper_cost_held_microusd"] > 1205
    assert report["budget"]["unreconciled_microusd"] == 0
    assert report["budget"]["manual_reconciliation_required"] is False
    generation = row["provider"]["requests"][-1]
    assert generation["outcome"] == "received"
    assert generation["provider_outcome_known"] and generation["accounting_reconciled"]
    events = _journal(tmp_path / "out")
    assert [
        event["event"] for event in events if event["request"] == generation["request"]
    ] == ["reserved", "outcome", "reconciled"]
    assert "mock-key-do-not-log" not in (tmp_path / "out" / "report.json").read_text()


@pytest.mark.parametrize("output_cap", [4096, 8192])
def test_reasoning_effort_reaches_count_and_generation(
    live_case, tmp_path, monkeypatch, output_cap
):
    save, manifest, proposal = live_case
    model = "gpt-6.2-sol"
    manifest["live"].update(
        approved_models=[model],
        max_requests=3,
        max_output_tokens=output_cap,
        reasoning_effort="low",
    )
    calls = _mock(monkeypatch, proposal, response_model=model)
    report = run(
        save(), tmp_path / "out", Settings("openai", ("direct",), (model,), True)
    )

    _, count, generation = calls
    assert count[2]["reasoning"] == generation[2]["reasoning"] == {"effort": "low"}
    assert generation[2]["max_output_tokens"] == output_cap
    assert report["rows"][0]["provider"]["requested_reasoning_effort"] == "low"
    assert report["counts"] == {"interpreted": 1}


def test_output_cap_above_8192_fails_before_provider_access(
    live_case, tmp_path, monkeypatch
):
    save, manifest, proposal = live_case
    manifest["live"]["max_output_tokens"] = 8193
    calls = _mock(monkeypatch, proposal)
    with pytest.raises(CompilerError, match="less than or equal to 8192"):
        run(save(), tmp_path / "out", Settings("openai", ("direct",), (MODEL,), True))
    assert not calls


@pytest.mark.parametrize(
    ("status", "diagnostic"),
    [("refusal", "PROVIDER_REFUSAL"), ("incomplete", "PROVIDER_INCOMPLETE")],
)
def test_provider_aborts_still_record_usage(
    live_case, tmp_path, monkeypatch, status, diagnostic
):
    save, _, proposal = live_case
    _mock(monkeypatch, proposal, status=status)
    report = run(
        save(), tmp_path / "out", Settings("openai", ("direct",), (MODEL,), True)
    )
    row = report["rows"][0]
    assert (
        row["failed_stage"] == "provider_response"
        and row["diagnostics"][0]["code"] == diagnostic
    )
    assert row["provider"]["usage"]["input_tokens"] == 900


@pytest.mark.parametrize(
    ("limits", "code", "expected_calls"),
    [
        ({"budget_microusd": 1}, "LIVE_BUDGET", 0),
        ({"budget_microusd": 9000}, "LIVE_BUDGET", 3),
        ({"max_requests": 3}, "LIVE_REQUEST_LIMIT", 3),
    ],
)
def test_budget_and_request_limits_before_sending(
    live_case, tmp_path, monkeypatch, limits, code, expected_calls
):
    save, manifest, proposal = live_case
    manifest["live"].update(limits)
    calls = _mock(monkeypatch, proposal)
    report = run(
        save(),
        tmp_path / "out",
        Settings("openai", ("direct", "segmented"), (MODEL,), True),
    )
    assert code in {
        diag["code"] for row in report["rows"] for diag in row["diagnostics"]
    }
    assert len(calls) == expected_calls


def test_generation_extends_only_the_read_timeout(live_case, tmp_path, monkeypatch):
    save, _, proposal = live_case
    timeouts = []
    _mock(monkeypatch, proposal, timeouts=timeouts)
    report = run(
        save(), tmp_path / "out", Settings("openai", ("direct",), (MODEL,), True)
    )
    assert report["counts"] == {"interpreted": 1}
    preflight = {"connect": 15.0, "read": 15.0, "write": 15.0, "pool": 15.0}
    assert timeouts == [preflight, preflight, {**preflight, "read": 120.0}]


@pytest.mark.parametrize(
    ("error", "code", "exception_type"),
    [
        ("timeout", "PROVIDER_TIMEOUT", "APITimeoutError"),
        ("connection", "PROVIDER_ERROR", "APIConnectionError"),
    ],
)
def test_transport_failure_retains_cost_and_never_retries(
    live_case, tmp_path, monkeypatch, error, code, exception_type
):
    save, _, proposal = live_case
    calls = _mock(monkeypatch, proposal, error=error)
    path = tmp_path / "out"
    report = run(save(), path, Settings("openai", ("direct",), (MODEL,), True))
    assert report["budget"]["requests"] == len(calls) == 3
    assert report["rows"][0]["diagnostics"][0]["code"] == code
    record = report["rows"][0]["provider"]["requests"][-1]
    assert record["stage"] == "generation" and record["outcome"] == "provider_error"
    assert (
        report["budget"]["upper_cost_held_microusd"] == record["reserved_microusd"] > 0
    )
    assert record["provider_outcome_known"] is False
    assert record["accounting_reconciled"] is False
    assert report["budget"]["manual_reconciliation_required"]
    assert report["budget"]["additional_requests_permitted"] is False
    assert report["budget"]["reported_token_cost_estimate_microusd"] is None
    events = _journal(path)
    assert events[-2]["event"] == "reserved" and events[-1]["event"] == "outcome"
    assert events[-1]["exception_type"] == exception_type
    assert events[-1]["provider_outcome_known"] is False
    assert events[-1]["accounting_reconciled"] is False
    for file in ("report.json", "request-journal.jsonl", "summary.md"):
        text = (path / file).read_text()
        assert "mock-key-do-not-log" not in text
        assert "Authorization:" not in text


def test_generation_http_error_retains_reservation(live_case, tmp_path, monkeypatch):
    save, _, proposal = live_case
    calls = _mock(monkeypatch, proposal, generation_status=500)
    output = tmp_path / "out"
    report = run(
        save(), output, Settings("openai", ("direct", "segmented"), (MODEL,), True)
    )
    row = report["rows"][0]
    outcome = _journal(output)[-1]
    assert len(calls) == 3
    assert row["diagnostics"][0]["code"] == "PROVIDER_ERROR"
    assert outcome["outcome"] == "provider_error" and outcome["provider_outcome_known"]
    assert outcome["accounting_reconciled"] is False
    assert report["budget"]["unreconciled_microusd"] == outcome["reserved_microusd"] > 0
    assert "mock-key-do-not-log" not in (output / "report.json").read_text()
    assert "mock-key-do-not-log" not in (output / "request-journal.jsonl").read_text()


def test_experiment_id_cannot_send_again_to_a_different_output_after_timeout(
    live_case, tmp_path, monkeypatch
):
    save, _, proposal = live_case
    calls = _mock(monkeypatch, proposal, error="timeout")
    path = save()
    settings = Settings("openai", ("direct",), (MODEL,), True)
    run(path, tmp_path / "out", settings)
    with pytest.raises(CompilerError, match="LIVE_ALREADY_STARTED"):
        run(path, tmp_path / "another", settings)
    assert len(calls) == 3


@pytest.mark.parametrize(
    ("model_status", "count_status", "requests"), [(404, 200, 1), (200, 400, 2)]
)
def test_model_access_or_schema_preflight_error_never_generates(
    live_case, tmp_path, monkeypatch, model_status, count_status, requests
):
    save, _, proposal = live_case
    calls = _mock(
        monkeypatch, proposal, model_status=model_status, count_status=count_status
    )
    report = run(
        save(), tmp_path / "out", Settings("openai", ("direct",), (MODEL,), True)
    )
    assert len(calls) == requests
    assert report["rows"][0]["diagnostics"][0]["message"].startswith(
        "OpenAI returned HTTP"
    )
    assert "mock-key-do-not-log" not in json.dumps(report)


def test_unapproved_returned_model_halts_future_calls(live_case, tmp_path, monkeypatch):
    save, _, proposal = live_case
    calls = _mock(monkeypatch, proposal, response_model="another-model")
    report = run(
        save(),
        tmp_path / "out",
        Settings("openai", ("direct", "segmented"), (MODEL,), True),
    )
    assert report["budget"]["halted"] and len(calls) == 3
    assert report["budget"]["remaining_microusd"] is None
    assert report["rows"][0]["diagnostics"][0]["code"] == "LIVE_USAGE"
    assert report["rows"][1]["diagnostics"][0]["code"] == "LIVE_HALTED"
    events = _journal(tmp_path / "out")
    assert events[-1]["event"] == "reconciliation_failed"
    assert events[-1]["accounting_reconciled"] is False
    assert (
        report["budget"]["unreconciled_microusd"] == events[-2]["reserved_microusd"] > 0
    )


def test_local_failure_after_provider_response_keeps_hold(
    live_case, tmp_path, monkeypatch
):
    save, _, proposal = live_case
    calls = _mock(monkeypatch, proposal)

    def fail(*args, **kwargs):
        raise RuntimeError("mock-key-do-not-log")

    monkeypatch.setattr(openai.types.responses.ResponseUsage, "model_dump", fail)
    output = tmp_path / "out"
    report = run(
        save(), output, Settings("openai", ("direct", "segmented"), (MODEL,), True)
    )
    assert len(calls) == 3
    row = report["rows"][0]
    assert row["diagnostics"][0]["code"] == "LIVE_UNEXPECTED"
    outcome = _journal(output)[-1]
    assert outcome["outcome"] == "received" and outcome["provider_outcome_known"]
    assert outcome["accounting_reconciled"] is False
    assert report["budget"]["manual_reconciliation_required"]
    assert report["budget"]["unreconciled_microusd"] == outcome["reserved_microusd"] > 0
    assert "mock-key-do-not-log" not in (output / "report.json").read_text()
