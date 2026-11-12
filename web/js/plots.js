// Four live uPlot charts on simulation time with a shared marker (set by clicking a log line).

const WINDOW_S = 60;
const MAX_POINTS = 4000;

const COLORS = {
  a: "#4ea1ff", b: "#e3b341", c: "#3fb950", d: "#f85149", grid: "#273142", axis: "#7d8899",
};

const SPECS = [
  { el: "plot-pos", title: "Position [mm]", minSpan: 2, series: [
    ["encoder", COLORS.a, (f) => f.axis.pos * 1e3],
    ["setpoint", COLORS.b, (f) => f.axis.set * 1e3],
  ] },
  { el: "plot-cur", title: "Current [A]", minSpan: 0.5, series: [
    ["motor", COLORS.a, (f) => f.axis.i],
    ["supply", COLORS.c, (f) => f.psu.i],
  ] },
  { el: "plot-force", title: "Force [N] · velocity [mm/s ÷ 10]", minSpan: 5, series: [
    ["force", COLORS.a, (f) => f.axis.force],
    ["vel/10", COLORS.b, (f) => f.axis.vel * 100],
  ] },
  { el: "plot-temp", title: "DUT temperature [°C]", minSpan: 5, series: [
    ["T", COLORS.d, (f) => f.axis.T],
  ] },
];

export class Plots {
  constructor() {
    this.marker = null;
    this.frozen = false;  // replay: show the whole run, no sliding window
    this.charts = SPECS.map((spec) => this.makeChart(spec));
    this.clear();
    this.dirty = true;
    new ResizeObserver(() => this.resize()).observe(document.querySelector(".plot-grid"));
  }

  makeChart(spec) {
    const host = document.getElementById(spec.el);
    const markerPlugin = {
      hooks: {
        draw: [(u) => {
          if (this.marker == null) return;
          const x = u.valToPos(this.marker, "x", true);
          if (x < u.bbox.left || x > u.bbox.left + u.bbox.width) return;
          const ctx = u.ctx;
          ctx.save();
          ctx.strokeStyle = COLORS.b;
          ctx.setLineDash([4, 3]);
          ctx.lineWidth = 1.5 * devicePixelRatio;
          ctx.beginPath();
          ctx.moveTo(x, u.bbox.top);
          ctx.lineTo(x, u.bbox.top + u.bbox.height);
          ctx.stroke();
          ctx.restore();
        }],
      },
    };
    const axis = { stroke: COLORS.axis, grid: { stroke: COLORS.grid, width: 1 },
                   ticks: { stroke: COLORS.grid }, size: 44 };
    const opts = {
      title: spec.title,
      width: 300, height: 150,
      // A minimum span keeps an idle signal (encoder noise of 1 µm) from filling the chart.
      scales: { x: { time: false }, y: { range: (u, min, max) => {
        if (min == null || max == null) return [0, spec.minSpan];
        const mid = (min + max) / 2, half = Math.max((max - min) * 0.55, spec.minSpan / 2);
        return [mid - half, mid + half];
      } } },
      axes: [{ ...axis, label: "" }, axis],
      series: [{ label: "t [s]", value: (u, v) => v == null ? "" : v.toFixed(2) },
               ...spec.series.map(([label, stroke]) => ({ label, stroke, width: 1.5,
                 value: (u, v) => v == null ? "" : v.toFixed(3) }))],
      legend: { live: true },
      cursor: { drag: { x: true, y: false } },
      plugins: [markerPlugin],
    };
    const chart = new uPlot(opts, [[], ...spec.series.map(() => [])], host);
    return { chart, host, spec };
  }

  resize() {
    for (const { chart, host } of this.charts) {
      const legend = host.querySelector(".u-legend")?.offsetHeight ?? 20;
      const title = host.querySelector(".u-title")?.offsetHeight ?? 16;
      chart.setSize({ width: host.clientWidth, height: Math.max(80, host.clientHeight - legend - title) });
    }
  }

  clear() {
    this.t = [];
    this.data = this.charts.map(({ spec }) => spec.series.map(() => []));
    this.dirty = true;
  }

  push(frame) {
    if (!frame.axis) return;
    const t = frame.t;
    if (this.t.length && t < this.t[this.t.length - 1]) this.clear();  // sim reset
    this.t.push(t);
    this.charts.forEach(({ spec }, k) => spec.series.forEach(([, , fn], j) => this.data[k][j].push(fn(frame))));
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

  setMarker(t) {
    this.marker = t;
    this.dirty = true;
  }

  render() {
    if (!this.dirty) return;
    this.dirty = false;
    this.charts.forEach(({ chart }, k) => chart.setData([this.t, ...this.data[k]]));
  }
}
