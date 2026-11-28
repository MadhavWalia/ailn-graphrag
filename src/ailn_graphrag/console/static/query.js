// The Query page as a conversation (M3, revamped after the critique): a thread of turns, each with
// its question, mode, answer, sources and evidence; a composer docked at the bottom. Streaming is
// fetch + SSE of server-rendered HTML; the answer body is never a live region (screen readers hear
// a status at start and end). Turns are kept in this tab (sessionStorage).
(() => {
  const root = document.querySelector("[data-query]");
  if (!root) return;
  const store = root.dataset.store;
  const $ = (id) => document.getElementById(id);
  const form = $("query-form");
  const input = $("q-question");
  const thread = $("thread");
  const status = $("q-status");
  const ask = form.querySelector("[data-ask]");
  const stopButton = form.querySelector("[data-stop]");
  const empty = root.querySelector("[data-empty]");
  const followControl = form.querySelector("[data-follow-control]");
  const follow = $("q-follow");
  const newConversation = document.querySelector("[data-new-conversation]");
  const jump = root.querySelector("[data-jump]");
  const paramsDialog = $("q-params");
  const csrf = () => document.querySelector('meta[name="csrf-token"]').content;
  const PARAMS_KEY = "ailn-query-params";
  const TURNS_KEY = `ailn-conversation-${store}`;
  const LABELS = { answer: "Get Answer", retrieval: "Retrieve Evidence", context: "Show Context", prompt: "Show Prompt" };
  const names = (field) => Object.fromEntries([...form.querySelectorAll(`input[name="${field}"]`)].map((r) => [r.value, r.closest("label").querySelector("strong").textContent]));
  const MODE_NAMES = names("mode");
  const OUTPUT_NAMES = names("output");
  let controller = null;
  let turns = [];

  // ---- Composer: grows with its text; Enter asks, Ctrl/Shift+Enter adds a line --------------------
  const grow = () => { input.style.height = "auto"; input.style.height = `${Math.min(input.scrollHeight, 240)}px`; };
  input.addEventListener("input", grow);
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.isComposing) return;
    if (e.ctrlKey || e.metaKey) {  // a new line where the caret is
      e.preventDefault();
      const { selectionStart: a, selectionEnd: b, value } = input;
      input.value = `${value.slice(0, a)}\n${value.slice(b)}`;
      input.selectionStart = input.selectionEnd = a + 1;
      grow();
      return;
    }
    if (e.shiftKey) return;  // the browser adds the line
    e.preventDefault();
    form.requestSubmit();
  });
  // "/" anywhere else puts the caret in the composer.
  document.addEventListener("keydown", (e) => {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.target.closest?.("input, textarea, select, [contenteditable], dialog")) return;
    e.preventDefault();
    input.focus();
  });

  // ---- Mode and Show: DLS menus holding radios; a pick closes the menu ---------------------------
  const choice = (name) => form.querySelector(`input[name="${name}"]:checked`)?.value;
  const syncChoices = () => {
    for (const menu of form.querySelectorAll("[data-choice]")) {
      const name = menu.dataset.choice;
      const label = name === "mode" ? `Mode: ${MODE_NAMES[choice(name)]}` : `Show: ${OUTPUT_NAMES[choice(name)]}`;
      menu.querySelector("[data-choice-label]").textContent = label;
    }
    ask.textContent = LABELS[choice("output")];
  };
  form.addEventListener("change", (e) => {
    if (e.target.name === "mode" || e.target.name === "output") { syncChoices(); saveParams(); }
  });
  form.addEventListener("click", (e) => {
    const option = e.target.closest(".menu-choices label");
    if (!option || e.detail === 0) return;  // detail 0: the click a browser makes for an arrow key
    const menu = option.closest("details");
    setTimeout(() => { menu.open = false; menu.querySelector("summary").focus(); }, 0);
  });
  form.addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && e.target.matches('.menu-choices input[type="radio"]')) {
      e.preventDefault();
      e.target.checked = true;
      e.target.dispatchEvent(new Event("change", { bubbles: true }));
      const menu = e.target.closest("details");
      menu.open = false;
      menu.querySelector("summary").focus();
    }
  });

  // ---- Parameters: a dialog, kept per browser, counted on its button -----------------------------
  const params = () => [...form.querySelectorAll("[data-param]")];
  const countParams = () => {
    const n = params().filter((el) => el.value.trim()).length;
    const badge = form.querySelector("[data-params-count]");
    badge.hidden = n === 0;
    badge.textContent = String(n);
    form.querySelector("[data-open-params]").setAttribute("aria-label", n ? `Parameters, ${n} set` : "Parameters");
  };
  function saveParams() {
    const data = { mode: choice("mode"), output: choice("output") };
    for (const el of params()) data[el.name] = el.value;
    try { localStorage.setItem(PARAMS_KEY, JSON.stringify(data)); } catch (e) {}
    countParams();
  }
  try {
    const saved = JSON.parse(localStorage.getItem(PARAMS_KEY) || "{}");
    for (const el of params()) if (el.name in saved) el.value = saved[el.name];
    for (const name of ["mode", "output"]) {
      const radio = form.querySelector(`input[name="${name}"][value="${saved[name]}"]`);
      if (radio) radio.checked = true;
    }
  } catch (e) {}
  form.addEventListener("input", (e) => { if (e.target.matches("[data-param]")) saveParams(); });
  const opener = form.querySelector("[data-open-params]");
  opener.addEventListener("click", () => paramsDialog.showModal());
  paramsDialog.addEventListener("close", () => opener.focus());
  form.querySelector("[data-close-params]").addEventListener("click", () => paramsDialog.close());
  form.querySelector("[data-reset-params]").addEventListener("click", () => { for (const el of params()) el.value = ""; saveParams(); });
  syncChoices();
  countParams();

  // ---- The thread ----------------------------------------------------------------------------------
  const save = () => {
    for (;;) {
      try { sessionStorage.setItem(TURNS_KEY, JSON.stringify(turns)); return; }
      catch (e) { if (turns.length <= 1) return; turns = turns.slice(1); }  // full: drop the oldest
    }
  };
  const nearBottom = () => innerHeight + scrollY >= document.documentElement.scrollHeight - 120;
  let following = true;
  addEventListener("scroll", () => { following = nearBottom(); if (following) jump.hidden = true; }, { passive: true });
  const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const toLatest = (smooth) => scrollTo({ top: document.documentElement.scrollHeight, behavior: smooth && !reduced() ? "smooth" : "auto" });
  jump.addEventListener("click", () => { toLatest(true); jump.hidden = true; input.focus(); });
  const keepUp = () => { if (following) toLatest(false); else jump.hidden = false; };

  const refresh = () => {
    const any = thread.childElementCount > 0;
    empty.hidden = any;
    newConversation.hidden = !any;
    followControl.hidden = !turns.some((t) => t.answerText);
    if (followControl.hidden) follow.checked = false;
  };

  const fill = (node, t) => {
    const card = node.querySelector("[data-answer-card]");
    if (t.answerHTML) { node.querySelector("[data-answer]").innerHTML = t.answerHTML; card.hidden = false; }
    node.querySelector("[data-after]").innerHTML = t.afterHTML || "";
    node.querySelector("[data-result]").innerHTML = t.resultHTML || "";
    node.querySelector("[data-evidence]").innerHTML = t.evidenceHTML || "";
    node.querySelector("[data-problem]").innerHTML = t.problemHTML || "";
    node.querySelector("[data-stage]").textContent = t.stage || "";
    node.querySelector("[data-actions]").hidden = !(t.done && t.output === "answer" && t.answerText);
    htmx.process(node);
  };
  const render = (t) => {
    const node = $("turn-template").content.firstElementChild.cloneNode(true);
    node.id = t.id;
    node.setAttribute("aria-labelledby", `${t.id}-q`);
    const q = node.querySelector("[data-question]");
    q.id = `${t.id}-q`;
    q.textContent = t.question;
    node.querySelector("[data-mode]").textContent = `Mode: ${MODE_NAMES[t.mode] || t.mode}`;
    node.querySelector("[data-output]").textContent = OUTPUT_NAMES[t.output] || t.output;
    node.querySelector("[data-follow]").hidden = !t.follow;
    fill(node, t);
    thread.append(node);
    return node;
  };

  try { turns = JSON.parse(sessionStorage.getItem(TURNS_KEY) || "[]"); } catch (e) { turns = []; }
  turns = turns.filter((t) => t.done);  // a turn cut off by a reload isn't kept half-written
  turns.forEach(render);
  refresh();
  if (turns.length) toLatest(false);

  newConversation.addEventListener("click", () => {
    if (controller) controller.abort();
    turns = [];
    save();
    thread.replaceChildren();
    refresh();
    status.textContent = "A new conversation started.";
    input.focus();
  });

  // ---- Errors in the form ----------------------------------------------------------------------------
  const clearErrors = () => {
    $("query-errors").replaceChildren();
    form.querySelectorAll(".form-error").forEach((p) => { p.hidden = true; p.textContent = ""; });
    form.querySelectorAll("[aria-invalid]").forEach((el) => el.removeAttribute("aria-invalid"));
  };
  const showErrors = (html) => {
    $("query-errors").innerHTML = html;
    const box = $("query-errors").querySelector("[data-field-errors]");
    let errors = {};
    try { errors = JSON.parse(box?.dataset.fieldErrors || "{}"); } catch (e) {}
    let inParams = false;
    for (const [key, message] of Object.entries(errors)) {
      const field = $(`q-${key}`);
      const p = $(`q-${key}-error`);
      if (field) field.setAttribute("aria-invalid", "true");
      if (p) { p.textContent = message; p.hidden = false; }
      if (key !== "question" && field) inParams = true;
    }
    if (inParams) paramsDialog.showModal();
    else box?.focus();
  };

  // ---- Asking ------------------------------------------------------------------------------------------
  const busy = (on) => {
    ask.hidden = on;
    stopButton.hidden = !on;
    // The button that had focus is now hidden: focus goes back to the composer (as in ChatGPT, Claude).
    const lost = [document.body, ask, stopButton, null].includes(document.activeElement);
    if (lost) input.focus();
  };
  const historyTurns = () => turns.filter((t) => t.answerText).flatMap((t) => [
    { role: "user", content: t.question }, { role: "assistant", content: t.answerText },
  ]);
  const requestOf = (t, history) => {
    const p = { query: t.question, mode: t.mode };
    for (const el of params()) {
      const v = el.value.trim();
      if (!v) continue;
      p[el.name] = el.name.endsWith("keywords") ? v.split(",").map((s) => s.trim()).filter(Boolean) : /^\d+$/.test(v) ? Number(v) : v;
    }
    if (history) p.conversation_history = history;
    return p;
  };
  const post = (path, body, signal) => fetch(`/stores/${encodeURIComponent(store)}/query/${path}`, {
    method: "POST", body, signal,
    headers: { "X-CSRF-Token": csrf(), "Content-Type": "application/x-www-form-urlencoded", "HX-Request": "true" },
  });
  async function* events(response) {  // SSE over fetch: "event:" and "data:" lines, a blank line ends one
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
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
        yield [name, data.join("\n")];
      }
    }
  }
  const notice = (tone, heading, message) => {
    const div = document.createElement("div");
    div.className = `notice ${tone}`;
    if (tone === "critical") div.setAttribute("role", "alert");
    div.innerHTML = "<strong></strong><p></p>";
    div.querySelector("strong").textContent = heading;
    div.querySelector("p").textContent = message;
    return div.outerHTML;
  };

  async function run({ question, mode, output, followUp }) {
    clearErrors();
    const t = { id: `t${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`, question, mode, output, follow: followUp, done: false };
    const history = followUp ? historyTurns() : null;
    t.request = requestOf(t, history);  // this turn's own request, for its "Copy as API Call"
    $("q-turn").value = t.id;
    $("q-history-data").value = history ? JSON.stringify(history) : "";
    const body = new URLSearchParams(new FormData(form));
    body.set("question", question);
    body.set("mode", mode);
    body.set("output", output);
    if (followUp) body.set("use_history", "on"); else body.delete("use_history");
    const node = render(t);
    refresh();
    following = true;
    toLatest(false);
    const set = (key, html) => { t[key] = html; fill(node, t); };
    busy(true);
    node.classList.add("streaming");
    status.textContent = output === "answer" ? "Answering." : "Working.";
    controller = new AbortController();
    let stopped = false;
    try {
      const response = await post(output === "answer" ? "stream" : "run", body, controller.signal);
      if (response.headers.get("X-Query-Invalid")) {  // nothing was asked: the turn goes, the form says why
        const html = await response.text();
        node.remove();
        refresh();
        input.value = question;
        grow();
        showErrors(html);
        status.textContent = "";
        return;
      }
      if ((response.headers.get("content-type") || "").startsWith("text/event-stream")) {
        for await (const [name, data] of events(response)) {
          if (name === "stage") { t.stage = `${data}…`; node.querySelector("[data-stage]").textContent = t.stage; }
          else if (name === "evidence") set("evidenceHTML", data);
          else if (name === "answer") {
            t.answerHTML = data;
            node.querySelector("[data-answer]").innerHTML = data;
            node.querySelector("[data-answer-card]").hidden = false;
            keepUp();
          } else if (name === "done") set("afterHTML", data);
          else if (name === "problem") set("problemHTML", data);
        }
      } else {
        const html = await response.text();
        set(html.trimStart().startsWith('<div class="notice') ? "problemHTML" : "resultHTML", html);
      }
    } catch (e) {
      if (e.name === "AbortError") stopped = true;
      else t.problemHTML = notice("critical", "We couldn't reach the console's server.", "Check that ailn-graphrag serve is running, then ask again.");
    } finally {
      controller = null;
      node.classList.remove("streaming");
      busy(false);
    }
    t.stage = "";
    t.answerText = node.querySelector("[data-answer]").innerText.trim();
    if (stopped) t.problemHTML = notice("information", "You stopped the answer.", t.answerText ? "The text so far is kept." : "Nothing was written yet.");
    t.done = true;
    fill(node, t);
    turns.push(t);
    save();
    refresh();
    keepUp();
    status.textContent = stopped ? "Stopped." : t.problemHTML ? "The answer didn't finish." : output === "answer" ? "The answer is ready." : "Ready.";
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (controller) return;  // one question at a time
    const question = input.value.trim();
    if (!question) {
      clearErrors();
      $("q-question-error").textContent = "Enter a question.";
      $("q-question-error").hidden = false;
      input.setAttribute("aria-invalid", "true");
      input.focus();
      return;
    }
    input.value = "";
    grow();
    run({ question, mode: choice("mode"), output: choice("output"), followUp: follow.checked });
  });
  stopButton.addEventListener("click", () => { controller?.abort(); input.focus(); });

  // ---- Per-turn actions ------------------------------------------------------------------------------
  const copy = async (text, said) => {
    // 127.0.0.1 is a secure context, so the clipboard API is there; the browser may still refuse.
    try { await navigator.clipboard.writeText(text); status.textContent = said; }
    catch (e) { status.textContent = "Your browser refused the clipboard. Select the text and copy it yourself."; }
  };
  const py = (v) => JSON.stringify(v).replace(/\btrue\b/g, "True").replace(/\bfalse\b/g, "False").replace(/\bnull\b/g, "None");
  root.addEventListener("click", (event) => {
    const node = event.target.closest(".turn");
    const t = node && turns.find((x) => x.id === node.id);
    if (event.target.closest("[data-copy-answer]") && t) copy(t.answerText, "Answer copied.");
    const text = event.target.closest("[data-copy-text]");
    if (text) copy(text.closest("section").querySelector("[data-text]").textContent, "Copied.");
    const call = event.target.closest("[data-copy-call]");
    if (call && t) {
      call.closest("details").open = false;
      const url = `http://127.0.0.1:${root.dataset.port}/api/v1/stores/${store}/query/answer`;
      const out = call.dataset.copyCall === "curl"
        ? `curl -s -X POST ${url} -H 'X-AILN-Client: me' -H 'Content-Type: application/json' -d '${JSON.stringify(t.request).replace(/'/g, "'\\''")}'`
        : `from ailn_graphrag.sync import GraphRAG\n\nwith GraphRAG.from_env() as rag:\n    answer = rag.store(${py(store)}).answer(${py(t.request.query)}` +
          Object.entries(t.request).filter(([k]) => k !== "query").map(([k, v]) => `, ${k}=${py(v)}`).join("") + ")\n    print(answer.text)\n";
      copy(out, call.dataset.copyCall === "curl" ? "The curl command was copied." : "The Python code was copied.");
    }
    const other = event.target.closest("[data-ask-mode]");
    if (other && t && !controller) {
      other.closest("details").open = false;
      run({ question: t.question, mode: other.dataset.askMode, output: "answer", followUp: false });
    }
    const use = event.target.closest("[data-use-keywords]");
    if (use && t && !controller) {
      $("q-hl_keywords").value = use.dataset.hl;
      $("q-ll_keywords").value = use.dataset.ll;
      saveParams();
      run({ question: t.question, mode: t.mode, output: t.output, followUp: false });
    }
    const cite = event.target.closest("a.cite");
    if (cite) {  // the source a citation names, brought into view and focused
      event.preventDefault();
      const target = document.getElementById(cite.getAttribute("href").slice(1));
      target?.scrollIntoView({ block: "center", behavior: reduced() ? "auto" : "smooth" });
      target?.focus({ preventScroll: true });
    }
  });
})();

// Graph Looked At (LDR-0049): drawn on the accordion's first open (the island loads only then);
// Graph · Table switches between the drawing and the tables. Turns restored from the tab work too.
(() => {
  const embed = async (details) => {
    const box = details.querySelector("[data-embed-graph]");
    if (!box || box.dataset.drawn || box.hidden) return;
    const { drawEmbed } = await import(box.dataset.module);
    drawEmbed(box);
  };
  document.addEventListener("toggle", (e) => {
    if (e.target.matches?.("details[data-graph-embed]") && e.target.open) embed(e.target);
  }, true);
  document.addEventListener("change", (e) => {
    const radio = e.target.closest?.("[data-embed-view]");
    if (!radio) return;
    const details = radio.closest("details[data-graph-embed]");
    const graph = radio.value === "graph";
    details.querySelector("[data-embed-graph]").hidden = !graph;
    details.querySelector("[data-embed-table]").hidden = graph;
    if (graph) embed(details);
  });
})();
