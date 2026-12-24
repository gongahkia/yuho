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
let requests = 0;
const node = { id: "n_rule", label: "Rule", anchors: [{ source_id: "selection", start: 0, end: 1 }] };
const payload = { status: "interpreted", issues: [], unresolved_references: 0,
  diagram: "flowchart TD", source_map: { nodes: [node], edges: [] } };
let svg = '<svg><g class="node" id="flowchart-n_rule-0"></g></svg>';
window.TextEncoder = TextEncoder;
window.TextDecoder = TextDecoder;
window.fetch = async (path, options) => {
  requests++;
  if (path === "/api/analyze") bytes = Buffer.from(options.body);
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
async function select(start, end, action) {
  editor.setSelectionRange(start, end);
  editor.dispatchEvent(new window.Event("select"));
  field(action).click();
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

  for (const [label, rendered, expected] of [
    ["Use (a); or\r\n(b) <copy>", "Use (a)&amp;#59; or<tspan>⏎(b) &amp;#60;copy&amp;#62;</tspan>", "Use (a); or⏎(b) <copy>"],
    ["Literal &#59;", "Literal &amp;#59;", "Literal &#59;"],
    ["Unrelated label", "Other &amp;#59;", "Other &#59;"],
  ]) {
    node.label = label;
    svg = '<svg><g class="node" id="flowchart-n_rule-0"><text>' + rendered + '</text></g></svg>';
    await analyze();
    const text = field("diagram").querySelector("text");
    assert.equal(text.textContent, expected);
    assert.equal(text.querySelector("copy"), null);
  }

  const guard = "the café permit is current", effect = "the clerk may issue a copy";
  const prefix = "If " + guard + ",\r\n";
  const full = prefix + effect + ".";
  const anchor = (start, end) => ({ source_id: "selection", start, end });
  const guardBytes = anchor(3, Buffer.byteLength("If " + guard));
  const effectBytes = anchor(Buffer.byteLength(prefix), Buffer.byteLength(full) - 1);
  const effectNode = { id: "n_effect", label: "PERMIT: " + effect, anchors: [effectBytes] };
  payload.source_map = {
    sources: [{ metadata: null }],
    nodes: [
      { id: "n_rule", label: "IF", anchors: [anchor(0, Buffer.byteLength(full) - 1)] },
      { id: "n_guard", label: guard, anchors: [guardBytes] },
      effectNode,
    ],
    edges: [
      { id: "e_when", source: "n_rule", target: "n_guard", kind: "when", anchors: [guardBytes] },
      { id: "e_then", source: "n_rule", target: "n_effect", kind: "then", anchors: [effectBytes] },
    ],
  };
  svg = '<svg><g class="node" id="flowchart-n_rule-0"></g><g class="node" id="flowchart-n_guard-1"></g>' +
    '<g class="node" id="flowchart-n_effect-2"></g>' +
    '<path class="flowchart-link" data-id="e_when" d="M0,0L100,0" transform="translate(5 3)"></path>' +
    '<path class="flowchart-link" data-id="e_then"></path>' +
    '<g class="edgeLabel"><g class="label" data-id="e_when"><text>when</text></g></g></svg>';
  paste(full);
  const start = editor.value.indexOf(effect);
  await select(start, start + effect.length, "focus-selection");
  assert.deepEqual(bytes, Buffer.from(full));
  assert.equal(field("diagram").querySelector('[data-evidence-id="n_guard"]').dataset.contextMatch, "false");
  assert.equal(field("diagram").querySelector('[data-evidence-id="n_effect"]').dataset.contextMatch, "true");
  assert.equal(field("evidence-item").value, "n_effect");
  assert.equal(editor.value.slice(editor.selectionStart, editor.selectionEnd), effect);
  const linkedGuard = [...field("relationship-items").querySelectorAll("button")]
    .find(button => button.textContent.startsWith("when"));
  linkedGuard.click();
  assert.equal(field("excerpt").textContent, guard);
  assert.equal(window.document.activeElement, field("evidence-item"));

  const container = field("diagram");
  const line = container.querySelector("path.flowchart-link");
  const hit = container.querySelector('path[data-evidence-id="e_when"]');
  assert.notEqual(hit, line);
  assert.equal(hit.getAttribute("d"), line.getAttribute("d"));
  assert.equal(hit.getAttribute("transform"), line.getAttribute("transform"));
  assert.equal(container.querySelectorAll('[data-evidence-id="e_when"][tabindex="0"]').length, 1);
  const label = container.querySelector("g.edgeLabel");
  assert.equal(label.dataset.evidenceId, "e_when");
  for (const target of [hit, label.querySelector("text")]) {
    container.querySelector('[data-evidence-id="n_effect"]').dispatchEvent(new window.MouseEvent("click"));
    assert.equal(field("excerpt").textContent, effect);
    target.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
    assert.equal(field("evidence-item").value, "e_when");
    assert.equal(label.getAttribute("aria-pressed"), "true");
    assert.equal(hit.getAttribute("aria-pressed"), "true");
    assert.equal(editor.value.slice(editor.selectionStart, editor.selectionEnd), guard);
  }

  // Exercise geometry APIs that jsdom leaves to the browser.
  const prototype = window.SVGElement.prototype;
  prototype.getTotalLength = () => 100;
  prototype.getPointAtLength = distance => ({ x: distance, y: 0 });
  try {
    await analyze();
    const curve = container.querySelector('path[data-evidence-id="e_when"]');
    assert.match(curve.getAttribute("d"), /^M10,0 .*L90,0$/);
    assert.equal(curve.hasAttribute("stroke-dasharray"), false);
    assert.equal(curve.getAttribute("transform"), "translate(5 3)");
    assert.equal(container.querySelector("path.flowchart-link").getAttribute("d"), "M0,0L100,0");
    curve.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Enter" }));
    assert.equal(field("evidence-item").value, "e_when");
    assert.equal(editor.value.slice(editor.selectionStart, editor.selectionEnd), guard);
  } finally {
    delete prototype.getTotalLength;
    delete prototype.getPointAtLength;
  }

  // The explicit isolated mode keeps the same source selection behavior.
  payload.source_map = { nodes: [{ ...effectNode, anchors: [anchor(0, effect.length)] }], edges: [] };
  svg = '<svg><g class="node" id="flowchart-n_effect-0"></g></svg>';
  await select(start, start + effect.length, "selection");
  assert.deepEqual(bytes, Buffer.from(effect));
  assert.match(field("status").textContent, /^Isolated excerpt/);
  assert.equal(field("focus-status").hidden, false);
  assert.equal(field("diagram").querySelector('[data-evidence-id="n_guard"]'), null);
  field("diagram").querySelector('[data-evidence-id="n_effect"]').dispatchEvent(
    new window.KeyboardEvent("keydown", { key: "Enter" }),
  );
  assert.equal(field("excerpt").textContent, effect);
  assert.equal(editor.value.slice(editor.selectionStart, editor.selectionEnd), effect);
  payload.status = "ambiguous";
  payload.issues.push({ id: "n_effect", reason: "Scope could not be resolved." });
  await select(start, start + effect.length, "selection");
  field("issues").querySelector("button").click();
  assert.equal(field("excerpt").textContent, effect);

  payload.status = "interpreted";
  payload.issues = [];
  payload.sources = { selection: effect };
  payload.source_map.sources = [{ id: "selection", metadata: null }];
  payload.review = {
    attribution: { reviewer_kind: "model", reviewer: "Test reader", reviewed_on: "2026-01-02",
      review_status: "independently_reviewed" },
    reading: {
      ...payload,
      source_map: { ...payload.source_map,
        nodes: [{ ...payload.source_map.nodes[0], label: "Reviewed permission" }] },
    },
  };
  Object.defineProperty(field("artifact-file"), "files", { value: [new window.File(["{}"], "review.json")] });
  field("artifact-file").dispatchEvent(new window.Event("change"));
  await new Promise(done => setImmediate(done));
  assert.equal(field("reading-switch").hidden, false);
  assert.match(field("status").textContent, /^Original prediction/);
  assert.match(field("review-credit").textContent, /Model review.*Test reader.*independently reviewed/);
  const beforeToggle = requests;
  const reading = field("reading-picker");
  reading.value = "reviewed";
  reading.dispatchEvent(new window.Event("change"));
  await new Promise(done => setImmediate(done));
  assert.equal(requests, beforeToggle);
  assert.equal(field("status").textContent, "Reviewed reading · Model reading, not verified");
  assert.equal(field("status").dataset.status, "unverified");
  assert.equal(field("evidence-item").selectedOptions[0].textContent, "Reviewed permission");
  assert.equal(field("excerpt").textContent, effect);
  field("return-to-paste").click();
  assert.equal(field("reading-switch").hidden, true);
  assert.equal(editor.value, full.replace("\r\n", "\n"));
} finally {
  window.close();
}
