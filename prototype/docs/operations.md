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

The workbench accepts requests on IPv4 loopback and serves Mermaid locally. The compiler receives the pasted bytes available to the browser and keeps the analysis in memory. The result shows ambiguous or unsupported regions and preserves the grounded parts of partial interpretations. Where a relationship has no explicit source span, the evidence panel says so.
