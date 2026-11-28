// Query's "Graph Looked At", drawn (M4 step 5, LDR-0049): the subgraph retrieval used, read-only,
// with the Graph page's bundle, palette and tokens. Loaded by query.js on the accordion's first
// open, so the Query page's first load stays light. Click or arrow keys select an entity; its
// relations in this subgraph show under the canvas.

export async function drawEmbed(box) {
  if (box.dataset.drawn) return;
  box.dataset.drawn = "1";
  const canvas = box.querySelector(".embed-canvas");
  const details = box.querySelector("[data-embed-details]");
  try {
    const { Sigma, Graph, circular, forceAtlas2, noverlap, layerBorder } = await import(box.dataset.bundle);
    const data = JSON.parse(box.querySelector("[data-embed-data]").textContent);
    const graph = new Graph({ type: "undirected", multi: false, allowSelfLoops: false });
    const top = Math.max(1, ...data.nodes.map((n) => n.degree));
    for (const n of data.nodes) graph.addNode(n.id, { label: n.id, slot: n.slot, type: n.type, size: 3.5 + 9 * Math.sqrt(n.degree / top) });
    for (const e of data.edges) {
      if (graph.hasNode(e.source) && graph.hasNode(e.target) && !graph.hasEdge(e.source, e.target)) graph.addEdge(e.source, e.target, { keywords: e.keywords });
    }
    const tokens = () => {
      const s = getComputedStyle(document.documentElement);
      const v = (k) => s.getPropertyValue(k).trim();
      return { slots: Array.from({ length: 17 }, (_, i) => v(`--cat-${i}`)), edge: v("--graph-edge"), edgeActive: v("--graph-edge-active"), label: v("--graph-label"), fade: v("--graph-fade"), fadeNode: v("--graph-fade-node"), ring: v("--graph-node-ring") };
    };
    let c = tokens();
    const paint = () => graph.updateEachNodeAttributes((_n, a) => ({ ...a, color: c.slots[a.slot] || c.slots[0] }));
    paint();
    circular.assign(graph);
    forceAtlas2.assign(graph, { iterations: 150, settings: forceAtlas2.inferSettings(graph) });
    noverlap.assign(graph, { maxIterations: 80, settings: { margin: 10, ratio: 1.5 } });
    let selected = null;
    const renderer = new Sigma(graph, canvas, {
      customNodeState: { isActive: false },
      customEdgeState: { isActive: false },
      customGraphState: { hasActiveSubgraph: false },
      primitives: {
        depthLayers: ["edges", "nodes", "activeEdges", "activeNodes"],
        nodes: {
          variables: { ringColor: { type: "color", default: "#ffffff" }, coreColor: { type: "color", default: "#ffffff" } },
          layers: [layerBorder({ borders: [
            { size: 1.5, mode: "pixels", color: { attribute: "ringColor" } },
            { size: 0.55, color: { attribute: "color" } },  // slots 9–16: the band of a hollow ring
            { size: 0, color: { attribute: "coreColor" }, fill: true },
          ] })],
        },
      },
      settings: { itemSizesReference: "screen", autoRescaleContent: "nodes", labelRenderedSizeThreshold: 9, labelDensity: 0.6 },
      styles: {
        nodes: [
          { color: { attribute: "color" }, ringColor: () => c.ring, coreColor: (a) => (a.slot > 8 ? c.ring : a.color), size: { attribute: "size" }, label: { attribute: "label" }, labelColor: () => c.label, labelSize: 12 },
          { when: (_a, st, g) => g.hasActiveSubgraph && !st.isActive, then: { color: () => c.fadeNode, coreColor: (a) => (a.slot > 8 ? c.ring : c.fadeNode), label: "" } },
          { whenState: "isActive", then: { depth: "activeNodes", labelVisibility: "visible" } },
        ],
        edges: [
          { color: () => c.edge, size: 0.8 },
          { when: (_a, st, g) => g.hasActiveSubgraph && !st.isActive, then: { color: () => c.fade } },
          { whenState: "isActive", then: { depth: "activeEdges", color: () => c.edgeActive } },
        ],
      },
    });
    box.querySelector("[data-embed-loading]")?.remove();
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const camera = renderer.getCamera();
    const show = (name) => {
      selected = name;
      const near = new Set([name, ...graph.neighbors(name)]);
      graph.forEachNode((n) => renderer.setNodeState(n, { isActive: near.has(n) }));
      graph.forEachEdge((e, _a, s, t) => renderer.setEdgeState(e, { isActive: s === name || t === name }));
      renderer.setGraphState({ hasActiveSubgraph: true });
      const h = document.createElement("h4");
      h.className = "panel-h";
      h.textContent = `${name} (${graph.getNodeAttribute(name, "type")})`;
      const ul = document.createElement("ul");
      ul.className = "panel-list rel-list";
      graph.forEachEdge(name, (_e, a, s, t) => {
        const li = document.createElement("li");
        li.textContent = s === name ? t : s;  // relations are undirected (LD-37)
        if (a.keywords) { const k = document.createElement("span"); k.className = "muted"; k.textContent = ` ${a.keywords}`; li.append(k); }
        ul.append(li);
      });
      details.replaceChildren(h, ul.childElementCount ? ul : Object.assign(document.createElement("p"), { className: "muted", textContent: "No relations in this subgraph." }));
    };
    renderer.on("clickNode", ({ node }) => show(node));
    const clear = () => {
      selected = null;
      graph.forEachNode((n) => renderer.setNodeState(n, { isActive: false }));
      graph.forEachEdge((e) => renderer.setEdgeState(e, { isActive: false }));
      renderer.setGraphState({ hasActiveSubgraph: false });
    };
    renderer.on("clickStage", clear);
    const d = reduced ? 0 : 250;
    box.addEventListener("click", (e) => {
      const b = e.target.closest("[data-embed-camera]");
      if (!b) return;
      const k = b.dataset.embedCamera;
      if (k === "zoom-in") camera.animate({ ratio: camera.ratio / 1.5 }, { duration: d });
      if (k === "zoom-out") camera.animate({ ratio: camera.ratio * 1.5 }, { duration: d });
      if (k === "fit") camera.animate({ x: 0.5, y: 0.5, ratio: 1, angle: 0 }, { duration: d });
    });
    // Keyboard: the arrows walk the entities (most connected first); Escape clears.
    const order = graph.nodes().sort((a, b) => graph.degree(b) - graph.degree(a));
    canvas.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowDown" || e.key === "ArrowLeft" || e.key === "ArrowUp") {
        e.preventDefault();
        const i = selected ? order.indexOf(selected) : -1;
        const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : -1;
        show(order[(i + step + order.length) % order.length]);
      } else if (e.key === "Escape") clear();
    });
    const retheme = () => { c = tokens(); paint(); renderer.refresh(); };
    new MutationObserver(retheme).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", retheme);
  } catch (error) {
    console.error(error);
    const note = box.querySelector("[data-embed-loading]") || canvas;
    note.textContent = "The graph couldn't be drawn here; the Table view lists it.";
  }
}
