# Protocol reference

Implementation: [`sim/src/protocol.cpp`](../sim/src/protocol.cpp) (commands),
[`sim/src/server.cpp`](../sim/src/server.cpp) (transport). Golden transcripts:
[`tests/golden/`](../tests/golden/) — the same files are run by the C++ tests (no sockets) and by
pytest against a live simulator.

## Transport

| Port | Default | Content |
|---|---|---|
| control | 5025 | ASCII lines, `\n` terminated (`\r\n` accepted), request/response, several clients |
| telemetry | 5026 | JSON lines, server → client, ≤ 50 Hz wall time |

`teststand-sim serve --port 0 --tele-port 0` picks free ports and prints
`LISTENING control=<n> telemetry=<n>` on stdout (the test fixtures parse this).

- Lines are handled strictly in order per connection. Pipelining is allowed.
- Max line length 1024; longer lines get `ERR 1` and are skipped up to the next `\n`.
- Empty lines get no reply.
- The header is case-insensitive; arguments are separated by whitespace.
- Every connection is independent: a client blocked in `*OPC?` does not block another
  connection. The test station uses a second "safety" connection for the emergency path.

## Responses

- Setting: `OK` or `ERR <code> <message>`.
- Query: the value as text, or `ERR <code> <message>`.
- Every `ERR` is also pushed to the error queue (`SYST:ERR?`, max 32 entries, FIFO).
- With `SYST:TSTAMP ON` every response on this connection is prefixed `@<sim_t> ` (s, 3 decimals).

```
-> PSU1:VOLT 24.0          <- OK
-> PSU1:OUTP ON            <- OK
-> PSU1:MEAS:CURR?         <- 0.352
-> DUT:AXIS:MOVE:ABS 50    <- OK
-> DUT:AXIS:OPC?           <- 1
-> DUT:AXIS:POS?           <- 49.9987
-> ROBOT1:PICK 99          <- ERR 3 slot out of range
```

## Error codes

| Code | Meaning |
|---|---|
| 1 | syntax error (bad number, wrong parameter count, invalid characters, line too long) |
| 2 | unknown device or command |
| 3 | parameter out of range, unknown fault name |
| 10 | device busy |
| 11 | axis not homed |
| 12 | nothing to scan / no unit |
| 17 | robot collision |
| 18 | clamp fault |
| 19 | interlock (see [MODEL.md](MODEL.md#interlocks-code-19)) |
| 20 | overcurrent trip (asynchronous, error queue) |
| 21 | overtemperature trip (asynchronous, error queue) |
| 22 | DUT supply undervoltage, drive disabled (asynchronous, error queue) |
| 30 | timeout (raised client-side only) |

## Clock modes

| Mode | Set with | Behaviour |
|---|---|---|
| LOCKSTEP | `SIM:MODE LOCKSTEP`, `SIM:SPEED MAX` | Time advances only inside an `OPC?` wait (until idle) and `SIM:WAIT`. Deterministic. Used by tests and batches. |
| REALTIME | `SIM:MODE REALTIME [f]`, `SIM:SPEED <f>` | The server advances `f × wall time` (2 ms tick, 0.01 ≤ f ≤ 1000). Not deterministic by contract. Default for `serve`. |

`*OPC? [timeout_s]` returns `1` when all motion is done, `0` if the timeout (simulation time,
default 60 s) expired first. It waits for axis, robot and fixture. The device-scoped variants
`DUT:AXIS:OPC?`, `ROBOT1:OPC?` and `FIXTURE1:OPC?` wait for one device only; the test station uses
them, so a connection waiting for the robot is not held up by a test running on the axis.

## Commands

Units on the wire: positions mm, velocity mm/s, voltage V, current A, force N, time s.
Telemetry uses SI (m).

### Common and simulation

| Command | Reply / notes |
|---|---|
| `*IDN?`, `<DEV>:*IDN?` (`PSU1 DMM1 DUT REF1 LOAD1`) | `TESTSTAND,SIM-<DEV>,SN0001,<version>` |
| `*RST` | rebuild all devices from the configuration; keeps seed, mode, speed |
| `*OPC? [timeout_s]` | `1` / `0` |
| `*CLS` | clear the error queue |
| `SYST:ERR?` | `<code>,"<message>"` or `0,"No error"` |
| `SYST:TSTAMP ON\|OFF`, `SYST:TSTAMP?` | per connection |
| `SIM:MODE REALTIME [f]\|LOCKSTEP`, `SIM:MODE?` | `LOCKSTEP` / `REALTIME 1.00` |
| `SIM:SPEED <f>\|MAX`, `SIM:SPEED?` | `MAX` = LOCKSTEP |
| `SIM:SEED <n>` | reseed and reset (same seed + same commands ⇒ same results) |
| `SIM:TIME?` | simulation time, 3 decimals |
| `SIM:WAIT <s>` | advance (LOCKSTEP) or wait (REALTIME) |
| `SIM:BENCH ON\|OFF`, `SIM:BENCH?` | ON (default): bench unit `SN000000` clamped in the fixture; OFF: empty open fixture. Resets the cell |
| `TELE:RATE <hz>\|OFF`, `TELE:RATE?` | 0 < hz ≤ 50 |

### PSU1

| Command | Notes |
|---|---|
| `PSU1:VOLT <0..60>`, `PSU1:VOLT?` | setpoint |
| `PSU1:CURR:LIM <0..10>`, `PSU1:CURR:LIM?` | constant-current mode folds the voltage back |
| `PSU1:OUTP ON\|OFF`, `PSU1:OUTP?` | |
| `PSU1:MEAS:VOLT?` | terminal voltage, `V_set − R_int·I` (R_int = 0.05 Ω) |
| `PSU1:MEAS:CURR?` | `I_idle + (R·i² + Kf·i·v)/(η·V)` |

### DMM1

| Command | Notes |
|---|---|
| `DMM1:CONF:CHAN <1..3>`, `DMM1:CONF:CHAN?` | |
| `DMM1:MEAS?` | ch1 DUT supply [V], ch2 shunt voltage [V] (0.1 Ω), ch3 temperature sensor [V] (10 mV/°C) |

### DUT axis, REF1, LOAD1

| Command | Notes |
|---|---|
| `DUT:AXIS:ENABLE ON\|OFF` | ON needs a unit clamped in the fixture, supply ≥ 18 V (`ERR 19`) and no fault |
| `DUT:AXIS:RESET` | clear a trip fault |
| `DUT:AXIS:HOME` | homing run towards the switch at absolute 0 (20 mm/s) |
| `DUT:AXIS:MOVE:ABS <mm>` | 0..stroke; `ERR 11` if not homed, `ERR 10` if busy, `ERR 19` if disabled |
| `DUT:AXIS:VEL <1..500>`, `DUT:AXIS:VEL?` | profile speed mm/s |
| `DUT:AXIS:POS?` | encoder, mm, 4 decimals |
| `DUT:AXIS:STATE?` | `DISABLED NOT_HOMED HOMING MOVING IDLE FAULT` |
| `DUT:AXIS:OPC? [timeout_s]` | wait for the axis only |
| `REF1:POS?` | carriage (interferometer), mm, 5 decimals |
| `LOAD1:FORCE?` | force transmitted to the carriage, N |

### Handling

| Command | Notes |
|---|---|
| `TRAY:LOAD <slot> <serial> [json]` | slot 1..8; serial `[A-Za-z0-9_-]{1,32}`; json = part parameters by axis config key, e.g. `{"backlash_m": 7e-6}`; occupied → `ERR 10` |
| `TRAY:CLEAR`, `TRAY:STATE?` | `SN1,EMPTY,…` (8 entries) |
| `ROBOT1:PICK <1..8\|FIXTURE\|BUFFER>` | busy `10`, robot in error `17`, gripper full / fixture not open `19`, empty `12` |
| `ROBOT1:PLACE FIXTURE\|BUFFER\|BIN_PASS\|BIN_FAIL` | gripper empty `12`, fixture not open / occupied `19` |
| `ROBOT1:HOME`, `ROBOT1:ABORT`, `ROBOT1:RESET` | ABORT stops the program, the unit stays where it is; RESET leaves `ERROR` |
| `ROBOT1:MOVE <x_mm> <y_mm>` | manual jog; Z must be up, target reachable |
| `ROBOT1:Z UP\|DOWN` | manual jog; refused over a closed fixture (`19`) |
| `ROBOT1:GRIP OPEN\|CLOSE` | manual jog |
| `ROBOT1:STATE?` | `IDLE MOVING ERROR` |
| `ROBOT1:POS?` | `x_mm,y_mm,UP\|DOWN` |
| `ROBOT1:HOLD?` | serial or `NONE` |
| `ROBOT1:OPC? [timeout_s]` | wait for the robot only |
| `FIXTURE1:CLAMP`, `FIXTURE1:UNCLAMP` | unclamp with the drive on `19`; clamp with the robot down in the fixture `19` |
| `FIXTURE1:RESET`, `FIXTURE1:STATE?` | `OPEN MOVING CLAMPED FAULT` |
| `FIXTURE1:OPC? [timeout_s]` | wait for the fixture only |
| `SCAN1:READ?` | serial; `ERR 12 no unit in fixture` / `ERR 12 no read` |
| `BIN:COUNT?` | `pass,fail` |

### Fault injection

`FAULT:SET <name> [value]`, `FAULT:CLEAR [name]`, `FAULT:LIST?` (`NONE` or a comma list).

| Name | Default | Effect |
|---|---|---|
| `ENC_NOISE` | 5 | encoder σ × value |
| `BACKLASH` | 20 | play band [µm] |
| `FRICTION` | 3 | Coulomb friction × value |
| `OVERHEAT` | 5 | blocked cooling: Rth × value, Cth / value (τ unchanged) |
| `PSU_DROPOUT` | – | one-shot: output 0 V for 200 ms, then the fault clears itself |
| `COMM_DELAY` | 200 | ms added to every response |
| `COMM_TIMEOUT` | – | one-shot: the next response is dropped |
| `COMM_GARBAGE` | – | one-shot: the next response is `#<reversed text>~` |
| `ROBOT_COLLISION` | – | one-shot: the next robot move stops half way, `ERROR`, code 17 |
| `CLAMP_FAIL` | – | one-shot: the next clamp ends in `FAULT`, code 18 |
| `SCAN_FAIL` | 1 | the next n scanner reads return `ERR 12 no read` |

`FAULT:*` commands are never affected by the one-shot COMM faults.

## Telemetry frame

One JSON object per line (shown wrapped here):

```json
{"t":4.616,
 "axis":{"pos":0.150006,"ref":0.149998,"set":0.15,"vel":0.0,"i":0.036,"force":0.72,"T":25.9,
         "homed":true,"state":"IDLE","i_max":5.0,"t_trip":85.0,"backlash":5e-06},
 "psu":{"v":23.98,"i":0.35,"out":true,"v_set":24.0,"limit":2.0},
 "robot":{"j1":0.52,"j2":-1.10,"x":0.30,"y":0.20,"z":"UP","gripper":"OPEN","zl":0.0,"gl":0.0,
          "holding":false,"unit":null,"state":"IDLE","op":null,"target":"HOME","tx":0.30,"ty":0.20},
 "fixture":{"state":"CLAMPED","unit":"SN000417","jaw":1.0},
 "tray":[null,"SN000418",null,null,null,null,null,null],
 "buffer":null,
 "bins":{"pass":3,"fail":1},
 "bench":false,
 "faults":[]}
```

`zl`, `gl` and `jaw` are continuous 0…1 levels (Z lift, gripper closure, jaw closure) for smooth
animation; `op`, `target`, `tx`, `ty` describe the robot's current operation and where it is going.

Pacing: a deadline grid on wall time (`next += 1/rate`), so a coarse OS timer still averages the
requested rate. Slow consumers lose frames (max 64 queued per client); they never stall the
simulation.
