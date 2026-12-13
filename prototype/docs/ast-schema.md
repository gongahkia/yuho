# Semantic AST

The base schema is `yuho.semantic-ast/v1`. Core v13 adds sanction groups and core v17 adds timing. The other versions through v18 carry quantity and penalty annotations. Read the artifact's `schema_version` to identify its contract.

Every artifact has a `sources` array, one interpretation `status`, an ordered `roots` array of node IDs and a `nodes` array. The node table is flat for decoding and reference checking. Following containment links builds an ordered forest. A node's `kind` selects a closed variant. Unknown fields and implicit scalar coercion are refused.

Each source has an `id`, `text`, and lowercase SHA-256 `sha256` of that text encoded as UTF-8 exactly as retained. `metadata` may be omitted, null or an object with optional `url`, `jurisdiction`, `statute`, `provision` and `provenance` fields. The content digest identifies the bytes. A supplied statute and provision can also supply context for citation resolution. URLs are stored as data. An empty source is valid as a source record. Empty ranges are recoverable through the source API and cannot substantiate material AST content.

The optional `provenance` object can record `version_label` and `generated_label` as the capture identifies them, the original HTML `capture_sha256` and its `selection_id`. Two separate calendar dates can record the version in force on a known day (`in_force_on`) and the day of local capture (`captured_on`). Both use `YYYY-MM-DD`. Omitted fields indicate unknown provenance. A generation label supplies a date reported by the HTML. Dates recorded in context are documentary evidence supplied by the caller. They do not cause Yuho to fetch text or establish when legislation came into effect.

An anchor is `{ "source_id": "selection", "start": 0, "end": 2 }` for bytes `[0, 2)`. A `Link` has `to`, the target node ID, and `anchors`, an ordered nonempty array of evidence ranges. Every node also carries `id` and `anchors`. When several textual regions matter, list the exact ranges in authored order. Byte ranges are independent of JSON quoting, code point indices and terminal display columns.

## Variants

| `kind` | Fields beyond `id`, `kind`, `anchors` | Contract |
| --- | --- | --- |
| `atom` | optional `references` | Condition grounded in quoted source ranges |
| `all`, `any` | `members` | At least two ordered test links. `any` is inclusive. |
| `not` | `operand` | Exactly one test link |
| `effect` | `mode`, optional `references` | `require`, `prohibit`, `permit` or `state` preserves authored modality |
| `conditional` | `condition`, `then`, optional `otherwise` | One test and one governed statement. The optional alternative is a separate explicit statement. |
| `qualified` | `target`, `modifiers` | Owns its target statement and at least one modifier |
| `exception` | `condition`, `target` | Owns its condition. Its non-owning `target` must match the enclosing `qualified` node's target. |
| `subject_to` | `reference` | Owns one reference. The enclosing qualification determines its scope. |
| `definition` | `mode`, `term`, `meaning`, optional `references` | `means`, `includes` or `excludes`. The term and meaning have their own nonempty anchor lists. |
| `reference` | `resolution`, optional `target` | The written reference is recoverable from its anchors. `local` requires a link to a test or statement. `outside_selection` and `unresolved` omit the target. |
| `issue` | `status`, `reason` | Root marking a withheld region as `ambiguous` or `unsupported`, with a short human readable reason |

Tests are `atom`, `all`, `any`, `not`. Statements are `effect`, `conditional`, `qualified`, `definition`. Reference mentions are separate owned nodes. Their optional local target links are non-owning. References can be circular without creating a traversal cycle.

For a supported shared actor with a restrictive relative clause, such as “a custodian who holds a permit must”, use a `conditional` for each affected duty. The `effect` cites the actor noun phrase, the modal and the action in source order. The `then` link cites the modal and action, and the conditional cites its tests and the lettered paragraph. The condition includes an `atom` for the exact relative clause. Any citation inside the relative belongs to that atom. A citation in the actor noun phrase or action belongs to the effect. The relative restricts the same actor as the effect. Other grounds can join it in `all`, with each test retaining its source evidence.

Consumers follow the `condition` link and any `all.members` links to retrieve the governing tests, then follow their `references` links to retrieve citations. In this pattern the actor restriction is the test whose source range falls between the actor noun phrase and modal on the effect. Earlier v1 artifacts can carry the entire qualified actor in a single effect span. These artifacts remain readable under v1 and expose the wording through that span.

An express **only if** limits the affected statement through an `exception` whose condition is the `not` of the stated criterion. Cite the cue on the exception's target link and the criterion on the negation's operand link. Other triggers and exceptions still govern the statement. For **if and only if**, the same shape can express a classification within its stated scope. The classification holds when the criterion holds and is excluded when the criterion fails. Attach any statutory overrides to that scope.

Source IDs and node IDs are unique within their own domains. Identifiers begin with an ASCII letter and contain at most 64 ASCII letters, digits or underscores. Roots are distinct statements or issues and have no containing parent. Each other node has exactly one parent. The validator rejects containment cycles even in disconnected components. IDs survive validation unchanged. Node table order does not determine diagram traversal.

## Interpretation states

- `interpreted` has statement roots and no issue roots.
- `partial` has both statement roots and withheld issue roots.
- `ambiguous` has only issue roots, including at least one `ambiguous` issue.
- `unsupported` has only `unsupported` issue roots.

For partial output, the issue's anchors must cover the whole affected region, including a parent statement if its interpretation depends on the unresolved modifier. Retained evidence must be disjoint from withheld ranges. The author decides what the uncertainty affects. Yuho checks the asserted ranges for consistency. It does not infer missing issues or require every byte to be classified. An issue records the reason for ambiguity. A [review overlay](operations.md#compare-a-reviewed-reading) can pair a separate reading with the original AST.

## Bounds and source maps

JSON input is capped at 1 MiB and 16 structural levels. Artifacts contain at most 16 sources, 128 KiB of total source text, 256 nodes, 1,024 relationships, 2,048 material anchors and 32 levels of semantic containment. These are prototype admission limits. Non-owning links do not increase containment depth. Every range must be in bounds and on UTF-8 code point boundaries, and material evidence must include non-whitespace text.

The view and `yuho.source-map/v1` use `n_<node-id>` for vertices and `e_<owner-id>_<link-number>` for native Mermaid edges, ordered by containment traversal and link order. A map entry retains the originating AST ID and original evidence. An edge also has the precise kind, source and destination. Display escaping and label shortening do not change the byte ranges.

The workbench and diagram exports can display an option beside its shared permission. The reading view folds a root permission's sole local reference into a `scope` edge when it cites the shared opening of another root permission. The edge points from the shared permission to the option and carries the reference's AST ID and all evidence from the original reference and its links. The option opens its specific wording first and retains the shared wording in its source ranges. `yuho inspect` exposes the original AST projection.

The reading view can show a single permission's written approval, instrument, alternatives and common limits with `power_*` links. These links open the wording for that part and retain the permission's AST ID. They describe the scope of that effect. A dotted `wording` edge opens a fragment of an existing label and adds no test or effect. Both views retain the original UTF-8 source.

For bounded unresolved duty scopes, a warning can have dotted `withheld_quote` links to the affected wording and its qualifying phrase. These cards retain the issue's AST ID and open the exact words. A warning about a qualification that could govern either statement can quote both. Quoted wording adds no interpreted duty or condition.

An issue covering a numbered subsection can use the same dotted links for its cited dependency or the written scope of an override. An interpreted statement with `subject_to` instead retains the reference as a child of the qualifier. The reference opens its original wording and can stay unresolved when the target subsection is present but its meaning is withheld.

A numbered subsection can qualify a different statement. An express exclusion uses an `exception` on each affected statement. A discretion to grant relief uses a local `subject_to` reference from each eligible statement to the full permission. The reading view shows these as `may modify` links from the permission to the affected duties. The links open the exact designation and words that confer the power. Conditions and instruments governing the permission stay on the permission. Eligibility leaves the decision to exercise it open.

A reading view can place an ambiguity note beside one conditional rule when that rule's evidence immediately brackets the ambiguous wording in the same source. Only whitespace and commas may separate the ranges. Adjacent ambiguity notes can share the same context. The dotted `scope_note` edge uses `e_<issue-id>_note` and opens the issue's exact source range. The edge records source context and has no effect on the AST or the rule's interpretation.

For a verified general and repeat penalty pair, the reading view can link both sanctions to the same ambiguity note when their interaction remains unresolved. Its `scope_note` edges open the written connector or list delimiter. The retained penalty and condition evidence remains disjoint from the note. The dotted links describe the unresolved relationship and carry no sentencing operation.

When sibling permissions share the same opening byte ranges and the same sole local citation, the reading view can show a single opening card and a branch for each distinct subject. The card takes the first citation vertex ID and links to the shared opening. Its dotted arrow retains the citation to the original power. The branch edges reuse the original mention edge IDs and preserve the citation evidence.

Root conditionals without an express alternative can share a reading view heading when their leading conjuncts have identical structure, exact source ranges and citation targets. Each `shared_test` link opens the common test. Each `shared_case` link opens its remaining conditions first. Cases with identical remaining conditions can display their stated effects together. The renderer keeps the identity of locally cited nodes. An unresolved alternative next to the common wording can link to the heading by a dotted `scope_note`. The semantic projection retains every original conditional and effect.

The reading view can show parallel case subjects and recurring offence qualifiers once through `case_wording` headings. Each heading links to the exact fragments in its cases. Case tests retain their full source ranges. An ambiguous opening item can link to its penalty list with a dotted relationship note when consecutive item labels and source ranges identify one list.

Outside dependencies use an action label when the source identifies what to check. This includes explicit section citations, the meaning of “good faith” and wording about an underlying offence's available punishment or a sentence imposed. Other dependencies say “More context needed”. They show the original phrase when it adds to the owner's wording. All labels retain the same reference ranges and resolution.

For complete examples see [`conditional.json`](../tests/fixtures/conditional.json), [`exception.json`](../tests/fixtures/exception.json) and [`partial.json`](../tests/fixtures/partial.json).

## Semantic AST v2 through v12 annotations

`yuho compile` emits structured quantities and penalties for authored notation.
Run `yuho enrich input.json --output output.json` to add these annotations to
an existing grounded artifact offline. The enriched artifact has the same
sources, status, roots and nodes as its input, plus `quantities` and `penalties` arrays.
`validate`, `inspect` and `render` load v1 through v18. The graph and its source
map still reflect the underlying nodes and links.

A quantity names its owning node and the exact source span that supports it.
It records a decimal value serialized as a string, a unit, an optional
comparison, an optional unit qualifier and an optional explicit period.
The scanner recognizes digits, grouped and decimal amounts, simple English
number words through ninety-nine, durations, person counts and dollar
amounts. An authored number on its own indented line can also be a quantity.
The scanner recognizes explicit comparisons in conventional prefix forms
and forms such as `two or more persons`. It distinguishes `per week`,
`in one week` and `in any continuous period of two weeks`. A month stays a
month. Section numbers, dates, ranges and compound quantities remain in their source
wording. A null comparison means the recognized wording contains no
explicit comparator. Surrounding legal modality stays on the owning node.

Ordinary enrichment writes v3. It recognizes `not exceed` and `do not exceed`
as upper bounds. It leaves percentages and fraction operands in the
source wording without emitting a quantity for just their numeric prefix.
The validator checks saved v2 artifacts with their original quantity
recognizer. Running `enrich` on a v2 artifact recomputes its annotations
and selects the version required by the recognised annotations.

A penalty names its owning effect and provides the exact source span for the
choice. Each sanction identifies `fine` or `imprisonment`, cites its own
wording, and links to a recognized quantity by anchor when exactly one
belongs to the sanction. For a sanction with two bounds, both quantity
records share the penalty's owner and fall within the sanction's anchor.
Life imprisonment carries `life: true`. `single` describes one stated
sanction, `both_required` describes an explicit conjunction and
`one_or_both` describes the explicit permission to select either sanction
or both. A bare disjunction or a qualified alternative stays in the
underlying effect without a structured penalty choice. `All` and `Any`
group tests. An authored `BOTH` condition uses `All` with exactly two members.
An authored penalty group keeps the keyword on the owning effect's evidence
and emits `one_or_both` for `ANY` or `both_required` for `ALL` and `BOTH`.

Enrichment writes v4 when it recognizes a grounded imprisonment range or an
express additional sanction. The two range bounds share the imprisonment
effect's owner. Caning has its own sanction kind and recognizes an explicit
minimum in `stroke` units. Express liability and an express punishment retain
their respective `state` and `require` effects. The v2 and v3 recognizers
continue to validate existing artifacts with their original rules.

Enrichment writes v5 for an express choice between life imprisonment and a
capped term, or for separately grounded fine liability conditional on the
absence of a life sentence. `one_of` records the exclusive prison alternatives.
The finite term owns its cap. The fine belongs to a distinct effect whose owning
conditional carries the exact sentencing criterion.
The same version recognizes a penalty on a lettered category branch where
the governing `shall` is shared. The penalty belongs to the effect that cites
the shared modal and the branch's own sanction wording, and the owning
conditional must cite the category on that branch.

Enrichment writes v6 for an express fine or caning choice. One liability
effect owns both alternatives. When the fine depends on the absence of a
life sentence, the fine sanction carries a separate exact
`condition_anchor`. The condition is absent from the caning sanction.

Enrichment writes v7 when a conditional alternative shares the ordinary
penalty's verb. The ordinary rule must carry the qualification, and the
alternative rule must carry the same switching condition. The validator
checks the exact cue, condition, shared verb, and sanction wording before
assigning penalties to the two effects. Earlier schema versions retain
their original inference rules.

Enrichment writes v8 for consecutive penalty paragraphs that start after
the first letter. The shared modal must introduce the category pair, and
each owning guard must carry its exact category. A skipped label fails the
pair check. The v5 through v7 recognizers still require (a) and (b).

Enrichment writes v9 when a lettered penalty list follows a conditional
interruption between the shared modal and the list. Each effect must
cite the modal and its own sanction wording. Its owning guard must
require both the exact intervening condition and the exact category.
Condition evidence can come from a nested conjunction. Earlier schema
versions retain their original inference rules.

Enrichment writes v10 for an inline condition that interrupts the sentencing
verb. The effect owns the sanction only when its rule carries the exact
interposed conditions as conjuncts. A later branch can share the verb when
the source expressly switches from commission to non-commission of the
same offence and the rule cites that later condition. Each penalty cites
its own sanction range. Earlier schema versions retain their original
inference rules.

Enrichment writes v11 for lettered items that share a complete sentencing
verb. The modal must lead directly into the list. The effect cites its
own sanction wording, and the owning guard cites the exact preceding or
trailing condition. Two express alternative conditions require an
alternative group. Earlier schema versions retain their original
inference rules.

Enrichment writes v12 when a lettered list shares a leading “shall” and
the owning guard cites the exact condition before the item's sentencing
verb. The annotation covers only that item's sanction phrase. A separate
additional sanction keeps its own owner. Version 12 also recognises
“for a term that may extend to” in a contiguous sentencing effect.

The validator recomputes both annotation arrays from existing clause evidence.
Changing a value, bound, scope, sanction choice or source span fails validation
when it disagrees with that evidence. Each array is limited to 2,048 records.

## Sanction groups in v13 and v14

Core v13 adds a `sanction_group` statement with `mode` and ordered
`members`. Members are effects or other sanction groups. `one_of`
represents alternative sentencing options, `all_of` keeps the
consequences that accompany an option together, and `one_or_more`
requires express wording allowing a combination. A member's effect
retains its own modality. An additional liability is a `state` effect.

The group's anchor covers its source wording. Every member link uses
its member's exact anchor. The validator checks the conjunction, the
order and the wording that permits combinations. Enriched v14 adds
typed sanction annotations to supported member effects while retaining
the same group and the same individual owners.

## Caning annotations in v15 and v16

V15 recognises “with caning” as a separate required sanction when it shares
the opening “shall be punished with” in an `all_of` group. V16 also recognises
a standalone caning sentence. An explicit minimum number of strokes belongs
to the caning effect. Earlier artifacts retain their original validation rules.

## Action timing in v17 and v18

A `temporal` node is an action qualifier contained by `qualified`. Its
`relation` is `before`, `after`, `within`, `by`, `until`, `during`, or
`no_later_than`. Its `event` link points to an atom for the written time
reference. The modifier opens the entire timing phrase, including any duration
and directional wording. The event and its link open just the reference to the
event or time. The reading view labels the modifier “TIMING”.

The qualified statement retains the legal force and action. A separately
stated triggering event belongs in a conditional around the timed statement.
For example, “When the order is made, the registrar must file the notice
within three working days after service” has an order-making trigger and a
service-based filing period. A timing node records the source relationship and
supplies no computed deadline or rule about the inclusion of endpoints.

Core v17 carries temporal nodes and can also represent sanction groups. V18
adds the existing enrichment fields while keeping all temporal evidence and
relationships. Artifacts using neither feature retain the earlier versions.
