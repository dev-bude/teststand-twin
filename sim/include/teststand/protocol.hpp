#pragma once

#include <functional>
#include <map>
#include <string>
#include <vector>

#include "teststand/cell.hpp"

namespace teststand {

// What the transport should do with the result of one command line.
struct Reply {
  std::string text;          // without line terminator
  bool send = true;          // false: COMM_TIMEOUT swallowed the response
  double delay_ms = 0.0;     // COMM_DELAY
  // REALTIME only: the transport must poll `Session::poll_wait` until it yields the text.
  bool waiting = false;
};

// One control connection. Owns per-connection settings (SYST:TSTAMP) and turns command
// lines into replies against the shared Cell. Transport-agnostic, so golden transcripts
// test it without sockets.
class Session {
 public:
  explicit Session(Cell& cell) : cell_(cell) {}

  Reply handle(const std::string& line);
  // REALTIME *OPC? / SIM:WAIT: returns the final reply once the wait is over.
  std::optional<Reply> poll_wait();

  static constexpr double kDefaultOpcTimeout = 60.0;  // s sim time
  static constexpr std::size_t kMaxLine = 1024;

 private:
  struct Cmd {
    std::string header;             // upper-case, e.g. "DUT:AXIS:MOVE:ABS"
    std::vector<std::string> args;  // as sent
    bool query = false;
  };
  using Handler = std::function<std::string(const Cmd&)>;

  std::string dispatch(const Cmd& cmd);
  std::string error(int code, const std::string& msg);
  Reply finish(std::string body, bool fault_command);
  const std::map<std::string, Handler>& table();

  Cell& cell_;
  bool tstamp_ = false;
  std::map<std::string, Handler> table_;

  // REALTIME wait state
  enum class Wait { None, Opc, Timer };
  Wait wait_ = Wait::None;
  double wait_until_ = 0.0;
  std::function<bool()> wait_busy_;  // what the pending wait is waiting for
};

std::string format_double(double v, int decimals);

}  // namespace teststand
