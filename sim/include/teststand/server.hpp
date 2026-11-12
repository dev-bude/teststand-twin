#pragma once

#include <asio.hpp>
#include <chrono>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "teststand/cell.hpp"

namespace teststand {

class ControlConnection;
class TelemetryConnection;

// TCP front end for one Cell: a control port (SCPI-like request/response, several clients)
// and a telemetry port (JSON lines). Everything runs on one io_context thread, so the
// Cell needs no locking. A periodic tick advances the clock in REALTIME mode, resolves
// pending *OPC? waits and publishes telemetry frames.
class Server {
 public:
  Server(asio::io_context& io, Cell& cell, const std::string& bind, std::uint16_t control_port,
         std::uint16_t telemetry_port);

  void start();
  void stop();
  std::uint16_t control_port() const { return control_.local_endpoint().port(); }
  std::uint16_t telemetry_port() const { return telemetry_.local_endpoint().port(); }

  static constexpr std::chrono::milliseconds kTick{2};
  static constexpr long kMaxStepsPerTick = 20000;

 private:
  void accept_control();
  void accept_telemetry();
  void schedule_tick();
  void tick();

  asio::io_context& io_;
  Cell& cell_;
  asio::ip::tcp::acceptor control_;
  asio::ip::tcp::acceptor telemetry_;
  asio::steady_timer timer_;
  std::vector<std::weak_ptr<ControlConnection>> controls_;
  std::vector<std::weak_ptr<TelemetryConnection>> listeners_;
  std::chrono::steady_clock::time_point last_tick_;
  std::chrono::steady_clock::time_point next_frame_;
  double step_debt_ = 0.0;
  bool stopped_ = false;
};

}  // namespace teststand
