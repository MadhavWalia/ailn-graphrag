// Scene 2, plain AI search (LDR-0066; 30 s; staged, the user's choice W5). It starts on the problem
// scene's last frame (kit.wall; `continues` in the storyboard): the wall steps away and the three
// lit articles become Articles 1-3, each cut into passages P1-P3 in its own muted colour. The
// passages become dots, laid out by wording; the question fetches the three closest, all from one
// article, and misses the other two. The question stays at the top throughout.
// Beats: passages 0-8 s; arranged by wording 8-16 s; fetched and missed 16-30 s.
demo.scene({
  frames: motion.s(30),
  setup(stage, data) {
    const { el, svg } = demo;
    this.wall = {};
    kit.wall.setup.call(this.wall, stage, data);
    this.END = motion.s(20) - 1; // the problem scene's last frame
    const q = this.wall.question.getBoundingClientRect();

    // The articles, Article 1 (the answer's own) first, as columns across the frame.
    const lit = this.wall.lit;
    const order = [...lit].sort((a, b) => (b.source.article ? 1 : 0) - (a.source.article ? 1 : 0));
    const M = 96, G = 64, W = (1920 - 2 * M - 2 * G) / 3;
    const CX = [0, 1, 2].map((i) => M + W / 2 + i * (W + G));
    const labelTop = q.bottom + 36, headTop = labelTop + 40;
    this.cols = order.map((l, i) => {
      const head = kit.card(l.source.title, { lines: 0, width: W });
      head.style.left = `${CX[i] - W / 2}px`;
      head.style.top = `${headTop}px`;
      stage.append(head);
      const label = el("p", `m-art-label m-art-${i + 1}`, `Article ${i + 1}`);
      label.style.left = `${CX[i] - W / 2}px`;
      label.style.top = `${labelTop}px`;
      stage.append(label);
      return { l, head, label, x: CX[i], title: kit.title(l.source.title) };
    });
    const headH = Math.max(...this.cols.map((c) => c.head.getBoundingClientRect().height));
    this.cols.forEach((c) => { c.head.style.height = `${headH}px`; });
    const PH = 96, PG = 24, passTop = headTop + headH + 24;
    this.cols.forEach((c, i) => {
      c.strips = [0, 1, 2].map((k) => {
        const e = el("div", `m-passage m-art-${i + 1}`);
        e.style.left = `${c.x - W / 2}px`;
        e.style.top = `${passTop + k * (PH + PG)}px`;
        e.style.width = `${W}px`;
        const lines = el("div", "m-passage-lines");
        lines.append(el("span"), el("span"));
        e.append(el("span", "m-passage-tag", `P${k + 1}`), lines);
        stage.append(e);
        return { e, x: c.x, y: passTop + k * (PH + PG) + PH / 2 };
      });
    });

    // "Arranged by wording": the question's place, and every passage's place around it (staged).
    this.q = { x: 960, y: Math.max(500, q.bottom + 280) };
    const spots = [
      [[-110, -60], [95, -80], [115, 75]], // Article 1: close to the question
      [[-640, -90], [-540, 70], [-660, 110]], // Article 2: a cluster far to the left
      [[520, 0], [620, -60], [580, 140]], // Article 3: a cluster far to the right
    ];
    this.art = svg("svg", { width: 1920, height: 1080, viewBox: "0 0 1920 1080" });
    this.art.style.left = "0px";
    this.art.style.top = "0px";
    stage.append(this.art);
    this.ring = svg("circle", { cx: this.q.x, cy: this.q.y, r: 0, fill: "var(--bright-blue-100)", stroke: "var(--border-brand)", "stroke-width": 2 });
    this.art.append(this.ring);
    this.groups = this.cols.map((_, i) => {
      const at = spots[i].map(([dx, dy]) => [this.q.x + dx, this.q.y + dy]);
      const cx = at.reduce((a, pt) => a + pt[0], 0) / 3, cy = at.reduce((a, pt) => a + pt[1], 0) / 3;
      const r = i === 0 ? 170 : Math.max(...at.map((pt) => Math.hypot(pt[0] - cx, pt[1] - cy))) + 56;
      let ring = null;
      if (i > 0) {
        ring = svg("circle", { cx, cy, r, class: "m-missed-ring" });
        this.art.append(ring);
      }
      return { i, at, cx, cy, r, ring };
    });
    this.dots = [];
    this.cols.forEach((c, i) => c.strips.forEach((st, k) => {
      const g = svg("g", { class: `m-pdot m-art-${i + 1}` });
      g.append(svg("circle", { r: 22, cx: 0, cy: 0 }));
      const t = svg("text", { x: 0, y: 1 });
      t.textContent = `P${k + 1}`;
      g.append(t);
      this.art.append(g);
      this.dots.push({ g, col: i, from: [st.x, st.y], to: this.groups[i].at[k] });
    }));
    this.qdot = kit.labelled("question", "The question", { size: 48, tone: "brand", layout: "column" });
    this.qdot.style.left = `${this.q.x - 110}px`;
    this.qdot.style.width = "220px";
    this.qdot.style.top = `${this.q.y - 24}px`;
    stage.append(this.qdot);

    // Under each cluster: its "Article N" label (carried down from its column) and its title. The
    // answer's own article's title gives way to "The 3 closest in wording" once they are fetched.
    this.groups.forEach((g) => {
      const c = this.cols[g.i];
      const y = g.i === 0 ? this.q.y + 190 : g.cy + g.r + 12;
      const w = c.label.getBoundingClientRect().width;
      c.labelFrom = [0, 0];
      c.labelTo = [(g.i === 0 ? this.q.x : g.cx) - w / 2 - (c.x - W / 2), y - labelTop];
      const name = el("p", "m-cluster-title", c.title);
      name.style.width = "400px";
      name.style.left = `${(g.i === 0 ? this.q.x : g.cx) - 200}px`;
      name.style.top = `${y + 34}px`;
      stage.append(name);
      g.name = name;
      g.nameBottom = y + 34 + name.getBoundingClientRect().height;
      if (g.i > 0) {
        g.tag = el("div", "m-missed-tag", "Missed");
        stage.append(g.tag);
        const tw = g.tag.getBoundingClientRect().width;
        g.tag.style.left = `${g.cx - tw / 2}px`;
        g.tag.style.top = `${g.cy - g.r - 20}px`; // on the ring's top
      }
    });
    this.closest = el("p", "m-label", "The 3 closest in wording");
    this.closest.style.width = "400px";
    this.closest.style.textAlign = "center";
    this.closest.style.left = `${this.q.x - 200}px`;
    this.closest.style.top = `${this.q.y + 224}px`;
    this.closest.style.color = "var(--text-brand)";
    stage.append(this.closest);

    // The answer, from one article only: centred under the fetched cluster, clear of the others.
    this.answer = kit.bubble(`An answer from one article: ${this.cols[0]?.title || ""}`, "answer");
    this.answer.style.maxWidth = "720px";
    stage.append(this.answer);
    const a = this.answer.getBoundingClientRect();
    this.answer.style.left = `${this.q.x - a.width / 2}px`;
    this.answer.style.top = `${Math.min(this.q.y + 284, 924 - a.height)}px`;
  },
  render(f) {
    const { s, appear, p, tween, lerp } = motion;
    const place = demo.place;
    const fade = (e, k) => {
      const o = parseFloat(e.style.opacity || "1") * k;
      e.style.opacity = String(o);
      e.style.visibility = o <= 0.001 ? "hidden" : "visible";
    };

    // The hand-off: the problem scene's last frame, then the wall, its names and connectors step
    // away while the three lit articles grow into the columns' heads.
    const w = this.wall;
    kit.wall.render.call(w, this.END);
    const away = 1 - p(f, s(0.2), s(0.8), "exit");
    const lit = new Set(w.lit.map(({ card }) => card.m));
    w.cards.forEach(({ m }) => { if (!lit.has(m)) fade(m, away); });
    w.lit.forEach(({ title }) => fade(title, away));
    fade(w.art, away);
    const grow = p(f, s(0.4), s(1.2), "move");
    this.cols.forEach((c, i) => {
      const m = c.l.card;
      const hr = { x: c.x - c.head.offsetWidth / 2, y: parseFloat(c.head.style.top), w: c.head.offsetWidth, h: c.head.offsetHeight };
      const from = [m.x + kit.wall.W / 2, m.y + kit.wall.H / 2], to = [hr.x + hr.w / 2, hr.y + hr.h / 2];
      const cx = lerp(from[0], to[0], grow), cy = lerp(from[1], to[1], grow);
      // The small card stretches toward the head's box and fades as the head takes its place.
      m.m.style.transformOrigin = "50% 50%";
      m.m.style.transform = `translate(${(cx - from[0]).toFixed(2)}px, ${(cy - from[1]).toFixed(2)}px) `
        + `scale(${lerp(1.12, hr.w / kit.wall.W, grow).toFixed(4)}, ${lerp(1.12, hr.h / kit.wall.H, grow).toFixed(4)})`;
      fade(m.m, 1 - p(f, s(0.9), s(0.5)));
      const k = lerp((kit.wall.W * 1.12) / hr.w, 1, grow);
      const head = appear(f, s(0.9), s(0.5), s(8.2));
      place(c.head, { opacity: head.opacity, x: cx - (k * hr.w) / 2 - hr.x, y: cy - (k * hr.h) / 2 - hr.y, scale: k });
      // Beat 1: "Article N" above each, then its passages, P1 to P3.
      const lab = appear(f, s(1.4) + i * s(0.2), s(0.5));
      const move = p(f, s(10.0), s(1.2), "move"); // once the dots have settled, so it crosses none
      place(c.label, { opacity: lab.opacity, x: lerp(c.labelFrom[0], c.labelTo[0], move), y: lerp(c.labelFrom[1], c.labelTo[1], move) + (move > 0 ? 0 : lab.y) });
      c.strips.forEach((st, k2) => place(st.e, appear(f, s(1.8) + i * s(0.3) + k2 * s(0.25), s(0.5), s(8.4))));
    });

    // Beat 2: the passages become dots (keeping their colour and P label) and gather by wording.
    this.dots.forEach(({ g, col, from, to }, j) => {
      const start = s(8.4) + j * s(0.1);
      const t = p(f, start, s(1.4), "move");
      g.setAttribute("transform", `translate(${lerp(from[0], to[0], t).toFixed(2)} ${lerp(from[1], to[1], t).toFixed(2)})`);
      g.style.opacity = String(p(f, start - s(0.2), s(0.3), "enter"));
      // Beat 3: the nearest three are fetched (all from Article 1).
      g.classList.toggle("fetched", col === 0 && f >= s(17.2));
    });
    place(this.qdot, appear(f, s(11.5), s(0.6)));
    this.ring.setAttribute("r", tween(f, s(16.2), s(1.2), 0, 170, "enter").toFixed(2));
    this.ring.style.opacity = String(p(f, s(16.2), s(0.3)) * 0.9);
    place(this.closest, appear(f, s(17.6), s(0.5)));
    this.groups.forEach((g) => {
      if (g.i === 0) {
        place(g.name, appear(f, s(11.2), s(0.5), s(16), s(0.3)));
        return;
      }
      place(g.name, appear(f, s(11.2) + g.i * s(0.2), s(0.5)));
      // The other two articles: missed, in red.
      const missedAt = s(21) + (g.i - 1) * s(0.6);
      g.ring.style.opacity = String(p(f, missedAt, s(0.5), "enter"));
      place(g.tag, appear(f, missedAt + s(0.2), s(0.5)));
    });
    place(this.answer, appear(f, s(24.5), s(0.7)));
  },
});
