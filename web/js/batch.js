// Batch view: start a Monte Carlo batch, follow its progress, and read the result —
// yield (hero tile), failure Pareto (sorted bars, direct labels), one histogram per limited
// measurement with its limits and process capability, and the same numbers as a table.
// Charts follow the dataviz rules: one series per chart (no legend, the title names it), thin
// bars with a 2 px gap and rounded data-ends on the baseline, recessive axes, hover tooltips,
// text in text colours, status (out of limits, Cpk) always with a label, never colour alone.

import { css, onThemeChange } from "./theme.js";

const $ = (sel, root = document) => root.querySelector(sel);

export class BatchView {
  constructor(root, api) {
    this.root = root;
    this.api = api;
    this.stats = null;
    this.batchId = null;
    root.innerHTML = `
      <div class="batch-bar panel">
        <div class="panel-title">Monte Carlo batch <span class="hint muted">parallel LOCKSTEP simulators · part parameters drawn per unit</span></div>
        <div class="batch-controls">
          <label>units <input id="b-units" type="number" min="1" max="5000" value="200"></label>
          <label>seed <input id="b-seed" type="number" min="0" value="1"></label>
          <label>workers <select id="b-workers"><option>1</option><option>2</option><option selected>4</option><option>8</option></select></label>
          <label class="check"><input id="b-log" type="checkbox" checked> store protocol log</label>
          <button id="b-start" class="primary">Start batch</button>
          <button id="b-stop" class="danger">Stop</button>
          <select id="b-list" title="stored batches"></select>
        </div>
        <div class="progress"><div class="fill"></div><span class="text mono">no batch yet</span></div>
      </div>
      <div class="batch-body">
        <div class="tiles"></div>
        <div class="batch-main">
          <section class="panel pareto"><div class="panel-title">Failure Pareto <span class="hint muted">units per cause</span></div><div class="pareto-list"></div></section>
          <section class="panel hists"><div class="panel-title">Measurements <span class="hint muted">histogram per limited measurement · dashed = limits · line = mean</span>
            <button id="b-table" class="mini">table view</button></div>
            <div class="hist-grid"></div><div class="stats-table hidden"></div></section>
        </div>
      </div>
      <div class="tooltip hidden"></div>`;
    this.tooltip = $(".tooltip", root);
    $("#b-start", root).addEventListener("click", () => this.start());
    $("#b-stop", root).addEventListener("click", () => this.api("/api/batch/stop", {}).catch(() => {}));
    $("#b-list", root).addEventListener("change", (e) => { if (e.target.value) this.load(Number(e.target.value)); });
    $("#b-table", root).addEventListener("click", () => {
      const t = $(".stats-table", root), g = $(".hist-grid", root);
      const showTable = t.classList.contains("hidden");
      t.classList.toggle("hidden", !showTable);
      g.classList.toggle("hidden", showTable);
      $("#b-table", root).textContent = showTable ? "chart view" : "table view";
    });
    onThemeChange(() => this.render());
    new ResizeObserver(() => this.drawHists()).observe($(".hist-grid", root));
  }

  async show() {
    await this.refreshList();
    if (this.batchId == null) {
      const first = $("#b-list", this.root).options[1];
      if (first) await this.load(Number(first.value));
    }
  }

  async refreshList() {
    const list = await this.api("/api/batches").catch(() => []);
    const sel = $("#b-list", this.root);
    sel.replaceChildren(new Option("— stored batches —", ""), ...list.map((b) =>
      new Option(`#${b.id} · ${b.units} units · seed ${b.seed} · ${b.done ? Math.round((100 * (b.passed ?? 0)) / b.done) : 0} % yield${b.finished_at ? "" : " (running)"}`, b.id)));
    if (this.batchId != null) sel.value = String(this.batchId);
  }

  async start() {
    const body = {
      units: Number($("#b-units", this.root).value), seed: Number($("#b-seed", this.root).value),
      workers: Number($("#b-workers", this.root).value), store_log: $("#b-log", this.root).checked,
    };
    await this.api("/api/batch", body).catch(() => {});
  }

  progress(ev) {
    const pct = ev.total ? (100 * ev.done) / ev.total : 0;
    $(".progress .fill", this.root).style.width = `${pct}%`;
    $(".progress .text", this.root).textContent =
      `batch #${ev.batch_id}: ${ev.done}/${ev.total} units · pass ${ev.passed} · fail ${ev.failed} · error ${ev.errors}` +
      ` · yield ${ev.yield_pct.toFixed(1)} %${ev.finished ? " · finished" : ""}`;
    if (ev.done === 0 || ev.finished || ev.done % Math.max(1, Math.floor(ev.total / 10)) === 0) {
      this.batchId = ev.batch_id;
      this.load(ev.batch_id, false);
      if (ev.finished || ev.done === 0) this.refreshList();
    }
  }

  async load(id, updateList = true) {
    this.batchId = id;
    this.stats = await this.api(`/api/batches/${id}/stats`).catch(() => null);
    if (updateList) $("#b-list", this.root).value = String(id);
    this.render();
  }

  // ---- rendering -------------------------------------------------------------------------------

  render() {
    const s = this.stats;
    if (!s) return;
    const tiles = [
      ["Yield", `${s.yield_pct.toFixed(1)} %`, "first pass", "hero"],
      ["Units", s.units, "tested"],
      ["Pass", s.passed, "units"],
      ["Fail", s.failed, "measured out of limits"],
      ["Error", s.errors, "could not be tested"],
    ];
    $(".tiles", this.root).innerHTML = tiles.map(([k, v, sub, cls]) =>
      `<div class="tile ${cls ?? ""}"><div class="k">${k}</div><div class="v">${v}</div><div class="sub muted">${sub}</div></div>`).join("");

    const max = Math.max(1, ...s.pareto.map((p) => p.count));
    $(".pareto-list", this.root).innerHTML = s.pareto.length ? s.pareto.map((p) =>
      `<div class="p-row" title="${p.cause}: ${p.count} unit(s)"><span class="p-label">${p.cause}</span>` +
      `<span class="p-bar"><i style="width:${(100 * p.count) / max}%"></i></span><span class="p-n">${p.count}</span></div>`).join("")
      : `<p class="muted">No failures.</p>`;

    const limited = s.measurements.filter((m) => m.lo != null || m.hi != null);
    $(".hist-grid", this.root).innerHTML = limited.map((m, i) => {
      const cap = capLabel(m.capability.cpk);
      return `<div class="hist-card"><div class="h-head"><b>${m.step_id}.${m.name}</b> <span class="muted">[${m.unit}]</span></div>` +
        `<div class="h-stats">n ${m.n} · mean ${fmt(m.mean)} · σ ${fmt(m.std)}${m.fails ? ` · <span class="bad">✗ ${m.fails} out of limits</span>` : ""}</div>` +
        `<div class="h-cap ${cap.cls}">${cap.icon} Cpk ${cpkText(m.capability.cpk)} · ${cap.text}</div>` +
        `<canvas data-i="${i}"></canvas></div>`;
    }).join("");
    this.limited = limited;
    for (const c of this.root.querySelectorAll(".hist-card canvas")) {
      c.addEventListener("mousemove", (e) => this.hover(e, c));
      c.addEventListener("mouseleave", () => this.tooltip.classList.add("hidden"));
    }
    this.drawHists();

    $(".stats-table", this.root).innerHTML = `<table><thead><tr><th>measurement</th><th>unit</th><th class="num">n</th>` +
      `<th class="num">mean</th><th class="num">σ</th><th class="num">min</th><th class="num">max</th><th class="num">lo</th>` +
      `<th class="num">hi</th><th class="num">Cp</th><th class="num">Cpk</th><th class="num">out of limits</th></tr></thead><tbody>` +
      s.measurements.map((m) => `<tr><td>${m.step_id}.${m.name}</td><td>${m.unit}</td><td class="num">${m.n}</td>` +
        `<td class="num">${fmt(m.mean)}</td><td class="num">${fmt(m.std)}</td><td class="num">${fmt(m.min)}</td>` +
        `<td class="num">${fmt(m.max)}</td><td class="num">${m.lo ?? ""}</td><td class="num">${m.hi ?? ""}</td>` +
        `<td class="num">${m.capability.cp == null ? "" : m.capability.cp.toFixed(2)}</td>` +
        `<td class="num">${m.capability.cpk == null ? "" : m.capability.cpk.toFixed(2)}</td><td class="num">${m.fails}</td></tr>`).join("") +
      `</tbody></table>`;
  }

  drawHists() {
    if (!this.limited) return;
    const C = { bar: css("--sig-a"), bad: css("--alarm"), lim: css("--warn"), ink: css("--muted"), line: css("--line"), fg: css("--fg"), surf: css("--panel-2") };
    for (const canvas of this.root.querySelectorAll(".hist-card canvas")) {
      const m = this.limited[Number(canvas.dataset.i)];
      drawHistogram(canvas, m, C);
    }
  }

  hover(e, canvas) {
    const m = this.limited[Number(canvas.dataset.i)];
    const geo = canvas._geo;
    if (!geo) return;
    const r = canvas.getBoundingClientRect();
    const x = e.clientX - r.left;
    const k = Math.floor((x - geo.left) / geo.bw);
    const { edges, counts } = m.histogram;
    if (k < 0 || k >= counts.length) return this.tooltip.classList.add("hidden");
    const a = edges[k], b = edges[k + 1];
    const out = (m.lo != null && b <= m.lo) || (m.hi != null && a >= m.hi);
    this.tooltip.innerHTML = `<b>${fmt(a)} … ${fmt(b)} ${m.unit}</b><br>${counts[k]} unit(s) · ${(100 * counts[k] / m.n).toFixed(1)} %` +
      (out ? `<br><span class="bad">✗ outside limits</span>` : "");
    this.tooltip.classList.remove("hidden");
    const rootBox = this.root.getBoundingClientRect();
    this.tooltip.style.left = `${e.clientX - rootBox.left + 12}px`;
    this.tooltip.style.top = `${e.clientY - rootBox.top + 12}px`;
  }
}

function drawHistogram(canvas, m, C) {
  const dpr = devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const { edges, counts } = m.histogram;
  if (!counts.length) return;
  const left = 30, right = 8, top = 16, bottom = 20;
  const pw = w - left - right, ph = h - top - bottom;
  const x0 = edges[0], x1 = edges[edges.length - 1];
  const X = (v) => left + ((v - x0) / (x1 - x0)) * pw;
  const cmax = Math.max(...counts, 1);
  const Y = (c) => top + ph - (c / cmax) * ph;
  const bw = pw / counts.length;
  canvas._geo = { left, bw };
  // recessive grid + y ticks
  ctx.strokeStyle = C.line;
  ctx.lineWidth = 1;
  ctx.fillStyle = C.ink;
  ctx.font = "10px system-ui";
  ctx.textAlign = "right";
  for (const c of [0, Math.ceil(cmax / 2), cmax]) {
    const y = Math.round(Y(c)) + 0.5;
    ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(left + pw, y); ctx.stroke();
    ctx.fillText(String(c), left - 4, y + 3);
  }
  // bars: 2 px gap, 4 px rounded data-end anchored on the baseline
  counts.forEach((c, k) => {
    if (!c) return;
    const a = edges[k], b = edges[k + 1];
    const out = (m.lo != null && b <= m.lo) || (m.hi != null && a >= m.hi);
    const x = left + k * bw + 1, bwid = Math.max(1, bw - 2), y = Y(c);
    ctx.fillStyle = out ? C.bad : C.bar;
    ctx.beginPath();
    ctx.roundRect(x, y, bwid, top + ph - y, [Math.min(4, bwid / 2), Math.min(4, bwid / 2), 0, 0]);
    ctx.fill();
  });
  // limits (dashed) and mean (thin solid)
  ctx.setLineDash([5, 3]);
  ctx.strokeStyle = C.lim;
  ctx.lineWidth = 1.5;
  ctx.fillStyle = C.ink;
  ctx.textAlign = "center";
  for (const [v, label] of [[m.lo, "lo"], [m.hi, "hi"]]) {
    if (v == null) continue;
    const x = X(v);
    ctx.beginPath(); ctx.moveTo(x, top - 4); ctx.lineTo(x, top + ph); ctx.stroke();
    ctx.fillText(`${label} ${v}`, Math.min(Math.max(x, left + 14), left + pw - 14), top - 6);
  }
  ctx.setLineDash([]);
  if (Number.isFinite(m.mean)) {
    ctx.strokeStyle = C.fg;
    ctx.lineWidth = 1;
    const x = X(m.mean);
    ctx.beginPath(); ctx.moveTo(x, top); ctx.lineTo(x, top + ph); ctx.stroke();
  }
  // x axis: baseline + 3 ticks
  ctx.strokeStyle = C.ink;
  ctx.beginPath(); ctx.moveTo(left, top + ph + 0.5); ctx.lineTo(left + pw, top + ph + 0.5); ctx.stroke();
  ctx.fillStyle = C.ink;
  // outer tick labels align inwards so they are never clipped at the canvas edge
  [[x0, "left"], [(x0 + x1) / 2, "center"], [x1, "right"]].forEach(([v, align]) => {
    ctx.textAlign = align;
    ctx.fillText(fmt(v), align === "left" ? left : align === "right" ? left + pw : X(v), h - 6);
  });
}

// Beyond 10 the index only says "practically no spread"; more digits would be noise.
function cpkText(cpk) {
  return cpk == null ? "—" : cpk > 10 ? "> 10" : cpk.toFixed(2);
}

function capLabel(cpk) {
  if (cpk == null) return { cls: "", icon: "·", text: "no spread to rate" };
  if (cpk < 1.0) return { cls: "bad", icon: "✗", text: "not capable (< 1.00)" };
  if (cpk < 1.33) return { cls: "warn", icon: "⚠", text: "marginal (< 1.33)" };
  return { cls: "ok", icon: "✓", text: "capable" };
}

function fmt(v) {
  if (v == null || !Number.isFinite(v)) return "—";
  const a = Math.abs(v);
  return a >= 100 ? v.toFixed(1) : a >= 1 ? v.toFixed(3) : a >= 0.001 || v === 0 ? v.toFixed(4) : v.toExponential(2);
}
