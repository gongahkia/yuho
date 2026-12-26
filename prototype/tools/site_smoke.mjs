// Runs the built site's compiler under Node, the way the page's worker does, over every example.
// usage: node tools/site_smoke.mjs SITE_FOLDER
import { readFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const site = resolve(process.argv[2] ?? "");
const { loadPyodide } = await import(pathToFileURL(join(site, "pyodide", "pyodide.mjs")).href);
const python = await loadPyodide({ indexURL: join(site, "pyodide") + "/" });
await python.loadPackage("pydantic", { messageCallback: () => {} });
python.unpackArchive(new Uint8Array(await readFile(join(site, "yuho.zip"))), "zip", { extractDir: "/lib" });
python.runPython('import sys\nsys.path.insert(0, "/lib")');
const playground = python.pyimport("yuho.lang.playground");
const libraryText = await readFile(join(site, "data", "library.json"), "utf8");
const docs = JSON.parse(await readFile(join(site, "data", "docs.json"), "utf8"));
const provisions = playground.load(libraryText);

const failures = [];
const run = (label, yh, source, act) => {
  const result = JSON.parse(playground.run(yh, source, act));
  const drawn = result.provisions.every((p) => p.data && p.mermaid && p.english);
  if (!result.ok || !drawn || result.canonical == null) failures.push(label);
  return result;
};
let files = 0;
for (const act of JSON.parse(libraryText).acts) {
  for (const file of act.files) {
    run(`${act.id}/${file.id}`, file.yh, file.source, act.id);
    files += 1;
  }
}
const starter = run("starter", docs.starter.yh, docs.starter.source, undefined);
if (starter.tests.passed !== starter.tests.total || starter.illustrations.passed !== 1) failures.push("starter tests");
const broken = JSON.parse(playground.run("statute 1 {", "words", undefined));
if (broken.ok || broken.findings[0]?.code !== "SYNTAX") failures.push("a broken file was not refused");
const pages = docs.groups.flatMap((group) => group.pages);
for (const page of pages) {
  if (page.example && !JSON.parse(libraryText).acts.some((a) => a.id === page.example.act && a.files.some((f) => f.id === page.example.file))) failures.push(`docs: ${page.id}`);
}
console.log(`${provisions} provisions loaded; ${files} files and the starter checked; ${pages.length} doc pages`);
if (failures.length) {
  console.error(`FAILED: ${failures.join(", ")}`);
  process.exit(1);
}
