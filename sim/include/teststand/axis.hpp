#pragma once

#include <cstdint>

#include "teststand/rng.hpp"
#include "teststand/trajectory.hpp"

namespace teststand {

// All values SI. Defaults match sim/config/default.json and docs/MODEL.md.
struct AxisParams {
  // Mechanics
  double stroke = 0.200;        // m
  double start_pos = 0.050;     // m, absolute carriage position at power-up
  double home_vel = 0.020;      // m/s, homing search speed towards the switch at 0
  double mass = 2.0;            // kg
  double viscous = 15.0;        // b, N*s/m
  double coulomb = 3.0;         // Fc, N
  double stribeck_vel = 1e-4;   // vs, m/s (tanh smoothing of Coulomb friction)
  double stick_vel = 0.0;      // m/s, below this the Karnopp stiction model holds the axis
  double force_const = 20.0;    // Kf, N/A
  double load_force = 0.0;      // F_load, N
  // Current loop
  double i_max = 5.0;   // A
  double tau_i = 1e-3;  // s
  // Encoder (motor side)
  double enc_res = 1e-6;       // m
  double enc_sigma = 0.5e-6;   // m
  double enc_scale_err = 20e-6;  // relative
  double ref_scale_err = 0.0;  // reference sensor alignment
  double backlash = 5e-6;      // m, full play band
  // Thermal
  double winding_r = 2.0;   // ohm
  double r_th = 1.5;        // K/W
  double c_th = 40.0;       // J/K (tau = r_th * c_th = 60 s)
  double t_amb = 25.0;      // degC
  double t_trip = 85.0;     // degC
  double aux_power = 0.0;   // W, extra heat into the same node (DUT electronics)
  // Protection: trip if |i| stays at the limit longer than this
  double overcurrent_time = 0.5;  // s
  // Position controller (current command in A per m of error)
  double kp = 8000.0;
  double ki = 0.0;
  double kd = 56.0;
  double d_filter_tau = 1e-3;  // s
  double i_zone = 50e-6;       // m, integrate only while |error| is below this
  double i_deadband = 1e-6;    // m, ... and above this (one encoder count)
  double in_pos_window = 2e-6;  // m, move is complete once |error| stays inside ...
  double in_pos_time = 0.010;   // s, ... for this long
  double settle_timeout = 1.0;  // s, or after this long regardless
  bool feed_forward = true;
  // Default trajectory limits
  double vmax = 0.200;  // m/s
  double amax = 2.0;    // m/s^2
  // Supply side
  double idle_current = 0.35;   // A
  double drive_efficiency = 0.9;
};

enum class AxisFault : std::uint8_t { None = 0, Overcurrent = 20, Overtemperature = 21 };

struct AxisState {
  double x_motor = 0.0;    // m, motor-side position
  double v = 0.0;          // m/s
  double x_carriage = 0.0; // m, load side (what REF1 sees)
  double i = 0.0;          // A, actual motor current
  double temp = 25.0;      // degC
  double force = 0.0;      // N, motor force Kf*i
  double friction = 0.0;   // N, friction force applied in the last step
};

class Axis {
 public:
  static constexpr double kDt = 1e-3;

  explicit Axis(const AxisParams& p = {}, std::uint64_t seed = 1);

  // Advance one fixed step of kDt.
  void step();

  void enable(bool on);
  // Move with the default (or given) profile limits. Returns false if disabled or out of stroke.
  bool move_abs(double target, double vmax = 0.0, double amax = 0.0);
  // Raw setpoint jump without a profile (used for step-response tests).
  void set_setpoint(double x);
  // Homing run: move towards the reference switch at absolute 0, then zero encoder and REF.
  bool start_homing();
  // Instant homing at the current position (tests and the CLI harness).
  void home();

  bool enabled() const { return enabled_; }
  bool homed() const { return homed_; }
  bool homing() const { return homing_; }
  bool busy() const;
  AxisFault fault() const { return fault_; }
  void clear_fault();

  double time() const { return t_; }
  double setpoint() const { return x_set_; }
  double encoder() const { return enc_; }
  // REF1 reads the carriage; ref_scale_err models its mounting alignment (cosine error).
  double reference() const { return (s_.x_carriage - home_carriage_) * (1.0 + p_.ref_scale_err); }
  double load_cell() const;
  const AxisState& state() const { return s_; }
  AxisParams& params() { return p_; }
  const AxisParams& params() const { return p_; }

  // Supply-side current drawn at the given supply voltage.
  double supply_current(double v_supply) const;

 private:
  double read_encoder();
  double controller(double v_ff, double a_ff);

  AxisParams p_;
  Rng rng_;
  AxisState s_;
  double t_ = 0.0;
  bool enabled_ = false;
  bool homed_ = false;
  bool homing_ = false;
  AxisFault fault_ = AxisFault::None;

  TrapezoidProfile profile_;
  double profile_t0_ = 0.0;
  bool profiling_ = false;
  bool settling_ = false;
  double settle_t0_ = 0.0;
  double in_pos_time_ = 0.0;
  double x_set_ = 0.0;

  double enc_ = 0.0;
  double integ_ = 0.0;
  double d_filt_ = 0.0;
  double prev_enc_ = 0.0;
  double home_motor_ = 0.0;
  double home_carriage_ = 0.0;
  double sat_time_ = 0.0;
};

}  // namespace teststand
