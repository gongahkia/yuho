import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [prefix, diagramPath, mapPath] = process.argv.slice(2);
const require = createRequire(join(resolve(prefix), "package.json"));
const { JSDOM } = require("jsdom");
globalThis.window = new JSDOM("").window;
globalThis.document = window.document;

const { default: mermaid } = await import(pathToFileURL(require.resolve("mermaid")).href);
mermaid.initialize({ startOnLoad: false, securityLevel: "strict", flowchart: { htmlLabels: false } });
const text = readFileSync(diagramPath, "utf8");
const mapping = JSON.parse(readFileSync(mapPath, "utf8"));
const { db } = await mermaid.mermaidAPI.getDiagramFromText(text);
if (mapping.schema_version === "yuho.illustration-map/v1") {
    const ordered = [];
    function visit(node, parent = null) {
        ordered.push([node.nodeId, parent]);
        for (const child of node.children) visit(child, node.nodeId);
    }
    visit(db.getMindmap());
    assert.deepEqual(ordered, mapping.nodes.map(({id, parent}) => [id, parent]));
} else {
    assert.deepEqual([...db.getVertices().keys()], mapping.nodes.map(({ id }) => id));
    assert.deepEqual(
        db.getEdges().map(({ id, start, end }) => [id, start, end]),
        mapping.edges.map(({ id, source, target }) => [id, source, target]),
    );
}
