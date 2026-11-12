import { ProtocolLog } from "./log.js";
import { Plots } from "./plots.js";
import { Timeline } from "./timeline.js";
import { CellView } from "./cell.js";
import { AxisView } from "./axisview.js";
import { Cell3D } from "./cell3d.js";
import { BatchView } from "./batch.js";
import { initialTheme, setTheme } from "./theme.js";

const $ = (id) => document.getElementById(id);

setTheme(initialTheme());
const plots = new Plots($("plot-stack"));
const cell = new CellView($("cell"), $("joints"));
const axisView = new AxisView($("axisview"));
let cell3d = null;
try {
  cell3d = new Cell3D($("cell3d"));
} catch (e) {
  console.warn("3D view unavailable, using 2D", e);
}

function setView(view) {
  const is3d = view === "3d" && cell3d;
  $("cell3d").hidden = !is3d;
  $("cell").hidden = !!is3d;
  if (cell3d) cell3d.active = !!is3d;
  $("view-3d").classList.toggle("on", !!is3d);
  $("view-2d").classList.toggle("on", !is3d);
  $("view-3d").disabled = !cell3d;
  $("cell-hint").textContent = is3d ? "drag to orbit · wheel to zoom · grid 50 mm" : "top view · grid 50 mm";
  cell.dirty = true;
  try { localStorage.setItem("view", is3d ? "3d" : "2d"); } catch { /* private mode */ }
}
$("view-3d").addEventListener("click", () => setView("3d"));
$("view-2d").addEventListener("click", () => setView("2d"));
setView((() => { try { return localStorage.getItem("view") || "3d"; } catch { return "3d"; } })());
const timeline = new Timeline($("chips"), $("details"), {
  onFilterLog: (stepId) => {
    $("search").value = stepId;
    $("search").dispatchEvent(new Event("input"));
  },
  onSelectStep: (stepId) => {
    const band = plots.bands.findLast?.((b) => b.id === stepId) ?? plots.bands.filter((b) => b.id === stepId).pop();
    if (band) plots.setMarker(band.t0);
  },
});
const log = new ProtocolLog({
  view: $("log-view"), spacer: $("log-spacer"), rows: $("log-rows"), devFilter: $("dev-filter"),
  levelFilter: $("level-filter"), search: $("search"), follow: $("follow"), count: $("log-count"),
  onSelect: (e) => {
    timeline.highlight(e.step_id);
    if (e.sim_t != null) plots.setMarker(e.sim_t);
  },
});

let replay = false;   // showing a stored run instead of live data
let lastSimT = null;
let faultsActive = new Set();

// ---- live events ---------------------------------------------------------------------------

const handlers = {
  hello(ev) {
    timeline.setSteps(ev.steps, ev.limits);
    plots.setLimits(ev.limits);
    $("speed").value = String(ev.speed);
    setState(ev.state);
    buildFaults(ev.faults_available, ev.faults);
    handlers.ready({ problem: ev.not_ready });
    buildScenarios(ev.scenarios ?? []);
    refreshRuns();
  },
  telemetry(ev) {
    lastSimT = ev.t;
    $("simt").textContent = `t = ${ev.t.toFixed(3)} s`;
    if (!replay) {
      cell.update(ev);
      cell3d?.update(ev);
      axisView.update(ev);
      plots.push(ev);
    }
  },
  log(ev) {
    if (!replay) log.add(ev);
  },
  state(ev) {
    setState(ev.state);
    if (!replay) timeline.stage(ev.state);
  },
  step(ev) {
    if (replay) return;
    if (ev.event === "start") {
      timeline.stepStart(ev.step_id);
      plots.stepStart(ev.step_id, ev.sim_t);
      return;
    }
    timeline.stepEnd(ev);
    plots.stepEnd(ev.step_id, ev.sim_t, ev.verdict);
    log.add(stepEntry(ev, lastSimT));
  },
  unit(ev) {
    if (ev.event === "start") {
      if (!replay) {
        timeline.reset();
        plots.setBands([]);
        plots.setMarker(null);
      }
      $("unit").textContent = ev.serial ?? "—";
      showVerdict(null);
    } else {
      $("unit").textContent = ev.serial ?? "—";
      showVerdict(ev.verdict);
      refreshRuns();
    }
  },
  faults(ev) {
    faultsActive = new Set(ev.faults);
    for (const b of $("faults").children) b.classList.toggle("on", faultsActive.has(b.dataset.name));
  },
  ready(ev) {
    $("recover").classList.toggle("attention", !!ev.problem);
    $("recover").title = ev.problem ? `Cell not ready: ${ev.problem}` : "Reset robot/fixture, clear stranded unit";
  },
  batch_progress(ev) {
    batchView.progress(ev);
  },
  speed(ev) {
    $("speed").value = String(ev.speed);
  },
  scenario(ev) {
    narration(ev);
  },
  error(ev) {
    log.add({ dir: "evt", device: "UI", text: ev.text, level: "error", sim_t: lastSimT });
  },
};

function connect() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.onopen = () => setConn(true);
  ws.onclose = () => {
    setConn(false);
    setTimeout(connect, 1000);
  };
  ws.onmessage = (msg) => {
    const ev = JSON.parse(msg.data);
    handlers[ev.type]?.(ev);
  };
}

function frame() {
  // Nothing of the cell page is drawn while the batch view covers it: a hidden WebGL scene at
  // 60 fps costs CPU that the batch simulators need.
  if (!document.querySelector("main.grid").hidden) {
    log.render();
    plots.render();
    if ($("cell").hidden) cell3d?.render();
    else cell.render();
    axisView.render();
  }
  requestAnimationFrame(frame);
}

// ---- helpers ---------------------------------------------------------------------------------

function setConn(on) {
  $("conn").textContent = on ? "online" : "offline";
  $("conn").className = `pill ${on ? "on" : "off"}`;
}

function setState(state) {
  $("state").textContent = state;
}

function showVerdict(v) {
  const el = $("verdict");
  el.className = `pill ${v ?? ""} ${v ? "" : "hidden"}`;
  el.textContent = v ?? "";
}

function stepEntry(ev, simT) {
  const ms = (ev.measurements ?? [])
    .filter((m) => m.verdict !== "INFO")
    .map((m) => `${m.name}=${m.value.toPrecision(4)}${m.unit ? " " + m.unit : ""}${m.verdict === "FAIL" ? " ✗" : ""}`);
  const text = `${ev.step_id} ${ev.verdict}${ev.error ? `: ${ev.error}` : ""}${ms.length ? "  " + ms.join(", ") : ""}`;
  return { dir: "step", device: "SEQ", text, level: ev.verdict === "PASS" ? "info" : "error",
           verdict: ev.verdict, step_id: ev.step_id, unit_id: ev.unit_id, sim_t: simT };
}

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = (await res.json().catch(() => ({}))).detail ?? res.statusText;
    handlers.error({ text: `${path}: ${detail}` });
    throw new Error(detail);
  }
  return res.json();
}

// ---- scenarios + narration banner ---------------------------------------------------------------

function buildScenarios(list) {
  $("scenarios").replaceChildren(...list.map((sc) => {
    const b = document.createElement("button");
    b.textContent = sc.title;
    b.title = sc.narration.join("\n");
    b.dataset.name = sc.name;
    b.addEventListener("click", () => {
      if (replay) stopReplay();
      api(`/api/scenarios/${sc.name}`, {}).catch(() => {});
    });
    return b;
  }));
}

let narrationTimer = null;
function narration(ev) {
  const el = $("narration");
  const esc = (s) => String(s).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c]);
  for (const b of $("scenarios").children) b.classList.toggle("running", ev.event !== "end" && b.dataset.name === ev.name);
  if (ev.event === "start") {
    clearTimeout(narrationTimer);
    el.className = "narration";
    el.innerHTML = `<h4>Scenario: ${esc(ev.title)}<span class="close" title="close">✕</span></h4>` +
      `<ol>${ev.narration.map((l) => `<li>${esc(l)}</li>`).join("")}</ol><div class="events"></div>`;
    el.querySelector(".close").onclick = () => el.classList.add("hidden");
  } else if (ev.event === "fault") {
    el.querySelector(".events")?.insertAdjacentHTML("beforeend",
      `<div>fault injected: <b>${esc(ev.name)}</b> ${ev.at === "start" ? "at start" : `before ${esc(ev.at.slice(5))}`}</div>`);
    log.add({ dir: "evt", device: "SCENARIO", text: `fault injected: ${ev.name} (${ev.at})`, level: "warn", sim_t: lastSimT });
  } else if (ev.event === "recovering") {
    el.querySelector(".events")?.insertAdjacentHTML("beforeend",
      "<div>error state held for 3 s · <b>recovering</b>: robot reset, cell cleared, unit retested</div>");
  } else if (ev.event === "end") {
    el.classList.add(ev.passed ? "ok" : "bad");
    el.insertAdjacentHTML("beforeend", `<div class="result">${ev.passed
      ? "✓ outcome as expected"
      : `✗ unexpected: ${esc(ev.failures.join("; "))}`}</div>`);
    narrationTimer = setTimeout(() => el.classList.add("hidden"), 20000);
  }
}

function buildFaults(available, active) {
  faultsActive = new Set(active);
  $("faults").replaceChildren(...available.map((name) => {
    const b = document.createElement("button");
    b.textContent = name.toLowerCase().replace(/_/g, " ");
    b.dataset.name = name;
    b.classList.toggle("on", faultsActive.has(name));
    b.addEventListener("click", () => api("/api/faults", { name, on: !faultsActive.has(name) }).catch(() => {}));
    return b;
  }));
}

async function refreshRuns() {
  const units = await api("/api/units?limit=50").catch(() => []);
  const sel = $("runs");
  const current = sel.value;
  sel.replaceChildren(new Option("— replay a stored run —", ""), ...units.map((u) =>
    new Option(`#${u.id} ${u.serial} ${u.verdict ?? "…"} ${(u.started_at ?? "").slice(11, 19)}`, u.id)));
  sel.value = current;
}

// ---- replay ------------------------------------------------------------------------------------

async function startReplay(id) {
  const [detail, rows, frames] = await Promise.all([
    api(`/api/units/${id}`), api(`/api/units/${id}/log`), api(`/api/units/${id}/telemetry`),
  ]);
  replay = true;
  $("mode").textContent = `REPLAY #${id}`;
  $("mode").className = "pill replay";
  $("live").disabled = false;
  $("report").hidden = false;
  $("report").href = `/api/units/${id}/report`;
  log.clear();
  plots.clear();
  plots.frozen = true;
  plots.setMarker(null);
  for (const f of frames) plots.push(f);
  for (const r of rows) log.add({ ...r, ts: r.ts?.slice(11) });
  timeline.reset();
  const byStep = new Map();
  for (const s of detail.steps) {
    // Rows are per measurement (INFO = no limit); the step passes unless a row failed or the
    // step has a step-level row (no measurement name) such as ERROR or SKIPPED.
    const prev = byStep.get(s.step_id) ?? { step_id: s.step_id, verdict: s.name ? "PASS" : s.verdict,
                                            measurements: [], error: s.error, duration_ms: s.duration_ms };
    if (s.name) prev.measurements.push({ name: s.name, value: s.value, unit: s.unit, lo: s.lo, hi: s.hi, verdict: s.verdict });
    if (s.verdict === "FAIL" || s.verdict === "ERROR") prev.verdict = s.verdict;
    byStep.set(s.step_id, prev);
  }
  for (const ev of byStep.values()) timeline.stepEnd(ev);
  // Step bands from the protocol log: first and last line of each step in simulation time.
  const spans = new Map();
  for (const r of rows) {
    if (!r.step_id || r.sim_t == null) continue;
    const sp = spans.get(r.step_id) ?? { id: r.step_id, t0: r.sim_t, t1: r.sim_t, verdict: byStep.get(r.step_id)?.verdict };
    sp.t0 = Math.min(sp.t0, r.sim_t);
    sp.t1 = Math.max(sp.t1, r.sim_t);
    spans.set(r.step_id, sp);
  }
  plots.setBands([...spans.values()].sort((a, b) => a.t0 - b.t0));
  if (frames.length) {
    cell.update(frames[frames.length - 1]);
    cell3d?.update(frames[frames.length - 1]);
    axisView.update(frames[frames.length - 1]);
  }
  $("unit").textContent = detail.unit.serial;
  showVerdict(detail.unit.verdict);
  log.setFollow(false);
  if (!frames.length) handlers.error({ text: `unit #${id} has no telemetry (LOCKSTEP run)` });
}

function stopReplay() {
  replay = false;
  $("mode").textContent = "LIVE";
  $("mode").className = "pill";
  $("live").disabled = true;
  $("report").hidden = true;
  $("runs").value = "";
  log.clear();
  plots.clear();
  plots.frozen = false;
  plots.setMarker(null);
  timeline.reset();
  log.setFollow(true);
}

// ---- controls ----------------------------------------------------------------------------------

for (let s = 1; s <= 8; s++) $("slot").append(new Option(`slot ${s}`, s));
$("run").addEventListener("click", () => {
  if (replay) stopReplay();
  api("/api/run", { serial: $("serial").value.trim() || null, slot: Number($("slot").value),
                    params: JSON.parse($("part").value) }).catch(() => {});
});
$("abort").addEventListener("click", () => api("/api/abort", {}).catch(() => {}));
$("recover").addEventListener("click", () => api("/api/recover", {}).catch(() => {}));
$("speed").addEventListener("change", () => api("/api/speed", { speed: Number($("speed").value) }).catch(() => {}));
$("runs").addEventListener("change", () => { if ($("runs").value) startReplay($("runs").value); });
$("live").addEventListener("click", stopReplay);
const batchView = new BatchView($("batch-view"), api);
$("view-batch").addEventListener("click", () => {
  const show = $("batch-view").hidden;
  $("batch-view").hidden = !show;
  document.querySelector("main.grid").hidden = show;
  $("view-batch").classList.toggle("on", show);
  $("view-batch").textContent = show ? "Cell" : "Batch";
  if (show) batchView.show();
  else {
    plots.resize();
    log.dirty = plots.dirty = cell.dirty = axisView.dirty = true;
  }
});
$("theme").addEventListener("click", () =>
  setTheme(document.documentElement.dataset.theme === "dark" ? "isa" : "dark"));
$("dl-log").addEventListener("click", () => log.download("log"));
$("dl-csv").addEventListener("click", () => log.download("csv"));

// ---- operator console: raw protocol lines to the twin -------------------------------------------
const QUICK = [
  "*IDN?", "ROBOT1:HOME", "ROBOT1:PICK 1", "ROBOT1:PLACE FIXTURE", "ROBOT1:PICK FIXTURE",
  "ROBOT1:PLACE BIN_PASS", "ROBOT1:Z DOWN", "ROBOT1:Z UP", "ROBOT1:GRIP CLOSE", "ROBOT1:GRIP OPEN",
  "TRAY:LOAD 1 SN-MANUAL", "FIXTURE1:CLAMP", "FIXTURE1:UNCLAMP", "PSU1:VOLT 24", "PSU1:OUTP ON",
  "DUT:AXIS:ENABLE ON", "DUT:AXIS:HOME", "DUT:AXIS:MOVE:ABS 150", "DUT:AXIS:POS?", "SYST:ERR?",
];
const history = [];
let histPos = 0;
async function sendCommand(line) {
  line = line.trim();
  if (!line) return;
  history.push(line);
  histPos = history.length;
  const out = $("console-out");
  const esc = (s) => String(s).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c]);
  out.insertAdjacentHTML("beforeend", `<div class="q">→ ${esc(line)}</div>`);
  out.scrollTop = out.scrollHeight;
  try {
    const r = await api("/api/command", { line });
    const text = r.reply ?? r.error ?? "(no reply)";
    const bad = r.reply == null || String(r.reply).startsWith("ERR ");
    out.insertAdjacentHTML("beforeend", `<div class="a${bad ? " err" : ""}">← ${esc(text)}` +
      `${r.latency_ms != null ? ` <small>${r.latency_ms} ms</small>` : ""}</div>`);
  } catch {
    out.insertAdjacentHTML("beforeend", `<div class="a err">← request failed</div>`);
  }
  while (out.children.length > 60) out.firstChild.remove();
  out.scrollTop = out.scrollHeight;
}
$("console-in").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    sendCommand(e.target.value);
    e.target.value = "";
  } else if (e.key === "ArrowUp" && histPos > 0) {
    e.target.value = history[--histPos];
    e.preventDefault();
  } else if (e.key === "ArrowDown") {
    histPos = Math.min(history.length, histPos + 1);
    e.target.value = history[histPos] ?? "";
    e.preventDefault();
  }
});
$("console-quick").replaceChildren(...QUICK.map((q) => {
  const b = document.createElement("button");
  b.textContent = q;
  b.title = "send";
  b.addEventListener("click", () => sendCommand(q));
  return b;
}));
cell3d?.onTableClick?.((x, y) => sendCommand(`ROBOT1:MOVE ${Math.round(x * 1000)} ${Math.round(y * 1000)}`));
const listHead = $("log-head").innerHTML;
function setLogMode(mode) {
  $("log-list").classList.toggle("on", mode === "list");
  $("log-seq").classList.toggle("on", mode === "seq");
  $("log-head").classList.toggle("seq", mode === "seq");
  $("log-view").classList.toggle("seq", mode === "seq");
  if (mode === "list") $("log-head").innerHTML = listHead;
  log.setMode(mode, $("log-head"));
}
$("log-list").addEventListener("click", () => setLogMode("list"));
$("log-seq").addEventListener("click", () => setLogMode("seq"));

connect();
requestAnimationFrame(frame);
plots.resize();
