// AILN GraphRAG console: the shell's behaviour. No framework; htmx does the requests.

// The CSRF token goes with every htmx request (LDR-0043, LDR-0047).
document.addEventListener("htmx:configRequest", (event) => {
  const token = document.querySelector('meta[name="csrf-token"]')?.content;
  if (token) event.detail.headers["X-CSRF-Token"] = token;
});

// Theme: System, Light or Dark (a DLS Segmented Control in the sidebar's foot), kept per browser.
(() => {
  const KEY = "ailn-theme";
  const root = document.documentElement;
  const control = document.querySelector("[data-theme-control]");
  if (!control) return;
  let saved = "system";
  try { saved = localStorage.getItem(KEY) || "system"; } catch (e) {}
  const radio = control.querySelector(`input[value="${saved}"]`);
  if (radio) radio.checked = true;
  control.hidden = false;
  control.addEventListener("change", (event) => {
    const value = event.target.value;
    if (value === "system") delete root.dataset.theme; else root.dataset.theme = value;
    try { if (value === "system") localStorage.removeItem(KEY); else localStorage.setItem(KEY, value); } catch (e) {}
  });
})();

// Phones: the menu button opens the navigation.
(() => {
  const rail = document.getElementById("rail");
  const toggle = document.querySelector("[data-menu]");
  toggle?.addEventListener("click", () => {
    const open = rail.classList.toggle("open");
    toggle.setAttribute("aria-expanded", String(open));
  });
})();

// Pop-overs built on <details> (the store switcher, menus, multi selects): one open at a time,
// closed by Escape (focus back on the trigger) or a click outside.
(() => {
  const SELECTOR = "details.switcher, details.menu-pop, details.ms, details.split-more";
  document.addEventListener("click", (event) => {
    document.querySelectorAll(`:is(${SELECTOR})[open]`).forEach((d) => { if (!d.contains(event.target)) d.open = false; });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    const open = event.target.closest?.(`:is(${SELECTOR})[open]`);
    if (open) { open.open = false; open.querySelector("summary").focus(); }
  });
  document.addEventListener("toggle", (event) => {
    const d = event.target;
    if (!d.matches?.(SELECTOR) || !d.open) return;
    document.querySelectorAll(`:is(${SELECTOR})[open]`).forEach((other) => { if (other !== d && !other.contains(d)) other.open = false; });
    if (placed(d)) place(d, true);
  }, true);

  // A menu inside a table (its card clips what overflows) or a pagination choice is placed against
  // its button in the window: below, or above when there isn't room; never off screen.
  const placed = (d) => d.matches("details.menu-pop") && (d.matches("[data-pick]") || d.closest(".table-wrap"));
  const place = (d, centre = false) => {
    const menu = d.querySelector(":scope > .menu");
    if (!menu) return;
    const r = d.querySelector("summary").getBoundingClientRect();
    Object.assign(menu.style, { position: "fixed", top: "auto", bottom: "auto", right: "auto", maxHeight: "", minWidth: d.matches("[data-pick]") ? `${r.width}px` : "" });
    const below = innerHeight - r.bottom - 8;
    const above = r.top - 8;
    const up = menu.scrollHeight > below && above > below;
    menu.style.maxHeight = `${Math.max(132, (up ? above : below) - 4)}px`;
    if (up) menu.style.bottom = `${innerHeight - r.top + 4}px`;
    else menu.style.top = `${r.bottom + 4}px`;
    const w = menu.offsetWidth;
    const left = d.matches("[data-pick]") ? r.left : r.right - w;
    menu.style.left = `${Math.min(Math.max(8, left), innerWidth - w - 8)}px`;
    const current = menu.querySelector("[aria-current]");
    if (centre && current) menu.scrollTop = current.offsetTop - (menu.clientHeight - current.offsetHeight) / 2;
  };
  // A placed menu follows its button as the page scrolls or the window resizes, and closes once
  // the button has left the window. Scrolling inside the menu itself changes nothing.
  const follow = (event) => {
    document.querySelectorAll("details.menu-pop[open]").forEach((d) => {
      if (!placed(d) || (event.target instanceof Node && d.contains(event.target))) return;
      const r = d.querySelector("summary").getBoundingClientRect();
      if (r.bottom < 0 || r.top > innerHeight) d.open = false;
      else place(d);
    });
  };
  addEventListener("scroll", follow, { capture: true, passive: true });
  addEventListener("resize", follow);

  // Pagination choices by keyboard: Down or Up on the field opens it at the current option; the
  // arrows, Home and End move through the options; Enter follows the link; Escape closes (above).
  document.addEventListener("keydown", (event) => {
    const d = event.target.closest?.("details[data-pick]");
    if (!d || !["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const items = [...d.querySelectorAll(".pick-menu a")];
    if (event.target.matches("summary")) {
      d.open = true;
      place(d, true);
      (d.querySelector("[aria-current]") || items[0]).focus({ preventScroll: true });
      return;
    }
    const i = items.indexOf(event.target);
    const next = { ArrowDown: Math.min(i + 1, items.length - 1), ArrowUp: Math.max(i - 1, 0), Home: 0, End: items.length - 1 }[event.key];
    items[next].focus({ preventScroll: true });
    items[next].scrollIntoView({ block: "nearest" });
  });
})();

// Notifications: dismiss; and errors from htmx requests are shown in the page's notification area.
(() => {
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-dismiss]");
    if (button) button.closest(".notice")?.remove();
  });
  const region = () => document.getElementById("notices");
  const say = (tone, heading, message) => {
    const box = region();
    if (!box) return;
    box.replaceChildren();
    const div = document.createElement("div");
    div.className = `notice ${tone}`;
    if (tone === "critical") div.setAttribute("role", "alert");
    const strong = document.createElement("strong");
    strong.textContent = heading;
    const p = document.createElement("p");
    p.textContent = message;
    div.append(strong, p);
    box.append(div);
    box.scrollIntoView({ block: "nearest" });
  };
  document.addEventListener("htmx:beforeSwap", (event) => {
    const xhr = event.detail.xhr;
    if (xhr.status < 400) return;
    if (xhr.getResponseHeader("HX-Retarget")) { event.detail.shouldSwap = true; event.detail.isError = false; return; }
    event.detail.shouldSwap = false;
    let code = "";
    try { code = JSON.parse(xhr.responseText).error.code; } catch (e) {}
    if (code === "csrf_required") say("critical", "Your session expired.", "Reload the page and try again.");
    else say("critical", "We couldn't complete that.", "Reload the page and try again. If it keeps happening, check the server's log.");
  });
  document.addEventListener("htmx:sendError", () => {
    say("critical", "We couldn't reach the console's server.", "Check that ailn-graphrag serve is running, then try again.");
  });
})();

// Buttons that send a request show the DLS Loading state and can't send twice.
(() => {
  const busy = (button, on) => {
    if (!button) return;
    if (on) { button.setAttribute("aria-busy", "true"); button.setAttribute("aria-disabled", "true"); }
    else { button.removeAttribute("aria-busy"); button.removeAttribute("aria-disabled"); }
  };
  document.addEventListener("click", (event) => {
    const button = event.target.closest('button[aria-disabled="true"], a[aria-disabled="true"]');
    if (button) { event.preventDefault(); event.stopImmediatePropagation(); }
  }, true);
  document.addEventListener("htmx:beforeRequest", (event) => {
    const source = event.detail.requestConfig?.triggeringEvent?.submitter || event.detail.elt;
    if (source?.matches?.("button")) busy(source, true);
  });
  document.addEventListener("htmx:afterRequest", (event) => {
    const source = event.detail.requestConfig?.triggeringEvent?.submitter || event.detail.elt;
    if (source?.matches?.("button")) busy(source, false);
  });
  addEventListener("pageshow", (event) => {
    if (event.persisted) document.querySelectorAll('button[aria-busy="true"]').forEach((b) => busy(b, false));
  });
})();

// Dialogs fetched by htmx (data-auto-open) open as modals; Cancel closes them; on close they are
// removed and focus goes back to what opened them (the row's menu button).
(() => {
  let trigger = null;
  document.addEventListener("htmx:beforeRequest", (event) => {
    if (event.detail.target?.id === "dialog-slot") trigger = event.detail.elt.closest("details")?.querySelector("summary") || event.detail.elt;
    const menu = event.detail.elt.closest?.("details.menu-pop");
    if (menu) menu.open = false;
  });
  const open = (dialog) => {
    if (dialog.open) return;
    dialog.showModal();
    (dialog.querySelector("[data-focus]") || dialog.querySelector("input, button"))?.focus();
    dialog.addEventListener("close", () => {
      dialog.remove();
      if (trigger?.isConnected) trigger.focus();
    }, { once: true });
  };
  document.addEventListener("htmx:afterSettle", () => document.querySelectorAll("dialog[data-auto-open]").forEach(open));
  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-close-dialog]")) event.target.closest("dialog")?.close();
  });
})();

// After htmx puts new content in (a form sent back with errors, a plan), focus what it marks.
document.addEventListener("htmx:afterSettle", (event) => {
  let root = event.detail.target;
  if (root?.closest?.("dialog")) return;
  if (!root?.isConnected) root = document.querySelector("main");
  const target = root?.matches?.("[data-focus]") ? root : root?.querySelector?.("[data-focus]:not(dialog [data-focus])");
  if (target) {
    target.focus({ preventScroll: false });
    if (target.tagName === "SUMMARY") target.removeAttribute("data-focus");  // a batch of chunks: focus it once
  }
});

// A live run's connection: say so when it drops; htmx's SSE extension reconnects by itself.
(() => {
  let shown = false;
  const region = () => document.getElementById("notices");
  document.addEventListener("htmx:sseError", () => {
    if (shown || !region()) return;
    shown = true;
    const div = document.createElement("div");
    div.className = "notice";
    div.dataset.reconnecting = "";
    div.innerHTML = "<strong>Lost the connection to the server.</strong><p>Reconnecting… The run keeps going.</p>";
    region().append(div);
  });
  document.addEventListener("htmx:sseOpen", () => {
    shown = false;
    document.querySelectorAll("[data-reconnecting]").forEach((n) => n.remove());
  });
})();

// Confirmation dialogs: a button with data-open-dialog opens its <dialog>; focus returns on close.
(() => {
  document.addEventListener("click", (event) => {
    const opener = event.target.closest("[data-open-dialog]");
    if (!opener) return;
    const dialog = document.getElementById(opener.dataset.openDialog);
    if (!dialog) return;
    dialog.showModal();
    dialog.querySelector("[data-focus]")?.focus();  // a destructive dialog opens on Cancel
    dialog.addEventListener("close", () => opener.focus(), { once: true });
  });
})();

// A run that ends while its page is open: the tab title stops saying it is running.
// (The SSE extension swaps with htmx.swap, which fires htmx:sseMessage on the element, not afterSwap.)
document.addEventListener("htmx:sseMessage", (event) => {
  const target = event.target;
  if (target?.id === "run-log") { follow(target); return; }
  if (target?.id !== "run-status" || target.querySelector(".pill.running")) return;
  document.title = document.title.replace(/^\(\d+ running\) /, "");
  document.querySelector("[data-cancel-run]")?.closest(".actions")?.remove();  // nothing left to cancel
  const log = document.getElementById("run-log");
  if (log) log.dataset.finished = "true";
});

// A live log follows its end, unless the reader scrolled up to read.
const follow = (log) => {
  if (log.dataset.reading !== "true") log.scrollTop = log.scrollHeight;
};
document.addEventListener("scroll", (event) => {
  const log = event.target;
  if (log?.id !== "run-log") return;
  log.dataset.reading = String(log.scrollHeight - log.scrollTop - log.clientHeight > 40);
}, true);
document.querySelectorAll("#run-log").forEach(follow);

// Filter forms apply on change.
document.addEventListener("change", (event) => {
  const form = event.target.closest?.("form[data-auto-submit]");
  if (form) form.requestSubmit();
});

// DLS Multi Select: the field says what is chosen; the choice applies when the panel closes.
(() => {
  const label = (ms) => {
    const chosen = [...ms.querySelectorAll("input:checked")];
    const out = ms.querySelector("[data-ms-value]");
    if (!out) return;
    out.textContent = chosen.length === 0 ? (ms.dataset.none || "Any")
      : chosen.length === 1 ? optionText(chosen[0])
      : `${chosen.length} selected`;
  };
  const optionText = (input) => {
    const copy = input.closest("label").cloneNode(true);
    copy.querySelectorAll("input, .muted").forEach((n) => n.remove());
    return copy.textContent.trim() || input.value;
  };
  const state = (ms) => [...ms.querySelectorAll("input:checked")].map((i) => i.value).join(",");
  document.addEventListener("change", (event) => {
    const ms = event.target.closest?.("details[data-ms]");
    if (ms) label(ms);
  });
  document.addEventListener("toggle", (event) => {
    const ms = event.target;
    if (!ms.matches?.("details[data-ms]")) return;
    if (ms.open) { ms.dataset.was = state(ms); return; }
    if (ms.dataset.was !== state(ms)) ms.closest("form")?.dispatchEvent(new Event("ms-apply"));
  }, true);
})();

// Selecting documents: "Select all on this page", the count, and the batch actions (aria-disabled
// until something is selected, DLS Data Table).
(() => {
  const update = (form) => {
    const boxes = [...form.querySelectorAll('input[name="ids"]')];
    const picked = boxes.filter((b) => b.checked).length;
    const all = form.querySelector("[data-select-page]");
    if (all) { all.checked = picked > 0 && picked === boxes.length; all.indeterminate = picked > 0 && picked < boxes.length; }
    const count = form.querySelector("[data-selected-count]");
    if (count) count.textContent = `${picked} selected`;
    form.querySelectorAll("[data-needs-selection]").forEach((b) => b.setAttribute("aria-disabled", String(picked === 0)));
  };
  document.addEventListener("change", (event) => {
    const form = event.target.closest?.("form[data-select]");
    if (!form) return;
    if (event.target.matches("[data-select-page]")) form.querySelectorAll('input[name="ids"]').forEach((b) => { b.checked = event.target.checked; });
    update(form);
  });
  const all = () => document.querySelectorAll("form[data-select]").forEach(update);
  all();
  document.addEventListener("htmx:afterSettle", all);
})();

// Navigational tabs that scroll sideways on a phone: the current tab is scrolled into view.
for (const current of document.querySelectorAll(".filters.tabs a[aria-current]")) {
  const bar = current.parentElement;
  if (bar.scrollWidth > bar.clientWidth) bar.scrollLeft = current.offsetLeft - bar.offsetLeft - 16;
}
