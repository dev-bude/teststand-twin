# Architecture

```
 Browser UI  <── WebSocket/HTTP ──>  Python backend (FastAPI)
                                      │  sequencer · steps · batch runner
                                      │  HAL drivers · protocol tap
                                      │
                 TCP control (SCPI-like, request/response, n clients)
                 TCP telemetry (JSON lines, ≤ 50 Hz)
                                      │
                            C++ simulator (teststand-sim)
```

Wire protocol: [PROTOCOL.md](PROTOCOL.md) · physics and parameters: [MODEL.md](MODEL.md).

## Simulator (`sim/`)

| Layer | Files | Role |
|---|---|---|
| Models | `axis`, `trajectory`, `robot`, `rng` | DUT physics at 1 kHz, SCARA kinematics and joint profiles, deterministic PRNG (see [MODEL.md](MODEL.md)) |
| Cell | `cell` | world: axis + PSU + DMM + REF + LOAD, robot, fixture, scanner, tray / buffer / bins and the units in them, interlocks, faults, error queue, clock, telemetry frame |
| Protocol | `protocol`, `line_framer` | `Session` turns a command line into a `Reply`; no sockets, so golden transcripts test it directly |
| Transport | `server`, `main` | single-threaded Asio: control + telemetry acceptors, a 2 ms tick drives REALTIME, `*OPC?` waits and telemetry pacing |

One `io_context` thread owns the `Cell`, so the model needs no locks. LOCKSTEP mode advances
time only inside `*OPC?` and `SIM:WAIT`, which makes runs reproducible bit for bit.

## Python HAL (`teststand/hal/`)

```
 step / sequencer
      │  only knows the interfaces (SI units)
      ▼
 interfaces.py   PowerSupply · Multimeter · LinearAxis · ReferenceSensor · LoadCell
      │          Robot · Fixture · Scanner
      │
      ├── sim_driver.py      teststand-sim protocol, mm ↔ m conversion
      └── vendor_psu.py      a different PSU dialect (VSET / ISET / OUT / VOUT?)
      │
 scpi_client.py  timeouts · response timestamps · retry / resync policy
      │
 tap.py          every tx / rx line and every client incident → ProtocolEvent
```

### Station

`connect_station()` builds the device set from configuration and opens two connections to the
simulator:

- `ctrl` — all normal traffic;
- `safety` — the emergency path (`Station.emergency_stop()`), usable while `ctrl` is blocked in
  `*OPC?`.

The PSU driver is chosen by configuration (`{"driver": "sim"}` or
`{"driver": "vendor", "host": ..., "port": ...}`); the same test logic runs against both.

### Retry policy

| Situation | Query | Setting / motion command |
|---|---|---|
| timeout, malformed reply | resync, send again (`retries` times) | idempotent setpoint: resync, resend; motion/handling: resync, raise `CommError(maybe_executed=True)` |
| `ERR <code>` | `InstrumentError(code)` | `InstrumentError(code)` |

Resync sends `*IDN?` and discards lines until the identification arrives, so a late reply to a
failed command is never taken as the answer to the next one. Commands with side effects are never
re-sent blindly: a lost reply to `MOVE` does not mean the move did not happen.

### Protocol tap

Every line is a `ProtocolEvent`:

| Field | Meaning |
|---|---|
| `ts` | wall clock |
| `sim_t` | simulation time from the response timestamp (`SYST:TSTAMP ON`) |
| `dir` | `tx`, `rx`, `evt` (timeout, retry, resync, stale line) |
| `device` | command prefix: `PSU1`, `DMM1`, `DUT`, `REF1`, `LOAD1`, `ROBOT1`, `FIXTURE1`, `SCAN1`, `TRAY`, `BIN`; `SIM` for cell-level commands |
| `latency_ms` | request → response |
| `level` | `info`, `warn`, `error` (`ERR` replies are errors) |
| `channel` | `ctrl`, `safety`, `psu`, `console` |
| `unit_id`, `step_id` | set by the sequencer via `Tap.context()` (per asyncio task) |

Subscribers (storage, WebSocket, logging) can fail without affecting instrument traffic.

## Sequencer, steps, storage (`teststand/core`, `steps`, `storage`, `report`)

```
 sequences/*.yaml ──► Sequence (pydantic: step names, step params, limits, policies)
                          │
 Sequencer.run_unit()  IDLE → LOADING → SCANNING → TESTING → UNLOADING → DONE
                          │                     └─────── ERROR | ABORTED
                          ├─ per step: timeout · retries · on_fail continue|abort
                          ├─ Step.run(ctx) → readings (name, value, unit)
                          ├─ limits from the YAML → Measurement + verdict
                          └─ events ──► EventBus ──► CLI · storage · WebSocket
```

**Steps measure, the sequence judges.** A step returns raw readings; limits live in the YAML and
the sequencer computes verdicts. A reading without a limit is `INFO`. The same step serves another
product with other limits and no code change.

| Verdict | Meaning |
|---|---|
| `PASS` / `FAIL` | measured against the limits |
| `INFO` | recorded, no limit |
| `ERROR` | the step could not measure: exception, instrument error, timeout |
| `SKIPPED` | not run because an earlier step aborted the unit |
| `ABORTED` | operator abort |

**Emergency path.** Any `ERROR`, an operator abort and a `FAIL` with `on_fail: abort` disable the
drive and switch the supply off over the safety connection; the cause is stored in
`units.fail_reason` and as an `EMERGENCY` event in the protocol log.

**Retries** start from a known state: the sequencer waits for the station to go idle first, and a
connection whose exchange was cut off by a step timeout resynchronises before the next command.

**Storage.** SQLite (`schema.sql`): `units` (with sequence hash, seed and instrument IDs for
traceability), `step_results`, `protocol_log` (every tap event of the unit), `telemetry`
(snapshots for replay), `batches`. Example queries: [QUERIES.md](QUERIES.md).

**Report.** `python -m teststand run --report unit.html` writes a self-contained HTML page:
verdict, every measurement as a limit bar, instrument IDs, protocol log excerpt.

## Cell flow and scenarios (`core/handling.py`, `scenarios.py`)

`CellHandling` provides the sequencer hooks: `load` (pick from the tray, place in the fixture,
then the robot returns HOME while the fixture clamps), `scan` (read the serial, with retries) and
`unload` (unclamp, pick, place in the PASS or FAIL bin, return HOME). After every motion it checks
the device state, so a collision or a clamp fault becomes an ERROR with the device's code and takes
the emergency path (robot abort, drive off, supply off).
`recover()` resets robot and fixture and moves a stranded unit to the FAIL bin.

**Scenarios** (`scenarios/*.yaml`, `python -m teststand scenario --list`) script a demo run: the
unit and its part parameters, which fault to inject at the start or before a given step, the
narration text, and the expected verdict, reason, log line and bin counts. The same runner feeds
the CLI, the UI and pytest, so every scenario is also an integration test.

| Scenario | Shows |
|---|---|
| golden_unit | full cycle, PASS bin |
| backlash_out_of_spec | worn part (part parameter, nothing injected) → FAIL bin |
| robot_collision | ERR 17 → emergency path → recovery → retest PASS |
| comm_garbage_resync | corrupted / lost replies → resync, query asked again, idempotent setter resent |
| lost_motion_reply | lost reply to `MOVE` → not resent, safe stop |
| overheat_trip | blocked cooling → ERR 21 trip during the test |
| clamp_fault | ERR 18 → no power is ever applied |
| scan_retry | two failed reads → retry → PASS |
| psu_dropout | supply collapses mid-test → drive drops out → safe stop |

### Retry policy for setting commands

Absolute setpoints (`VOLT 24`, `OUTP ON`, `CONF:CHAN 2`, `ENABLE ON`, `VEL`) are marked
`idempotent=True` in the drivers and are resent after a resync. Motion and handling (`MOVE`,
`HOME`, `PICK`, `PLACE`, `CLAMP`) are never resent; the error carries `maybe_executed=True`.

## Backend and UI (`teststand/api`, `web/`)

`python -m teststand serve` starts a simulator in REALTIME, connects a station and serves the UI.
`Runtime` owns the simulator process, station, sequencer, database and event bus; one background
task reads the telemetry stream.

| Endpoint | Purpose |
|---|---|
| `POST /api/run` `{serial?, slot, params}` | start one unit through the full cell (409 while busy) |
| `POST /api/abort`, `POST /api/recover` | operator abort; reset robot/fixture and clear a stranded unit |
| `POST /api/faults` `{name, on, value?}`, `GET /api/faults` | fault injection |
| `POST /api/speed` `{speed}` | simulation speed factor |
| `GET /api/state` | current snapshot |
| `POST /api/command` `{line}` | operator console: one raw protocol line, reply verbatim |
| `GET /api/scenarios`, `POST /api/scenarios/{name}` | demo scenarios |
| `GET /api/units`, `/api/units/{id}`, `…/log`, `…/telemetry`, `…/report` | stored runs, replay data, HTML report |
| `POST /api/batch`, `POST /api/batch/stop`, `GET /api/batches` | Monte Carlo batch: start, stop, list |
| `GET /api/batches/{id}/stats`, `…/spc`, `…/report.xlsx` | batch statistics, control charts, Excel export |
| `POST /api/cycle`, `POST /api/grr` | cycle-time study, Gage R&R study |
| `WS /ws` | `hello` snapshot, then `telemetry`, `log`, `state`, `step`, `unit`, `faults`, `speed`, `scenario`, `error` |

**Control path.** Fault toggles, speed and abort use the station's *safety* connection: the *ctrl*
connection may be blocked in `*OPC?` for seconds while the test waits for motion.

**Telemetry recording.** While a unit runs, frames are kept at up to 20 Hz of simulation time and
written to the `telemetry` table at the end of the unit; together with `protocol_log` they replay
the run in the UI. The stream is paced in wall time (≤ 50 Hz), so at speed ×5 the recorded
resolution is about 0.1 s of simulation time.

**UI** (vanilla ES modules, no build step, uPlot and three.js vendored in `web/vendor/`):

| Module | Role |
|---|---|
| `log.js` | virtualised protocol log (only visible rows in the DOM, 20 000 lines kept); device / level / text filters; follow with auto-pause when scrolling up; `.log` / `.csv` download |
| `plots.js` | five strips on one simulation-time axis (position, encoder − reference at standstill, current, force, temperature); unit on every axis; background bands = test steps; dashed lines = test limits (amber) and protection thresholds (red), off-scale ones as edge tags; header with live / cursor values, red when outside a limit |
| `timeline.js` | handling stages and steps as chips; click opens step details: each measurement as a bar against its limits, duration, error, "show in log" |
| `cell.js` | top view on a 50 mm grid: robot with real proportions (pedestal, link bodies, joint housings, parallel gripper, Z shadow), target ghost + path + tool trail, current operation as caption; teach-pendant joint panel (J1/J2 on bars between limits, Z, gripper, state) |
| `cell3d.js` | 3D view (three.js, vendored with an import map): SCARA robot driven by joint angles, continuous Z lift and gripper closure; fixture jaws, DUT carriage, units in tray / gripper / fixture / bins; target ring, path and tool trail; orbit / zoom, reset view; falls back to the 2D view without WebGL |
| `axisview.js` | DUT axis side view: rail 0…200 mm, carriage at REF1, setpoint marker, encoder − reference error and backlash band drawn ×1000 |
| `theme.js` | theme tokens; default ISA-101 grey, dark variant |
| `batch.js` | batch page: statistics, SPC charts, cycle-time Gantt, Gage R&R |
| `main.js` | WebSocket with reconnect, controls, replay of stored runs, one `requestAnimationFrame` loop |

**Visual rules (ANSI/ISA-101 high-performance HMI).** Equipment and normal values are grey; colour
is reserved for abnormal states (alarm red, warning amber) and verdicts. A value is shown in
context — against its limits on a bar or a reference line — not as a bare number.

**Scenarios in the UI.** The control panel lists every scenario; starting one shows a narration
banner over the cell view (title, what will happen, each fault as it is injected) and, at the end,
whether the outcome matched the scenario's expectation. The scenario runs on the runtime's own
sequencer, so its protocol lines are logged exactly once.

Clicking a log line highlights the step chip it belongs to and moves the plot marker to its
simulation time (every line carries `sim_t` from the response timestamps).

## Batch / Monte Carlo (`teststand/batch`, `teststand/analysis`)

```
python -m teststand batch --units 500 --seed 1 --workers 4      # or the Batch page in the UI
```

- **Workers** = LOCKSTEP simulator processes; one asyncio loop drives them all.
- **Part variation** (`batch/parts.py`): per unit, friction, backlash, encoder scale error, thermal
  resistance and idle current are drawn from normal distributions with a generator seeded by
  `(batch seed, unit index)`. They travel with the unit into the simulator (`TRAY:LOAD … {json}`).
- **Reproducible by construction**: before each unit the worker sends `SIM:SEED` with a seed derived
  from (batch seed, index), which resets the whole cell; the serial `MC<seed>-<index>` seeds the DUT
  model. Same batch seed ⇒ same results per unit, for any number of workers (tested with 1 vs 3).
- **Full cell** for every unit: pick, clamp, scan, test, unload — the robot loop is exercised.
- **Statistics** (`analysis/stats.py`, pure functions, unit-tested on synthetic data): yield, mean /
  σ, histogram whose range includes the limits, Cp/Cpk (Cpu/Cpl for one-sided limits), failure
  Pareto (failed measurement, or error code / timeout for ERRORs).
  `analysis/batch_report.py` builds the summary from the database (`GET /api/batches/{id}/stats`).
- **Throughput** on an 8-core laptop: 500 units with full protocol log in about 2 minutes
  (≈ 4 units/s); the Python side (logging ~1300 lines per unit) is the limit, not the simulators.

**Batch page** (`web/js/batch.js`): start / stop, progress, yield as a hero tile, failure Pareto as
sorted bars, one histogram per limited measurement (limits dashed, mean as a line, out-of-limit bins
in alarm colour and counted in the header), Cpk with a text verdict (capable ≥ 1.33, marginal,
not capable < 1.00), hover tooltips, and a table view of the same numbers.

## Operator console and manual jog

The control panel has a console: any protocol line goes to the twin over its own connection
(`POST /api/command`, channel `console`) and the reply comes back verbatim; the same tap logs and
broadcasts it, so the 3D view, plots and log react to manual commands exactly as to the test.
Clicking on the table in the 3D view sends `ROBOT1:MOVE x y` to that point. Manual robot
primitives in the simulator: `ROBOT1:MOVE <x_mm> <y_mm>` (Z must be up, target reachable),
`ROBOT1:Z UP|DOWN` (refused over a closed fixture), `ROBOT1:GRIP OPEN|CLOSE`. The fixture's
"robot inside" interlock is evaluated by distance, so it also holds after a free jog.

## Sequence diagram and SPC

- **Protocol as a sequence diagram:** the log panel switches between the list and a swimlane
  view (host lane + one lane per device): requests as arrows to the device, replies as dashed
  arrows back with their latency, events as dots, step results as bands. Same virtualised rows,
  filters and click-to-select as the list.
- **SPC:** for every limited measurement of a batch, an I-MR chart in production order with
  limits from the first 25 units (phase I, sigma = MR-bar / 1.128) and the four Western Electric
  rules (`analysis/stats.py`, `GET /api/batches/{id}/spc`). Batches can carry a slow drift
  (`--drift backlash_wear | encoder_drift | guide_wear`): the part parameter's mean moves per unit,
  and the control chart flags it long before the yield collapses. Note that the four rules
  together also produce some false alarms on a stable process (about one per 90 points).

## Cycle time and Gage R&R

- **Cycle study** (`batch/cycle.py`, `POST /api/cycle`, `teststand cycle`): the same units handled
  sequentially and pipelined (robot stages the next unit in `BUFFER` during the test). Runs in
  REALTIME ×10 because LOCKSTEP advances time only inside one connection's wait, which would
  serialize robot and tester. The UI draws both runs as a Gantt chart per resource; result is
  not bit-for-bit deterministic (wall-clock scheduling), the gain is typically 11–15 %.
- **Gage R&R** (`analysis/grr.py`, `batch/grr_study.py`, `POST /api/grr`, `teststand grr`): ANOVA
  method, crossed design parts × appraisers × trials on `scale_error_ppm` (`sequences/grr_check.yaml`).
  Appraisers are stations with different reference alignment (`ref_scale_err`). Aligned: ~21 %
  (conditionally acceptable); 10 ppm: ~59 %; 30 ppm: ~90 %.

## Batch export

`report/batch_xlsx.py` writes a batch as an Excel workbook (sheets Summary, Capability, Pareto,
SPC, Units — one row per unit with every measurement as a column, sorted by serial).
`GET /api/batches/{id}/report.xlsx`, the **Excel** button on the batch page, or
`teststand batch ... --xlsx batch.xlsx`.

## Extension points

**Add an instrument driver:** implement the matching interface in `teststand/hal/interfaces.py`,
route its client through the tap, select it in `connect_station()`.

**Add a step:** a class with `name`, a `Params` model (unknown keys are rejected) and
`async run(ctx) -> list[Reading]`, decorated with `@register` and imported in
`teststand/steps/__init__.py`. Use it from YAML with `use: <name>`.

**Add a product test:** a new YAML in `sequences/` — reuse steps, set limits and policies.

**Add a device to the simulator:** model in `sim/src`, state in `Cell`, commands in the `Session`
table, a golden transcript in `tests/golden/`.

## Tests

| Level | Where | What |
|---|---|---|
| model | `sim/tests` (GoogleTest) | physics, controller, determinism, config |
| protocol | `tests/golden/*.txt` | shared transcripts, run by C++ (no sockets) and Python (live TCP) |
| integration | `tests/` (pytest) | spawn the real simulator on free ports: client policy, drivers, telemetry, emergency stop, sequencer, every scenario, batch reproducibility |
| analysis | `tests/` (pytest) | statistics, SPC rules and Gage R&R on synthetic data |
| API | `tests/` (pytest) | REST and WebSocket, including a real uvicorn server |
