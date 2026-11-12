// Signals as stacked strips on one simulation-time axis (oscilloscope style).
//  - one physical quantity per strip, unit on the axis and in the header;
//  - background bands = test steps, labelled, so every part of a curve belongs to a step;
//  - dashed reference lines = test limits and protection thresholds from the sequence and the
//    simulator; a limit outside the visible range is shown as an edge tag with an arrow;
//  - header shows the live value (or the value under the cursor) and the step at that moment;
//    values outside a test limit turn red (ISA-101: colour only for abnormal).

import { css, onThemeChange } from "./theme.js";

const WINDOW_S = 60;
const MAX_POINTS = 6000;

// ref(ctx) -> [{ v, label, kind: "limit" | "trip" | "info" }]
const lim = (ctx, step, name) => ctx.limits?.[step]?.[name] ?? {};
const STRIPS = [
  {
    key: "pos", name: "Position", unit: "mm", minSpan: 2, digits: 3,
    series: [["encoder", "--sig-a", (f) => f.axis.pos * 1e3], ["setpoint", "--sig-b", (f) => f.axis.set * 1e3, [5, 4]]],
    refs: () => [],
  },
  {
    // Positioning accuracy is judged at standstill (as the test step does); while moving the
    // difference is dynamic following error and is left out (gap in the curve).
    key: "err", name: "Encoder − reference", note: "at standstill", unit: "µm", minSpan: 10, digits: 2,
    series: [["error", "--sig-a", (f) => (Math.abs(f.axis.vel) < 1e-4 ? (f.axis.pos - f.axis.ref) * 1e6 : null)]],
    refs: (ctx) => {
      const l = lim(ctx, "position_accuracy", "max_error_um");
      return [l.lo != null && { v: l.lo, label: "max_error lo", kind: "limit" },
              l.hi != null && { v: l.hi, label: "max_error hi", kind: "limit" }].filter(Boolean);
    },
  },
  {
    key: "cur", name: "Current", unit: "A", minSpan: 0.5, digits: 3,
    series: [["motor", "--sig-a", (f) => f.axis.i], ["supply", "--sig-c", (f) => f.psu.i]],
    refs: (ctx) => [
      lim(ctx, "speed_force", "peak_drive_current_a").hi != null &&
        { v: lim(ctx, "speed_force", "peak_drive_current_a").hi, label: "drive current limit", kind: "limit" },
      ctx.frame?.psu?.limit != null && { v: ctx.frame.psu.limit, label: "PSU current limit", kind: "trip" },
      ctx.frame?.axis?.i_max != null && { v: ctx.frame.axis.i_max, label: "I max", kind: "trip" },
    ].filter(Boolean),
  },
  {
    key: "force", name: "Motor force", unit: "N", minSpan: 5, digits: 2,
    series: [["force", "--sig-a", (f) => f.axis.force]],
    refs: (ctx) => {
      const hi = lim(ctx, "speed_force", "peak_force_n").hi;
      return hi == null ? [] : [{ v: hi, label: "peak force limit", kind: "limit" }, { v: -hi, label: "", kind: "limit" }];
    },
  },
  {
    key: "temp", name: "DUT temperature", unit: "°C", minSpan: 5, digits: 1,
    series: [["T", "--sig-a", (f) => f.axis.T]],
    refs: (ctx) => ctx.frame?.axis?.t_trip != null ? [{ v: ctx.frame.axis.t_trip, label: "overtemperature trip", kind: "trip" }] : [],
  },
];

export class Plots {
  constructor(stackEl) {
    this.stack = stackEl;
    this.marker = null;
    this.frozen = false;
    this.ctx = { limits: {}, frame: null };
    this.bands = [];          // [{ id, t0, t1, verdict }]
    this.clear();
    this.build();
    onThemeChange(() => this.build());
    new ResizeObserver(() => this.resize()).observe(stackEl);
  }

  setLimits(limits) {
    this.ctx.limits = limits ?? {};
    this.dirty = true;
  }

  // ---- data ----------------------------------------------------------------------------------

  clear() {
    this.t = [];
    this.data = STRIPS.map((s) => s.series.map(() => []));
    this.bands = [];
    this.dirty = true;
  }

  push(frame) {
    if (!frame.axis) return;
    const t = frame.t;
    if (this.t.length && t < this.t[this.t.length - 1]) this.clear();  // simulator reset
    this.ctx.frame = frame;
    this.t.push(t);
    STRIPS.forEach((s, k) => s.series.forEach(([, , fn], j) => this.data[k][j].push(fn(frame))));
    if (!this.frozen) {
      let drop = 0;
      while (drop < this.t.length && (t - this.t[drop] > WINDOW_S || this.t.length - drop > MAX_POINTS)) drop++;
      if (drop) {
        this.t.splice(0, drop);
        this.data.forEach((series) => series.forEach((s) => s.splice(0, drop)));
      }
    }
    this.dirty = true;
  }

  stepStart(id, t) {
    if (t == null) return;
    this.bands.push({ id, t0: t, t1: null, verdict: null });
    this.dirty = true;
  }

  stepEnd(id, t, verdict) {
    const b = [...this.bands].reverse().find((x) => x.id === id && x.t1 == null);
    if (b) {
      b.t1 = t ?? b.t0;
      b.verdict = verdict;
    }
    this.dirty = true;
  }

  setBands(bands) {
    this.bands = bands;
    this.dirty = true;
  }

  setMarker(t) {
    this.marker = t;
    this.dirty = true;
  }

  stepAt(t) {
    for (let i = this.bands.length - 1; i >= 0; i--) {
      const b = this.bands[i];
      if (t >= b.t0 && (b.t1 == null || t <= b.t1)) return b;
    }
    return null;
  }

  // ---- charts --------------------------------------------------------------------------------

  build() {
    for (const s of this.strips ?? []) s.chart.destroy();
    this.stack.replaceChildren();
    const C = {
      fg: css("--fg"), muted: css("--muted"), faint: css("--faint"), line: css("--line"),
      band: css("--band"), alarm: css("--alarm"), warn: css("--warn"), accent: css("--accent"),
    };
    this.strips = STRIPS.map((spec, k) => {
      const last = k === STRIPS.length - 1;
      const el = document.createElement("div");
      el.className = `strip${last ? " last" : ""}`;
      const head = document.createElement("div");
      head.className = "strip-head";
      const host = document.createElement("div");
      host.className = "strip-host";
      el.append(head, host);
      this.stack.append(el);
      const plugin = this.plugin(spec, k === 0, C);
      const axisX = {
        stroke: C.muted, grid: { stroke: C.line, width: 1 }, ticks: { stroke: C.line },
        size: last ? 34 : 4, values: last ? numbers : (u, splits) => splits.map(() => ""),
        label: last ? "simulation time [s]" : undefined, labelSize: 14, labelFont: "11px system-ui",
        font: "11px system-ui",
      };
      const axisY = {
        stroke: C.muted, grid: { stroke: C.line, width: 1 }, ticks: { stroke: C.line }, size: 52, values: numbers,
        label: spec.unit, labelSize: 14, labelFont: "11px system-ui", font: "11px system-ui",
      };
      const chart = new uPlot({
        width: 400, height: 80,
        padding: [10, 10, 0, 0],   // room for the top tick label under the strip header
        scales: { x: { time: false }, y: { range: (u, min, max) => this.range(spec, min, max) } },
        axes: [axisX, axisY],
        series: [{}, ...spec.series.map(([label, color, , dash]) => ({
          label, stroke: css(color), width: 1.5, dash, points: { show: false },
        }))],
        legend: { show: false },
        cursor: { sync: { key: "signals" }, drag: { x: true, y: false }, points: { size: 6 } },
        plugins: [plugin],
      }, [[], ...spec.series.map(() => [])], host);
      return { spec, el, head, host, chart };
    });
    this.dirty = true;
    this.resize();
  }

  range(spec, min, max) {
    // Include visible limit lines only when they are near the data, so a 85 °C trip does not
    // flatten a 25-40 °C curve (it becomes an edge tag instead).
    if (min == null || max == null) return [0, spec.minSpan];
    const mid = (min + max) / 2;
    const half = Math.max((max - min) * 0.6, spec.minSpan / 2);
    return [mid - half, mid + half];
  }

  plugin(spec, labelBands, C) {
    const self = this;
    return {
      hooks: {
        drawClear: [(u) => {
          const { ctx, bbox } = u;
          ctx.save();
          ctx.beginPath();
          ctx.rect(bbox.left, bbox.top, bbox.width, bbox.height);
          ctx.clip();
          self.bands.forEach((b, i) => {
            const x0 = u.valToPos(b.t0, "x", true);
            const x1 = u.valToPos(b.t1 ?? (self.t[self.t.length - 1] ?? b.t0), "x", true);
            if (x1 < bbox.left || x0 > bbox.left + bbox.width) return;
            const bad = b.verdict === "FAIL" || b.verdict === "ERROR";
            ctx.fillStyle = bad ? hexA(C.alarm, 0.1) : (i % 2 ? C.band : "transparent");
            ctx.fillRect(x0, bbox.top, Math.max(1, x1 - x0), bbox.height);
            ctx.strokeStyle = C.line;
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(x0, bbox.top);
            ctx.lineTo(x0, bbox.top + bbox.height);
            ctx.stroke();
            if (labelBands && x1 - x0 > 30 * devicePixelRatio) {
              ctx.fillStyle = bad ? C.alarm : C.muted;
              ctx.font = `${10 * devicePixelRatio}px system-ui`;
              ctx.textAlign = "left";
              ctx.textBaseline = "top";
              const label = b.id.length * 6 * devicePixelRatio > x1 - x0 - 6 ? b.id.slice(0, Math.max(3, Math.floor((x1 - x0) / (6 * devicePixelRatio)) - 1)) + "…" : b.id;
              ctx.fillText(label, Math.max(x0, bbox.left) + 3 * devicePixelRatio, bbox.top + 2 * devicePixelRatio);
            }
          });
          ctx.restore();
        }],
        draw: [(u) => {
          const { ctx, bbox } = u;
          const dpr = devicePixelRatio;
          const [ymin, ymax] = [u.scales.y.min, u.scales.y.max];
          ctx.save();
          ctx.font = `${10 * dpr}px system-ui`;
          const tags = { above: 0, below: 0 };   // stack off-scale tags instead of overlapping
          for (const r of spec.refs(self.ctx)) {
            const color = r.kind === "trip" ? C.alarm : r.kind === "limit" ? C.warn : C.faint;
            ctx.strokeStyle = color;
            ctx.fillStyle = color;
            if (r.v >= ymin && r.v <= ymax) {
              const y = u.valToPos(r.v, "y", true);
              ctx.setLineDash([6 * dpr, 4 * dpr]);
              ctx.lineWidth = 1.2 * dpr;
              ctx.beginPath();
              ctx.moveTo(bbox.left, y);
              ctx.lineTo(bbox.left + bbox.width, y);
              ctx.stroke();
              if (r.label) {
                ctx.textAlign = "right";
                ctx.textBaseline = "bottom";
                ctx.fillText(`${r.label} ${fmt(r.v)} ${spec.unit}`, bbox.left + bbox.width - 4 * dpr, y - 2 * dpr);
              }
            } else if (r.label) {
              // Off-scale reference: edge tag with direction.
              const above = r.v > ymax;
              const k = tags[above ? "above" : "below"]++;
              const y = above ? bbox.top + (2 + 12 * k) * dpr : bbox.top + bbox.height - (2 + 12 * k) * dpr;
              ctx.textAlign = "right";
              ctx.textBaseline = above ? "top" : "bottom";
              ctx.fillText(`${above ? "↑" : "↓"} ${r.label} ${fmt(r.v)} ${spec.unit}`, bbox.left + bbox.width - 4 * dpr, y);
            }
          }
          if (self.marker != null) {
            const x = u.valToPos(self.marker, "x", true);
            if (x >= bbox.left && x <= bbox.left + bbox.width) {
              ctx.strokeStyle = C.accent;
              ctx.setLineDash([3 * dpr, 3 * dpr]);
              ctx.lineWidth = 1.5 * dpr;
              ctx.beginPath();
              ctx.moveTo(x, bbox.top);
              ctx.lineTo(x, bbox.top + bbox.height);
              ctx.stroke();
            }
          }
          ctx.restore();
        }],
        setCursor: [(u) => self.updateHead(self.strips?.find((s) => s.chart === u), u.cursor.idx)],
      },
    };
  }

  resize() {
    for (const s of this.strips ?? []) {
      const h = Math.max(40, s.el.clientHeight - s.head.offsetHeight - 2);
      s.chart.setSize({ width: s.host.clientWidth, height: h });
    }
  }

  updateHead(strip, idx) {
    if (!strip) return;
    const { spec, chart, head } = strip;
    const k = STRIPS.indexOf(spec);
    const n = this.t.length;
    const i = idx == null || idx < 0 ? n - 1 : idx;
    const t = this.t[i];
    // A value beyond a test limit (above a positive one, below a negative one) is abnormal.
    const refs = spec.refs(this.ctx).filter((r) => r.kind === "limit");
    const vals = spec.series.map(([label, color], j) => {
      const v = this.data[k][j][i];
      const out = v != null && refs.some((r) => (r.v >= 0 ? v > r.v : v < r.v));
      return `<span class="val${out ? " alarm" : ""}"><i style="background:${css(color)}"></i>${label} ` +
             `${v == null ? "—" : v.toFixed(spec.digits)} ${spec.unit}</span>`;
    });
    const step = t == null ? null : this.stepAt(t);
    head.innerHTML = `<span class="name">${spec.name} <small>[${spec.unit}]${spec.note ? ` · ${spec.note}` : ""}</small></span>${vals.join("")}` +
      `<span class="ref">${idx == null || idx < 0 ? "now" : `t = ${t?.toFixed(2)} s`}${step ? ` · ${step.id}` : ""}</span>`;
  }

  render() {
    if (!this.dirty) return;
    this.dirty = false;
    this.strips.forEach(({ chart }, k) => chart.setData([this.t, ...this.data[k]]));
    for (const s of this.strips) if (s.chart.cursor.idx == null || s.chart.cursor.left < 0) this.updateHead(s, null);
  }
}

// Tick labels with a decimal point and no thousands separator, independent of the browser
// locale (a German browser would show 1490 s as "1.490" and 0.5 as "0,5").
function numbers(u, splits) {
  return splits.map((v) => (v == null ? "" : String(Number(v.toPrecision(6)))));
}

function fmt(v) {
  return Math.abs(v) >= 100 ? v.toFixed(0) : Math.abs(v) >= 10 ? v.toFixed(1) : v.toFixed(2);
}

function hexA(color, a) {
  const m = color.match(/^#([0-9a-f]{6})$/i);
  if (!m) return color;
  const n = parseInt(m[1], 16);
  return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
}
