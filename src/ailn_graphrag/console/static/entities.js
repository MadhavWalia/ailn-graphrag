// Graph → Legend (C05): DLS menus of radios that show the choice (a colour, a legend type), and the
// legend editor's rows: add, remove, move. Works on content htmx swaps in (listeners on document).
"use strict";

const choiceText = (input) => {
  const span = input.closest("label").querySelector("span").cloneNode(true);
  span.querySelector(".taken")?.remove();
  return span.textContent.trim();
};

document.addEventListener("change", (e) => {
  const input = e.target;
  if (!input.matches?.("[data-choose] .menu-choices input[type='radio']")) return;
  const menu = input.closest("details");
  menu.querySelector("[data-choice-label]").textContent = choiceText(input);
  const swatch = menu.querySelector("[data-choice-swatch]");
  if (swatch && input.dataset.swatch !== undefined) swatch.className = `swatch cat-${input.dataset.swatch}`;
});

// A click, Enter or Space picks and closes, focus back on the menu's button.
document.addEventListener("click", (e) => {
  const option = e.target.closest?.("[data-choose] .menu-choices label");
  if (!option || e.detail === 0) return;  // detail 0: the click a browser makes for an arrow key
  const menu = option.closest("details");
  setTimeout(() => { menu.open = false; menu.querySelector("summary").focus(); }, 0);
});
document.addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === " ") && e.target.matches?.("[data-choose] .menu-choices input[type='radio']")) {
    e.preventDefault();
    e.target.checked = true;
    e.target.dispatchEvent(new Event("change", { bubbles: true }));
    const menu = e.target.closest("details");
    menu.open = false;
    menu.querySelector("summary").focus();
  }
});

// ---- The legend editor ----------------------------------------------------------------------------
let next = 1000;  // new rows' indexes: distinct from the server's

const say = (text) => {
  const live = document.getElementById("legend-live");
  if (live) live.textContent = text;
};

document.addEventListener("click", (e) => {
  const form = e.target.closest?.("[data-legend]");
  if (!form) return;
  const rows = form.querySelector("[data-legend-rows]");
  const add = e.target.closest("[data-add-row]");
  if (add) {
    const html = form.querySelector("template[data-legend-template]").innerHTML.replaceAll("__i__", String(next++));
    rows.insertAdjacentHTML("beforeend", html);
    rows.lastElementChild.querySelector("input:not([type=hidden])").focus();
    say("A type was added at the end.");
    return;
  }
  const row = e.target.closest("[data-legend-row]");
  if (!row) return;
  const name = row.querySelector("input[name^='name-']").value || "The type";
  if (e.target.closest("[data-remove-row]")) {
    const focusNext = row.nextElementSibling || row.previousElementSibling;
    row.remove();
    (focusNext?.querySelector("input:not([type=hidden])") || form.querySelector("[data-add-row]")).focus();
    say(`${name} was removed. Save the legend to keep the change.`);
    return;
  }
  const move = e.target.closest("[data-move]");
  if (move) {
    const other = move.dataset.move === "up" ? row.previousElementSibling : row.nextElementSibling;
    if (!other) { say(`${name} is already ${move.dataset.move === "up" ? "first" : "last"}.`); return; }
    if (move.dataset.move === "up") other.before(row); else other.after(row);
    move.focus();
    say(`${name} moved ${move.dataset.move}.`);
  }
});

// ---- Duplicates: the judge costs model calls, so it is confirmed first ------------------------------
document.addEventListener("click", (e) => {
  const find = e.target.closest?.("[data-find-duplicates]");
  if (find) {
    const form = find.closest("form");
    if (form.querySelector("#judge")?.checked) document.getElementById("judge-confirm").showModal();
    else form.requestSubmit();
    return;
  }
  const go = e.target.closest?.("[data-judge-go]");
  if (go) {
    go.closest("dialog").close();
    go.closest("form").requestSubmit();
  }
});

// ---- Aliases: the glossary file, chosen with a DLS button ----------------------------------------
document.addEventListener("click", (e) => {
  if (e.target.closest?.("[data-choose-glossary]")) document.querySelector("[data-glossary-file]")?.click();
});
document.addEventListener("change", (e) => {
  if (!e.target.matches?.("[data-glossary-file]")) return;
  const name = document.querySelector("[data-glossary-name]");
  const file = e.target.files[0];
  name.textContent = file ? `Chosen: ${file.name}` : "No file chosen.";
  name.classList.toggle("chosen", Boolean(file));
});

// ---- Legend: a colour another row uses is shown as taken; Up and Down stop at the ends ---------------
const legendRows = (form) => [...form.querySelectorAll("[data-legend-row]")];
const syncLegend = (form) => {
  if (!form) return;
  const rows = legendRows(form);
  rows.forEach((row, i) => {
    row.querySelector("[data-move='up']").disabled = i === 0;
    row.querySelector("[data-move='down']").disabled = i === rows.length - 1;
  });
  const owners = new Map();
  for (const row of rows) {
    const picked = row.querySelector(".colour-choose input:checked");
    if (picked?.value) owners.set(picked.value, row.querySelector("input[name^='name-']").value || "another type");
  }
  for (const row of rows) {
    const mine = row.querySelector(".colour-choose input:checked")?.value;
    for (const input of row.querySelectorAll(".colour-choose input[type='radio']")) {
      const owner = input.value && input.value !== mine ? owners.get(input.value) : null;
      input.disabled = Boolean(owner);
      const label = input.closest("label").querySelector("span");
      label.querySelector(".taken")?.remove();
      if (owner) label.insertAdjacentHTML("beforeend", `<span class="taken"> (used by ${owner.replace(/[&<>"]/g, "")})</span>`);
    }
  }
};
document.addEventListener("toggle", (e) => {
  if (!e.target.matches?.(".colour-choose") || !e.target.open) return;
  syncLegend(e.target.closest("[data-legend]"));
  e.target.querySelector(".menu-choices input:checked")?.closest("label").scrollIntoView({ block: "nearest" });  // the choice, not the top of 17
}, true);
document.addEventListener("click", (e) => {
  const form = e.target.closest?.("[data-legend]");
  if (form) setTimeout(() => syncLegend(form), 0);
});
document.addEventListener("htmx:afterSwap", () => syncLegend(document.querySelector("[data-legend]")));
syncLegend(document.querySelector("[data-legend]"));

// Graph → Merges: the picker's suggestions as you type (a combobox and listbox), each with its type
// and relation count so look-alikes can be told apart. Picking one adds it (the form's GET).
(() => {
  const form = document.querySelector("[data-merge-pick]");
  if (!form) return;
  const field = form.querySelector("#merge-add");
  const list = form.querySelector("#merge-suggest");
  const busy = form.querySelector("[data-busy]");
  const clear = form.querySelector("[data-clear]");
  const picked = new Set([...form.querySelectorAll("input[name='pick']")].map((i) => i.value));
  let active = -1;
  let timer = null;
  let asked = 0;
  const close = () => { list.hidden = true; field.setAttribute("aria-expanded", "false"); field.removeAttribute("aria-activedescendant"); active = -1; };
  const choose = (li) => { field.value = li.dataset.value; close(); form.requestSubmit(); };
  const status = document.querySelector("[data-suggest-status]");
  const say = (text) => { if (status) status.textContent = text; };
  const note = (text) => { const li = document.createElement("li"); li.className = "none"; li.setAttribute("role", "presentation"); li.textContent = text; say(text); return li; };
  const option = (b, i) => {
    const li = document.createElement("li");
    li.id = `merge-suggest-${i}`;
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", "false");
    li.dataset.value = b.name;
    const name = document.createElement("span");
    name.className = "combo-name";
    name.textContent = b.name;
    const meta = document.createElement("span");
    meta.className = "combo-meta";
    meta.textContent = `${b.type || "no type"} · ${b.degree.toLocaleString()} relation${b.degree === 1 ? "" : "s"}`;
    li.append(name, meta);
    return li;
  };
  const mark = (i) => {
    const items = [...list.querySelectorAll("li[data-value]")];
    if (!items.length) return;
    active = (i + items.length) % items.length;
    items.forEach((li, j) => li.setAttribute("aria-selected", String(j === active)));
    field.setAttribute("aria-activedescendant", items[active].id);
    items[active].scrollIntoView({ block: "nearest" });
  };
  const ask = async (q) => {
    const ticket = ++asked;
    busy.hidden = false;
    field.setAttribute("aria-busy", "true");
    let rows = null;
    try {
      const response = await fetch(`/stores/${encodeURIComponent(form.dataset.store)}/graph/merges/suggest?q=${encodeURIComponent(q)}`);
      if (response.ok) rows = await response.json();
    } catch { rows = null; }
    if (ticket !== asked) return;  // a newer question was asked meanwhile
    busy.hidden = true;
    field.removeAttribute("aria-busy");
    const fresh = (rows || []).filter((b) => !picked.has(b.name));
    if (rows === null) list.replaceChildren(note("Suggestions aren't available. Press Enter to add this name."));
    else if (!fresh.length) list.replaceChildren(note(rows.length ? "Every similar entity is already picked." : "No entity has a similar name."));
    else { list.replaceChildren(...fresh.map(option)); say(`${fresh.length} suggestion${fresh.length === 1 ? "" : "s"}. Use the arrow keys to choose.`); }
    list.hidden = false;
    field.setAttribute("aria-expanded", "true");
    active = -1;
  };
  clear.addEventListener("click", () => { field.value = ""; clear.hidden = true; asked++; busy.hidden = true; close(); field.focus(); });
  field.addEventListener("input", () => {
    clear.hidden = !field.value;
    clearTimeout(timer);
    const q = field.value.trim();
    if (!q) { asked++; busy.hidden = true; field.removeAttribute("aria-busy"); close(); return; }
    timer = setTimeout(() => ask(q), 200);
  });
  field.addEventListener("keydown", (e) => {
    if (list.hidden) return;
    if (e.key === "ArrowDown") { e.preventDefault(); mark(active + 1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); mark(active - 1); }
    else if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === "Enter" && active >= 0) { e.preventDefault(); choose(list.querySelectorAll("li[data-value]")[active]); }
  });
  list.addEventListener("mousedown", (e) => e.preventDefault());  // keep focus in the field
  list.addEventListener("click", (e) => { const li = e.target.closest("li[data-value]"); if (li) choose(li); });
  field.addEventListener("blur", () => setTimeout(close, 100));
  if (field.getAttribute("aria-invalid") !== "true" && new URLSearchParams(location.search).has("pick")) field.focus();  // ready for the next one
})();

// The review's Leave Out links keep the name chosen to stay.
document.addEventListener("change", (e) => {
  if (!e.target.matches?.("input[name='canonical']")) return;
  document.querySelectorAll("[data-leave-out]").forEach((a) => {
    const url = new URL(a.href);
    if (url.searchParams.getAll("pick").includes(e.target.value)) url.searchParams.set("keep", e.target.value);
    else url.searchParams.delete("keep");
    a.href = url.toString();
  });
});
