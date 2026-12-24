"use strict";

const editor = document.querySelector("#source");
const analyzeButton = document.querySelector("#analyze");
const focusButton = document.querySelector("#focus-selection");
const selectionButton = document.querySelector("#selection");
const pasteButton = document.querySelector("#return-to-paste");
const openButton = document.querySelector("#open-artifact");
const fileInput = document.querySelector("#artifact-file");
const sourcePicker = document.querySelector("#source-picker");
const sourceSwitch = document.querySelector("#source-switch");
const sourceContext = document.querySelector("#source-context");
const readingSwitch = document.querySelector("#reading-switch");
const readingPicker = document.querySelector("#reading-picker");
const reviewCredit = document.querySelector("#review-credit");
const focusStatus = document.querySelector("#focus-status");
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
const relationships = document.querySelector("#relationships");
const relationshipItems = document.querySelector("#relationship-items");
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
let savedReview;

function display(value) {
  return value.replace(/\r\n?/g, "\n");
}

function rawOffset(offset, text = rawText) {
  let cursor = 0;
  for (let index = 0; index < offset; index += 1) {
    cursor += text.startsWith("\r\n", cursor) ? 2 : 1;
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
  const { selectionStart, selectionEnd } = editor;
  const selected = editor.value.slice(selectionStart, selectionEnd).trim();
  focusButton.disabled = !selected || (editor.readOnly && !result?.sources);
  selectionButton.disabled = !selected;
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
  focusStatus.hidden = true;
  sourceContext.hidden = true;
  relationships.hidden = true;
  relationships.open = false;
  relationshipItems.replaceChildren();
}

function textChanged() {
  pendingEdit = undefined;
  displayText = editor.value;
  requestNumber += 1;
  pending?.abort();
  clearReview();
  resetResult();
  setStatus("ready", "Ready to analyze");
  updateButtons();
}

function clearReview() {
  savedReview = undefined;
  readingSwitch.hidden = true;
  reviewCredit.hidden = true;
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
  analyzeRange(rawOffset(editor.selectionStart), rawOffset(editor.selectionEnd), true);
});
focusButton.addEventListener("click", () => {
  if (editor.readOnly && !result?.sources) return;
  const sourceId = result?.sources ? sourcePicker.value : "selection";
  const text = result?.sources?.get(sourceId)?.text ?? rawText;
  const start = rawOffset(editor.selectionStart, text);
  const end = rawOffset(editor.selectionEnd, text);
  const focus = {
    source_id: sourceId,
    start: encoder.encode(text.slice(0, start)).length,
    end: encoder.encode(text.slice(0, end)).length,
  };
  if (result && !result.isolated) {
    focusEvidence(focus);
  } else {
    run("/api/analyze", encoder.encode(rawText), { focus });
  }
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
readingPicker.addEventListener("change", () => {
  if (savedReview) displayReview();
});

function displaySource(id) {
  sourcePicker.value = id;
  const source = result.sources.get(id);
  editor.value = display(source.text);
  describeSource(source.origin);
  updateButtons();
}

function describeSource(origin) {
  const provenance = origin?.provenance;
  const authority = [origin?.statute, origin?.provision && "Provision " + origin.provision,
    origin?.jurisdiction].filter(Boolean).join(" · ");
  const version = [provenance?.version_label, provenance?.in_force_on && "In force on " + provenance.in_force_on]
    .filter(Boolean).join(" · ");
  sourceContext.textContent = [authority, version || "Statutory version unknown",
    provenance?.captured_on && "Captured on " + provenance.captured_on,
    provenance?.generated_label].filter(Boolean).join(" · ");
  sourceContext.hidden = false;
}

function openSources(texts, metadata) {
  const sources = new Map();
  sourcePicker.replaceChildren();
  for (const {id, metadata: origin} of metadata) {
    const label = [origin?.statute, origin?.provision && "Provision " + origin.provision]
      .filter(Boolean).join(" · ") || id;
    sources.set(id, {text: texts[id], bytes: encoder.encode(texts[id]), label, origin});
    const version = origin?.provenance?.version_label ?? origin?.provenance?.in_force_on;
    sourcePicker.add(new Option([label, version].filter(Boolean).join(" · "), id));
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

function showEvidence(id, highlight = true, preferredAnchor = null) {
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
    const index = preferredAnchor === null ? 0 : item.anchors.indexOf(preferredAnchor);
    showRange(item.anchors[index], ranges.children[index], highlight);
  } else {
    excerpt.textContent = "No explicit source span for this item.";
  }
  showRelationships(item);
}

function showRelationships(item) {
  const { related } = result;
  const direct = related.get(item.id) ?? [];
  // A consequence's siblings can supply its governing test or qualification.
  const owners = direct.filter(edge => edge.target === item.id &&
    ["then", "otherwise", "qualifies"].includes(edge.kind));
  const neighbors = new Set(direct);
  for (const owner of owners) {
    for (const edge of related.get(owner.source)) {
      if (edge.source === owner.source &&
          ["when", "modifier"].includes(edge.kind)) neighbors.add(edge);
    }
  }
  const entries = item.source ? [result.items.get(item.source), result.items.get(item.target)] : [...neighbors];
  relationshipItems.replaceChildren();
  relationships.hidden = entries.length === 0;
  for (const entry of entries) {
    const row = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = entry.label;
    button.addEventListener("click", () => {
      showEvidence(entry.id);
      itemPicker.focus({ preventScroll: true });
    });
    row.append(button);
    relationshipItems.append(row);
  }
}

function updateContextMatches(container) {
  for (const target of container.querySelectorAll("[data-evidence-id]")) {
    target.dataset.contextMatch = String(result.matches.has(target.dataset.evidenceId));
  }
}

function focusEvidence(focus) {
  const matches = new Set();
  let best;
  for (const item of result.items.values()) {
    if (item.source) continue;
    for (const anchor of item.anchors) {
      const overlap = Math.min(focus.end, anchor.end) - Math.max(focus.start, anchor.start);
      if (anchor.source_id !== focus.source_id || overlap <= 0) continue;
      matches.add(item.id);
      if (!best || overlap > best.overlap || (overlap === best.overlap &&
          anchor.end - anchor.start < best.anchor.end - best.anchor.start)) {
        best = { item, anchor, overlap };
      }
    }
  }
  result.matches = matches;
  updateContextMatches(diagram);
  updateContextMatches(illustrationDiagram);
  focusStatus.hidden = false;
  focusStatus.textContent = best
    ? "Highlighted passage shown within the full source."
    : "The highlighted passage has no linked diagram item. The full source remains in view.";
  if (best) showEvidence(best.item.id, false, best.anchor);
}

function restoreLabelPunctuation(target, label) {
  const text = target.querySelector("text");
  if (!text?.textContent.includes("&#")) return;
  const fold = value => value.replace(/\s/g, "");
  const expected = fold(display(label).replaceAll("\n", "⏎"));
  if (fold(text.textContent) === expected) return;
  // Mermaid can leave decimal entities in SVG text. Only restore them when
  // one decoding pass recovers the mapped label. Keep the result as text.
  const walker = document.createTreeWalker(text, NodeFilter.SHOW_TEXT);
  const parts = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const value = node.data.replace(/&#(\d{1,7});/g, (entity, code) =>
      Number(code) <= 0x10ffff ? String.fromCodePoint(Number(code)) : entity);
    parts.push([node, value]);
  }
  if (fold(parts.map(([, value]) => value).join("")) === expected) {
    for (const [node, value] of parts) node.data = value;
  }
}

function edgeTarget(line) {
  const geometry = line.getAttribute("d");
  if (!geometry) return line;
  // Keep Mermaid's stroke and arrowheads intact. A wider transparent path
  // makes the curve selectable without competing with the nodes at its ends.
  const target = document.createElementNS(line.namespaceURI, "path");
  target.classList.add("edge-target");
  target.setAttribute("d", geometry);
  if (line.hasAttribute("transform")) target.setAttribute("transform", line.getAttribute("transform"));
  const length = line.getTotalLength?.();
  if (length) {
    // Trim the actual hit geometry. A dashed stroke has a sharp boundary
    // where rounding a pointer coordinate can leave a visible edge unselected.
    const inset = Math.min(10, length / 6);
    const span = length - 2 * inset;
    const steps = Math.min(256, Math.ceil(span / 6));
    const points = Array.from({ length: steps + 1 }, (_, index) => {
      const { x, y } = line.getPointAtLength(inset + span * index / steps);
      return x + "," + y;
    });
    target.setAttribute("d", "M" + points.join(" L"));
  }
  line.before(target);
  return target;
}

function bindDiagram(container, items) {
  const bound = new Set();
  for (const element of container.querySelectorAll("g.node, path.flowchart-link, g.edgeLabel")) {
    const nodeId = /^flowchart-(n_[A-Za-z0-9_]+)-\d+$/.exec(element.id)?.[1];
    // Mermaid numbers mind-map SVG nodes in their authored order.
    const index = /^node_(\d+)$/.exec(element.id)?.[1];
    const mindmapId = element.classList.contains("mindmap-node") && index !== undefined
      ? "i_" + index
      : undefined;
    const labelId = element.matches("g.edgeLabel")
      ? element.querySelector("g.label[data-id]")?.getAttribute("data-id")
      : undefined;
    const id = nodeId ?? mindmapId ?? element.getAttribute("data-id") ?? labelId ?? element.id;
    const item = items.get(id);
    if (!item) continue;
    const target = element.matches("path") ? edgeTarget(element) : element;
    if (nodeId) restoreLabelPunctuation(target, item.label);
    // The curve and its label share one keyboard stop.
    target.setAttribute("tabindex", bound.has(id) ? "-1" : "0");
    bound.add(id);
    target.dataset.evidenceId = id;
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

function analyzeRange(offset, end, isolated = false) {
  run("/api/analyze", encoder.encode(rawText.slice(offset, end)), { offset, isolated });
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
    updateContextMatches(container);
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

async function run(path, bytes, { offset = 0, isolated = false, focus = null } = {}) {
  const job = ++requestNumber;
  pending?.abort();
  pending = new AbortController();
  clearReview();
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

  if (inspecting && payload.review) {
    const { review, ...prediction } = payload;
    savedReview = { prediction, reviewed: review.reading, attribution: review.attribution };
    readingPicker.value = "prediction";
    readingSwitch.hidden = false;
    await displayReview();
    return;
  }
  const reading = inspecting ? "Saved artifact · Review status unknown" :
    isolated ? "Isolated excerpt" : "Automatic reading";
  await displayReading(payload, { reading, inspecting, offset, isolated, focus, bytes }, job);
}

async function displayReview() {
  const job = ++requestNumber;
  const choice = readingPicker.value;
  const preferredSource = sourcePicker.value;
  const { attribution } = savedReview;
  const role = attribution.reviewer_kind === "model" ? "Model review" : "Human review";
  const reviewStatus = attribution.review_status.replaceAll("_", " ");
  reviewCredit.textContent = [role, attribution.reviewer, attribution.reviewed_on, reviewStatus].join(" · ");
  reviewCredit.hidden = false;
  resetResult();
  await displayReading(savedReview[choice], {
    reading: readingPicker.selectedOptions[0].textContent, inspecting: true, offset: 0, preferredSource,
    unverified: choice === "reviewed" && attribution.reviewer_kind === "model",
  }, job);
}

async function displayReading(payload, { reading, inspecting, offset, isolated, focus, bytes, preferredSource, unverified }, job) {
  if (unverified) { // a model's reading is attributed, never presented as the compiler's own result
    const withheld = payload.status === "interpreted" ? [] : [statusText[payload.status]];
    setStatus("unverified", [reading, "Model reading, not verified", ...withheld].join(" · "));
  } else setStatus(payload.status, reading + " · " + statusText[payload.status]);
  if (isolated) {
    focusStatus.hidden = false;
    focusStatus.textContent = "This diagram uses the selected bytes alone. Context elsewhere in the source may affect this passage.";
  }
  const { nodes, edges } = payload.source_map;
  const labels = new Map(nodes.map((node) => [node.id, node.label]));
  const items = new Map(nodes.map((node) => [node.id, node]));
  const related = new Map(nodes.map(node => [node.id, []]));
  for (const edge of edges) {
    const label = edge.kind.replaceAll("_", " ") + " · " +
      labels.get(edge.source) + " → " + labels.get(edge.target);
    const item = { ...edge, label };
    items.set(edge.id, item);
    related.get(edge.source).push(item);
    related.get(edge.target).push(item);
  }
  const sources = inspecting ? openSources(payload.sources, payload.source_map.sources) : null;
  const illustrationItems = new Map(
    (payload.illustrations?.source_map.nodes ?? []).map((node) => [node.id, node]),
  );
  result = { offset, bytes, items: new Map([...items, ...illustrationItems]), sources,
    related, isolated, matches: new Set() };
  if (sources) displaySource(sources.has(preferredSource) ? preferredSource : sourcePicker.value);
  else describeSource(payload.source_map.sources?.[0]?.metadata);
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
    if (focus) focusEvidence(focus);
    if (!result.matches.size) showEvidence(itemPicker.value, false);
  }
  for (const issue of payload.issues) {
    const line = document.createElement("li");
    if (result.items.has(issue.id)) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = issue.reason;
      button.addEventListener("click", () => showEvidence(issue.id));
      line.append(button);
    } else {
      line.textContent = issue.reason;
    }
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

  diagram.hidden = !!payload.illustrations && !["interpreted", "partial"].includes(payload.status);
  illustrations.hidden = !payload.illustrations;
  if (!diagram.hidden) await drawDiagram(diagram, diagramError, payload.diagram, items, job);
  if (payload.illustrations) {
    await drawDiagram(illustrationDiagram, illustrationError, payload.illustrations.diagram, illustrationItems, job);
  }
}

updateButtons();
