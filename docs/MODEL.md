# Simulation model

All quantities are SI inside the simulator. Parameters live in
[`sim/config/default.json`](../sim/config/default.json); the compiled-in defaults in
`sim/include/teststand/axis.hpp` are identical and a test keeps them in sync.

## Time integration

Fixed step `dt = 1 ms`, one call of `Axis::step()` per step, in this order:

1. sample the encoder, run the position controller
2. current loop
3. mechanics (velocity, then position — semi-implicit Euler)
4. backlash between motor and carriage
5. thermal model
6. protection

Randomness (encoder noise) comes from a seeded `mt19937_64` with a Box-Muller normal
distribution. `std::normal_distribution` is avoided on purpose: its output differs between
standard libraries, which would break cross-platform determinism.

## DUT: linear direct-drive axis

### Mechanics

```
m·dv/dt = Kf·i − b·v − Fc·tanh(v/vs) − F_load
```

The friction term is linearised around the current velocity and applied implicitly, so a sharp
Coulomb characteristic (`vs` = 0.1 mm/s) stays stable at 1 ms.

Near standstill the steep `tanh` acts like a large viscous damper (`Fc/vs` = 30 000 N·s/m). Under
the proportional term alone the remaining error therefore decays exponentially, with
`τ = Fc / (Kp·Kf·vs)` ≈ 0.19 s, without overshoot and without stick-slip.

**Stiction (Karnopp model, off by default).** With `stick_vel > 0`: if `|v| < v_stick` and
`|Kf·i − F_load| ≤ Fc`, the axis is held (`v = 0`). It holds the carriage anywhere within
`Fc/(Kp·Kf)` ≈ 19 µm of the target, and anything that frees it (an integrator) makes it jump
through the backlash band — a nice demonstration of stick-slip, but not the default.

### Current loop

First-order lag with exact discretisation, saturated at `±I_max`:

```
i ← i + (i_cmd − i)·(1 − e^(−dt/τ_i))
```

### Position controller

PD on the encoder with a profile velocity in the derivative path and model-based feed-forward;
an integral term is available but off by default (`Ki = 0`):

```
e      = x_set − x_enc
i_cmd  = Kp·e + Ki·∫e dt + Kd·LPF(v_ff − v_enc) + i_ff
i_ff   = (m·a_ff + b·v_ff + Fc·tanh(v_ff/vs) + F_load) / Kf
```

Gains: ωn ≈ 280 rad/s, ζ ≈ 1 (`Kp = m·ωn²/Kf`, `Kd ≈ 2ζωn·m/Kf`).
Result for a 1 mm raw step: overshoot < 1 %, settling into ±10 µm in ≈ 0.2 s.

**Why no integrator.** Feed-forward covers friction while moving, and the smooth friction lets
the P term pull the remaining error to zero (see Mechanics). An integrator only helps against a
constant external load, which this scenario does not have. In tests it overshot the target by
about 4 µm in both directions, which hides the backlash the test is supposed to find. If enabled
(`ki_A_per_m_s > 0`) it runs only while settling after a move, inside `i_deadband < |e| < i_zone`,
and never while the output is saturated in the direction of the error.

**In position.** A move is finished (`*OPC?`, `DUT:AXIS:STATE?` leaves `MOVING`) once the
trajectory has ended **and** `|e| ≤ in_pos_window` for `in_pos_time`, or after `settle_timeout`.

### Trajectory

Trapezoidal velocity profile (`vmax`, `amax`), triangular when the distance is too short to reach
`vmax`. The controller gets position, velocity and acceleration from the profile.

### Encoder and reference

The encoder sits on the **motor side**:

```
y = round(((x_motor − x_home)·(1 + scale_err) + N(0, σ)) / res) · res
```

`REF1` (stand-in for a laser interferometer) reads the **carriage** position, zeroed at homing.
Position accuracy of the DUT = encoder vs REF1.

### Backlash (play model)

The carriage follows the motor only outside a band of width `bl`:

```
x_motor − x_carriage >  bl/2  ⇒  x_carriage = x_motor − bl/2
x_carriage − x_motor >  bl/2  ⇒  x_carriage = x_motor + bl/2
```

Approaching a target from below leaves the carriage `bl/2` short, from above `bl/2` beyond it,
so the bidirectional error `REF(from above) − REF(from below) ≈ bl`.

### Homing

At power-up the carriage sits at `start_pos` (absolute) and the incremental encoder and REF1
both read 0. `DUT:AXIS:HOME` runs towards a reference switch at absolute 0 at `home_vel`; when the
carriage reaches it, encoder and REF1 are zeroed there. Homing ends while moving down, so the
carriage is at `+bl/2` relative to the motor at the zero point.

### Load cell

`LOAD1` reads the force transmitted to the carriage: motor force minus the friction force actually
applied in the last step (including stiction). At rest it shows the external load only.

### Thermal

```
Cth·dT/dt = R·i² + P_aux − (T − T_amb)/Rth      τ = Rth·Cth = 60 s
P_aux     = V_psu · I_idle                       (DUT electronics, ≈ 8.4 W at 24 V)
```

Steady state: `T = T_amb + (R·i² + P_aux)·Rth` (≈ 38 °C powered and idle).
The `OVERHEAT` fault models blocked cooling: `Rth·k`, `Cth/k` (τ unchanged), so the drive trips
at 85 °C after about three minutes of simulated time.

### Protection

| Code | Trip | Effect |
|---|---|---|
| 20 | `|i|` at the current limit for longer than `overcurrent_time` | drive disabled |
| 21 | `T > T_trip` | drive disabled |

The drive cannot be re-enabled until the fault is cleared.

### Supply side

```
I_supply = I_idle + max(0, R·i² + Kf·i·v) / (η·V_psu)
```

## Instruments

| Device | Model |
|---|---|
| PSU1 | setpoint, current limit, output; terminal voltage `V_set − R_int·I` (R_int = 0.05 Ω); constant-current mode folds the voltage back |
| DMM1 | ch1 supply voltage (σ 1 mV), ch2 shunt voltage 0.1 Ω (σ 10 µV), ch3 temperature sensor 10 mV/°C (σ 0.5 mV) |
| REF1 | carriage position (stand-in for a laser interferometer) |
| LOAD1 | transmitted force (σ 0.05 N) |

Undervoltage: below 18 V at the DUT the drive disables itself. A short PSU dropout therefore
leaves a recorded error and a disabled axis.

Instrument noise uses its own PRNG stream, so adding or removing a query never changes the axis
trajectory.

## Handling

### Cell layout (top view, m, robot base at the origin)

| Station | x | y |
|---|---|---|
| `SLOT1` … `SLOT8` (tray) | −0.20 … +0.15 (0.05 pitch) | 0.30 |
| `FIXTURE` | 0.40 | 0.10 |
| `BIN_PASS` | 0.25 | −0.30 |
| `BIN_FAIL` | −0.10 | −0.35 |
| `HOME` | 0.30 | 0.20 |
| `BUFFER` (staging nest) | 0.40 | 0.00 |

### Robot

Planar 2-link arm, `L1 = 0.30 m`, `L2 = 0.25 m`, reach 0.05 … 0.55 m.

Inverse kinematics, elbow-up (negative elbow angle):

```
c2 = (x² + y² − L1² − L2²) / (2·L1·L2)        unreachable if |c2| > 1
q2 = −acos(c2)                                 limited to |q2| ≤ 2.8 rad
q1 = atan2(y, x) − atan2(L2·sin q2, L1 + L2·cos q2)
```

Each joint follows its own trapezoidal profile (1.5 rad/s, 5 rad/s²); a move ends when both
finish. Z-lift is a timed UP/DOWN transition (0.3 s), the gripper closes/opens in 0.2 s.

`PICK <src>` = move · down · close · up; `PLACE <dst>` = move · down · open · up. The unit changes
owner (tray slot → gripper → fixture → bin) when the gripper action completes, so an abort or a
collision before that point leaves it where it was. `ROBOT_COLLISION` stops the next move half
way, the robot goes to `ERROR` (code 17) and refuses motion until `ROBOT1:RESET`.

`BUFFER` holds one unit next to the fixture, so the robot can stage unit k+1 while unit k is
tested (pipelined handling).

### Fixture, scanner, units

- Fixture: `OPEN` → `MOVING` (0.2 s) → `CLAMPED`; `CLAMP_FAIL` ends in `FAULT` (code 18) until
  `FIXTURE1:RESET`.
- Scanner: returns the serial of the unit in the fixture; `SCAN_FAIL n` fails the next n reads.
- A unit carries part parameters (axis config keys, e.g. `backlash_m`, `coulomb_N`). When it is
  placed in the fixture the DUT model is rebuilt from config + unit parameters, seeded from the
  cell seed and the serial (FNV-1a) — the same unit always behaves the same.
- **Bench mode** (`SIM:BENCH ON`, default): a unit is already clamped in the fixture, so the DUT
  can be tested without handling.

### Interlocks (code 19)

| Action | Refused while |
|---|---|
| `DUT:AXIS:ENABLE ON` | no unit clamped in the fixture, or supply < 18 V |
| `FIXTURE1:UNCLAMP` | DUT drive enabled |
| `FIXTURE1:CLAMP` | robot down in the fixture |
| `ROBOT1:PLACE/PICK FIXTURE` | fixture not open (or occupied / empty) |
| `ROBOT1:PICK` | gripper already holding a unit |

### Reference sensor alignment

`ref_scale_err` (default 0) scales the reference reading: `ref = x · (1 + ref_scale_err)` — a
cosine error of the interferometer mount. The Gage R&R study gives each "appraiser" station its
own value to show how a mounting error becomes reproducibility error.

## Parameters

| Key | Default | Unit | Meaning |
|---|---|---|---|
| `stroke_m` | 0.200 | m | travel |
| `start_pos_m` | 0.050 | m | absolute carriage position at power-up |
| `home_vel_m_per_s` | 0.020 | m/s | homing search speed |
| `mass_kg` | 2.0 | kg | moving mass `m` |
| `viscous_Ns_per_m` | 15 | N·s/m | `b` |
| `coulomb_N` | 3.0 | N | `Fc` |
| `stribeck_vel_m_per_s` | 1e-4 | m/s | `vs`, tanh smoothing |
| `stick_vel_m_per_s` | 0 | m/s | Karnopp stiction threshold (0 = off) |
| `force_const_N_per_A` | 20 | N/A | `Kf` |
| `load_force_N` | 0 | N | `F_load` |
| `i_max_A` | 5.0 | A | current limit |
| `tau_i_s` | 0.001 | s | current-loop time constant |
| `enc_res_m` | 1e-6 | m | encoder resolution |
| `enc_sigma_m` | 0.5e-6 | m | encoder noise σ |
| `enc_scale_err` | 20e-6 | – | encoder scale error |
| `backlash_m` | 5e-6 | m | play band `bl` |
| `winding_r_ohm` | 2.0 | Ω | `R` |
| `r_th_K_per_W` | 1.5 | K/W | `Rth` |
| `c_th_J_per_K` | 40 | J/K | `Cth` |
| `t_amb_C` | 25 | °C | ambient |
| `t_trip_C` | 85 | °C | overtemperature trip |
| `overcurrent_time_s` | 0.5 | s | allowed time at the current limit |
| `kp_A_per_m` | 8000 | A/m | `Kp` |
| `ki_A_per_m_s` | 0 | A/(m·s) | `Ki` (off) |
| `kd_A_s_per_m` | 56 | A·s/m | `Kd` |
| `d_filter_tau_s` | 0.001 | s | derivative filter |
| `i_zone_m` | 50e-6 | m | integrate only below this error |
| `i_deadband_m` | 1e-6 | m | ... and above this error |
| `in_pos_window_m` | 2e-6 | m | in-position window |
| `in_pos_time_s` | 0.010 | s | time inside the window |
| `settle_timeout_s` | 1.0 | s | move counts as finished after this anyway |
| `feed_forward` | true | – | model-based feed-forward on/off |
| `vmax_m_per_s` | 0.200 | m/s | default profile speed |
| `amax_m_per_s2` | 2.0 | m/s² | default profile acceleration |
| `idle_current_A` | 0.35 | A | DUT electronics |
| `drive_efficiency` | 0.9 | – | `η` |

## Command-line harness

```sh
teststand-sim step --target-mm 1 --duration 0.5 --csv step.csv          # raw step
teststand-sim step --profile --target-mm 50 --duration 0.6 --csv move.csv
```

CSV columns: `t_s, setpoint_m, encoder_m, reference_m, current_A, temp_C`.
