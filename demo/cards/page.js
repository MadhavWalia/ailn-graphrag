// The demo's cards (LDR-0065). DATA: { cards: { <step id>: { caption, kind } }, uses: [..] }.
// window.demo.go(id) fades that card in (the others out). Kinds: "title" (the wordmark and the
// line), "statement" (one sentence, numbers in bold), "recap" (sentences as ticked lines),
// "list" (a heading and the uses, numbered).
(() => {
  const data = JSON.parse(document.getElementById("c-data").textContent);
  const stage = document.querySelector(".c-stage");
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  };
  const emphasised = (cls, text) => {  // numbers like 1,234 in bold
    const p = el("p", cls);
    for (const part of text.split(/(\d[\d,.]*\d|\d)/)) {
      if (/^\d/.test(part)) p.append(el("strong", "", part)); else p.append(part);
    }
    return p;
  };
  const TICK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>';
  const cards = {};
  for (const [id, card] of Object.entries(data.cards)) {
    const c = el("section", "c-card");
    if (card.kind === "title") {
      c.append(el("p", "c-mark", "AILN GraphRAG"), emphasised("c-big", card.caption), el("div", "c-rule"));
    } else if (card.kind === "recap") {
      const ul = el("ul", "c-list");
      card.caption.split(/(?<=\.)\s+/).filter(Boolean).forEach((line, i) => {
        const li = el("li", "c-line");
        li.style.setProperty("--i", i);
        const tick = el("span", "c-tick");
        tick.innerHTML = TICK;
        li.append(tick, el("span", "", line));
        ul.append(li);
      });
      c.append(ul);
    } else if (card.kind === "list") {
      const ul = el("ul", "c-list");
      data.uses.forEach((use, i) => {
        const li = el("li", "c-line");
        li.style.setProperty("--i", i);
        li.append(el("span", "c-num", String(i + 1)), el("span", "", use));
        ul.append(li);
      });
      c.append(el("h1", "c-head", card.caption), ul);
    } else {
      c.append(emphasised("c-text", card.caption));
    }
    stage.append(c);
    cards[id] = c;
  }
  const SETTLE = (id) => {
    const lines = cards[id].querySelectorAll(".c-line").length;
    return 900 + (lines ? 400 + lines * 700 + 700 : 0);
  };
  window.demo = {
    steps: Object.keys(cards),
    go(id) {
      if (!cards[id]) throw new Error(`no card ${id}`);
      for (const [k, c] of Object.entries(cards)) c.classList.toggle("on", k === id);
    },
    settle: SETTLE,
  };
})();
