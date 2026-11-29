// DLS Date Range Picker (date1-4), for Runs' "Started between": two typed fields (YYYY-MM-DD) and a
// calendar pop-over drawn here, never the platform's picker. In the calendar the first day chosen
// is the start and the second the end; arrow keys move by day and week, Page Up and Down by month,
// Enter or Space chooses, Escape closes and returns to the button.
(() => {
  const box = document.querySelector("[data-date-range]");
  if (!box) return;
  const from = box.querySelector("#dr-from");
  const to = box.querySelector("#dr-to");
  const open = box.querySelector("[data-calendar-open]");
  const cal = box.querySelector("[data-calendar]");
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const parse = (t) => (/^\d{4}-\d{2}-\d{2}$/.test(t) && !Number.isNaN(Date.parse(`${t}T00:00`)) ? new Date(`${t}T00:00`) : null);
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  let shown = null;    // first day of the month on show
  let active = null;   // the focused day
  let picking = "from";

  const render = () => {
    const start = parse(from.value);
    const end = parse(to.value);
    const first = new Date(shown.getFullYear(), shown.getMonth(), 1);
    const lead = (first.getDay() + 6) % 7;  // weeks start on Monday
    const days = new Date(shown.getFullYear(), shown.getMonth() + 1, 0).getDate();
    const today = new Date().toISOString().slice(0, 10);  // the UTC day: runs are filtered and shown in UTC
    let html = `<div class="cal-head"><button type="button" class="icon-btn" data-cal-step="-1" aria-label="Previous month"><svg class="icon" aria-hidden="true"><use href="#i-prev"/></svg></button>
      <h2 class="cal-title" id="cal-title" aria-live="polite">${MONTHS[shown.getMonth()]} ${shown.getFullYear()}</h2>
      <button type="button" class="icon-btn" data-cal-step="1" aria-label="Next month"><svg class="icon" aria-hidden="true"><use href="#i-next"/></svg></button></div>
      <p class="help cal-help">${picking === "from" ? "Choose the start date." : "Choose the end date."}</p>
      <table class="cal-grid" role="grid" aria-labelledby="cal-title"><thead><tr>${["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"].map((d, i) => `<th scope="col" abbr="${["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][i]}">${d}</th>`).join("")}</tr></thead><tbody><tr>`;
    for (let i = 0; i < lead; i++) html += "<td></td>";
    for (let d = 1; d <= days; d++) {
      const day = new Date(shown.getFullYear(), shown.getMonth(), d);
      const key = iso(day);
      const inRange = start && end && day >= start && day <= end;
      const edge = (start && key === iso(start)) || (end && key === iso(end));
      const label = `${d} ${MONTHS[day.getMonth()]} ${day.getFullYear()}${edge ? ", chosen" : ""}${key === today ? ", today" : ""}`;
      html += `<td><button type="button" data-day="${key}" tabindex="${active && key === iso(active) ? 0 : -1}" aria-label="${label}"${edge ? ' aria-pressed="true"' : ""} class="${inRange ? "in-range" : ""}${edge ? " edge" : ""}${key === today ? " today" : ""}">${d}</button></td>`;
      if ((lead + d) % 7 === 0 && d < days) html += "</tr><tr>";
    }
    html += "</tr></tbody></table>";
    cal.innerHTML = html;
  };
  const focusActive = () => cal.querySelector(`[data-day="${iso(active)}"]`)?.focus();
  const show = () => {
    picking = "from";
    active = parse(from.value) || parse(to.value) || parse(new Date().toISOString().slice(0, 10));  // UTC today
    shown = new Date(active.getFullYear(), active.getMonth(), 1);
    cal.hidden = false;
    open.setAttribute("aria-expanded", "true");
    render();
    focusActive();
  };
  const hide = (refocus = true) => {
    cal.hidden = true;
    open.setAttribute("aria-expanded", "false");
    if (refocus) open.focus();
  };
  const move = (days, months = 0) => {
    active = new Date(active.getFullYear(), active.getMonth() + months, active.getDate() + days);
    shown = new Date(active.getFullYear(), active.getMonth(), 1);
    render();
    focusActive();
  };
  const choose = (key) => {
    if (picking === "from") {
      from.value = key;
      if (parse(to.value) && parse(to.value) < parse(key)) to.value = "";
      picking = "to";
      active = parse(key);
      render();
      focusActive();
    } else {
      if (parse(key) < parse(from.value)) { to.value = from.value; from.value = key; } else to.value = key;
      hide();
    }
  };
  open.addEventListener("click", () => (cal.hidden ? show() : hide()));
  cal.addEventListener("click", (e) => {
    const step = e.target.closest("[data-cal-step]");
    if (step) { move(0, Number(step.dataset.calStep)); return; }
    const day = e.target.closest("[data-day]");
    if (day) choose(day.dataset.day);
  });
  cal.addEventListener("keydown", (e) => {
    const map = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [-7, 0], ArrowDown: [7, 0], PageUp: [0, -1], PageDown: [0, 1] };
    if (e.key === "Escape") { e.preventDefault(); hide(); return; }
    if (!e.target.closest("[data-day]")) return;
    if (map[e.key]) { e.preventDefault(); move(...map[e.key]); }
    else if (e.key === "Home") { e.preventDefault(); move(-((active.getDay() + 6) % 7)); }
    else if (e.key === "End") { e.preventDefault(); move(6 - ((active.getDay() + 6) % 7)); }
  });
  // A click outside closes it (a day the calendar just redrew is detached: that isn't outside).
  document.addEventListener("click", (e) => { if (!cal.hidden && e.target.isConnected && !box.contains(e.target)) hide(false); });
})();
