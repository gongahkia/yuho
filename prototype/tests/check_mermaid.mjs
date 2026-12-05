import { checkDiagram, loadMermaid } from "../src/yuho/experiment_mermaid.mjs";

const [prefix, diagramPath, mapPath] = process.argv.slice(2);
const { mermaid } = await loadMermaid(prefix);
await checkDiagram(mermaid, diagramPath, mapPath);
