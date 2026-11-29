# Offline analysis workflow

Use the Python prototype for raw statutory text and keep the project environment separate from the Haskell tools. From the repository root, with Python and the locked dependencies already cached:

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

Paste a provision with its indentation and punctuation. **Analyze text** uses the whole editor. **Analyze selection** uses the highlighted excerpt. Click a diagram node or edge or select it under **Source evidence**. If the item has multiple anchors, use the byte range buttons to select them individually. Ranges are zero-based, half-open UTF-8 offsets relative to the analyzed excerpt. The editor highlights the matching text in the full paste.

The workbench accepts requests on IPv4 loopback and serves Mermaid locally. The compiler receives the pasted bytes available to the browser and keeps the analysis in memory. The result shows ambiguous or unsupported regions, unresolved references, and grounded parts of partial interpretations. Where a relationship has no explicit source span, the evidence panel says so.

Use **Open AST JSON** to inspect a saved analysis or authored reference. The workbench validates it and renders the diagram from the saved AST. Each source opens read-only, and clicking an anchored node or edge switches to the cited provision. **Back to paste** returns to your earlier text.

Explicitly labelled illustrations appear in a separate Mermaid mind map. Select a branch to read its exact source wording. Yuho analyzes the rule text before a clearly marked illustration suffix. When illustrations occur between rule passages, an explicit subsection, exception, explanation or proviso can mark where the rule text resumes. If the boundaries remain unclear, the workbench asks you to select the rule passage. Both diagrams link to the original selection.

For long selections with consecutive, explicitly numbered subsections, the compiler applies its rule length limit to each complete subsection. It uses the full selection to resolve references between subsections. When it cannot interpret the combined rule, it can mark the individual unresolved passages so they remain visible in the diagram.

## Import a saved Penal Code capture

Save the whole Act in Singapore Statutes Online and keep the HTML with its capture record. Run the importer over that local file.

~~~sh
uv run --project prototype --offline --locked --python 3.12 yuho import-sso \
  prototype/out/intake/penal-code.html --output prototype/out/intake/penal-code.zip
~~~

The ZIP indexes every numbered section, the schedule, and the front matter in the saved capture. Its manifest records the archived HTML digest, the displayed version, the generation date, and each selection's path and digest. Selections preserve the wording and punctuation in document order. The import converts HTML spacing and indentation to text and omits editorial amendment notes. Table rows and cells retain half-open UTF-8 byte ranges into each text file, including explanations, illustration headings, examples and other table rows. When consecutively numbered schedule entries match their labelled HTML cells, the manifest records the separate byte ranges of each entry's number and text. Analyzing the intact schedule shows each entry with those ranges while flagging that the schedule's legal effect depends on the provision that invokes it.

Paste a selection from the ZIP into the workbench or pipe it into the CLI. Preserve the original ZIP and the HTML when comparing different analyses of the capture.

~~~sh
unzip -p prototype/out/intake/penal-code.zip selections/s378.txt |
  uv run --project prototype --offline --locked --python 3.12 yuho analyze - \
    --provision 378 --output prototype/out/intake/s378-analysis.zip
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

When present, the illustration mind map and its byte ranges are saved as \`illustrations.mmd\` and \`illustrations.map.json\`. \`yuho render\` also writes the two illustration files alongside its flowchart, using the requested output path as the filename prefix.

If a known statutory excerpt omits its section heading, you can supply a label such as `--provision '175A(10)'`. The compiler keeps the label in the AST's source metadata and uses it to distinguish citations to other provisions. The selection bytes stay unchanged. Reuse the same context when reproducing the archive.

To verify a bundle, compare each member's byte length and SHA-256 to the manifest. Compare `source.txt` to the input and the embedded source digest in `ast.json`. Run `yuho validate` on the AST and re-render it with `yuho render` to compare the diagram bytes and decoded source map. Test renderer compatibility with the configured Mermaid parser. A second run with the same pinned environment and source bytes can be compared byte for byte while retaining both archives.

## Release and transition

1. Package the Python distribution from `prototype/`. Install the wheel into a clean environment and smoke-test `analyze` and `serve` from that install. Run the prototype regression suite with all approved private manifests, the lock check, Ruff, and Mypy. Retain the package digest, exact tool versions and regression report with the release candidate.
2. For release coverage, freeze independently reviewed Penal Code selections across drafting families before predictions. Track strict semantic and evidence matches, abstentions and operational errors separately. Include pasted and highlighted text with realistic copied layouts. Adjudicate scope findings before making claims about fidelity. Keep capture permissions, reference records, and any private artifacts in the approved local storage.
3. Introduce the Python workflow alongside the Haskell release. Document `uv run --project prototype` as the entry point for raw-text analysis so it is clear which `yuho` executable is in use. Keep the [Haskell CLI](../../docs/cli-reference.md) and its `.yh` inputs, native diagrams and scenario workflows available during this period. Its `make verify` checks the original compiler, protocols, conformance, corpus and release distribution.
4. Before switching defaults, enumerate existing commands and consumers that need to keep working. Verify replacement behavior for each workflow selected for migration and provide tested examples and stable links. The [Lean theorems and conformance checks](../../docs/mechanisation.md) and the [reduced Haskell SDK](../../release/reduced-sdk/) retain their own contracts and verification. Any migration of those consumers needs its own compatibility work and approval.
5. Record the accepted release candidate, the previous working version and the paths to both in the cutover record. Archive the existing release manifest, documentation links and verification evidence before changing entry points. If the candidate fails the acceptance checks after a switch, restore the prior entry point and continue to reproduce bundles with the version listed in their manifests.

The current release candidate workflow uses deterministic offline rules. Provider extraction continues through the approval and request limits in the [experiment workflow](experiment.md).
