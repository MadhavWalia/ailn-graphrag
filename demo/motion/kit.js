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

  const kit_title = (t) => String(t || "").replace(/^[A-Z]{2,6}\s+[-–—]\s+/, "").trim();

  // An article: a card with its icon, title (two lines at most) and grey lines standing for its text.
  function card(title, { lines = 4, width = 360 } = {}) {
    const c = el("div", "m-card");
    c.style.width = `${width}px`;
    const head = el("div", "m-card-head");
    head.append(icon("article", 32), el("span", "m-card-title", kit_title(title)));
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
    s.append(el("p", "m-strip-text", plain(text)));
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
    const at = {
      below: { x: 0, y: r + 30, "text-anchor": "middle" },
      above: { x: 0, y: -r - 14, "text-anchor": "middle" },
      left: { x: -r - 10, y: 8, "text-anchor": "end" },
      right: { x: r + 10, y: 8 },
    }[label] || { x: r + 10, y: 8 };
    const t = svg("text", at);
    t.textContent = short(name);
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
  // `marks`: phrases of the text to highlight (any case); `b.marks` holds them, for sweep().
  function bubble(text, kind = "question", marks = []) {
    const b = el("div", `m-bubble m-bubble-${kind}`);
    const p = el("p", "m-bubble-text");
    b.marks = highlight(p, String(text || ""), marks);
    b.append(icon(kind, 32), p);
    return b;
  }

  // Fill `p` with `text`, each phrase found (first match, any case, in text order) in a mark.
  function highlight(p, text, phrases) {
    const low = text.toLowerCase(), found = [];
    for (const phrase of phrases || []) {
      const at = low.indexOf(String(phrase).toLowerCase().trim());
      if (at >= 0) found.push([at, at + String(phrase).trim().length]);
    }
    found.sort((a, b) => a[0] - b[0]);
    const marks = [];
    let i = 0;
    for (const [a, b] of found) {
      if (a < i) continue; // overlapping phrases: the first wins
      if (a > i) p.append(document.createTextNode(text.slice(i, a)));
      const m = el("mark", "m-hl", text.slice(a, b));
      p.append(m);
      marks.push(m);
      i = b;
    }
    if (i < text.length) p.append(document.createTextNode(text.slice(i)));
    return marks;
  }

  // A highlighter's sweep over a bubble's marks, one after another from `start` (frames).
  function sweep(b, f, start, each = window.motion.s(0.6), gap = window.motion.s(0.35)) {
    (b.marks || []).forEach((m, i) => {
      const t = window.motion.p(f, start + i * gap, each, "move");
      m.style.backgroundSize = `${(t * 100).toFixed(2)}% 100%`;
      m.classList.toggle("on", t > 0.5);
    });
  }

  // A connector from (x0, y0) down to `bus`, across to x1, and down to (x1, y1): right angles with
  // rounded corners, so lines from one box to several never cross or wander.
  function elbow(x0, y0, bus, x1, y1, r = 16) {
    if (Math.abs(x1 - x0) < 1) return `M${x0} ${y0} V${y1}`;
    const dir = Math.sign(x1 - x0);
    const rr = Math.max(0, Math.min(r, Math.abs(x1 - x0) / 2, bus - y0, y1 - bus));
    return `M${x0} ${y0} V${bus - rr} Q${x0} ${bus} ${x0 + dir * rr} ${bus} H${x1 - dir * rr} Q${x1} ${bus} ${x1} ${bus + rr} V${y1}`;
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

  // The console's document status as a small DLS Multi-Step Tracker: set(i) marks steps before i
  // done (green ticks, solid connectors) and step i current (Brand).
  function tracker(steps, width = 1120) {
    const box = el("ol", "m-tracker");
    box.style.width = `${width}px`;
    const items = steps.map((name) => {
      const li = el("li", "m-step");
      li.append(el("span", "m-step-dot"), el("span", "m-step-name", name));
      box.append(li);
      return li;
    });
    box.set = (i) => items.forEach((li, k) => { li.className = `m-step${k < i ? " done" : k === i ? " current" : ""}`; });
    box.set(-1);
    return box;
  }

  // Points spread evenly over an ellipse, by a sunflower spiral: a quiet background map.
  function scatter(n, cx, cy, rx, ry, inner = 0) {
    const golden = Math.PI * (3 - Math.sqrt(5));
    return Array.from({ length: n }, (_, i) => {
      const r = inner + (1 - inner) * Math.sqrt((i + 0.5) / n), a = i * golden;
      return [cx + rx * r * Math.cos(a), cy + ry * r * Math.sin(a)];
    });
  }

  // Names in ring order: breadth-first from the best connected, then swaps while they remove
  // crossings (chords (a,b), (c,d) on a ring cross when their ends interleave). Deterministic.
  function ringOrder(names, links) {
    const adj = new Map(names.map((n) => [n, []]));
    for (const [a, b] of links) if (adj.has(a) && adj.has(b)) { adj.get(a).push(b); adj.get(b).push(a); }
    const out = [], seen = new Set();
    for (const start of [...names].sort((a, b) => adj.get(b).length - adj.get(a).length || names.indexOf(a) - names.indexOf(b))) {
      if (seen.has(start)) continue;
      const queue = [start];
      seen.add(start);
      while (queue.length) { const n = queue.shift(); out.push(n); for (const m of adj.get(n)) if (!seen.has(m)) { seen.add(m); queue.push(m); } }
    }
    const edges = links.filter(([a, b]) => adj.has(a) && adj.has(b));
    const crossings = (order) => {
      const at = new Map(order.map((n, i) => [n, i]));
      const ch = edges.map(([a, b]) => [at.get(a), at.get(b)].sort((x, y) => x - y));
      let c = 0;
      for (let i = 0; i < ch.length; i++) for (let j = i + 1; j < ch.length; j++) {
        const [a, b] = ch[i], [x, y] = ch[j];
        if ((a < x && x < b && b < y) || (x < a && a < y && y < b)) c += 1;
      }
      return c;
    };
    let best = crossings(out), better = true;
    while (better && best > 0) {
      better = false;
      for (let i = 0; i < out.length; i++) for (let j = i + 1; j < out.length; j++) {
        [out[i], out[j]] = [out[j], out[i]];
        const c = crossings(out);
        if (c < best) { best = c; better = true; } else [out[i], out[j]] = [out[j], out[i]];
      }
    }
    return out;
  }

  // Where a name goes beside a dot on a ring: outwards, away from the ring's centre.
  const outward = (angle) => { const c = Math.cos(angle), s = Math.sin(angle); return Math.abs(c) > 0.45 ? (c > 0 ? "right" : "left") : s < 0 ? "above" : "below"; };

  // Text as a viewer should read it: an article's markdown headings, "Source:" lines, bare URLs
  // and markup marks dropped, whitespace collapsed.
  function plain(text) {
    return String(text || "")
      .split(/\n/)
      .filter((l) => !/^\s*(#{1,6}\s|source:|https?:\/\/\S+\s*$)/i.test(l))
      .join(" ")
      .replace(/https?:\/\/\S+/g, "")
      .replace(/[*_`]+/g, "")
      .replace(/^\s*[-•]\s+/gm, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  // A document's title without a collection's code in front ("CHC - Credit Limit" → "Credit Limit").
  const title = (t) => String(t || "").replace(/^[A-Z]{2,6}\s+[-–—]\s+/, "").trim();

  // A name short enough for a map label.
  const short = (name, max = 24) => (name.length > max ? `${name.slice(0, max - 1).trimEnd()}…` : name);

  // Keep only the points clear of every box (each grown by `gap`): background dots off the names.
  function clearOf(points, boxes, gap = 16) {
    return points.filter(([x, y]) => boxes.every((b) => x < b.left - gap || x > b.right + gap || y < b.top - gap || y > b.bottom + gap));
  }

  // Lay elements out left to right from (x, y), wrapping at `right`: returns each one's [left, top].
  function flow(elements, x, y, right, gap = 16, rowGap = 16) {
    let cx = x, cy = y, rowH = 0;
    return elements.map((e) => {
      const r = e.getBoundingClientRect();
      if (cx > x && cx + r.width > right) { cx = x; cy += rowH + rowGap; rowH = 0; }
      const at = [cx, cy];
      cx += r.width + gap;
      rowH = Math.max(rowH, r.height);
      return at;
    });
  }

  // The problem scene's picture (scene 1), shared with the scene after it, which starts on its last
  // frame: a wall of articles, the question (its phrases highlighted), and the three articles that
  // hold the answer, each joined to the question by a connector. setup/render are called with the
  // scene (or a part of it) as `this`.
  const wall = {
    W: 136, H: 88, SPOTS: [11, 26, 48], // far apart, and no title runs into another lit article
    setup(stage, data) {
      const { svg } = window.demo;
      const COLS = 10, ROWS = 5, W = wall.W, H = wall.H, GAP = 24;
      const x0 = (1920 - (COLS * W + (COLS - 1) * GAP)) / 2, y0 = 264;
      this.cards = [];
      for (let r = 0; r < ROWS; r++) {
        for (let c = 0; c < COLS; c++) {
          const m = mini(W, H);
          m.style.left = `${x0 + c * (W + GAP)}px`;
          m.style.top = `${y0 + r * (H + GAP)}px`;
          stage.append(m);
          // Fill in from the middle outwards, so the wall grows rather than types.
          const d = Math.hypot(c - (COLS - 1) / 2, (r - (ROWS - 1) / 2) * 1.6);
          this.cards.push({ m, x: x0 + c * (W + GAP), y: y0 + r * (H + GAP), delay: d });
        }
      }
      // The three articles that hold the answer: far apart on the wall.
      const sources = (data.asked?.sources || []).slice(0, 3);
      this.lit = sources.map((s, i) => {
        const card = this.cards[wall.SPOTS[i]];
        const name = el("p", "m-caption-title", title(s.title));
        name.style.width = "200px";
        name.style.left = `${card.x + W / 2 - 100}px`;
        name.style.top = `${card.y + H + 8}px`;
        stage.append(name);
        return { card, title: name, source: s };
      });

      const count = Number(String(data.counts?.documents ?? 0).replace(/,/g, "")) || 0;
      this.total = count;
      this.head = el("div", "m-count");
      this.number = el("span", "m-big-number", "0");
      this.label = el("span", "m-heading", "help articles");
      this.head.append(this.number, this.label);
      this.head.style.left = `${x0}px`;
      this.head.style.top = "88px";
      stage.append(this.head);

      this.question = bubble(data.question || "", "question", data.film?.highlights);
      this.question.style.left = "480px";
      this.question.style.top = "56px";
      this.question.style.width = "960px";
      this.question.style.maxWidth = "960px";
      stage.append(this.question);

      // Connectors: down from the middle of the question's bottom edge (as it really wraps), along
      // a line in the gap above the wall, and down to the top of each article as it is lit.
      const q = this.question.getBoundingClientRect();
      const from = [q.left + q.width / 2, q.bottom];
      const bus = Math.max(q.bottom + 18, q.bottom + (y0 - q.bottom) / 2);
      this.art = svg("svg", { width: 1920, height: 1080, viewBox: "0 0 1920 1080" });
      this.art.style.left = "0px";
      this.art.style.top = "0px";
      stage.append(this.art);
      this.start = svg("circle", { cx: from[0], cy: from[1], r: 6, class: "m-joint" });
      this.art.append(this.start);
      this.lines = this.lit.map(({ card }) => {
        const to = [card.x + W / 2, card.y - H * 0.06 - 2]; // the lit article's top edge (it grows 12 %)
        const path = svg("path", { class: "m-connector", d: elbow(from[0], from[1], bus, to[0], to[1]) });
        const end = svg("circle", { cx: to[0], cy: to[1], r: 6, class: "m-joint" });
        this.art.append(path, end);
        return { path, end };
      });
    },
    render(f) {
      const { s, appear, p, tween } = window.motion;
      const place = window.demo.place;
      // Beat 1: the wall fills in; the number counts up to the real total.
      this.cards.forEach(({ m, delay }) => place(m, appear(f, s(0.3) + Math.round(delay * s(0.12)), s(0.5))));
      const counted = Math.round(this.total * p(f, s(0.6), s(2.4), "enter"));
      this.number.textContent = counted.toLocaleString("en-US");
      place(this.head, appear(f, s(0.4), s(0.6), s(5.6)));

      // Beat 2: the question arrives, and its key phrases are highlighted; the wall steps back.
      place(this.question, appear(f, s(6.2), s(0.7)));
      sweep(this.question, f, s(7.4));
      const dim = tween(f, s(6.4), s(0.8), 1, 0.35);
      this.cards.forEach(({ m }) => { m.style.opacity = String(Math.min(parseFloat(m.style.opacity), dim)); });

      // Beat 3: three articles light up, far apart; a connector reaches each from the question.
      this.start.style.opacity = String(p(f, s(12.2), s(0.3), "enter"));
      this.lit.forEach(({ card, title: name }, i) => {
        const start = s(12.2) + i * s(0.5);
        const on = p(f, start, s(0.6), "enter");
        card.m.classList.toggle("m-lit", f >= start);
        card.m.style.opacity = String(Math.max(parseFloat(card.m.style.opacity), on));
        card.m.style.transform = `scale(${1 + 0.12 * on})`;
        card.m.style.transformOrigin = "50% 50%";
        place(name, appear(f, start + s(0.3), s(0.5)));
        const line = this.lines[i];
        drawPath(line.path, p(f, start + s(0.1), s(1.0), "move"));
        line.end.style.opacity = String(p(f, start + s(1.0), s(0.2), "enter"));
      });
    },
  };

  window.kit = { plain, title, short, clearOf, flow, ringOrder, outward, ICONS, icon, labelled, card, strip, chip, node, drawer, bubble, highlight, sweep, elbow, wall, mini, lines, drawPath, tracker, scatter };
})();
