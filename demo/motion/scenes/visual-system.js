// The film's visual system on one sheet (LDR-0066), for review: the ten icons with their labels,
// then the shapes the scenes are built from, each arriving with the film's easings. Not in the film.
demo.scene({
  frames: motion.s(6),
  setup(stage) {
    const { el, svg } = demo;
    const put = (e, x, y) => { e.style.left = `${x}px`; e.style.top = `${y}px`; stage.append(e); return e; };
    this.items = [];
    const add = (e, x, y, start) => { put(e, x, y); this.items.push({ e, start }); return e; };

    add(el("p", "m-label", "Icons · 48 px grid, 3 px outline, round caps, one meaning each, always labelled"), 120, 56, 0);
    const names = [
      ["article", "Article"], ["passage", "Passage"], ["model", "AI model"], ["thing", "Thing"], ["link", "Link"],
      ["index", "Index"], ["question", "Question"], ["answer", "Answer"], ["source", "Source"], ["search", "Search"],
    ];
    names.forEach(([n, label], i) => {
      add(kit.labelled(n, label, { layout: "column", tone: i === 2 ? "alt" : "brand" }), 120 + i * 168, 112, motion.stagger(motion.s(0.3), i, motion.s(0.08)));
    });
    // The same icons at 24 px, Subtle: the stroke halves with the size.
    names.forEach(([n], i) => {
      const small = kit.icon(n, 24, "m-tone-subtle");
      add(small, 120 + i * 168 + 36, 248, motion.stagger(motion.s(0.9), i, motion.s(0.05)));
    });

    add(el("p", "m-label", "Shapes · cards, passages, chips"), 120, 320, motion.s(1.5));
    add(kit.card("Disputing a charge"), 120, 376, motion.s(1.6));
    add(kit.strip("If a Card Member disputes a charge, the Customer Help Center opens a Chargeback with the Merchant.", { label: "Passage 1", width: 720 }), 528, 376, motion.s(1.8));
    const chips = el("div", "m-row");
    chips.append(kit.chip("Chargeback"), kit.chip("Merchant", "brand"), kit.chip("Dispute Team", "found"));
    add(chips, 528, 528, motion.s(2.0));
    const q = add(kit.bubble("How long does a Merchant have to answer a dispute?", "question"), 1296, 376, motion.s(2.3));
    const a = add(kit.bubble("20 days, with proof of the purchase; the Dispute Team decides.", "answer"), 1296, 560, motion.s(2.5));
    q.style.maxWidth = a.style.maxWidth = "504px";

    add(el("p", "m-label", "The map · things, links, found · and the three indexes"), 120, 696, motion.s(2.8));
    const map = svg("svg", { width: 760, height: 320, viewBox: "0 0 760 320" });
    const at = { a: [80, 200], b: [260, 90], c: [440, 210], d: [580, 100], e: [280, 290] };
    this.edges = [["a", "b", "brand"], ["b", "c", "brand"], ["c", "d", "found"], ["b", "e", "subtle"]].map(([p, q, tone]) => {
      const line = svg("path", { d: `M${at[p][0]} ${at[p][1]} L${at[q][0]} ${at[q][1]}`, class: `m-edge m-tone-${tone}` });
      map.append(line);
      return line;
    });
    this.nodes = [["a", "Card Member", "brand"], ["b", "Chargeback", "brand"], ["c", "Merchant", "brand"], ["d", "Dispute Team", "found"], ["e", "Annual Fees", "subtle"]].map(([k, name, tone]) => {
      const g = kit.node(name, { tone });
      g.setAttribute("transform", `translate(${at[k][0]} ${at[k][1]})`);
      map.append(g);
      return g;
    });
    put(map, 120, 712);
    this.mapStart = motion.s(3.0);
    ["Things", "Links", "Passages"].forEach((t, i) => add(kit.drawer(t), 960 + i * 0, 704 + i * 0, motion.s(3.6) + i * motion.s(0.2)));
    // Lay the three drawers out side by side under the bubbles.
    const drawers = [...stage.querySelectorAll(".m-drawer")];
    drawers.forEach((d, i) => { d.style.left = `${968 + i * 304}px`; d.style.top = "768px"; d.style.width = "280px"; });
    this.slots = [...stage.querySelectorAll(".m-slot")];
  },
  render(f) {
    const { s, appear, p, draw } = motion;
    for (const { e, start } of this.items) demo.place(e, appear(f, start));
    this.edges.forEach((line, i) => {
      const len = line.getTotalLength();
      const d = draw(len, p(f, this.mapStart + i * s(0.15), s(0.6)));
      line.setAttribute("stroke-dasharray", d.dasharray);
      line.setAttribute("stroke-dashoffset", d.dashoffset);
    });
    this.nodes.forEach((g, i) => { g.style.opacity = String(p(f, this.mapStart + s(0.2) + i * s(0.1), s(0.4), "enter")); });
    this.slots.forEach((slot, i) => slot.classList.toggle("on", f >= s(4.2) + i * s(0.05) && i % 6 < 4));
  },
});
