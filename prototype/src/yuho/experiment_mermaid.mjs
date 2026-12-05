import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

export async function loadMermaid(prefix) {
    const require = createRequire(join(resolve(prefix), "package.json"));
    const { JSDOM } = require("jsdom");
    globalThis.window = new JSDOM("").window;
    globalThis.document = window.document;

    const { default: mermaid } = await import(pathToFileURL(require.resolve("mermaid")).href);
    mermaid.initialize({
        startOnLoad: false,
        securityLevel: "strict",
        flowchart: { htmlLabels: false },
    });
    return {
        mermaid,
        versions: {
            node: process.versions.node,
            mermaid: require("mermaid/package.json").version,
            jsdom: require("jsdom/package.json").version,
        },
    };
}

export async function checkDiagram(mermaid, diagramPath, mapPath) {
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
        assert.deepEqual(ordered, mapping.nodes.map(({ id, parent }) => [id, parent]));
    } else {
        assert.deepEqual([...db.getVertices().keys()], mapping.nodes.map(({ id }) => id));
        assert.deepEqual(
            db.getEdges().map(({ id, start, end }) => [id, start, end]),
            mapping.edges.map(({ id, source, target }) => [id, source, target]),
        );
    }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
    const [prefix, ...files] = process.argv.slice(2);
    const { mermaid, versions } = await loadMermaid(prefix);
    const checks = [];
    while (files.length) {
        const [diagram, map] = files.splice(0, 2);
        try {
            await checkDiagram(mermaid, diagram, map);
            checks.push(true);
        } catch {
            checks.push(false);
        }
    }
    console.log(JSON.stringify({ versions, checks }));
}
