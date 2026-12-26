// The compiler, off the page's own thread: Python on WebAssembly, loaded from this site only.
import { loadPyodide } from "./pyodide/pyodide.mjs";

const here = new URL("./", import.meta.url);
const ready = (async () => {
  const python = await loadPyodide({ indexURL: new URL("pyodide/", here).href });
  await python.loadPackage("pydantic", { messageCallback: () => {} });
  const [code, library] = await Promise.all([
    fetch(new URL("yuho.zip", here)).then((r) => r.arrayBuffer()),
    fetch(new URL("data/library.json", here)).then((r) => r.text()),
  ]);
  python.unpackArchive(code, "zip", { extractDir: "/lib" });
  python.runPython('import sys\nsys.path.insert(0, "/lib")');
  const playground = python.pyimport("yuho.lang.playground");
  playground.load(library);
  return playground;
})();

ready.then(
  () => postMessage({ ready: true }),
  (error) => postMessage({ failed: String(error) }),
);

onmessage = async ({ data }) => {
  try {
    const playground = await ready;
    const result = playground.run(data.yh, data.source, data.act ?? undefined);
    postMessage({ id: data.id, result });
  } catch (error) {
    postMessage({ id: data.id, error: String(error) });
  }
};
