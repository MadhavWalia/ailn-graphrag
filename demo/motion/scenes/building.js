// Scene 4, building the store from one article (LDR-0066; 50 s; real: article A's title, passages,
// things and links, the thing other articles already have). The console's status tracker runs
// across the top as the article moves through it.
// Beats: the article 0-8 s; passages 8-16 s; the model reads one 16-28 s; into the shared map
// 28-38 s; three indexes 38-50 s.
demo.scene({
  frames: motion.s(50),
  setup(stage, data) {
    const { el, svg } = demo;
    const chunks = (data.chunks || []).slice(0, 4);
    const things = (data.entities || []).slice(0, 8).map((e) => e.name);
    const links = (data.relations || []).filter((r) => things.includes(r.a) && things.includes(r.b)).slice(0, 8);
    const shared = data.shared && things.includes(data.shared.name) ? data.shared : null;

    this.tracker = kit.tracker(["Pending", "Parsing", "Analyzing", "Processing", "Processed"]);
    this.tracker.style.left = "400px";
    this.tracker.style.top = "40px";
    stage.append(this.tracker);

    // Beat 1: the article, whole, with the start of its real text.
    this.article = el("div", "m-card");
    this.article.style.left = "560px";
    this.article.style.top = "176px";
    this.article.style.width = "800px";
    const head = el("div", "m-card-head");
    head.append(kit.icon("article", 32), el("span", "m-card-title", kit.title(data.title || "")));
    const text = el("p", "m-body", kit.plain(chunks.join("\n")).slice(0, 420));
    text.style.display = "-webkit-box";
    text.style.webkitLineClamp = "8";
    text.style.webkitBoxOrient = "vertical";
    text.style.overflow = "hidden";
    text.style.fontSize = "28px";
    text.style.lineHeight = "40px";
    this.text = text;
    this.article.append(head, text);
    stage.append(this.article);

    // Beat 2: its passages, down the left.
    this.strips = chunks.map((c, k) => {
      const s = kit.strip(c, { width: 560, label: `Passage ${k + 1}` });
      s.style.left = "120px";
      s.style.top = `${256 + k * 136}px`;
      stage.append(s);
      return s;
    });

    // Beat 3: the AI model in the middle; one passage goes in; things and links come out.
    this.model = kit.labelled("model", "AI model", { size: 96, tone: "alt", layout: "column" });
    this.model.style.left = "800px";
    this.model.style.top = "392px";
    this.model.style.width = "200px";
    stage.append(this.model);
    this.reading = kit.strip(chunks[0] || "", { width: 560, label: "Passage 1" });
    this.reading.style.left = "120px";
    this.reading.style.top = "256px";
    stage.append(this.reading);

    this.art = svg("svg", { width: 1920, height: 1080, viewBox: "0 0 1920 1080" });
    this.art.style.left = "0px";
    this.art.style.top = "0px";
    stage.append(this.art);
    // Things land on a ring in the map's middle (ordered so few links cross), names outwards.
    const order = kit.ringOrder(things, links.map((r) => [r.a, r.b]));
    const angle = new Map(order.map((n, i) => [n, -Math.PI / 2 + (i * 2 * Math.PI) / Math.max(1, order.length)]));
    this.at = new Map(order.map((n) => [n, [1400 + 300 * Math.cos(angle.get(n)), 470 + 220 * Math.sin(angle.get(n))]]));
    this.backdrop = svg("g", {});
    this.art.append(this.backdrop);
    if (shared) {
      const [x, y] = this.at.get(shared.name);
      this.known = svg("g", {});
      this.known.append(svg("circle", { cx: x, cy: y, r: 16, fill: "var(--gray-500)" }));
      const side = kit.outward(angle.get(shared.name));
      // exactly where kit.node puts a 14 px dot's name, so the two cross-fade without a ghost
      const off = { right: [24, 8, "start"], left: [-24, 8, "end"], above: [0, -28, "middle"], below: [0, 44, "middle"] }[side];
      const t = svg("text", { x: x + off[0], y: y + off[1], "text-anchor": off[2], class: "m-known" });
      t.textContent = shared.name;
      this.known.append(t);
      this.art.append(this.known);
    }
    // Each link joins its two things wherever they are: chip to chip while the model reads, then
    // dot to dot on the map (drawn under the chips, so it never crosses their words).
    // To show how connected the map is, links are added between neighbours on the ring (the
    // user's call: illustrative, to push the point) until there are as many as things.
    // Chosen by a fixed rule (a hash of the two names), never by chance.
    const hash = (s) => [...s].reduce((h, ch) => (h * 31 + ch.charCodeAt(0)) >>> 0, 7);
    const has = (a, b) => links.some((r) => (r.a === a && r.b === b) || (r.a === b && r.b === a));
    const want = Math.max(links.length, order.length);
    const n = order.length;
    const add = (a, b) => { if (a !== b && !has(a, b) && links.length < want) links.push({ a, b, label: "" }); };
    // Neighbours first (a quarter skipped, for an uneven look), then a few short chords (one
    // apart on the ring, which cross only each other, and only some), then any neighbours left.
    for (let i = 0; i < n; i++) if (hash(order[i] + order[(i + 1) % n]) % 4 !== 0) add(order[i], order[(i + 1) % n]);
    for (let i = 0; i < n; i += 3) if (hash(order[i] + order[(i + 2) % n]) % 2 === 0) add(order[i], order[(i + 2) % n]);
    for (let i = 0; i < n; i++) add(order[i], order[(i + 1) % n]);
    this.edges = links.map((r) => {
      const path = svg("path", { d: "", class: "m-edge" });
      this.art.append(path);
      return { path, a: things.indexOf(r.a), b: things.indexOf(r.b) };
    });
    // The things, first as chips beside the model, then as dots on the map.
    this.things = things.map((n, i) => {
      const chip = kit.chip(n, "brand");
      stage.append(chip);
      const g = kit.node(n, { r: 14, label: kit.outward(angle.get(n)) });
      this.art.append(g);
      return { n, chip, g, out: [0, 0], to: this.at.get(n) };
    });
    // The chips flow beside the model, wrapping, so long names never overlap.
    const spots = kit.flow(this.things.map((t) => t.chip), 1104, 232, 1840, 16, 24);
    this.things.forEach((t, i) => {
      t.out = spots[i];
      const r = t.chip.getBoundingClientRect();
      t.size = [r.width, r.height];
    });
    // The shared map behind (beat 4): quiet grey dots, kept clear of every thing's name.
    const boxes = this.things.map(({ g, to }) => {
      g.setAttribute("transform", `translate(${to[0]} ${to[1]})`);
      return g.getBoundingClientRect();
    });
    if (this.known) boxes.push(this.known.getBoundingClientRect());
    this.boxes = boxes;
    if (shared) {
      this.merge = el("p", "m-label", `${shared.name} was already known: ${shared.documents} other articles mention it. It is joined, not copied.`);
      this.merge.style.left = "1080px";
      this.merge.style.top = "760px";
      this.merge.style.width = "720px";
      this.merge.style.color = "var(--status-success-text)";
      stage.append(this.merge);
      this.boxes.push(this.merge.getBoundingClientRect());
    }
    this.background = kit.clearOf(kit.scatter(60, 1400, 470, 440, 320, 0.2), this.boxes).map(([x, y]) => {
      const c = svg("circle", { cx: x.toFixed(1), cy: y.toFixed(1), r: 8, fill: "var(--gray-400)" });
      this.backdrop.append(c);
      return c;
    });

    // Beat 5: the three indexes fill.
    this.drawers = ["Things", "Links", "Passages"].map((name, i) => {
      const d = kit.drawer(name, { slots: 6 });
      d.style.left = `${960 + i * 296}px`;
      d.style.top = "768px";
      d.style.width = "280px";
      stage.append(d);
      return { d, slots: [...d.querySelectorAll(".m-slot")] };
    });
    this.counts = [things.length, links.length, chunks.length];
  },
  render(f) {
    const { s, appear, p, tween, lerp } = motion;
    // The tracker: the article's status, step by step with the beats.
    demo.place(this.tracker, appear(f, s(0.2), s(0.6)));
    this.tracker.set(f < s(8) ? 0 : f < s(16) ? 1 : f < s(28) ? 2 : f < s(38) ? 3 : f < s(48) ? 4 : 5);

    // Beat 1 → 2: the whole article shrinks to a header over its passages.
    demo.place(this.article, appear(f, s(0.5), s(0.7)));
    const k = p(f, s(8.2), s(1.2), "move");
    this.article.style.left = `${lerp(560, 120, k)}px`;
    this.article.style.top = `${lerp(176, 136, k)}px`;
    this.article.style.width = `${lerp(800, 560, k)}px`;
    this.text.style.opacity = String(1 - p(f, s(8.2), s(0.5)));
    this.text.style.height = `${lerp(320, 0, k)}px`;
    this.strips.forEach((st, i) => demo.place(st, appear(f, s(9.2) + i * s(0.4), s(0.6))));

    // Beat 3: passage 1 slides into the model; the model pulses; things and links come out.
    demo.place(this.model, appear(f, s(16.2), s(0.6), s(28.2), s(0.5))); // gone before things land on the map
    const into = p(f, s(17.2), s(1.4), "move");
    const inScale = lerp(1, 0.2, into);
    demo.place(this.reading, {
      opacity: f < s(17.2) ? 0 : 1 - p(f, s(18.2), s(0.4)),
      x: lerp(0, 760 - 120, into), y: lerp(0, 440 - 256, into), scale: inScale,
    });
    const pulse = p(f, s(18.4), s(0.5), "enter") * (1 - p(f, s(19.4), s(0.6)));
    this.model.style.transform = `scale(${1 + 0.12 * pulse})`;
    this.model.style.transformOrigin = "50% 40%";
    const toMap = (i) => s(28.4) + i * s(0.25);
    const born = (i) => s(19.6) + i * s(0.45);
    const where = [];
    this.things.forEach(({ chip, g, out, to, size }, i) => {
      const born_ = born(i);
      const t = p(f, born_, s(0.6), "move");
      const leave = p(f, toMap(i), s(0.7), "move");
      const cx = lerp(880, out[0], t), cy = lerp(460, out[1], t);
      chip.style.left = `${cx}px`;
      chip.style.top = `${cy}px`;
      chip.style.opacity = String(p(f, born_, s(0.3), "enter") * (1 - p(f, toMap(i), s(0.4))));
      chip.style.transform = `scale(${lerp(0.4, 1, t)})`;
      // Beat 4: each becomes a dot and flies to its place on the shared map.
      const sx = out[0] + 60, sy = out[1] + 24;
      const nx = lerp(sx, to[0], leave), ny = lerp(sy, to[1], leave);
      g.setAttribute("transform", `translate(${nx.toFixed(2)} ${ny.toFixed(2)})`);
      g.style.opacity = String(p(f, toMap(i), s(0.3)));
      g.querySelector("text").style.opacity = String(p(f, toMap(i) + s(0.6), s(0.3))); // named once landed
      where[i] = f < toMap(i) ? [cx + size[0] / 2, cy + size[1] / 2] : [nx, ny];
    });
    this.edges.forEach(({ path, a, b }) => {
      const [x1, y1] = where[a], [x2, y2] = where[b];
      path.setAttribute("d", `M${x1.toFixed(2)} ${y1.toFixed(2)} L${x2.toFixed(2)} ${y2.toFixed(2)}`);
      kit.drawPath(path, p(f, Math.max(born(a), born(b)) + s(0.7), s(0.5))); // once both things are out
    });
    this.background.forEach((c, i) => { c.style.opacity = String(p(f, s(28) + (i % 12) * s(0.05), s(0.5), "enter") * 0.9); });
    if (this.known) {
      // The known thing's own name steps aside as the new one lands on it: never two labels at once.
      const landing = toMap(this.things.findIndex((x) => x.n === this.known.querySelector("text").textContent)) + s(0.6);
      this.known.style.opacity = String(p(f, s(28.4), s(0.5)) * (1 - p(f, s(33.4), s(0.4))));
      this.known.querySelector("text").style.opacity = String(1 - p(f, landing - s(0.3), s(0.3)));
      const ringOn = p(f, s(32.6), s(0.6), "enter");
      const known = this.things.find((t) => t.n === this.known.querySelector("text").textContent);
      if (known) {
        const c = known.g.querySelector("circle");
        c.setAttribute("r", (14 + 8 * ringOn * (1 - p(f, s(34.6), s(0.6)))).toFixed(2));
        c.style.fill = ringOn > 0.5 ? "var(--status-success)" : "";
      }
      demo.place(this.merge, appear(f, s(33.2), s(0.6), s(37.6), s(0.4)));
    }

    // Beat 5: the indexes, each filling one slot per entry (up to six shown).
    this.drawers.forEach(({ d, slots }, i) => {
      demo.place(d, appear(f, s(38.4) + i * s(0.3), s(0.6)));
      const n = Math.min(slots.length, Math.max(1, this.counts[i]));
      slots.forEach((slot, j) => slot.classList.toggle("on", j < n && f >= s(40) + i * s(1.2) + j * s(0.25)));
    });
    // The passages step back once the map holds what they said.
    const back = tween(f, s(38), s(1), 1, 0.45);
    this.strips.forEach((st) => { st.style.opacity = String(Math.min(parseFloat(st.style.opacity || "1"), back)); });
  },
});
