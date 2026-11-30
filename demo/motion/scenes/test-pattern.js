// A test pattern for the renderer (LDR-0066): a dot that moves, a line that draws, a label that
// fades in and out, and the frame number, so frame-exactness can be checked by eye and by test.
demo.scene({
  frames: motion.s(3),
  setup(stage) {
    const { el, svg } = demo;
    this.label = el("p", "m-heading", "Frame-exact");
    this.count = el("p", "m-label");
    this.art = svg("svg", { width: 1920, height: 1080, viewBox: "0 0 1920 1080" });
    this.line = svg("path", { d: "M 240 700 L 1680 700", fill: "none", stroke: "var(--graphic-brand)", "stroke-width": 6, "stroke-linecap": "round" });
    this.dot = svg("circle", { cx: 0, cy: 0, r: 24, fill: "var(--graphic-brand-alt)" });
    this.art.append(this.line, this.dot);
    this.art.style.left = "0px";
    this.art.style.top = "0px";
    this.label.style.left = "240px";
    this.label.style.top = "320px";
    this.count.style.left = "240px";
    this.count.style.top = "960px";
    stage.append(this.art, this.label, this.count);
    this.length = this.line.getTotalLength();
  },
  render(f) {
    const { s, tween, appear, draw, p } = motion;
    const d = draw(this.length, p(f, s(0.2), s(1.6)));
    this.line.setAttribute("stroke-dasharray", d.dasharray);
    this.line.setAttribute("stroke-dashoffset", d.dashoffset);
    const x = tween(f, s(0.2), s(1.6), 240, 1680);
    this.dot.setAttribute("transform", `translate(${x.toFixed(3)} 700)`);
    demo.place(this.label, appear(f, s(0.3), s(0.6), s(2.4)));
    this.count.textContent = `frame ${f} of ${this.frames}`;
  },
});
