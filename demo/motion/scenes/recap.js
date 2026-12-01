// Scene 7, the recap (LDR-0066; 7 s; no caption bar: the words are the picture).
// Beat: the recap's sentences as ticked lines, held to the film's end.
demo.scene({
  frames: motion.s(7),
  setup(stage, data) {
    const { el } = demo;
    const caps = (data.film || {}).captions || {};
    const TICK = '<svg viewBox="0 0 24 24" width="32" height="32" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>';
    const sentences = (caps.recap || "").split(/(?<=\.)\s+/).filter(Boolean);
    this.recap = sentences.map((text, i) => {
      const row = el("div", "m-recap-line");
      const badge = el("span", "m-recap-badge found");
      badge.innerHTML = TICK;
      row.append(badge, el("span", "", text));
      row.style.left = "240px";
      row.style.top = `${336 + i * 112}px`;
      stage.append(row);
      return row;
    });
  },
  render(f) {
    const { s, appear } = motion;
    this.recap.forEach((r, i) => demo.place(r, appear(f, s(0.4) + i * s(0.9), s(0.6))));
  },
});
