# Semantic AST v1

An artifact has `schema_version` set to `yuho.semantic-ast/v1`, a `sources` array, one interpretation `status`, an ordered `roots` array of node IDs and a `nodes` array. The node table is flat for decoding and reference checking. Following containment links builds an ordered forest. A node's `kind` selects a closed variant. Unknown fields and implicit scalar coercion are refused.

Each source has an `id`, `text`, and lowercase SHA-256 `sha256` of that text encoded as UTF-8 exactly as retained. `metadata` may be omitted, null or an object with optional `url`, `jurisdiction`, `statute` and `provision` fields. Metadata does not contribute to the content digest or the interpretation. URLs are stored as data. An empty source is valid as a source record. Empty ranges are recoverable through the source API and cannot substantiate material AST content.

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

Source IDs and node IDs are unique within their own domains. Identifiers begin with an ASCII letter and contain at most 64 ASCII letters, digits or underscores. Roots are distinct statements or issues and have no containing parent. Each other node has exactly one parent. The validator rejects containment cycles even in disconnected components. IDs survive validation unchanged. Node table order does not determine diagram traversal.

## Interpretation states

- `interpreted` has statement roots and no issue roots.
- `partial` has both statement roots and withheld issue roots.
- `ambiguous` has only issue roots, including at least one `ambiguous` issue.
- `unsupported` has only `unsupported` issue roots.

For partial output, the issue's anchors must cover the whole affected region, including a parent statement if its interpretation depends on the unresolved modifier. Retained evidence must be disjoint from withheld ranges. The author decides what the uncertainty affects. Yuho checks the asserted ranges for consistency. It does not infer missing issues or require every byte to be classified. T1 carries a reason for ambiguity and leaves alternative ASTs to later work.

## Bounds and source maps

JSON input is capped at 1 MiB and 16 structural levels. Artifacts contain at most 16 sources, 128 KiB of total source text, 256 nodes, 1,024 relationships, 2,048 material anchors and 32 levels of semantic containment. These are prototype admission limits. Non-owning links do not increase containment depth. Every range must be in bounds and on UTF-8 code point boundaries, and material evidence must include non-whitespace text.

The view and `yuho.source-map/v1` use `n_<node-id>` for vertices and `e_<owner-id>_<link-number>` for native Mermaid edges, ordered by containment traversal and link order. A map entry retains the originating AST ID and original evidence. An edge also has the precise kind, source and destination. Display escaping and label shortening do not change the byte ranges.

For complete examples see [`conditional.json`](../tests/fixtures/conditional.json), [`exception.json`](../tests/fixtures/exception.json) and [`partial.json`](../tests/fixtures/partial.json).
