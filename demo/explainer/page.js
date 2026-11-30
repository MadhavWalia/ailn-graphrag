// The explainer (LDR-0065). window.demo.go(step) moves to a step; every step before it stays
// applied (classes at-<step> on <body>), so the picture builds up. Layout is computed, never
// random: the article's entities on an ellipse, the store's map on a sunflower spiral by degree.
(() => {
  const data = JSON.parse(document.getElementById("x-data").textContent);
  const ORDER = ["article", "passages", "things", "links", "map", "asking"];
  const NS = "http://www.w3.org/2000/svg";
  const $ = (sel) => document.querySelector(sel);
  const svg = (tag, attrs = {}) => {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    return el;
  };

  // --- the card ---
  $(".x-title").textContent = data.title;
  $(".x-source").textContent = data.source;
  for (const para of data.chunks.join("\n\n").split(/\n\s*\n|\n/).filter((s) => s.trim())) {
    const p = document.createElement("p");
    p.textContent = para.trim();
    $(".x-full").append(p);
  }

  // The entities in ring order: breadth-first from the best connected, so neighbours sit side by
  // side on the ellipse and few relations cross the middle.
  const names = (() => {
    const all = data.entities.map((e) => e.name);
    const adj = new Map(all.map((n) => [n, []]));
    for (const r of data.relations) {
      if (adj.has(r.a) && adj.has(r.b)) { adj.get(r.a).push(r.b); adj.get(r.b).push(r.a); }
    }
    const out = [], seen = new Set();
    const byDegree = [...all].sort((a, b) => adj.get(b).length - adj.get(a).length || all.indexOf(a) - all.indexOf(b));
    for (const start of byDegree) {
      if (seen.has(start)) continue;
      const queue = [start];
      seen.add(start);
      while (queue.length) {
        const n = queue.shift();
        out.push(n);
        for (const m of adj.get(n)) if (!seen.has(m)) { seen.add(m); queue.push(m); }
      }
    }
    // Then swap pairs while that removes crossings: chords (a,b) and (c,d) on a ring cross when
    // their ends interleave. Deterministic: always the same scan order.
    const edges = data.relations.filter((r) => adj.has(r.a) && adj.has(r.b));
    const crossings = (order) => {
      const at = new Map(order.map((n, i) => [n, i]));
      const chords = edges.map((r) => [at.get(r.a), at.get(r.b)].sort((x, y) => x - y));
      let c = 0;
      for (let i = 0; i < chords.length; i++)
        for (let j = i + 1; j < chords.length; j++) {
          const [a, b] = chords[i], [x, y] = chords[j];
          if ((a < x && x < b && b < y) || (x < a && a < y && y < b)) c += 1;
        }
      return c;
    };
    let best = crossings(out), better = true;
    while (better && best > 0) {
      better = false;
      for (let i = 0; i < out.length; i++)
        for (let j = i + 1; j < out.length; j++) {
          [out[i], out[j]] = [out[j], out[i]];
          const c = crossings(out);
          if (c < best) { best = c; better = true; } else [out[i], out[j]] = [out[j], out[i]];
        }
    }
    return out;
  })();
  const escape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  function marked(text) {
    // Each entity name found in the text (whole words, any case), longest first, never overlapping.
    const taken = [];
    const order = names.map((n, i) => [n, i]).sort((a, b) => b[0].length - a[0].length);
    for (const [name, i] of order) {
      const re = new RegExp(`(?<![\\p{L}\\p{N}])${escape(name)}(?![\\p{L}\\p{N}])`, "giu");
      for (const m of text.matchAll(re)) {
        const s = m.index, e = s + m[0].length;
        if (!taken.some((t) => s < t.e && e > t.s)) taken.push({ s, e, i });
      }
    }
    taken.sort((a, b) => a.s - b.s);
    const frag = document.createDocumentFragment();
    let at = 0;
    for (const t of taken) {
      frag.append(text.slice(at, t.s));
      const mark = document.createElement("mark");
      mark.className = "x-mark";
      mark.style.setProperty("--i", t.i);
      mark.textContent = text.slice(t.s, t.e);
      frag.append(mark);
      at = t.e;
    }
    frag.append(text.slice(at));
    return frag;
  }
  data.chunks.forEach((text, i) => {
    const li = document.createElement("li");
    li.style.setProperty("--i", i);
    const label = document.createElement("span");
    label.className = "x-label";
    label.textContent = `Passage ${i + 1}`;
    li.append(label, marked(text));
    $(".x-passages").append(li);
  });
  if (data.more_chunks > 0) {
    const li = document.createElement("li");
    li.className = "x-more";
    li.style.setProperty("--i", data.chunks.length);
    li.textContent = `and ${data.more_chunks} more passage${data.more_chunks === 1 ? "" : "s"}`;
    $(".x-passages").append(li);
  }

  // Fruchterman-Reingold for a fixed number of rounds from fixed starting points: no randomness,
  // so every take is the same. Pinned nodes stay put.
  function relax(nodes, links, k, rounds, centre, pull) {
    for (let round = 0; round < rounds; round++) {
      const heat = (k / 2) * (1 - round / rounds) + 0.5;
      for (const p of nodes) { p.dx = 0; p.dy = 0; }
      for (let i = 0; i < nodes.length; i++) {
        const p = nodes[i];
        for (let j = i + 1; j < nodes.length; j++) {
          const q = nodes[j];
          let dx = p.x - q.x, dy = p.y - q.y;
          const d2 = Math.max(dx * dx + dy * dy, 1), f = (k * k) / d2;
          dx *= f; dy *= f;
          p.dx += dx; p.dy += dy; q.dx -= dx; q.dy -= dy;
        }
      }
      for (const [p, q] of links) {
        const dx = p.x - q.x, dy = p.y - q.y, f = Math.max(Math.hypot(dx, dy), 1) / k;
        p.dx -= dx * f; p.dy -= dy * f; q.dx += dx * f; q.dy += dy * f;
      }
      for (const p of nodes) {
        if (p.pinned) continue;
        p.dx += (centre.x - p.x) * pull; p.dy += (centre.y - p.y) * pull * 2;
        const d = Math.max(Math.hypot(p.dx, p.dy), 1e-9), m = Math.min(d, heat);
        p.x += (p.dx / d) * m; p.y += (p.dy / d) * m;
      }
    }
  }
  // Stretch the free nodes about `centre` to fill the box [x0, x1] x [y0, y1].
  function fit(nodes, centre, x0, x1, y0, y1) {
    const free = nodes.filter((p) => !p.pinned);
    if (!free.length) return;
    let sx = Infinity, sy = Infinity;
    for (const p of free) {
      const dx = p.x - centre.x, dy = p.y - centre.y;
      if (dx > 0.5) sx = Math.min(sx, (x1 - centre.x) / dx); else if (dx < -0.5) sx = Math.min(sx, (x0 - centre.x) / dx);
      if (dy > 0.5) sy = Math.min(sy, (y1 - centre.y) / dy); else if (dy < -0.5) sy = Math.min(sy, (y0 - centre.y) / dy);
    }
    if (!Number.isFinite(sx)) sx = 1;
    if (!Number.isFinite(sy)) sy = 1;
    for (const p of free) { p.x = centre.x + (p.x - centre.x) * sx; p.y = centre.y + (p.y - centre.y) * sy; }
  }

  // --- the article's small map: an ellipse on the right ---
  const C = { x: 1410, y: 470, rx: 230, ry: 300 };
  const pos = new Map();
  names.forEach((n, i) => {
    const a = -Math.PI / 2 + (i * 2 * Math.PI) / names.length;
    pos.set(n, { x: C.x + C.rx * Math.cos(a), y: C.y + C.ry * Math.sin(a), a });
  });
  const lines = (name) => {
    // Up to two lines of about 14 characters, split at a space.
    if (name.length <= 14) return [name];
    const cut = name.lastIndexOf(" ", 16);
    if (cut < 4) return [name.length > 24 ? `${name.slice(0, 23)}…` : name];
    const rest = name.slice(cut + 1);
    return [name.slice(0, cut), rest.length > 16 ? `${rest.slice(0, 15)}…` : rest];
  };
  const asked = new Set(data.asked.entities);
  names.forEach((n, i) => {
    const p = pos.get(n);
    const g = svg("g", { class: `x-node${asked.has(n) ? " x-hit" : ""}`, style: `--i:${i}` });
    g.append(svg("circle", { cx: p.x, cy: p.y, r: 15 }));
    const cos = Math.cos(p.a), sin = Math.sin(p.a);
    const side = cos > 0.3 ? "start" : cos < -0.3 ? "end" : "middle";
    const ls = lines(n);
    const dx = side === "start" ? 26 : side === "end" ? -26 : 0;
    const dy = side === "middle" ? (sin < 0 ? -30 - (ls.length - 1) * 26 : 44) : 8 - (ls.length - 1) * 13;
    const t = svg("text", { x: p.x + dx, y: p.y + dy, "text-anchor": side });
    ls.forEach((l, k) => {
      const span = svg("tspan", { x: p.x + dx, dy: k ? 26 : 0 });
      span.textContent = l;
      t.append(span);
    });
    g.append(t);
    $(".x-nodes").append(g);
  });
  const placed = [...pos.values()].map((p) => ({ x: p.x, y: p.y, w: 60, h: 40 }));
  const free = (x, y, w) => !placed.some((q) => Math.abs(q.x - x) < (q.w + w) / 2 && Math.abs(q.y - y) < 30);
  data.relations.forEach((r, i) => {
    const a = pos.get(r.a), b = pos.get(r.b);
    if (!a || !b) return;
    const len = Math.hypot(b.x - a.x, b.y - a.y);
    const g = svg("g", { class: "x-edge", style: `--i:${i};--len:${len.toFixed(1)}` });
    g.append(svg("line", { x1: a.x, y1: a.y, x2: b.x, y2: b.y }));
    const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2 - 8, w = Math.min(22, (r.label || "").length) * 9;
    if (r.label && free(mx, my, w)) {  // a label that would collide is left out
      placed.push({ x: mx, y: my, w, h: 24 });
      const t = svg("text", { x: mx, y: my, "text-anchor": "middle" });
      t.textContent = r.label.length > 22 ? `${r.label.slice(0, 21)}…` : r.label;
      g.append(t);
    }
    $(".x-edges").append(g);
  });

  // --- the store's map: the article's map shrinks into the middle, the rest spirals round it ---
  const K = 0.6, M = { x: 960, y: 480 };
  const tx = M.x - K * C.x, ty = M.y - K * C.y;
  const inMap = (p) => ({ x: tx + K * p.x, y: ty + K * p.y });
  const others = data.map.nodes.filter((n) => !pos.has(n));
  const degree = new Map();
  for (const [a, b] of data.map.edges) for (const n of [a, b]) degree.set(n, (degree.get(n) || 0) + 1);
  const where = new Map();
  for (const n of names) where.set(n, { ...inMap(pos.get(n)), pinned: true });
  // Start on a sunflower spiral (best connected nearest the middle), then a fixed number of
  // force-directed rounds (Fruchterman-Reingold): no randomness, so every take is the same.
  const R0 = 220, RMAX = 430, STRETCH = 1.9, GOLDEN = Math.PI * (3 - Math.sqrt(5));
  const spacing = (RMAX - R0) / Math.sqrt(Math.max(1, others.length));
  others.forEach((n, i) => {
    const r = R0 + spacing * Math.sqrt(i + 0.5), a = i * GOLDEN;
    where.set(n, { x: M.x + STRETCH * r * Math.cos(a), y: M.y + r * Math.sin(a) });
  });
  const nodes = [...where.values()];
  const links = data.map.edges.map(([a, b]) => [where.get(a), where.get(b)]).filter(([p, q]) => p && q && p !== q);
  relax(nodes, links, Math.sqrt((1700 * 820) / Math.max(1, nodes.length)) * 0.45, 260, M, 0.015);
  fit(nodes, M, 90, 1830, 50, 895);
  const map = $(".x-map");
  for (const [a, b] of data.map.edges) {
    const p = where.get(a), q = where.get(b);
    if (p && q) map.append(svg("line", { x1: p.x, y1: p.y, x2: q.x, y2: q.y }));
  }
  for (const n of others) {
    const p = where.get(n);
    const r = 4 + Math.min(7, Math.sqrt(degree.get(n) || 0) * 1.4);
    map.append(svg("circle", { cx: p.x, cy: p.y, r, class: asked.has(n) ? "x-hit" : "" }));
  }
  let labelled = 0;
  for (const n of data.asked.entities) {
    const p = where.get(n);
    if (!p || labelled >= 8) continue;
    labelled += 1;
    const t = svg("text", { x: p.x + 14, y: p.y + 6, class: "x-hit" });
    t.textContent = n.length > 26 ? `${n.slice(0, 25)}…` : n;
    map.append(t);
  }

  // --- the question and its sources ---
  for (const s of data.asked.sources.slice(0, 5)) {
    const li = document.createElement("li");
    if (s.article) li.className = "x-a";
    li.append(s.title);
    if (s.article) {
      const b = document.createElement("span");
      b.className = "x-badge";
      b.textContent = "the article from the start";
      li.append(b);
    }
    $(".x-sources ol").append(li);
  }

  // --- stepping ---
  const TYPE_MS = 40;
  const typed = () => data.question.length * TYPE_MS;
  const timers = [];
  const SETTLE = {
    article: 1000,
    passages: 900 + 220 * data.chunks.length,
    things: 900 + 150 * names.length,
    links: 1400 + 180 * data.relations.length,
    map: 1800,
    asking: 500 + typed() + 2600,
  };
  function go(step) {
    const idx = ORDER.indexOf(step);
    if (idx < 0) throw new Error(`no explainer step ${step}`);
    timers.splice(0).forEach(clearTimeout);
    document.body.dataset.step = step;
    ORDER.forEach((s, i) => document.body.classList.toggle(`at-${s}`, i <= idx));
    document.body.classList.remove("at-found", "at-cited");
    $(".x-question").textContent = "";
    $(".x-small").style.transform = idx >= ORDER.indexOf("map") ? `translate(${tx}px, ${ty}px) scale(${K})` : "";
    if (step === "asking") {
      [...data.question].forEach((ch, i) =>
        timers.push(setTimeout(() => ($(".x-question").textContent += ch), 500 + i * TYPE_MS)),
      );
      timers.push(setTimeout(() => document.body.classList.add("at-found"), 500 + typed() + 400));
      timers.push(setTimeout(() => document.body.classList.add("at-cited"), 500 + typed() + 1600));
    }
  }
  window.demo = { go, settle: (step) => SETTLE[step], steps: ORDER };
})();
