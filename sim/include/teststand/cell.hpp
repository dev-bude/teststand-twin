#pragma once

#include <cstdint>
#include <deque>
#include <map>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "teststand/axis.hpp"
#include "teststand/config.hpp"
#include "teststand/rng.hpp"

namespace teststand {

enum class ClockMode : std::uint8_t { Realtime, Lockstep };

// Protocol error codes (docs: internal PROTOCOL.md).
namespace err {
inline constexpr int kSyntax = 1;
inline constexpr int kUnknown = 2;
inline constexpr int kRange = 3;
inline constexpr int kBusy = 10;
inline constexpr int kNotHomed = 11;
inline constexpr int kNoUnit = 12;
inline constexpr int kCollision = 17;
inline constexpr int kClampFault = 18;
inline constexpr int kInterlock = 19;
inline constexpr int kOvercurrent = 20;
inline constexpr int kOvertemp = 21;
inline constexpr int kUndervoltage = 22;
}  // namespace err

struct PsuState {
  double v_set = 0.0;
  double i_limit = 1.0;
  bool output = false;
  double r_internal = 0.05;  // ohm
};

// One simulated test cell: DUT axis, instruments, faults and the simulation clock.
// Not thread-safe: the server drives it from a single io_context thread.
class Cell {
 public:
  static constexpr double kDt = Axis::kDt;
  static constexpr double kShunt = 0.1;          // ohm, DMM ch2
  static constexpr double kTempSensor = 0.01;    // V/degC, DMM ch3
  static constexpr double kUndervoltage = 18.0;  // V, DUT drive drops out below this
  static constexpr double kDropout = 0.2;        // s, PSU_DROPOUT duration

  explicit Cell(SimConfig cfg = {}, std::uint64_t seed = 1);

  // *RST: rebuild every device from the config, keep seed, mode and speed.
  void reset();
  // SIM:SEED: new seed, then reset (same seed + same commands => same results).
  void reseed(std::uint64_t seed);

  void step();
  // Advance until `pred` is false or `seconds` of sim time passed. Returns sim time used.
  template <typename Pred>
  double advance_while(Pred pred, double seconds) {
    const double t0 = t_;
    while (pred() && t_ - t0 < seconds - 0.5 * kDt) step();
    return t_ - t0;
  }
  void advance(double seconds) {
    advance_while([] { return true; }, seconds);
  }

  double time() const { return t_; }
  bool busy() const { return axis_.busy(); }

  ClockMode mode = ClockMode::Lockstep;
  double speed = 1.0;  // REALTIME factor
  double tele_rate = 50.0;  // Hz wall time, 0 = off

  // Devices
  Axis& axis() { return axis_; }
  const Axis& axis() const { return axis_; }
  PsuState& psu() { return psu_; }
  double psu_voltage() const;  // at the terminals
  double psu_current() const;
  double dmm_measure(int channel);
  int dmm_channel = 1;
  double load_cell();

  // Faults
  // Returns false for an unknown name.
  bool set_fault(const std::string& name, std::optional<double> value);
  bool clear_fault(const std::string& name);  // "" clears all
  std::vector<std::string> active_faults() const;
  double comm_delay_ms() const;
  bool take_comm_timeout();
  bool take_comm_garbage();

  // SCPI-style error queue
  void push_error(int code, const std::string& msg);
  std::optional<std::pair<int, std::string>> pop_error();

  std::string telemetry_json() const;

 private:
  void apply_faults();

  SimConfig cfg_;
  std::uint64_t seed_;
  Rng rng_;
  Axis axis_;
  PsuState psu_;
  double t_ = 0.0;
  double dropout_until_ = -1.0;
  AxisFault last_axis_fault_ = AxisFault::None;
  std::map<std::string, double> faults_;
  std::deque<std::pair<int, std::string>> errors_;
};

}  // namespace teststand
