// Virtualised protocol log: only the visible rows exist in the DOM, so tens of thousands of
// lines stay smooth. Filters (device, level, text) work on an index of matching entries.

const MAX_ENTRIES = 20000;
const DROP = 2000;
const LEVELS = { info: 0, warn: 1, error: 2 };
const ARROW = { tx: "→", rx: "←", evt: "•", step: "" };
// Host side of the conversation in the sequence diagram; device lanes follow the cell layout.
const HOST_DEVICES = new Set(["HOST", "SEQ", "UI", "SCENARIO", "CLIENT"]);
const LANE_ORDER = ["SIM", "PSU1", "DMM1", "DUT", "REF1", "LOAD1", "ROBOT1", "FIXTURE1", "SCAN1", "TRAY", "BIN"];

export class ProtocolLog {
  constructor({ view, spacer, rows, devFilter, levelFilter, search, follow, count, onSelect }) {
    Object.assign(this, { view, spacer, rows, devFilter, levelFilter, search, followBtn: follow,
                          countEl: count, onSelect });
    this.entries = [];
    this.visible = [];          // indices into entries that pass the filter
    this.hiddenDevices = new Set();
    this.devices = new Set();
    this.minLevel = 0;
    this.query = "";
    this.follow = true;
    this.selected = null;       // entry object
    this.rowH = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--row")) || 18;
    this.dirty = true;

    view.addEventListener("scroll", () => {
      const atBottom = view.scrollTop + view.clientHeight >= view.scrollHeight - 2 * this.rowH;
      if (!atBottom && this.follow && !this._programmatic) this.setFollow(false);
      this._programmatic = false;
      this.dirty = true;
    });
    follow.addEventListener("click", () => this.setFollow(!this.follow));
    levelFilter.addEventListener("change", () => { this.minLevel = LEVELS[levelFilter.value]; this.refilter(); });
    search.addEventListener("input", () => { this.query = search.value.trim().toLowerCase(); this.refilter(); });
    rows.addEventListener("click", (e) => {
      const row = e.target.closest(".log-row");
      if (!row) return;
      const entry = this.entries[Number(row.dataset.i) - this.offset];
      if (entry) this.select(entry);
    });
    this.offset = 0;            // number of entries dropped from the front (keeps indices stable)
  }

  setFollow(on) {
    this.follow = on;
    this.followBtn.classList.toggle("on", on);
    this.followBtn.textContent = on ? "follow" : "paused";
    if (on) this.dirty = true;
  }

  clear() {
    this.entries = [];
    this.visible = [];
    this.offset = 0;
    this.selected = null;
    this.dirty = true;
  }

  add(entry) {
    entry.i = this.offset + this.entries.length;
    this.entries.push(entry);
    if (entry.device && !this.devices.has(entry.device)) this.addDevice(entry.device);
    if (this.matches(entry)) this.visible.push(entry.i);
    if (this.entries.length > MAX_ENTRIES) {
      this.entries.splice(0, DROP);
      this.offset += DROP;
      this.visible = this.visible.filter((i) => i >= this.offset);
    }
    this.dirty = true;
  }

  addDevice(device) {
    this.devices.add(device);
    const b = document.createElement("button");
    b.textContent = device;
    b.title = `show/hide ${device}`;
    b.addEventListener("click", () => {
      if (this.hiddenDevices.has(device)) this.hiddenDevices.delete(device);
      else this.hiddenDevices.add(device);
      b.classList.toggle("off", this.hiddenDevices.has(device));
      this.refilter();
    });
    const sorted = [...this.devFilter.children, b].sort((x, y) => x.textContent.localeCompare(y.textContent));
    this.devFilter.replaceChildren(...sorted);
  }

  matches(e) {
    if (e.device && this.hiddenDevices.has(e.device)) return false;
    if ((LEVELS[e.level] ?? 0) < this.minLevel && e.dir !== "step") return false;
    if (this.query && !(`${e.device} ${e.text} ${e.step_id ?? ""}`.toLowerCase().includes(this.query))) {
      return false;
    }
    return true;
  }

  refilter() {
    this.visible = this.entries.filter((e) => this.matches(e)).map((e) => e.i);
    this.dirty = true;
  }

  select(entry) {
    this.selected = entry;
    this.dirty = true;
    this.onSelect?.(entry);
  }

  // Called once per animation frame.
  render() {
    if (!this.dirty) return;
    this.dirty = false;
    const total = this.visible.length;
    this.spacer.style.height = `${total * this.rowH}px`;
    if (this.follow) {
      this._programmatic = true;
      this.view.scrollTop = this.view.scrollHeight;
    }
    const first = Math.max(0, Math.floor(this.view.scrollTop / this.rowH) - 5);
    const count = Math.ceil(this.view.clientHeight / this.rowH) + 10;
    const slice = this.visible.slice(first, first + count);
    if (this.mode === "seq") {
      this.currentLanes = this.lanes();
      this.seqHead();
    }
    this.rows.style.transform = `translateY(${first * this.rowH}px)`;
    const html = [];
    for (const idx of slice) {
      const e = this.entries[idx - this.offset];
      if (!e) continue;
      html.push(this.rowHtml(e));
    }
    this.rows.innerHTML = html.join("");
    this.countEl.textContent = `${total}/${this.entries.length + this.offset}`;
  }

  // ---- sequence-diagram mode ------------------------------------------------------------------
  // Same virtualised rows, drawn as a swimlane diagram: one lane per device plus the host lane.
  // tx = arrow host → device, rx = dashed arrow device → host with latency, evt = dot on the
  // lane, step result = band across all lanes. Lane geometry is shared by every row (CSS %).

  setMode(mode, headEl) {
    this.mode = mode;
    this.headEl = headEl;
    this.lanesKey = "";
    this.dirty = true;
  }

  lanes() {
    const seen = [...this.devices].filter((d) => !HOST_DEVICES.has(d));
    seen.sort((a, b) => (LANE_ORDER.indexOf(a) + 1 || 99) - (LANE_ORDER.indexOf(b) + 1 || 99) || a.localeCompare(b));
    return ["HOST", ...seen];
  }

  laneX(name) {
    const lanes = this.currentLanes;
    const k = Math.max(0, lanes.indexOf(HOST_DEVICES.has(name) ? "HOST" : name));
    return ((k + 0.5) / lanes.length) * 100;
  }

  seqHead() {
    const lanes = this.currentLanes;
    const key = lanes.join(",");
    if (!this.headEl || key === this.lanesKey) return;
    this.lanesKey = key;
    this.headEl.innerHTML = `<span>sim t [s]</span><div class="lanes">${lanes.map((l, k) =>
      `<span style="left:${((k + 0.5) / lanes.length) * 100}%">${l === "HOST" ? "host" : esc(l)}</span>`).join("")}</div>`;
    // lane lines as one background shared by every row
    const stops = lanes.map((_, k) => `transparent calc(${((k + 0.5) / lanes.length) * 100}% - 0.5px), var(--line) calc(${((k + 0.5) / lanes.length) * 100}% - 0.5px), var(--line) calc(${((k + 0.5) / lanes.length) * 100}% + 0.5px), transparent calc(${((k + 0.5) / lanes.length) * 100}% + 0.5px)`);
    this.view.style.setProperty("--lanes-bg", `linear-gradient(90deg, ${stops.join(", ")})`);
  }

  seqRowHtml(e) {
    const t = e.sim_t == null ? "" : e.sim_t.toFixed(3);
    const sel = this.selected === e ? " sel" : "";
    const lvl = e.level === "error" ? " error" : e.level === "warn" ? " warn" : "";
    let body;
    if (e.dir === "step") {
      const ok = e.verdict === "PASS" || e.verdict === "INFO";
      body = `<div class="seq-band ${ok ? "ok" : "bad"}">${ok ? "✓" : "✗"} ${esc(e.text)}</div>`;
    } else if (e.dir === "evt") {
      const x = this.laneX(e.device ?? "HOST");
      body = `<i class="seq-dot${lvl}" style="left:${x}%"></i><span class="seq-note${lvl}" style="left:calc(${x}% + 8px)">${esc(e.text)}</span>`;
    } else {
      const host = this.laneX("HOST"), dev = this.laneX(e.device ?? "HOST");
      const a = Math.min(host, dev), w = Math.max(0.5, Math.abs(dev - host));
      const label = e.dir === "rx" && e.latency_ms != null ? `${e.text} · ${e.latency_ms.toFixed(1)} ms` : e.text;
      body = `<div class="seq-arrow ${e.dir}${lvl}" style="left:${a}%;width:${w}%"><span title="${esc(e.text)}">${esc(label)}</span></div>`;
    }
    return `<div class="log-row seq${sel}" data-i="${e.i}"><span>${t}</span><div class="seq-lanes">${body}</div></div>`;
  }

  rowHtml(e) {
    if (this.mode === "seq") return this.seqRowHtml(e);
    let cls = e.dir;
    if (e.dir === "step") cls = e.verdict === "PASS" || e.verdict === "INFO" ? "step-pass" : "step-fail";
    else if (e.level === "error") cls += " error";
    else if (e.level === "warn") cls += " warn";
    if (this.selected === e) cls += " sel";
    const t = e.sim_t == null ? "" : e.sim_t.toFixed(3);
    const arrow = e.dir === "step" ? (cls === "step-pass" ? "✓" : "✗") : ARROW[e.dir] ?? "";
    const ms = e.latency_ms == null ? "" : e.latency_ms.toFixed(1);
    return `<div class="log-row ${cls}" data-i="${e.i}"><span>${t}</span><span>${arrow}</span>` +
      `<span>${esc(e.device ?? "")}</span><span title="${esc(e.text)}">${esc(e.text)}</span>` +
      `<span class="r">${ms}</span><span class="step">${esc(e.step_id ?? "")}</span></div>`;
  }

  download(kind) {
    const list = this.visible.map((i) => this.entries[i - this.offset]).filter(Boolean);
    let text;
    if (kind === "csv") {
      const head = "ts,sim_t,dir,device,text,latency_ms,level,step_id,unit_id";
      const rows = list.map((e) => [e.ts, e.sim_t, e.dir, e.device, e.text, e.latency_ms, e.level,
                                    e.step_id, e.unit_id].map(csv).join(","));
      text = [head, ...rows].join("\n");
    } else {
      text = list.map((e) => `${e.ts ?? ""} ${e.sim_t == null ? "" : e.sim_t.toFixed(3).padStart(9)} ` +
        `${(e.dir === "step" ? "step" : e.dir).padEnd(4)} ${(e.device ?? "").padEnd(8)} ${e.text}` +
        `${e.latency_ms == null ? "" : `  (${e.latency_ms.toFixed(1)} ms)`}` +
        `${e.step_id ? `  [${e.step_id}]` : ""}`).join("\n");
    }
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: kind === "csv" ? "text/csv" : "text/plain" }));
    a.download = `protocol.${kind}`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
}

function esc(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
}

function csv(v) {
  if (v == null) return "";
  const s = String(v);
  return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}
