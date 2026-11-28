// Graph — Explore (M4 step 1, C03). The control bar (start suggestions, Depth stepper, Max
// entities, Graph · Table) and the canvas: the vendored sigma 4 bundle (LDR-0052) draws the
// subgraph the server put in the page; selecting an entity or a relation loads its details into
// the panel (server-rendered HTML), says so to screen readers, and keeps the selection in the URL.

const $ = (sel, root = document) => root.querySelector(sel);
const announce = (text) => { const live = $("#graph-announce"); if (live) live.textContent = text; };

// ---- The control bar ------------------------------------------------------------------------------
const bar = $("[data-graph-bar]");
if (bar) {
  const depth = $("#graph-depth");
  const depthError = $("#graph-depth-error");

  // Graph · Table switches at once, with the view as it is now: edits not yet shown are put back.
  bar.addEventListener("change", (e) => {
    if (e.target.matches("[data-view]")) {
      for (const field of bar.querySelectorAll("input:not([data-view])")) {
        if (field.type === "radio") field.checked = field.defaultChecked;
        else field.value = field.defaultValue;
      }
      bar.requestSubmit();
    }
    if (e.target.name === "max") {
      e.target.closest("details").querySelector("[data-choice-label]").textContent = Number(e.target.value).toLocaleString();
    }
  });
  // The Max entities menu (radios in a DLS Menu): a click, Enter or Space picks and closes.
  bar.addEventListener("click", (e) => {
    const option = e.target.closest(".menu-choices label");
    if (!option || e.detail === 0) return;
    const menu = option.closest("details");
    setTimeout(() => { menu.open = false; menu.querySelector("summary").focus(); }, 0);
  });
  bar.addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && e.target.matches('.menu-choices input[type="radio"]')) {
      e.preventDefault();
      e.target.checked = true;
      e.target.dispatchEvent(new Event("change", { bubbles: true }));
      const menu = e.target.closest("details");
      menu.open = false;
      menu.querySelector("summary").focus();
    }
  });

  // DLS Stepper: − and + move by one and are disabled at the limits; a typed value outside them
  // gets the DLS error below the field and stops Show Graph until it is fixed.
  const stepper = $("[data-stepper]");
  const min = Number(stepper.dataset.min);
  const max = Number(stepper.dataset.max);
  const valid = () => /^\d+$/.test(depth.value.trim()) && Number(depth.value) >= min && Number(depth.value) <= max;
  const sync = () => {
    const v = Number(depth.value);
    stepper.querySelector('[data-step="-1"]').disabled = !(v > min);
    stepper.querySelector('[data-step="1"]').disabled = !(v < max);
    if (valid()) depth.setAttribute("aria-valuenow", String(v));
  };
  const showError = (on) => {
    depthError.hidden = !on;
    depthError.textContent = on ? `Enter ${min} to ${max}.` : "";
    if (on) depth.setAttribute("aria-invalid", "true"); else depth.removeAttribute("aria-invalid");
    stepper.classList.toggle("has-error", on);
  };
  const step = (by) => {
    // From a value out of range, clamp first (9 becomes 5), then step.
    const typed = Number.parseInt(depth.value, 10);
    const from = Number.isFinite(typed) ? Math.min(max, Math.max(min, typed)) : min;
    const v = valid() ? Math.min(max, Math.max(min, from + by)) : from;
    depth.value = String(v);
    showError(false);
    sync();
  };
  stepper.addEventListener("click", (e) => {
    const button = e.target.closest("[data-step]");
    if (button && !button.disabled) step(Number(button.dataset.step));
  });
  depth.addEventListener("keydown", (e) => {
    if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); step(e.key === "ArrowUp" ? 1 : -1); }
  });
  depth.addEventListener("input", () => { if (valid()) showError(false); sync(); });
  depth.addEventListener("blur", () => showError(!valid()));
  bar.addEventListener("submit", (e) => {
    if (!valid()) { e.preventDefault(); showError(true); depth.focus(); }
  });

  // Start from: suggestions as you type (a combobox and listbox), a clear button, a loading state.
  const field = $("#graph-label");
  const list = $("#graph-suggest");
  const clear = $("[data-clear]");
  const busy = $("[data-busy]");
  const store = bar.action.split("/stores/")[1].split("/")[0];
  let active = -1;
  let timer = null;
  let asked = 0;
  const close = () => { list.hidden = true; field.setAttribute("aria-expanded", "false"); field.removeAttribute("aria-activedescendant"); active = -1; };
  const choose = (li) => { field.value = li.dataset.value; close(); bar.requestSubmit(); };
  const item = (text, cls) => { const li = document.createElement("li"); if (cls) li.className = cls; li.textContent = text; return li; };
  const mark = (i) => {
    const items = [...list.querySelectorAll("li[data-value]")];
    if (!items.length) return;
    active = (i + items.length) % items.length;
    items.forEach((li, j) => li.setAttribute("aria-selected", String(j === active)));
    field.setAttribute("aria-activedescendant", items[active].id);
    items[active].scrollIntoView({ block: "nearest" });
  };
  const fetchSuggestions = async (q) => {
    const ticket = ++asked;
    busy.hidden = false;
    field.setAttribute("aria-busy", "true");
    let names = null;
    try {
      const response = await fetch(`/stores/${encodeURIComponent(store)}/graph/suggest?q=${encodeURIComponent(q)}`);
      if (response.ok) names = await response.json();
    } catch { names = null; }
    if (ticket !== asked) return;  // a newer question was asked meanwhile
    busy.hidden = true;
    field.removeAttribute("aria-busy");
    if (names === null) list.replaceChildren(item("Suggestions aren't available. Press Enter to look for this name.", "none"));
    else if (!names.length) list.replaceChildren(item("No entity has a similar name.", "none"));
    else list.replaceChildren(...names.map((name, i) => {
      const li = item(name, "");
      li.id = `graph-suggest-${i}`;
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", "false");
      li.dataset.value = name;
      return li;
    }));
    list.hidden = false;
    field.setAttribute("aria-expanded", "true");
    active = -1;
  };
  field.addEventListener("input", () => {
    clear.hidden = !field.value;
    clearTimeout(timer);
    const q = field.value.trim();
    if (!q || q === "*") { asked++; busy.hidden = true; field.removeAttribute("aria-busy"); close(); return; }
    timer = setTimeout(() => fetchSuggestions(q), 200);
  });
  clear.addEventListener("click", () => {
    field.value = "";
    clear.hidden = true;
    asked++;
    busy.hidden = true;
    close();
    field.focus();
  });
  field.addEventListener("keydown", (e) => {
    if (list.hidden) return;
    if (e.key === "ArrowDown") { e.preventDefault(); mark(active + 1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); mark(active - 1); }
    else if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === "Enter" && active >= 0) { e.preventDefault(); choose(list.querySelectorAll("li[data-value]")[active]); }
  });
  list.addEventListener("mousedown", (e) => e.preventDefault());  // keep focus in the field
  list.addEventListener("click", (e) => { const li = e.target.closest("li[data-value]"); if (li) choose(li); });
  field.addEventListener("blur", () => setTimeout(close, 100));
}

// ---- The panel ------------------------------------------------------------------------------------
const root = $("[data-graph]");
const panel = $("#graph-panel");
const store = root?.dataset.store;
let selectInCanvas = null;  // set once the canvas exists: (name) => boolean
let shown = 0;  // the latest panel request; an older answer arriving late is dropped

const setURL = (changes) => {
  const url = new URL(location.href);
  for (const key of ["sel", "rsrc", "rtgt"]) url.searchParams.delete(key);
  for (const [key, value] of Object.entries(changes)) if (value) url.searchParams.set(key, value);
  history.replaceState(null, "", url);
};
const failed = (heading, message) =>
  `<h2 id="panel-title">Details</h2><div class="notice critical"><strong>${heading}</strong><p>${message}</p></div>`;
async function load(url) {
  const ticket = ++shown;
  panel.setAttribute("aria-busy", "true");
  try {
    const response = await fetch(url);
    const html = await response.text();
    if (ticket !== shown) return false;
    panel.innerHTML = response.ok ? html : failed("We couldn't load the details.", "Select it again, or reload the page.");
    return response.ok;
  } catch {
    if (ticket === shown) panel.innerHTML = failed("We couldn't reach the console's server.", "Check that ailn-graphrag serve is running, then select it again.");
    return false;
  } finally {
    if (ticket === shown) panel.removeAttribute("aria-busy");
  }
}
async function showEntity(name) {
  setURL({ sel: name });
  if (await load(`/stores/${encodeURIComponent(store)}/graph/entity?name=${encodeURIComponent(name)}`)) {
    announce(`Showing the details of ${name}.`);
  }
}
async function showRelation(src, tgt) {
  setURL({ rsrc: src, rtgt: tgt });
  if (await load(`/stores/${encodeURIComponent(store)}/graph/relation?src=${encodeURIComponent(src)}&tgt=${encodeURIComponent(tgt)}`)) {
    announce(`Showing the relation from ${src} to ${tgt}.`);
  }
}
function clearPanel() {
  shown++;
  panel.innerHTML = '<h2 id="panel-title">Details</h2><p class="muted">Select an entity or a relation in the graph to see what LightRAG knows about it.</p>';
  setURL({});
  announce("Nothing selected.");
}
function markRow(link) {
  const row = link.closest(".graph-tables tr");
  if (!row) return;
  for (const r of document.querySelectorAll(".graph-tables tr.selected")) { r.classList.remove("selected"); r.removeAttribute("aria-current"); }
  row.classList.add("selected");
  row.setAttribute("aria-current", "true");
}
if (root) {
  // Links in the panel and the tables select in place (their href still works without script, and
  // a modified click still opens a new tab). Focus stays where it is; the selection is announced.
  document.addEventListener("click", (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button > 0) return;
    const node = e.target.closest("[data-select-node]");
    if (node && (panel.contains(node) || node.closest(".graph-tables"))) {
      e.preventDefault();
      const name = node.dataset.selectNode;
      if (!(selectInCanvas && selectInCanvas(name))) showEntity(name);
      markRow(node);
    }
    const edge = e.target.closest("[data-select-edge]");
    if (edge) { e.preventDefault(); showRelation(edge.dataset.src, edge.dataset.tgt); markRow(edge); }
  });
}

// ---- The canvas -----------------------------------------------------------------------------------
const canvas = $("#graph-canvas");
if (root && canvas) draw().catch((error) => {
  console.error(error);
  const note = canvas.querySelector("[data-graph-loading]");
  if (note) {
    const table = new URL(location.href);
    table.searchParams.set("view", "table");
    note.textContent = "The graph couldn't be drawn. ";
    const a = document.createElement("a");
    a.href = table.toString();
    a.textContent = "Show it as tables";
    note.append(a);
  }
});

function webglAvailable() {
  try { return !!document.createElement("canvas").getContext("webgl2"); } catch { return false; }
}

async function draw() {
  if (!webglAvailable()) {  // the tables carry everything the drawing shows
    const url = new URL(location.href);
    url.searchParams.set("view", "table");
    url.searchParams.set("webgl", "0");
    location.replace(url);
    return;
  }
  const lib = await import(root.dataset.bundle);
  const { Sigma, Graph, circular, forceAtlas2, FA2Layout, noverlap } = lib;
  const data = JSON.parse($("#graph-data").textContent);
  const graph = new Graph({ type: "undirected", multi: false, allowSelfLoops: false });
  const maxDegree = Math.max(1, ...data.nodes.map((n) => n.degree));
  for (const n of data.nodes) {
    graph.addNode(n.id, { label: n.id, slot: n.slot, type: n.type, degree: n.degree, size: 4 + 12 * Math.sqrt(n.degree / maxDegree) });
  }
  for (const e of data.edges) {
    if (graph.hasNode(e.source) && graph.hasNode(e.target) && !graph.hasEdge(e.source, e.target)) {
      graph.addEdgeWithKey(e.id, e.source, e.target, { keywords: e.keywords, weight: Number(e.weight) || 1 });
    }
  }

  // Colours come from the CSS tokens, so the canvas follows the theme.
  const css = () => {
    const s = getComputedStyle(document.documentElement);
    const v = (name) => s.getPropertyValue(name).trim();
    return {
      slots: Array.from({ length: 9 }, (_, i) => v(`--cat-${i}`)),
      edge: v("--graph-edge"), edgeActive: v("--graph-edge-active"), label: v("--graph-label"), fade: v("--graph-fade"),
      font: getComputedStyle(document.body).fontFamily,
    };
  };
  let colours = css();
  const paint = () => graph.updateEachNodeAttributes((_n, a) => ({ ...a, color: colours.slots[a.slot] || colours.slots[0] }));
  paint();

  // Positions: a circle to start, then ForceAtlas2 (in its worker for large graphs), then noverlap
  // with room for labels. With reduced motion, or a small graph, all of it happens before the first frame.
  circular.assign(graph);
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const settings = forceAtlas2.inferSettings(graph);
  const spread = () => noverlap.assign(graph, { maxIterations: 120, settings: { margin: 12, ratio: 1.6 } });
  const now = reduced || graph.order <= 400;
  if (now) {
    forceAtlas2.assign(graph, { iterations: graph.order <= 400 ? 200 : 100, settings });
    spread();
  }

  const renderer = new Sigma(graph, canvas, {
    customNodeState: { isActive: false, isSelected: false },
    customEdgeState: { isActive: false },
    customGraphState: { hasActiveSubgraph: false },
    primitives: { depthLayers: ["edges", "nodes", "activeEdges", "activeNodes", "topNodes"] },
    settings: {
      enableEdgeEvents: true, labelRenderedSizeThreshold: 10, labelDensity: 0.5, labelGridCellSize: 120, zIndex: true,
      itemSizesReference: "screen", autoRescaleContent: "nodes", minCameraRatio: 0.05, maxCameraRatio: 4,
    },
    styles: {
      nodes: [
        {
          color: { attribute: "color" },
          size: { attribute: "size" },
          label: { attribute: "label" },
          labelColor: () => colours.label,
          labelFont: () => colours.font,
          labelSize: 13,
        },
        { when: (_a, state, g) => g.hasActiveSubgraph && !state.isActive, then: { color: () => colours.fade, label: "" } },
        { whenState: "isActive", then: { depth: "activeNodes" } },  // neighbours' labels by density: no pile-ups
        { whenState: "isHovered", then: { depth: "topNodes", labelVisibility: "visible" } },
        { whenState: "isSelected", then: { depth: "topNodes", labelVisibility: "visible" } },
      ],
      edges: [
        { color: () => colours.edge, size: (attrs) => Math.min(4, 0.5 + Math.log2(1 + attrs.weight)) },
        { when: (_a, state, g) => g.hasActiveSubgraph && !state.isActive, then: { color: () => colours.fade } },
        { whenState: "isActive", then: { depth: "activeEdges", color: () => colours.edgeActive } },
        { whenState: "isHovered", then: { color: () => colours.edgeActive } },
      ],
    },
  });
  canvas.querySelector("[data-graph-loading]")?.remove();

  let layout = null;
  if (!now) {
    layout = new FA2Layout(graph, { settings });
    layout.start();
    setTimeout(() => { layout.stop(); spread(); }, Math.min(8000, 2000 + graph.order * 2));
  }

  // Follow the theme: re-read the tokens and redraw.
  const retheme = () => { colours = css(); paint(); renderer.refresh(); };
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", retheme);
  new MutationObserver(retheme).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  // The selected entity's ring: an element over the canvas, kept on the node as the camera moves.
  const ring = canvas.querySelector("[data-ring]");
  let selected = null;
  const placeRing = () => {
    if (!selected || !graph.hasNode(selected)) { ring.hidden = true; return; }
    const display = renderer.getNodeDisplayData(selected);
    if (!display) { ring.hidden = true; return; }
    const at = renderer.framedGraphToViewport({ x: display.x, y: display.y });
    const d = 2 * renderer.scaleSize(display.size) + 7;
    Object.assign(ring.style, { left: `${at.x}px`, top: `${at.y}px`, width: `${d}px`, height: `${d}px` });
    ring.hidden = false;
  };
  renderer.on("afterRender", placeRing);

  // Selection: the entity and its neighbours stand out, the rest fades; the panel shows its details.
  const highlight = (nodes, edgeKey = null) => {
    graph.forEachNode((n) => renderer.setNodeState(n, { isActive: !!nodes && nodes.has(n), isSelected: n === selected }));
    graph.forEachEdge((edge, _a, s, t) => renderer.setEdgeState(edge, {
      isActive: edgeKey ? edge === edgeKey : !!nodes && nodes.has(s) && nodes.has(t) && (s === selected || t === selected),
    }));
    renderer.setGraphState({ hasActiveSubgraph: !!nodes });
    placeRing();
  };
  const selectNode = (name) => {
    if (!graph.hasNode(name)) return false;
    selected = name;
    highlight(new Set([name, ...graph.neighbors(name)]));
    const pos = renderer.getNodeDisplayData(name);
    if (pos) renderer.getCamera().animate({ x: pos.x, y: pos.y }, { duration: reduced ? 0 : 300 });
    showEntity(name);
    // Below 1200 px the panel is under the canvas: say what was selected and where its details are.
    const picked = $("[data-picked]");
    if (picked) { picked.querySelector("[data-picked-name]").textContent = name; picked.hidden = false; }
    return true;
  };
  const selectEdge = (s, t) => {
    selected = null;
    highlight(new Set([s, t]), graph.edge(s, t) ?? null);
    showRelation(s, t);
  };
  selectInCanvas = selectNode;
  renderer.on("clickNode", ({ node }) => selectNode(node));
  renderer.on("clickEdge", ({ edge }) => { const [s, t] = graph.extremities(edge); selectEdge(s, t); });
  renderer.on("clickStage", () => { selected = null; highlight(null); clearPanel(); const picked = $("[data-picked]"); if (picked) picked.hidden = true; });
  renderer.on("enterNode", () => canvas.classList.add("pointing"));
  renderer.on("leaveNode", () => canvas.classList.remove("pointing"));

  // A selection in the URL (a deep link, or a reload) is restored; the server already drew its panel.
  const params = new URL(location.href).searchParams;
  const sel = params.get("sel");
  const [rs, rt] = [params.get("rsrc"), params.get("rtgt")];
  if (sel && graph.hasNode(sel)) {
    selected = sel;
    highlight(new Set([sel, ...graph.neighbors(sel)]));
  } else if (rs && rt && graph.hasNode(rs) && graph.hasNode(rt) && graph.hasEdge(rs, rt)) {
    highlight(new Set([rs, rt]), graph.edge(rs, rt));
  }
  window.addEventListener("pagehide", () => { layout?.kill(); renderer.kill(); });
}
