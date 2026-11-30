// Scene 5, answering a question (LDR-0066; 50 s; real: the question, its keywords as LightRAG
// extracted them, the things and links its evidence used, the answer's opening, its sources).
// Beats: the question 0-8 s; keywords 8-18 s; found on the map 18-30 s; passages gathered, ranked
// and trimmed 30-40 s; the answer with its sources 40-50 s.
demo.scene({
  frames: motion.s(50),
  setup(stage, data) {
    const { el, svg } = demo;
    const kw = data.keywords || { specific: [], broad: [] };
    const names = (data.asked?.entities || []).slice(0, 10);
    const used = (data.used_links || []).filter(([a, b]) => names.includes(a) && names.includes(b));
    const sources = (data.asked?.sources || []).slice(0, 4);

    this.question = kit.bubble(data.question || "", "question");
    this.question.style.left = "480px";
    this.question.style.top = "40px";
    this.question.style.width = "960px";
    this.question.style.maxWidth = "960px";
    stage.append(this.question);

    // Beat 2: the model, and the keywords in two rows.
    this.model = kit.labelled("model", "AI model", { size: 64, tone: "alt", layout: "column" });
    this.model.style.left = "120px";
    this.model.style.top = "216px";
    this.model.style.width = "140px";
    stage.append(this.model);
    const row = (label, words, y, tone) => {
      const tag = el("p", "m-row-label", label);
      tag.style.left = "296px";
      tag.style.top = `${y - 28}px`;
      stage.append(tag);
      const box = el("div", "m-row");
      box.style.left = "296px";
      box.style.top = `${y}px`;
      const chips = words.slice(0, 5).map((w) => kit.chip(w, tone));
      box.append(...chips);
      stage.append(box);
      return { tag, chips };
    };
    // Broad on top, specific nearer the map, so the lines from specific keywords cross nothing.
    this.broad = row("Broad themes", kw.broad || [], 232, "neutral");
    this.specific = row("Specific things", kw.specific || [], 332, "brand");

    // Beat 3: the map (the evidence's things on a ring, names outwards) over a quiet background.
    this.art = svg("svg", { width: 1920, height: 1080, viewBox: "0 0 1920 1080" });
    this.art.style.left = "0px";
    this.art.style.top = "0px";
    stage.append(this.art);
    const CX = 680, CY = 680, RX = 260, RY = 160;
    const order = kit.ringOrder(names, used);
    const angle = new Map(order.map((n, i) => [n, -Math.PI / 2 + (i * 2 * Math.PI) / Math.max(1, order.length)]));
    this.at = new Map(order.map((n) => [n, [CX + RX * Math.cos(angle.get(n)), CY + RY * Math.sin(angle.get(n))]]));
    this.background = kit.scatter(40, CX, CY, RX + 100, RY + 80, 0.15)
      .filter(([x, y]) => [...this.at.values()].every(([ax, ay]) => Math.hypot(x - ax, (y - ay) * 1.4) > 100))
      .map(([x, y]) => {
        const c = svg("circle", { cx: x.toFixed(1), cy: y.toFixed(1), r: 7, fill: "var(--gray-400)" });
        this.art.append(c);
        return c;
      });
    this.linkEnds = used.map(([a, b]) => [a, b]);
    this.links = used.map(([a, b]) => {
      const [x1, y1] = this.at.get(a), [x2, y2] = this.at.get(b);
      const path = svg("path", { d: `M${x1} ${y1} L${x2} ${y2}`, class: "m-edge" });
      this.art.append(path);
      return path;
    });
    this.nodes = order.map((n) => {
      const g = kit.node(n, { r: 13, label: kit.outward(angle.get(n)), tone: "subtle" });
      const [x, y] = this.at.get(n);
      g.setAttribute("transform", `translate(${x} ${y})`);
      this.art.append(g);
      return { n, g };
    });
    // A specific keyword points to a thing only when they share a word (LightRAG matches by
    // meaning; the film shows only the matches a viewer can see for themselves).
    const words = (s) => s.toLowerCase().split(/[^a-z0-9]+/).filter((w) => w.length > 2);
    this.found = (kw.specific || []).slice(0, 5).map((k, i) => {
      const hit = order.find((n) => words(n).some((w) => words(k).includes(w)));
      if (!hit) return null;
      const chip = this.specific.chips[i];
      const line = svg("path", { class: "m-dash", d: "" });
      this.art.append(line);
      return { chip, hit, line };
    }).filter(Boolean);

    // Beat 4: the passages those things came from, ranked; a line marks what fits.
    this.passages = Array.from({ length: 6 }, (_, i) => {
      const src = sources[i % Math.max(1, sources.length)];
      const s = kit.lines(600, 1);
      const label = el("span", "m-strip-label", src ? src.title : "");
      s.prepend(label);
      s.style.left = `${1200}px`;
      s.style.top = `${200 + i * 112}px`;
      stage.append(s);
      return s;
    });
    this.budget = el("div", "m-budget");
    this.budget.append(el("span", "m-row-label", "What fits"));
    this.budget.style.left = "1176px";
    this.budget.style.top = `${200 + 4 * 112 - 10}px`;
    this.budget.style.width = "648px";
    stage.append(this.budget);

    // Beat 5: the answer and its sources.
    this.answer = kit.bubble(data.answer || "", "answer");
    this.answer.style.left = "240px";
    this.answer.style.top = "400px";
    this.answer.style.width = "1440px";
    this.answer.style.maxWidth = "1440px";
    stage.append(this.answer);
    this.cited = el("div", "m-row");
    this.cited.style.left = "296px";
    this.cited.style.top = "600px";
    this.cited.style.flexWrap = "wrap";
    this.cited.style.width = "1360px";
    const ordered = [...sources].sort((a, b) => (b.article ? 1 : 0) - (a.article ? 1 : 0));
    this.citedChips = ordered.map((s) => kit.chip(s.title, "found"));
    this.cited.append(el("span", "m-row-label", "Sources"), ...this.citedChips);
    stage.append(this.cited);
  },
  render(f) {
    const { s, appear, p } = motion;
    const fadeAt = s(40.2);
    const back = (start) => appear(f, start, s(0.6), fadeAt, s(0.6));
    demo.place(this.question, appear(f, s(0.4), s(0.7)));
    // Beat 2: the model reads the question; the keywords come out, row by row.
    demo.place(this.model, back(s(8.2)));
    [this.specific, this.broad].forEach((r, i) => {
      demo.place(r.tag, back(s(9.2) + i * s(2.2)));
      r.chips.forEach((c, j) => demo.place(c, appear(f, s(9.6) + i * s(2.2) + j * s(0.4), s(0.5), fadeAt, s(0.6))));
    });
    // Beat 3: the map; specific keywords point to the things they find; broad ones light links.
    this.background.forEach((c, i) => { c.style.opacity = String(p(f, s(18.2) + (i % 10) * s(0.05), s(0.5)) * (1 - p(f, fadeAt, s(0.6)))); });
    this.nodes.forEach(({ g }, i) => {
      g.setAttribute("class", "m-node m-tone-subtle"); // re-lit below: a frame never depends on the one before
      g.style.opacity = String(p(f, s(18.4) + i * s(0.1), s(0.5)) * (1 - p(f, fadeAt, s(0.6))));
    });
    this.found.forEach(({ chip, hit, line }, i) => {
      const at = s(20.4) + i * s(0.8);
      const r = chip.getBoundingClientRect();
      const [x2, y2] = this.at.get(hit);
      const x1 = r.left + r.width / 2, y1 = r.bottom + 4;
      const t = p(f, at, s(0.8), "move");
      line.setAttribute("d", t > 0 ? `M${x1} ${y1} L${x1 + (x2 - x1) * t} ${y1 + (y2 - y1) * t}` : "");
      line.style.opacity = String(1 - p(f, s(29), s(0.6)));
      const node = this.nodes.find((nd) => nd.n === hit);
      if (node && f >= at + s(0.8)) node.g.setAttribute("class", "m-node m-tone-brand");
    });
    this.links.forEach((path, i) => {
      const at = s(25) + i * s(0.4);
      kit.drawPath(path, p(f, at, s(0.7)));
      path.style.opacity = String(1 - p(f, fadeAt, s(0.6)));
      // A lit link lights its two things too.
      if (f >= at + s(0.7)) for (const n of this.linkEnds[i]) this.nodes.find((nd) => nd.n === n)?.g.setAttribute("class", "m-node m-tone-brand");
    });
    // Beat 4: passages arrive in rank order; the ones below the line don't fit and step back.
    this.passages.forEach((st, i) => {
      const o = appear(f, s(30.4) + i * s(0.35), s(0.5), fadeAt, s(0.6));
      if (i >= 4) o.opacity *= 1 - 0.65 * p(f, s(35), s(0.6));
      demo.place(st, o);
    });
    demo.place(this.budget, appear(f, s(34.2), s(0.6), fadeAt, s(0.6)));
    // Beat 5: the answer, then its sources, the start article first.
    demo.place(this.answer, appear(f, s(41), s(0.8)));
    demo.place(this.cited, appear(f, s(42.4), s(0.6)));
    this.citedChips.forEach((c, i) => { c.style.opacity = String(p(f, s(42.8) + i * s(0.4), s(0.4), "enter")); });
  },
});
