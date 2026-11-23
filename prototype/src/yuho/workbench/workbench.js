"use strict";

const editor = document.querySelector("#source");
const analyzeButton = document.querySelector("#analyze");
const selectionButton = document.querySelector("#selection");
const status = document.querySelector("#status");
const issues = document.querySelector("#issues");
const diagram = document.querySelector("#diagram");
const diagramError = document.querySelector("#diagram-error");
const evidence = document.querySelector("#evidence");
const itemPicker = document.querySelector("#evidence-item");
const ranges = document.querySelector("#anchors");
const excerpt = document.querySelector("#excerpt");
const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
const renderer = window.mermaid;
renderer?.initialize({
  startOnLoad: false,
  securityLevel: "strict",
  htmlLabels: false,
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
  issues.replaceChildren();
  issues.hidden = true;
  evidence.hidden = true;
  diagramError.hidden = true;
  itemPicker.replaceChildren();
  ranges.replaceChildren();
  excerpt.textContent = "";
}

function textChanged() {
  displayText = editor.value;
  requestNumber += 1;
  pending?.abort();
  resetResult();
  setStatus("ready", "Ready to analyze");
  updateButtons();
}

editor.addEventListener("paste", (event) => {
  if (!event.clipboardData || !event.clipboardData.types.includes("text/plain")) return;
  event.preventDefault();
  const inserted = event.clipboardData.getData("text/plain");
  const { selectionStart, selectionEnd } = editor;
  replaceText(selectionStart, selectionEnd, inserted);
  editor.setRangeText(display(inserted), selectionStart, selectionEnd, "end");
  textChanged();
});

editor.addEventListener("input", () => {
  // Browsers normalize textarea newlines. Keep new edits while retaining original
  // CR and CRLF bytes for parts of the text outside the edit.
  const next = editor.value;
  let start = 0;
  let beforeEnd = displayText.length;
  let afterEnd = next.length;
  while (start < beforeEnd && start < afterEnd && displayText[start] === next[start]) {
    start += 1;
  }
  while (beforeEnd > start && afterEnd > start &&
         displayText[beforeEnd - 1] === next[afterEnd - 1]) {
    beforeEnd -= 1;
    afterEnd -= 1;
  }
  replaceText(start, beforeEnd, next.slice(start, afterEnd));
  textChanged();
});

document.addEventListener("selectionchange", updateButtons);
editor.addEventListener("select", updateButtons);
analyzeButton.addEventListener("click", () => run(0, rawText.length));
selectionButton.addEventListener("click", () => {
  run(rawOffset(editor.selectionStart), rawOffset(editor.selectionEnd));
});
itemPicker.addEventListener("change", () => showEvidence(itemPicker.value));

function showRange(anchor, button, highlight) {
  const start = decoder.decode(result.bytes.subarray(0, anchor.start)).length;
  const text = decoder.decode(result.bytes.subarray(anchor.start, anchor.end));
  excerpt.textContent = text;
  for (const range of ranges.children) {
    range.setAttribute("aria-pressed", String(range === button));
  }
  if (highlight) {
    const offset = result.offset + start;
    editor.focus({ preventScroll: true });
    editor.setSelectionRange(display(rawText.slice(0, offset)).length,
      display(rawText.slice(0, offset + text.length)).length);
  }
}

function showEvidence(id, highlight = true) {
  const item = result.items.get(id);
  itemPicker.value = id;
  for (const target of diagram.querySelectorAll("[data-evidence-id]")) {
    target.setAttribute("aria-pressed", String(target.dataset.evidenceId === id));
  }
  ranges.replaceChildren();
  for (const anchor of item.anchors) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Bytes " + anchor.start + "–" + anchor.end;
    button.setAttribute("aria-pressed", "false");
    button.addEventListener("click", () => showRange(anchor, button, true));
    ranges.append(button);
  }
  if (item.anchors.length > 0) {
    showRange(item.anchors[0], ranges.firstElementChild, highlight);
  } else {
    excerpt.textContent = "No explicit source span for this link.";
  }
}

function bindDiagram() {
  for (const target of diagram.querySelectorAll("g.node, path.flowchart-link, g.edgeLabel")) {
    const nodeId = /^flowchart-(n_[A-Za-z0-9_]+)-\d+$/.exec(target.id)?.[1];
    const id = nodeId ?? target.getAttribute("data-id") ?? target.id;
    const item = result.items.get(id);
    if (!item) continue;
    target.dataset.evidenceId = id;
    target.setAttribute("tabindex", "0");
    target.setAttribute("role", "button");
    target.setAttribute("aria-label", item.label);
    target.addEventListener("click", () => showEvidence(id));
    target.addEventListener("keydown", (event) => {
      if (event.key === " " || event.key === "Enter") {
        event.preventDefault();
        showEvidence(id);
      }
    });
  }
}

async function run(offset, end) {
  const job = ++requestNumber;
  pending?.abort();
  pending = new AbortController();
  resetResult();
  setStatus("working", "Analyzing text…");
  const bytes = encoder.encode(rawText.slice(offset, end));
  let payload;
  try {
    const response = await fetch("/api/analyze", {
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

  setStatus(payload.status, statusText[payload.status]);
  for (const issue of payload.issues) {
    const line = document.createElement("li");
    line.textContent = issue.reason;
    issues.append(line);
  }
  if (payload.unresolved_references > 0) {
    const line = document.createElement("li");
    const count = payload.unresolved_references;
    line.textContent = count === 1
      ? "One reference could not be resolved within the excerpt."
      : count + " references could not be resolved within the excerpt.";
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
  result = { offset, bytes, items };
  for (const [id, item] of items) {
    itemPicker.add(new Option(item.label, id));
  }
  if (items.size > 0) {
    evidence.hidden = false;
    showEvidence(itemPicker.value, false);
  }

  try {
    if (!renderer) throw new Error("Mermaid is unavailable.");
    const { svg } = await renderer.render("yuho-diagram-" + job, payload.diagram);
    if (job !== requestNumber) return;
    diagram.innerHTML = svg;
    bindDiagram();
    showEvidence(itemPicker.value, false);
  } catch {
    if (job !== requestNumber) return;
    diagramError.textContent = "The diagram could not be drawn. Source evidence is still available.";
    diagramError.hidden = false;
  }
}

updateButtons();
