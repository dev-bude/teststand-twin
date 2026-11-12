// Step timeline: handling stages and test steps as chips coloured by their result.

const STAGES_BEFORE = [["LOADING", "load"], ["SCANNING", "scan"]];
const STAGES_AFTER = [["UNLOADING", "unload"]];

export class Timeline {
  constructor(el) {
    this.el = el;
    this.chips = new Map();
  }

  setSteps(steps) {
    this.chips.clear();
    const make = (key, label, cls = "") => {
      const c = document.createElement("span");
      c.className = `chip ${cls}`;
      c.textContent = label;
      c.dataset.key = key;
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
    for (const c of this.chips.values()) {
      c.className = c.className.split(" ").filter((x) => x === "chip" || x === "stage").join(" ");
      c.title = "";
    }
  }

  stage(state) {
    // Mark handling stages as running/done from sequencer state changes.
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
    const c = this.chips.get(ev.step_id);
    if (!c) return;
    c.classList.remove("running", "PASS", "FAIL", "ERROR", "SKIPPED", "INFO");
    c.classList.add(ev.verdict);
    const ms = ev.measurements?.map((m) => `${m.name} = ${fmt(m.value)} ${m.unit}  [${m.lo ?? ""} .. ${m.hi ?? ""}]  ${m.verdict}`) ?? [];
    c.title = [`${ev.step_id}: ${ev.verdict}${ev.duration_ms != null ? ` (${ev.duration_ms} ms)` : ""}`,
               ...(ev.error ? [ev.error] : []), ...ms].join("\n");
  }

  highlight(stepId) {
    for (const c of this.chips.values()) c.classList.toggle("highlight", c.dataset.key === stepId);
  }
}

function fmt(v) {
  return Math.abs(v) >= 1000 || (Math.abs(v) < 0.01 && v !== 0) ? v.toExponential(3) : v.toFixed(3);
}
