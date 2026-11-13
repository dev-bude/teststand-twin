#include "teststand/protocol.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <sstream>

#include <nlohmann/json.hpp>

#include "teststand/version.hpp"

namespace teststand {

namespace {

constexpr const char* kWait = "\x01WAIT";

struct ProtocolError {
  int code;
  std::string msg;
};

std::string upper(std::string s) {
  std::transform(s.begin(), s.end(), s.begin(),
                 [](unsigned char c) { return static_cast<char>(std::toupper(c)); });
  return s;
}

double number(const std::string& s) {
  char* end = nullptr;
  const double v = std::strtod(s.c_str(), &end);
  if (s.empty() || end != s.c_str() + s.size() || !std::isfinite(v)) {
    throw ProtocolError{err::kSyntax, "invalid number '" + s + "'"};
  }
  return v;
}

double in_range(double v, double lo, double hi, const char* what) {
  if (v < lo || v > hi) {
    throw ProtocolError{err::kRange, std::string(what) + " out of range"};
  }
  return v;
}

bool on_off(const std::string& s) {
  const auto u = upper(s);
  if (u == "ON" || u == "1") return true;
  if (u == "OFF" || u == "0") return false;
  throw ProtocolError{err::kSyntax, "expected ON|OFF"};
}

void want_args(const std::vector<std::string>& args, std::size_t lo, std::size_t hi) {
  if (args.size() < lo || args.size() > hi) {
    throw ProtocolError{err::kSyntax, "wrong number of parameters"};
  }
}

std::string garble(const std::string& text) {
  // Deterministic and printable, but never a valid reply.
  std::string g(text.rbegin(), text.rend());
  return "#" + g + "~";
}

}  // namespace

std::string format_double(double v, int decimals) {
  char buf[64];
  std::snprintf(buf, sizeof(buf), "%.*f", decimals, v);
  std::string s = buf;
  if (s.rfind("-0", 0) == 0 && std::strtod(buf, nullptr) == 0.0) s.erase(0, 1);
  return s;
}

std::string Session::error(int code, const std::string& msg) {
  cell_.push_error(code, msg);
  return "ERR " + std::to_string(code) + " " + msg;
}

Reply Session::handle(const std::string& raw) {
  std::string line = raw;
  while (!line.empty() && (line.back() == '\r' || line.back() == '\n' || line.back() == ' ')) {
    line.pop_back();
  }
  const auto first = line.find_first_not_of(" \t");
  if (first == std::string::npos) return Reply{"", false};  // empty line: no reply
  line.erase(0, first);

  Cmd cmd;
  std::istringstream in(line);
  in >> cmd.header;
  cmd.header = upper(cmd.header);
  for (std::string a; in >> a;) cmd.args.push_back(a);
  cmd.query = cmd.header.back() == '?';
  const bool fault_command = cmd.header.rfind("FAULT:", 0) == 0;

  std::string body;
  const bool printable = std::all_of(line.begin(), line.end(), [](unsigned char c) {
    return c == '\t' || (c >= 0x20 && c < 0x7F);
  });
  if (!printable || line.size() > kMaxLine) {
    body = error(err::kSyntax, "invalid characters or line too long");
  } else {
    try {
      body = dispatch(cmd);
    } catch (const ProtocolError& e) {
      body = error(e.code, e.msg);
    }
  }
  if (body == kWait) {
    Reply r;
    r.waiting = true;
    return r;
  }
  return finish(std::move(body), fault_command);
}

Reply Session::finish(std::string body, bool fault_command) {
  Reply r;
  if (tstamp_) body = "@" + format_double(cell_.time(), 3) + " " + body;
  r.delay_ms = cell_.comm_delay_ms();
  if (!fault_command) {
    if (cell_.take_comm_timeout()) {
      r.send = false;
    } else if (cell_.take_comm_garbage()) {
      body = garble(body);
    }
  }
  r.text = std::move(body);
  return r;
}

std::optional<Reply> Session::poll_wait() {
  switch (wait_) {
    case Wait::None:
      return std::nullopt;
    case Wait::Opc: {
      const bool busy = wait_busy_ ? wait_busy_() : cell_.busy();
      if (busy && cell_.time() < wait_until_) return std::nullopt;
      wait_ = Wait::None;
      return finish(busy ? "0" : "1", false);
    }
    case Wait::Timer:
      if (cell_.time() < wait_until_) return std::nullopt;
      wait_ = Wait::None;
      return finish("OK", false);
  }
  return std::nullopt;
}

std::string Session::dispatch(const Cmd& cmd) {
  const auto& t = table();
  const auto it = t.find(cmd.header);
  if (it == t.end()) throw ProtocolError{err::kUnknown, "unknown command " + cmd.header};
  return it->second(cmd);
}

const std::map<std::string, Session::Handler>& Session::table() {
  if (!table_.empty()) return table_;
  Cell& c = cell_;
  auto& T = table_;
  const std::string version = teststand::version();

  // ---- common ----
  auto idn = [version](const std::string& dev) {
    return [version, dev](const Cmd& cmd) {
      want_args(cmd.args, 0, 0);
      return "TESTSTAND,SIM-" + dev + ",SN0001," + version;
    };
  };
  T["*IDN?"] = idn("CELL");
  for (const char* dev : {"PSU1", "DMM1", "DUT", "REF1", "LOAD1", "ROBOT1", "FIXTURE1", "SCAN1"}) {
    T[std::string(dev) + ":*IDN?"] = idn(dev);
  }
  T["*RST"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 0, 0);
    c.reset();
    return std::string("OK");
  };
  // *OPC? waits for everything; DEV:OPC? only for that device, so a robot preparing the next
  // unit and an axis under test can move in parallel without waiting for each other.
  auto opc = [this, &c](std::function<bool()> busy) {
    return [this, &c, busy](const Cmd& cmd) {
      want_args(cmd.args, 0, 1);
      const double timeout = cmd.args.empty() ? kDefaultOpcTimeout
                                              : in_range(number(cmd.args[0]), 0.0, 3600.0, "timeout");
      if (c.mode == ClockMode::Lockstep) {
        c.advance_while(busy, timeout);
        return std::string(busy() ? "0" : "1");
      }
      wait_ = Wait::Opc;
      wait_busy_ = busy;
      wait_until_ = c.time() + timeout;
      return std::string(kWait);
    };
  };
  T["*OPC?"] = opc([&c] { return c.busy(); });
  T["ROBOT1:OPC?"] = opc([&c] { return c.robot_busy(); });
  T["DUT:AXIS:OPC?"] = opc([&c] { return c.axis().busy(); });
  T["FIXTURE1:OPC?"] = opc([&c] { return c.fixture_busy(); });
  T["*CLS"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 0, 0);
    while (c.pop_error()) {
    }
    return std::string("OK");
  };
  T["SYST:ERR?"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 0, 0);
    const auto e = c.pop_error();
    if (!e) return std::string("0,\"No error\"");
    return std::to_string(e->first) + ",\"" + e->second + "\"";
  };
  T["SYST:TSTAMP"] = [this](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    tstamp_ = on_off(cmd.args[0]);
    return std::string("OK");
  };
  T["SYST:TSTAMP?"] = [this](const Cmd&) { return std::string(tstamp_ ? "ON" : "OFF"); };

  // ---- simulation control ----
  T["SIM:MODE"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 1, 2);
    const auto m = upper(cmd.args[0]);
    if (m == "LOCKSTEP") {
      want_args(cmd.args, 1, 1);
      c.mode = ClockMode::Lockstep;
    } else if (m == "REALTIME") {
      if (cmd.args.size() == 2) c.speed = in_range(number(cmd.args[1]), 0.01, 1000.0, "speed");
      c.mode = ClockMode::Realtime;
    } else {
      throw ProtocolError{err::kSyntax, "expected REALTIME|LOCKSTEP"};
    }
    return std::string("OK");
  };
  T["SIM:MODE?"] = [&c](const Cmd&) {
    return c.mode == ClockMode::Lockstep ? std::string("LOCKSTEP")
                                         : "REALTIME " + format_double(c.speed, 2);
  };
  T["SIM:SPEED"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    if (upper(cmd.args[0]) == "MAX") {
      c.mode = ClockMode::Lockstep;
    } else {
      c.speed = in_range(number(cmd.args[0]), 0.01, 1000.0, "speed");
      c.mode = ClockMode::Realtime;
    }
    return std::string("OK");
  };
  T["SIM:SPEED?"] = [&c](const Cmd&) {
    return c.mode == ClockMode::Lockstep ? std::string("MAX") : format_double(c.speed, 2);
  };
  T["SIM:SEED"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    const double s = in_range(number(cmd.args[0]), 0.0, 4294967295.0, "seed");
    if (s != std::floor(s)) throw ProtocolError{err::kRange, "seed must be an integer"};
    c.reseed(static_cast<std::uint64_t>(s));
    return std::string("OK");
  };
  T["SIM:TIME?"] = [&c](const Cmd&) { return format_double(c.time(), 3); };
  T["SIM:WAIT"] = [this, &c](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    const double s = in_range(number(cmd.args[0]), 0.0, 3600.0, "wait");
    if (c.mode == ClockMode::Lockstep) {
      c.advance(s);
      return std::string("OK");
    }
    wait_ = Wait::Timer;
    wait_until_ = c.time() + s;
    return std::string(kWait);
  };
  T["TELE:RATE"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    c.tele_rate = upper(cmd.args[0]) == "OFF" ? 0.0 : in_range(number(cmd.args[0]), 0.0, 50.0, "rate");
    return std::string("OK");
  };
  T["TELE:RATE?"] = [&c](const Cmd&) { return format_double(c.tele_rate, 1); };

  // ---- PSU1 ----
  T["PSU1:VOLT"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    c.psu().v_set = in_range(number(cmd.args[0]), 0.0, 60.0, "voltage");
    return std::string("OK");
  };
  T["PSU1:VOLT?"] = [&c](const Cmd&) { return format_double(c.psu().v_set, 3); };
  T["PSU1:CURR:LIM"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    c.psu().i_limit = in_range(number(cmd.args[0]), 0.0, 10.0, "current limit");
    return std::string("OK");
  };
  T["PSU1:CURR:LIM?"] = [&c](const Cmd&) { return format_double(c.psu().i_limit, 3); };
  T["PSU1:OUTP"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    c.psu().output = on_off(cmd.args[0]);
    return std::string("OK");
  };
  T["PSU1:OUTP?"] = [&c](const Cmd&) { return std::string(c.psu().output ? "ON" : "OFF"); };
  T["PSU1:MEAS:VOLT?"] = [&c](const Cmd&) { return format_double(c.psu_voltage(), 3); };
  T["PSU1:MEAS:CURR?"] = [&c](const Cmd&) { return format_double(c.psu_current(), 4); };

  // ---- DMM1 ----
  T["DMM1:CONF:CHAN"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    const double ch = in_range(number(cmd.args[0]), 1.0, 3.0, "channel");
    if (ch != std::floor(ch)) throw ProtocolError{err::kRange, "channel out of range"};
    c.dmm_channel = static_cast<int>(ch);
    return std::string("OK");
  };
  T["DMM1:CONF:CHAN?"] = [&c](const Cmd&) { return std::to_string(c.dmm_channel); };
  T["DMM1:MEAS?"] = [&c](const Cmd&) { return format_double(c.dmm_measure(c.dmm_channel), 6); };

  // ---- DUT axis (positions in mm on the wire) ----
  auto require_ready = [&c]() {
    Axis& a = c.axis();
    if (a.fault() != AxisFault::None) {
      throw ProtocolError{static_cast<int>(a.fault()), "axis fault, send DUT:AXIS:RESET"};
    }
    if (!a.enabled()) throw ProtocolError{err::kInterlock, "axis not enabled"};
    if (a.busy()) throw ProtocolError{err::kBusy, "axis busy"};
  };
  T["DUT:AXIS:ENABLE"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    Axis& a = c.axis();
    if (on_off(cmd.args[0])) {
      if (a.fault() != AxisFault::None) {
        throw ProtocolError{static_cast<int>(a.fault()), "axis fault, send DUT:AXIS:RESET"};
      }
      if (c.psu_voltage() < Cell::kUndervoltage) {
        throw ProtocolError{err::kInterlock, "DUT supply off"};
      }
      if (!c.dut_mounted()) {
        throw ProtocolError{err::kInterlock, "no unit clamped in fixture"};
      }
      a.enable(true);
    } else {
      a.enable(false);
    }
    return std::string("OK");
  };
  T["DUT:AXIS:RESET"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 0, 0);
    c.axis().clear_fault();
    return std::string("OK");
  };
  T["DUT:AXIS:HOME"] = [require_ready, &c](const Cmd& cmd) {
    want_args(cmd.args, 0, 0);
    require_ready();
    c.axis().start_homing();
    return std::string("OK");
  };
  T["DUT:AXIS:MOVE:ABS"] = [require_ready, &c](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    const double mm = number(cmd.args[0]);
    require_ready();
    if (!c.axis().homed()) throw ProtocolError{err::kNotHomed, "axis not homed"};
    in_range(mm, 0.0, c.axis().params().stroke * 1e3, "position");
    c.axis().move_abs(mm * 1e-3);
    return std::string("OK");
  };
  T["DUT:AXIS:VEL"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    c.axis().params().vmax = in_range(number(cmd.args[0]), 1.0, 500.0, "velocity") * 1e-3;
    return std::string("OK");
  };
  T["DUT:AXIS:VEL?"] = [&c](const Cmd&) { return format_double(c.axis().params().vmax * 1e3, 1); };
  T["DUT:AXIS:POS?"] = [&c](const Cmd&) { return format_double(c.axis().encoder() * 1e3, 4); };
  T["DUT:AXIS:STATE?"] = [&c](const Cmd&) {
    const Axis& a = c.axis();
    if (a.fault() != AxisFault::None) return std::string("FAULT");
    if (!a.enabled()) return std::string("DISABLED");
    if (a.homing()) return std::string("HOMING");
    if (a.busy()) return std::string("MOVING");
    return std::string(a.homed() ? "IDLE" : "NOT_HOMED");
  };
  T["REF1:POS?"] = [&c](const Cmd&) { return format_double(c.axis().reference() * 1e3, 5); };
  T["LOAD1:FORCE?"] = [&c](const Cmd&) { return format_double(c.load_cell(), 3); };

  // ---- handling: tray, robot, fixture, scanner, bins ----
  auto check = [](const Error& e) {
    if (e) throw ProtocolError{e->first, e->second};
    return std::string("OK");
  };
  T["SIM:BENCH"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    c.set_bench(on_off(cmd.args[0]));
    return std::string("OK");
  };
  T["SIM:BENCH?"] = [&c](const Cmd&) { return std::string(c.bench() ? "ON" : "OFF"); };
  T["TRAY:LOAD"] = [&c, check](const Cmd& cmd) {
    if (cmd.args.size() < 2) throw ProtocolError{err::kSyntax, "wrong number of parameters"};
    const double slot = number(cmd.args[0]);
    const std::string& serial = cmd.args[1];
    const bool valid = !serial.empty() && serial.size() <= 32 &&
                       std::all_of(serial.begin(), serial.end(), [](unsigned char ch) {
                         return std::isalnum(ch) || ch == '-' || ch == '_';
                       });
    if (!valid) throw ProtocolError{err::kSyntax, "invalid serial"};
    Unit unit{serial, {}};
    if (cmd.args.size() > 2) {
      std::string json;
      for (std::size_t k = 2; k < cmd.args.size(); ++k) json += cmd.args[k] + " ";
      const auto j = nlohmann::json::parse(json, nullptr, false);
      if (!j.is_object()) throw ProtocolError{err::kSyntax, "unit params must be a JSON object"};
      for (const auto& [key, value] : j.items()) {
        if (!value.is_number()) throw ProtocolError{err::kSyntax, "unit param " + key + " not a number"};
        unit.params[key] = value.get<double>();
      }
    }
    if (slot != std::floor(slot)) throw ProtocolError{err::kRange, "slot out of range"};
    return check(c.tray_load(static_cast<int>(slot), std::move(unit)));
  };
  T["TRAY:CLEAR"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 0, 0);
    c.tray_clear();
    return std::string("OK");
  };
  T["TRAY:STATE?"] = [&c](const Cmd&) {
    std::string out;
    for (const auto& slot : c.tray()) out += (out.empty() ? "" : ",") + (slot ? slot->serial : "EMPTY");
    return out;
  };
  T["ROBOT1:HOME"] = [&c, check](const Cmd& cmd) {
    want_args(cmd.args, 0, 0);
    return check(c.robot_home());
  };
  T["ROBOT1:PICK"] = [&c, check](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    return check(c.robot_pick(upper(cmd.args[0])));
  };
  T["ROBOT1:PLACE"] = [&c, check](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    return check(c.robot_place(upper(cmd.args[0])));
  };
  T["ROBOT1:MOVE"] = [&c, check](const Cmd& cmd) {
    want_args(cmd.args, 2, 2);
    const double x = number(cmd.args[0]), y = number(cmd.args[1]);
    return check(c.robot_move({x * 1e-3, y * 1e-3}));
  };
  T["ROBOT1:Z"] = [&c, check](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    const auto v = upper(cmd.args[0]);
    if (v != "UP" && v != "DOWN") throw ProtocolError{err::kSyntax, "expected UP|DOWN"};
    return check(c.robot_z(v == "DOWN"));
  };
  T["ROBOT1:GRIP"] = [&c, check](const Cmd& cmd) {
    want_args(cmd.args, 1, 1);
    const auto v = upper(cmd.args[0]);
    if (v != "OPEN" && v != "CLOSE") throw ProtocolError{err::kSyntax, "expected OPEN|CLOSE"};
    return check(c.robot_grip(v == "CLOSE"));
  };
  T["ROBOT1:ABORT"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 0, 0);
    c.robot_abort();
    return std::string("OK");
  };
  T["ROBOT1:RESET"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 0, 0);
    c.robot_reset();
    return std::string("OK");
  };
  T["ROBOT1:STATE?"] = [&c](const Cmd&) {
    switch (c.robot().state()) {
      case Robot::State::Idle:
        return std::string("IDLE");
      case Robot::State::Moving:
        return std::string("MOVING");
      case Robot::State::Error:
        return std::string("ERROR");
    }
    return std::string("ERROR");
  };
  T["ROBOT1:POS?"] = [&c](const Cmd&) {
    const Point p = c.robot().position();
    return format_double(p.x * 1e3, 1) + "," + format_double(p.y * 1e3, 1) + "," +
           (c.robot().z() == Robot::Z::Up ? "UP" : "DOWN");
  };
  T["ROBOT1:HOLD?"] = [&c](const Cmd&) {
    return c.held() ? c.held()->serial : std::string("NONE");
  };
  T["FIXTURE1:CLAMP"] = [&c, check](const Cmd& cmd) {
    want_args(cmd.args, 0, 0);
    return check(c.fixture_clamp());
  };
  T["FIXTURE1:UNCLAMP"] = [&c, check](const Cmd& cmd) {
    want_args(cmd.args, 0, 0);
    return check(c.fixture_unclamp());
  };
  T["FIXTURE1:RESET"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 0, 0);
    c.fixture_reset();
    return std::string("OK");
  };
  T["FIXTURE1:STATE?"] = [&c](const Cmd&) {
    switch (c.fixture_state()) {
      case FixtureState::Open:
        return std::string("OPEN");
      case FixtureState::Clamped:
        return std::string("CLAMPED");
      case FixtureState::Fault:
        return std::string("FAULT");
      default:
        return std::string("MOVING");
    }
  };
  T["SCAN1:READ?"] = [&c](const Cmd&) {
    auto [serial, e] = c.scan();
    if (e) throw ProtocolError{e->first, e->second};
    return serial;
  };
  T["BIN:COUNT?"] = [&c](const Cmd&) {
    return std::to_string(c.bin(true).size()) + "," + std::to_string(c.bin(false).size());
  };

  // ---- fault injection ----
  T["FAULT:SET"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 1, 2);
    std::optional<double> v;
    if (cmd.args.size() == 2) v = number(cmd.args[1]);
    if (!c.set_fault(upper(cmd.args[0]), v)) {
      throw ProtocolError{err::kRange, "unknown fault " + cmd.args[0]};
    }
    return std::string("OK");
  };
  T["FAULT:CLEAR"] = [&c](const Cmd& cmd) {
    want_args(cmd.args, 0, 1);
    if (!c.clear_fault(cmd.args.empty() ? "" : upper(cmd.args[0]))) {
      throw ProtocolError{err::kRange, "unknown fault " + cmd.args[0]};
    }
    return std::string("OK");
  };
  T["FAULT:LIST?"] = [&c](const Cmd&) {
    std::string out;
    for (const auto& f : c.active_faults()) out += (out.empty() ? "" : ",") + f;
    return out.empty() ? std::string("NONE") : out;
  };
  return table_;
}

}  // namespace teststand
