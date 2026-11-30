// Scene 0, the title (LDR-0066; 12 s; no caption bar: the words are the picture). On the title
// background (title_background in the local file; plain otherwise): the wordmark, the title and
// the tagline in the clear area above the background's art, then the example the film follows.
// Beats: title 0-7 s; example 7-12 s.
demo.scene({
  frames: motion.s(12),
  setup(stage, data) {
    const { el, svg } = demo;
    const film = data.film || {};
    const caps = film.captions || {};
    if (film.background) {
      this.bg = document.createElement("img");
      this.bg.src = film.background;
      this.bg.alt = "";
      this.bg.style.cssText = "left:0;top:0;width:1920px;height:1080px;object-fit:cover";
      stage.append(this.bg);
      document.body.style.background = "var(--white)";
    }
    // The clear area: left of the background's spiral (x < 1440) and above its waves (y < 560).
    this.mark = el("p", "m-heading", "AILN GraphRAG");
    this.mark.style.cssText += "left:160px;top:136px;font-size:32px;line-height:40px;font-weight:700";
    this.line = el("p", "m-title", caps.title || "");
    this.line.style.cssText += "left:160px;top:200px;width:1200px";
    this.tag = el("p", "m-body", film.tagline || "");
    this.tag.style.cssText += "left:160px;width:1080px;color:var(--text-regular)";
    this.example = el("p", "m-title", caps.example || "");
    this.example.style.cssText += "left:160px;top:232px;width:1200px";
    this.art = svg("svg", { width: 1920, height: 1080, viewBox: "0 0 1920 1080" });
    this.art.style.left = "0px";
    this.art.style.top = "0px";
    stage.append(this.mark, this.line, this.tag, this.example, this.art);
    const below = 200 + this.line.getBoundingClientRect().height;
    this.tag.style.top = `${below + 24}px`;
    const rule = below + 24 + this.tag.getBoundingClientRect().height + 40;
    this.rule = svg("path", { d: `M160 ${rule} L320 ${rule}`, stroke: "var(--graphic-brand)", "stroke-width": 8, "stroke-linecap": "round", fill: "none" });
    this.art.append(this.rule);
  },
  render(f) {
    const { s, appear, p } = motion;
    if (this.bg) this.bg.style.opacity = String(p(f, 0, s(0.6), "enter"));
    demo.place(this.mark, appear(f, s(0.4), s(0.6)));
    demo.place(this.line, appear(f, s(0.8), s(0.8), s(6.6), s(0.5)));
    demo.place(this.tag, appear(f, s(1.8), s(0.8), s(6.6), s(0.5)));
    kit.drawPath(this.rule, p(f, s(2.4), s(0.8), "enter"));
    this.rule.style.opacity = String(1 - p(f, s(6.6), s(0.5)));
    demo.place(this.example, appear(f, s(7.3), s(0.8)));
  },
});
