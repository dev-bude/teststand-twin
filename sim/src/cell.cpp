#include "teststand/cell.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <nlohmann/json.hpp>

namespace teststand {

namespace {

// Instrument noise uses its own stream so adding a query never changes the axis trajectory.
constexpr std::uint64_t kInstrumentStream = 0x9E3779B97F4A7C15ULL;

// FNV-1a: portable string hash for per-unit seeds (std::hash differs between libraries).
std::uint64_t fnv1a(const std::string& s) {
  std::uint64_t h = 0xcbf29ce484222325ULL;
  for (unsigned char c : s) {
    h ^= c;
    h *= 0x100000001b3ULL;
  }
  return h;
}

struct FaultSpec {
  double default_value;
};

const std::map<std::string, FaultSpec>& fault_specs() {
  static const std::map<std::string, FaultSpec> specs = {
      {"ENC_NOISE", {5.0}},        // multiplier on encoder sigma
      {"BACKLASH", {20.0}},        // play band in um
      {"FRICTION", {3.0}},         // multiplier on Coulomb friction
      {"OVERHEAT", {5.0}},         // blocked cooling: Rth * k, Cth / k (tau unchanged)
      {"PSU_DROPOUT", {0.0}},      // one-shot, output collapses for kDropout
      {"COMM_DELAY", {200.0}},     // ms added to every response
      {"COMM_TIMEOUT", {0.0}},     // one-shot: next response is dropped
      {"COMM_GARBAGE", {0.0}},     // one-shot: next response is malformed
      {"ROBOT_COLLISION", {0.0}},  // one-shot: next robot move stops half way, ERR 17
      {"CLAMP_FAIL", {0.0}},       // one-shot: next clamp ends in FAULT, ERR 18
      {"SCAN_FAIL", {1.0}},        // the next n scanner reads fail
  };
  return specs;
}

const char* fixture_name(FixtureState s) {
  switch (s) {
    case FixtureState::Open:
      return "OPEN";
    case FixtureState::Clamped:
      return "CLAMPED";
    case FixtureState::Fault:
      return "FAULT";
    case FixtureState::Clamping:
    case FixtureState::Unclamping:
      return "MOVING";
  }
  return "?";
}

const char* robot_name(Robot::State s) {
  switch (s) {
    case Robot::State::Idle:
      return "IDLE";
    case Robot::State::Moving:
      return "MOVING";
    case Robot::State::Error:
      return "ERROR";
  }
  return "?";
}

}  // namespace

const std::map<std::string, Point>& Cell::stations() {
  static const std::map<std::string, Point> s = [] {
    std::map<std::string, Point> m;
    for (int k = 0; k < kSlots; ++k) {
      m["SLOT" + std::to_string(k + 1)] = {-0.20 + 0.05 * k, 0.30};
    }
    m["FIXTURE"] = {0.40, 0.10};
    m["BIN_PASS"] = {0.25, -0.30};
    m["BIN_FAIL"] = {-0.10, -0.35};
    m["HOME"] = {0.30, 0.20};
    m["BUFFER"] = {0.40, 0.00};  // staging nest next to the fixture (pipelining)
    return m;
  }();
  return s;
}

Cell::Cell(SimConfig cfg, std::uint64_t seed)
    : cfg_(std::move(cfg)), seed_(seed), rng_(seed ^ kInstrumentStream), axis_(cfg_.axis, seed) {
  reset();
}

void Cell::reset() {
  rng_.seed(seed_ ^ kInstrumentStream);
  psu_ = PsuState{};
  t_ = 0.0;
  dropout_until_ = -1.0;
  faults_.clear();
  errors_.clear();
  dmm_channel = 1;
  tray_ = {};
  robot_ = Robot();
  robot_.on_error = [this](int code, const std::string& msg) {
    if (code == err::kCollision) faults_.erase("ROBOT_COLLISION");
    push_error(code, msg);
  };
  held_.reset();
  buffer_unit_.reset();
  robot_at_ = "HOME";
  robot_target_ = stations().at("HOME");
  robot_op_.clear();
  bin_pass_.clear();
  bin_fail_.clear();
  fixture_timer_ = 0.0;
  if (bench_) {
    fixture_unit_ = Unit{kBenchSerial, {}};
    fixture_state_ = FixtureState::Clamped;
  } else {
    fixture_unit_.reset();
    fixture_state_ = FixtureState::Open;
  }
  mount(fixture_unit_);
}

void Cell::reseed(std::uint64_t seed) {
  seed_ = seed;
  reset();
}

void Cell::set_bench(bool on) {
  bench_ = on;
  reset();
}

void Cell::mount(const std::optional<Unit>& unit) {
  unit_axis_ = cfg_.axis;
  std::uint64_t seed = seed_;
  if (unit) {
    for (const auto& [key, value] : unit->params) set_axis_param(unit_axis_, key, value);
    if (unit->serial != kBenchSerial) seed ^= fnv1a(unit->serial);
  }
  axis_ = Axis(unit_axis_, seed);
  last_axis_fault_ = AxisFault::None;
  apply_faults();
}

bool Cell::busy() const {
  return axis_.busy() || robot_.busy() || fixture_state_ == FixtureState::Clamping ||
         fixture_state_ == FixtureState::Unclamping;
}

void Cell::step() {
  // DUT drive needs supply voltage.
  if (axis_.enabled() && psu_voltage() < kUndervoltage) {
    axis_.enable(false);
    push_error(err::kUndervoltage, "DUT supply undervoltage, drive disabled");
  }
  // DUT electronics heat the same thermal node while powered.
  axis_.params().aux_power = psu_voltage() * axis_.params().idle_current;
  axis_.step();
  if (axis_.fault() != last_axis_fault_) {
    last_axis_fault_ = axis_.fault();
    if (last_axis_fault_ == AxisFault::Overcurrent) {
      push_error(err::kOvercurrent, "overcurrent trip");
    } else if (last_axis_fault_ == AxisFault::Overtemperature) {
      push_error(err::kOvertemp, "overtemperature trip");
    }
  }

  robot_.step(kDt);

  if (fixture_state_ == FixtureState::Clamping || fixture_state_ == FixtureState::Unclamping) {
    fixture_timer_ -= kDt;
    if (fixture_timer_ <= 1e-9) {
      if (fixture_state_ == FixtureState::Unclamping) {
        fixture_state_ = FixtureState::Open;
      } else if (faults_.erase("CLAMP_FAIL") > 0) {
        fixture_state_ = FixtureState::Fault;
        push_error(err::kClampFault, "clamp fault");
      } else {
        fixture_state_ = FixtureState::Clamped;
      }
    }
  }

  t_ += kDt;
  if (dropout_until_ >= 0.0 && t_ >= dropout_until_) {
    dropout_until_ = -1.0;
    faults_.erase("PSU_DROPOUT");
  }
}

// ---- instruments ----

double Cell::psu_voltage() const {
  if (!psu_.output || dropout_until_ >= 0.0) return 0.0;
  const double demand = axis_.supply_current(psu_.v_set);
  if (demand > psu_.i_limit) {
    // Constant-current mode: the voltage folds back.
    return psu_.v_set * psu_.i_limit / demand;
  }
  return psu_.v_set - psu_.r_internal * demand;
}

double Cell::psu_current() const {
  if (!psu_.output || dropout_until_ >= 0.0) return 0.0;
  return std::min(axis_.supply_current(psu_.v_set), psu_.i_limit);
}

double Cell::dmm_measure(int channel) {
  switch (channel) {
    case 1:
      return psu_voltage() + rng_.normal(0.0, 1e-3);
    case 2:
      return psu_current() * kShunt + rng_.normal(0.0, 10e-6);
    case 3:
      return axis_.state().temp * kTempSensor + rng_.normal(0.0, 0.5e-3);
    default:
      return 0.0;
  }
}

double Cell::load_cell() { return axis_.load_cell() + rng_.normal(0.0, 0.05); }

// ---- handling ----

Error Cell::tray_load(int slot, Unit unit) {
  if (slot < 1 || slot > kSlots) return Error{{err::kRange, "slot out of range"}};
  for (const auto& [key, value] : unit.params) {
    AxisParams probe;
    if (!set_axis_param(probe, key, value)) {
      return Error{{err::kRange, "unknown unit parameter " + key}};
    }
  }
  if (tray_[static_cast<std::size_t>(slot - 1)]) return Error{{err::kBusy, "slot occupied"}};
  tray_[static_cast<std::size_t>(slot - 1)] = std::move(unit);
  return std::nullopt;
}

void Cell::tray_clear() { tray_ = {}; }

Error Cell::robot_ready() const {
  if (robot_.state() == Robot::State::Error) {
    return Error{{err::kCollision, "robot in ERROR, send ROBOT1:RESET"}};
  }
  if (robot_.busy()) return Error{{err::kBusy, "robot busy"}};
  return std::nullopt;
}

std::deque<Robot::Action> Cell::program(const std::string& station, bool close,
                                        std::function<void()> transfer) const {
  using K = Robot::Action::Kind;
  const Point p = stations().at(station);
  std::deque<Robot::Action> prog;
  prog.push_back({K::Move, p, {}});
  prog.push_back({K::ZDown, p, {}});
  prog.push_back({close ? K::Close : K::Open, p, std::move(transfer)});
  prog.push_back({K::ZUp, p, {}});
  return prog;
}

Error Cell::robot_pick(const std::string& source) {
  if (auto e = robot_ready()) return e;
  if (held_) return Error{{err::kInterlock, "gripper already holding a unit"}};
  if (source == "BUFFER") {
    if (!buffer_unit_) return Error{{err::kNoUnit, "buffer empty"}};
    robot_.run(program("BUFFER", true, [this] {
      held_ = std::move(buffer_unit_);
      buffer_unit_.reset();
    }));
    robot_at_ = "BUFFER";
    robot_target_ = stations().at(robot_at_);
    robot_op_ = "PICK BUFFER";
    return std::nullopt;
  }
  if (source == "FIXTURE") {
    if (fixture_state_ != FixtureState::Open) {
      return Error{{err::kInterlock, "fixture not open"}};
    }
    if (!fixture_unit_) return Error{{err::kNoUnit, "no unit in fixture"}};
    robot_.run(program("FIXTURE", true, [this] {
      held_ = std::move(fixture_unit_);
      fixture_unit_.reset();
      mount(std::nullopt);
    }));
    robot_at_ = "FIXTURE";
    robot_target_ = stations().at(robot_at_);
    robot_op_ = "PICK FIXTURE";
    return std::nullopt;
  }
  char* end = nullptr;
  const long slot = std::strtol(source.c_str(), &end, 10);
  if (source.empty() || *end != '\0' || slot < 1 || slot > kSlots) {
    return Error{{err::kRange, "slot out of range"}};
  }
  auto& cell = tray_[static_cast<std::size_t>(slot - 1)];
  if (!cell) return Error{{err::kNoUnit, "slot " + source + " empty"}};
  robot_.run(program("SLOT" + source, true, [this, &cell] {
    held_ = std::move(cell);
    cell.reset();
  }));
  robot_at_ = "SLOT" + source;
  robot_target_ = stations().at(robot_at_);
  robot_op_ = "PICK SLOT" + source;
  return std::nullopt;
}

Error Cell::robot_place(const std::string& target) {
  if (auto e = robot_ready()) return e;
  if (!held_) return Error{{err::kNoUnit, "gripper empty"}};
  if (target == "FIXTURE") {
    if (fixture_state_ != FixtureState::Open) {
      return Error{{err::kInterlock, "fixture not open"}};
    }
    if (fixture_unit_) return Error{{err::kInterlock, "fixture occupied"}};
    robot_.run(program("FIXTURE", false, [this] {
      fixture_unit_ = std::move(held_);
      held_.reset();
      mount(fixture_unit_);
    }));
  } else if (target == "BUFFER") {
    if (buffer_unit_) return Error{{err::kInterlock, "buffer occupied"}};
    robot_.run(program("BUFFER", false, [this] {
      buffer_unit_ = std::move(held_);
      held_.reset();
    }));
  } else if (target == "BIN_PASS" || target == "BIN_FAIL") {
    const bool pass = target == "BIN_PASS";
    robot_.run(program(target, false, [this, pass] {
      (pass ? bin_pass_ : bin_fail_).push_back(held_->serial);
      held_.reset();
    }));
  } else {
    return Error{{err::kRange, "unknown place target " + target}};
  }
  robot_at_ = target;
  robot_target_ = stations().at(robot_at_);
  robot_op_ = "PLACE " + target;
  return std::nullopt;
}

Error Cell::robot_home() {
  if (auto e = robot_ready()) return e;
  using K = Robot::Action::Kind;
  const Point p = stations().at("HOME");
  std::deque<Robot::Action> prog;
  if (robot_.z() == Robot::Z::Down) prog.push_back({K::ZUp, p, {}});
  prog.push_back({K::Move, p, {}});
  robot_.run(std::move(prog));
  robot_at_ = "HOME";
  robot_target_ = p;
  robot_op_ = "HOME";
  return std::nullopt;
}

Error Cell::robot_move(Point p) {
  if (auto e = robot_ready()) return e;
  if (!Robot::ik(p)) return Error{{err::kRange, "target unreachable"}};
  if (robot_.z() == Robot::Z::Down) return Error{{err::kInterlock, "lift Z before moving"}};
  using K = Robot::Action::Kind;
  robot_.run({{K::Move, p, {}}});
  robot_at_.clear();
  robot_target_ = p;
  char buf[64];
  std::snprintf(buf, sizeof(buf), "MOVE %.0f %.0f", p.x * 1e3, p.y * 1e3);
  robot_op_ = buf;
  return std::nullopt;
}

Error Cell::robot_z(bool down) {
  if (auto e = robot_ready()) return e;
  if (down && fixture_state_ != FixtureState::Open && near_fixture()) {
    return Error{{err::kInterlock, "fixture not open"}};
  }
  using K = Robot::Action::Kind;
  robot_.run({{down ? K::ZDown : K::ZUp, robot_.position(), {}}});
  robot_op_ = down ? "Z DOWN" : "Z UP";
  return std::nullopt;
}

Error Cell::robot_grip(bool close) {
  if (auto e = robot_ready()) return e;
  using K = Robot::Action::Kind;
  robot_.run({{close ? K::Close : K::Open, robot_.position(), {}}});
  robot_op_ = close ? "GRIP CLOSE" : "GRIP OPEN";
  return std::nullopt;
}

bool Cell::near_fixture() const {
  const Point f = stations().at("FIXTURE"), r = robot_.position();
  return std::hypot(r.x - f.x, r.y - f.y) < 0.045;
}

Error Cell::fixture_clamp() {
  if (fixture_state_ == FixtureState::Fault) {
    return Error{{err::kClampFault, "fixture fault, send FIXTURE1:RESET"}};
  }
  if (fixture_state_ == FixtureState::Clamped) return std::nullopt;
  if (fixture_state_ != FixtureState::Open) return Error{{err::kBusy, "fixture moving"}};
  // In the fixture = heading there, or down near it (also after a manual jog).
  const bool heading_in = robot_at_ == "FIXTURE" && robot_.busy();
  if (heading_in || (robot_.z() == Robot::Z::Down && near_fixture())) {
    return Error{{err::kInterlock, "robot in fixture"}};
  }
  fixture_state_ = FixtureState::Clamping;
  fixture_timer_ = kClampTime;
  return std::nullopt;
}

Error Cell::fixture_unclamp() {
  if (fixture_state_ == FixtureState::Open) return std::nullopt;
  if (fixture_state_ != FixtureState::Clamped) {
    return Error{{err::kBusy, "fixture moving or in fault"}};
  }
  if (axis_.enabled()) return Error{{err::kInterlock, "DUT drive enabled"}};
  fixture_state_ = FixtureState::Unclamping;
  fixture_timer_ = kClampTime;
  return std::nullopt;
}

void Cell::fixture_reset() {
  if (fixture_state_ == FixtureState::Fault) fixture_state_ = FixtureState::Open;
}

std::pair<std::string, Error> Cell::scan() {
  if (!fixture_unit_) return {"", Error{{err::kNoUnit, "no unit in fixture"}}};
  const auto it = faults_.find("SCAN_FAIL");
  if (it != faults_.end()) {
    if ((it->second -= 1.0) < 0.5) faults_.erase(it);
    return {"", Error{{err::kNoUnit, "no read"}}};
  }
  return {fixture_unit_->serial, std::nullopt};
}

// ---- faults ----

bool Cell::set_fault(const std::string& name, std::optional<double> value) {
  const auto it = fault_specs().find(name);
  if (it == fault_specs().end()) return false;
  faults_[name] = value.value_or(it->second.default_value);
  if (name == "PSU_DROPOUT") dropout_until_ = t_ + kDropout;
  if (name == "ROBOT_COLLISION") robot_.arm_collision();
  apply_faults();
  return true;
}

bool Cell::clear_fault(const std::string& name) {
  if (name.empty()) {
    faults_.clear();
    dropout_until_ = -1.0;
    robot_.disarm_collision();
  } else {
    if (fault_specs().count(name) == 0) return false;
    faults_.erase(name);
    if (name == "PSU_DROPOUT") dropout_until_ = -1.0;
    if (name == "ROBOT_COLLISION") robot_.disarm_collision();
  }
  apply_faults();
  return true;
}

void Cell::apply_faults() {
  AxisParams& p = axis_.params();
  const AxisParams& base = unit_axis_;
  auto get = [&](const char* n) -> std::optional<double> {
    const auto it = faults_.find(n);
    return it == faults_.end() ? std::nullopt : std::optional<double>(it->second);
  };
  p.enc_sigma = base.enc_sigma * get("ENC_NOISE").value_or(1.0);
  p.backlash = get("BACKLASH") ? *get("BACKLASH") * 1e-6 : base.backlash;
  p.coulomb = base.coulomb * get("FRICTION").value_or(1.0);
  const double overheat = get("OVERHEAT").value_or(1.0);
  p.r_th = base.r_th * overheat;
  p.c_th = base.c_th / overheat;
}

std::vector<std::string> Cell::active_faults() const {
  std::vector<std::string> out;
  for (const auto& [name, value] : faults_) out.push_back(name);
  return out;
}

double Cell::comm_delay_ms() const {
  const auto it = faults_.find("COMM_DELAY");
  return it == faults_.end() ? 0.0 : it->second;
}

bool Cell::take_comm_timeout() { return faults_.erase("COMM_TIMEOUT") > 0; }

bool Cell::take_comm_garbage() { return faults_.erase("COMM_GARBAGE") > 0; }

void Cell::push_error(int code, const std::string& msg) {
  errors_.emplace_back(code, msg);
  if (errors_.size() > 32) errors_.pop_front();
}

std::optional<std::pair<int, std::string>> Cell::pop_error() {
  if (errors_.empty()) return std::nullopt;
  auto e = errors_.front();
  errors_.pop_front();
  return e;
}

std::string Cell::telemetry_json() const {
  const auto& s = axis_.state();
  const char* state = axis_.fault() != AxisFault::None ? "FAULT"
                      : !axis_.enabled()               ? "DISABLED"
                      : axis_.homing()                 ? "HOMING"
                      : axis_.busy()                   ? "MOVING"
                                                       : "IDLE";
  auto serial_or_null = [](const std::optional<Unit>& u) {
    return u ? nlohmann::json(u->serial) : nlohmann::json(nullptr);
  };
  nlohmann::json tray = nlohmann::json::array();
  for (const auto& slot : tray_) tray.push_back(serial_or_null(slot));
  const Joints q = robot_.joints();
  const Point p = robot_.position();
  nlohmann::json j = {
      {"t", std::round(t_ * 1000.0) / 1000.0},
      {"axis",
       {{"pos", axis_.encoder()},
        {"ref", axis_.reference()},
        {"set", axis_.setpoint()},
        {"vel", s.v},
        {"i", s.i},
        {"force", s.force},
        {"T", s.temp},
        {"homed", axis_.homed()},
        {"state", state},
        {"i_max", axis_.params().i_max},
        {"t_trip", axis_.params().t_trip},
        {"backlash", axis_.params().backlash}}},
      {"psu",
       {{"v", psu_voltage()},
        {"i", psu_current()},
        {"out", psu_.output},
        {"v_set", psu_.v_set},
        {"limit", psu_.i_limit}}},
      {"robot",
       {{"j1", q.q1},
        {"j2", q.q2},
        {"x", p.x},
        {"y", p.y},
        {"z", robot_.z() == Robot::Z::Up ? "UP" : "DOWN"},
        {"gripper", robot_.gripper_closed() ? "CLOSED" : "OPEN"},
        {"zl", robot_.z_level()},
        {"gl", robot_.grip_level()},
        {"holding", held_.has_value()},
        {"unit", serial_or_null(held_)},
        {"state", robot_name(robot_.state())},
        {"op", robot_.state() == Robot::State::Idle ? nlohmann::json(nullptr) : nlohmann::json(robot_op_)},
        {"target", robot_at_},
        {"tx", robot_target_.x},
        {"ty", robot_target_.y}}},
      {"fixture",
       {{"state", fixture_name(fixture_state_)},
        {"unit", serial_or_null(fixture_unit_)},
        // jaw closure 0 = open, 1 = clamped, interpolated while moving
        {"jaw", fixture_state_ == FixtureState::Clamped    ? 1.0
                : fixture_state_ == FixtureState::Clamping   ? 1.0 - fixture_timer_ / kClampTime
                : fixture_state_ == FixtureState::Unclamping ? fixture_timer_ / kClampTime
                : fixture_state_ == FixtureState::Fault      ? 0.5
                                                             : 0.0}}},
      {"tray", tray},
      {"buffer", serial_or_null(buffer_unit_)},
      {"bins", {{"pass", bin_pass_.size()}, {"fail", bin_fail_.size()}}},
      {"bench", bench_},
      {"faults", active_faults()},
  };
  return j.dump();
}

}  // namespace teststand
