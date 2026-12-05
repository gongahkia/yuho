# T2B semantic extraction experiment

Use `yuho experiment` to run a fixed manifest through T2A's proposal, grounding
and validation path. Successful abstentions still produce graphs and diagrams.
The run records technical admission separately from comparison with a reviewed
interpretation.

## Reproduce the offline smoke run

Run these commands from the repository root. Use a fresh output directory for
each run. The OpenAI extra is only necessary for SDK tests and live mode.

```sh
workdir=$(mktemp -d)
uv run --project prototype --locked yuho experiment \
  prototype/experiments/synthetic/manifest.json --mode rules \
  --output "$workdir/rules"
uv run --project prototype --locked yuho experiment \
  prototype/experiments/synthetic/manifest.json --mode replay --cues both \
  --output "$workdir/replay"
uv run --project prototype --locked --extra openai pytest -q prototype/tests
```

The manifest includes six fictional provisions and one layout-only variant.
Saved proposals include rules output and conversions of human-authored T1 ASTs.
The conditional has a provisional annotation. The examples exercise the
compiler and runner. They provide no estimate of statutory extraction accuracy
or of whether line cues help an OpenAI model.

The report root contains the exact manifest, prompt, proposal JSON Schema,
settings, `report.json`, and `summary.md`. Per-run-entry directories use
`CASE/VARIANT/MODE_OR_MODEL/CUE`. They contain source bytes, retained proposal
JSON, a validated AST, Mermaid, source map and the entry's `result.json` where
available. The report records SHA-256 hashes and paths. A nonzero exit reports
a preflight or operational failure. The JSON results distinguish provider,
schema/conversion, grounding, structural AST and rendering failures. Source
preflight failures abort the entire manifest before sending it. Semantic
differences and abstentions do not cause a failing exit code.

The existing `diagram.mmd` and `source-map.json` describe the native AST graph.
`product.mmd` and `product.map.json` use the workbench's reading projection.
Where present, illustrations have their own diagram and map. The report records
each artifact's path and digest. `technical.mermaid` and
`technical.product_mermaid` record serialization success.

Pass `--mermaid-prefix PATH` to verify both graphs and any illustration diagram
with Mermaid. The checker compares the parsed nodes and edges against each
saved map and records the Node, Mermaid and jsdom versions in run provenance.
`native_mermaid_parser`, `product_mermaid_parser` and
`illustrations_mermaid_parser` are null for unrequested checks and absent
diagrams. Parser or map disagreement counts as an operational failure. This
check exercises parsed relationships. Browser interaction tests exercise SVG
bindings and source selection.

CI installs the locked dependencies in `prototype/tests/browser` into a
temporary npm prefix. To use the same dependencies locally, copy its two
package manifests into a scratch directory, run
`npm ci --prefix PATH --ignore-scripts --no-audit --no-fund`, then pass the
scratch directory as `--mermaid-prefix` or `YUHO_MERMAID_TEST_PREFIX` for pytest.

## Manifest and reference format

Use `prototype/experiments/synthetic/manifest.json` as the example of
`yuho.experiment/v1`. Files are named by relative path and SHA-256 and must
resolve inside the manifest directory. The manifest records:

| Field | Meaning |
| --- | --- |
| `id`, `cases[].id`, `cases[].partition` | Experiment and case identities and fixed partition. The same case owns both layouts. |
| `origin` | Source kind, Act, provision, locator, version/snapshot, capture date and method. Context beyond the exact selection is currently unsupported. |
| `origin.approval` | Source-use and provider-transfer approvals. A transfer approval requires the reviewer, date and documented basis for the exact captured variants. |
| `raw`, `layout` | Exact UTF-8 bytes and optional separate references and replay files. A layout edit may alter existing whitespace runs or leading and trailing whitespace. Changed words, punctuation and word boundaries fail preflight. |
| `live` | Approved model IDs, budget in millionths of a US dollar, maximum requests, output token cap and optional `reasoning_effort`. Omit for offline-only manifests. |

Freeze the manifest and review plans before seeing predictions. Keep the
reference files separate from the extraction payload. A reference envelope
(`yuho.experiment-reference/v1`) names the exact source digest, annotation AST
file and digest, review status and optional notes. Valid statuses are
`provisional`, `independently_reviewed`, `adjudicated` and `unresolved`.
Scored statuses require a reviewer, review date and an attestation of
independence from the predictions. Reviewers should record conditions,
connectives, modalities, exceptions and their targets, scopes, definitions,
references and any unresolved or materially ambiguous readings. Use Issue
nodes in the AST and the envelope notes to capture the reviewer's uncertainty.
Multiple approved alternative readings remain a manual adjudication case.
Provisional and unresolved reviews never enter the scorer as gold.

For a saved live response, place its `proposal.json` alongside the private
manifest inputs, or in a subdirectory. Add its path and SHA-256 under the
matching case variant's `replay.direct` or `replay.segmented`. Preserve the
recorded cue mode. Run `--mode replay --cues direct` (or `segmented` or
`both`) into a fresh directory. When comparing models, use a separate replay
manifest for each model's proposals. Replay validates the same proposal bytes
through the same compiler passes. Run timing records are expected to vary.

## Scoring and comparison

`yuho.experiment-scoring/v2` reports topology and evidence separately. Each
reviewed score includes `legacy_v1` for reproducibility. V1 embeds normalized
leaf excerpts inside recursive scope signatures, so a different leaf span can
produce differences in its ancestor scopes as well.

V2 compares the containment tree by kind, value and relationship role, then
checks root membership and edges between aligned occurrences. Node IDs and
peer serialization order do not affect the comparison. For source-aligned
inputs, it pairs unique same-kind nodes with equal evidence coverage first.
As a fallback, it allows a unique same-kind pair whose coverage is contained
in the other's. Alignment uses source positions, so repeated wording at
different places remains distinct. Ambiguous pairs stay unresolved. Coverage
containment identifies a candidate correspondence for structural comparison.
It supplies no judgment that the two excerpts express the same proposition.

V3 starts with the v2 pairs and uses containment to disambiguate shared
evidence. For example, two uses of one section citation can be paired
through their separately aligned paragraphs. It pairs unresolved nodes
only when the owning role or aligned children give a unique correspondence
in both directions. Strict checks still compare each node and relationship's
full evidence. The v2 comparator remains available for archived runs.

V4 also breaks a tie between repeated same-kind siblings when their
anchored containment subtrees uniquely distinguish them in both directions.
This covers two modifiers sharing a heading but owning different citations.
The scorer still checks every node and link after alignment. The v3
comparator remains available for archived runs.

V5 pairs repeated local citations when both cite the same span under an
aligned owner and have uniquely matching destinations already aligned by
the scorer. It still compares the evidence on every paired node and link.
The v4 comparator remains available for archived runs.

Each compiled row also has a `yuho.experiment-reading-review/v1` report.
Statements in a partial diagram receive the same claim review as other
asserted statements. Aligned claims report modality and scope disagreements
with the reviewed reference. Unaligned claims and reference omissions remain
visible by node ID. The report compares the wording and status of aligned
warnings and refers differing or unaligned warnings for review. Paraphrases can
require review, so this field measures wording agreement and leaves semantic
judgment to a reviewer. Records without a reviewed reference list the claims
and warnings they display. The existing V5 score and outcome counts remain
available for comparison with archived runs.

`topology_match` and `evidence_match` can be null if the relevant comparison
is incomplete. Evidence compares original anchor groupings on paired nodes
and links, including definition terms and meanings. V2 emits ranges as
`[source index, start, end]` in non-whitespace Unicode code points. The source
map still carries UTF-8 byte offsets. The topology and material categories
flag changed operators, rerouted links, and possible omitted or invented
meaning-bearing nodes. Evidence-only disagreements require manual
adjudication and still fail exact match. A reviewer must decide whether a
changed excerpt alters the proposition.

Strict v2 exact match requires the v1 exact result plus complete topology and
evidence agreement, including relationship evidence. A reviewed exact match
in a partial, ambiguous or unsupported case counts as correct abstention.
Only an exact match with an interpreted result counts as a full
interpretation match. Provision-level flags prompt adjudication. The
comparison report also pairs raw and layout variants, direct and segmented
inputs, and matched configurations across models.

The T2C fourth-run regression uses the exact fictional provider proposal
from `live-direct-fourth` (SHA-256
`8aae25fc34d5dc2011af7b2f4e47970c400739ebdd72da0806935e75957c832c`).
Its independent reference is the manually specified T2C AST (SHA-256
`9292a30788bf22831f292e46607467de4b3a34cb87a7a0d70e75bad928dd7d56`).
These fixtures exercise evidence alignment and scope reporting on a saved
result. They supply no measurement of accuracy on real statutes.

## Live experiment

Only use a locally approved private manifest. Keep its data, run directories
and provider outputs outside public Git. The repository includes no approved
real excerpts. Before a real run, record the legislative snapshot and rights
review for acquisition, retention, and transmission of the exact bytes.
Populate a first small manifest by hand from approved, bounded selections
across at least three Singapore Acts. Cover a conditional, an ALL/ANY scope
case, a proviso, a definition, a cross-reference and an incomplete selection.
Review the applicable SSO terms and separate permissions first. This tranche
does not collect statutory text. [Singapore Statutes Online terms](https://sso.agc.gov.sg/Terms-of-Use)

Start with one reviewed selection and one manifest-approved model. For a raw
selection and both cue settings, set the request cap to five. With a layout
variant, set it to nine. The requested model's access check is shared across
the cases in that run. The command needs the API key already configured in the
environment and an explicit opt-in.

```sh
YUHO_ENABLE_LIVE=1 uv run --project prototype --locked --extra openai \
  yuho experiment /path/to/private/approved-manifest.json \
  --mode openai --live --model gpt-6.1-terra --cues both \
  --output /path/to/private/new-smoke-output
```

Both cues use the same prompt, proposal schema, model and selected source.
`direct` supplies only the full selection, `s0`. `segmented` adds exact
physical line slices from the unchanged T2A segmenter. The provider receives
the source digest and segments. Source metadata, gold annotations and local
paths are kept local.

Live runs request the compact `yuho.extraction-proposal/v2` schema and
archive it alongside the prompt. Its shared evidence table reduces repeated
quotations. The replay loader accepts prior expanded proposals and the
current compact form. Both go through the same source grounding and scoring.
New reports record the grounding version alongside the prompt and scoring
versions.

Live mode requires `--live` and `YUHO_ENABLE_LIVE=1`, documented source
approval, an approved model and a fresh output directory. A private marker
claims the experiment ID once in the manifest directory. The run journal
records each reservation before the request. Keep both files if the run
fails or is interrupted. A later experiment needs separately approved
settings. These controls bound this experiment and do not replace provider
billing controls.

The SDK checks model access and uses the free Responses input-count endpoint
with the same prompt, selection, strict schema, truncation and reasoning effort
used for generation. Omitting `reasoning_effort` uses the provider default.
It sends generation to the OpenAI API host with `store=false`
and Standard tier. Model lookup and token counting use 15-second timeouts.
Generation uses a 120-second read timeout and 15 seconds each for connection,
write and pool acquisition. There are no tools or automatic retries. Every
HTTP attempt counts toward the limit. The runner caps counted input at 32,768
tokens and adds 512 input tokens of headroom to the reservation. Output is reserved to
the configured cap including reasoning tokens. The bound reserves the
published 12-hour cache-write rate and a 10% regional margin. An uncertain
charge after timeout stays held. Missing or inconsistent generation usage,
tier or model halts additional requests. Token-derived estimates use published
Standard rates and reported cached tokens. Responses do not supply an
invoice amount. [OpenAI token counting and usage](https://help.openai.com/en/articles/4936856-understanding-and-counting-tokens)

Standard short-context rates verified on 2026-11-21 are US$1 / US$5 per million
input/output tokens for `gpt-6.1-terra` and US$2 / US$10 for
`gpt-6.2-sol`. Both models list Structured Outputs support. The implemented
price snapshot expires after 30 days. Review and refresh it before a later
run. Access and support for this exact proposal schema in the authorised
project still require a smoke request. A model access check or token count
alone cannot establish live generation compatibility.
[GPT-6.1 Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra)
[GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol)

## Interrupted live runs

The journal records each reservation before the corresponding request. Its
outcome event records `received`, `provider_error`, `local_error`,
`interrupted` or `unknown`. An HTTP error can establish that the provider
returned an error without establishing whether generation incurred a charge.
A timeout reports `PROVIDER_TIMEOUT` and leaves the provider outcome unknown.
Exception records contain the exception class and omit exception messages and
request headers.

When the runner can continue writing files, an unexpected local error or
handled interruption writes the failure to `result.json`, `report.json` and
`summary.md`. The CLI exits nonzero. These failures halt further requests.
A generation reservation without verified reconciliation also halts further
requests and remains held. The report distinguishes a known provider response,
reconciled accounting and a charge that needs manual reconciliation. A sudden
process termination or a journal write failure can leave only a reservation or
an incomplete record. Treat that reservation as potentially charged.

Keep both historical journals, output directories and single-use claims. Review
provider usage or billing records privately before authorising another run.
Until the records resolve the two T2C reservations of 26,730 µUSD each, carry
forward the full 53,460 µUSD (US$0.05346). With no other charges or holds, this
leaves 446,540 µUSD under the cumulative T2C cap and 1,946,540 µUSD under the
T2B cap. Deduct any other settled or uncertain amounts from the applicable cap.

After approving a separate attempt, copy the original manifest to a new
filename in the same private directory. Give the copy a fresh ID, such as
`t2c_fictional_permit_third`, and set `live.budget_microusd` at or below the
smaller remaining allowance of 446,540 µUSD. Keep the same approved fixture and
model, the three-request limit and the 4,096 output-token limit. With
credentials configured locally, use the command below.

```sh
YUHO_ENABLE_LIVE=1 uv run --project prototype --locked --extra openai \
  yuho experiment prototype/out/t2c-smoke/manifest-t2c-third.json \
  --mode openai --live --model gpt-6.1-terra --cues direct \
  --output prototype/out/t2c-smoke/live-direct-third
```

The runner enforces the new manifest's reduced allowance. Accounting across
distinct experiment IDs remains a maintainer responsibility.
