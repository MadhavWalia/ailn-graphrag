// Scene 7, the recap and what it is for (LDR-0066; 15 s; no caption bar: the words are the picture).
// Beats: the recap's sentences as ticked lines 0-7 s; "What it is for" and the uses, numbered, 7-15 s.
demo.scene({
  frames: motion.s(15),
  setup(stage, data) {
    const { el } = demo;
    const film = data.film || {};
    const caps = film.captions || {};
    const TICK = '<svg viewBox="0 0 24 24" width="32" height="32" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>';
    const list = (items, mark) => items.map((text, i) => {
      const row = el("div", "m-recap-line");
      const badge = el("span", `m-recap-badge${mark === "tick" ? " found" : ""}`);
      if (mark === "tick") badge.innerHTML = TICK; else badge.textContent = String(i + 1);
      row.append(badge, el("span", "", text));
      row.style.left = "240px";
      stage.append(row);
      return row;
    });
    const sentences = (caps.recap || "").split(/(?<=\.)\s+/).filter(Boolean);
    this.recap = list(sentences, "tick");
    this.recap.forEach((r, i) => { r.style.top = `${336 + i * 112}px`; });
    this.head = el("p", "m-title", caps.uses || "");
    this.head.style.left = "240px";
    this.head.style.top = "256px";
    stage.append(this.head);
    // The uses stacked with a fixed gap, so one that wraps to two lines never crowds the next.
    this.useBox = el("div", "m-stack");
    this.useBox.style.left = "240px";
    this.useBox.style.top = "400px";
    this.useBox.style.width = "1440px";
    stage.append(this.useBox);
    this.uses = list(film.uses || [], "number");
    this.uses.forEach((r) => { r.style.left = ""; this.useBox.append(r); });
  },
  render(f) {
    const { s, appear } = motion;
    this.recap.forEach((r, i) => demo.place(r, appear(f, s(0.4) + i * s(0.9), s(0.6), s(6.4), s(0.5))));
    demo.place(this.head, appear(f, s(7.3), s(0.6)));
    this.uses.forEach((r, i) => demo.place(r, appear(f, s(8.1) + i * s(0.9), s(0.6))));
  },
});
