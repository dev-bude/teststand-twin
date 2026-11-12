#include "teststand/axis.hpp"

#include <algorithm>
#include <cmath>

namespace teststand {

Axis::Axis(const AxisParams& p, std::uint64_t seed) : p_(p), rng_(seed) {
  s_.temp = p_.t_amb;
  // Incremental encoder and REF read 0 at power-up, wherever the carriage is.
  s_.x_motor = s_.x_carriage = p_.start_pos;
  home_motor_ = home_carriage_ = p_.start_pos;
  enc_ = read_encoder();
  prev_enc_ = enc_;
}

double Axis::read_encoder() {
  const double x = (s_.x_motor - home_motor_) * (1.0 + p_.enc_scale_err) +
                   rng_.normal(0.0, p_.enc_sigma);
  return std::round(x / p_.enc_res) * p_.enc_res;
}

double Axis::controller(double v_ff, double a_ff) {
  const double err = x_set_ - enc_;
  // Velocity error (profile velocity minus measured), first-order filtered. Using the
  // profile velocity instead of differentiating the setpoint avoids a kick on raw jumps.
  const double d_raw = v_ff - (enc_ - prev_enc_) / kDt;
  const double alpha = kDt / (p_.d_filter_tau + kDt);
  d_filt_ += alpha * (d_raw - d_filt_);

  double ff = 0.0;
  if (p_.feed_forward) {
    ff = (p_.mass * a_ff + p_.viscous * v_ff + p_.coulomb * std::tanh(v_ff / p_.stribeck_vel) +
          p_.load_force) /
         p_.force_const;
  }
  const double unclamped = p_.kp * err + p_.ki * integ_ + p_.kd * d_filt_ + ff;
  const double out = std::clamp(unclamped, -p_.i_max, p_.i_max);
  // The integrator runs only while settling into position after a move:
  // - not during the trajectory: integrating the braking error overshoots the target;
  // - not while holding: with stiction it slowly builds force until the carriage breaks loose
  //   (stick-slip) and jumps through the backlash band. Frozen, stiction holds the position.
  // Plus integral separation (only near the setpoint), a one-count deadband against noise, and
  // no integration while pushing into the current limit.
  const bool saturated = out != unclamped;
  const bool near = std::abs(err) < p_.i_zone && std::abs(err) > p_.i_deadband;
  if (settling_ && near && (!saturated || (unclamped > 0.0) != (err > 0.0))) {
    integ_ += err * kDt;
  }
  return out;
}

void Axis::step() {
  // 1. Encoder sample and controller
  enc_ = read_encoder();
  double i_cmd = 0.0;
  if (enabled_) {
    double v_ff = 0.0;
    double a_ff = 0.0;
    if (homing_) {
      x_set_ -= p_.home_vel * kDt;
      v_ff = -p_.home_vel;
    } else if (profiling_) {
      const auto smp = profile_.at(t_ - profile_t0_);
      x_set_ = smp.pos;
      v_ff = smp.vel;
      a_ff = smp.acc;
      if (t_ - profile_t0_ >= profile_.duration()) {
        profiling_ = false;
        settling_ = true;
        settle_t0_ = t_;
        in_pos_time_ = 0.0;
      }
    }
    i_cmd = controller(v_ff, a_ff);
    // In-position detection: the move counts as finished once the error stayed inside the
    // window long enough (or the settle timeout expired).
    if (settling_) {
      in_pos_time_ = std::abs(x_set_ - enc_) <= p_.in_pos_window ? in_pos_time_ + kDt : 0.0;
      if (in_pos_time_ >= p_.in_pos_time || t_ - settle_t0_ >= p_.settle_timeout) {
        settling_ = false;
      }
    }
  }
  prev_enc_ = enc_;

  // 2. Current loop: exact first-order lag update
  s_.i += (i_cmd - s_.i) * (1.0 - std::exp(-kDt / p_.tau_i));
  s_.i = std::clamp(s_.i, -p_.i_max, p_.i_max);
  s_.force = p_.force_const * s_.i;

  // 3. Mechanics, semi-implicit Euler: velocity first, then position with the new velocity.
  // Friction is linearised around the current velocity and applied implicitly, so a sharp
  // Coulomb characteristic (small stribeck_vel) stays stable at dt = 1 ms.
  const double th = std::tanh(s_.v / p_.stribeck_vel);
  const double friction = p_.viscous * s_.v + p_.coulomb * th;
  const double slope = p_.viscous + p_.coulomb / p_.stribeck_vel * (1.0 - th * th);
  const double drive = s_.force - p_.load_force;
  if (std::abs(s_.v) < p_.stick_vel && std::abs(drive) <= p_.coulomb) {
    // Karnopp stiction: nearly at rest and the drive cannot break static friction.
    s_.v = 0.0;
    s_.friction = drive;
  } else {
    const double acc = (drive - friction) / p_.mass;
    const double dv = acc * kDt / (1.0 + slope * kDt / p_.mass);
    s_.friction = drive - p_.mass * dv / kDt;
    s_.v += dv;
  }
  s_.x_motor += s_.v * kDt;

  // 4. Backlash play model: carriage follows the motor only outside the play band
  const double half = 0.5 * p_.backlash;
  if (s_.x_motor - s_.x_carriage > half) {
    s_.x_carriage = s_.x_motor - half;
  } else if (s_.x_carriage - s_.x_motor > half) {
    s_.x_carriage = s_.x_motor + half;
  }

  // Reference switch at absolute 0 ends the homing run.
  if (homing_ && s_.x_carriage <= 0.0) {
    homing_ = false;
    home();
  }

  // 5. Thermal: Cth dT/dt = R i^2 - (T - Tamb)/Rth
  const double p_loss = p_.winding_r * s_.i * s_.i + p_.aux_power;
  s_.temp += (p_loss - (s_.temp - p_.t_amb) / p_.r_th) / p_.c_th * kDt;

  // 6. Protection
  sat_time_ = std::abs(s_.i) >= 0.999 * p_.i_max ? sat_time_ + kDt : 0.0;
  if (enabled_ && sat_time_ > p_.overcurrent_time) {
    fault_ = AxisFault::Overcurrent;
    enable(false);
  }
  if (enabled_ && s_.temp > p_.t_trip) {
    fault_ = AxisFault::Overtemperature;
    enable(false);
  }

  t_ += kDt;
}

void Axis::enable(bool on) {
  if (on && fault_ != AxisFault::None) return;
  if (on && !enabled_) {
    // Bumpless start: hold the current position.
    x_set_ = enc_;
    integ_ = 0.0;
    d_filt_ = 0.0;
  }
  enabled_ = on;
  profiling_ = false;
  settling_ = false;
  homing_ = false;
}

bool Axis::start_homing() {
  if (!enabled_) return false;
  profiling_ = false;
  homing_ = true;
  homed_ = false;
  return true;
}

bool Axis::move_abs(double target, double vmax, double amax) {
  if (!enabled_ || target < 0.0 || target > p_.stroke) return false;
  profile_ = TrapezoidProfile(x_set_, target, vmax > 0.0 ? vmax : p_.vmax,
                              amax > 0.0 ? amax : p_.amax);
  profile_t0_ = t_;
  profiling_ = true;
  settling_ = false;
  return true;
}

void Axis::set_setpoint(double x) {
  profiling_ = false;
  // A raw jump settles like the end of a move (integrator active until in position).
  settling_ = true;
  settle_t0_ = t_;
  in_pos_time_ = 0.0;
  x_set_ = x;
}

void Axis::home() {
  home_motor_ = s_.x_motor;
  home_carriage_ = s_.x_carriage;
  enc_ = read_encoder();
  prev_enc_ = enc_;
  x_set_ = enc_;
  integ_ = 0.0;
  homed_ = true;
}

bool Axis::busy() const { return profiling_ || settling_ || homing_; }

void Axis::clear_fault() { fault_ = AxisFault::None; }

// Force transmitted to the carriage: motor force minus the friction actually applied.
// At rest under stiction this is the external load only.
double Axis::load_cell() const { return s_.force - s_.friction; }

double Axis::supply_current(double v_supply) const {
  if (v_supply <= 0.0) return 0.0;
  const double p_elec = p_.winding_r * s_.i * s_.i + s_.force * s_.v;
  return p_.idle_current + std::max(0.0, p_elec) / (p_.drive_efficiency * v_supply);
}

}  // namespace teststand
