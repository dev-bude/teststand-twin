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

## Extension points

**Add an instrument driver:** implement the matching interface in `teststand/hal/interfaces.py`,
route its client through the tap, select it in `connect_station()`.

**Add a device to the simulator:** model in `sim/src`, state in `Cell`, commands in the `Session`
table, a golden transcript in `tests/golden/`.

## Tests

| Level | Where | What |
|---|---|---|
| model | `sim/tests` (GoogleTest) | physics, controller, determinism, config |
| protocol | `tests/golden/*.txt` | shared transcripts, run by C++ (no sockets) and Python (live TCP) |
| integration | `tests/` (pytest) | spawn the real simulator on free ports: client policy, drivers, telemetry, emergency stop |
