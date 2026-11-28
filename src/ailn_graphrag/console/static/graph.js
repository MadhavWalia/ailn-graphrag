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

// Graph · Table: its own small form, switched at once.
document.addEventListener("change", (e) => {
  if (e.target.matches?.(".view-form [data-view]")) e.target.form.requestSubmit();
});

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
// Which of the panel's accordions are open: kept while you move between entities (this tab only).
const FOLDS_KEY = "ailn.graph.folds";
const readFolds = () => { try { return JSON.parse(sessionStorage.getItem(FOLDS_KEY)); } catch { return null; } };
const applyFolds = () => {
  const open = readFolds();
  if (!open || !panel) return;
  for (const d of panel.querySelectorAll("details[data-fold]")) d.open = d.dataset.fold === "overview" || open.includes(d.dataset.fold);
};
panel?.addEventListener("toggle", (e) => {
  if (!e.target.matches?.("details[data-fold]")) return;
  const open = [...panel.querySelectorAll("details[data-fold]")].filter((d) => d.open).map((d) => d.dataset.fold);
  try { sessionStorage.setItem(FOLDS_KEY, JSON.stringify(open)); } catch { /* storage off: the defaults */ }
}, true);
applyFolds();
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
    applyFolds();
    window.htmx?.process(panel);  // its Edit, Delete, menus and Chunks are htmx controls
    return response.ok;
  } catch {
    if (ticket === shown) panel.innerHTML = failed("We couldn't reach the console's server.", "Check that ailn-graphrag serve is running, then select it again.");
    return false;
  } finally {
    if (ticket === shown) panel.removeAttribute("aria-busy");
  }
}
async function showEntity(name, { say = true } = {}) {
  setURL({ sel: name });
  if (await load(`/stores/${encodeURIComponent(store)}/graph/entity?name=${encodeURIComponent(name)}`) && say) {
    announce(`Showing the details of ${name}.`);
  }
}
async function showRelation(src, tgt) {
  setURL({ rsrc: src, rtgt: tgt });
  if (await load(`/stores/${encodeURIComponent(store)}/graph/relation?src=${encodeURIComponent(src)}&tgt=${encodeURIComponent(tgt)}`)) {
    announce(`Showing the relation between ${src} and ${tgt}.`);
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

const SETTINGS_KEY = "ailn-graph-settings";
const DEFAULTS = { labels: true, edgeLabels: false, hideEdges: false, drag: false };
const readSettings = () => { try { return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(SETTINGS_KEY) || "{}") }; } catch { return { ...DEFAULTS }; } };
const saveSettings = (v) => { try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(v)); } catch {} };

async function draw() {
  if (!webglAvailable()) {  // the tables carry everything the drawing shows
    const url = new URL(location.href);
    url.searchParams.set("view", "table");
    url.searchParams.set("webgl", "0");
    location.replace(url);
    return;
  }
  const lib = await import(root.dataset.bundle);
  const { Sigma, Graph, circular, circlepack, random, forceLayout, forceAtlas2, FA2Layout, noverlap, shortestPath } = lib;
  const data = JSON.parse($("#graph-data").textContent);
  const graph = new Graph({ type: "undirected", multi: false, allowSelfLoops: false });
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const settings = readSettings();
  const hiddenSlots = new Set();

  const addData = (d, near = null) => {
    const added = [];
    const maxDegree = Math.max(1, ...d.nodes.map((n) => n.degree), ...graph.mapNodes((_n, a) => a.degree || 0));
    d.nodes.forEach((n, i) => {
      if (graph.hasNode(n.id)) return;
      let x = Math.random(), y = Math.random();
      if (near && graph.hasNode(near)) {  // new neighbours start in a ring around the expanded entity
        const c = graph.getNodeAttributes(near);
        const angle = (2 * Math.PI * i) / Math.max(1, d.nodes.length);
        x = c.x + Math.cos(angle) * 0.5; y = c.y + Math.sin(angle) * 0.5;
      }
      graph.addNode(n.id, { label: n.id, slot: n.slot, type: n.type, degree: n.degree, x, y });
      added.push(n.id);
    });
    for (const e of d.edges) {
      if (graph.hasNode(e.source) && graph.hasNode(e.target) && !graph.hasEdge(e.source, e.target)) {
        graph.addEdgeWithKey(e.id, e.source, e.target, { keywords: e.keywords, label: e.keywords, weight: Number(e.weight) || 1 });
      }
    }
    graph.forEachNode((n) => graph.setNodeAttribute(n, "degree", graph.degree(n)));
    const top = Math.max(1, ...graph.mapNodes((n) => graph.degree(n)));
    graph.forEachNode((n) => graph.setNodeAttribute(n, "size", 3.5 + 10.5 * Math.sqrt(graph.degree(n) / top)));
    const hubs = new Set(graph.nodes().sort((a, b) => graph.degree(b) - graph.degree(a)).slice(0, 8).filter((n) => graph.degree(n) > 2));
    graph.forEachNode((n) => graph.setNodeAttribute(n, "hub", hubs.has(n)));
    void maxDegree;
    return added;
  };
  addData(data);

  // Colours come from the CSS tokens, so the canvas follows the theme.
  const css = () => {
    const st = getComputedStyle(document.documentElement);
    const v = (name) => st.getPropertyValue(name).trim();
    return {
      slots: Array.from({ length: 17 }, (_, i) => v(`--cat-${i}`)),
      edge: v("--graph-edge"), edgeActive: v("--graph-edge-active"), label: v("--graph-label"), fade: v("--graph-fade"),
      fadeNode: v("--graph-fade-node"), ring: v("--graph-node-ring"), halo: v("--graph-halo"),
      font: getComputedStyle(document.body).fontFamily,
    };
  };
  let colours = css();
  const paint = () => graph.updateEachNodeAttributes((_n, a) => ({ ...a, color: colours.slots[a.slot] || colours.slots[0] }));
  paint();

  // Positions: kept per view in this browser, so a revisit doesn't reshuffle; otherwise a circle,
  // then ForceAtlas2 (before the first frame for small graphs or reduced motion, else in its worker).
  const posKey = `ailn-graph-pos:${store}:${new URL(location.href).searchParams.get("label")}:${new URL(location.href).searchParams.get("depth") || ""}:${new URL(location.href).searchParams.get("max") || ""}`;
  const savePositions = () => {
    const pos = {};
    graph.forEachNode((n, a) => { pos[n] = [a.x, a.y]; });
    try { localStorage.setItem(posKey, JSON.stringify(pos)); } catch {}
  };
  let restored = false;
  try {
    const pos = JSON.parse(localStorage.getItem(posKey) || "null");
    if (pos && graph.everyNode((n) => n in pos)) {
      graph.forEachNode((n) => { graph.setNodeAttribute(n, "x", pos[n][0]); graph.setNodeAttribute(n, "y", pos[n][1]); });
      restored = true;
    }
  } catch {}
  const fa2Settings = () => forceAtlas2.inferSettings(graph);
  const spread = () => noverlap.assign(graph, { maxIterations: 120, settings: { margin: 12, ratio: 1.6 } });
  const small = graph.order <= 400;
  if (!restored) {
    circular.assign(graph);
    if (reduced || small) {
      forceAtlas2.assign(graph, { iterations: small ? 200 : 100, settings: fa2Settings() });
      spread();
      savePositions();
    }
  }

  // Views of the graph: the selection, a comparison, a focus (ego view), a find.
  let selected = null;
  let compare = null;  // { a, b, path: [] }
  let focus = null;    // { node, saved }
  let found = null;    // Set of matches

  const renderer = new Sigma(graph, canvas, {
    customNodeState: { isActive: false, isSelected: false, isOnPath: false },
    customEdgeState: { isActive: false, isOnPath: false },
    customGraphState: { hasActiveSubgraph: false },
    primitives: {
      depthLayers: ["edges", "nodes", "activeEdges", "activeNodes", "topNodes"],
      // A ring of the canvas surface round each node, so overlapping nodes stay separate (dataviz).
      nodes: {
        variables: { ringColor: { type: "color", default: "#ffffff" }, coreColor: { type: "color", default: "#ffffff" } },
        layers: [lib.layerBorder({ borders: [
          { size: 1.5, mode: "pixels", color: { attribute: "ringColor" } },
          { size: 0.55, color: { attribute: "color" } },  // slots 9–16: the band of a hollow ring
          { size: 0, color: { attribute: "coreColor" }, fill: true },
        ] })],
      },
    },
    settings: {
      enableEdgeEvents: true, labelRenderedSizeThreshold: 10, labelDensity: 0.5, labelGridCellSize: 120, zIndex: true,
      itemSizesReference: "screen", autoRescaleContent: "nodes", minCameraRatio: 0.05, maxCameraRatio: 4,
      renderLabels: settings.labels, renderEdgeLabels: settings.edgeLabels, enableNodeDrag: settings.drag,
      autoRescale: settings.drag ? "once" : true,
    },
    styles: {
      nodes: [
        {
          color: { attribute: "color" },
          ringColor: () => colours.ring,
          coreColor: (a) => (a.slot > 8 ? colours.ring : a.color),  // slots 9–16 are hollow rings (LDR-0058)
          size: { attribute: "size" },
          label: { attribute: "label" },
          labelColor: () => colours.label,
          labelFont: () => colours.font,
          labelBackgroundColor: () => colours.halo,  // a halo of the canvas, so labels read over dots
          labelBackgroundPadding: 2,
          labelSize: 13,
        },
        { when: (a) => hiddenSlots.has(a.slot), then: { visibility: "hidden" } },
        { when: (a) => a.hub, then: { labelVisibility: "visible" } },  // the biggest hubs are always named
        { when: (_a, state, g) => g.hasActiveSubgraph && !state.isActive, then: { color: () => colours.fadeNode, coreColor: (a) => (a.slot > 8 ? colours.ring : colours.fadeNode), label: "" } },
        { whenState: "isActive", then: { depth: "activeNodes" } },
        { whenState: "isOnPath", then: { depth: "topNodes", labelVisibility: "visible" } },
        { whenState: "isHovered", then: { depth: "topNodes", labelVisibility: "visible" } },
        { whenState: "isSelected", then: { depth: "topNodes", labelVisibility: "visible" } },
      ],
      edges: [
        { color: () => colours.edge, size: (a) => Math.min(2.5, 0.6 + 0.45 * Math.log2(1 + a.weight)), label: { attribute: "label" }, labelColor: () => colours.label, labelSize: 11 },
        { when: (a) => a.hidden, then: { visibility: "hidden" } },
        { when: (_a, state, gs) => gs.hasActiveSubgraph && !state.isActive, then: { color: () => colours.fade, label: "" } },
        { when: (_a, state, gs) => settings.hideEdges && gs.hasActiveSubgraph && !state.isActive, then: { visibility: "hidden" } },
        { whenState: "isActive", then: { depth: "activeEdges", color: () => colours.edgeActive, size: (a) => Math.min(3, 1 + 0.5 * Math.log2(1 + a.weight)) } },
        { whenState: "isOnPath", then: { depth: "activeEdges", color: () => colours.label, size: 3 } },
        { whenState: "isHovered", then: { color: () => colours.edgeActive } },
      ],
    },
  });
  // An edge whose end is hidden by the legend is hidden too.
  const edgeHidden = (edge) => { const [s, t] = graph.extremities(edge); return hiddenSlots.has(graph.getNodeAttribute(s, "slot")) || hiddenSlots.has(graph.getNodeAttribute(t, "slot")); };
  canvas.querySelector("[data-graph-loading]")?.remove();

  let layout = null;
  const stopButton = $("[data-layout-stop]");
  const stopLayout = () => {
    if (!layout) return;
    layout.kill();
    layout = null;
    stopButton.hidden = true;
    spread();
    savePositions();
    renderer.refresh();
  };
  const runFA2 = (seconds) => {
    stopLayout();
    if (reduced) { forceAtlas2.assign(graph, { iterations: 150, settings: fa2Settings() }); spread(); savePositions(); renderer.refresh(); return; }
    layout = new FA2Layout(graph, { settings: fa2Settings() });
    layout.start();
    stopButton.hidden = false;
    if (seconds) setTimeout(stopLayout, seconds * 1000);
  };
  if (!restored && !(reduced || small)) runFA2(Math.min(8, 2 + graph.order / 500));
  stopButton?.addEventListener("click", () => { stopLayout(); announce("Layout stopped."); });

  // Layouts move entities to their new places (a short tween, none with reduced motion).
  const moveTo = (target) => {
    const from = {};
    graph.forEachNode((n, a) => { from[n] = [a.x, a.y]; });
    const done = () => { spread(); savePositions(); renderer.refresh(); };
    if (reduced) {
      graph.forEachNode((n) => { if (target[n]) { graph.setNodeAttribute(n, "x", target[n].x); graph.setNodeAttribute(n, "y", target[n].y); } });
      done();
      return;
    }
    const start = performance.now();
    const step = (now) => {
      const t = Math.min(1, (now - start) / 450);
      const k = t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2;
      graph.forEachNode((n) => {
        if (!target[n]) return;
        graph.setNodeAttribute(n, "x", from[n][0] + (target[n].x - from[n][0]) * k);
        graph.setNodeAttribute(n, "y", from[n][1] + (target[n].y - from[n][1]) * k);
      });
      if (t < 1) requestAnimationFrame(step); else done();
    };
    requestAnimationFrame(step);
  };
  const LAYOUTS = {
    fa2: () => runFA2(0),
    force: () => moveTo(forceLayout(graph, { maxIterations: 200 })),
    circular: () => moveTo(circular(graph, { scale: 100 })),
    circlepack: () => moveTo(circlepack(graph, { hierarchyAttributes: ["slot"], scale: 100 })),
    random: () => moveTo(random(graph, { scale: 100 })),
    noverlap: () => moveTo(noverlap(graph, { maxIterations: 200, settings: { margin: 12, ratio: 1.6 } })),
  };
  document.addEventListener("click", (e) => {
    const button = e.target.closest("[data-layout]");
    if (!button) return;
    button.closest("details").open = false;
    stopLayout();
    LAYOUTS[button.dataset.layout]();
    for (const b of document.querySelectorAll("[data-layout]")) b.setAttribute("aria-pressed", String(b === button));
    announce(`Layout: ${button.textContent.trim()}.`);
  });

  // The camera: rotation, zoom, fit, full screen.
  const camera = renderer.getCamera();
  const duration = reduced ? 0 : 250;
  const CAMERA = {
    "rotate-left": () => camera.animate({ angle: camera.angle - Math.PI / 8 }, { duration }),
    "rotate-right": () => camera.animate({ angle: camera.angle + Math.PI / 8 }, { duration }),
    "zoom-in": () => camera.animate({ ratio: camera.ratio / 1.5 }, { duration }),
    "zoom-out": () => camera.animate({ ratio: camera.ratio * 1.5 }, { duration }),
    fit: () => camera.animate({ x: 0.5, y: 0.5, ratio: 1, angle: 0 }, { duration }),
    fullscreen: () => {
      const box = canvas.closest(".graph-main");
      if (document.fullscreenElement) document.exitFullscreen(); else box.requestFullscreen?.();
    },
  };
  document.addEventListener("click", (e) => {
    const button = e.target.closest("[data-camera]");
    if (button) CAMERA[button.dataset.camera]();
  });
  document.addEventListener("fullscreenchange", () => {
    const button = $('[data-camera="fullscreen"]');
    const on = !!document.fullscreenElement;
    button?.setAttribute("aria-label", on ? "Leave Full Screen" : "Full Screen");
    button?.setAttribute("title", on ? "Leave Full Screen" : "Full Screen");
    setTimeout(() => renderer.refresh(), 50);
  });

  // View settings (kept in this browser).
  const applySettings = () => {
    renderer.setSetting("renderLabels", settings.labels);
    renderer.setSetting("renderEdgeLabels", settings.edgeLabels);
    renderer.setSetting("enableNodeDrag", settings.drag);
    for (const box of document.querySelectorAll("[data-setting]")) box.checked = !!settings[box.dataset.setting];
    renderer.refresh();
  };
  document.addEventListener("change", (e) => {
    const box = e.target.closest("[data-setting]");
    if (!box) return;
    settings[box.dataset.setting] = box.checked;
    saveSettings(settings);
    applySettings();
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest("[data-settings-reset]")) return;
    Object.assign(settings, DEFAULTS);
    saveSettings(settings);
    applySettings();
    announce("View settings reset.");
  });
  applySettings();
  renderer.on("nodeDragEnd", savePositions);

  // Follow the theme: re-read the tokens and redraw.
  const retheme = () => { colours = css(); paint(); renderer.refresh(); };
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", retheme);
  new MutationObserver(retheme).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  // The selected entity's ring, kept on the node as the camera moves.
  const ring = canvas.querySelector("[data-ring]");
  const placeRing = () => {
    if (!selected || !graph.hasNode(selected)) { ring.hidden = true; return; }
    const display = renderer.getNodeDisplayData(selected);
    if (!display || display.hidden) { ring.hidden = true; return; }
    const at = renderer.framedGraphToViewport({ x: display.x, y: display.y });
    const d = 2 * renderer.scaleSize(display.size) + 11;  // a clear gap, so it never merges with a ring node's band
    Object.assign(ring.style, { left: `${at.x}px`, top: `${at.y}px`, width: `${d}px`, height: `${d}px` });
    ring.hidden = false;
  };
  renderer.on("afterRender", placeRing);

  // Highlighting: a set of active entities (the rest fades), edges between them, a path.
  const highlight = (nodes, { edgeKey = null, path = [] } = {}) => {
    const onPath = new Set(path);
    const pathEdges = new Set();
    for (let i = 1; i < path.length; i++) { const k = graph.edge(path[i - 1], path[i]); if (k) pathEdges.add(k); }
    graph.forEachNode((n) => renderer.setNodeState(n, { isActive: !!nodes && nodes.has(n), isSelected: n === selected, isOnPath: onPath.has(n) }));
    graph.forEachEdge((edge, _a, s, t) => renderer.setEdgeState(edge, {
      isActive: edgeKey ? edge === edgeKey : !!nodes && nodes.has(s) && nodes.has(t) && (path.length ? pathEdges.has(edge) : (s === selected || t === selected || !selected)),
      isOnPath: pathEdges.has(edge),
    }));
    renderer.setGraphState({ hasActiveSubgraph: !!nodes });
    placeRing();
  };
  const neighbourhood = (name) => new Set([name, ...graph.neighbors(name)]);
  const counts = () => {
    const status = $("#graph-status");
    if (status) status.firstChild.textContent = status.firstChild.textContent.replace(/·\s[\d,]+ entit(?:y|ies)\s·\s[\d,]+ relations?/, `· ${graph.order.toLocaleString()} entit${graph.order === 1 ? "y" : "ies"} · ${graph.size.toLocaleString()} relation${graph.size === 1 ? "" : "s"}`);
  };
  const picked = (name) => {
    const line = $("[data-picked]");
    if (!line) return;
    line.hidden = !name;
    if (name) line.querySelector("[data-picked-name]").textContent = name;
  };

  const selectNode = (name, { fromKeyboard = false } = {}) => {
    if (!graph.hasNode(name)) return false;
    if (compare && compare.waiting) { finishCompare(name); return true; }
    selected = name;
    compare = null;
    highlight(neighbourhood(name));
    const pos = renderer.getNodeDisplayData(name);
    if (pos && !fromKeyboard) camera.animate({ x: pos.x, y: pos.y }, { duration });
    showEntity(name, { say: !fromKeyboard });  // the keyboard says more itself (type, relations)
    picked(name);
    return true;
  };
  const selectEdge = (s, t) => {
    selected = null;
    compare = null;
    highlight(new Set([s, t]), { edgeKey: graph.edge(s, t) ?? null });
    showRelation(s, t);
    picked(null);
  };
  selectInCanvas = selectNode;
  const clearAll = () => {
    selected = null; compare = null; found = null;
    endFocus();
    highlight(null);
    clearPanel();
    picked(null);
  };

  // Expand: load an entity's neighbourhood into the view. Hide: take it out of this view only.
  const expand = async (name) => {
    const response = await fetch(`/stores/${encodeURIComponent(store)}/graph/fragment?label=${encodeURIComponent(name)}&depth=1&max=200`);
    if (!response.ok) { announce(`We couldn't load the neighbours of ${name}.`); return; }
    const more = await response.json();
    const added = addData(more, name);
    paint();
    if (added.length) {
      forceAtlas2.assign(graph, { iterations: 30, settings: fa2Settings() });
      spread();
      savePositions();
    }
    counts();
    renderer.refresh();
    if (graph.hasNode(name)) { selected = name; highlight(neighbourhood(name)); }
    announce(added.length ? `${added.length} entit${added.length === 1 ? "y" : "ies"} added around ${name}.` : `Everything around ${name} is already in view.`);
  };
  const prune = (name) => {
    if (!graph.hasNode(name)) return;
    graph.dropNode(name);
    if (selected === name) { selected = null; clearPanel(); }
    highlight(null);
    counts();
    savePositions();
    announce(`${name} hidden from this view. Show the graph again to bring it back.`);
  };
  renderer.on("doubleClickNode", (e) => { e.preventSigmaDefault(); expand(e.node); });

  // Focus (ego view): the entity in the middle, its neighbours around it, the rest faded.
  const endFocus = () => {
    if (!focus) return;
    const saved = focus.saved;
    focus = null;
    $("[data-focus-end]")?.remove();
    moveTo(saved);
  };
  const startFocus = (name) => {
    if (!graph.hasNode(name)) return;
    endFocus();
    const saved = {};
    graph.forEachNode((n, a) => { saved[n] = { x: a.x, y: a.y }; });
    const c = graph.getNodeAttributes(name);
    const around = graph.neighbors(name);
    const target = { [name]: { x: c.x, y: c.y } };
    const r = 30 + 4 * around.length;
    around.forEach((n, i) => { const t = (2 * Math.PI * i) / around.length; target[n] = { x: c.x + r * Math.cos(t), y: c.y + r * Math.sin(t) }; });
    focus = { node: name, saved };
    selected = name;
    highlight(neighbourhood(name));
    const target2 = {};
    for (const [k, v] of Object.entries(target)) target2[k] = v;
    graph.forEachNode((n) => { if (!target2[n]) target2[n] = saved[n]; });
    // moveTo saves positions; a focus is temporary, so keep the saved ones.
    let keep = null;
    try { keep = localStorage.getItem(posKey); } catch { /* storage off: no saved positions */ }
    moveTo(target2);
    setTimeout(() => { try { if (keep) localStorage.setItem(posKey, keep); } catch {} }, reduced ? 0 : 500);
    const end = document.createElement("button");
    end.type = "button";
    end.className = "btn-text";
    end.dataset.focusEnd = "";
    end.textContent = `End Focus on ${name}`;
    end.addEventListener("click", () => { endFocus(); announce("Focus ended."); });
    $("[data-toolbar]")?.append(end);
    announce(`Focused on ${name} and its ${around.length} neighbours.`);
  };

  // Compare two entities: the shortest path between them in this view, highlighted and listed.
  const finishCompare = async (b) => {
    const a = compare.a;
    compare = { a, b, path: [] };
    await showCompare(a, b);
  };
  const showCompare = async (a, b) => {
    const path = graph.hasNode(a) && graph.hasNode(b) ? shortestPath(graph, a, b) || [] : [];
    compare = { a, b, path };
    selected = null;
    highlight(new Set(path.length ? path : [a, b]), { path });
    setURL({});
    await load(`/stores/${encodeURIComponent(store)}/graph/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`);
    const box = panel.querySelector("[data-paths]");
    if (box) {
      if (path.length) {
        // Each step: the entity, then the relation to the next (its keywords, a link that selects it).
        const ol = document.createElement("ol");
        ol.className = "path-list";
        path.forEach((n, i) => {
          const li = document.createElement("li");
          li.append(n);
          if (i < path.length - 1) {
            const next = path[i + 1];
            const key = graph.edge(n, next);
            const [s, t] = key ? graph.extremities(key) : [n, next];
            const a = document.createElement("a");
            a.href = "#";
            a.dataset.selectEdge = "";
            a.dataset.src = s;
            a.dataset.tgt = t;
            a.textContent = (key && graph.getEdgeAttribute(key, "keywords")) || "related";
            const via = document.createElement("span");
            via.className = "path-via";
            via.append(" → ", a, " →");
            li.append(via);
          }
          ol.append(li);
        });
        box.replaceChildren(ol);
        panel.querySelector("[data-load-more-line]")?.setAttribute("hidden", "");
      } else {
        panel.querySelector("[data-load-more-line]")?.removeAttribute("hidden");
        const p = document.createElement("p");
        p.className = "muted";
        p.textContent = "No path in this view. Load More fetches what is around both.";
        box.replaceChildren(p);
      }
    }
    announce(path.length ? `${a} to ${b}: a path of ${path.length - 1} step${path.length === 2 ? "" : "s"}.` : `No path between ${a} and ${b} in this view.`);
  };
  const startCompare = (a) => {
    compare = { a, waiting: true };
    announce(`Select a second entity to compare with ${a}.`);
    const note = panel.querySelector("[data-compare]")?.closest(".panel-actions");
    if (note) {
      const p = document.createElement("p");
      p.className = "help";
      p.textContent = `Now select a second entity in the graph to compare with ${a}.`;
      note.after(p);
    }
  };
  const loadMore = async (a, b) => {
    for (const name of [a, b]) {
      const response = await fetch(`/stores/${encodeURIComponent(store)}/graph/fragment?label=${encodeURIComponent(name)}&depth=2&max=500`);
      if (response.ok) addData(await response.json(), name);
    }
    paint();
    forceAtlas2.assign(graph, { iterations: 40, settings: fa2Settings() });
    spread();
    counts();
    renderer.refresh();
    await showCompare(a, b);
  };

  renderer.on("clickNode", ({ node, event }) => {
    if (event?.original?.shiftKey && selected && selected !== node) { compare = { a: selected, b: node }; showCompare(selected, node); return; }
    selectNode(node);
  });
  renderer.on("clickEdge", ({ edge }) => { const [s, t] = graph.extremities(edge); selectEdge(s, t); });
  renderer.on("clickStage", () => { if (!compare?.waiting) clearAll(); });
  renderer.on("enterNode", () => canvas.classList.add("pointing"));
  renderer.on("leaveNode", () => canvas.classList.remove("pointing"));

  // The panel's view actions, and relations picked from the panel light up their edge.
  panel.addEventListener("click", (e) => {
    const t = e.target;
    const by = (attr) => t.closest(`[${attr}]`)?.getAttribute(attr);
    if (by("data-expand")) { e.preventDefault(); expand(by("data-expand")); }
    else if (by("data-prune")) { e.preventDefault(); prune(by("data-prune")); }
    else if (by("data-focus-node")) { e.preventDefault(); startFocus(by("data-focus-node")); }
    else if (by("data-compare")) { e.preventDefault(); startCompare(by("data-compare")); }
    else if (t.closest("[data-load-more]")) { const b = t.closest("[data-load-more]"); loadMore(b.dataset.a, b.dataset.b); }
    else if (t.closest("[data-end-compare]")) { clearAll(); announce("Comparison ended."); }
    const edge = t.closest("[data-select-edge]");
    if (edge && graph.hasNode(edge.dataset.src) && graph.hasNode(edge.dataset.tgt)) {
      highlight(new Set([edge.dataset.src, edge.dataset.tgt]), { edgeKey: graph.edge(edge.dataset.src, edge.dataset.tgt) ?? null });
    }
  }, true);

  // Legend: a type's button hides or shows it.
  document.addEventListener("click", (e) => {
    const toggle = e.target.closest(".legend-toggle");
    if (!toggle) return;
    const slot = Number(toggle.dataset.slot);
    const shown = toggle.getAttribute("aria-pressed") === "true";
    toggle.setAttribute("aria-pressed", String(!shown));
    toggle.querySelector(".visually-hidden").textContent = shown ? " hidden" : " shown";
    if (shown) hiddenSlots.add(slot); else hiddenSlots.delete(slot);
    graph.forEachEdge((edge) => graph.setEdgeAttribute(edge, "hidden", edgeHidden(edge)));
    renderer.refresh();
    announce(`${toggle.dataset.type || "Other"} ${shown ? "hidden" : "shown"}.`);
  });

  // Find in view: matching entities stand out; Enter selects the first.
  const find = $("[data-find]");
  const findResult = $("#graph-find-result");
  find?.addEventListener("input", () => {
    const q = find.value.trim().toLowerCase();
    if (!q) { found = null; findResult.textContent = ""; highlight(selected ? neighbourhood(selected) : null); return; }
    found = new Set(graph.filterNodes((n) => n.toLowerCase().includes(q)));
    findResult.textContent = found.size ? `${found.size} found` : "None found";
    highlight(found.size ? found : null);
  });
  find?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && found?.size) { e.preventDefault(); selectNode([...found][0]); }
    if (e.key === "Escape") { find.value = ""; find.dispatchEvent(new Event("input")); }
  });

  // Keyboard on the canvas: arrows to the nearest neighbour that way, Enter to the details,
  // Escape to clear, + − 0 for the camera, / to find (from anywhere outside a field).
  const viewportOf = (n) => { const d = renderer.getNodeDisplayData(n); return d ? renderer.framedGraphToViewport({ x: d.x, y: d.y }) : null; };
  const toward = (from, key) => {
    const origin = viewportOf(from);
    const dir = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowDown: [0, 1], ArrowUp: [0, -1] }[key];
    let best = null, bestScore = Infinity;
    const candidates = graph.neighbors(from).length ? graph.neighbors(from) : graph.nodes().filter((n) => n !== from);
    for (const n of candidates) {
      if (hiddenSlots.has(graph.getNodeAttribute(n, "slot"))) continue;
      const p = viewportOf(n);
      if (!p) continue;
      const dx = p.x - origin.x, dy = p.y - origin.y;
      const along = dx * dir[0] + dy * dir[1];
      if (along <= 0) continue;
      const score = Math.hypot(dx, dy) + 2 * Math.abs(dx * dir[1] - dy * dir[0]);
      if (score < bestScore) { bestScore = score; best = n; }
    }
    return best;
  };
  canvas.addEventListener("keydown", (e) => {
    if (e.key.startsWith("Arrow")) {
      e.preventDefault();
      const start = selected && graph.hasNode(selected) ? selected : graph.nodes().sort((x, y) => graph.degree(y) - graph.degree(x))[0];
      const next = selected ? toward(start, e.key) : start;
      if (next) {
        selectNode(next, { fromKeyboard: true });
        const pos = renderer.getNodeDisplayData(next);
        if (pos) camera.animate({ x: pos.x, y: pos.y }, { duration });
        announce(`${next}, ${graph.getNodeAttribute(next, "type")}, ${graph.degree(next)} relation${graph.degree(next) === 1 ? "" : "s"} in view.`);
      } else announce("No entity that way.");
    } else if (e.key === "Enter" && selected) { e.preventDefault(); panel.focus(); }
    else if (e.key === "Escape") { e.preventDefault(); clearAll(); }
    else if (e.key === "+" || e.key === "=") { e.preventDefault(); CAMERA["zoom-in"](); }
    else if (e.key === "-") { e.preventDefault(); CAMERA["zoom-out"](); }
    else if (e.key === "0") { e.preventDefault(); CAMERA.fit(); }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.target.closest?.("input, textarea, select, [contenteditable], dialog")) return;
    e.preventDefault();
    find?.focus();
  });

  // A selection in the URL (a deep link, or a reload) is restored; the server already drew its panel.
  const params = new URL(location.href).searchParams;
  const sel = params.get("sel");
  const [rs, rt] = [params.get("rsrc"), params.get("rtgt")];
  if (sel && graph.hasNode(sel)) {
    selected = sel;
    highlight(neighbourhood(sel));
  } else if (rs && rt && graph.hasNode(rs) && graph.hasNode(rt) && graph.hasEdge(rs, rt)) {
    highlight(new Set([rs, rt]), { edgeKey: graph.edge(rs, rt) });
  }
  window.addEventListener("pagehide", () => { layout?.kill(); renderer.kill(); });
}
