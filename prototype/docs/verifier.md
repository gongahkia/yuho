# Checking a proposed reading

`yuho extract --extractor replay` grounds a proposed reading in the exact bytes it cites. By default a Boolean group is kept only when the offline rules can derive the same structure. `--generic-checks` replaces that dependence with checks on the wording itself, so a reading of a provision the rules have never seen can still be admitted or refused.

```sh
uv run --project prototype --offline --locked --python 3.12 yuho extract passage.txt \
  --extractor replay --response reading.json --generic-checks \
  --output verified.ast.json --model-reading model.ast.json
```

Both outputs must name new files. The command prints the status of each.

## Two tiers

| Tier | Meaning | Output |
|---|---|---|
| Verified | Every group, condition and legal force is proven by the wording | `--output`, status `interpreted` |
| Model reading | Nothing written contradicts the reading, but the wording cannot prove its grouping | `--model-reading`, written only when it differs from the verified result |
| Stopped | A check refutes the reading | Exit status 1 with the reason, or a withheld region in both outputs |

A model reading never replaces the verified result. Pair the two with `yuho review-overlay verified.ast.json model.ast.json --reviewer 'Replayed reading' --reviewer-kind model --reviewed-on 2026-12-24 --review-status provisional --output review.json` and open the file in the workbench. **Reading** switches between the withheld result and the attributed model reading. The workbench marks a model's reading *Model reading, not verified* and never shows it as the compiler's own interpreted result.

## Checks

Each check reads the source bytes and the proposal. None consults a rule for a particular Act, section or drafting family.

- **Exact quotation.** Every node and link cites an excerpt that occurs once in its segment.
- **Coverage.** Every word of the sentence is quoted by a condition or an effect. Punctuation, list markers and connectives are exempt. A subordinator such as "unless", "whenever" or "until" is exempt only when a link quotes it. A reading that drops an alternative, a condition or a rebuttal fails here.
- **Negation.** A written negation is shown once. A `not` node carries the "does not", and its test quotes only the positive words. A test that quotes the negation again would show the condition as its opposite.
- **Exception cue.** An exception's condition states the excepted case. The cue ("unless", "except", "other than") is quoted on the exception's links. A condition that quotes its own cue reads as the opposite case.
- **Force.** The governing modal limits the effect. "may" cannot support a duty, "must" cannot support a permission, and "shall" cannot support a permission.
- **Connectives.** An `any` group needs a written "or" before its last member and no "and" between members. An `all` group cannot span a written "or". A nested group of the other kind is proven only by list markers, parallel relative clauses or a fronted adjunct.

A group the connective check neither proves nor refutes is withheld from the verified tier and kept in the model reading.

## Worked example

[`examples/verifier`](../examples/verifier) holds four fictional provisions and eight readings. From the repository root:

```sh
uv run --project prototype --offline --locked --python 3.12 \
  python prototype/examples/verifier/run.py prototype/out/verifier-demo
```

```text
depot.faithful             MODEL READING  Grouping not proven by the wording.  [4 groups, longest box 7 words]
power.faithful             VERIFIED       Proven by the wording.  [0 groups, longest box 9 words]
power.may-read-as-must     STOPPED        EVIDENCE_SCOPE: The written “may” cannot support the force “require”. Node "eff".
refund.faithful            VERIFIED       Proven by the wording.  [3 groups, longest box 15 words]
refund.qualifier-moved     MODEL READING  Grouping not proven by the wording.  [2 groups, longest box 15 words]
stall.all-instead-of-any   STOPPED        The written connectives contradict a group in this reading.
stall.faithful             VERIFIED       Proven by the wording.  [1 groups, longest box 14 words]
stall.rebuttal-dropped     STOPPED        EVIDENCE_SCOPE: No condition or effect quotes “, until the contrary is shown,” ...

repair: a refused reading goes back with its reason
round 1  STOPPED        EVIDENCE_SCOPE: No condition or effect quotes “, until the contrary is shown,” ...
round 2  VERIFIED       Proven by the wording.
```

The script writes one JSON file per admitted reading. Open any of them with **Open analysis or review JSON** in the workbench. `tests/test_verifier_example.py` keeps these outcomes true.

## Repair loop

`yuho.repair.propose_and_verify(source, proposer, rounds=3)` asks a proposer for a reading, checks it, and returns every attempt with its tier and reason.

- A **stopped** reading goes back to the proposer with the checker's reason, up to `rounds` requests.
- A **model reading** is kept and never sent back. Asking again would reward deleting structure, because a reading with no groups always passes the connective check. `Attempt.groups` records how much structure each attempt shows.
- A reading can pass every check and still keep a whole sentence in one box. `Attempt.longest` is the word count of the longest box, so a caller can see a coarse reading. It is reported, not judged.
- A malformed proposal is a refusal with its diagnostic. A provider failure is raised.

`ScriptedProposer` replays saved proposals and makes no request. `OpenAIExtractor.draft` sends the latest refused proposal and its reason as data beside the selection, with the [repair prompt](../src/yuho/repair-prompt-v1.txt) appended to the extraction prompt. Every draft for the loop also carries the [coverage prompt](../src/yuho/coverage-prompt-v1.txt), which tells the model what the checks expect: quote every word, keep the actor and modal with the effect, and give each written alternative its own test. No command line option reaches a provider. A caller supplies the SDK client and the approved model.

```python
from yuho.openai_extractor import OpenAIExtractor
from yuho.repair import propose_and_verify
from yuho.source import ingest_source

attempts = propose_and_verify(ingest_source("selection", text), OpenAIExtractor(client, model))
print([(a.tier, a.reason, a.groups) for a in attempts])
```

Any model can propose. A proposer is one method, and `prepare_request` builds the instructions, input and output schema for it. This import needs the `openai` extra.

```python
from yuho.openai_extractor import prepare_request

class MyProposer:
    def draft(self, selection, refused):
        request = prepare_request(selection, refused, checked=True)
        schema = request.text["format"]["schema"]
        return my_model(request.instructions, request.input, schema).encode()
```

The loop is tested with scripted proposals and the SDK over a mock transport. It has not been run through the OpenAI adapter against a live provider.

### With a model as the proposer

Three Claude Sonnet subagents stood in for the provider. Each received the packaged prompt, the output schema and the request input exactly as `prepare_request` builds them, and was told to run nothing. Their transcripts show only reads and writes in their own folders and a directory listing. The passages were the twelve statutory passages of the second and third rounds below and the four fictional provisions of the worked example.

| Passages | After round 1 | After the loop, at most 3 rounds |
| :--- | :--- | :--- |
| 12 statutory | 6 shown (1 verified, 5 model readings), 6 refused | 11 shown (4 verified, 7 model readings), 1 refused |
| 4 fictional | 4 verified | 4 verified |

- Five of the six refusals were repaired, four in one repair and one in two. No repair removed a node or a group.
- Four refusals were coverage: the draft left the subject ("Any person who"), a cue ("Whenever") or a modal phrase unquoted, as the extraction prompt's "shortest excerpt" rule invites.
- The passage still refused after three rounds was stopped each time by the older sentencing check, not by a generic check.
- A tier is not a finding of legal faithfulness. Nobody reviewed these readings. Two verified fictional readings have no groups at all: one is a single definition, one a single effect.
- The statutory passages had already been used to measure the checks, so this run measures the loop, not the checks.

### On passages nothing had seen

A second run used eight provisions from Acts outside every earlier round, written by a separate agent after the code was hashed. One Sonnet subagent drafted with the extraction prompt alone and one with the coverage prompt added. Only the prompt differed.

| Prompt | Shown after the first draft | Shown after at most 3 rounds | Requests |
| :--- | :--- | :--- | :--- |
| Extraction prompt alone | 0 of 8 | 6 of 8 (5 verified, 1 model reading) | 23 |
| With the coverage prompt | 4 of 8 (3 verified, 1 model reading) | 7 of 8 (5 verified, 2 model readings) | 13 |

- The coverage prompt mostly saves rounds. One agent ran each arm, and the same extraction prompt had 6 of 12 shown after the first draft in the first run, so the gap between arms is partly the agent.
- Six first drafts in the first arm were refused for a group that cited no words, with a reason that named no node. A refusal now names its node. That change came after this run and is not measured.

### Are the shown readings right?

A separate agent judged every shown reading from both runs against its passage. It saw the passage and the rendered diagram, and not the tier, the prompt or the code. It is a model, not a lawyer.

| Tier | Readings | Faithful | Coarse | Misleading |
| :--- | :--- | :--- | :--- | :--- |
| Verified | 18 | 12 | 3 | 3 |
| Model reading | 10 | 9 | 0 | 1 |

- **Verified does not mean right.** Three verified readings were judged misleading, all on the passages nothing had seen. The checks prove that the quotes, connectives and force match the wording. They do not prove what an exception or a negation does to the rule.
- Two of those three quoted "other than" inside the exception's condition, so the exception read as everyone except the excluded class. The coverage check had refused the draft that kept the cue on its link, and the repair moved the cue into the condition. The third showed "except for such temporary absences" as an exception to a definition it does not defeat.
- The misleading model reading quoted "does not" inside a test that already sat under `not`.
- The negation and exception cue checks were written after this review. Rescoring the same drafts, they refuse three of the four misleading readings. The fourth still passes as verified. Neither check has been measured on fresh passages.
- A coarse reading keeps a whole definition or power in one box. `Attempt.longest` reports it.

## Measured behaviour

Each round used six statutory passages from Acts outside every earlier round, written after the three changed source files were hashed. A separate agent that could not read the checker wrote one faithful reading and two altered readings per passage, each altered reading changing one relationship: a connective, an attachment, an omission or a force. An altered reading earns credit only when its faithful version is shown.

| Round | Faithful readings shown | Altered readings stopped | Altered readings shown as model readings | Altered readings shown as verified |
| :--- | :--- | :--- | :--- | :--- |
| Second, 6 passages | 4 of 6 (2 verified, 2 model readings) | 6 of 12 | 2 of 12 | 0 of 12 |
| Third, 6 passages | 4 of 6 (1 verified, 3 model readings) | 6 of 12 | 2 of 12 | 0 of 12 |

| Kind of alteration, both rounds | Stopped with credit | Shown as model reading | Stopped without credit |
| :--- | :--- | :--- | :--- |
| Omission | 5 | 0 | 1 |
| Connective | 4 | 0 | 2 |
| Force | 3 | 0 | 3 |
| Attachment | 0 | 4 | 2 |

- An earlier round of six passages was used to find two defects and is not counted. Before `--model-reading` existed, none of its faithful readings was shown.
- In the second round the coverage check wrongly refused two faithful readings over "Whenever" and "until". The subordinator list was widened before the third round, where the coverage check refused no faithful reading.
- In the third round two faithful readings were refused by older checks: an unaccounted "otherwise" and a sentencing condition.
- One third-round omission was withheld in both tiers rather than refused by the coverage check, so its reason is unconfirmed.
- The passages were written from an agent's memory of the provisions, so the wording is approximate. One agent wrote both the faithful and the altered readings. No lawyer reviewed either.
- The passages, readings and scores are private working material and are not in the repository.

## Limits

- **A verified reading can be wrong.** See [the review](#are-the-shown-readings-right). The tier is a statement about the wording, not about the law.
- **Attachment is not detected.** A qualifier moved to govern a different limb contradicts no written connective, so the altered reading reaches the model tier. `refund.qualifier-moved` shows this. The label is the only protection.
- **Older checks still run first.** Ownership checks that predate these flags refused two of six faithful readings in the third round before any tier applied.
- **The checks are opt-in.** Forced on for every extraction, coverage, force and connectives failed 189 of 2,639 tests. That count predates the negation and exception cue checks. Most are groups the rules derive and the wording alone cannot prove, about 50 are coverage refusals and 7 are force mismatches.
- **English connectives only.** The witness reads "and" and "or". It does not parse syntax.
