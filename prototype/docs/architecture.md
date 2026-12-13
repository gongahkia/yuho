# Compiler foundation

Yuho takes raw statutory English and produces a validated semantic AST, a Mermaid reading view and a map back to the original UTF-8 bytes. A selection can yield an interpretation, a partial result or a source-linked reason for abstaining. The same validator accepts saved and manually authored artifacts. Legal fidelity requires independent review.

## Local use

From `prototype/`, use Python 3.12 or later. This project has its own environment and does not use the legacy build.

```sh
uv sync --locked --python 3.12
uv run --locked yuho validate tests/fixtures/conditional.json
uv run --locked yuho inspect tests/fixtures/exception.json
uv run --locked yuho render tests/fixtures/exception.json --output example.mmd
uv run --locked pytest -q
```

The distribution is named `yuho-prototype`. The `yuho` command above runs inside the Python environment. `validate` and `inspect` write JSON to stdout. `render` writes the diagram and defaults to `OUTPUT.map.json` for the source map. Use `--source-map PATH` to choose a different path. Both files must be new. On an output error Yuho removes files it created during that call. The two files are not published as one filesystem transaction.

Exit codes are 0 for success, 1 for an invalid artifact, and 2 for CLI usage or file errors. Compiler failures include a diagnostic code, message and, when available, a field path and source or node ID. A valid `partial`, `ambiguous` or `unsupported` artifact can be inspected and rendered successfully.

For pasted text or a complete offline analysis archive, see the [offline analysis workflow](operations.md).

## Passes

| Pass | Boundary |
| --- | --- |
| Source | `source.ingest_source` decodes UTF-8 without newline or Unicode normalization. The immutable `Source` retains text, a digest and optional metadata. `recover_bytes` and `recover_text` operate on half-open byte ranges. |
| Segment and recognize | `extract.prepare_selection` supplies the original text and bounded, source-addressable segments. `rules.RulesExtractor` proposes nodes and links. Numbering, punctuation, indentation and the boundaries of illustrations can supply scope evidence. |
| Ground | `extract.ground_proposal` resolves quotations to exact occurrences and checks the source digest. It validates the resulting AST and checks qualifier coverage and the ownership of simple independent duties. |
| Decode saved AST | `validate.load_artifact` checks size, JSON structure, duplicate keys, version and strict tagged types. `Artifact.model_json_schema()` exports the Pydantic schema. |
| Validate | `validate.validate_artifact` checks typed records for source evidence, ownership, cycles, limits and interpretation contracts. Most independent errors are collected. Missing prerequisite structure and resource limits stop the relevant work. |
| Project | `graph.project` visits containment in declared root and operand order. Cross links become edges without expanding their targets. `graph.project_for_rendering` groups permits with a sole local reference and an exact shared opening under a common permission or a shared opening card. `graph.source_map` records the originating AST node and evidence for every emitted item. |
| Serialize | `mermaid.to_mermaid` emits escaped labels, safe IDs and native edge IDs. Native projection labels use a 160-character limit. The reading view can wrap complete labels and show long wording in source-linked cards within a bounded budget. |

The Mermaid view makes guard and consequence roles explicit. For example, a conditional has a `when` edge and a `then` edge. The chart gets an `otherwise` edge only when that relationship is supplied in the AST. An exception points to its exact target. An external reference is shown as an external reference, without an invented expansion.

The AST and graph are separate because a rendering choice should not change the interpretation. The native projection preserves AST topology. The product reading view can group shared conditions, combine repeated citations with distinct local destinations and attach a warning to an unresolved alternative. Inspect the product map to see which ranges a reader opens. The graph carries source records by reference for map generation. The serialized map has source IDs, digests and optional metadata. Recover exact text from the original artifact with a matching digest.

The reading view can display approval, instrument, stated options and shared limits under one statutory power when the source establishes those divisions. These cards quote the source and retain the effect's AST ID. An option describes what the power may cover. It establishes no separate authority. Long exact conditions and effects either display their wording under the owning node or explicitly direct the reader to the full source evidence when the card budget is exhausted. Continuation edges carry wording and do not add conditions.


## Tracing a raw-text rule

Run `yuho analyze selection.txt --trace-rules --output selection.zip` to see the selected recognizer on stderr. Structured candidates must match the complete passage and pass grounding. A trace can include a structured family inside the enclosing segmented pass. The ZIP contains the same artifacts as ordinary analysis. Scope decisions can be inspected in three places.

1. Follow the named recognizer into its captures. Find the condition, consequence or exception constructed from each operative phrase. For a repeated phrase, check which occurrence the evidence names.
2. Follow the owning link in the validated AST. For sequences in the bounded clause grammar, grounding checks the force of each consequence and the evidence for its governing clause and guard. An issue can cover a clause whose meaning was withheld. A reference can point to another rule. A matching number in a different named Act supplies insufficient evidence for a local target.
3. Open the corresponding node and edge in the product source map. The reading view can group shared tests and show unresolved alternatives. Its warning owner follows the supported guard and adjacent source wording. Illustrations have their own map.

For a shared modal followed by lettered actions, start with `_coordinated_actions` in `structured_rules.py` and the paragraph grammar in `coordinated.py`. The [AST contract](ast-schema.md#variants) shows how a restrictive actor guards each effect and owns any citation inside the restriction. A condition introduced inside one paragraph belongs to that paragraph. If a final conjunct stops mid-condition, grounding checks the preceding action against the conjunction and the next paragraph marker before accepting a partial result. An issue can cite both the wording that triggered it and the wider passage affected by it.

For a single clause such as “The registrar may, if the seal is broken, appoint a deputy”, `_interrupted_modal` in `structured_rules.py` matches the bounded form from `modal.py`. The `when` link cites the condition with its cue. The effect cites the actor, modal and action as separate source ranges. The `then` link cites the modal and action. Citations within the condition and action follow their respective owners. The rule requires a complete action and leaves nested or unsettled attachments for abstention.

Procedural lists can place modals inside each lettered paragraph. With a shared introduction and “(a) may” followed by “(b) must”, the graph ties both statements to the common context and keeps their own modalities. A passive consent bar cites the prohibited act and the exception separately. An express discretion phrase stays within its permission, and a factual condition outside that permission guards it.

An express entitlement, liability or factual possibility can carry a state effect with the original wording. “Only if” gives a necessary condition. The bounded rule represents the absence of that condition as an exception to the base claim. In a bar lifted by service of a copy together with notice, both tests retain the same recipient. Satisfying them removes the bar and the cited provision supplies any affirmative authority. A detached paragraph or unfinished list can carry an issue that identifies the surrounding text needed to read it.

When extending a drafting family, exercise the positive example and a neighbouring example that changes just one scope cue, citation authority or layout boundary. Assert the owning relationship and its recovered UTF-8 text in the reading view. The private product regressions read saved source bytes when `YUHO_REPLAY_BUNDLES` points to the Penal Code bundle directory. Frozen comparisons continue to use their reviewed AST references.

## Expanding statutory coverage

Use the [compiler principles](compiler-principles.md) to decide which relationships to verify, how to show uncertainty, and what counts as progress on a fresh provision.

1. Identify a complete operative proposition and its written scope before normalizing its force. Recognize powers, duties, prohibitions and legal effects such as evidentiary status. An unnamed actor in a passive clause stays unnamed. Terms describing the method, authorized instrument or subject matter stay with the proposition even when the compiler leaves their internal wording intact.
2. Keep legal decisions about scope in the deterministic grounding pass. A candidate needs evidence for the bearer, force, action and each governing relationship. Preserve necessary conditions, exceptions and cited dependencies with their own meanings. An embedded modal can describe an eligible document or the content of an order. Its wording can remain visible under the main proposition.
3. Withhold the smallest passage whose scope remains uncertain. Retain a neighboring rule when the source establishes its independence. Record missing statutory context separately from uncertain attachment.
4. Measure transfer with frozen source readings from fresh statutes, grouped by drafting form. Count faithful rule units and useful partial readings, alongside omissions, misleading assertions and correct abstentions. Check UTF-8 evidence and Mermaid acceptance separately. Model judgments can guide development. Use legally reviewed references to establish fidelity for high-stakes use.

The [statutory coverage and scope note](statutory-scope.md) records how source-only proposals recovered missed rules and how grounded diagrams still changed the scope of some rules. See the [development handoff](../../TODO.md) for the current evaluation plan.

## Indentation in IF/THEN review notation

Put each syntax keyword on its own line and indent its body by two spaces. Dedent to close the block. This applies to every keyword, including `IF`, `THEN`, `AND`, `OR`, `UNLESS` and comparison phrases. A multiword phrase such as `NO MORE THAN` is one keyword. Capitalized names and acronyms are ordinary text.

```text
IF
  The application requests
    MORE THAN
      3 permits
  AND
    The applicant holds
      NO MORE THAN
        2 active permits
THEN
  REQUIRE
    Review the application
```

### Comparison words in IF/THEN review notation

Put the threshold, including its unit and applicable period, one level below the comparison keyword. Name the measured quantity above it when the surrounding test needs that context. You can also write a comparison block as a test on its own. The compiler records its bound on that test using the exact bytes.

| Phrase | Meaning | Equivalent source wording |
| --- | --- | --- |
| `MORE THAN` | `>` | more than, exceeds |
| `NO MORE THAN` | `<=` | no more than, not more than, at most |
| `LESS THAN` | `<` | less than, fewer than |
| `AT LEAST` | `>=` | at least, no less than, not less than |
| `EXACTLY` | `=` | exactly, equal to |

Preserve whether the threshold belongs in a condition or a consequence and keep the governing permission or obligation explicit. At a threshold of 40 hours, `NO MORE THAN` includes 40 hours and `LESS THAN` excludes it. A limit in one week and a limit over any continuous two-week period have different scopes. The compiler emits a quantity with the owning clause, comparator, value, unit and any explicit time window. It retains the exact wording in source anchors.

### Parse review notation

`yuho parse example.yh` reads the indented notation and writes a `yuho.review-syntax/v1` JSON tree. Use `yuho parse -` to read stdin. The parser groups an `IF` with its aligned `THEN` and optional `ELSE`. It preserves nested keyword blocks and prose, together with the exact input digest and UTF-8 byte ranges. The syntax tree is the input for later semantic analysis.

Use two spaces for each indentation level. Blank lines can separate sections and blocks. Only a recognized keyword on its own line opens a keyword block. Each keyword needs an indented body. `AND` and `OR` need a preceding item at their indentation. The parser reports syntax errors with a one-based source line number.

Set `YUHO_REVIEW_FIXTURES_MANIFEST` to the private approved fixture manifest when running `pytest -q tests/test_review_parser.py`. This checks fixture bytes against the freeze record and compares the parsed keyword counts and conditional depths to the reviewed displays.

### Compile review notation

`yuho compile example.yh --output example.ast.json` parses the notation and writes a validated semantic AST with structured quantities and penalties. The [enrichment rules](ast-schema.md) determine the schema version. Use `validate`, `inspect`, and `render` on that artifact. Its evidence spans refer to the authored notation. For the private fixtures, the freeze record links that notation to the reviewed statutory excerpts.

Test blocks lower to atoms, `all`, `any`, and `not`. Group mixed connectives with indentation. An `IF` with multiple `AND` consequences produces one conditional per consequence, with the same written condition on each. Nested rules keep their own conditions. `ELSE` supports one statement per branch. Each effect retains its wording, including any alternatives or comparison bounds written inside it.

Use `REQUIRE`, `PERMIT`, `PROHIBIT` or `STATE` for an effect, including inside an `IF` rule. A bare action under `THEN` parses but fails compilation with `REVIEW_LOWERING`. Definitions and scoped statements are described below. Run `pytest -q tests/test_review_compiler.py` with the private fixture manifest to check the semantic tree shapes of the four reviewed drafts.

### Group tests with ANY, ALL and BOTH

Put each member at the same indentation inside the group. `ANY` and `ALL` each accept two or more tests. `ANY` holds when at least one member holds. `ALL` requires every member. `BOTH` requires exactly two tests and both must hold. You can nest a group as one member of another group. The semantic AST records these as `any` or `all` nodes with separate member links and the written keyword as evidence.

```text
IF
  ALL
    An application is filed
    ANY
      The licence is current
      BOTH
        A renewal was filed
        The authority granted an extension
THEN
  PERMIT
    Entry
```

### Write quantities and penalties

Indent a bare number under its clause to declare it as a quantity. Numbers with units and explicitly compared numbers also lower to quantities. Use `per day` or `in any continuous period of 2 weeks` on the amount line to record the applicable time window.

Write a sanction in the consequence it belongs to. Indent bounds under that sanction. Within a sanction, `AND` joins multiple bounds. Put one fine and one imprisonment sanction directly under `ANY` to allow either or both. Use `ALL` or `BOTH` to require both sanctions. The existing `AND` form and the `OR` form with a `Both sanctions` branch are also supported.

```text
IF
  The person is convicted
THEN
  REQUIRE
    ANY
      Imprisonment for a term
        AT LEAST
          3 months
        AND
          NO MORE THAN
            6 months
      A fine
        NO MORE THAN
          $5,000
```

### Qualify a statement

Write each qualifier immediately after its statement at the same indentation. Align a qualifier with an effect to limit that effect. Align it with an entire `IF` after its last branch to limit the complete rule, including each consequence introduced by `AND`. To qualify an individual `AND` consequence, align the qualifier with the statement inside `AND`.

`UNLESS` adds an exception using the written test. `ONLY IF` adds an exception when the test fails, preserving the other conditions on the statement. `SUBJECT TO` takes one statutory citation and an optional scope marker.

To quote supporting wording for an exception, put an `Exception wording` block after the `UNLESS` test at the same indentation as the test. Indent the quotation one level further. Its source span belongs to the exception and its target link. The test keeps its own evidence.

Use `SCOPE` around one statement and its inner qualifiers when another qualifier governs that whole statement. Indent the inner statement and qualifiers inside the block. Align the outer qualifier with `SCOPE`. The formatter emits this boundary when a qualification targets another qualification. The compiler keeps both AST layers and cites the scope marker on the outer target link.

```text
SCOPE
  REQUIRE
    File the report
  UNLESS
    The clerk extends the deadline
SUBJECT TO
  Section 4 of the Filing Regulations
```

```text
IF
  An application is filed
THEN
  IF
    The application is complete
  THEN
    PERMIT
      Issue the licence
    ONLY IF
      The fee is paid
  UNLESS
    Processing is suspended
SUBJECT TO
  Section 4 of the Licensing Regulations
```

The fee condition qualifies the permission. The suspension qualifies the inner rule. Section 4 qualifies the outer rule.

### Define terms and cite provisions

Write the term immediately above `MEANS`, `INCLUDES`, or `EXCLUDES` at the same indentation. Indent the meaning, inclusion, or exclusion. The AST keeps the definition mode and separate evidence for the term and its meaning.

Write `Source reference` at the end of an effect or definition body, or directly beneath a test. Put the citation on the following indented line. A `SUBJECT TO` block takes the citation directly. Add the scope on a final line at the same indentation as the citation.

- `See Reference target 1` resolves to a unique `Reference target 1` label in the excerpt. Indent one statement or test under the label. Forward and backward links are supported.
- `Outside this selection` records a reference outside the excerpt.
- A bare citation or `Unresolved in this selection` keeps the reference unresolved.

```text
IF
  The application is complete
THEN
  REQUIRE
    Retain the report
    Source reference
      Subsection (2)
      See Reference target 1
SUBJECT TO
  Section 4 of the Permit Regulations
  Outside this selection

Reference target 1
  Report
  MEANS
    A statement of the results
```

## Tests and extension point

The six top-level JSON fixtures are manually authored synthetic examples. The tests check expected graph relations independently of Mermaid serialization. Optional Node.js checks exercise workbench interactions and use Mermaid 11.12.2 to compare parsed vertex and edge identities against the source maps.

Set `YUHO_NOTATION_REPLAY_REPORT` to the private baseline replay report to run the nested qualifier regressions for Employment Act sections 38 and 89 and CPFTA section 2.

```sh
parser_dir=$(mktemp -d)
cp tests/browser/package*.json "$parser_dir/"
npm ci --prefix "$parser_dir" --ignore-scripts --no-audit --no-fund
YUHO_MERMAID_TEST_PREFIX="$parser_dir" uv run --locked pytest -q
```

The [extraction foundation](extraction.md) adds a separate versioned proposal contract and resolves candidates into this same semantic AST. Manually authored artifacts continue to enter through `load_artifact`. Keep candidate generation, source segmentation, provider metadata and accuracy evaluation outside the semantic models.

See [the AST contract](ast-schema.md) for the JSON fields and limits.
