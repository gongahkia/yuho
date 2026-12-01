import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";

const require = createRequire(join(resolve(process.argv[2]), "package.json"));
const { JSDOM } = require("jsdom");
const assets = new URL("../src/yuho/workbench/", import.meta.url);
const load = file => readFileSync(new URL(file, assets), "utf8");
const { window } = new JSDOM(load("index.html"), { runScripts: "outside-only" });
const field = id => window.document.getElementById(id);
let bytes, calls = 0;
const node = { id: "n_rule", label: "Rule", anchors: [{ source_id: "selection", start: 0, end: 1 }] };
const payload = { status: "interpreted", issues: [], unresolved_references: 0,
  diagram: "flowchart TD", source_map: { nodes: [node], edges: [] } };
let svg = '<svg><g class="node" id="flowchart-n_rule-0"></g></svg>';
window.TextEncoder = TextEncoder;
window.TextDecoder = TextDecoder;
window.fetch = async (_, options) => {
  bytes = Buffer.from(options.body);
  return { ok: true, json: async () => payload };
};
window.mermaid = {
  initialize: config => assert.equal(config.maxTextSize, 50000),
  render: async () => { calls++; return { svg }; },
};
window.eval(load("workbench.js"));
const editor = field("source");
function paste(value) {
  editor.select();
  const event = new window.Event("paste", { cancelable: true });
  event.clipboardData = { types: ["text/plain"], getData: () => value };
  editor.dispatchEvent(event);
}
async function analyze() {
  field("analyze").click();
  await new Promise(done => setImmediate(done));
}
try {
  for (const [start, end, type, expected] of [
    [1, 2, "deleteContentBackward", "A\nB"],
    [2, 2, "deleteContentBackward", "A\nB"],
    [2, 2, "deleteContentForward", "A\r\nB"],
  ]) {
    paste("A\r\n\nB");
    editor.setSelectionRange(start, end);
    editor.dispatchEvent(new window.InputEvent("beforeinput", { inputType: type }));
    editor.value = "A\nB";
    editor.dispatchEvent(new window.InputEvent("input", { inputType: type }));
    await analyze();
    assert.deepEqual(bytes, Buffer.from(expected));
    assert.equal(field("diagram").querySelector("[data-evidence-id]").dataset.evidenceId, node.id);
  }
  payload.diagram = "x".repeat(50000);
  await analyze();
  assert.equal(field("diagram-error").hidden, true);
  const previous = calls;
  payload.diagram += "x";
  await analyze();
  assert.equal(calls, previous);
  assert.match(field("diagram-error").textContent, /50,000/);
  assert.equal(field("diagram-error").hidden, false);
  assert.equal(field("evidence-item").value, node.id);

  payload.diagram = "flowchart TD";
  svg = "<svg></svg>";
  await analyze();
  assert.equal(field("diagram-error").hidden, false);
  assert.equal(field("diagram").childElementCount, 0);
  assert.equal(field("excerpt").textContent, "A");
} finally {
  window.close();
}
