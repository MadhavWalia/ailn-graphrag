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

    this.question = kit.bubble(data.question || "", "question", data.film?.highlights);
    kit.sweep(this.question, 1, 0, 1, 0); // its key phrases highlighted, as when it was asked
    this.question.style.left = "480px";
    this.question.style.top = "40px";
    this.question.style.width = "960px";
    this.question.style.maxWidth = "960px";
    stage.append(this.question);
    // Everything below starts under the question as it really wraps (a long question is 3 lines).
    const top = Math.max(232, this.question.getBoundingClientRect().bottom + 48);

    // Beat 2: the model, and the keywords in two rows.
    this.model = kit.labelled("model", "AI model", { size: 64, tone: "alt", layout: "column" });
    this.model.style.left = "120px";
    this.model.style.top = `${top - 16}px`;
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
      // Only the chips that fit before the passages column (x 1176) stay.
      for (const c of [...chips]) if (c.getBoundingClientRect().right > 1176) { c.remove(); chips.splice(chips.indexOf(c), 1); }
      return { tag, chips };
    };
    // Broad on top, specific nearer the map, so the lines from specific keywords cross nothing.
    this.broad = row("Broad themes", kw.broad || [], top, "neutral");
    this.specific = row("Specific things", kw.specific || [], top + 100, "brand");

    // Beat 3: the map (the evidence's things on a ring, names outwards) over a quiet background.
    this.art = svg("svg", { width: 1920, height: 1080, viewBox: "0 0 1920 1080" });
    this.art.style.left = "0px";
    this.art.style.top = "0px";
    stage.prepend(this.art); // under the chips and cards: keyword lines pass behind the words
    const CX = 600, CY = top + 420, RX = 240, RY = 150;
    const order = kit.ringOrder(names, used);
    const angle = new Map(order.map((n, i) => [n, -Math.PI / 2 + (i * 2 * Math.PI) / Math.max(1, order.length)]));
    this.at = new Map(order.map((n) => [n, [CX + RX * Math.cos(angle.get(n)), CY + RY * Math.sin(angle.get(n))]]));
    this.backdrop = svg("g", {});
    this.art.append(this.backdrop);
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
    // Quiet background dots, kept clear of every name.
    this.background = kit.clearOf(kit.scatter(40, CX, CY, RX + 100, RY + 80, 0.15), this.nodes.map(({ g }) => g.getBoundingClientRect()))
      .map(([x, y]) => {
        const c = svg("circle", { cx: x.toFixed(1), cy: y.toFixed(1), r: 7, fill: "var(--gray-400)" });
        this.backdrop.append(c);
        return c;
      });
    // As LightRAG searches: specific keywords find things, broad themes find links (both by
    // meaning). A specific keyword points to the thing it shares the most words with, else to the
    // next of the evidence's things in the order retrieval ranked them; each broad theme points to
    // one of the links the evidence used, in order.
    const stems = (s) => s.toLowerCase().split(/[^a-z0-9]+/).filter((w) => w.length > 2).map((w) => w.slice(0, 5));
    const cx = (chip) => { const r = chip.getBoundingClientRect(); return r.left + r.width / 2; };
    const byX = (xs, at) => [...xs].sort((u, v) => at(u) - at(v));
    // Specific: a shared word first; the rest go to the evidence's top-ranked things not yet
    // taken, paired left to right so no two lines cross.
    const taken = new Set();
    const pairs = new Map();
    for (const chip of this.specific.chips) {
      const k = stems(chip.textContent);
      const best = names.map((n) => [n, stems(n).filter((w) => k.includes(w)).length]).filter(([n, c]) => c > 0 && !taken.has(n)).sort((x, y) => y[1] - x[1])[0];
      if (best) { pairs.set(chip, best[0]); taken.add(best[0]); }
    }
    const loose = this.specific.chips.filter((c) => !pairs.has(c));
    const spare = names.filter((n) => !taken.has(n)).slice(0, loose.length);
    const sortedSpare = byX(spare, (n) => this.at.get(n)[0]);
    byX(loose, cx).forEach((chip, k) => { if (sortedSpare[k]) pairs.set(chip, sortedSpare[k]); });
    // No lines between them: a keyword and what it finds light up together, one pair at a time
    // (a pulse round both), so nothing crosses the rows or the map.
    this.found = this.specific.chips.filter((c) => pairs.has(c)).map((chip) => {
      const hit = pairs.get(chip);
      const [x, y] = this.at.get(hit);
      const halo = svg("circle", { cx: x, cy: y, r: 13, class: "m-halo" });
      const node = this.nodes.find((nd) => nd.n === hit);
      this.art.insertBefore(halo, node?.g || null);
      return { chip, hit, halo };
    });
    // Broad: the first links the evidence used, paired with the themes left to right.
    const mid = (i) => { const [a, b] = used[i]; const p = this.at.get(a), q = this.at.get(b); return [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2]; };
    const links = byX(used.map((_, i) => i).slice(0, this.broad.chips.length), (i) => mid(i)[0]);
    this.themes = byX(this.broad.chips, cx).map((chip, k) => {
      const link = links.length ? links[k % links.length] : -1;
      if (link < 0) return null;
      return { chip, link };
    }).filter(Boolean);

    // Beat 4: the passages those things came from, ranked; a line marks what fits.
    this.passages = Array.from({ length: 6 }, (_, i) => {
      const src = sources[i % Math.max(1, sources.length)];
      const s = kit.lines(520, 1);
      const label = el("span", "m-strip-label m-one-line", src ? kit.title(src.title) : "");
      s.prepend(label);
      s.style.left = "1224px";
      stage.append(s);
      return s;
    });
    // Stacked below the question with a fixed gap; the budget line between the 4th and 5th.
    let y = top;
    const tops = this.passages.map((s) => { const at = y; s.style.top = `${at}px`; y += s.getBoundingClientRect().height + 12; return at; });
    const cut = tops[4] !== undefined ? tops[4] - 6 : y;
    this.budget = el("div", "m-budget");
    this.budget.style.left = "1200px";
    this.budget.style.top = `${cut}px`;
    this.budget.style.width = "552px";
    this.fits = el("span", "m-row-label", "What fits");
    this.fits.style.cssText += `left:1760px;top:${cut - 12}px;color:var(--text-brand)`;
    stage.append(this.budget, this.fits);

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
    this.citedChips = ordered.slice(0, 4).map((s) => { const c = kit.chip(kit.title(s.title), "found"); c.classList.add("m-chip-cap"); return c; });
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
    // A pulse: a ring that grows and fades round a chip, by frame (none outside it).
    const PULSE = s(0.9);
    const pulse = (chip, at) => {
      const t = f < at ? -1 : (f - at) / PULSE;
      chip.style.boxShadow = t >= 0 && t <= 1 ? `0 0 0 ${(3 + 12 * t).toFixed(2)}px rgb(0 111 207 / ${(0.4 * (1 - t)).toFixed(3)})` : "";
    };
    // Each specific keyword and the thing it finds light up together, one pair at a time.
    this.found.forEach((x, i) => {
      const at = s(19.6) + i * s(1.0);
      pulse(x.chip, at);
      const t = f < at ? -1 : (f - at) / PULSE;
      x.halo.setAttribute("r", t >= 0 && t <= 1 ? (13 + 26 * t).toFixed(2) : "13");
      x.halo.style.opacity = String(t >= 0 && t <= 1 ? 0.45 * (1 - t) : 0);
      const node = this.nodes.find((nd) => nd.n === x.hit);
      if (node && f >= at) node.g.setAttribute("class", "m-node m-tone-brand m-found");
    });
    // Then each broad theme lights up as its link draws on the map; links no theme found draw after.
    const linkAt = this.links.map((_, i) => s(24.2) + (this.themes.length + i) * s(0.6));
    const themes0 = Math.max(s(23.4), s(19.6) + this.found.length * s(1.0)); // after the last pair
    this.themes.forEach((x, k) => {
      const at = themes0 + k * s(1.0);
      pulse(x.chip, at);
      x.chip.className = `m-chip m-tone-${f >= at ? "brand" : "neutral"}`;
      if (x.link >= 0 && k < this.links.length) linkAt[x.link] = Math.min(linkAt[x.link], at);
    });
    this.links.forEach((path, i) => {
      const at = linkAt[i];
      kit.drawPath(path, p(f, at, s(0.7)));
      path.style.opacity = String(1 - p(f, fadeAt, s(0.6)));
      // A lit link lights its two things too.
      if (f >= at + s(0.7)) for (const n of this.linkEnds[i]) {
        const g = this.nodes.find((nd) => nd.n === n)?.g;
        if (g && !g.classList.contains("m-found")) g.setAttribute("class", "m-node m-tone-brand");
      }
    });
    // Beat 4: passages arrive in rank order; the ones below the line don't fit and step back.
    this.passages.forEach((st, i) => {
      const o = appear(f, s(30.4) + i * s(0.35), s(0.5), fadeAt, s(0.6));
      if (i >= 4) o.opacity *= 1 - 0.65 * p(f, s(35), s(0.6));
      demo.place(st, o);
    });
    demo.place(this.budget, appear(f, s(34.2), s(0.6), fadeAt, s(0.6)));
    demo.place(this.fits, appear(f, s(34.4), s(0.6), fadeAt, s(0.6)));
    // Beat 5: the answer, then its sources, the start article first.
    demo.place(this.answer, appear(f, s(41), s(0.8)));
    demo.place(this.cited, appear(f, s(42.4), s(0.6)));
    this.citedChips.forEach((c, i) => { c.style.opacity = String(p(f, s(42.8) + i * s(0.4), s(0.4), "enter")); });
  },
});
