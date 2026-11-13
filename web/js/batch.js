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
          <label>drift <select id="b-drift" title="slow process drift over the batch (SPC demo)">
            <option value="none">none</option><option value="backlash_wear">backlash wear</option>
            <option value="encoder_drift">encoder drift</option><option value="guide_wear">guide wear</option></select></label>
          <button id="b-start" class="primary">Start batch</button>
          <button id="b-stop" class="danger">Stop</button>
          <select id="b-list" title="stored batches"></select>
          <button id="b-xlsx" title="download the selected batch as an Excel workbook">Excel</button>
        </div>
        <div class="progress"><div class="fill"></div><span class="text mono">no batch yet</span></div>
      </div>
      <div class="batch-body">
        <div class="tiles"></div>
        <div class="batch-main">
          <section class="panel pareto"><div class="panel-title">Failure Pareto <span class="hint muted">units per cause</span></div><div class="pareto-list"></div></section>
          <section class="panel hists"><div class="tabs"><button data-tab="meas" class="on">Measurements</button>
            <button data-tab="cycle">Cycle time</button><button data-tab="grr">Gage R&amp;R</button></div>
            <div class="tab-cycle hidden">
              <div class="study-bar"><b>Sequential vs pipelined handling</b>
                <span class="muted">while unit k is tested, the robot stages unit k+1 in the buffer next to the fixture</span>
                <label>units <select id="cy-units"><option>3</option><option>4</option><option selected>5</option><option>6</option></select></label>
                <button id="cy-run" class="primary">Run study</button></div>
              <div class="cycle-sum"></div>
              <canvas class="gantt" data-mode="sequential"></canvas>
              <canvas class="gantt" data-mode="pipelined"></canvas>
              <div class="muted gantt-note">REALTIME ×10: robot and tester run in parallel on a running clock. Bars = operations, label = unit; ▼ = unit leaves the cell.</div>
            </div>
            <div class="tab-grr hidden">
              <div class="study-bar"><b>Measurement system analysis</b>
                <span class="muted">position_accuracy.scale_error_ppm · parts × appraisers (stations) × trials, ANOVA method</span>
                <label>parts <input id="g-parts" type="number" min="2" max="30" value="10"></label>
                <label>appraisers <input id="g-appr" type="number" min="1" max="5" value="3"></label>
                <label>trials <input id="g-trials" type="number" min="2" max="5" value="2"></label>
                <label>reference misalignment <select id="g-mis"><option value="0">0 ppm (aligned)</option>
                  <option value="10">10 ppm</option><option value="30">30 ppm</option></select></label>
                <button id="g-run" class="primary">Run study</button></div>
              <div class="grr-out"></div>
            </div>
            <div class="tab-meas"><div class="panel-title">Measurements <span class="hint muted">histogram per limited measurement · dashed = limits · line = mean</span>
            <button id="b-table" class="mini">table view</button></div>
            <div class="spc"><div class="spc-head"><b>Control chart (I-MR)</b>
              <select id="b-spc" title="measurement"></select>
              <span class="muted">production order · limits from the first 25 units (phase I) · Western Electric rules</span></div>
              <canvas class="spc-i"></canvas><canvas class="spc-mr"></canvas><div class="spc-alarms"></div></div>
            <div class="hist-grid"></div><div class="stats-table hidden"></div></div></section>
        </div>
      </div>
      <div class="tooltip hidden"></div>`;
    this.tooltip = $(".tooltip", root);
    $("#b-start", root).addEventListener("click", () => this.start());
    $("#b-stop", root).addEventListener("click", () => this.api("/api/batch/stop", {}).catch(() => {}));
    $("#b-xlsx", root).addEventListener("click", () => {
      const id = $("#b-list", root).value;
      if (id) location.href = `/api/batches/${id}/report.xlsx`;
    });
    $("#b-list", root).addEventListener("change", (e) => { if (e.target.value) this.load(Number(e.target.value)); });
    $("#b-table", root).addEventListener("click", () => {
      const t = $(".stats-table", root), g = $(".hist-grid", root);
      const showTable = t.classList.contains("hidden");
      t.classList.toggle("hidden", !showTable);
      g.classList.toggle("hidden", showTable);
      $("#b-table", root).textContent = showTable ? "chart view" : "table view";
    });
    onThemeChange(() => { this.render(); this.drawGantt(); });
    for (const b of root.querySelectorAll(".tabs button")) {
      b.addEventListener("click", () => {
        for (const x of root.querySelectorAll(".tabs button")) x.classList.toggle("on", x === b);
        for (const t of ["meas", "cycle", "grr"]) $(`.tab-${t}`, root).classList.toggle("hidden", t !== b.dataset.tab);
        if (b.dataset.tab === "cycle") this.drawGantt();
      });
    }
    $("#cy-run", root).addEventListener("click", () => this.runCycle());
    $("#g-run", root).addEventListener("click", () => this.runGrr());
    $("#b-spc", root).addEventListener("change", (e) => this.selectSpc(e.target.value));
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
      drift: $("#b-drift", this.root).value,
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
    for (const card of this.root.querySelectorAll(".hist-card")) {
      card.addEventListener("click", () => {
        const m = limited[Number(card.querySelector("canvas").dataset.i)];
        this.selectSpc(`${m.step_id}|${m.name}`);
      });
    }
    const sel = $("#b-spc", this.root);
    sel.replaceChildren(...limited.map((m) => new Option(`${m.step_id}.${m.name} [${m.unit}]`, `${m.step_id}|${m.name}`)));
    const keys = limited.map((m) => `${m.step_id}|${m.name}`);
    if (!keys.includes(this.spcKey)) this.spcKey = keys.find((k) => k.endsWith("|bidirectional_um")) ?? keys[0];
    this.selectSpc(this.spcKey);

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

  async selectSpc(key) {
    if (!key || this.batchId == null) return;
    this.spcKey = key;
    $("#b-spc", this.root).value = key;
    const [step, name] = key.split("|");
    this.spc = await this.api(`/api/batches/${this.batchId}/spc?step=${encodeURIComponent(step)}&name=${encodeURIComponent(name)}`)
      .catch(() => null);
    this.drawSpc();
  }

  drawSpc() {
    const c = this.spc;
    const box = $(".spc-alarms", this.root);
    if (!c) { box.textContent = ""; return; }
    const C = { bar: css("--sig-a"), bad: css("--alarm"), lim: css("--warn"), ink: css("--muted"), line: css("--line"),
                fg: css("--fg"), band: css("--band") };
    const alarmAt = new Map(c.alarms.map((a) => [a.index, a.rule]));
    drawControl($(".spc-i", this.root), c.values, { cl: c.cl, ucl: c.ucl, lcl: c.lcl, base: c.baseline_n,
      spec: [c.lo, c.hi], alarmAt, title: `individuals [${c.unit}]` }, C);
    drawControl($(".spc-mr", this.root), c.moving_ranges, { cl: c.mr_bar, ucl: c.mr_ucl, lcl: 0, base: c.baseline_n,
      spec: [null, null], alarmAt: new Map(), title: `moving range [${c.unit}]` }, C);
    const byRule = {};
    for (const a of c.alarms) byRule[a.rule] = (byRule[a.rule] ?? 0) + 1;
    box.innerHTML = c.alarms.length
      ? `<span class="bad">✗ ${c.alarms.length} rule violation(s)</span> · first at unit ${c.alarms[0].index + 1} ` +
        `(${c.serials[c.alarms[0].index]}): rule ${c.alarms[0].rule}, ${c.alarms[0].text}` +
        ` · by rule: ${Object.entries(byRule).map(([r, n]) => `R${r} ×${n}`).join(", ")}`
      : `<span class="ok">✓ in control</span>: no Western Electric rule violated`;
    box.insertAdjacentHTML("beforeend", ` · CL ${fmt(c.cl)} · UCL ${fmt(c.ucl)} · LCL ${fmt(c.lcl)} ${c.unit}`);
  }

  // ---- cycle-time study ----------------------------------------------------------------------

  async runCycle() {
    const btn = $("#cy-run", this.root);
    btn.disabled = true;
    $(".cycle-sum", this.root).textContent = "running both flows in their own simulators …";
    try {
      this.cycle = await this.api("/api/cycle", { units: Number($("#cy-units", this.root).value) });
    } catch {
      this.cycle = null;
    }
    btn.disabled = false;
    this.drawGantt();
  }

  drawGantt() {
    const c = this.cycle;
    const sum = $(".cycle-sum", this.root);
    if (!c) return;
    const s = c.sequential, p = c.pipelined;
    const util = (d) => Object.entries(d.utilisation).map(([k, v]) => `${k} ${Math.round(100 * v)} %`).join(" · ");
    sum.innerHTML = `<div class="tile hero"><div class="k">Cycle time gain</div><div class="v">${c.cycle_time_gain_pct.toFixed(1)} %</div>` +
      `<div class="sub muted">${s.cycle_time_s.toFixed(2)} s → ${p.cycle_time_s.toFixed(2)} s per unit</div></div>` +
      `<div class="tile"><div class="k">Sequential</div><div class="v">${s.cycle_time_s.toFixed(2)} s</div><div class="sub muted">${util(s)}</div></div>` +
      `<div class="tile"><div class="k">Pipelined</div><div class="v">${p.cycle_time_s.toFixed(2)} s</div><div class="sub muted">${util(p)}</div></div>`;
    const tmax = Math.max(s.total_s, p.total_s);
    const C = { robot: css("--sig-a"), fixture: css("--sig-c"), tester: css("--sig-b"), ink: css("--muted"),
                fg: css("--fg"), line: css("--line"), surf: css("--panel-2") };
    for (const canvas of this.root.querySelectorAll("canvas.gantt")) {
      drawGantt(canvas, canvas.dataset.mode === "sequential" ? s : p, tmax, C);
    }
  }

  // ---- Gage R&R ----------------------------------------------------------------------------

  async runGrr() {
    const btn = $("#g-run", this.root);
    const out = $(".grr-out", this.root);
    btn.disabled = true;
    out.textContent = "measuring every part with every appraiser, every trial a full cell cycle …";
    try {
      const r = await this.api("/api/grr", {
        parts: Number($("#g-parts", this.root).value), appraisers: Number($("#g-appr", this.root).value),
        trials: Number($("#g-trials", this.root).value), misalignment_ppm: Number($("#g-mis", this.root).value),
      });
      out.innerHTML = grrHtml(r);
    } catch {
      out.textContent = "study failed";
    }
    btn.disabled = false;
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

// Control chart: values in production order, phase-I zone shaded, CL solid, UCL/LCL dashed,
// specification limits (amber) when inside the view, rule violations as red points with the
// rule number.
function drawControl(canvas, values, o, C) {
  const dpr = devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const pts = values.map((v, i) => [i, v]).filter(([, v]) => v != null);
  if (!pts.length) return;
  const left = 48, right = 70, top = 14, bottom = 16;
  const pw = w - left - right, ph = h - top - bottom;
  const ys = [...pts.map(([, v]) => v), o.ucl, o.lcl, o.cl];
  let y0 = Math.min(...ys), y1 = Math.max(...ys);
  const pad = 0.08 * (y1 - y0 || 1);
  y0 -= pad;
  y1 += pad;
  const X = (i) => left + (values.length > 1 ? (i / (values.length - 1)) * pw : pw / 2);
  const Y = (v) => top + ph - ((v - y0) / (y1 - y0)) * ph;
  ctx.font = "10px system-ui";
  ctx.fillStyle = C.band;
  ctx.fillRect(left, top, X(Math.max(0, o.base - 1)) - left, ph);
  ctx.fillStyle = C.ink;
  ctx.textAlign = "left";
  ctx.fillText(`${o.title} · shaded = phase I`, left + 3, top - 3);
  const hline = (v, color, dash, label) => {
    if (v == null || v < y0 || v > y1) return;
    const y = Math.round(Y(v)) + 0.5;
    ctx.strokeStyle = color;
    ctx.setLineDash(dash);
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(left + pw, y); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = color;
    ctx.textAlign = "left";
    ctx.fillText(label, left + pw + 4, y + 3);
  };
  hline(o.cl, C.fg, [], `CL ${fmt(o.cl)}`);
  hline(o.ucl, C.ink, [5, 3], `UCL ${fmt(o.ucl)}`);
  if (o.lcl > y0) hline(o.lcl, C.ink, [5, 3], `LCL ${fmt(o.lcl)}`);
  hline(o.spec[0], C.lim, [2, 3], `lo ${o.spec[0]}`);
  hline(o.spec[1], C.lim, [2, 3], `hi ${o.spec[1]}`);
  ctx.fillStyle = C.ink;
  ctx.textAlign = "right";
  for (const v of [y0 + pad, (y0 + y1) / 2, y1 - pad]) ctx.fillText(fmt(v), left - 4, Y(v) + 3);
  ctx.strokeStyle = C.bar;
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  pts.forEach(([i, v], k) => (k ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v))));
  ctx.stroke();
  for (const [i, v] of pts) {
    const rule = o.alarmAt.get(i);
    ctx.fillStyle = rule ? C.bad : C.bar;
    ctx.beginPath();
    ctx.arc(X(i), Y(v), rule ? 3.5 : 1.6, 0, 2 * Math.PI);
    ctx.fill();
    if (rule && !o.alarmAt.has(i - 1)) {
      ctx.fillStyle = C.bad;
      ctx.textAlign = "center";
      ctx.fillText(`R${rule}`, X(i), Y(v) - 6);
    }
  }
  ctx.fillStyle = C.ink;
  ctx.textAlign = "left";
  ctx.fillText("unit 1", left, h - 3);
  ctx.textAlign = "right";
  ctx.fillText(`unit ${values.length}`, left + pw, h - 3);
}

// Gantt: one lane per resource, bars = operations (label = unit number), alternating shade per
// unit so neighbours stay distinct without a categorical palette; markers where units leave.
function drawGantt(canvas, d, tmax, C) {
  const dpr = devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const lanes = ["robot", "fixture", "tester"];
  const left = 92, right = 12, top = 20, bottom = 18;
  const lh = (h - top - bottom) / lanes.length;
  const X = (t) => left + (t / tmax) * (w - left - right);
  ctx.font = "600 12px system-ui";
  ctx.fillStyle = C.fg;
  ctx.textAlign = "left";
  ctx.fillText(`${d.mode} · cycle ${d.cycle_time_s.toFixed(2)} s`, 4, 13);
  ctx.font = "11px system-ui";
  lanes.forEach((lane, k) => {
    const y = top + k * lh;
    ctx.fillStyle = C.ink;
    ctx.fillText(lane, 4, y + lh / 2 + 4);
    ctx.strokeStyle = C.line;
    ctx.beginPath(); ctx.moveTo(left, y + lh); ctx.lineTo(w - right, y + lh); ctx.stroke();
  });
  for (const s of d.spans) {
    const k = lanes.indexOf(s.resource);
    if (k < 0) continue;
    const x0 = X(s.t0), x1 = Math.max(X(s.t1), x0 + 1);
    const y = top + k * lh + 3;
    ctx.globalAlpha = s.unit % 2 ? 0.55 : 0.9;
    ctx.fillStyle = C[s.resource];
    ctx.fillRect(x0, y, x1 - x0, lh - 6);
    ctx.globalAlpha = 1;
    if (x1 - x0 > 12) {
      ctx.fillStyle = C.surf;
      ctx.textAlign = "center";
      ctx.fillText(String(s.unit + 1), (x0 + x1) / 2, y + lh / 2 + 1);
    }
  }
  ctx.fillStyle = C.fg;
  ctx.textAlign = "center";
  for (const t of d.done_at) {
    const x = X(t);
    ctx.beginPath(); ctx.moveTo(x - 4, top - 7); ctx.lineTo(x + 4, top - 7); ctx.lineTo(x, top - 1); ctx.fill();
  }
  ctx.fillStyle = C.ink;
  ctx.textAlign = "left";
  ctx.fillText("0 s", left, h - 4);
  ctx.textAlign = "right";
  ctx.fillText(`${tmax.toFixed(0)} s simulation time`, w - right, h - 4);
}

function grrHtml(r) {
  const g = r.result;
  const cls = g.verdict === "acceptable" ? "ok" : g.verdict === "not acceptable" ? "bad" : "warn";
  const icon = cls === "ok" ? "✓" : cls === "bad" ? "✗" : "⚠";
  const bar = (label, pct, note) => `<div class="p-row"><span class="p-label">${label}</span>` +
    `<span class="p-bar"><i style="width:${Math.min(100, pct)}%"></i></span><span class="p-n">${pct.toFixed(1)} %</span></div>` +
    (note ? `<div class="muted grr-note">${note}</div>` : "");
  const align = r.alignment_ppm.map((a, j) => `A${j + 1}: ${a >= 0 ? "+" : ""}${a.toFixed(0)} ppm`).join(" · ");
  const rows = r.data.map((part, i) => `<tr><td>P${i + 1}</td>${part.map((trials) =>
    `<td class="num">${(trials.reduce((x, y) => x + y, 0) / trials.length).toFixed(2)}</td>`).join("")}</tr>`).join("");
  return `<div class="grr-grid"><div><div class="tile hero"><div class="k">%GRR (study variation)</div>` +
    `<div class="v">${g.pct_grr.toFixed(1)} %</div><div class="sub ${cls}">${icon} ${g.verdict} · ndc ${g.ndc}</div></div>` +
    `<p class="muted">AIAG: below 10 % acceptable, 10–30 % conditionally acceptable, above 30 % not acceptable. ` +
    `ndc ≥ 5 means the gauge separates at least five part categories.</p></div>` +
    `<div>${bar("repeatability (EV)", g.pct_repeatability, "same appraiser, same part, re-clamped: noise + fixturing")}` +
    `${bar("reproducibility (AV)", g.pct_reproducibility, `between stations: reference alignment ${align}`)}` +
    `${bar("part variation (PV)", g.pct_part, "what the gauge should see: part-to-part scale error")}</div>` +
    `<div class="stats-table"><table><thead><tr><th>part</th>${r.alignment_ppm.map((_, j) => `<th class="num">A${j + 1} mean [ppm]</th>`).join("")}` +
    `</tr></thead><tbody>${rows}</tbody></table></div></div>`;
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
