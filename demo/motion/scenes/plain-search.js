// Scene 2, plain AI search (LDR-0066; 30 s; staged, the user's choice W5). The three articles are
// cut into passages; the passages are laid out by wording; the question fetches the three closest,
// all from one article, and misses the other two articles' pieces.
// Beats: passages 0-8 s; arranged by wording 8-16 s; fetched and missed 16-30 s.
demo.scene({
  frames: motion.s(30),
  setup(stage, data) {
    const { el, svg } = demo;
    const sources = (data.asked?.sources || []).slice(0, 3);
    const order = [...sources].sort((a, b) => (b.article ? 1 : 0) - (a.article ? 1 : 0)); // A first
    const CX = [400, 960, 1520], W = 400;
    this.cols = order.map((s, i) => {
      const head = kit.card(s.title, { lines: 0, width: W });
      head.style.left = `${CX[i] - W / 2}px`;
      head.style.top = "96px";
      stage.append(head);
      const strips = [0, 1, 2].map((k) => {
        const st = kit.lines(W);
        st.style.left = `${CX[i] - W / 2}px`;
        st.style.top = `${224 + k * 112}px`;
        stage.append(st);
        return { e: st, x: CX[i], y: 224 + k * 112 + 44 };
      });
      return { s, head, strips };
    });

    // "Arranged by wording": the question's place, and every passage's place around it (staged).
    this.q = { x: 960, y: 470 };
    const spots = [
      [[-110, -60], [95, -80], [115, 75]], // the answer's own article: close to the question
      [[-640, -90], [-540, 70], [-660, 110]], // the second article: a cluster far to the left
      [[520, 0], [620, -60], [580, 140]], // the third: a cluster far to the right
    ];
    this.art = svg("svg", { width: 1920, height: 1080, viewBox: "0 0 1920 1080" });
    this.art.style.left = "0px";
    this.art.style.top = "0px";
    stage.append(this.art);
    this.ring = svg("circle", { cx: this.q.x, cy: this.q.y, r: 0, fill: "var(--bright-blue-100)", stroke: "var(--border-brand)", "stroke-width": 2 });
    this.art.append(this.ring);
    this.dots = [];
    this.cols.forEach((col, i) => col.strips.forEach((st, k) => {
      const dot = svg("circle", { r: 14, fill: "var(--gray-500)" });
      this.art.append(dot);
      this.dots.push({ dot, col: i, from: [st.x, st.y], to: [this.q.x + spots[i][k][0], this.q.y + spots[i][k][1]] });
    }));
    this.qdot = kit.labelled("question", "The question", { size: 48, tone: "brand", layout: "column" });
    this.qdot.style.left = `${this.q.x - 110}px`;
    this.qdot.style.width = "220px";
    this.qdot.style.top = `${this.q.y - 24}px`;
    stage.append(this.qdot);
    this.closest = el("p", "m-label", "The 3 closest in wording");
    this.closest.style.left = `${this.q.x - 150}px`;
    this.closest.style.top = `${this.q.y + 190}px`;
    this.closest.style.color = "var(--text-brand)";
    stage.append(this.closest);

    // Each cluster's article title; the far two become "Missed: …" once the closest are fetched.
    this.groups = [0, 1, 2].map((i) => {
      const xs = this.dots.filter((d) => d.col === i).map((d) => d.to);
      const cx = xs.reduce((a, p) => a + p[0], 0) / 3, cy = xs.reduce((a, p) => a + p[1], 0) / 3;
      const r = i === 0 ? 170 : Math.max(...xs.map((p) => Math.hypot(p[0] - cx, p[1] - cy))) + 40;
      const ring = svg("circle", { cx, cy, r, fill: "none", stroke: "var(--gray-500)", "stroke-width": 2, "stroke-dasharray": "8 10" });
      if (i > 0) this.art.append(ring);
      const label = el("p", "m-label", kit.title(this.cols[i]?.s.title || ""));
      label.style.width = "360px";
      label.style.left = `${(i === 0 ? this.q.x : cx) - 180}px`;
      label.style.top = `${(i === 0 ? this.q.y + 190 : cy + r + 12)}px`;
      label.style.textAlign = "center";
      stage.append(label);
      return { i, ring, label, title: kit.title(this.cols[i]?.s.title || "") };
    });

    this.answer = kit.bubble(`An answer from one article: ${kit.title(this.cols[0]?.s.title || "")}`, "answer");
    this.answer.style.left = "120px";
    this.answer.style.top = "64px";
    this.answer.style.maxWidth = "760px";
    stage.append(this.answer);
  },
  render(f) {
    const { s, appear, p, tween, lerp } = motion;
    // Beat 1: each article, then its passages.
    this.cols.forEach((col, i) => {
      demo.place(col.head, appear(f, s(0.3) + i * s(0.3), s(0.6), s(8.2)));
      col.strips.forEach((st, k) => demo.place(st.e, appear(f, s(1.6) + i * s(0.3) + k * s(0.25), s(0.5), s(8.4))));
    });
    // Beat 2: the passages become dots and gather by wording; the question takes its place.
    this.dots.forEach(({ dot, from, to }, j) => {
      const start = s(8.4) + j * s(0.1);
      const t = p(f, start, s(1.4), "move");
      const x = lerp(from[0], to[0], t), y = lerp(from[1], to[1], t);
      dot.setAttribute("cx", x.toFixed(2));
      dot.setAttribute("cy", y.toFixed(2));
      dot.style.opacity = String(p(f, start - s(0.2), s(0.3), "enter"));
    });
    demo.place(this.qdot, appear(f, s(11.5), s(0.6)));
    // Beat 3: the nearest three are fetched (all from one article); the other articles are missed.
    this.ring.setAttribute("r", tween(f, s(16.2), s(1.2), 0, 170, "enter").toFixed(2));
    this.ring.style.opacity = String(p(f, s(16.2), s(0.3)) * 0.9);
    this.dots.forEach(({ dot, col }) => dot.setAttribute("fill", col === 0 && f >= s(17.2) ? "var(--graphic-brand)" : "var(--gray-500)"));
    demo.place(this.closest, appear(f, s(17.6), s(0.5)));
    this.groups.forEach(({ i, ring, label, title }) => {
      if (i === 0) {
        demo.place(label, appear(f, s(10.6), s(0.5), s(16), s(0.3)));
        return;
      }
      const missedAt = s(21) + (i - 1) * s(0.6);
      ring.style.opacity = String(p(f, missedAt, s(0.5), "enter"));
      label.textContent = f >= missedAt ? `Missed: ${title}` : title;
      demo.place(label, appear(f, s(10.6) + i * s(0.2), s(0.5)));
    });
    demo.place(this.answer, appear(f, s(24.5), s(0.7)));
  },
});
