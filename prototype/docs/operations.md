# Offline analysis workflow

Use the Python compiler for raw statutory text. From the repository root, with Python and the locked dependencies already cached:

```sh
uv sync --project prototype --offline --locked --python 3.12
```

## Paste or highlight text

Obtain Mermaid 11.12.2 once and use its local browser bundle. To prepare the assets from the Node package registry:

```sh
npm install --prefix prototype/out/browser-assets --ignore-scripts --save-exact mermaid@11.12.2
```

Start the workbench from the repository root. Open the printed address and stop the server with Ctrl+C.

```sh
uv run --project prototype --offline --locked --python 3.12 yuho serve \
  --mermaid-bundle prototype/out/browser-assets/node_modules/mermaid/dist/mermaid.min.js
```

Paste a provision with its indentation and punctuation. **Analyze text** uses the whole editor. With text highlighted, **Focus in context** finds the corresponding evidence within that full diagram, keeping conditions, qualifications and related provisions available. **Analyze isolated excerpt** compiles the highlighted bytes alone and identifies the result as an excerpt.

Click a diagram node, edge or warning to open its **Source evidence**. Use **Related evidence** to follow a consequence to its governing test or qualification. If an item has multiple anchors, use the byte range buttons to select them individually. Ranges are zero-based, half-open UTF-8 offsets into the analyzed source. The editor highlights the matching text in the full paste.

The workbench accepts requests on IPv4 loopback and serves Mermaid locally. The compiler receives the pasted bytes available to the browser and keeps the analysis in memory. The result shows ambiguous or unsupported regions, unresolved references, and grounded parts of partial interpretations. Where a relationship has no explicit source span, the evidence panel says so.

Use **Open analysis or review JSON** to inspect a saved analysis or an attributed review. The workbench validates it and renders the diagram from the saved AST. Each source opens read-only with its known version and capture details. The result identifies a missing version and distinguishes a saved artifact from an automatic reading. When a review is attached, use **Reading** to switch between the original prediction and its reviewed interpretation. Both versions use the same statute bytes. Clicking an anchored node or edge switches to the cited source, and **Focus in context** can trace an excerpt within an open artifact. **Back to paste** returns to your earlier text.

Explicitly labelled illustrations appear in a separate Mermaid mind map. Select a branch to read its exact source wording. Yuho analyzes the rule text before a clearly marked illustration suffix. When illustrations occur between rule passages, an explicit subsection, exception, explanation or proviso can mark where the rule text resumes. If the boundaries remain unclear, the workbench asks you to select the rule passage. Both diagrams link to the original selection.

For long selections with consecutive, explicitly numbered subsections, the compiler applies its rule length limit to each complete subsection. It uses the full selection to resolve references between subsections. When it cannot interpret the combined rule, it can mark the individual unresolved passages so they remain visible in the diagram.

## Import a saved Penal Code capture

Save the whole Act in Singapore Statutes Online and keep the HTML with its capture record. Run the importer over that local file.

~~~sh
uv run --project prototype --offline --locked --python 3.12 yuho import-sso \
  prototype/out/intake/penal-code.html --output prototype/out/intake/penal-code.zip
~~~

The ZIP indexes every numbered section, the schedule, and the front matter in the saved capture. Its manifest records the archived HTML digest, the displayed version, the generation date, and each selection's path and digest. Selections preserve the wording and punctuation in document order. The import converts HTML spacing and indentation to text and omits editorial amendment notes. Table rows and cells retain half-open UTF-8 byte ranges into each text file, including explanations, illustration headings, examples and other table rows. When consecutively numbered schedule entries match their labelled HTML cells, the manifest records the separate byte ranges of each entry's number and text. Analyzing the intact schedule shows each entry with those ranges while flagging that the schedule's legal effect depends on the provision that invokes it.

Pass the ZIP and its selection ID to the CLI to carry the source context into the AST and diagram map. The command checks the selected member against its recorded size and digest and retains the exact indexed text. The version label and HTML generation label come from the saved capture. Use `--captured-on` and `--in-force-on` with `import-sso` when those dates are known. Keep the original ZIP and HTML with the analysis.

~~~sh
uv run --project prototype --offline --locked --python 3.12 yuho analyze \
  prototype/out/intake/penal-code.zip --sso-selection s378 \
  --output prototype/out/intake/s378-analysis.zip
~~~

Import measures source coverage. Use independently reviewed references to evaluate the interpretation of those selections. Confirm the conditions for use and retention of a capture before sharing it. [Singapore Statutes Online terms](https://sso.agc.gov.sg/Terms-of-Use)

## Save and verify a private analysis

Use an exact UTF-8 excerpt and a new output path in a private local directory. Pass `-` to read the same bytes from stdin. Keep the capture provenance and retention decision with the input. For a scored comparison against a frozen reference, use the [experiment workflow](experiment.md), which pins the origin and reference separately.

```sh
umask 077
uv run --project prototype --offline --locked --python 3.12 yuho analyze \
  prototype/out/intake/selection.txt --output prototype/out/intake/analysis.zip
```

The archive contains the exact selection, its validated AST, Mermaid diagram, source map, and a manifest with the extraction and grounding versions, interpretation status, byte lengths, and SHA-256 digests. The command publishes a complete owner-only file and refuses to overwrite an existing output. Exit status zero means a bundle was written. Read the interpretation status in the manifest to distinguish a complete interpretation from partial results and abstentions.

When present, the illustration mind map and its byte ranges are saved as `illustrations.mmd` and `illustrations.map.json`. `yuho render` also writes the two illustration files alongside its flowchart, using the requested output path as the filename prefix.

If a raw excerpt omits its heading, you can supply its `--statute`, `--jurisdiction` and `--provision` as known. The compiler records this context in the AST and can use the statute and provision to resolve citations. You can also record a known `--version-label`, `--in-force-on` or `--captured-on`. These flags are available for raw `analyze` and `extract` inputs. Bundles carrying provenance include an `interpretation_input_sha256` over the selection digest, context and compiler pass versions. Identical bytes can have different interpretation inputs. Reuse the same context when reproducing the archive.

To verify a bundle, compare each member's byte length and SHA-256 to the manifest. Compare `source.txt` to the input and the embedded source digest in `ast.json`. Run `yuho validate` on the AST and re-render it with `yuho render` to compare the diagram bytes and decoded source map. Test renderer compatibility with the configured Mermaid parser. A second run with the same pinned environment and source bytes can be compared byte for byte while retaining both archives.

## Compare a reviewed reading

Use `yuho review-overlay prediction.ast.json reviewed.ast.json --reviewer 'Study reviewer' --reviewer-kind human --reviewed-on 2026-11-24 --review-status provisional --output review.json` to retain a second reading alongside the original compiler result. Both inputs must be valid semantic ASTs with identical source records, including exact text, provision and version context. The review's ranges therefore identify statutory bytes. If a reviewer works in indented notation, transfer their reading to an AST aligned to the statutory source before pairing it with a prediction.

Choose the status supported by the actual review. Supply `--independent-of-predictions` only when the reviewer formed their reading without seeing the prediction. An adjudicated status requires human attribution. Open the resulting JSON in the local workbench to inspect either reading and its source links.

## Release and transition

1. Package the Python distribution from `prototype/`. Install the wheel into a clean environment and smoke-test `analyze` and `serve` from that install. Run the prototype regression suite with all approved private manifests, the lock check, Ruff, and Mypy. Retain the package digest, exact tool versions and regression report with the release candidate.
2. For release coverage, freeze independently reviewed Penal Code selections across drafting families before predictions. Track strict semantic and evidence matches, abstentions and operational errors separately. Include pasted and highlighted text with realistic copied layouts. Adjudicate scope findings before making claims about fidelity. Keep capture permissions, reference records, and any private artifacts in the approved local storage.
3. Record the accepted release candidate, the previous working version and the paths to both in the cutover record. Archive the existing release manifest, documentation links and verification evidence before changing entry points. If the candidate fails the acceptance checks after a switch, restore the prior entry point and continue to reproduce bundles with the version listed in their manifests.

The workbench and `yuho analyze` use deterministic offline rules. See the [supervised pilot criteria](../../TODO.md#definition-of-done) for readiness checks and the [experiment workflow](experiment.md) for provider approvals and request limits.
