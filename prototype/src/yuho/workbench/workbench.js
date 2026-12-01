"use strict";

const editor = document.querySelector("#source");
const analyzeButton = document.querySelector("#analyze");
const selectionButton = document.querySelector("#selection");
const pasteButton = document.querySelector("#return-to-paste");
const openButton = document.querySelector("#open-artifact");
const fileInput = document.querySelector("#artifact-file");
const sourcePicker = document.querySelector("#source-picker");
const sourceSwitch = document.querySelector("#source-switch");
const status = document.querySelector("#status");
const issues = document.querySelector("#issues");
const diagram = document.querySelector("#diagram");
const diagramError = document.querySelector("#diagram-error");
const illustrations = document.querySelector("#illustrations");
const illustrationDiagram = document.querySelector("#illustration-diagram");
const illustrationError = document.querySelector("#illustration-error");
const evidence = document.querySelector("#evidence");
const itemPicker = document.querySelector("#evidence-item");
const ranges = document.querySelector("#anchors");
const excerpt = document.querySelector("#excerpt");
const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
const renderer = window.mermaid;
const maxDiagramLength = 50000;
renderer?.initialize({
  maxTextSize: maxDiagramLength,
  startOnLoad: false,
  securityLevel: "strict",
  htmlLabels: false,
  flowchart: { useMaxWidth: false },
  suppressErrorRendering: true,
  theme: "base",
  themeVariables: {
    primaryColor: "#f0eafc",
    primaryTextColor: "#252038",
    primaryBorderColor: "#7f6aa6",
    lineColor: "#736782",
  },
});

const statusText = {
  interpreted: "Interpreted",
  partial: "Partial interpretation",
  ambiguous: "Ambiguous · scope could not be resolved",
  unsupported: "Unsupported · no rule could interpret this excerpt",
};
let rawText = editor.value;
let displayText = editor.value;
let requestNumber = 0;
let pending;
let pendingEdit;
let result;

function display(value) {
  return value.replace(/\r\n?/g, "\n");
}

function rawOffset(offset) {
  let cursor = 0;
  for (let index = 0; index < offset; index += 1) {
    cursor += rawText.startsWith("\r\n", cursor) ? 2 : 1;
  }
  return cursor;
}

function replaceText(start, end, inserted) {
  const before = rawText.slice(0, rawOffset(start));
  const after = rawText.slice(rawOffset(end));
  // Keep adjacent logical newlines separate when a splice joins a bare CR to LF.
  const join = (left, right) => left.endsWith("\r") && right.startsWith("\n")
    ? left.slice(0, -1) + "\n" + right
    : left + right;
  rawText = join(join(before, inserted), after);
}

function setStatus(kind, text) {
  status.dataset.status = kind;
  status.textContent = text;
}

function updateButtons() {
  analyzeButton.disabled = !displayText.trim();
  selectionButton.disabled = editor.selectionStart === editor.selectionEnd;
}

function resetResult() {
  result = undefined;
  diagram.replaceChildren();
  diagram.hidden = false;
  illustrationDiagram.replaceChildren();
  illustrations.hidden = true;
  illustrationError.hidden = true;
  issues.replaceChildren();
  issues.hidden = true;
  evidence.hidden = true;
  diagramError.hidden = true;
  itemPicker.replaceChildren();
  ranges.replaceChildren();
  excerpt.textContent = "";
}

function textChanged() {
  pendingEdit = undefined;
  displayText = editor.value;
  requestNumber += 1;
  pending?.abort();
  resetResult();
  setStatus("ready", "Ready to analyze");
  updateButtons();
}

editor.addEventListener("paste", (event) => {
  if (editor.readOnly || !event.clipboardData?.types.includes("text/plain")) return;
  event.preventDefault();
  const inserted = event.clipboardData.getData("text/plain");
  const { selectionStart, selectionEnd } = editor;
  replaceText(selectionStart, selectionEnd, inserted);
  editor.setRangeText(display(inserted), selectionStart, selectionEnd, "end");
  textChanged();
});

editor.addEventListener("beforeinput", (event) => {
  pendingEdit = { start: editor.selectionStart, end: editor.selectionEnd, type: event.inputType };
});

editor.addEventListener("input", () => {
  if (editor.readOnly) return;
  const next = editor.value;
  if (pendingEdit) {
    let { start, end, type } = pendingEdit;
    if (start === end && type?.startsWith("delete")) {
      const removed = displayText.length - next.length;
      if (type.endsWith("Backward")) start -= removed;
      if (type.endsWith("Forward")) end += removed;
    }
    const nextEnd = next.length - (displayText.length - end);
    if (start >= 0 && end <= displayText.length && nextEnd >= start &&
        next.startsWith(displayText.slice(0, start)) && next.endsWith(displayText.slice(end))) {
      replaceText(start, end, next.slice(start, nextEnd));
      textChanged();
      return;
    }
  }
  // Some edits (e.g. history or an autofill) have no reliable target range.
  // Retain only the prefix/suffix that agree for every possible minimal splice.
  if (next === displayText) {
    textChanged();
    return;
  }
  let prefix = 0, suffix = 0;
  const shared = Math.min(displayText.length, next.length);
  while (prefix < shared && displayText[prefix] === next[prefix]) prefix++;
  while (suffix < shared && displayText.at(-suffix - 1) === next.at(-suffix - 1)) suffix++;
  const start = Math.min(prefix, shared - suffix);
  const keepEnd = Math.min(suffix, shared - prefix);
  replaceText(start, displayText.length - keepEnd, next.slice(start, next.length - keepEnd));
  textChanged();
});

document.addEventListener("selectionchange", updateButtons);
editor.addEventListener("select", updateButtons);
analyzeButton.addEventListener("click", () => analyzeRange(0, rawText.length));
selectionButton.addEventListener("click", () => {
  analyzeRange(rawOffset(editor.selectionStart), rawOffset(editor.selectionEnd));
});
itemPicker.addEventListener("change", () => showEvidence(itemPicker.value));
openButton.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => {
  const file = fileInput.files[0];
  if (file) run("/api/inspect", file);
  fileInput.value = "";
});
pasteButton.addEventListener("click", () => {
  editor.readOnly = false;
  editor.value = displayText;
  analyzeButton.hidden = selectionButton.hidden = false;
  pasteButton.hidden = sourceSwitch.hidden = true;
  textChanged();
});
sourcePicker.addEventListener("change", () => {
  if (result?.sources) displaySource(sourcePicker.value);
});

function displaySource(id) {
  sourcePicker.value = id;
  editor.value = display(result.sources.get(id).text);
}

function openSources(texts, metadata) {
  const sources = new Map();
  sourcePicker.replaceChildren();
  for (const {id, metadata: origin} of metadata) {
    const label = origin?.provision ? "Provision " + origin.provision : id;
    sources.set(id, {text: texts[id], bytes: encoder.encode(texts[id]), label});
    sourcePicker.add(new Option(label, id));
  }
  editor.readOnly = true;
  pasteButton.hidden = false;
  analyzeButton.hidden = selectionButton.hidden = true;
  sourceSwitch.hidden = false;
  return sources;
}

function showRange(anchor, button, highlight) {
  const source = result.sources?.get(anchor.source_id);
  const bytes = source?.bytes ?? result.bytes;
  const start = decoder.decode(bytes.subarray(0, anchor.start)).length;
  const text = decoder.decode(bytes.subarray(anchor.start, anchor.end));
  excerpt.textContent = text;
  for (const range of ranges.children) {
    range.setAttribute("aria-pressed", String(range === button));
  }
  if (source && sourcePicker.value !== anchor.source_id) displaySource(anchor.source_id);
  if (highlight) {
    const original = source?.text ?? rawText;
    const offset = source ? start : result.offset + start;
    editor.focus({ preventScroll: true });
    editor.setSelectionRange(display(original.slice(0, offset)).length,
      display(original.slice(0, offset + text.length)).length);
  }
}

function showEvidence(id, highlight = true) {
  const item = result.items.get(id);
  itemPicker.value = id;
  for (const target of document.querySelectorAll(".diagram [data-evidence-id]")) {
    target.setAttribute("aria-pressed", String(target.dataset.evidenceId === id));
  }
  ranges.replaceChildren();
  for (const anchor of item.anchors) {
    const button = document.createElement("button");
    button.type = "button";
    const label = result.sources?.get(anchor.source_id)?.label;
    button.textContent = (label ? label + " · " : "") +
      "Bytes " + anchor.start + "–" + anchor.end;
    button.setAttribute("aria-pressed", "false");
    button.addEventListener("click", () => showRange(anchor, button, true));
    ranges.append(button);
  }
  if (item.anchors.length > 0) {
    showRange(item.anchors[0], ranges.firstElementChild, highlight);
  } else {
    excerpt.textContent = "No explicit source span for this item.";
  }
}

function bindDiagram(container, items) {
  const bound = new Set();
  for (const target of container.querySelectorAll("g.node, path.flowchart-link, g.edgeLabel")) {
    const nodeId = /^flowchart-(n_[A-Za-z0-9_]+)-\d+$/.exec(target.id)?.[1];
    // Mermaid numbers mind-map SVG nodes in their authored order.
    const index = /^node_(\d+)$/.exec(target.id)?.[1];
    const mindmapId = target.classList.contains("mindmap-node") && index !== undefined
      ? "i_" + index
      : undefined;
    const id = nodeId ?? mindmapId ?? target.getAttribute("data-id") ?? target.id;
    const item = items.get(id);
    if (!item) continue;
    bound.add(id);
    target.dataset.evidenceId = id;
    target.setAttribute("tabindex", "0");
    target.setAttribute("role", "button");
    target.setAttribute("aria-label", item.label);
    target.setAttribute("aria-pressed", String(itemPicker.value === id));
    target.addEventListener("click", () => showEvidence(id));
    target.addEventListener("keydown", (event) => {
      if (event.key === " " || event.key === "Enter") {
        event.preventDefault();
        showEvidence(id);
      }
    });
  }
  return bound.size === items.size;
}

function analyzeRange(offset, end) {
  run("/api/analyze", encoder.encode(rawText.slice(offset, end)), offset);
}

async function drawDiagram(container, errorField, text, items, job) {
  if (job !== requestNumber) return;
  if (text.length > maxDiagramLength) {
    errorField.textContent = "This diagram exceeds the renderer’s 50,000-character limit. Select an item from the evidence list to read its source.";
    errorField.hidden = false;
    return;
  }
  try {
    if (!renderer) throw new Error("Mermaid is unavailable.");
    const {svg} = await renderer.render(container.id + "-" + job, text);
    if (job !== requestNumber) return;
    container.innerHTML = svg;
    if (!bindDiagram(container, items)) throw new Error("Incomplete evidence links.");
  } catch {
    if (job !== requestNumber) return;
    container.replaceChildren();
    errorField.textContent = "The diagram could not be drawn. Source evidence is still available.";
    errorField.hidden = false;
  }
}

function addOptions(items, parent) {
  for (const [id, item] of items) parent.append(new Option(item.label, id));
}

async function run(path, bytes, offset = 0) {
  const job = ++requestNumber;
  pending?.abort();
  pending = new AbortController();
  resetResult();
  const inspecting = path === "/api/inspect";
  setStatus("working", inspecting ? "Opening artifact…" : "Analyzing text…");
  let payload;
  try {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: bytes,
      signal: pending.signal,
    });
    payload = await response.json();
    if (!response.ok) {
      throw new Error(payload.diagnostics.map((item) => item.message).join(" "));
    }
  } catch (error) {
    if (job === requestNumber) setStatus("error", error.message);
    return;
  }
  if (job !== requestNumber) return;

  setStatus(payload.status, (inspecting ? "Opened artifact · " : "") + statusText[payload.status]);
  for (const issue of payload.issues) {
    const line = document.createElement("li");
    line.textContent = issue.reason;
    issues.append(line);
  }
  if (payload.unresolved_references > 0) {
    const line = document.createElement("li");
    const count = payload.unresolved_references;
    line.textContent = count === 1
      ? "One reference remains unresolved."
      : count + " references remain unresolved.";
    issues.append(line);
  }
  issues.hidden = issues.childElementCount === 0;

  const { nodes, edges } = payload.source_map;
  const labels = new Map(nodes.map((node) => [node.id, node.label]));
  const items = new Map(nodes.map((node) => [node.id, node]));
  for (const edge of edges) {
    const label = edge.kind.replaceAll("_", " ") + " · " +
      labels.get(edge.source) + " → " + labels.get(edge.target);
    items.set(edge.id, { ...edge, label });
  }
  const sources = inspecting ? openSources(payload.sources, payload.source_map.sources) : null;
  const illustrationItems = new Map(
    (payload.illustrations?.source_map.nodes ?? []).map((node) => [node.id, node]),
  );
  result = { offset, bytes, items: new Map([...items, ...illustrationItems]), sources };
  if (sources) displaySource(sourcePicker.value);
  if (illustrationItems.size > 0) {
    const ruleOptions = document.createElement("optgroup");
    ruleOptions.label = "Rule evidence";
    addOptions(items, ruleOptions);
    const illustrationOptions = document.createElement("optgroup");
    illustrationOptions.label = "Illustrations";
    addOptions(illustrationItems, illustrationOptions);
    itemPicker.append(ruleOptions, illustrationOptions);
  } else {
    addOptions(items, itemPicker);
  }
  if (result.items.size > 0) {
    evidence.hidden = false;
    showEvidence(itemPicker.value, false);
  }

  diagram.hidden = !!payload.illustrations && !["interpreted", "partial"].includes(payload.status);
  illustrations.hidden = !payload.illustrations;
  if (!diagram.hidden) await drawDiagram(diagram, diagramError, payload.diagram, items, job);
  if (payload.illustrations) {
    await drawDiagram(illustrationDiagram, illustrationError, payload.illustrations.diagram, illustrationItems, job);
  }
}

updateButtons();
