// Draws the Mermaid text the playground sends, in a frame of its own, and says how tall the drawing is.
mermaid.initialize({
  startOnLoad: false,
  securityLevel: "strict",
  theme: "base",
  themeVariables: { fontFamily: '"Avenir Next", "Segoe UI", system-ui, sans-serif', fontSize: "14px", primaryColor: "#ffffff", primaryTextColor: "#2b0a3d", primaryBorderColor: "#2b0a3d", lineColor: "#2b0a3d", edgeLabelBackground: "#f6ecff", tertiaryColor: "#f6ecff" },
  themeCSS: ".node rect { rx: 10px; ry: 10px; stroke-width: 1.5px; } .flowchart-link { stroke-width: 1.5px; }",
  flowchart: { htmlLabels: true, useMaxWidth: false, curve: "basis" }, // its own size: a drawing squeezed to the pane cannot be read
});
let turn = 0;
const report = () => parent.postMessage({ height: Math.ceil(document.body.getBoundingClientRect().height) + 18 }, location.origin); // room for a sideways scroll bar
addEventListener("message", async (event) => {
  if (event.source !== parent || event.origin !== location.origin || !Array.isArray(event.data?.diagrams)) return;
  const mine = (turn += 1);
  const figures = [];
  for (const [index, diagram] of event.data.diagrams.entries()) {
    const figure = document.createElement("figure");
    const caption = figure.appendChild(document.createElement("figcaption"));
    caption.textContent = String(diagram.title);
    const id = `drawing-${mine}-${index}`;
    try {
      const down = String(diagram.text).replace(/^(\s*flowchart)\s+LR\b/m, "$1 TD"); // top to bottom: a pane is taller than it is wide
      const { svg } = await mermaid.render(id, down);
      figure.insertAdjacentHTML("beforeend", svg);
    } catch (error) {
      document.getElementById(id)?.remove(); // Mermaid leaves its own error drawing behind
      document.getElementById(`d${id}`)?.remove();
      const failed = figure.appendChild(document.createElement("p"));
      failed.className = "failed";
      failed.textContent = `Mermaid could not draw this: ${error.message ?? error}`;
    }
    figures.push(figure);
  }
  if (mine !== turn) return; // a newer text arrived while this one was being drawn
  document.body.querySelectorAll("figure").forEach((figure) => figure.remove());
  document.body.prepend(...figures);
  report();
});
new ResizeObserver(report).observe(document.body);
