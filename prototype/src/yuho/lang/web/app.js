"use strict";
const $ = (id) => document.getElementById(id);
const state = { acts: [], act: null, section: null, given: [], without: [], skipped: [], raise: [], tab: "read", last: null, loaded: null };
const OUTCOME = { made_out: "made out", not_made_out: "not made out", applies: "applies", does_not_apply: "does not apply", excepted: "excepted", undetermined: "undetermined", breached: "breached", complied: "complied" };
const said = (name) => name.replace(/_/g, " ").replace(/^(\S+)\.(.+)$/, "$2 (section $1)");
const ROLE = { actus_reus: "actus reus", mens_rea: "mens rea", circumstance: "circumstance", condition: "condition", exception: "exception", obligation: "duty", prohibition: "ban" };

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key === "onclick") node.addEventListener("click", value);
    else node.setAttribute(key, value);
  }
  for (const child of children.flat(Infinity)) if (child !== null && child !== undefined) node.append(child);
  return node;
}

function fill(node, ...children) { node.replaceChildren(...children.flat(Infinity).filter((c) => c !== null && c !== undefined)); }

async function api(path, body) {
  const options = body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {};
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Request failed");
  return data;
}

function key(question) { return question.section === state.section ? question.name : `${question.section}.${question.name}`; }

function listSections() {
  const act = state.acts.find((a) => a.act === state.act);
  const wanted = $("filter").value.trim().toLowerCase();
  $("version").textContent = act ? act.version || "" : "";
  fill($("sections"), ...(act ? act.sections : [])
    .filter((s) => !wanted || `${s.section} ${s.title}`.toLowerCase().includes(wanted))
    .map((s) => el("li", {}, el("button", { "aria-current": String(s.section === state.section), onclick: () => choose(s.section) },
      el("span", { class: "num" }, s.section), el("span", {}, s.title)))));
}

async function choose(section) {
  Object.assign(state, { section, given: [], without: [], skipped: [], raise: [] });
  listSections();
  const loaded = await api(`/api/section?act=${encodeURIComponent(state.act)}&section=${encodeURIComponent(section)}`);
  state.loaded = loaded;
  $("yh").value = loaded.yh;
  const tests = loaded.runs.filter((r) => r.kind === "test"), shown = loaded.runs.filter((r) => r.kind === "illustration");
  showCheck({ ok: !loaded.findings.some((f) => f.severity === "error"), findings: loaded.findings,
    tests: { passed: tests.filter((r) => r.passed).length, total: tests.length },
    illustrations: { passed: shown.filter((r) => r.passed).length, run: shown.filter((r) => r.run).length, quoted: shown.length },
    words: { operative: loaded.statute.operative_words, quoted: loaded.statute.quoted_words } });
  read(loaded);
  await ask();
}

function quoted(line) { // the Act's words stand out from the reading of them
  return line.split(/(“[^”]*”)/).map((part) => part.startsWith("“") ? el("q", {}, part.slice(1, -1)) : part);
}

function read(loaded) {
  const lines = loaded.english.split("\n").slice(2); // the heading is already on the page
  const stop = lines.findIndex((line) => line === "The section's illustrations:");
  fill($("english"), ...(stop < 0 ? lines : lines.slice(0, stop)).filter((line) => line.trim()).map((line) => {
    const depth = (line.match(/^ */)[0].length) / 2, text = line.trim();
    const cls = text.startsWith("That is:") ? "gloss" : depth === 0 ? "lead" : "";
    return el("p", { class: `${cls} d${Math.min(depth, 6)}` }, quoted(text.replace(/^- /, "").replace(/^That is: /, "")));
  }));
  const rows = loaded.runs;
  $("examples").hidden = !rows.length;
  const block = (title, kind) => {
    const chosen = rows.filter((r) => r.kind === kind);
    if (!chosen.length) return [];
    return [el("h4", {}, title), ...chosen.map((r) => el("div", { class: "example" },
      el("p", {}, el("strong", {}, kind === "illustration" ? `(${r.label})` : r.label),
        r.run ? el("span", { class: `badge ${r.passed ? "pass" : "fail"}` }, r.passed ? "agrees" : `encoding says ${r.got}`) : el("span", { class: "badge" }, "quoted, not run")),
      r.quote ? el("p", { class: "said" }, r.quote) : null,
      r.run ? el("p", { class: "facts" }, [r.given.length ? `So: ${r.given.map(said).join(", ")}. ` : "", r.without.length ? `Not so: ${r.without.map(said).join(", ")}. ` : "", `Outcome: ${OUTCOME[r.expect] || r.expect}.`].join("")) : null,
      r.run ? el("div", { class: "buttons" }, el("button", { onclick: () => tryFacts(r) }, "Try these facts")) : null))];
  };
  fill($("examples"), ...block("The section's own illustrations", "illustration"), ...block("Tests written for this encoding", "test"));
}

function tryFacts(run) {
  Object.assign(state, { given: [...run.given], without: [...run.without], skipped: [], raise: [] });
  tab("ask");
  ask();
}

function paint(text, asking) {
  const spans = [];
  for (const mark of text.marks) for (const [start, end] of mark.spans) spans.push({ start, end, value: asking && mark.name === asking ? "asking" : mark.value, name: mark.name });
  spans.sort((a, b) => a.start - b.start || b.end - a.end);
  const nodes = [];
  let at = 0;
  for (const span of spans) {
    if (span.start < at) continue; // overlapping quotations: keep the first
    nodes.push(text.text.slice(at, span.start), el("mark", { class: span.value, title: span.name.replace(/_/g, " ") }, text.text.slice(span.start, span.end)));
    at = span.end;
  }
  nodes.push(text.text.slice(at));
  $("statute-title").textContent = `Section ${text.section}: ${text.title}`;
  fill($("text"), ...nodes);
  const asked = $("text").querySelector("mark.asking");
  if (asked) asked.scrollIntoView({ block: "nearest" });
}

function answer(question, how) {
  const name = key(question);
  for (const list of ["given", "without", "skipped"]) state[list] = state[list].filter((n) => n !== name);
  if (how) state[how].push(name);
  ask();
}

function outcomeClass(result) {
  if (["applies", "complied"].includes(result.outcome)) return result.liability === "liable" || result.outcome === "applies" && result.liability === null ? "yes" : "yes";
  return result.outcome === "undetermined" ? "unknown" : "no";
}

function details(result) {
  const rows = [];
  if (result.liability) rows.push(["Liability", result.liability]);
  for (const duty of result.duties) rows.push([duty.force === "obligation" ? "Duty" : "Ban", `“${duty.statute_words}”: ${duty.status}`]);
  for (const follows of result.follows) rows.push([follows.force === "permission" ? "May" : "Then", `“${follows.statute_words}”`]);
  for (const penalty of result.penalty) rows.push([penalty.applies === "yes" ? "Penalty" : `Penalty (${penalty.applies.replace(/_/g, " ")})`, penalty.in_words]);
  if (result.exceptions_raised.length) rows.push(["Exception", result.exceptions_raised.join(", ").replace(/_/g, " ")]);
  if (result.exceptions_not_known.length) rows.push(["Not known", `whether an exception applies: ${result.exceptions_not_known.join(", ").replace(/_/g, " ")}`]);
  if (result.sections_not_encoded.length) rows.push(["Not encoded", `section ${result.sections_not_encoded.join(", ")}`]);
  return el("dl", {}, rows.map(([term, value]) => [el("dt", {}, term), el("dd", {}, value)]));
}

function defences(result) { // general exceptions nobody has raised: raise one to be asked about it
  const open = result.general_exceptions_not_considered || [];
  if (!open.length) return null;
  const titles = Object.fromEntries(state.acts.find((a) => a.act === state.act).sections.map((s) => [s.section, s.title]));
  return el("details", { class: "defences" },
    el("summary", {}, `${open.length} general exception${open.length > 1 ? "s" : ""} not raised. Raise one to be asked about it.`),
    el("ul", {}, open.map((number) => el("li", {}, el("button", { onclick: () => { state.raise.push(number); ask(); } },
      el("span", { class: "num" }, number), el("span", {}, titles[number] || ""))))));
}

function render(data) {
  state.last = data;
  $("title").textContent = `Section ${data.section}: ${data.title}`;
  const act = state.acts.find((a) => a.act === state.act);
  $("where").textContent = act.title;
  const question = data.next_question;
  $("question").hidden = !question;
  if (question) {
    const elsewhere = question.section !== data.section ? `Section ${question.section}: ${data.texts[question.section].title}` : null;
    fill($("question"),
      el("h4", {}, question.asks, el("span", { class: "chip" }, ROLE[question.kind] || question.kind)),
      elsewhere ? el("p", { class: "small" }, elsewhere) : null,
      el("blockquote", {}, question.statute_words),
      question.explanation ? el("p", { class: "explain" }, question.explanation) : null,
      el("div", { class: "buttons" },
        el("button", { class: "yes", onclick: () => answer(question, "given") }, "Yes"),
        el("button", { class: "no", onclick: () => answer(question, "without") }, "No"),
        el("button", { onclick: () => answer(question, "skipped") }, "Don’t know")));
  }
  $("answer").hidden = false;
  fill($("answer"),
    el("h4", {}, data.settled ? "Answer" : "Answer so far"),
    el("p", { class: `outcome ${outcomeClass(data)}` }, data.in_words.replace(/^./, (c) => c.toUpperCase())),
    details(data),
    defences(data),
    data.follow_on.map((other) => el("div", { class: "follow" },
      el("p", {}, el("button", { class: "link", onclick: () => choose(other.section) }, `Section ${other.section}: ${other.title}`), ` — ${other.in_words}`),
      details(other))));
  const stated = [...state.given.map((n) => [n, "yes", "✓"]), ...state.without.map((n) => [n, "no", "✗"]), ...state.skipped.map((n) => [n, "unknown", "?"])];
  const raised = state.raise.map((n) => el("li", {}, el("span", { class: "mark unknown" }, "!"), el("span", { class: "words" }, `raised: general exception, section ${n}`),
    el("button", { class: "link", onclick: () => { state.raise = state.raise.filter((r) => r !== n); ask(); } }, "withdraw")));
  $("facts").hidden = !stated.length && !raised.length;
  fill($("facts"), el("h4", {}, "What you have said"), el("ul", {}, stated.map(([name, cls, sign]) => el("li", {},
    el("span", { class: `mark ${cls}` }, sign), el("span", { class: "words" }, name.replace(/_/g, " ")),
    el("button", { class: "link", onclick: () => answer({ section: state.section, name }, null) }, "change"))), raised),
    el("div", { class: "buttons" }, el("button", { onclick: () => { Object.assign(state, { given: [], without: [], skipped: [], raise: [] }); ask(); } }, "Start again")));
  $("why").hidden = false;
  $("trace").textContent = [data.trace, ...data.follow_on.map((o) => `\nSection ${o.section}\n${o.trace}`)].join("\n");
  const shown = question ? question.section : data.section;
  if (state.tab === "ask") paint(data.texts[shown], question ? question.name : null);
  else paint({ ...data.texts[data.section], marks: data.texts[data.section].marks.map((m) => ({ ...m, value: "unknown" })) }, null);
}

async function ask() {
  try {
    render(await api("/api/decide", { act: state.act, section: state.section, given: state.given, without: state.without, skipped: state.skipped, raise: state.raise }));
  } catch (error) {
    $("answer").hidden = false;
    fill($("answer"), el("p", { class: "bad" }, error.message));
  }
}

function showCheck(result) {
  const words = result.words.operative ? `${result.words.quoted} of ${result.words.operative} operative words quoted` : "";
  fill($("check"),
    el("p", { class: result.ok ? "ok" : "bad" }, result.ok ? "Every quotation is in the section and every test passes." : "This does not pass the check."),
    el("p", { class: "small" }, [`${result.tests.passed} of ${result.tests.total} tests pass`,
      result.illustrations && result.illustrations.quoted ? `${result.illustrations.passed} of ${result.illustrations.run} illustrations run agree (${result.illustrations.quoted} quoted)` : "", words].filter(Boolean).join(" · ")),
    el("ul", {}, result.findings.map((f) => el("li", {}, el("span", { class: `sev ${f.severity}` }, f.severity),
      f.line ? el("button", { class: "link", onclick: () => jump(f.line) }, `line ${f.line}`) : null, ` ${f.message}`))));
}

function jump(line) {
  const area = $("yh");
  const lines = area.value.split("\n");
  const start = lines.slice(0, line - 1).join("\n").length + (line > 1 ? 1 : 0);
  area.focus();
  area.setSelectionRange(start, start + lines[line - 1].length);
}

let timer = null;
$("yh").addEventListener("input", () => {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    try { showCheck(await api("/api/check", { act: state.act, section: state.section, yh: $("yh").value })); }
    catch (error) { fill($("check"), el("p", { class: "bad" }, error.message)); }
  }, 350);
});

function tab(name) {
  state.tab = name;
  for (const pane of ["read", "ask", "edit"]) {
    $(pane).hidden = name !== pane;
    $(`tab-${pane}`).setAttribute("aria-selected", String(name === pane));
  }
  $("legend").hidden = name !== "ask";
  if (!state.last || !state.last.texts[state.section]) return;
  if (name === "ask") render(state.last);
  else paint({ ...state.last.texts[state.section], marks: state.last.texts[state.section].marks.map((m) => ({ ...m, value: "unknown" })) }, null);
}
$("tab-read").addEventListener("click", () => tab("read"));
$("tab-ask").addEventListener("click", () => tab("ask"));
$("tab-edit").addEventListener("click", () => tab("edit"));
$("filter").addEventListener("input", listSections);
$("act").addEventListener("change", () => { state.act = $("act").value; state.section = null; listSections(); const act = state.acts.find((a) => a.act === state.act); if (act.sections.length) choose(act.sections[0].section); });

(async () => {
  state.acts = await api("/api/acts");
  fill($("act"), ...state.acts.map((a) => el("option", { value: a.act }, a.title)));
  if (!state.acts.length) return;
  state.act = state.acts[0].act;
  listSections();
  const first = state.acts[0].sections[0];
  if (first) choose(first.section);
})();
