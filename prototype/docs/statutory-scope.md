# Statutory coverage and scope verification

Yuho needs broader candidate discovery and a way to verify each proposed legal
relationship against the complete wording that governs it. An exact source
span shows where the words came from. Scope verification must also establish
what those words modify and whether other material wording was left out.

## Findings from the 6 December 2026 diagnostic

At `bafc72d7`, the rules compiler withheld six selected statutory passages
without proposing an operative rule for any of them. An Astra subagent read
only the passages and the proposal contract, then froze one candidate per
passage. A second Astra subagent compared the rendered diagrams against
provisional source readings with the run identities masked.

| Input | Cases | Outcome |
| --- | ---: | --- |
| Existing rules path | 6 | Six whole abstentions |
| Source-only proposals | 6 | Three faithful structured diagrams, one faithful reading with a material relationship in prose, two grounding rejections |
| Deliberately altered proposals | 4 | Two materially misleading diagrams, two grounding rejections |

- **Connective meaning.** Grounding rejected an effect that preserved an
  `even if` concession. It accepted an altered proposal that cited only
  `if` on the edge and made the conceded circumstance a prerequisite.
- **Attachment.** Grounding accepted a graph that moved a time phrase from
  the fact a court must presume to a condition on the court's duty to presume.
  The cited words were present at the stated source offsets.
- **Completeness.** After the masked review, restoring a missing `if` to a
  rejected control let it pass with one express alternative still missing.
  An appeal with a structured deadline also failed grounding, while an
  exposed version with the complete deadline in its effect label passed.
  Two clips from an older pilot were correctly rejected in the current run.

These are findings about failure mechanisms in a sample selected for prior
abstentions. The reviewer made provisional model judgments. Both configured
Mermaid parsers accepted all 12 diagrams in the primary runs, and Chromium
verified 47 mapped source ranges. The local evidence is under
`prototype/out/candidate-discovery-diagnostic-001/`.

## Paired scope evaluation

Use the [blind review protocol](../../TODO.md#development-and-blind-review-protocol)
when repeating this evaluation. Start with the observed failures as development
examples. Freeze a fresh holdout by Act and drafting form. Include operative
rules, factual passages and genuinely ambiguous attachments. Cover offence elements,
defences and sanctions alongside evidence and procedure as the sample permits.

1. Give a source-only subagent each passage and the proposal contract. Freeze its
   proposed effects, qualifiers, source spans and unresolved readings before
   replay. Have a second reader seal an independent reading before checking
   the first. Record disagreements before either reader sees a diagram.
2. Pair each supported proposal with a version that changes one material
   relationship. Start with the connective, the owner of a time or exception
   phrase, or an omitted alternative. Keep both proposals tied to the same
   source bytes. Replay them offline alongside the rules baseline using the
   existing [experiment runner](experiment.md).
3. Give a separate reviewer the diagrams and clickable evidence with run
   identities masked. Seal the reviewer's answers before revealing the
   frozen readings for grading. Record disagreements as unresolved.
   Model judgments are provisional and do not establish human learning outcomes
   or adjudicated legal fidelity.

A passing pair renders the supported relationship faithfully. The altered
replay must reject, correct or visibly withhold the changed relationship for
the right scope reason. Check that the proposal is otherwise well formed, so a
schema error earns no scope credit. Track faithful relationships visible in the
graph, material scope left in prose, valid abstentions, omissions and misleading
assertions. Count discovery misses and grounding rejections at their own
stages. Use the results to decide which change belongs in the grounding pass and
which recurring relationship, if any, needs a dedicated AST representation.

The first implementation was evaluated on six retained statutory passages
and eight fictional passages. The blinded assessment found one newly
passing pair in the fictional panel. The supported diagram kept a concession
in its effect, and grounding rejected the version that promoted it to a
prerequisite. The statutory panel showed no gain. The ordinary rules path
withheld all six statutory passages, and replay still produced two
misleading diagrams from altered statutory proposals. One passage showed
the express alternatives for a power while losing the common justification
requirement on both. Further coverage work needs to account for the shared
qualification as well as the alternatives. The private evidence is under
`prototype/out/statutory-scope-pairs-001/`.

## Shared qualifications over alternatives

Rules v319 and grounding v95 make a shared qualification visible above
the alternatives it governs. This recovered the exposed justification
example and rejected variants that omitted the threshold, limited it to one
branch, or changed the written disjunction. A time limit written on one
ground stayed with that ground. The same checker verifies a continuing
condition and an explicit conjunction inside a lettered branch.

The first two masked panels found no gain on nine retained statutory
passages. A new fictional panel tested the marked forms. On the delivery
rereview of three frozen fictional pairs, all three intact proposals
rendered faithfully and their altered counterparts failed grounding for
scope. All three also rendered faithfully through the rules path. These are
targeted results with provisional source readings. The inspected statutory
failures include decision-maker belief or satisfaction over a whole
disjunction. That structure was unsupported in this evaluation. Later
[extraction rules](extraction.md) can retain a bounded assessment as one
quoted condition. The local records are under
`prototype/out/shared-qualification-evaluation-001/`
through `prototype/out/shared-qualification-evaluation-004/`.
