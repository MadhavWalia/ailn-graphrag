// The film's visual system (LDR-0066): ten icons and the few shapes every scene is built from.
//
// Icons follow the DLS "Creating Icons" guideline: a 48 px grid, 3 px outline strokes (1.5 px when
// shown at 24 px), round end caps and joins, one corner radius (3), each inside one guide shape,
// one meaning each, always shown with a label. Colour is currentColor, so an icon matches its
// label (Brand when it matters now, Subtle at rest, Success when found).
(() => {
  const { el, svg } = window.demo;

  const ICONS = {
    // A page with lines of text (tall guide shape).
    article: '<rect x="10" y="5" width="28" height="38" rx="3"/><path d="M17 15h14M17 22h14M17 29h9"/>',
    // A strip of text: one passage (wide guide shape).
    passage: '<rect x="5" y="13" width="38" height="22" rx="3"/><path d="M12 21h24M12 27h16"/>',
    // The language model: a four-pointed spark, the familiar sign for AI (round guide shape).
    model: '<path d="M24 5c1.2 9.6 4.4 12.8 14 14-9.6 1.2-12.8 4.4-14 14-1.2-9.6-4.4-12.8-14-14 9.6-1.2 12.8-4.4 14-14Z"/><path d="M38 33v8M34 37h8"/>',
    // A thing (an entity): a dot in a ring.
    thing: '<circle cx="24" cy="24" r="15"/><circle cx="24" cy="24" r="5" fill="currentColor"/>',
    // A link (a relation): two things joined.
    link: '<circle cx="12" cy="35" r="6"/><circle cx="36" cy="13" r="6"/><path d="m16.5 30.5 15-13"/>',
    // An index: a drawer cabinet with two drawers.
    index: '<rect x="8" y="6" width="32" height="36" rx="3"/><path d="M8 24h32M20 15h8M20 33h8"/>',
    // A question: a speech bubble with a question mark.
    question: '<path d="M11 7h26a3 3 0 0 1 3 3v19a3 3 0 0 1-3 3H22l-8 8v-8h-3a3 3 0 0 1-3-3V10a3 3 0 0 1 3-3Z"/><path d="M19.5 15.5a4.5 4.5 0 1 1 6.3 4.1c-1.1.5-1.8 1.4-1.8 2.6"/><path d="M24 26.5v.1"/>',
    // An answer: a speech bubble with lines of text, its tail on the other side.
    answer: '<path d="M37 7H11a3 3 0 0 0-3 3v19a3 3 0 0 0 3 3h15l8 8v-8h3a3 3 0 0 0 3-3V10a3 3 0 0 0-3-3Z"/><path d="M15 16h18M15 23h12"/>',
    // A source: a page with a tick at the bottom right (the DLS decorative corner element).
    source: '<path d="M27 42H11a3 3 0 0 1-3-3V8a3 3 0 0 1 3-3h18a3 3 0 0 1 3 3v15"/><path d="M14 14h12M14 21h12M14 28h6"/><circle cx="36" cy="35" r="8"/><path d="m32.5 35 2.5 2.5 4.5-5"/>',
    // Search: the console's magnifier, on the 48 grid.
    search: '<circle cx="21" cy="21" r="13"/><path d="m31 31 11 11"/>',
  };

  // An icon as an inline SVG, sized to 12/16/24/48 px.
  function icon(name, size = 48, cls = "") {
    if (!ICONS[name]) throw new Error(`no icon ${name}`);
    const e = svg("svg", {
      viewBox: "0 0 48 48", width: size, height: size, class: `m-icon ${cls}`.trim(),
      fill: "none", stroke: "currentColor", "stroke-width": 3, "stroke-linecap": "round", "stroke-linejoin": "round",
      "aria-hidden": "true",
    });
    e.innerHTML = ICONS[name];
    return e;
  }

  // An icon with its word beside it: the DLS rule (never an icon alone where meaning could be unclear).
  function labelled(name, text, { size = 48, tone = "brand", layout = "row" } = {}) {
    const box = el("div", `m-labelled m-${layout} m-tone-${tone}`);
    box.append(icon(name, size), el("span", "m-labelled-text", text));
    return box;
  }

  // An article: a card with its icon, title and a few grey lines standing for its text.
  function card(title, { lines = 4, width = 360 } = {}) {
    const c = el("div", "m-card");
    c.style.width = `${width}px`;
    const head = el("div", "m-card-head");
    head.append(icon("article", 32), el("span", "m-card-title", title));
    c.append(head);
    for (let i = 0; i < lines; i++) {
      const line = el("div", "m-card-line");
      line.style.width = `${[100, 92, 96, 64, 88, 72][i % 6]}%`;
      c.append(line);
    }
    return c;
  }

  // A passage: a strip of text (real text, clipped to two lines).
  function strip(text, { width = 640, label = "" } = {}) {
    const s = el("div", "m-strip");
    s.style.width = `${width}px`;
    if (label) s.append(el("span", "m-strip-label", label));
    s.append(el("p", "m-strip-text", text));
    return s;
  }

  // A chip: a keyword or a short fact. Tones: neutral (at rest), brand (matters now), found (green).
  function chip(text, tone = "neutral") {
    return el("span", `m-chip m-tone-${tone}`, text);
  }

  // A thing on a map: a dot and its name. Placed by the scene in SVG coordinates.
  function node(name, { r = 12, tone = "brand", label = "right" } = {}) {
    const g = svg("g", { class: `m-node m-tone-${tone}` });
    g.append(svg("circle", { r, cx: 0, cy: 0 }));
    // "right" for a sparse map; "below" (centred under the dot) where links run along a row.
    const t = label === "below" ? svg("text", { x: 0, y: r + 30, "text-anchor": "middle" }) : svg("text", { x: r + 10, y: 8 });
    t.textContent = name;
    g.append(t);
    return g;
  }

  // An index: a drawer with its icon, its name, and a row of slots that fill as entries arrive.
  function drawer(title, { slots = 6 } = {}) {
    const d = el("div", "m-drawer");
    const head = el("div", "m-drawer-head");
    head.append(icon("index", 32), el("span", "m-drawer-title", title));
    const row = el("div", "m-drawer-slots");
    for (let i = 0; i < slots; i++) row.append(el("span", "m-slot"));
    d.append(head, row);
    return d;
  }

  // A speech bubble: the question (Brand border) or the answer (white, with its sources below).
  function bubble(text, kind = "question") {
    const b = el("div", `m-bubble m-bubble-${kind}`);
    b.append(icon(kind, 32), el("p", "m-bubble-text", text));
    return b;
  }

  // A small article on a wall of many: its icon and three grey lines, no title.
  function mini(width = 136, height = 88) {
    const m = el("div", "m-mini");
    m.style.width = `${width}px`;
    m.style.height = `${height}px`;
    m.append(icon("article", 24));
    for (const w of [100, 80, 60]) {
      const line = el("div", "m-mini-line");
      line.style.width = `${w}%`;
      m.append(line);
    }
    return m;
  }

  // A passage whose words don't matter here: grey lines standing for its text.
  function lines(width = 336, count = 2) {
    const s = el("div", "m-strip m-strip-lines");
    s.style.width = `${width}px`;
    s.append(icon("passage", 24));
    for (let i = 0; i < count; i++) {
      const line = el("div", "m-card-line");
      line.style.width = `${i === count - 1 ? 64 : 100}%`;
      s.append(line);
    }
    return s;
  }

  // Set a path to show `t` (0..1) of its length drawn, by frame.
  function drawPath(path, t) {
    const len = path.getTotalLength();
    const d = window.motion.draw(len, t);
    path.setAttribute("stroke-dasharray", d.dasharray);
    path.setAttribute("stroke-dashoffset", d.dashoffset);
  }

  window.kit = { ICONS, icon, labelled, card, strip, chip, node, drawer, bubble, mini, lines, drawPath };
})();
