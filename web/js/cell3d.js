// 3D view of the cell (three.js). The robot is a SCARA, which is exactly the simulated
// kinematics: two horizontal revolute joints (J1, J2) and a vertical quill for Z. Everything is
// driven by telemetry: joint angles, continuous Z lift and gripper closure, fixture jaw closure,
// units in tray / gripper / fixture / bins, DUT carriage position.
// Same ISA-101 rules as the 2D view: grey equipment, colour only for abnormal states.

import * as THREE from "three";
import { OrbitControls } from "../vendor/OrbitControls.js";
import { css, onThemeChange } from "./theme.js";

const L1 = 0.30, L2 = 0.25;
const ST = { FIXTURE: [0.40, 0.10], BIN_PASS: [0.25, -0.30], BIN_FAIL: [-0.10, -0.35], HOME: [0.30, 0.20],
             BUFFER: [0.40, 0.00] };
const slot = (k) => [-0.20 + 0.05 * k, 0.30];
const UNIT = 0.022;
const H = {  // heights [m]
  tray: 0.015, fixture: 0.04, binFloor: 0.004,
  j1: 0.30, link1: 0.325, link2: 0.385, tipUp: 0.16, tipDown: 0.072,
};
const TRAIL_S = 1.5;
const TRAIL_MAX = 256;
const W = ([x, y], h = 0) => new THREE.Vector3(x, h, -y);   // cell (x, y) → three (x, up, -y)

export class Cell3D {
  constructor(container) {
    this.container = container;
    this.f = null;
    this.trail = [];
    this.active = false;
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(devicePixelRatio);
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    container.append(this.renderer.domElement);
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(38, 1, 0.01, 20);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.maxPolarAngle = Math.PI * 0.47;   // stay above the table
    this.controls.minDistance = 0.4;
    this.controls.maxDistance = 3;
    this.resetView();
    this.labels = {};
    this.build();
    this.theme();
    onThemeChange(() => this.theme());
    new ResizeObserver(() => this.resize()).observe(container);
  }

  // Click (not drag) on the table -> callback with the cell coordinates in metres.
  onTableClick(fn) {
    const el = this.renderer.domElement;
    const ray = new THREE.Raycaster();
    const plane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
    let down = null;
    el.addEventListener("pointerdown", (e) => { down = [e.clientX, e.clientY]; });
    el.addEventListener("pointerup", (e) => {
      if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 4) return;
      const r = el.getBoundingClientRect();
      const ndc = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      ray.setFromCamera(ndc, this.camera);
      const hit = new THREE.Vector3();
      if (ray.ray.intersectPlane(plane, hit)) fn(hit.x, -hit.z);   // three (x, -z) -> cell (x, y)
    });
    el.title = "drag: orbit · wheel: zoom · click on the table: move the robot there";
  }

  resetView() {
    // Operator's position: in front of the bins, looking across the robot towards the tray.
    this.camera.position.set(0.62, 0.78, 0.98);
    this.controls.target.set(0.08, 0.05, -0.02);
    this.controls.update();
  }

  // ---- scene -----------------------------------------------------------------------------------

  mat(key, opts = {}) {
    const m = new THREE.MeshStandardMaterial({ roughness: 0.75, metalness: 0.1, ...opts });
    m.userData.key = key;
    (this.mats ??= []).push(m);
    return m;
  }

  mesh(geo, mat, { cast = true, receive = false } = {}) {
    const m = new THREE.Mesh(geo, mat);
    m.castShadow = cast;
    m.receiveShadow = receive;
    return m;
  }

  build() {
    const S = this.scene;
    this.M = {
      table: this.mat("--panel-2"), plate: this.mat("--equip-light"), equip: this.mat("--equip"),
      dark: this.mat("--equip-dark"), unit: this.mat("--unit"), pass: this.mat("--pass"),
      fail: this.mat("--alarm"), link2: this.mat("--equip"), jawL: this.mat("--equip-dark"),
      jawR: this.mat("--equip-dark"), carriage: this.mat("--equip-dark"),
    };
    S.add(new THREE.HemisphereLight(0xffffff, 0x666666, 1.6));
    const sun = new THREE.DirectionalLight(0xffffff, 1.4);
    sun.position.set(0.6, 1.4, 0.5);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    Object.assign(sun.shadow.camera, { left: -0.7, right: 0.7, top: 0.7, bottom: -0.7, near: 0.1, far: 3 });
    sun.shadow.bias = -0.0005;
    S.add(sun);

    // table + 50 mm grid
    const table = this.mesh(new THREE.BoxGeometry(1.0, 0.02, 0.9), this.M.table, { cast: false, receive: true });
    table.position.set(0.14, -0.01, 0.03);
    S.add(table);

    // tray
    const tray = this.mesh(new THREE.BoxGeometry(0.43, H.tray, 0.06), this.M.plate, { receive: true });
    tray.position.copy(W([-0.025, 0.30], H.tray / 2));
    S.add(tray);
    for (let k = 0; k < 8; k++) {
      const pocket = this.mesh(new THREE.BoxGeometry(0.03, 0.002, 0.03), this.M.dark, { cast: false });
      pocket.position.copy(W(slot(k), H.tray + 0.001));
      S.add(pocket);
    }
    this.trayUnits = Array.from({ length: 8 }, (_, k) => this.unitMesh(W(slot(k), H.tray + UNIT / 2)));

    // fixture: base, jaws, DUT axis rail with carriage
    const [fx, fy] = ST.FIXTURE;
    const base = this.mesh(new THREE.BoxGeometry(0.10, H.fixture, 0.08), this.M.plate, { receive: true });
    base.position.copy(W([fx, fy], H.fixture / 2));
    S.add(base);
    this.jaws = [this.M.jawL, this.M.jawR].map((m) => {
      const j = this.mesh(new THREE.BoxGeometry(0.012, 0.03, 0.044), m);
      S.add(j);
      return j;
    });
    const rail = this.mesh(new THREE.BoxGeometry(0.09, 0.006, 0.008), this.M.dark);
    rail.position.copy(W([fx, fy - 0.033], H.fixture + 0.003));
    S.add(rail);
    this.carriage = this.mesh(new THREE.BoxGeometry(0.012, 0.012, 0.014), this.M.carriage);
    S.add(this.carriage);
    this.fixtureUnit = this.unitMesh(W([fx, fy], H.fixture + UNIT / 2));
    // staging nest for the next unit (pipelined handling)
    const nest = this.mesh(new THREE.BoxGeometry(0.05, 0.02, 0.05), this.M.plate, { receive: true });
    nest.position.copy(W(ST.BUFFER, 0.01));
    S.add(nest);
    this.bufferUnit = this.unitMesh(W(ST.BUFFER, 0.02 + UNIT / 2));

    // bins: open boxes with a verdict-coloured rim
    this.binUnits = {};
    for (const [name, rim] of [["BIN_PASS", this.M.pass], ["BIN_FAIL", this.M.fail]]) {
      const [bx, by] = ST[name];
      const g = new THREE.Group();
      const floor = this.mesh(new THREE.BoxGeometry(0.09, 0.004, 0.09), this.M.plate, { receive: true });
      floor.position.y = 0.002;
      g.add(floor);
      for (const [w, d, x, z] of [[0.09, 0.004, 0, 0.043], [0.09, 0.004, 0, -0.043], [0.004, 0.09, 0.043, 0], [0.004, 0.09, -0.043, 0]]) {
        const wall = this.mesh(new THREE.BoxGeometry(w, 0.05, d), this.M.equip);
        wall.position.set(x, 0.025, z);
        g.add(wall);
        const top = this.mesh(new THREE.BoxGeometry(w + 0.001, 0.004, d + 0.001), rim, { cast: false });
        top.position.set(x, 0.052, z);
        g.add(top);
      }
      g.position.copy(W([bx, by]));
      S.add(g);
      this.binUnits[name] = Array.from({ length: 9 }, (_, i) =>
        this.unitMesh(W([bx - 0.024 + (i % 3) * 0.024, by + 0.024 - Math.floor(i / 3) * 0.024], H.binFloor + UNIT / 2)));
    }

    // SCARA robot
    const column = this.mesh(new THREE.CylinderGeometry(0.06, 0.075, H.j1, 40), this.M.plate);
    column.position.y = H.j1 / 2;
    S.add(column);
    const foot = this.mesh(new THREE.CylinderGeometry(0.1, 0.1, 0.012, 40), this.M.dark);
    foot.position.y = 0.006;
    S.add(foot);
    this.j1 = new THREE.Group();
    this.j1.position.y = H.j1;
    S.add(this.j1);
    const hub1 = this.mesh(new THREE.CylinderGeometry(0.058, 0.058, 0.06, 40), this.M.dark);
    hub1.position.y = 0.03;
    this.j1.add(hub1);
    this.j1.add(this.linkMesh(L1, 0.07, 0.05, H.link1 - H.j1, this.M.equip));
    this.j2 = new THREE.Group();
    this.j2.position.x = L1;
    this.j1.add(this.j2);
    const hub2 = this.mesh(new THREE.CylinderGeometry(0.045, 0.045, 0.09, 40), this.M.dark);
    hub2.position.y = (H.link1 + H.link2) / 2 - H.j1;
    this.j2.add(hub2);
    this.j2.add(this.linkMesh(L2, 0.056, 0.045, H.link2 - H.j1, this.M.link2));
    // quill (Z axis) slides through the end of link 2
    this.quill = new THREE.Group();
    this.quill.position.x = L2;
    this.j2.add(this.quill);
    const shaft = this.mesh(new THREE.CylinderGeometry(0.011, 0.011, 0.3, 20), this.M.plate);
    shaft.position.y = 0.15;
    this.quill.add(shaft);
    const head = this.mesh(new THREE.BoxGeometry(0.03, 0.022, 0.05), this.M.dark);
    head.position.y = 0.011;
    this.quill.add(head);
    this.fingers = [-1, 1].map(() => {
      const f = this.mesh(new THREE.BoxGeometry(0.014, 0.034, 0.006), this.M.dark);
      f.position.y = -0.017;
      this.quill.add(f);
      return f;
    });
    this.heldUnit = this.mesh(new THREE.BoxGeometry(UNIT, UNIT, UNIT), this.M.unit);
    this.heldUnit.position.y = -0.024;
    this.quill.add(this.heldUnit);

    // intent: target ring, path, trail
    this.target = new THREE.Mesh(new THREE.RingGeometry(0.018, 0.024, 40),
      new THREE.MeshBasicMaterial({ side: THREE.DoubleSide, transparent: true, opacity: 0.9 }));
    this.target.rotation.x = -Math.PI / 2;
    S.add(this.target);
    // Fixed-size buffers, updated in place (no reallocation per frame).
    this.path = new THREE.Line(lineGeometry(2), new THREE.LineDashedMaterial({ dashSize: 0.015, gapSize: 0.01 }));
    S.add(this.path);
    this.trailLine = new THREE.Line(lineGeometry(TRAIL_MAX), new THREE.LineBasicMaterial({ transparent: true, opacity: 0.6 }));
    this.trailLine.frustumCulled = false;
    S.add(this.trailLine);
    this.burst = new THREE.Mesh(new THREE.RingGeometry(0.03, 0.045, 32),
      new THREE.MeshBasicMaterial({ side: THREE.DoubleSide, transparent: true, opacity: 0.85 }));
    this.burst.rotation.x = -Math.PI / 2;
    S.add(this.burst);

    // HTML labels and the operation caption
    // Labels sit off to the side on a thin leader line, so they never cover the equipment.
    this.overlay = document.createElement("div");
    this.overlay.className = "labels3d";
    this.container.append(this.overlay);
    const svgNS = "http://www.w3.org/2000/svg";
    this.leaders = document.createElementNS(svgNS, "svg");
    this.overlay.append(this.leaders);
    for (const [key, text] of [["tray", "TRAY"], ["fixture", "FIXTURE"], ["pass", "PASS"], ["fail", "FAIL"]]) {
      const el = document.createElement("span");
      el.textContent = text;
      this.overlay.append(el);
      const line = document.createElementNS(svgNS, "polyline");
      const dot = document.createElementNS(svgNS, "circle");
      dot.setAttribute("r", "2.5");
      this.leaders.append(line, dot);
      this.labels[key] = { el, line, dot };
    }
    this.caption = document.createElement("div");
    this.caption.className = "caption3d";
    this.container.append(this.caption);
    const reset = document.createElement("button");
    reset.className = "reset3d";
    reset.textContent = "reset view";
    reset.addEventListener("click", () => this.resetView());
    this.container.append(reset);
  }

  linkMesh(len, width, height, y, mat) {
    // Box body with rounded ends (cylinders), from the joint (x = 0) to x = len.
    const g = new THREE.Group();
    const body = this.mesh(new THREE.BoxGeometry(len, height, width), mat);
    body.position.set(len / 2, y, 0);
    g.add(body);
    for (const x of [0, len]) {
      const end = this.mesh(new THREE.CylinderGeometry(width / 2, width / 2, height, 32), mat);
      end.position.set(x, y, 0);
      g.add(end);
    }
    return g;
  }

  unitMesh(pos) {
    const m = this.mesh(new THREE.BoxGeometry(UNIT, UNIT, UNIT), this.M.unit);
    m.position.copy(pos);
    m.visible = false;
    this.scene.add(m);
    return m;
  }

  theme() {
    const bg = new THREE.Color(css("--panel-2"));
    this.scene.background = bg;
    for (const m of this.mats) m.color.set(css(m.userData.key));
    // GridHelper bakes its colours in: rebuild it for the theme.
    if (this.grid) this.scene.remove(this.grid);
    this.grid = new THREE.GridHelper(0.9, 18, css("--faint"), css("--line"));
    this.grid.position.set(0.14, 0.0005, 0.03);
    this.scene.add(this.grid);
    const accent = new THREE.Color(css("--accent"));
    this.target.material.color = accent;
    this.path.material.color = accent;
    this.trailLine.material.color = accent;
    this.burst.material.color = new THREE.Color(css("--alarm"));
    this.alarm = new THREE.Color(css("--alarm"));
    this.normalLink = new THREE.Color(css("--equip"));
  }

  // ---- update from telemetry ----------------------------------------------------------------------

  update(f) {
    this.f = f;
    const r = f.robot;
    if (!r) return;
    this.j1.rotation.y = r.j1;
    this.j2.rotation.y = r.j2;
    const zl = r.zl ?? (r.z === "UP" ? 1 : 0);
    const tip = H.tipDown + (H.tipUp - H.tipDown) * zl;
    this.quill.position.y = tip - H.j1;
    const gl = r.gl ?? (r.gripper === "CLOSED" ? 1 : 0);
    const closedGap = r.unit ? UNIT / 2 + 0.003 : 0.006;
    const gap = 0.024 + (closedGap - 0.024) * gl;
    this.fingers.forEach((fg, i) => { fg.position.z = (i ? 1 : -1) * gap; });
    this.heldUnit.visible = !!r.unit;
    const err = r.state === "ERROR";
    this.M.link2.color.copy(err ? this.alarm : this.normalLink);
    this.M.link2.emissive = err ? this.alarm.clone().multiplyScalar(0.35) : new THREE.Color(0);

    const toolXY = [L1 * Math.cos(r.j1) + L2 * Math.cos(r.j1 + r.j2), L1 * Math.sin(r.j1) + L2 * Math.sin(r.j1 + r.j2)];
    const toolPos = W(toolXY, tip);
    if (this.trail.length && f.t < this.trail[this.trail.length - 1].t) this.trail = [];
    this.trail.push({ t: f.t, p: toolPos });
    while (this.trail.length && f.t - this.trail[0].t > TRAIL_S) this.trail.shift();
    while (this.trail.length > TRAIL_MAX) this.trail.shift();
    setPoints(this.trailLine.geometry, this.trail.map((x) => x.p));

    const going = r.op && r.tx != null && !err;
    this.target.visible = this.path.visible = !!going;
    if (going) {
      const tgt = W([r.tx, r.ty], 0.002);
      this.target.position.copy(tgt);
      setPoints(this.path.geometry, [W(toolXY, 0.003), tgt]);
      this.path.computeLineDistances();
    }
    this.burst.visible = err;
    if (err) this.burst.position.copy(W(toolXY, 0.003));

    // units
    (f.tray ?? []).forEach((s, k) => { this.trayUnits[k].visible = !!s; });
    const fx = f.fixture ?? {};
    this.fixtureUnit.visible = !!fx.unit;
    this.bufferUnit.visible = !!f.buffer;
    const jaw = fx.jaw ?? (fx.state === "CLAMPED" ? 1 : 0);
    const jg = 0.03 + (0.017 - 0.03) * jaw;
    const [fxX, fxY] = ST.FIXTURE;
    this.jaws[0].position.copy(W([fxX - jg, fxY], H.fixture + 0.015));
    this.jaws[1].position.copy(W([fxX + jg, fxY], H.fixture + 0.015));
    const jawColor = new THREE.Color(css(fx.state === "FAULT" ? "--alarm" : "--equip-dark"));
    this.M.jawL.color.copy(jawColor);
    this.M.jawR.color.copy(jawColor);
    const pos = Math.max(0, Math.min(0.2, f.axis?.ref ?? 0));
    this.carriage.position.copy(W([fxX - 0.045 + 0.09 * pos / 0.2, fxY - 0.033], H.fixture + 0.012));
    this.M.carriage.color.set(css(f.axis?.state === "FAULT" ? "--alarm" : "--equip-dark"));
    for (const [name, key] of [["BIN_PASS", "pass"], ["BIN_FAIL", "fail"]]) {
      const n = f.bins?.[key] ?? 0;
      this.binUnits[name].forEach((m, i) => { m.visible = i < n; });
    }

    // labels and caption
    this.labelText = {
      tray: "TRAY",
      fixture: `FIXTURE · ${fx.state ?? ""}`,
      pass: `PASS · ${f.bins?.pass ?? 0}`,
      fail: `FAIL · ${f.bins?.fail ?? 0}`,
    };
    this.labels.fixture.el.classList.toggle("alarm", fx.state === "FAULT");
    let text;
    if (err) text = "ROBOT ERROR — collision, press Recover";
    else if (r.op) text = `${r.op.replace("SLOT", "slot ")}${r.unit ? `  ·  holding ${r.unit}` : ""}`;
    else text = `robot idle${r.unit ? ` · holding ${r.unit}` : ""}`;
    this.caption.textContent = text;
    this.caption.classList.toggle("alarm", err);
  }

  // ---- frame ----------------------------------------------------------------------------------------

  resize() {
    const w = this.container.clientWidth, h = this.container.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.renderer.domElement.style.width = "100%";
    this.renderer.domElement.style.height = "100%";
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  render() {
    if (!this.active) return;
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
    const w = this.container.clientWidth, h = this.container.clientHeight;
    // Anchor = a point on the object; the label is pushed outwards from the cell centre (in screen
    // space, so it works for any camera angle) and joined to the anchor by a leader line.
    const anchors = {
      tray: W([0.08, 0.30], H.tray + 0.01),   // visible end, not behind the column
      fixture: W(ST.FIXTURE, H.fixture + 0.03),
      pass: W(ST.BIN_PASS, 0.055), fail: W(ST.BIN_FAIL, 0.055),
    };
    const toScreen = (v) => {
      const p = v.clone().project(this.camera);
      return [((p.x + 1) / 2) * w, ((1 - p.y) / 2) * h, p.z];
    };
    const [cx, cy] = toScreen(W([0.12, 0.0], 0));
    this.leaders.setAttribute("width", String(w));
    this.leaders.setAttribute("height", String(h));
    for (const [key, { el, line, dot }] of Object.entries(this.labels)) {
      if (this.labelText?.[key]) el.textContent = this.labelText[key];
      const [ax, ay, z] = toScreen(anchors[key]);
      const visible = z < 1;
      el.style.display = line.style.display = dot.style.display = visible ? "" : "none";
      if (!visible) continue;
      let dx = ax - cx, dy = ay - cy;
      const n = Math.hypot(dx, dy) || 1;
      dx /= n;
      dy /= n;
      const len = 42;
      let ex = ax + dx * len, ey = ay + dy * len - 10;     // elbow of the leader
      const right = dx >= 0;
      const tw = el.offsetWidth || 60, th = el.offsetHeight || 16;
      // keep the label inside the view
      ex = Math.min(Math.max(ex, right ? 6 : tw + 14), right ? w - tw - 14 : w - 6);
      ey = Math.min(Math.max(ey, th / 2 + 4), h - th / 2 - 4);
      const tx = ex + (right ? 8 : -8);                     // short horizontal shoulder
      line.setAttribute("points", `${ax},${ay} ${ex},${ey} ${tx},${ey}`);
      dot.setAttribute("cx", String(ax));
      dot.setAttribute("cy", String(ay));
      el.style.transform = `translate(${right ? tx + 3 : tx - 3 - tw}px, ${ey - th / 2}px)`;
    }
  }
}

function lineGeometry(n) {
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(n * 3), 3));
  g.setDrawRange(0, 0);
  return g;
}

function setPoints(geometry, points) {
  const attr = geometry.getAttribute("position");
  const n = Math.min(points.length, attr.count);
  for (let i = 0; i < n; i++) attr.setXYZ(i, points[i].x, points[i].y, points[i].z);
  attr.needsUpdate = true;
  geometry.setDrawRange(0, n);
  geometry.computeBoundingSphere();
}
