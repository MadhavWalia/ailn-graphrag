// Added to every console page the demo opens, before the console's own scripts (LDR-0065).
// CONFIG is replaced by the recorder: { seed, answer: { mode: "live"|"capture"|"replay", turn, events } }.
// It never changes the console's code: it seeds Math.random, draws a visible cursor, and wraps
// fetch for the one request that streams an answer.
(() => {
  const CONFIG = /*CONFIG*/ { seed: 1, answer: { mode: "live" } };

  // A seeded Math.random (mulberry32): the graph's starting layout is the same every take.
  let seed = CONFIG.seed >>> 0;
  Math.random = () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };

  // A visible cursor that glides to a point; its position survives page loads (sessionStorage).
  const KEY = "demo-cursor";
  const start = () => { try { return JSON.parse(sessionStorage.getItem(KEY)) || { x: 960, y: 600 }; } catch { return { x: 960, y: 600 }; } };
  let cursor = null, at = start();
  const draw = () => {
    if (cursor || !document.body) return;
    cursor = document.createElement("div");
    cursor.setAttribute("aria-hidden", "true");
    cursor.style.cssText = "position:fixed;left:0;top:0;width:36px;height:36px;z-index:2147483647;pointer-events:none;"
      + `transform:translate(${at.x}px,${at.y}px);filter:drop-shadow(0 2px 3px rgb(0 0 0 / .35))`;
    cursor.innerHTML = '<svg viewBox="0 0 24 24" width="36" height="36"><path d="M4 2.5 4 19.5 8.6 15.2 11.6 21.8 14.6 20.4 11.7 14 18 14Z" fill="#fff" stroke="#00175A" stroke-width="1.6" stroke-linejoin="round"/></svg>';
    document.body.append(cursor);
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", draw); else draw();
  window.__demoCursor = {
    move(x, y, ms) {
      draw();
      const from = at;
      at = { x, y };
      try { sessionStorage.setItem(KEY, JSON.stringify(at)); } catch {}
      if (!ms) { cursor.style.transform = `translate(${x}px,${y}px)`; return Promise.resolve(); }
      const run = cursor.animate(
        [{ transform: `translate(${from.x}px,${from.y}px)` }, { transform: `translate(${x}px,${y}px)` }],
        { duration: ms, easing: "cubic-bezier(.45,.05,.25,1)", fill: "forwards" },
      );
      return run.finished.then(() => { cursor.style.transform = `translate(${x}px,${y}px)`; run.cancel(); });
    },
    click(ms) {  // a ring that pulses out from the tip
      draw();
      const ring = document.createElement("div");
      ring.style.cssText = `position:fixed;left:${at.x - 18}px;top:${at.y - 18}px;width:36px;height:36px;border-radius:50%;`
        + "border:3px solid #006FCF;z-index:2147483646;pointer-events:none";
      document.body.append(ring);
      const run = ring.animate([{ transform: "scale(.3)", opacity: 1 }, { transform: "scale(1.6)", opacity: 0 }], { duration: ms || 1, easing: "ease-out" });
      return run.finished.then(() => ring.remove());
    },
  };

  // The answer stream: captured once from the real model, then replayed at a fixed pace.
  const answer = CONFIG.answer || { mode: "live" };
  if (answer.mode === "live") return;
  const real = window.fetch.bind(window);
  const isStream = (url) => String(url).endsWith("/query/stream");
  const turnOf = (init) => (init && init.body instanceof URLSearchParams ? init.body.get("turn") : null);
  const sse = (name, data) => `event: ${name}\n${(data.split("\n").length ? data.split("\n") : [""]).map((l) => `data: ${l}`).join("\n")}\n\n`;

  if (answer.mode === "capture") {
    window.__demoAnswer = { turn: null, events: [], done: false };
    window.fetch = async (url, init) => {
      const response = await real(url, init);
      if (!isStream(url) || !(response.headers.get("content-type") || "").startsWith("text/event-stream")) return response;
      const [mine, theirs] = response.body.tee();
      window.__demoAnswer.turn = turnOf(init);
      (async () => {
        const reader = mine.getReader(), decoder = new TextDecoder();
        let buffer = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          let end;
          while ((end = buffer.indexOf("\n\n")) >= 0) {
            const raw = buffer.slice(0, end);
            buffer = buffer.slice(end + 2);
            let name = "message";
            const data = [];
            for (const line of raw.split("\n")) {
              if (line.startsWith("event: ")) name = line.slice(7);
              else if (line.startsWith("data: ")) data.push(line.slice(6));
              else if (line === "data:") data.push("");
            }
            window.__demoAnswer.events.push({ name, data: data.join("\n") });
          }
        }
        window.__demoAnswer.done = true;
      })();
      return new Response(theirs, { status: response.status, headers: response.headers });
    };
    return;
  }

  // Replay: stages, then the evidence, then the final answer revealed a few words at a time, then
  // its sources. The pace is fixed, so every take shows the same thing at the same moment.
  const PACE = { stage: 700, evidence: 500, words: 4, every: 90 };
  const cut = (html, n) => {  // the HTML with only its first n words of text, tags kept whole
    const t = document.createElement("template");
    t.innerHTML = html;
    let left = n;
    const walk = (node) => {
      for (const c of [...node.childNodes]) {
        if (left <= 0) { c.remove(); continue; }
        if (c.nodeType === Node.TEXT_NODE) {
          let out = "";
          for (const w of c.textContent.split(/(\s+)/)) {
            if (!w.trim()) { out += w; continue; }
            if (left <= 0) break;
            out += w;
            left -= 1;
          }
          c.textContent = out;
        } else walk(c);
      }
    };
    walk(t.content);
    return t.innerHTML;
  };
  const words = (html) => {
    const t = document.createElement("template");
    t.innerHTML = html;
    return t.content.textContent.split(/\s+/).filter(Boolean).length;
  };
  window.fetch = async (url, init) => {
    if (!isStream(url)) return real(url, init);
    const turn = turnOf(init) || answer.turn;
    const swap = (s) => (answer.turn ? s.split(answer.turn).join(turn) : s);
    const events = answer.events.map((e) => ({ name: e.name, data: swap(e.data) }));
    const final = [...events].reverse().find((e) => e.name === "answer");
    const encoder = new TextEncoder();
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const body = new ReadableStream({
      async start(controller) {
        const send = (name, data) => controller.enqueue(encoder.encode(sse(name, data)));
        let answered = false;
        for (const e of events) {
          if (e.name === "stage") { send("stage", e.data); await wait(PACE.stage); }
          else if (e.name === "evidence") { send("evidence", e.data); await wait(PACE.evidence); }
          else if (e.name === "answer") {
            if (answered || !final) continue;
            answered = true;
            const total = words(final.data);
            for (let n = PACE.words; n < total; n += PACE.words) { send("answer", cut(final.data, n)); await wait(PACE.every); }
            send("answer", final.data);
          } else send(e.name, e.data);
        }
        controller.close();
      },
    });
    return new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } });
  };
})();
