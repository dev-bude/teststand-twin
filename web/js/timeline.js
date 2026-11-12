// Step timeline: handling stages and test steps as chips coloured by result (colour only for
// abnormal: FAIL/ERROR red; PASS is a thin green outline). Clicking a chip opens the step
// details: every measurement as a bar against its limits, duration, error, link to the log.

const STAGES_BEFORE = [["LOADING", "load"], ["SCANNING", "scan"]];
const STAGES_AFTER = [["UNLOADING", "unload"]];

export class Timeline {
  constructor(el, detailsEl, { onFilterLog, onSelectStep } = {}) {
    this.el = el;
    this.details = detailsEl;
    this.onFilterLog = onFilterLog;
    this.onSelectStep = onSelectStep;
    this.chips = new Map();
    this.results = new Map();   // step_id -> step end event
    this.limits = {};
    this.open = null;
    detailsEl.addEventListener("click", (e) => {
      if (e.target.closest(".close")) this.close();
      const f = e.target.closest("[data-filter]");
      if (f) this.onFilterLog?.(f.dataset.filter);
    });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") this.close(); });
  }

  setSteps(steps, limits = {}) {
    this.limits = limits;
    this.chips.clear();
    const make = (key, label, cls = "") => {
      const c = document.createElement("span");
      c.className = `chip ${cls}`;
      c.textContent = label;
      c.dataset.key = key;
      c.addEventListener("click", () => this.toggle(key));
      this.chips.set(key, c);
      return c;
    };
    this.el.replaceChildren(
      ...STAGES_BEFORE.map(([k, l]) => make(k, l, "stage")),
      ...steps.map((s) => make(s, s)),
      ...STAGES_AFTER.map(([k, l]) => make(k, l, "stage")),
    );
  }

  reset() {
    this.results.clear();
    for (const c of this.chips.values()) {
      c.className = c.className.split(" ").filter((x) => x === "chip" || x === "stage").join(" ");
      c.title = "";
    }
    if (this.open) this.renderDetails(this.open);
  }

  stage(state) {
    const order = ["LOADING", "SCANNING", "TESTING", "UNLOADING", "DONE"];
    const idx = order.indexOf(state);
    for (const [key] of [...STAGES_BEFORE, ...STAGES_AFTER]) {
      const c = this.chips.get(key);
      if (!c) continue;
      const k = order.indexOf(key);
      c.classList.toggle("running", k === idx);
      c.classList.toggle("PASS", idx > k && idx !== -1);
    }
    if (state === "ERROR" || state === "ABORTED") {
      for (const c of this.chips.values()) {
        if (c.classList.contains("running")) {
          c.classList.remove("running");
          c.classList.add(state);
        }
      }
    }
  }

  stepStart(id) {
    this.chips.get(id)?.classList.add("running");
  }

  stepEnd(ev) {
    this.results.set(ev.step_id, ev);
    const c = this.chips.get(ev.step_id);
    if (!c) return;
    c.classList.remove("running", "PASS", "FAIL", "ERROR", "SKIPPED", "INFO");
    c.classList.add(ev.verdict);
    c.title = `${ev.step_id}: ${ev.verdict} — click for details`;
    if (this.open === ev.step_id) this.renderDetails(ev.step_id);
  }

  highlight(stepId) {
    for (const c of this.chips.values()) c.classList.toggle("highlight", c.dataset.key === stepId);
  }

  toggle(key) {
    if (this.open === key) return this.close();
    this.open = key;
    for (const c of this.chips.values()) c.classList.toggle("open", c.dataset.key === key);
    this.renderDetails(key);
    this.onSelectStep?.(key);
  }

  close() {
    this.open = null;
    this.details.classList.add("hidden");
    for (const c of this.chips.values()) c.classList.remove("open");
  }

  renderDetails(key) {
    const ev = this.results.get(key);
    const lim = this.limits[key] ?? {};
    const stage = STAGES_BEFORE.concat(STAGES_AFTER).some(([k]) => k === key);
    let body;
    if (stage) {
      body = `<p class="muted">Handling stage. Its commands are in the protocol log (ROBOT1, FIXTURE1, SCAN1).</p>`;
    } else if (!ev) {
      const planned = Object.entries(lim).map(([n, l]) => `<tr><td>${n}</td><td class="num">—</td>` +
        `<td class="num">${l.lo ?? ""}</td><td class="num">${l.hi ?? ""}</td><td></td><td class="muted">not run yet</td></tr>`);
      body = planned.length ? table(planned) : `<p class="muted">Not run yet. No limits: informational step.</p>`;
    } else {
      const rows = (ev.measurements ?? []).map((m) => `<tr><td>${m.name}</td>` +
        `<td class="num">${fmt(m.value)} ${m.unit}</td><td class="num">${m.lo ?? ""}</td><td class="num">${m.hi ?? ""}</td>` +
        `<td>${limitBar(m)}</td><td><b class="${m.verdict === "FAIL" ? "fail" : ""}">${m.verdict}</b></td></tr>`);
      body = (ev.error ? `<p style="color:var(--alarm)"><b>Error:</b> ${esc(ev.error)}</p>` : "") +
        (rows.length ? table(rows) : `<p class="muted">No measurements.</p>`);
    }
    const head = ev ? `${ev.verdict} · ${ev.duration_ms} ms wall${ev.attempt > 1 ? ` · attempt ${ev.attempt}` : ""}` : "";
    this.details.innerHTML = `<h4>${key}<span class="muted">${head}</span>` +
      `<button data-filter="${stage ? "" : key}">show in log</button><span class="close" title="close (Esc)">✕</span></h4>${body}`;
    this.details.classList.remove("hidden");
  }
}

function table(rows) {
  return `<table><thead><tr><th>measurement</th><th class="num">value</th><th class="num">lo</th>` +
    `<th class="num">hi</th><th>within limits</th><th>verdict</th></tr></thead><tbody>${rows.join("")}</tbody></table>`;
}

function limitBar(m) {
  if (m.lo == null && m.hi == null) return "";
  const a = m.lo ?? Math.min(0, m.value), b = m.hi ?? Math.max(0, m.value);
  const span = b - a || 1;
  const vmin = Math.min(a, m.value) - 0.15 * span, vmax = Math.max(b, m.value) + 0.15 * span;
  const pct = (x) => (100 * (x - vmin)) / (vmax - vmin);
  return `<div class="lbar"><div class="band" style="left:${pct(a)}%;width:${pct(b) - pct(a)}%"></div>` +
    `<div class="mark ${m.verdict}" style="left:${pct(m.value)}%"></div></div>`;
}

function fmt(v) {
  return Math.abs(v) >= 1000 || (Math.abs(v) < 0.01 && v !== 0) ? v.toExponential(3) : v.toFixed(3);
}

function esc(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
}
