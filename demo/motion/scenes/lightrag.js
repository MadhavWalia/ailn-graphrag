// Scene 3, LightRAG (LDR-0066; 25 s; real: the answer's sources and the things linking them, from
// the capture's `lightrag` block). The things each article mentions rise out of it into a map and
// are linked; the question lights the things it names, and the light walks the links to every
// article that holds part of the answer.
// Beats: the map 0-9 s; the question finds and follows 9-17 s; every source reached 17-25 s.
demo.scene({
  frames: motion.s(25),
  setup(stage, data) {
    const { svg } = demo;
    const sources = (data.asked?.sources || []).slice(0, 3);
    const lr = data.lightrag || { nodes: [], links: [] };
    const CX = [480, 960, 1440], W = 400, CARD_Y = 744;

    // The source articles along the bottom.
    this.cards = sources.map((s, i) => {
      const c = kit.card(s.title, { lines: 2, width: W });
      c.style.left = `${CX[i] - W / 2}px`;
      c.style.top = `${CARD_Y}px`;
      stage.append(c);
      const tick = kit.icon("source", 32, "m-tone-found");
      tick.style.position = "absolute";
      tick.style.right = "20px";
      tick.style.top = "20px";
      c.style.position = "absolute";
      c.style.paddingRight = "72px"; // room for the tick, so it never covers the title
      c.append(tick);
      return { c, tick, x: CX[i], s };
    });

    // The map: each thing above the articles it comes from (shared ones between them), two rows.
    const nodes = lr.nodes.filter((n) => (n.sources || []).some((i) => i < this.cards.length)).slice(0, 12);
    const groups = new Map();
    nodes.forEach((n) => {
      const key = n.sources.filter((i) => i < this.cards.length).join(",");
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(n);
    });
    this.at = new Map();
    for (const [key, list] of groups) {
      const idx = key.split(",").map(Number);
      const gx = idx.reduce((a, i) => a + CX[i], 0) / idx.length;
      const shared = idx.length > 1;
      list.forEach((n, k) => {
        const spread = (k - (list.length - 1) / 2) * 190;
        const row = shared ? 0 : 1 + (k % 2);
        this.at.set(n.name, { x: gx + spread, y: [296, 440, 584][row], n, from: CX[idx[0]] });
      });
    }
    // Keep every label clear of the next thing on its row: sweep left to right, then re-centre the
    // row on the frame. Widths are estimated from the name (24 px type), the same on every render.
    const rows = new Map();
    for (const v of this.at.values()) {
      if (!rows.has(v.y)) rows.set(v.y, []);
      rows.get(v.y).push(v);
    }
    for (const row of rows.values()) {
      row.sort((a, b) => a.x - b.x || a.n.name.localeCompare(b.n.name));
      const half = (v) => (kit.short(v.n.name).length * 14) / 2; // labels (shortened) are centred under their dots
      for (let i = 1; i < row.length; i++) row[i].x = Math.max(row[i].x, row[i - 1].x + half(row[i - 1]) + half(row[i]) + 64);
      const left = row[0].x - half(row[0]), right = row[row.length - 1].x + half(row[row.length - 1]);
      const shift = Math.min(1840 - right, Math.max(80 - left, (left + right) / 2 > 960 ? 0 : 0));
      if (right > 1840 || left < 80) row.forEach((v) => { v.x += shift; });
    }

    this.art = svg("svg", { width: 1920, height: 1080, viewBox: "0 0 1920 1080" });
    this.art.style.left = "0px";
    this.art.style.top = "0px";
    stage.append(this.art);
    // "Comes from" lines, thing to article: quiet grey.
    this.roots = [];
    for (const { x, y, n } of this.at.values()) {
      for (const i of n.sources) {
        if (i >= this.cards.length) continue;
        const path = svg("path", { d: `M${x} ${y} L${CX[i]} ${CARD_Y}`, class: "m-edge m-tone-subtle" });
        this.art.append(path);
        this.roots.push({ path, name: n.name, card: i });
      }
    }
    // Links between things.
    this.links = lr.links
      .filter(([a, b]) => this.at.has(a) && this.at.has(b))
      .map(([a, b]) => {
        const p = this.at.get(a), q = this.at.get(b);
        const path = svg("path", { d: `M${p.x} ${p.y} L${q.x} ${q.y}`, class: "m-edge" });
        this.art.append(path);
        return { a, b, path };
      });
    this.dots = [...this.at.values()].map(({ x, y, n, from }) => {
      const g = kit.node(n.name, { r: 14, label: "below" });
      this.art.append(g);
      return { g, x, y, n, from };
    });

    // The walk: breadth-first from the things the question names, one link at a time.
    const adj = new Map([...this.at.keys()].map((k) => [k, []]));
    this.links.forEach((l, i) => { adj.get(l.a).push([l.b, i]); adj.get(l.b).push([l.a, i]); });
    const hits = nodes.filter((n) => n.hit && this.at.has(n.name)).map((n) => n.name);
    this.reached = new Map(hits.map((h) => [h, 0]));
    this.walked = new Map();
    let frontier = [...hits], step = 1;
    while (frontier.length) {
      const next = [];
      for (const name of frontier) {
        for (const [other, li] of adj.get(name)) {
          if (this.reached.has(other)) continue;
          this.reached.set(other, step);
          this.walked.set(li, step);
          next.push(other);
        }
      }
      frontier = next;
      step += 1;
    }
    // When each article is reached: the earliest step of any thing that comes from it.
    this.cardStep = this.cards.map((_, i) => {
      const steps = [...this.at.values()].filter(({ n }) => n.sources.includes(i)).map(({ n }) => this.reached.get(n.name)).filter((v) => v !== undefined);
      return steps.length ? Math.min(...steps) : null;
    });
    // The walk's last stretch: a green line from the first thing reached in each article down into
    // it, so the light visibly flows through to every source.
    this.flows = this.cards.map((_, i) => {
      if (this.cardStep[i] === null) return null;
      const v = [...this.at.values()].find(({ n }) => n.sources.includes(i) && this.reached.get(n.name) === this.cardStep[i]);
      const path = svg("path", { d: `M${v.x} ${v.y} L${CX[i]} ${CARD_Y}`, class: "m-edge m-tone-found" });
      this.art.insertBefore(path, this.dots[0]?.g || null);
      return { path, step: this.cardStep[i] };
    });

    this.question = kit.bubble(data.question || "", "question", data.film?.highlights);
    kit.sweep(this.question, 1, 0, 1, 0); // its key phrases highlighted, as when it was asked
    this.question.style.left = "480px";
    this.question.style.top = "48px";
    this.question.style.width = "960px";
    this.question.style.maxWidth = "960px";
    stage.append(this.question);
  },
  render(f) {
    const { s, appear, p, lerp } = motion;
    const WALK0 = s(12.6), STEP = s(1.1);
    // Beat 1: the articles, then their things rise out of them, then the links draw.
    this.cards.forEach(({ c }, i) => demo.place(c, appear(f, s(0.3) + i * s(0.25), s(0.6))));
    this.dots.forEach(({ g, x, y, from, n }, i) => {
      const start = s(1.6) + i * s(0.18);
      const t = p(f, start, s(1.0), "move");
      g.setAttribute("transform", `translate(${lerp(from, x, t).toFixed(2)} ${lerp(744, y, t).toFixed(2)})`);
      g.style.opacity = String(p(f, start, s(0.3), "enter"));
      // Beat 2: the things the question names light up; the walk turns the rest green as it arrives.
      const step = this.reached.get(n.name);
      const hitOn = n.hit && f >= s(10.8);
      const reachedOn = step !== undefined && step > 0 && f >= WALK0 + (step - 1) * STEP + s(0.6);
      g.setAttribute("class", `m-node m-tone-${hitOn ? "brand" : reachedOn ? "found" : "brand"}`);
      g.querySelector("circle").setAttribute("r", hitOn ? 18 : 14);
      g.querySelector("circle").style.stroke = hitOn ? "var(--bright-blue-200)" : "";
      g.querySelector("circle").style.strokeWidth = hitOn ? "8" : "";
    });
    this.roots.forEach(({ path }, i) => {
      kit.drawPath(path, p(f, s(2.6) + i * s(0.08), s(0.6)));
      path.style.opacity = String(1 - 0.7 * p(f, s(7.2), s(1.0))); // step back once the links are drawn
    });
    this.links.forEach(({ path }, i) => {
      kit.drawPath(path, p(f, s(4.6) + i * s(0.2), s(0.7)));
      const step = this.walked.get(i);
      path.setAttribute("class", `m-edge${step !== undefined && f >= WALK0 + (step - 1) * STEP ? " m-tone-found" : ""}`);
    });
    demo.place(this.question, appear(f, s(9.2), s(0.7)));
    this.flows.forEach((flow) => {
      if (!flow) return;
      const start = flow.step === 0 ? s(10.9) : WALK0 + (flow.step - 1) * STEP + s(0.4);
      kit.drawPath(flow.path, p(f, start, s(0.5), "move"));
    });
    // Beat 3: each article turns green with a tick when the walk reaches one of its things.
    this.cards.forEach(({ c, tick }, i) => {
      const step = this.cardStep[i];
      const at = step === null ? Infinity : step === 0 ? s(11.4) : WALK0 + (step - 1) * STEP + s(0.8);
      const on = p(f, at, s(0.4), "enter");
      c.style.borderColor = on > 0.5 ? "var(--status-success)" : "";
      c.style.borderWidth = on > 0.5 ? "2px" : "";
      tick.style.opacity = String(on);
    });
  },
});
