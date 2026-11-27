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
  }, true);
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

// Confirmation dialogs: a button with data-open-dialog opens its <dialog>; focus returns on close.
(() => {
  document.addEventListener("click", (event) => {
    const opener = event.target.closest("[data-open-dialog]");
    if (!opener) return;
    const dialog = document.getElementById(opener.dataset.openDialog);
    if (!dialog) return;
    dialog.showModal();
    dialog.addEventListener("close", () => opener.focus(), { once: true });
  });
})();
