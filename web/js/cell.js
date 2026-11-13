// Top view of the cell from telemetry, drawn the way robot HMIs do it:
//  - robot with real proportions: pedestal, link bodies with outlines, joint housings,
//    parallel gripper whose jaws open/close, drop shadow lifted when Z is up;
//  - intent: ghost of the target pose, dashed path to the target station, fading tool trail,
//    current operation as a caption;
//  - stations in scale (tray pockets, fixture jaws, bins) on a 50 mm grid;
//  - ISA-101 palette: grey equipment, colour only for abnormal states and verdicts.
// A teach-pendant style joint panel (DOM) sits below the canvas.

import { css, onThemeChange } from "./theme.js";

const L1 = 0.30, L2 = 0.25, Q2_LIMIT = 2.8;
const ST = { FIXTURE: [0.40, 0.10], BIN_PASS: [0.25, -0.30], BIN_FAIL: [-0.10, -0.35], HOME: [0.30, 0.20],
             BUFFER: [0.40, 0.00] };
const slot = (k) => [-0.20 + 0.05 * k, 0.30];
const VIEW = { xmin: -0.30, xmax: 0.58, ymin: -0.45, ymax: 0.40 };
const TRAIL_S = 1.5;

function ik(x, y) {
  const c2 = (x * x + y * y - L1 * L1 - L2 * L2) / (2 * L1 * L2);
  if (c2 < -1 || c2 > 1) return null;
  const q2 = -Math.acos(c2);
  return [Math.atan2(y, x) - Math.atan2(L2 * Math.sin(q2), L1 + L2 * Math.cos(q2)), q2];
}

function fk(q1, q2) {
  const e = [L1 * Math.cos(q1), L1 * Math.sin(q1)];
  return [e, [e[0] + L2 * Math.cos(q1 + q2), e[1] + L2 * Math.sin(q1 + q2)]];
}

export class CellView {
  constructor(canvas, jointsEl) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.f = null;
    this.trail = [];
    this.dirty = true;
    this.joints = new JointPanel(jointsEl);
    this.readColors();
    onThemeChange(() => { this.readColors(); this.dirty = true; });
    new ResizeObserver(() => { this.dirty = true; }).observe(canvas);
  }

  readColors() {
    this.C = Object.fromEntries(["--panel-2", "--line", "--fg", "--muted", "--faint", "--equip", "--equip-dark",
      "--equip-light", "--unit", "--accent", "--alarm", "--warn", "--pass"].map((k) => [k.slice(2), css(k)]));
  }

  update(frame) {
    this.f = frame;
    if (frame.robot) {
      const [, tool] = fk(frame.robot.j1, frame.robot.j2);
      if (this.trail.length && frame.t < this.trail[this.trail.length - 1].t) this.trail = [];
      this.trail.push({ t: frame.t, p: tool });
      while (this.trail.length && frame.t - this.trail[0].t > TRAIL_S) this.trail.shift();
    }
    this.joints.update(frame);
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
    ctx.clearRect(0, 0, w, h);
    const s = Math.min(w / (VIEW.xmax - VIEW.xmin), h / (VIEW.ymax - VIEW.ymin));
    const ox = (w - s * (VIEW.xmax - VIEW.xmin)) / 2 - s * VIEW.xmin;
    const oy = (h - s * (VIEW.ymax - VIEW.ymin)) / 2 + s * VIEW.ymax;
    this.s = s;
    this.P = ([x, y]) => [ox + s * x, oy - s * y];
    this.grid();
    this.stations(this.f);
    if (this.f?.robot) this.robot(this.f.robot);
    else this.text([0.14, 0], "waiting for telemetry…", this.C.muted, "center");
    this.caption(this.f);
  }

  // ---- static layer ----------------------------------------------------------------------------

  grid() {
    const { ctx, P, C, s } = this;
    ctx.strokeStyle = C.line;
    ctx.globalAlpha = 0.35;
    ctx.lineWidth = 1;
    for (let x = -0.30; x <= 0.581; x += 0.05) {
      const [px] = P([x, 0]);
      ctx.beginPath(); ctx.moveTo(px, P([0, VIEW.ymax])[1]); ctx.lineTo(px, P([0, VIEW.ymin])[1]); ctx.stroke();
    }
    for (let y = -0.45; y <= 0.401; y += 0.05) {
      const [, py] = P([0, y]);
      ctx.beginPath(); ctx.moveTo(P([VIEW.xmin, 0])[0], py); ctx.lineTo(P([VIEW.xmax, 0])[0], py); ctx.stroke();
    }
    ctx.globalAlpha = 1;
    // reach envelope: faint, it is context, not information
    const [cx, cy] = P([0, 0]);
    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = C.faint;
    for (const r of [L1 + L2, L1 - L2]) {
      ctx.beginPath(); ctx.arc(cx, cy, s * r, 0, 2 * Math.PI); ctx.stroke();
    }
    ctx.setLineDash([]);
    // scale bar
    const [bx, by] = P([VIEW.xmin + 0.02, VIEW.ymin + 0.025]);
    ctx.strokeStyle = C.muted;
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(bx, by); ctx.lineTo(bx + s * 0.1, by); ctx.stroke();
    ctx.fillStyle = C.muted;
    ctx.font = "10px system-ui";
    ctx.textAlign = "left";
    ctx.fillText("100 mm", bx, by - 4);
  }

  stations(f) {
    const { C } = this;
    // tray plate with pockets
    this.plate([slot(0)[0] - 0.028, slot(0)[1] - 0.028], [slot(7)[0] + 0.028, slot(7)[1] + 0.028], C["equip-light"], C.equip);
    this.text([slot(0)[0] - 0.028, slot(0)[1] + 0.04], "TRAY", C.muted);
    for (let k = 0; k < 8; k++) {
      this.square(slot(k), 0.03, null, C.equip, 1);
      this.text([slot(k)[0], slot(k)[1] - 0.042], `${k + 1}`, C.muted, "center");
      const serial = f?.tray?.[k];
      if (serial) this.unit(slot(k));
    }
    // fixture: plate + jaws
    const fx = f?.fixture ?? { state: "OPEN" };
    const [fxX, fxY] = ST.FIXTURE;
    this.plate([fxX - 0.05, fxY - 0.04], [fxX + 0.05, fxY + 0.04], C["equip-light"], C.equip);
    if (fx.unit) this.unit(ST.FIXTURE);
    const gap = fx.state === "CLAMPED" ? 0.013 : fx.state === "FAULT" ? 0.02 : 0.03;
    const jaw = fx.state === "FAULT" ? C.alarm : C["equip-dark"];
    this.rect([fxX - gap - 0.012, fxY - 0.022], [fxX - gap, fxY + 0.022], jaw);
    this.rect([fxX + gap, fxY - 0.022], [fxX + gap + 0.012, fxY + 0.022], jaw);
    // DUT axis rail across the fixture with the carriage position (side view below has detail)
    const pos = Math.max(0, Math.min(0.2, f?.axis?.ref ?? 0));
    const r0 = fxX - 0.045, r1 = fxX + 0.045;
    this.line([r0, fxY - 0.033], [r1, fxY - 0.033], C.equip, 2);
    this.rect([r0 + (r1 - r0) * pos / 0.2 - 0.004, fxY - 0.038], [r0 + (r1 - r0) * pos / 0.2 + 0.004, fxY - 0.028],
      f?.axis?.state === "FAULT" ? C.alarm : C["equip-dark"]);
    this.text([fxX, fxY + 0.052], "FIXTURE", C.muted, "center");
    this.text([fxX, fxY - 0.058], fx.state, fx.state === "FAULT" ? C.alarm : C.muted, "center", fx.state === "FAULT");
    // staging nest (pipelined handling)
    this.plate([ST.BUFFER[0] - 0.025, ST.BUFFER[1] - 0.025], [ST.BUFFER[0] + 0.025, ST.BUFFER[1] + 0.025],
      C["equip-light"], C.equip);
    if (f?.buffer) this.unit(ST.BUFFER);
    this.text([ST.BUFFER[0] + 0.035, ST.BUFFER[1] - 0.004], "BUFFER", C.muted);
    // bins
    for (const [name, pass] of [["BIN_PASS", true], ["BIN_FAIL", false]]) {
      const [bx, by] = ST[name];
      this.plate([bx - 0.045, by - 0.045], [bx + 0.045, by + 0.045], C["equip-light"], C.equip);
      this.rect([bx - 0.045, by + 0.039], [bx + 0.045, by + 0.045], pass ? C.pass : C.alarm);
      const n = f?.bins?.[pass ? "pass" : "fail"] ?? 0;
      for (let i = 0; i < Math.min(n, 9); i++) {
        this.unit([bx - 0.024 + (i % 3) * 0.024, by + 0.018 - Math.floor(i / 3) * 0.024], 0.016);
      }
      this.text([bx, by - 0.06], `${pass ? "PASS" : "FAIL"} · ${n}`, C.muted, "center");
    }
  }

  // ---- robot -----------------------------------------------------------------------------------

  robot(r) {
    const { ctx, C, P, s } = this;
    const err = r.state === "ERROR";
    // trail
    if (this.trail.length > 1) {
      const t1 = this.trail[this.trail.length - 1].t;
      for (let i = 1; i < this.trail.length; i++) {
        const a = this.trail[i - 1], b = this.trail[i];
        ctx.globalAlpha = Math.max(0, 1 - (t1 - b.t) / TRAIL_S) * 0.6;
        this.line(a.p, b.p, C.accent, 2);
      }
      ctx.globalAlpha = 1;
    }
    // intent: target ghost + path
    const target = r.op && r.tx != null ? [r.tx, r.ty] : null;
    const [elbow, tool] = fk(r.j1, r.j2);
    if (target && !err) {
      const q = ik(...target);
      if (q) {
        const [ge, gt] = fk(...q);
        ctx.globalAlpha = 0.28;
        this.capsule([0, 0], ge, 0.05, C.equip, C["equip-dark"]);
        this.capsule(ge, gt, 0.038, C.equip, C["equip-dark"]);
        ctx.globalAlpha = 1;
      }
      ctx.setLineDash([5, 4]);
      this.line(tool, target, C.accent, 1.5);
      ctx.setLineDash([]);
      const [tx, ty] = P(target);
      ctx.strokeStyle = C.accent;
      ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(tx, ty, 6, 0, 2 * Math.PI); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(tx - 9, ty); ctx.lineTo(tx + 9, ty); ctx.moveTo(tx, ty - 9); ctx.lineTo(tx, ty + 9); ctx.stroke();
    }
    // shadow (Z up = lifted, offset shadow; Z down = on the part)
    const up = r.z === "UP";
    const [sx, sy] = P(tool);
    ctx.fillStyle = "rgba(0,0,0,0.18)";
    ctx.beginPath();
    ctx.ellipse(sx + (up ? 6 : 1), sy + (up ? 6 : 1), s * 0.03, s * 0.022, 0, 0, 2 * Math.PI);
    ctx.fill();
    // pedestal
    this.disc([0, 0], 0.055, C["equip-light"], C["equip-dark"]);
    this.disc([0, 0], 0.035, C.equip, C["equip-dark"]);
    // links
    this.capsule([0, 0], elbow, 0.055, C.equip, C["equip-dark"]);
    this.disc(elbow, 0.033, C["equip-light"], C["equip-dark"]);
    this.capsule(elbow, tool, 0.042, C.equip, err ? C.alarm : C["equip-dark"], err ? 3 : 1.5);
    // gripper (parallel jaws across the link direction)
    const a = r.j1 + r.j2;
    const scale = up ? 1.08 : 1;
    const holding = !!r.unit;
    const gap = (r.gripper === "CLOSED" ? (holding ? 0.013 : 0.006) : 0.022) * scale;
    const along = [Math.cos(a), Math.sin(a)], across = [-Math.sin(a), Math.cos(a)];
    const at = (u, v) => [tool[0] + along[0] * u + across[0] * v, tool[1] + along[1] * u + across[1] * v];
    this.poly([at(-0.012, -0.03 * scale), at(0.008, -0.03 * scale), at(0.008, 0.03 * scale), at(-0.012, 0.03 * scale)],
      C["equip-light"], C["equip-dark"]);
    if (holding) this.unit(at(0.022, 0), 0.022);
    for (const sgn of [-1, 1]) {
      this.poly([at(0.008, sgn * gap), at(0.04 * scale, sgn * gap), at(0.04 * scale, sgn * (gap + 0.007)),
                 at(0.008, sgn * (gap + 0.007))], C["equip-dark"], C["equip-dark"]);
    }
    this.disc(tool, 0.015, C["equip-light"], C["equip-dark"]);
    if (!up) this.text([tool[0] + 0.04, tool[1] + 0.035], "Z↓", C.fg, "left", true);
    if (err) {
      const [cx, cy] = P(tool);
      ctx.strokeStyle = C.alarm;
      ctx.lineWidth = 2.5;
      for (let i = 0; i < 8; i++) {
        const ang = (i * Math.PI) / 4;
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(ang) * 12, cy + Math.sin(ang) * 12);
        ctx.lineTo(cx + Math.cos(ang) * 22, cy + Math.sin(ang) * 22);
        ctx.stroke();
      }
    }
  }

  caption(f) {
    const { ctx, C } = this;
    const r = f?.robot;
    if (!r) return;
    let text, color = C.fg;
    if (r.state === "ERROR") { text = "ROBOT ERROR — collision, press Recover"; color = C.alarm; }
    else if (r.op) text = `${r.op.replace("SLOT", "slot ")}${r.unit ? `  ·  holding ${r.unit}` : ""}`;
    else text = `robot idle${r.unit ? ` · holding ${r.unit}` : ""}`;
    ctx.font = "600 12px system-ui";
    const w = ctx.measureText(text).width;
    ctx.fillStyle = C["panel-2"];
    ctx.globalAlpha = 0.9;
    ctx.fillRect(8, 8, w + 16, 22);
    ctx.globalAlpha = 1;
    ctx.strokeStyle = r.state === "ERROR" ? C.alarm : C.line;
    ctx.lineWidth = r.state === "ERROR" ? 2 : 1;
    ctx.strokeRect(8, 8, w + 16, 22);
    ctx.fillStyle = color;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(text, 16, 19);
    ctx.textBaseline = "alphabetic";
  }

  // ---- primitives (world coordinates, metres) ----------------------------------------------------

  capsule(a, b, width, fill, stroke, outline = 1.5) {
    const { ctx, P, s } = this;
    const [x1, y1] = P(a), [x2, y2] = P(b);
    ctx.lineCap = "round";
    ctx.strokeStyle = stroke;
    ctx.lineWidth = s * width + 2 * outline;
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
    ctx.strokeStyle = fill;
    ctx.lineWidth = s * width;
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
    ctx.lineCap = "butt";
  }

  disc(p, r, fill, stroke) {
    const { ctx, P, s } = this;
    const [x, y] = P(p);
    ctx.fillStyle = fill;
    ctx.strokeStyle = stroke;
    ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.arc(x, y, s * r, 0, 2 * Math.PI); ctx.fill(); ctx.stroke();
  }

  poly(points, fill, stroke) {
    const { ctx, P } = this;
    ctx.fillStyle = fill;
    ctx.strokeStyle = stroke;
    ctx.lineWidth = 1;
    ctx.beginPath();
    points.forEach((p, i) => { const [x, y] = P(p); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    ctx.closePath(); ctx.fill(); ctx.stroke();
  }

  plate(a, b, fill, stroke) {
    const { ctx, P } = this;
    const [x1, y1] = P([a[0], b[1]]), [x2, y2] = P([b[0], a[1]]);
    ctx.fillStyle = fill;
    ctx.strokeStyle = stroke;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect(x1, y1, x2 - x1, y2 - y1, 4);
    ctx.fill(); ctx.stroke();
  }

  rect(a, b, fill) {
    const { ctx, P } = this;
    const [x1, y1] = P([a[0], b[1]]), [x2, y2] = P([b[0], a[1]]);
    ctx.fillStyle = fill;
    ctx.fillRect(x1, y1, x2 - x1, y2 - y1);
  }

  square(p, size, fill, stroke, width) {
    const { ctx, P, s } = this;
    const [x, y] = P(p);
    const half = (s * size) / 2;
    if (fill) { ctx.fillStyle = fill; ctx.fillRect(x - half, y - half, 2 * half, 2 * half); }
    ctx.strokeStyle = stroke;
    ctx.lineWidth = width;
    ctx.strokeRect(x - half, y - half, 2 * half, 2 * half);
  }

  unit(p, size = 0.022) {
    this.square(p, size, this.C.unit, this.C["equip-dark"], 1);
  }

  line(a, b, color, width) {
    const { ctx, P } = this;
    const [x1, y1] = P(a), [x2, y2] = P(b);
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
  }

  text(p, str, color, align = "left", bold = false) {
    const { ctx, P } = this;
    const [x, y] = P(p);
    ctx.fillStyle = color;
    ctx.font = `${bold ? "600 " : ""}11px system-ui`;
    ctx.textAlign = align;
    ctx.fillText(str, x, y);
  }
}

// Teach-pendant style readout: joint angles on bars between their limits, Z, gripper, state.
class JointPanel {
  constructor(el) {
    this.el = el;
    const deg = (r) => (r * 180) / Math.PI;
    this.rows = {
      j1: this.bar("J1 base", -180, 180),
      j2: this.bar("J2 elbow", -deg(Q2_LIMIT), deg(Q2_LIMIT)),
      z: this.kv("Z axis"),
      grip: this.kv("Gripper"),
      state: this.kv("Robot"),
    };
  }

  bar(label, min, max) {
    const k = document.createElement("span");
    k.className = "k";
    k.textContent = label;
    const bar = document.createElement("div");
    bar.className = "jbar";
    const span = max - min;
    const near = 10;  // degrees: hatched warning zone at both limits
    bar.innerHTML = `<div class="near" style="left:0;width:${(near / span) * 100}%"></div>` +
      `<div class="near" style="right:0;width:${(near / span) * 100}%"></div>` +
      `<div class="zero" style="left:${((0 - min) / span) * 100}%"></div><div class="mark"></div>`;
    const v = document.createElement("span");
    v.className = "v mono";
    this.el.append(k, bar, v);
    return { bar, v, min, max, mark: bar.querySelector(".mark") };
  }

  kv(label) {
    const k = document.createElement("span");
    k.className = "k";
    k.textContent = label;
    const v = document.createElement("span");
    v.className = "state-text";
    v.style.gridColumn = "2 / 4";
    this.el.append(k, v);
    return { v };
  }

  update(f) {
    const r = f.robot;
    if (!r) return;
    for (const [key, rad] of [["j1", r.j1], ["j2", r.j2]]) {
      const row = this.rows[key];
      const d = (rad * 180) / Math.PI;
      row.mark.style.left = `${((d - row.min) / (row.max - row.min)) * 100}%`;
      row.v.textContent = `${d.toFixed(1)}°`;
      row.bar.classList.toggle("alarm", d < row.min + 10 || d > row.max - 10);
    }
    this.rows.z.v.textContent = r.z === "UP" ? "up" : "down";
    this.rows.grip.v.textContent = `${r.gripper.toLowerCase()}${r.unit ? ` · holding ${r.unit}` : ""}`;
    this.rows.state.v.textContent = `${r.state}${r.op ? ` · ${r.op}` : ""}`;
    this.rows.state.v.classList.toggle("alarm", r.state === "ERROR");
  }
}
