#pragma once

#include <array>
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
#include "teststand/robot.hpp"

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

using Error = std::optional<std::pair<int, std::string>>;

struct PsuState {
  double v_set = 0.0;
  double i_limit = 1.0;
  bool output = false;
  double r_internal = 0.05;  // ohm
};

// A device under test: serial number plus part parameters (axis config keys, e.g.
// "coulomb_N"), applied to the DUT model when the unit is placed in the fixture.
struct Unit {
  std::string serial;
  std::map<std::string, double> params;
};

enum class FixtureState : std::uint8_t { Open, Clamping, Clamped, Unclamping, Fault };

// One simulated test cell: DUT axis, instruments, handling (tray, robot, fixture, scanner,
// bins), faults and the simulation clock. Not thread-safe: the server drives it from a
// single io_context thread.
class Cell {
 public:
  static constexpr double kDt = Axis::kDt;
  static constexpr double kShunt = 0.1;          // ohm, DMM ch2
  static constexpr double kTempSensor = 0.01;    // V/degC, DMM ch3
  static constexpr double kUndervoltage = 18.0;  // V, DUT drive drops out below this
  static constexpr double kDropout = 0.2;        // s, PSU_DROPOUT duration
  static constexpr double kClampTime = 0.2;      // s
  static constexpr int kSlots = 8;
  static constexpr const char* kBenchSerial = "SN000000";

  // Named robot targets (m, robot base at the origin).
  static const std::map<std::string, Point>& stations();

  explicit Cell(SimConfig cfg = {}, std::uint64_t seed = 1);

  // *RST: rebuild every device from the config, keep seed, mode, speed and bench mode.
  void reset();
  // SIM:SEED: new seed, then reset (same seed + same commands => same results).
  void reseed(std::uint64_t seed);
  // SIM:BENCH: ON = a bench unit sits clamped in the fixture (no handling needed);
  // OFF = empty open fixture, units come from the tray via the robot.
  void set_bench(bool on);
  bool bench() const { return bench_; }

  void step();
  // Advance until `pred` is false or `seconds` of sim time passed.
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
  bool busy() const;
  // Per-device busy, for device-scoped waits (ROBOT1:OPC? etc.).
  bool robot_busy() const { return robot_.busy(); }
  bool fixture_busy() const {
    return fixture_state_ == FixtureState::Clamping || fixture_state_ == FixtureState::Unclamping;
  }

  ClockMode mode = ClockMode::Lockstep;
  double speed = 1.0;       // REALTIME factor
  double tele_rate = 50.0;  // Hz wall time, 0 = off

  // ---- DUT and instruments ----
  Axis& axis() { return axis_; }
  const Axis& axis() const { return axis_; }
  PsuState& psu() { return psu_; }
  double psu_voltage() const;  // at the terminals
  double psu_current() const;
  double dmm_measure(int channel);
  int dmm_channel = 1;
  double load_cell();
  bool dut_mounted() const {
    return fixture_state_ == FixtureState::Clamped && fixture_unit_.has_value();
  }

  // ---- handling ----
  Error tray_load(int slot, Unit unit);
  void tray_clear();
  const std::array<std::optional<Unit>, kSlots>& tray() const { return tray_; }
  Error robot_pick(const std::string& source);  // "1".."8" or "FIXTURE"
  Error robot_place(const std::string& target);  // FIXTURE, BUFFER, BIN_PASS, BIN_FAIL
  Error robot_home();
  // Manual jog (teach-pendant style): free XY move with Z up, Z axis, gripper.
  Error robot_move(Point p);
  Error robot_z(bool down);
  Error robot_grip(bool close);
  void robot_abort() { robot_.abort(); }
  void robot_reset() { robot_.reset(); }
  const Robot& robot() const { return robot_; }
  const std::optional<Unit>& held() const { return held_; }
  Error fixture_clamp();
  Error fixture_unclamp();
  void fixture_reset();
  FixtureState fixture_state() const { return fixture_state_; }
  const std::optional<Unit>& fixture_unit() const { return fixture_unit_; }
  // Serial of the unit in the fixture, or an error (no unit, failed read).
  std::pair<std::string, Error> scan();
  const std::vector<std::string>& bin(bool pass) const { return pass ? bin_pass_ : bin_fail_; }

  // ---- faults ----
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
  void mount(const std::optional<Unit>& unit);
  Error robot_ready() const;
  bool near_fixture() const;
  std::deque<Robot::Action> program(const std::string& station, bool close,
                                    std::function<void()> transfer) const;

  SimConfig cfg_;
  std::uint64_t seed_;
  Rng rng_;
  Axis axis_;
  AxisParams unit_axis_;  // config + unit parameters, before faults
  PsuState psu_;
  double t_ = 0.0;
  double dropout_until_ = -1.0;
  AxisFault last_axis_fault_ = AxisFault::None;
  std::map<std::string, double> faults_;
  std::deque<std::pair<int, std::string>> errors_;

  bool bench_ = true;
  std::array<std::optional<Unit>, kSlots> tray_{};
  Robot robot_;
  std::optional<Unit> held_;
  std::string robot_at_ = "HOME";  // named station, or "" after a free jog move
  Point robot_target_{0.30, 0.20};
  std::string robot_op_;
  FixtureState fixture_state_ = FixtureState::Open;
  std::optional<Unit> fixture_unit_;
  std::optional<Unit> buffer_unit_;
  double fixture_timer_ = 0.0;
  std::vector<std::string> bin_pass_, bin_fail_;
};

}  // namespace teststand
