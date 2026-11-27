// The Query page (M3 step 6): ask, stream the answer (fetch + SSE of HTML), Stop, the other
// outputs, parameters kept per browser, this tab's earlier questions, copying.
(() => {
  const root = document.querySelector("[data-query]");
  if (!root) return;
  const store = root.dataset.store;
  const form = document.getElementById("query-form");
  const ask = form.querySelector("[data-ask]");
  const stopButton = form.querySelector("[data-stop]");
  const $ = (id) => document.getElementById(id);
  const csrf = () => document.querySelector('meta[name="csrf-token"]').content;
  const PARAMS_KEY = "ailn-query-params";
  const HISTORY_KEY = `ailn-query-history-${store}`;
  const LABELS = { answer: "Get Answer", retrieval: "Retrieve Evidence", context: "Show Context", prompt: "Show Prompt" };
  let controller = null;
  let answerText = "";

  // The primary is named for what it will show.
  const output = () => form.querySelector('input[name="output"]:checked')?.value || "answer";
  const name = () => { ask.textContent = LABELS[output()]; };
  form.addEventListener("change", (e) => { if (e.target.name === "output") name(); });
  name();

  // Parameters kept per browser; Reset Parameters clears them.
  const params = () => [...form.querySelectorAll("[data-param]")];
  try {
    const saved = JSON.parse(localStorage.getItem(PARAMS_KEY) || "{}");
    for (const el of params()) if (el.name in saved) { if (el.type === "checkbox") el.checked = !!saved[el.name]; else el.value = saved[el.name]; }
    if (Object.keys(saved).length) $("q-params").open = Object.values(saved).some((v) => v);
  } catch (e) {}
  const save = () => {
    const data = {};
    for (const el of params()) data[el.name] = el.type === "checkbox" ? el.checked : el.value;
    try { localStorage.setItem(PARAMS_KEY, JSON.stringify(data)); } catch (e) {}
  };
  form.addEventListener("input", (e) => { if (e.target.matches("[data-param]")) save(); });
  form.addEventListener("change", (e) => { if (e.target.matches("[data-param]")) save(); });
  form.querySelector("[data-reset-params]").addEventListener("click", () => {
    for (const el of params()) { if (el.type === "checkbox") el.checked = false; else el.value = ""; }
    try { localStorage.removeItem(PARAMS_KEY); } catch (e) {}
  });

  // This tab's questions and answers (for "earlier questions" and follow-ups).
  const history = () => { try { return JSON.parse(sessionStorage.getItem(HISTORY_KEY) || "[]"); } catch (e) { return []; } };
  const remember = (question, answer) => {
    const all = [...history(), { question, answer, mode: form.querySelector('input[name="mode"]:checked')?.value }].slice(-20);
    try { sessionStorage.setItem(HISTORY_KEY, JSON.stringify(all)); } catch (e) {}
    showRecent();
  };
  const showRecent = () => {
    const items = history();
    const box = root.querySelector("[data-recent]");
    const list = root.querySelector("[data-recent-list]");
    box.hidden = items.length === 0;
    list.replaceChildren();
    for (const item of [...items].reverse()) {
      const li = document.createElement("li");
      const b = document.createElement("button");
      b.type = "button";
      b.className = "btn-text recent-item";
      b.textContent = item.question;
      b.addEventListener("click", () => { $("q-question").value = item.question; $("q-question").focus(); });
      li.append(b);
      list.append(li);
    }
  };
  showRecent();

  // Field errors (the server's fragment carries them as data-field-errors).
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
    for (const [key, message] of Object.entries(errors)) {
      const field = $(`q-${key}`);
      const p = $(`q-${key}-error`);
      if (field) field.setAttribute("aria-invalid", "true");
      if (p) { p.textContent = message; p.hidden = false; }
      if (key !== "question") $("q-params").open = true;
    }
    box?.focus();
  };

  const reset = () => {
    clearErrors();
    $("q-stage").textContent = "";
    $("q-problem").replaceChildren();
    $("q-answer").innerHTML = "";
    $("q-after").replaceChildren();
    $("q-result").replaceChildren();
    $("q-evidence").replaceChildren();
    $("q-answer-box").hidden = true;
    answerText = "";
  };
  // On narrow screens the results are below the form: bring them into view once they start.
  const reveal = () => {
    if (innerWidth >= 1280) return;
    $("query-results").scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  };
  const busy = (on) => {
    ask.hidden = on;
    stopButton.hidden = !on;
    $("q-answer").setAttribute("aria-busy", String(on));
    if (on) stopButton.focus();
    else if (document.activeElement === stopButton || document.activeElement === document.body) ask.focus();
  };

  const body = () => {
    $("q-history-data").value = JSON.stringify(history().flatMap((h) => [{ role: "user", content: h.question }, { role: "assistant", content: h.answer || "" }]));
    return new URLSearchParams(new FormData(form));
  };
  const post = (path, signal) => fetch(`/stores/${encodeURIComponent(store)}/query/${path}`, {
    method: "POST", body: body(), signal,
    headers: { "X-CSRF-Token": csrf(), "Content-Type": "application/x-www-form-urlencoded", "HX-Request": "true" },
  });

  // SSE over fetch: "event: name" then "data: …" lines, a blank line ends an event.
  async function* events(response) {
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

  const problem = (heading, message, tone = "critical") => {
    $("q-problem").innerHTML = "";
    const div = document.createElement("div");
    div.className = `notice ${tone}`;
    if (tone === "critical") div.setAttribute("role", "alert");
    div.innerHTML = "<strong></strong><p></p>";
    div.querySelector("strong").textContent = heading;
    div.querySelector("p").textContent = message;
    $("q-problem").append(div);
  };

  async function answer(question) {
    controller = new AbortController();
    busy(true);
    $("q-stage").textContent = "Starting…";
    reveal();
    let stopped = false;
    try {
      const response = await post("stream", controller.signal);
      if (!(response.headers.get("content-type") || "").startsWith("text/event-stream")) {
        const html = await response.text();
        $("q-stage").textContent = "";
        if (response.headers.get("X-Query-Invalid")) showErrors(html); else $("q-problem").innerHTML = html;
        return;
      }
      for await (const [name, data] of events(response)) {
        if (name === "stage") $("q-stage").textContent = `${data}…`;
        else if (name === "evidence") { $("q-evidence").innerHTML = data; htmx.process($("q-evidence")); }
        else if (name === "answer") { $("q-answer-box").hidden = false; $("q-answer").innerHTML = data; answerText = $("q-answer").innerText; }
        else if (name === "done") { $("q-after").innerHTML = data; $("q-stage").textContent = "The answer is ready."; $("q-answer-box").hidden = false; }
        else if (name === "problem") { $("q-problem").innerHTML = data; $("q-stage").textContent = ""; }
      }
    } catch (e) {
      if (e.name === "AbortError") stopped = true;
      else problem("We couldn't reach the console's server.", "Check that ailn-graphrag serve is running, then ask again.");
    } finally {
      busy(false);
      controller = null;
    }
    if (stopped) {
      $("q-stage").textContent = "";
      problem("You stopped the answer.", answerText ? "The text so far is kept." : "Nothing was written yet.", "information");
    }
    if (answerText) remember(question, answerText);
  }

  async function other(question) {
    busy(true);
    $("q-stage").textContent = output() === "retrieval" ? "Retrieving…" : "Assembling…";
    try {
      const response = await post("run");
      const html = await response.text();
      $("q-stage").textContent = "";
      if (response.headers.get("X-Query-Invalid")) { showErrors(html); return; }
      $("q-result").innerHTML = html;
      htmx.process($("q-result"));
      reveal();
      $("q-stage").textContent = output() === "retrieval" ? "The evidence is ready." : "Ready.";
      remember(question, "");
    } catch (e) {
      problem("We couldn't reach the console's server.", "Check that ailn-graphrag serve is running, then try again.");
    } finally { busy(false); }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (controller) return;  // one question at a time
    const question = $("q-question").value.trim();
    reset();
    if (output() === "answer") answer(question); else other(question);
  });
  $("q-question").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); form.requestSubmit(); }
  });
  stopButton.addEventListener("click", () => controller?.abort());

  // "Ask Again With These Keywords": into the parameters, then ask.
  root.addEventListener("click", (event) => {
    const use = event.target.closest("[data-use-keywords]");
    if (!use) return;
    $("q-hl_keywords").value = use.dataset.hl;
    $("q-ll_keywords").value = use.dataset.ll;
    $("q-params").open = true;
    save();
    form.requestSubmit();
  });

  // Copying.
  const copy = async (text, said) => {
    // 127.0.0.1 is a secure context, so the clipboard API is there; the browser may still refuse.
    try { await navigator.clipboard.writeText(text); $("q-copied").textContent = said; }
    catch (e) { problem("We couldn't copy to the clipboard.", "Your browser refused. Select the text and copy it yourself.", "caution"); }
  };
  root.addEventListener("click", (event) => {
    if (event.target.closest("[data-copy-answer]")) copy(answerText, "Answer copied.");
    const text = event.target.closest("[data-copy-text]");
    if (text) copy(text.closest("section").querySelector("[data-text]").textContent, "Copied.");
    const call = event.target.closest("[data-copy-call]");
    if (call) {
      call.closest("details").open = false;
      const payload = { query: $("q-question").value.trim(), mode: form.querySelector('input[name="mode"]:checked')?.value };
      for (const el of params()) {
        if (el.type === "checkbox" || !el.value.trim()) continue;
        payload[el.name] = el.name.endsWith("keywords") ? el.value.split(",").map((s) => s.trim()).filter(Boolean)
          : /^\d+$/.test(el.value.trim()) ? Number(el.value) : el.value.trim();
      }
      if ($("q-bypass").checked) payload.mode = "bypass";
      const json = JSON.stringify(payload);
      const url = `http://127.0.0.1:${root.dataset.port}/api/v1/stores/${store}/query/answer`;
      const text = call.dataset.copyCall === "curl"
        ? `curl -s -X POST ${url} -H 'X-AILN-Client: me' -H 'Content-Type: application/json' -d '${json.replace(/'/g, "'\\''")}'`
        : `from ailn_graphrag.sync import GraphRAG\n\nwith GraphRAG.from_env() as rag:\n    answer = rag.store(${JSON.stringify(store)}).answer(${JSON.stringify(payload.query)}` +
          Object.entries(payload).filter(([k]) => k !== "query").map(([k, v]) => `, ${k}=${typeof v === "string" ? JSON.stringify(v) : JSON.stringify(v).replace(/^\[/, "[").replace(/true/g, "True")}`).join("") + ")\n    print(answer.text)\n";
      copy(text, call.dataset.copyCall === "curl" ? "The curl command was copied." : "The Python code was copied.");
    }
  });
})();
