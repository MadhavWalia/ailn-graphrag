// The Ingest page (M3 step 3): the Files · Text switch, choosing files (picker, folder, drop),
// and uploading them to staging with progress; the server answers with the plan.
(() => {
  const root = document.querySelector("[data-ingest]");
  if (!root) return;

  // Files · Text: CSS shows the chosen panel; the URL keeps the choice (Back, refresh, links).
  root.addEventListener("change", (event) => {
    if (!event.target.matches("[data-mode]")) return;
    const url = new URL(location.href);
    url.searchParams.set("mode", event.target.value);
    history.replaceState(null, "", url);
  });

  const form = root.querySelector("[data-files-form]");
  const pickFiles = root.querySelector("[data-pick-files]");
  const pickFolder = root.querySelector("[data-pick-folder]");
  const rows = root.querySelector("[data-file-rows]");
  const list = root.querySelector("[data-file-list]");
  const summary = root.querySelector("[data-files-summary]");
  const plan = document.getElementById("files-plan");
  const progress = root.querySelector("[data-upload-progress]");
  const max = Number(root.dataset.uploadMax);
  const suffixes = new Set((root.querySelector(".suffixes")?.textContent || "").split(/,\s*/).filter(Boolean));
  let chosen = [];  // {file, path}

  const size = (n) => n < 1024 ? `${n} B` : n < 1 << 20 ? `${(n / 1024).toFixed(0)} KB` : `${(n / (1 << 20)).toFixed(1)} MB`;
  const suffix = (path) => { const m = /\.[^./]+$/.exec(path.toLowerCase()); return m ? m[0] : ""; };
  const readable = (path) => suffixes.has(suffix(path));
  const clearPlan = () => { if (plan.childElementCount) plan.replaceChildren(); };

  const render = () => {
    rows.replaceChildren();
    for (const [i, item] of chosen.entries()) {
      const tr = document.createElement("tr");
      const ok = readable(item.path);
      const cells = [
        ["Name", item.path],
        ["Type", ok ? (suffix(item.path).slice(1).toUpperCase() || "—") : `${suffix(item.path) || "No type"}: LightRAG can't read it`],
        ["Size", size(item.file.size)],
      ];
      for (const [label, text] of cells) {
        const td = document.createElement("td");
        td.dataset.label = label;
        td.textContent = text;
        if (label === "Size") td.className = "num";
        if (label === "Type" && !ok) td.className = "unreadable";
        tr.append(td);
      }
      const td = document.createElement("td");
      td.className = "menu-col";
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "icon-btn";
      remove.dataset.remove = String(i);
      remove.innerHTML = '<svg class="icon" aria-hidden="true"><use href="#i-close"/></svg>';
      remove.setAttribute("aria-label", `Remove ${item.path}`);
      td.append(remove);
      tr.append(td);
      rows.append(tr);
    }
    list.hidden = chosen.length === 0;
    const total = chosen.reduce((n, c) => n + c.file.size, 0);
    const unreadable = chosen.filter((c) => !readable(c.path)).length;
    summary.classList.toggle("chosen", chosen.length > 0);
    summary.textContent = chosen.length === 0 ? "No files chosen."
      : `${chosen.length.toLocaleString("en")} file${chosen.length === 1 ? "" : "s"}, ${size(total)}` +
        (unreadable ? `; ${unreadable} LightRAG can't read will be skipped.` : ".");
    clearPlan();
  };

  const add = (items) => {
    const seen = new Set(chosen.map((c) => c.path));
    for (const item of items) if (!seen.has(item.path)) { chosen.push(item); seen.add(item.path); }
    render();
  };
  const closeMenu = () => { const d = root.querySelector("details.split-more"); if (d) d.open = false; };

  root.querySelector("[data-choose-files]").addEventListener("click", () => pickFiles.click());
  root.querySelector("[data-choose-folder]").addEventListener("click", () => { closeMenu(); pickFolder.click(); });
  root.querySelector("[data-clear-files]").addEventListener("click", () => { closeMenu(); chosen = []; render(); summary.focus?.(); });
  pickFiles.addEventListener("change", () => { add([...pickFiles.files].map((file) => ({ file, path: file.name }))); pickFiles.value = ""; });
  pickFolder.addEventListener("change", () => {
    // A folder's files keep their path inside it, which names them (so a second upload updates them).
    add([...pickFolder.files].map((file) => ({ file, path: file.webkitRelativePath.split("/").slice(1).join("/") || file.name })));
    pickFolder.value = "";
  });
  rows.addEventListener("click", (event) => {
    const button = event.target.closest("[data-remove]");
    if (!button) return;
    chosen.splice(Number(button.dataset.remove), 1);
    render();
    (rows.querySelector("[data-remove]") || root.querySelector("[data-choose-files]")).focus();
  });

  // Drop files or a folder.
  const drop = root.querySelector("[data-drop]");
  const walk = (entry, prefix) => new Promise((resolve) => {
    if (entry.isFile) entry.file((file) => resolve([{ file, path: prefix + file.name }]), () => resolve([]));
    else if (entry.isDirectory) {
      const reader = entry.createReader();
      const all = [];
      const next = () => reader.readEntries(async (batch) => {
        if (!batch.length) { resolve((await Promise.all(all)).flat()); return; }
        for (const e of batch) all.push(walk(e, prefix + entry.name + "/"));
        next();
      }, () => resolve([]));
      next();
    } else resolve([]);
  });
  drop.addEventListener("dragover", (event) => { event.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", async (event) => {
    event.preventDefault();
    drop.classList.remove("over");
    const entries = [...event.dataTransfer.items].map((i) => i.webkitGetAsEntry?.()).filter(Boolean);
    if (entries.length) {
      // A dropped folder's own name is left out, as a chosen folder's.
      const found = await Promise.all(entries.map((e) => (e.isDirectory ? walk(e, "").then((items) => items.map((it) => ({ ...it, path: it.path.split("/").slice(1).join("/") }))) : walk(e, ""))));
      add(found.flat());
    } else add([...event.dataTransfer.files].map((file) => ({ file, path: file.name })));
  });

  // A change of the redaction policy makes the plan stale.
  form.addEventListener("change", (event) => { if (event.target.name === "redact") clearPlan(); });

  // Upload to staging, with progress; the answer is the plan (or what to fix).
  const say = (html) => { plan.innerHTML = html; htmx.process(plan); (plan.querySelector("[data-focus]") || plan).focus(); };
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const button = form.querySelector("[data-check-files]");
    if (button.getAttribute("aria-busy") === "true") return;
    if (!chosen.length) { say('<div class="notice critical" role="alert" tabindex="-1" data-focus><strong>Choose at least one file to ingest.</strong></div>'); return; }
    const total = chosen.reduce((n, c) => n + c.file.size, 0);
    if (total > max) {
      say(`<div class="notice critical" role="alert" tabindex="-1" data-focus><strong>That's ${size(total)}; upload at most ${size(max)} at a time.</strong><p>Choose fewer files, or ingest the folder from the command line: ailn-graphrag ingest FOLDER --store ${root.dataset.store}.</p></div>`);
      return;
    }
    const data = new FormData();
    for (const c of chosen) data.append("files", c.file, c.path);
    data.append("redact", form.querySelector('input[name="redact"]:checked')?.value || "");
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/stores/${encodeURIComponent(root.dataset.store)}/ingest/stage`);
    xhr.setRequestHeader("X-CSRF-Token", document.querySelector('meta[name="csrf-token"]').content);
    xhr.setRequestHeader("HX-Request", "true");
    const text = progress.querySelector("[data-upload-text]");
    const bar = progress.querySelector("[data-upload-bar]");
    progress.hidden = false;
    button.setAttribute("aria-busy", "true");
    button.setAttribute("aria-disabled", "true");
    xhr.upload.addEventListener("progress", (e) => {
      if (!e.lengthComputable) return;
      bar.value = Math.round((100 * e.loaded) / e.total);
      text.textContent = `${size(e.loaded)} of ${size(e.total)}`;
    });
    const done = () => { progress.hidden = true; button.removeAttribute("aria-busy"); button.removeAttribute("aria-disabled"); };
    xhr.addEventListener("load", () => {
      done();
      if (xhr.status === 200) say(xhr.responseText);
      else if (xhr.status === 413) say('<div class="notice critical" role="alert" tabindex="-1" data-focus><strong>The upload is too large.</strong><p>Upload at most 200 MB at a time.</p></div>');
      else if (xhr.getResponseHeader("HX-Retarget") === "#notices") { document.getElementById("notices").innerHTML = xhr.responseText; }
      else say('<div class="notice critical" role="alert" tabindex="-1" data-focus><strong>We couldn\'t upload the files.</strong><p>Reload the page and try again. If it keeps happening, check the server\'s log.</p></div>');
    });
    xhr.addEventListener("error", () => { done(); say('<div class="notice critical" role="alert" tabindex="-1" data-focus><strong>We couldn\'t reach the console\'s server.</strong><p>Check that ailn-graphrag serve is running, then try again.</p></div>'); });
    text.textContent = `0 of ${size(total)}`;
    bar.value = 0;
    xhr.send(data);
  });
})();
