// Scene 1, the problem (LDR-0066; 20 s). A wall of help articles (the real count), a question,
// and its answer spread across three of them, far apart (the real sources' titles).
// Beats (caption per beat, from the storyboard): wall 0-6 s; question 6-12 s; pieces 12-20 s.
demo.scene({
  frames: motion.s(20),
  setup(stage, data) {
    const { el, svg } = demo;
    const COLS = 10, ROWS = 5, W = 136, H = 88, GAP = 24;
    const x0 = (1920 - (COLS * W + (COLS - 1) * GAP)) / 2, y0 = 264;
    this.cards = [];
    for (let r = 0; r < ROWS; r++) {
      for (let c = 0; c < COLS; c++) {
        const m = kit.mini(W, H);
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
    const spots = [11, 26, 47];
    this.lit = sources.map((s, i) => {
      const card = this.cards[spots[i]];
      const title = el("p", "m-caption-title", kit.title(s.title));
      title.style.width = "200px";
      title.style.left = `${card.x + W / 2 - 100}px`;
      title.style.top = `${card.y + H + 8}px`;
      stage.append(title);
      return { card, title };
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

    this.question = kit.bubble(data.question || "", "question");
    this.question.style.left = "480px";
    this.question.style.top = "56px";
    this.question.style.width = "960px";
    this.question.style.maxWidth = "960px";
    stage.append(this.question);

    // Dotted lines from the question down to each piece of the answer.
    this.art = svg("svg", { width: 1920, height: 1080, viewBox: "0 0 1920 1080" });
    this.art.style.left = "0px";
    this.art.style.top = "0px";
    stage.append(this.art);
    this.lines = this.lit.map(({ card }, i) => {
      const path = svg("path", { class: "m-dash", d: "" });
      this.art.append(path);
      return { path, from: [720 + i * 240, 200], to: [card.x + W / 2, card.y - 8] };
    });
  },
  render(f) {
    const { s, appear, p, tween } = motion;
    // Beat 1: the wall fills in; the number counts up to the real total.
    this.cards.forEach(({ m, delay }) => demo.place(m, appear(f, s(0.3) + Math.round(delay * s(0.12)), s(0.5))));
    const counted = Math.round(this.total * p(f, s(0.6), s(2.4), "enter"));
    this.number.textContent = counted.toLocaleString("en-US");
    demo.place(this.head, appear(f, s(0.4), s(0.6), s(5.6)));

    // Beat 2: the question arrives; the wall steps back.
    demo.place(this.question, appear(f, s(6.2), s(0.7)));
    const dim = tween(f, s(6.4), s(0.8), 1, 0.35);
    this.cards.forEach(({ m }) => { m.style.opacity = String(Math.min(parseFloat(m.style.opacity), dim)); });

    // Beat 3: three articles light up, far apart; lines show the answer is in pieces.
    this.lit.forEach(({ card, title }, i) => {
      const start = s(12.2) + i * s(0.5);
      const on = p(f, start, s(0.6), "enter");
      card.m.classList.toggle("m-lit", f >= start);
      card.m.style.opacity = String(Math.max(parseFloat(card.m.style.opacity), on));
      card.m.style.transform = `scale(${1 + 0.12 * on})`;
      card.m.style.transformOrigin = "50% 50%";
      demo.place(title, appear(f, start + s(0.3), s(0.5)));
      const line = this.lines[i];
      const t = p(f, start + s(0.2), s(0.9), "move");
      const [x1, y1] = line.from, [x2, y2] = line.to;
      line.path.setAttribute("d", t > 0 ? `M${x1} ${y1} L${x1 + (x2 - x1) * t} ${y1 + (y2 - y1) * t}` : "");
    });
  },
});
