"""Guarded Standard-tier Responses requests for one experiment invocation."""

import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from time import perf_counter
from typing import Any

from .experiment_inputs import LiveSettings, PreparedCase, experiment_error


@dataclass(frozen=True)
class StandardPrice:
    # USD per million tokens, represented in mills to keep arithmetic exact.
    input_mills: int
    cached_mills: int
    output_mills: int
    cache_write_upper_mills: int


PRICE_DATE = date(2026, 11, 21)
PRICES = {
    "gpt-6.1-terra": StandardPrice(1000, 50, 5000, 2500),
    "gpt-6.2-sol": StandardPrice(2000, 100, 10000, 5000),
}
MAX_COUNTED_TOKENS = 32_768
INPUT_HEADROOM = 512
PREFLIGHT_TIMEOUT_SECONDS = 15.0
GENERATION_READ_TIMEOUT_SECONDS = 120.0


def authorize(
    *,
    live: bool,
    settings: LiveSettings | None,
    models: tuple[str, ...],
    cases: tuple[PreparedCase, ...],
) -> LiveSettings:
    if not live or os.environ.get("YUHO_ENABLE_LIVE") != "1":
        raise experiment_error(
            "LIVE_OPT_IN", "OpenAI requires --live and YUHO_ENABLE_LIVE=1."
        )
    if (
        settings is None
        or not models
        or any(
            model not in settings.approved_models or model not in PRICES
            for model in models
        )
    ):
        raise experiment_error(
            "LIVE_MODEL",
            "Each model needs manifest approval and current Standard pricing.",
        )
    if not 0 <= (date.today() - PRICE_DATE).days <= 30:
        raise experiment_error(
            "LIVE_PRICING", "Published Standard prices must be refreshed for live use."
        )
    for entry in cases:
        approval = entry.case.origin.approval
        if (
            not approval.provider_transfer
            or approval.reviewed_on is None
            or approval.reviewed_on > date.today()
        ):
            raise experiment_error(
                "LIVE_SOURCE",
                f"{entry.case.id}: documented provider transfer approval is required.",
            )
    if not os.environ.get("OPENAI_API_KEY", "").strip():
        raise experiment_error(
            "LIVE_CREDENTIALS", "OPENAI_API_KEY is required for opted-in live use."
        )
    if os.environ.get("OPENAI_LOG", "").lower() == "debug":
        raise experiment_error(
            "LIVE_LOGGING",
            "Disable OpenAI SDK debug logging before transmitting private sources.",
        )
    return settings


class Budget:
    """Append each reservation before sending. Failed or unknown charges remain held."""

    def __init__(self, settings: LiveSettings, journal: Path):
        self.settings = settings
        self.journal = journal
        self.requests = 0
        self.held = 0
        self.unreconciled: dict[int, int] = {}
        self.halted = False

    def record(self, event: dict[str, Any]) -> None:
        with self.journal.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    def check(self, *, reserve: int, requests: int = 1) -> None:
        if self.halted:
            raise experiment_error(
                "LIVE_HALTED", "Further live requests are halted for this run."
            )
        if self.requests + requests > self.settings.max_requests:
            raise experiment_error(
                "LIVE_REQUEST_LIMIT", "Experiment request limit reached."
            )
        if self.held + reserve > self.settings.budget_microusd:
            raise experiment_error(
                "LIVE_BUDGET",
                "Potential charges exceed the remaining experiment budget.",
            )

    def reserve(self, stage: str, model: str, case: str, amount: int) -> int:
        self.check(reserve=amount)
        self.requests += 1
        self.held += amount
        if amount:
            self.unreconciled[self.requests] = amount
        self.record(
            {
                "event": "reserved",
                "request": self.requests,
                "stage": stage,
                "model": model,
                "case": case,
                "microusd": amount,
            }
        )
        return self.requests

    def reconcile(
        self, request: int, reserved: int, upper: int, *, consistent: bool
    ) -> bool:
        reconciled = consistent and upper <= reserved
        held = self.held + upper - reserved if reconciled else self.held
        self.record(
            {
                "event": "reconciled" if reconciled else "reconciliation_failed",
                "request": request,
                "usage_upper_microusd": upper,
                "remaining_hold_microusd": held,
                "accounting_reconciled": reconciled,
                "halted": not reconciled,
            }
        )
        self.halted = not reconciled
        if reconciled:
            self.held = held
            del self.unreconciled[request]
        return reconciled

    def summary(self) -> dict[str, Any]:
        return {
            "budget_microusd": self.settings.budget_microusd,
            "upper_cost_held_microusd": self.held,
            "unreconciled_microusd": sum(self.unreconciled.values()),
            "manual_reconciliation_required": bool(self.unreconciled),
            "remaining_microusd": None
            if self.halted
            else self.settings.budget_microusd - self.held,
            "request_limit": self.settings.max_requests,
            "requests": self.requests,
            "halted": self.halted,
            "additional_requests_permitted": (
                not self.halted
                and self.requests < self.settings.max_requests
                and self.held < self.settings.budget_microusd
            ),
            "pricing_as_of": PRICE_DATE.isoformat(),
            "standard_prices_mills_per_million": {
                model: asdict(price) for model, price in PRICES.items()
            },
            "automatic_retries": 0,
        }


def _standard_cost(
    price: StandardPrice, input_tokens: int, output_tokens: int, cached: int = 0
) -> int:
    mills = (
        (input_tokens - cached) * price.input_mills
        + cached * price.cached_mills
        + output_tokens * price.output_mills
    )
    return (mills + 999) // 1000


def _upper_cost(price: StandardPrice, input_tokens: int, output_tokens: int) -> int:
    # Reserve 12-hour cache-write pricing for all input and the regional 10% surcharge.
    mills = (
        input_tokens * price.cache_write_upper_mills
        + output_tokens * price.output_mills
    )
    return (mills * 11 + 9999) // 10000


def open_client() -> Any:
    from openai import DefaultHttpxClient, OpenAI

    return OpenAI(
        base_url="https://api.openai.com/v1",
        max_retries=0,
        timeout=PREFLIGHT_TIMEOUT_SECONDS,
        http_client=DefaultHttpxClient(trust_env=False, follow_redirects=False),
        _strict_response_validation=True,
    )


# The OpenAI transport is imported only when a gated caller requests live operation.
def send(
    client: Any,
    budget: Budget,
    model: str,
    case: str,
    request: Any,
    details: dict[str, Any],
    access: dict[str, str | None],
) -> bytes:
    from httpx import Timeout
    from openai import APIError, APIStatusError

    from .openai_extractor import proposal_bytes, provider_error

    price = PRICES[model]
    max_output = budget.settings.max_output_tokens
    conservative = _upper_cost(price, INPUT_HEADROOM, max_output)
    details["stage"] = "preflight"
    budget.check(reserve=conservative, requests=2 + (model not in access))
    if model in access and access[model] is not None:
        raise experiment_error(
            "LIVE_MODEL_ACCESS", f"Model access check failed for {model}."
        )
    client = client.with_options(max_retries=0, timeout=PREFLIGHT_TIMEOUT_SECONDS)
    records: list[dict[str, Any]] = details.setdefault("requests", [])

    def attempt[T](
        stage: str, operation: Callable[[], T], reserve: int = 0
    ) -> tuple[int, T]:
        details["stage"] = stage
        started = perf_counter()
        number = budget.reserve(stage, model, case, reserve)
        record: dict[str, Any] = {
            "request": number,
            "stage": stage,
            "reserved_microusd": reserve,
            "outcome": "unknown",
            "provider_outcome_known": False,
            "accounting_reconciled": False if reserve else None,
        }
        records.append(record)
        try:
            result = operation()
        except APIError as error:
            record["outcome"] = "provider_error"
            record["provider_outcome_known"] = isinstance(error, APIStatusError)
            record["exception_type"] = type(error).__name__
            raise provider_error(error) from None
        except BaseException as error:
            # Preserve only the exception class in the record. The caller handles
            # ordinary failures and interruptions, and other termination propagates.
            record["exception_type"] = type(error).__name__
            if isinstance(error, (KeyboardInterrupt, SystemExit)):
                record["outcome"] = "interrupted"
            elif isinstance(error, Exception):
                record["outcome"] = "local_error"
            budget.halted = True
            raise
        else:
            record["outcome"] = "received"
            record["provider_outcome_known"] = True
            return number, result
        finally:
            if reserve and record["outcome"] != "received":
                budget.halted = True
            record["latency_ms"] = round((perf_counter() - started) * 1000, 3)
            budget.record({"event": "outcome", **record})

    if model not in access:
        access[model] = "failed"
        _, entry = attempt("model_access", lambda: client.models.retrieve(model))
        if entry.id != model:
            raise experiment_error(
                "LIVE_MODEL_ACCESS", "Provider did not confirm the approved model ID."
            )
        access[model] = None

    options: dict[str, Any] = {
        "model": model,
        "instructions": request.instructions,
        "input": request.input,
        "text": request.text,
        "truncation": "disabled",
    }
    effort = budget.settings.reasoning_effort
    if effort is not None:
        options["reasoning"] = {"effort": effort}
        details["requested_reasoning_effort"] = effort
    _, count = attempt(
        "input_count", lambda: client.responses.input_tokens.count(**options)
    )
    tokens = count.input_tokens
    if type(tokens) is not int or not 0 < tokens <= MAX_COUNTED_TOKENS:
        raise experiment_error(
            "LIVE_COUNT", "Provider did not return a bounded input token count."
        )
    details["preflight_input_tokens"] = tokens
    maximum_input = tokens + INPUT_HEADROOM
    reserve = _upper_cost(price, maximum_input, max_output)
    number, response = attempt(
        "generation",
        lambda: client.responses.create(
            **options,
            store=False,
            service_tier="default",
            max_output_tokens=max_output,
            timeout=Timeout(
                PREFLIGHT_TIMEOUT_SECONDS, read=GENERATION_READ_TIMEOUT_SECONDS
            ),
        ),
        reserve,
    )
    details.update(
        returned_model=response.model,
        provider_status=response.status,
        service_tier=response.service_tier,
    )
    if effort is not None and response.reasoning is not None:
        details["returned_reasoning_effort"] = response.reasoning.effort
    usage = response.usage
    if usage is None:
        budget.halted = True
        raise experiment_error(
            "LIVE_USAGE", "Provider usage is missing. The charge remains reserved."
        )
    details["usage"] = usage.model_dump(mode="json")
    cached = usage.input_tokens_details.cached_tokens
    reasoning = usage.output_tokens_details.reasoning_tokens
    numbers = (
        usage.input_tokens,
        usage.output_tokens,
        usage.total_tokens,
        cached,
        reasoning,
    )
    if any(type(n) is not int or n < 0 for n in numbers):
        budget.halted = True
        raise experiment_error(
            "LIVE_USAGE", "Provider usage is invalid. The charge remains reserved."
        )
    approved_billing = response.model == model and response.service_tier == "default"
    if approved_billing and cached <= usage.input_tokens:
        details["reported_token_cost_estimate_microusd"] = _standard_cost(
            price, usage.input_tokens, usage.output_tokens, cached
        )
    reconciled = budget.reconcile(
        number,
        reserve,
        _upper_cost(price, usage.input_tokens, usage.output_tokens),
        consistent=(
            approved_billing
            and usage.input_tokens <= maximum_input
            and usage.output_tokens <= max_output
            and cached <= usage.input_tokens
            and reasoning <= usage.output_tokens
            and usage.total_tokens == usage.input_tokens + usage.output_tokens
        ),
    )
    records[-1]["accounting_reconciled"] = reconciled
    if not reconciled:
        raise experiment_error(
            "LIVE_USAGE",
            "Provider usage, model or tier differs from the approved bounds.",
        )
    return proposal_bytes(response)
