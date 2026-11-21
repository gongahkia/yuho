import json
from dataclasses import dataclass
from importlib.resources import files

from openai import APIConnectionError, APIError, APIStatusError, OpenAI

from .diagnostics import CompilerError, Diagnostic
from .extract import ExtractionProposal, Selection, load_proposal

MAX_INPUT_BYTES = 16 * 1024
MAX_OUTPUT_TOKENS = 4096


@dataclass(frozen=True, slots=True)
class OpenAIExtractor:
    """Explicit SDK integration. A caller supplies the client and approved model."""

    client: OpenAI
    model: str
    retry_transient: bool = False

    def propose(self, selection: Selection) -> ExtractionProposal:
        prompt = (
            files("yuho")
            .joinpath("extraction-prompt-v1.txt")
            .read_text(encoding="utf-8")
        )
        payload = json.dumps(
            {
                "source_sha256": selection.source.sha256,
                "segments": [
                    {"id": segment.id, "text": segment.text}
                    for segment in selection.segments
                ],
            },
            ensure_ascii=False,
        )
        if len(payload.encode("utf-8")) > MAX_INPUT_BYTES:
            raise _error(
                "RESOURCE_LIMIT", "Provider selection and segments exceed 16 KiB."
            )
        try:
            response = self.client.with_options(
                max_retries=int(self.retry_transient), timeout=15.0
            ).responses.create(
                model=self.model,
                instructions=prompt,
                input=payload,
                store=False,
                max_output_tokens=MAX_OUTPUT_TOKENS,
                text={
                    "format": {
                        "type": "json_schema",
                        "name": "yuho_extraction_proposal_v1",
                        "strict": True,
                        "schema": ExtractionProposal.model_json_schema(),
                    }
                },
            )
        except APIStatusError as error:
            raise _error(
                "PROVIDER_ERROR", f"OpenAI returned HTTP {error.status_code}."
            ) from None
        except APIConnectionError:
            raise _error(
                "PROVIDER_ERROR", "OpenAI connection or timeout failure."
            ) from None
        except APIError:
            raise _error("PROVIDER_ERROR", "OpenAI request failed.") from None

        if response.status == "incomplete":
            raise _error(
                "PROVIDER_INCOMPLETE", "OpenAI returned an incomplete response."
            )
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
        return load_proposal(data)


def _error(code: str, reason: str) -> CompilerError:
    return CompilerError(Diagnostic(code, reason))
