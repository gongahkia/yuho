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

A model reading never replaces the verified result. Pair the two with `yuho review-overlay verified.ast.json model.ast.json --reviewer 'Replayed reading' --reviewer-kind model --reviewed-on 2026-12-24 --review-status provisional --output review.json` and open the file in the workbench. **Reading** switches between the withheld result and the attributed model reading.

## Checks

Each check reads the source bytes and the proposal. None consults a rule for a particular Act, section or drafting family.

- **Exact quotation.** Every node and link cites an excerpt that occurs once in its segment.
- **Coverage.** Every word of the sentence is quoted by a condition or an effect. Punctuation, list markers and connectives are exempt. A subordinator such as "unless", "whenever" or "until" is exempt only when a link quotes it. A reading that drops an alternative, a condition or a rebuttal fails here.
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
depot.faithful             MODEL READING  grouping not proven, shown with a label
power.faithful             VERIFIED       proven by the wording
power.may-read-as-must     STOPPED        The written “may” cannot support the force “require”.
refund.faithful            VERIFIED       proven by the wording
refund.qualifier-moved     MODEL READING  grouping not proven, shown with a label
stall.all-instead-of-any   STOPPED        The written connectives contradict this grouping.
stall.faithful             VERIFIED       proven by the wording
stall.rebuttal-dropped     STOPPED        No condition or effect quotes “, until the contrary is shown,” at bytes [159, 189). Quote or withhold these words.
```

The script writes one JSON file per admitted reading. Open any of them with **Open analysis or review JSON** in the workbench. `tests/test_verifier_example.py` keeps these outcomes true.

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

- **Attachment is not detected.** A qualifier moved to govern a different limb contradicts no written connective, so the altered reading reaches the model tier. `refund.qualifier-moved` shows this. The label is the only protection.
- **Older checks still run first.** Ownership checks that predate these flags refused two of six faithful readings in the third round before any tier applied.
- **The checks are opt-in.** Forced on for every extraction they fail 189 of 2,639 tests. Most are groups the rules derive and the wording alone cannot prove, about 50 are coverage refusals and 7 are force mismatches.
- **English connectives only.** The witness reads "and" and "or". It does not parse syntax.
