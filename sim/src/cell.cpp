#include "teststand/cell.hpp"

#include <algorithm>
#include <cmath>
#include <nlohmann/json.hpp>

namespace teststand {

namespace {

// Instrument noise uses its own stream so adding a query never changes the axis trajectory.
constexpr std::uint64_t kInstrumentStream = 0x9E3779B97F4A7C15ULL;

struct FaultSpec {
  double default_value;
};

const std::map<std::string, FaultSpec>& fault_specs() {
  static const std::map<std::string, FaultSpec> specs = {
      {"ENC_NOISE", {5.0}},     // multiplier on encoder sigma
      {"BACKLASH", {20.0}},     // play band in um
      {"FRICTION", {3.0}},      // multiplier on Coulomb friction
      {"OVERHEAT", {5.0}},      // blocked cooling: Rth * k, Cth / k (tau unchanged)
      {"PSU_DROPOUT", {0.0}},   // one-shot, output collapses for kDropout
      {"COMM_DELAY", {200.0}},  // ms added to every response
      {"COMM_TIMEOUT", {0.0}},  // one-shot: next response is dropped
      {"COMM_GARBAGE", {0.0}},  // one-shot: next response is malformed
  };
  return specs;
}

}  // namespace

Cell::Cell(SimConfig cfg, std::uint64_t seed)
    : cfg_(std::move(cfg)),
      seed_(seed),
      rng_(seed ^ kInstrumentStream),
      axis_(cfg_.axis, seed) {}

void Cell::reset() {
  rng_.seed(seed_ ^ kInstrumentStream);
  axis_ = Axis(cfg_.axis, seed_);
  psu_ = PsuState{};
  t_ = 0.0;
  dropout_until_ = -1.0;
  last_axis_fault_ = AxisFault::None;
  faults_.clear();
  errors_.clear();
  dmm_channel = 1;
}

void Cell::reseed(std::uint64_t seed) {
  seed_ = seed;
  reset();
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
  t_ += kDt;
  if (dropout_until_ >= 0.0 && t_ >= dropout_until_) {
    dropout_until_ = -1.0;
    faults_.erase("PSU_DROPOUT");
  }
}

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

bool Cell::set_fault(const std::string& name, std::optional<double> value) {
  const auto it = fault_specs().find(name);
  if (it == fault_specs().end()) return false;
  faults_[name] = value.value_or(it->second.default_value);
  if (name == "PSU_DROPOUT") dropout_until_ = t_ + kDropout;
  apply_faults();
  return true;
}

bool Cell::clear_fault(const std::string& name) {
  if (name.empty()) {
    faults_.clear();
    dropout_until_ = -1.0;
  } else {
    if (fault_specs().count(name) == 0) return false;
    faults_.erase(name);
    if (name == "PSU_DROPOUT") dropout_until_ = -1.0;
  }
  apply_faults();
  return true;
}

void Cell::apply_faults() {
  AxisParams& p = axis_.params();
  const AxisParams& base = cfg_.axis;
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
        {"state", state}}},
      {"psu", {{"v", psu_voltage()}, {"i", psu_current()}, {"out", psu_.output}}},
      {"faults", active_faults()},
  };
  return j.dump();
}

}  // namespace teststand
