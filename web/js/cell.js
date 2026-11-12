// Top view of the cell, drawn from telemetry: tray, robot (forward kinematics from j1/j2),
// fixture with the DUT carriage, PASS/FAIL bins and the units moving between them.

const L1 = 0.30, L2 = 0.25;
const STATIONS = {
  FIXTURE: [0.40, 0.10], BIN_PASS: [0.25, -0.30], BIN_FAIL: [-0.10, -0.35], HOME: [0.30, 0.20],
};
const slot = (k) => [-0.20 + 0.05 * k, 0.30];
const VIEW = { xmin: -0.32, xmax: 0.62, ymin: -0.45, ymax: 0.42 };   // m

const C = {
  bg: "#0f141b", grid: "#1b2330", line: "#3a4659", text: "#7d8899", fg: "#d7dde6",
  link1: "#4ea1ff", link2: "#7fb8ff", joint: "#d7dde6", unit: "#e3b341", pass: "#3fb950",
  fail: "#f85149", carriage: "#4ea1ff", reach: "#1d2735",
};

export class CellView {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.f = null;
    this.dirty = true;
    new ResizeObserver(() => { this.dirty = true; }).observe(canvas);
  }

  update(frame) {
    this.f = frame;
    this.dirty = true;
  }

  render() {
    if (!this.dirty) return;
    this.dirty = false;
    const { canvas, ctx } = this;
    const dpr = devicePixelRatio || 1;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = C.bg;
    ctx.fillRect(0, 0, w, h);
    const s = Math.min(w / (VIEW.xmax - VIEW.xmin), h / (VIEW.ymax - VIEW.ymin));
    const ox = (w - s * (VIEW.xmax - VIEW.xmin)) / 2 - s * VIEW.xmin;
    const oy = (h - s * (VIEW.ymax - VIEW.ymin)) / 2 + s * VIEW.ymax;
    this.P = ([x, y]) => [ox + s * x, oy - s * y];
    this.s = s;
    this.drawStatic();
    if (this.f) this.drawDynamic(this.f);
    else this.label([0.15, 0], "waiting for telemetry…", C.text, "center");
  }

  drawStatic() {
    const { ctx, P, s } = this;
    // reach annulus
    const [cx, cy] = P([0, 0]);
    ctx.fillStyle = C.reach;
    ctx.beginPath();
    ctx.arc(cx, cy, s * (L1 + L2), 0, 2 * Math.PI);
    ctx.arc(cx, cy, s * (L1 - L2), 0, 2 * Math.PI, true);
    ctx.fill();
    // tray
    this.rect(slot(0), slot(7), 0.03, C.line, "tray");
    for (let k = 0; k < 8; k++) this.box(slot(k), 0.035, C.line, `${k + 1}`, true);
    // fixture + axis rail
    this.box(STATIONS.FIXTURE, 0.06, C.line, "fixture");
    // bins
    this.box(STATIONS.BIN_PASS, 0.08, C.pass, "PASS");
    this.box(STATIONS.BIN_FAIL, 0.08, C.fail, "FAIL");
    // base
    ctx.fillStyle = C.line;
    ctx.beginPath();
    ctx.arc(cx, cy, s * 0.03, 0, 2 * Math.PI);
    ctx.fill();
  }

  drawDynamic(f) {
    const { ctx, P, s } = this;
    // units in the tray
    f.tray?.forEach((serial, k) => { if (serial) this.unit(slot(k), serial, false); });
    // unit in the fixture with the DUT carriage position
    const fx = f.fixture ?? {};
    if (fx.unit) {
      this.unit(STATIONS.FIXTURE, fx.unit, false);
      const pos = Math.max(0, Math.min(0.2, f.axis?.ref ?? 0));
      const [x0, y0] = P([STATIONS.FIXTURE[0] - 0.025, STATIONS.FIXTURE[1] - 0.012]);
      const len = s * 0.05;
      ctx.strokeStyle = C.text;
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x0 + len, y0); ctx.stroke();
      ctx.fillStyle = C.carriage;
      ctx.fillRect(x0 + len * pos / 0.2 - 3, y0 - 4, 6, 8);
    }
    const clampColor = { CLAMPED: C.pass, MOVING: C.unit, FAULT: C.fail }[fx.state] ?? C.line;
    this.box(STATIONS.FIXTURE, 0.066, clampColor, "", false, 2);
    this.label([STATIONS.FIXTURE[0], STATIONS.FIXTURE[1] - 0.055], fx.state ?? "", clampColor, "center");
    // bins
    this.label([STATIONS.BIN_PASS[0], STATIONS.BIN_PASS[1] - 0.065], `${f.bins?.pass ?? 0}`, C.pass, "center");
    this.label([STATIONS.BIN_FAIL[0], STATIONS.BIN_FAIL[1] - 0.065], `${f.bins?.fail ?? 0}`, C.fail, "center");
    // robot
    const r = f.robot;
    if (!r) return;
    const elbow = [L1 * Math.cos(r.j1), L1 * Math.sin(r.j1)];
    const tool = [elbow[0] + L2 * Math.cos(r.j1 + r.j2), elbow[1] + L2 * Math.sin(r.j1 + r.j2)];
    const down = r.z === "DOWN";
    ctx.lineCap = "round";
    this.link([0, 0], elbow, C.link1, 9);
    this.link(elbow, tool, r.state === "ERROR" ? C.fail : C.link2, 7);
    for (const p of [[0, 0], elbow]) {
      const [x, y] = P(p);
      ctx.fillStyle = C.joint;
      ctx.beginPath(); ctx.arc(x, y, 4, 0, 2 * Math.PI); ctx.fill();
    }
    // gripper: bigger when up (closer to the viewer), jaws show open/closed
    const [tx, ty] = P(tool);
    const g = down ? 7 : 10;
    const gap = r.gripper === "CLOSED" ? 2 : 6;
    ctx.strokeStyle = r.state === "ERROR" ? C.fail : C.fg;
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.moveTo(tx - gap, ty - g); ctx.lineTo(tx - gap, ty + g);
    ctx.moveTo(tx + gap, ty - g); ctx.lineTo(tx + gap, ty + g);
    ctx.stroke();
    if (r.unit) this.unit(tool, r.unit, true);
    if (r.state === "ERROR") this.label([tool[0], tool[1] + 0.05], "COLLISION", C.fail, "center");
  }

  link(a, b, color, width) {
    const { ctx, P } = this;
    const [x1, y1] = P(a), [x2, y2] = P(b);
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
  }

  unit(p, serial, carried) {
    const { ctx, P, s } = this;
    const [x, y] = P(p);
    const half = s * (carried ? 0.016 : 0.013);
    ctx.fillStyle = C.unit;
    ctx.globalAlpha = carried ? 0.95 : 0.85;
    ctx.fillRect(x - half, y - half, 2 * half, 2 * half);
    ctx.globalAlpha = 1;
    if (carried) this.label([p[0], p[1] + 0.03], serial, C.unit, "center");
  }

  box(p, size, color, text, small = false, width = 1) {
    const { ctx, P, s } = this;
    const [x, y] = P(p);
    const half = (s * size) / 2;
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.strokeRect(x - half, y - half, 2 * half, 2 * half);
    if (text) {
      ctx.fillStyle = C.text;
      ctx.font = `${small ? 10 : 11}px system-ui`;
      ctx.textAlign = "center";
      ctx.fillText(text, x, small ? y + half + 11 : y - half - 5);
    }
  }

  rect(a, b, pad, color, text) {
    const { ctx, P } = this;
    const [x1, y1] = P([a[0] - pad, a[1] + pad]), [x2, y2] = P([b[0] + pad, b[1] - pad]);
    ctx.strokeStyle = color;
    ctx.setLineDash([3, 3]);
    ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
    ctx.setLineDash([]);
    ctx.fillStyle = C.text;
    ctx.font = "11px system-ui";
    ctx.textAlign = "left";
    ctx.fillText(text, x1, y1 - 5);
  }

  label(p, text, color, align = "left") {
    const { ctx, P } = this;
    const [x, y] = P(p);
    ctx.fillStyle = color;
    ctx.font = "11px system-ui";
    ctx.textAlign = align;
    ctx.fillText(text, x, y);
  }
}
