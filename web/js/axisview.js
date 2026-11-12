// Side view of the DUT axis: 0…200 mm rail with ticks, home switch, carriage at the reference
// position (REF1), setpoint marker, and the encoder − reference error drawn 1000× enlarged on the
// rail scale (1 µm → 1 mm), with the backlash band at the same magnification. This is the
// physics the position_accuracy step measures, made visible.

import { css, onThemeChange } from "./theme.js";

const STROKE = 0.2;   // m
const MAG = 1000;

export class AxisView {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.f = null;
    this.dirty = true;
    onThemeChange(() => { this.dirty = true; });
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
    ctx.clearRect(0, 0, w, h);
    const C = {
      fg: css("--fg"), muted: css("--muted"), line: css("--line"), equip: css("--equip"),
      dark: css("--equip-dark"), light: css("--equip-light"), accent: css("--accent"),
      alarm: css("--alarm"), warn: css("--warn"), sigB: css("--sig-b"),
    };
    const pad = 14, x0 = pad, x1 = w - pad;
    const X = (m) => x0 + ((x1 - x0) * m) / STROKE;
    const railY = Math.round(h * 0.62);
    // rail + ticks
    ctx.fillStyle = C.light;
    ctx.strokeStyle = C.dark;
    ctx.lineWidth = 1;
    ctx.fillRect(x0, railY, x1 - x0, 6);
    ctx.strokeRect(x0, railY, x1 - x0, 6);
    ctx.fillStyle = C.muted;
    ctx.font = "10px system-ui";
    ctx.textAlign = "center";
    for (let mm = 0; mm <= 200; mm += 25) {
      const x = X(mm / 1000);
      ctx.beginPath(); ctx.moveTo(x, railY + 6); ctx.lineTo(x, railY + (mm % 50 ? 9 : 12)); ctx.stroke();
      if (mm % 50 === 0) ctx.fillText(mm === 200 ? "200 mm" : `${mm}`, mm === 200 ? x - 12 : x, railY + 22);
    }
    // home switch
    ctx.fillStyle = C.dark;
    ctx.fillRect(x0 - 6, railY - 8, 4, 14);
    const a = this.f?.axis;
    if (!a) return;
    const fault = a.state === "FAULT";
    const ref = a.ref, enc = a.pos, set = a.set;
    // setpoint marker (triangle above)
    const sx = X(Math.max(0, Math.min(STROKE, set)));
    ctx.fillStyle = C.sigB;
    ctx.beginPath(); ctx.moveTo(sx, railY - 22); ctx.lineTo(sx - 5, railY - 30); ctx.lineTo(sx + 5, railY - 30); ctx.fill();
    // carriage at REF
    const cx = X(Math.max(0, Math.min(STROKE, ref)));
    ctx.fillStyle = fault ? C.alarm : C.equip;
    ctx.strokeStyle = C.dark;
    ctx.fillRect(cx - 12, railY - 14, 24, 14);
    ctx.strokeRect(cx - 12, railY - 14, 24, 14);
    // backlash band (×1000) centred on the carriage
    const bl = (a.backlash ?? 0) * MAG;  // metres on the rail scale
    if (bl > 0) {
      const bw = X(bl) - X(0);
      ctx.strokeStyle = C.muted;
      ctx.setLineDash([2, 2]);
      ctx.strokeRect(cx - bw / 2, railY - 19, bw, 4);
      ctx.setLineDash([]);
    }
    // error arrow: encoder minus reference, ×1000 — at standstill only; while moving the
    // difference is dynamic following error, not positioning accuracy
    const moving = Math.abs(a.vel ?? 0) >= 1e-4;
    const err = moving ? 0 : (enc - ref) * MAG;
    const ex = X(Math.max(0, Math.min(STROKE, ref + err)));
    const errUm = (enc - ref) * 1e6;
    const big = !moving && Math.abs(errUm) > 15;
    ctx.strokeStyle = big ? C.alarm : C.accent;
    ctx.fillStyle = ctx.strokeStyle;
    ctx.lineWidth = 2;
    const ay = railY - 38;
    ctx.beginPath(); ctx.moveTo(cx, ay); ctx.lineTo(ex, ay); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(cx, ay - 4); ctx.lineTo(cx, ay + 4); ctx.stroke();
    if (Math.abs(ex - cx) > 4) {
      const d = Math.sign(ex - cx);
      ctx.beginPath(); ctx.moveTo(ex, ay); ctx.lineTo(ex - d * 6, ay - 4); ctx.lineTo(ex - d * 6, ay + 4); ctx.fill();
    }
    // readout
    ctx.font = "11px system-ui";
    ctx.textAlign = "left";
    ctx.fillStyle = C.fg;
    ctx.fillText(`REF ${(ref * 1e3).toFixed(3)} mm · set ${(set * 1e3).toFixed(3)} mm`, x0, 12);
    const stateEl = document.getElementById("axis-state");
    if (stateEl) {
      stateEl.textContent = `${a.state}${a.homed ? "" : " · not homed"}`;
      stateEl.classList.toggle("alarm", fault);
    }
    ctx.fillStyle = big ? C.alarm : C.muted;
    const errText = moving ? "moving (error shown at standstill)" : `${errUm >= 0 ? "+" : ""}${errUm.toFixed(1)} µm`;
    ctx.fillText(`enc − REF ${errText} · backlash ${((a.backlash ?? 0) * 1e6).toFixed(0)} µm`, x0, 26);
  }
}
