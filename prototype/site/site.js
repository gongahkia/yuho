// The Yuho site: documentation, examples and a playground whose compiler runs in the browser.
const $ = (id) => document.getElementById(id);
const REPO = "https://github.com/gongahkia/yuho/blob/main/prototype/docs/";

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === false || value == null) continue;
    if (key === "class") node.className = value;
    else if (key === "on") for (const [name, handler] of Object.entries(value)) node.addEventListener(name, handler);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((child) => child != null && child !== false));
  return node;
}

// ---------------------------------------------------------------- highlighting .yh

const KINDS = {
  structure: "statute general_exception definitions elements conditions effects penalty illustration exception test unless",
  role: "actus_reus mens_rea circumstance condition",
  force: "obligation prohibition permission consequence",
  logic: "all_of any_of one_of not or refers breach when optional",
  facts: "given without assume expect",
  outcome: "made_out not_made_out applies does_not_apply excepted undetermined breached complied",
  sentence: "imprisonment fine caning death other",
};
const WORD_KIND = new Map(Object.entries(KINDS).flatMap(([kind, words]) => words.split(" ").map((word) => [word, kind])));
const TOKEN = /(\/\/\/[^\n]*)|(\/\/[^\n]*|\/\*[\s\S]*?\*\/)|("(?:[^"\\\n]|\\.)*"?)|(\$\d[\d,]*(?:\.\d+)?)|(\d+[A-Z]*(?:\([0-9A-Za-z]+\))*)|([A-Za-z_][A-Za-z0-9_]*)|(:=|[{};,.])|(\s+)|([\s\S])/g;
const TOKEN_CLASS = [null, "t-note", "t-comment", "t-string", "t-number", "t-number", null, "t-mark", null, null];

// The text as one block per line, coloured; `flagged` maps a line number to "error" or "warning".
function highlight(text, flagged = new Map()) {
  const lines = [el("div", { class: "line" })];
  const put = (piece, kind) => lines.at(-1).append(kind ? el("span", { class: kind }, piece) : piece);
  for (const match of text.matchAll(TOKEN)) {
    const group = match.findIndex((part, index) => index > 0 && part !== undefined);
    const kind = group === 6 ? (WORD_KIND.has(match[0]) ? `t-${WORD_KIND.get(match[0])}` : null) : TOKEN_CLASS[group];
    match[0].split("\n").forEach((piece, index) => {
      if (index > 0) lines.push(el("div", { class: "line" }));
      if (piece) put(piece, kind);
    });
  }
  lines.forEach((line, index) => {
    if (!line.firstChild) line.append("\n"); // an empty line still takes a line
    if (flagged.has(index + 1)) line.classList.add(flagged.get(index + 1));
  });
  return lines;
}

const looksLikeYuho = (text) => /:=|^\s*(statute|general_exception|test|illustration|exception|penalty|given|expect|conditions|elements)\b/m.test(text);

// ---------------------------------------------------------------- a little Markdown

const slug = (text) => text.toLowerCase().replace(/`/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

function inline(text, into, link) {
  const pattern = /(`[^`]+`)|(\*\*[^*]+(?:\*(?!\*)[^*]*)*\*\*)|(\[[^\]]+\]\([^)\s]+\))/g;
  let at = 0;
  for (const match of text.matchAll(pattern)) {
    into.append(text.slice(at, match.index));
    at = match.index + match[0].length;
    if (match[1]) into.append(el("code", {}, match[1].slice(1, -1)));
    else if (match[2]) inline(match[2].slice(2, -2), into.appendChild(el("strong")), link);
    else {
      const [, label, href] = match[3].match(/^\[([^\]]+)\]\(([^)\s]+)\)$/);
      const to = link(href);
      const anchor = el("a", { href: to, rel: /^https?:/.test(to) ? "noopener" : null });
      inline(label, anchor, link);
      into.append(anchor);
    }
  }
  into.append(text.slice(at));
  return into;
}

function markdown(text, link) {
  const out = document.createDocumentFragment();
  const lines = text.split("\n");
  const cells = (row) => row.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim());
  let at = 0;
  const list = (indent) => {
    const ordered = /^\s*\d+\./.test(lines[at]);
    const node = el(ordered ? "ol" : "ul");
    while (at < lines.length) {
      const item = lines[at].match(/^(\s*)(?:[-*]|\d+\.)\s+(.*)$/);
      if (!item || item[1].length < indent) break;
      if (item[1].length > indent) {
        node.lastChild.append(list(item[1].length));
        continue;
      }
      let body = item[2];
      at += 1;
      while (at < lines.length && /^\s+\S/.test(lines[at]) && !/^\s*(?:[-*]|\d+\.)\s/.test(lines[at])) body += " " + lines[at++].trim();
      node.append(inline(body, el("li"), link));
    }
    return node;
  };
  while (at < lines.length) {
    const line = lines[at];
    if (/^```/.test(line)) {
      const body = [];
      for (at += 1; at < lines.length && !/^```/.test(lines[at]); at += 1) body.push(lines[at]);
      at += 1;
      const code = body.join("\n");
      out.append(el("pre", { class: "code block" }, looksLikeYuho(code) ? highlight(code) : code));
    } else if (/^\|/.test(line) && /^\|?\s*:?-{2,}/.test(lines[at + 1] ?? "")) {
      const head = cells(line);
      const rows = [];
      for (at += 2; at < lines.length && /^\|/.test(lines[at]); at += 1) rows.push(cells(lines[at]));
      out.append(el("div", { class: "table" }, el("table", {},
        el("thead", {}, el("tr", {}, head.map((cell) => inline(cell, el("th"), link)))),
        el("tbody", {}, rows.map((row) => el("tr", {}, row.map((cell) => inline(cell, el("td"), link))))))));
    } else if (/^#{1,4}\s/.test(line)) {
      const [, marks, title] = line.match(/^(#{1,4})\s+(.*)$/);
      out.append(inline(title, el(`h${marks.length}`, { id: slug(title) }), link));
      at += 1;
    } else if (/^\s*(?:[-*]|\d+\.)\s/.test(line)) {
      out.append(list(line.match(/^\s*/)[0].length));
    } else if (!line.trim()) {
      at += 1;
    } else {
      const body = [];
      for (; at < lines.length && lines[at].trim() && !/^(```|#{1,4}\s|\||\s*(?:[-*]|\d+\.)\s)/.test(lines[at]); at += 1) body.push(lines[at].trim());
      out.append(inline(body.join(" "), el("p"), link));
    }
  }
  return out;
}

// ---------------------------------------------------------------- data

let docs = { groups: [], starter: { yh: "", source: "" } };
let library = { acts: [] };
const pages = () => docs.groups.flatMap((group) => group.pages);
const findFile = (act, id) => library.acts.find((a) => a.id === act)?.files.find((f) => f.id === id);

function docLink(href) {
  if (/^https?:/.test(href) || href.startsWith("#/")) return href;
  const [file, anchor] = href.split("#");
  const name = file.split("/").pop();
  const inSpec = name === "specification.md";
  if (anchor) {
    const holds = (page) => page.anchors.includes(anchor);
    const page = pages().find((p) => holds(p) && (p.id === "specification") === inSpec) ?? pages().find(holds);
    if (page) return `#/docs/${page.id}/${anchor}`;
  }
  if (inSpec) return "#/docs/specification";
  if (name === "yuho.ebnf") return "#/docs/grammar";
  if (name === "language.md") return "#/docs";
  return new URL(file, REPO).href; // another file of the repository
}

// ---------------------------------------------------------------- docs

function showDoc(id, anchor) {
  const page = pages().find((p) => p.id === id) ?? pages()[0];
  if (!page) return;
  $("doc-nav").replaceChildren(...docs.groups.map((group) => el("section", {},
    el("h2", {}, group.title),
    el("ul", {}, group.pages.map((p) => el("li", {}, el("a", { href: `#/docs/${p.id}`, class: p.id === page.id ? "here" : null }, p.title)))))));
  const article = $("doc-page");
  article.replaceChildren(markdown(page.markdown, docLink));
  if (page.example && findFile(page.example.act, page.example.file)) {
    article.append(el("p", { class: "try" },
      el("a", { class: "button", href: `#/play/${page.example.act}/${page.example.file}` }, `Open ${page.example.label} in the playground`)));
  }
  const all = pages();
  const index = all.indexOf(page);
  article.append(el("nav", { class: "pager" },
    index > 0 ? el("a", { href: `#/docs/${all[index - 1].id}` }, `← ${all[index - 1].title}`) : el("span"),
    index + 1 < all.length ? el("a", { href: `#/docs/${all[index + 1].id}` }, `${all[index + 1].title} →`) : el("span")));
  document.title = `${page.title} · Yuho`;
  const target = anchor && document.getElementById(anchor);
  if (target) target.scrollIntoView();
  else window.scrollTo(0, 0);
}

// ---------------------------------------------------------------- examples

function showExamples() {
  const count = (text, word) => (text.match(new RegExp(`^\\s*${word}\\b`, "gm")) ?? []).length;
  $("example-list").replaceChildren(...library.acts.map((act) => el("section", {},
    el("h2", {}, act.title),
    el("p", { class: "meta" }, `${act.files.length} sections. Text from ${act.source}: ${act.version}.`),
    el("ul", { class: "cards" }, act.files.map((file) => el("li", {}, el("a", { href: `#/play/${act.id}/${file.id}` },
      el("span", { class: "number" }, `s ${file.sections[0].replace(/\(.*/, "")}`),
      el("strong", {}, file.title),
      el("span", { class: "meta" }, [file.kind.replace("_", " "), `${count(file.yh, "test")} tests`,
        count(file.yh, "illustration") ? `${count(file.yh, "illustration")} illustrations` : null].filter(Boolean).join(" · ")))))))));
  document.title = "Examples · Yuho";
}

// ---------------------------------------------------------------- the playground

const TABS = [["check", "Check"], ["english", "Plain English"], ["ladder", "Ladder"], ["json", "JSON"], ["mermaid", "Mermaid"], ["canonical", "Formatted"]];
const state = { act: null, file: null, tab: "check", result: null, picked: null, editingSource: false, loadedKey: undefined };
let worker = null;
let engine = "off"; // off, loading, ready or failed
let sent = 0;
let timer = 0;

function startEngine() {
  if (worker) return;
  engine = "loading";
  worker = new Worker(new URL("worker.mjs", import.meta.url), { type: "module" });
  worker.addEventListener("message", ({ data }) => {
    if (data.ready) {
      engine = "ready";
      check();
    } else if (data.failed) {
      engine = "failed";
      setStatus("bad", "The compiler could not be loaded in this browser.");
      $("output").replaceChildren(el("p", { class: "empty" }, data.failed));
    } else if (data.id === sent) {
      if (data.error) {
        setStatus("bad", "The compiler stopped on this file.");
        $("output").replaceChildren(el("pre", { class: "code" }, data.error));
      } else {
        state.result = JSON.parse(data.result);
        render();
      }
    }
  });
  worker.addEventListener("error", (event) => {
    engine = "failed";
    setStatus("bad", `The compiler could not be loaded: ${event.message ?? "unknown error"}`);
  });
  setStatus("wait", "Loading the compiler into this page (about 16 MB, the first time only)…");
}

function setStatus(kind, text) {
  $("status").className = `status ${kind}`;
  $("status").textContent = text;
}

function check() {
  paint();
  if (engine === "off") startEngine();
  if (engine !== "ready") return;
  sent += 1;
  worker.postMessage({ id: sent, yh: $("yh").value, source: $("source").value, act: state.act });
  setStatus("wait", "Checking…");
}

function soon() {
  paint();
  clearTimeout(timer);
  timer = setTimeout(check, 350);
}

// the editor: coloured text under a see-through textarea
function paint() {
  const flagged = new Map();
  for (const finding of state.result?.findings ?? []) {
    if (finding.line && finding.severity === "error" && (finding.code === "SYNTAX" || !state.result.findings.some((f) => f.code === "SYNTAX"))) flagged.set(finding.line, "error");
  }
  $("shown").replaceChildren(...highlight($("yh").value, flagged));
}

function goToLine(line) {
  const area = $("yh");
  const starts = area.value.split("\n").slice(0, line - 1).reduce((sum, text) => sum + text.length + 1, 0);
  area.focus();
  area.setSelectionRange(starts, starts + (area.value.split("\n")[line - 1] ?? "").length);
  $("shown").children[line - 1]?.scrollIntoView({ block: "center" });
}

function paintSource() {
  const text = $("source").value;
  const marks = (state.result?.provisions ?? []).flatMap((p) => p.marks ?? []);
  const cuts = new Set([0, text.length]);
  for (const mark of marks) for (const [a, b] of mark.spans) if (b <= text.length) cuts.add(a).add(b);
  const edges = [...cuts].sort((a, b) => a - b);
  const view = $("source-view");
  view.replaceChildren();
  for (let i = 0; i + 1 < edges.length; i += 1) {
    const [a, b] = [edges[i], edges[i + 1]];
    const over = marks.filter((mark) => mark.spans.some(([s, e]) => s <= a && b <= e && e <= text.length));
    if (!over.length) {
      view.append(text.slice(a, b));
      continue;
    }
    const size = (mark) => Math.min(...mark.spans.filter(([s, e]) => s <= a && b <= e).map(([s, e]) => e - s));
    const top = over.reduce((best, mark) => (size(mark) < size(best) ? mark : best));
    const on = state.picked && over.some((mark) => mark.name === state.picked);
    view.append(el("mark", {
      class: `role-${top.role}${on ? " on" : ""}`, title: over.map((mark) => mark.name).join(", "),
      on: { click: () => pick(top.name) },
    }, text.slice(a, b)));
  }
  if (!text.trim()) view.append(el("p", { class: "empty" }, "Paste the section's words here: every quotation in the file is looked up in them."));
  view.querySelector("mark.on")?.scrollIntoView({ block: "nearest" });
}

function pick(name) {
  state.picked = state.picked === name ? null : name;
  paintSource();
  for (const box of document.querySelectorAll(".box[data-name]")) box.classList.toggle("on", box.dataset.name === state.picked);
}

// ---- what the compiler gave, one view per tab

const facts = (label, names, kind) => (names?.length ? el("span", { class: `facts ${kind}` }, el("b", {}, label), names.map((name) => el("code", {}, name))) : null);

function viewCheck(result) {
  const out = [];
  const errors = result.findings.filter((f) => f.severity === "error");
  const syntax = result.findings.filter((f) => f.code === "SYNTAX");
  const shown = syntax.length ? syntax : result.findings; // the rest only follow from a file that cannot be read
  if (syntax.length) out.push(el("p", { class: "hint" }, "The file cannot be read as written. Fix this first; nothing else is checked until it can."));
  out.push(el("ul", { class: "findings" }, shown.map((finding) => el("li", { class: finding.severity },
    el("span", { class: "tag" }, finding.severity), el("code", {}, finding.code), " ", finding.message,
    finding.line ? el("button", { class: "link", type: "button", on: { click: () => goToLine(finding.line) } }, `line ${finding.line}`) : null))));
  if (!result.findings.length) out.push(el("p", { class: "empty" }, "No findings: every quotation is in the section's words."));
  for (const provision of syntax.length ? [] : result.provisions) {
    if (!provision.runs.length) continue;
    out.push(el("h3", {}, `Section ${provision.section}: its illustrations and tests`));
    out.push(el("ul", { class: "runs" }, provision.runs.map((run) => el("li", { class: !run.run ? "idle" : run.passed ? "pass" : "fail" },
      el("div", { class: "head" },
        el("span", { class: "tag" }, !run.run ? "not run" : run.passed ? "agrees" : "differs"),
        el("strong", {}, run.kind === "illustration" ? `Illustration (${run.label})` : run.label),
        el("button", { class: "link", type: "button", on: { click: () => goToLine(run.line) } }, `line ${run.line}`)),
      run.quote ? el("blockquote", {}, run.quote) : null,
      run.run ? el("div", { class: "given" },
        facts("so", run.given, "so"), facts("not so", run.without, "no"), facts("assumed", run.assumed, "assumed"),
        el("span", { class: "facts" }, el("b", {}, "expects"), el("code", {}, run.expect)),
        run.got ? el("span", { class: "facts" }, el("b", {}, "gives"), el("code", {}, run.got)) : null) : null))));
  }
  if (!errors.length && !result.provisions.length) out.push(el("p", { class: "empty" }, "This file has no provision yet. Start with: statute 1 \"Title\" { … }"));
  return out;
}

const viewEnglish = (result) => result.provisions.map((p) => el("pre", { class: "prose" }, p.english));

const ROLE = { actus_reus: "ACTUS REUS", mens_rea: "MENS REA", circumstance: "CIRCUMSTANCE", condition: "IF" };
const FORCE = { obligation: "MUST", prohibition: "MUST NOT", permission: "MAY", consequence: "THEN" };

function box(role, cls, name, words, note, refers) {
  const title = [words, note, refers].filter(Boolean).join("\n\n");
  return el("button", { class: `box ${cls}${state.picked === name ? " on" : ""}`, type: "button", "data-name": name, title, on: { click: () => pick(name) } },
    el("span", { class: "role" }, role), el("span", { class: "name" }, name.replace(/_/g, " ")),
    words ? el("span", { class: "words" }, `“${words}”`) : null, refers ? el("span", { class: "see" }, refers) : null);
}

function rung(node) {
  const series = node.all_of, parallel = node.any_of;
  if (series || parallel) {
    const members = (series ?? parallel).map(rung);
    if (members.length === 1 && !node.name) return members[0];
    const joined = members.flatMap((member, index) => (index && series ? [el("span", { class: "wire" }), member] : [member]));
    return el("div", { class: series ? "series" : "parallel" },
      el("span", { class: "label" }, [series ? "all of" : "any one of", node.name?.replace(/_/g, " ")].filter(Boolean).join(": ")), joined);
  }
  const refers = node.refers_any_of?.map((r) => `${r.negated ? "not " : ""}${r.breach ? "breach of " : ""}s ${r.section}${r.name ? `.${r.name}` : ""}`).join(" or ");
  return box(ROLE[node.kind] ?? node.kind, `role-${node.kind}`, node.name, node.quote, node.note, refers && `see ${refers}`);
}

function viewLadder(result) {
  const drawn = result.provisions.filter((p) => p.data).map((p) => {
    const d = p.data;
    const parts = [el("div", { class: "box start" }, el("span", { class: "role" }, p.kind.replace("_", " ")), el("span", { class: "name" }, `Section ${p.section}`), el("span", { class: "words" }, p.title))];
    const add = (node) => parts.push(el("span", { class: "wire" }), node);
    if (d.conditions.all_of.length) add(rung({ all_of: d.conditions.all_of }));
    const carved = d.exceptions.map((e) => (e.all_of
      ? el("div", { class: "series" }, el("span", { class: "label" }, e.label.replace(/_/g, " ")), rung({ all_of: e.all_of }),
        e.unless ? [el("span", { class: "wire" }), el("div", { class: "parallel unless" }, el("span", { class: "label" }, "but not if"), rung(e.unless))] : null)
      : box("EXCEPTION", "role-exception", e.label, e.quote, e.note)));
    if (p.general_exceptions?.length) carved.push(el("div", { class: "box general" }, el("span", { class: "role" }, "GENERAL EXCEPTIONS"), el("span", { class: "words" }, `sections ${p.general_exceptions.join(", ")}`)));
    if (carved.length) add(el("div", { class: "parallel unless" }, el("span", { class: "label" }, "unless any one of"), carved));
    const follows = [
      ...d.effects.map((e) => box(FORCE[e.force] ?? e.force, `role-${e.force}`, e.name, e.quote, e.note)),
      ...d.penalties.map((pen) => box(pen.when ? `PENALTY when ${pen.when.replace(/_/g, " ")}` : "PENALTY", "role-penalty", "penalty", pen.in_words)),
    ];
    if (follows.length) add(follows.length > 1 ? el("div", { class: "parallel then" }, el("span", { class: "label" }, "then"), follows) : follows[0]);
    return el("div", { class: "ladder" }, parts);
  });
  if (!drawn.length) return [el("p", { class: "empty" }, "Nothing to draw yet: the file needs a provision and the section's words.")];
  return [el("p", { class: "hint" }, "Read left to right. Boxes in a row are all needed; boxes stacked between rails are alternatives. Click a box to find its words in the section."), ...drawn];
}

function copyable(text, coloured) {
  const button = el("button", { class: "link copy", type: "button" }, "Copy");
  button.addEventListener("click", async () => {
    const copied = await navigator.clipboard?.writeText(text).then(() => true, () => false);
    button.textContent = copied ? "Copied" : "Select the text to copy"; // no clipboard on a plain http page
    setTimeout(() => (button.textContent = "Copy"), 1200);
  });
  return [button, el("pre", { class: "code" }, coloured ? highlight(text) : text)];
}

const VIEWS = {
  check: viewCheck,
  english: viewEnglish,
  ladder: viewLadder,
  json: (result) => copyable(JSON.stringify({ schema: result.schema, checked_against_statute: result.ok, provisions: result.provisions.map((p) => p.data).filter(Boolean) }, null, 2)),
  mermaid: (result) => copyable(result.provisions.map((p) => `%% Section ${p.section}: ${p.title}\n${p.mermaid ?? ""}`).join("\n")),
  canonical: (result) => (result.canonical == null
    ? [el("p", { class: "empty" }, "The file has a syntax error, so it cannot be written back out yet.")]
    : [el("p", { class: "hint" }, "The same provisions in the language's standard layout. Plain // comments are not kept."),
      el("button", { class: "button small", type: "button", on: { click: () => { $("yh").value = result.canonical; check(); } } }, "Use this in the editor"),
      ...copyable(result.canonical, true)]),
};

function render() {
  const result = state.result;
  $("tabs").replaceChildren(...TABS.map(([id, label]) => el("button", {
    type: "button", role: "tab", "aria-selected": String(state.tab === id), class: state.tab === id ? "here" : null,
    on: { click: () => { state.tab = id; render(); } },
  }, label)));
  if (!result) {
    $("output").replaceChildren(el("p", { class: "empty" }, engine === "failed" ? "The compiler is not available." : "The result appears here once the compiler has loaded."));
    return;
  }
  const broken = result.findings.filter((f) => f.code === "SYNTAX").length;
  const errors = broken || result.findings.filter((f) => f.severity === "error").length;
  setStatus(errors ? "bad" : "good", errors ? `${errors} ${broken ? "syntax " : ""}error${errors > 1 ? "s" : ""}: this file is not relied on` : "Passes the check");
  const { tests, illustrations, words } = result;
  $("counts").textContent = broken ? "" : [
    tests.total ? `tests ${tests.passed}/${tests.total}` : null,
    illustrations.quoted ? `illustrations ${illustrations.passed}/${illustrations.run} run of ${illustrations.quoted} (${illustrations.on_stated_facts} on stated facts alone)` : null,
    words.operative ? `${Math.round((100 * words.quoted) / words.operative)}% of the section's words quoted` : null,
  ].filter(Boolean).join(" · ");
  $("output").replaceChildren(...VIEWS[state.tab](result).flat().filter(Boolean));
  paint();
  paintSource();
}

function openExample(act, id) {
  const key = act && id ? `${act}/${id}` : "";
  if (state.loadedKey === key) return;
  const file = key ? findFile(act, id) : null;
  if (key && !file) return;
  state.loadedKey = key;
  state.act = file ? act : null;
  state.file = file ? id : null;
  state.result = null;
  state.picked = null;
  $("yh").value = file ? file.yh : docs.starter.yh;
  $("source").value = file ? file.source : docs.starter.source;
  $("example").value = key;
  $("counts").textContent = "";
  setSourceEditing(false);
  render();
  check();
  $("editor").scrollTop = 0;
}

function setSourceEditing(editing) {
  state.editingSource = editing;
  $("source").hidden = !editing;
  $("source-view").hidden = editing;
  $("edit-source").textContent = editing ? "Done" : "Edit";
  if (!editing) paintSource();
}

function setUpPlayground() {
  $("example").replaceChildren(
    el("option", { value: "" }, "A made-up section (start here)"),
    ...library.acts.map((act) => el("optgroup", { label: act.title }, act.files.map((file) =>
      el("option", { value: `${act.id}/${file.id}` }, `s ${file.sections[0].replace(/\(.*/, "")}  ${file.title}`)))));
  $("example").addEventListener("change", (event) => (location.hash = event.target.value ? `#/play/${event.target.value}` : "#/play"));
  $("yh").addEventListener("input", soon);
  $("yh").addEventListener("keydown", (event) => {
    if (event.key !== "Tab" || event.shiftKey || event.metaKey || event.ctrlKey) return;
    event.preventDefault();
    event.target.setRangeText("    ", event.target.selectionStart, event.target.selectionEnd, "end");
    soon();
  });
  $("source").addEventListener("input", soon);
  $("edit-source").addEventListener("click", () => setSourceEditing(!state.editingSource));
}

// ---------------------------------------------------------------- routing

function route() {
  const [view = "docs", ...rest] = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  const name = ["docs", "play", "examples"].includes(view) ? view : "docs";
  for (const main of document.querySelectorAll("main.view")) main.hidden = main.id !== name;
  for (const link of document.querySelectorAll("header nav a[data-view]")) link.classList.toggle("here", link.dataset.view === name);
  document.body.dataset.view = name;
  if (name === "docs") showDoc(rest[0], rest[1]);
  else if (name === "examples") showExamples();
  else {
    document.title = "Playground · Yuho";
    if (rest.length === 2) openExample(rest[0], rest[1]);
    else if (state.loadedKey === undefined) openExample(null, null);
  }
}

const read = (path) => fetch(path).then((response) => (response.ok ? response.json() : Promise.reject(new Error(`${path}: ${response.status}`))));
Promise.all([read("data/docs.json"), read("data/library.json")]).then(([d, l]) => {
  docs = d;
  library = l;
  setUpPlayground();
  window.addEventListener("hashchange", route);
  route();
}, (error) => {
  $("doc-page").replaceChildren(el("p", { class: "empty" }, `This site's data could not be loaded (${error.message}).`));
});
