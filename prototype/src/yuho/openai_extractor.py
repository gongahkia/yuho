from dataclasses import dataclass

from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError, OpenAI
from openai.types.responses import Response, ResponseTextConfigParam

from .diagnostics import CompilerError, Diagnostic
from .extract import PROMPT_VERSION as PROMPT_VERSION
from .extract import ExtractionProposal, Selection, load_proposal
from .proposers import COVERAGE_PROMPT_VERSION as COVERAGE_PROMPT_VERSION
from .proposers import MAX_INPUT_BYTES as MAX_INPUT_BYTES
from .proposers import REPAIR_PROMPT_VERSION as REPAIR_PROMPT_VERSION
from .proposers import build_request
from .repair import Refusal

MAX_OUTPUT_TOKENS = 4096


@dataclass(frozen=True, slots=True)
class PreparedRequest:
    instructions: str
    input: str
    text: ResponseTextConfigParam


def prepare_request(
    selection: Selection, refused: tuple[Refusal, ...] = (), *, checked: bool = False
) -> PreparedRequest:
    """Build a request. `checked` adds what the wording check expects of a draft."""
    request = build_request(selection, refused, checked=checked)
    return PreparedRequest(
        instructions=request.instructions,
        input=request.input,
        text={
            "format": {
                "type": "json_schema",
                "name": "yuho_extraction_proposal_v2",
                "strict": True,
                "schema": request.schema,
            }
        },
    )


@dataclass(frozen=True, slots=True)
class OpenAIExtractor:
    """Explicit SDK integration. A caller supplies the client and approved model."""

    client: OpenAI
    model: str
    retry_transient: bool = False

    def propose(self, selection: Selection) -> ExtractionProposal:
        return load_proposal(self._send(prepare_request(selection)))

    def draft(self, selection: Selection, refused: tuple[Refusal, ...]) -> bytes:
        """Return a proposal for the wording check, or a repair of the last refused one."""
        return self._send(prepare_request(selection, refused, checked=True))

    def _send(self, request: PreparedRequest) -> bytes:
        try:
            response = self.client.with_options(
                max_retries=int(self.retry_transient), timeout=15.0
            ).responses.create(
                model=self.model,
                instructions=request.instructions,
                input=request.input,
                store=False,
                max_output_tokens=MAX_OUTPUT_TOKENS,
                text=request.text,
            )
        except APIError as error:
            raise provider_error(error) from None
        return proposal_bytes(response)


def provider_error(error: APIError) -> CompilerError:
    if isinstance(error, APIStatusError):
        return _error("PROVIDER_ERROR", f"OpenAI returned HTTP {error.status_code}.")
    if isinstance(error, APITimeoutError):
        return _error("PROVIDER_TIMEOUT", "OpenAI request timed out.")
    if isinstance(error, APIConnectionError):
        return _error("PROVIDER_ERROR", "OpenAI connection failure.")
    return _error("PROVIDER_ERROR", "OpenAI request failed.")


def proposal_bytes(response: Response) -> bytes:
    if response.status == "incomplete":
        raise _error("PROVIDER_INCOMPLETE", "OpenAI returned an incomplete response.")
    if response.status != "completed" or response.error is not None:
        raise _error(
            "PROVIDER_ERROR", "OpenAI did not complete the extraction request."
        )
    texts: list[str] = []
    for output in response.output:
        if output.type == "reasoning":
            continue
        if output.type != "message" or output.status != "completed":
            raise _error(
                "PROVIDER_OUTPUT", "OpenAI returned an unexpected output item."
            )
        for item in output.content:
            if item.type == "refusal":
                raise _error(
                    "PROVIDER_REFUSAL",
                    "OpenAI declined to propose an interpretation.",
                )
            if item.type == "output_text":
                texts.append(item.text)
    if len(texts) != 1:
        raise _error(
            "PROVIDER_OUTPUT", "Expected exactly one proposal in the response."
        )
    try:
        data = texts[0].encode("utf-8")
    except UnicodeEncodeError:
        raise _error(
            "PROVIDER_OUTPUT", "Provider proposal is not valid UTF-8."
        ) from None
    return data


def _error(code: str, reason: str) -> CompilerError:
    return CompilerError(Diagnostic(code, reason))
