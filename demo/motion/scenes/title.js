// Scene 0, the title (LDR-0066; 6 s; no caption bar: the title is the picture). The wordmark,
// then the title line from the storyboard (or the local file), then a Brand rule drawing under it.
demo.scene({
  frames: motion.s(6),
  setup(stage, data) {
    const { el, svg } = demo;
    const film = data.film || {};
    this.mark = el("p", "m-heading", "AILN GraphRAG");
    this.mark.style.left = "240px";
    this.mark.style.top = "352px";
    this.mark.style.fontSize = "32px";
    this.mark.style.lineHeight = "40px";
    this.mark.style.fontWeight = "700";
    this.line = el("p", "m-title", (film.captions || {}).title || "");
    this.line.style.left = "240px";
    this.line.style.top = "424px";
    this.line.style.width = "1440px";
    this.art = svg("svg", { width: 1920, height: 1080, viewBox: "0 0 1920 1080" });
    this.art.style.left = "0px";
    this.art.style.top = "0px";
    stage.append(this.mark, this.line, this.art);
    const bottom = 424 + this.line.getBoundingClientRect().height + 48;
    this.rule = svg("path", { d: `M240 ${bottom} L400 ${bottom}`, stroke: "var(--graphic-brand)", "stroke-width": 8, "stroke-linecap": "round", fill: "none" });
    this.art.append(this.rule);
  },
  render(f) {
    const { s, appear, p } = motion;
    demo.place(this.mark, appear(f, s(0.3), s(0.6), s(5.4), s(0.5)));
    demo.place(this.line, appear(f, s(0.8), s(0.8), s(5.4), s(0.5)));
    kit.drawPath(this.rule, p(f, s(1.6), s(0.8), "enter"));
    this.rule.style.opacity = String(1 - p(f, s(5.4), s(0.5)));
  },
});
