// A motion page (LDR-0066): the scene file calls demo.scene({frames, setup, render}). The renderer
// then calls demo.render(n) for n = 0 .. frames-1 and screenshots each one.
(() => {
  const DATA = JSON.parse(document.getElementById("m-data").textContent);
  const stage = document.querySelector(".m-stage");
  const NS = "http://www.w3.org/2000/svg";
  // Small DOM helpers the scenes share.
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  };
  const svg = (tag, attrs = {}) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    return e;
  };
  // Apply {opacity, x, y, scale} to an element (HTML or SVG) in one place, so scenes stay short.
  const place = (e, { opacity = 1, x = 0, y = 0, scale = 1 } = {}) => {
    e.style.opacity = String(opacity);
    e.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
    e.style.visibility = opacity <= 0.001 ? "hidden" : "visible";
  };
  let current = null;
  window.demo = {
    frames: 0,
    data: DATA,
    el,
    svg,
    place,
    scene(def) {
      current = def;
      def.setup?.(stage, DATA);
      window.demo.frames = def.frames;
    },
    render(n) {
      if (!current) throw new Error("no scene");
      current.render(Math.max(0, Math.min(current.frames - 1, Math.round(n))));
      return n;
    },
  };
})();
