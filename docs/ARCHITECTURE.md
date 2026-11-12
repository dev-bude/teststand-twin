# Architecture

```
 Browser UI  <── WebSocket/HTTP ──>  Python backend (FastAPI)          [M6]
                                      │  sequencer · steps              [M4]
                                      │  HAL drivers · protocol tap     [M3]
                                      │
                 TCP control (SCPI-like, request/response, n clients)
                 TCP telemetry (JSON lines, ≤ 50 Hz)
                                      │
                            C++ simulator (teststand-sim)               [M1, M2]
```

## Simulator (`sim/`)

| Layer | Files | Role |
|---|---|---|
| Models | `axis`, `trajectory`, `rng` | DUT physics at 1 kHz, deterministic PRNG (see [MODEL.md](MODEL.md)) |
| Cell | `cell` | world: axis + PSU + DMM + REF + LOAD, faults, error queue, clock, telemetry frame |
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
| timeout, malformed reply | resync, send again (`retries` times) | resync, raise `CommError(maybe_executed=True)` |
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
| `device` | `PSU1`, `DMM1`, `DUT`, `REF1`, `LOAD1`, `SIM` |
| `latency_ms` | request → response |
| `level` | `info`, `warn`, `error` (`ERR` replies are errors) |
| `channel` | `ctrl`, `safety`, `psu` |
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
                          └─ events ──► EventBus ──► CLI · storage · WebSocket (M6)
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
| integration | `tests/` (pytest) | spawn the real simulator on free ports: client policy, drivers, telemetry, emergency stop |
