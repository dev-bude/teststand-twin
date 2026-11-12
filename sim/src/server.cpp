#include "teststand/server.hpp"

#include <algorithm>
#include <array>
#include <deque>

#include "teststand/line_framer.hpp"
#include "teststand/protocol.hpp"

namespace teststand {

using asio::ip::tcp;

// Serialised async writes: at most one async_write in flight per socket.
class Writer {
 public:
  explicit Writer(tcp::socket& s) : socket_(s) {}

  template <typename Self>
  void write(std::shared_ptr<Self> self, std::string data) {
    queue_.push_back(std::move(data));
    if (queue_.size() == 1) pump(std::move(self));
  }
  std::size_t pending() const { return queue_.size(); }

 private:
  template <typename Self>
  void pump(std::shared_ptr<Self> self) {
    asio::async_write(socket_, asio::buffer(queue_.front()),
                      [this, self](std::error_code ec, std::size_t) {
                        if (ec) {
                          queue_.clear();
                          self->close();
                          return;
                        }
                        queue_.pop_front();
                        if (!queue_.empty()) pump(self);
                      });
  }

  tcp::socket& socket_;
  std::deque<std::string> queue_;
};

class ControlConnection : public std::enable_shared_from_this<ControlConnection> {
 public:
  ControlConnection(tcp::socket socket, Cell& cell)
      : socket_(std::move(socket)), writer_(socket_), session_(cell), delay_(socket_.get_executor()) {}

  void start() {
    socket_.set_option(tcp::no_delay(true));
    read();
  }

  // Called from the server tick.
  void poll() {
    if (!waiting_) return;
    if (auto r = session_.poll_wait()) {
      waiting_ = false;
      deliver(std::move(*r));
    }
  }

  void close() {
    std::error_code ec;
    socket_.close(ec);
    delay_.cancel();
  }

  bool open() const { return socket_.is_open(); }

 private:
  void read() {
    auto self = shared_from_this();
    socket_.async_read_some(asio::buffer(buf_), [this, self](std::error_code ec, std::size_t n) {
      if (ec) {
        close();
        return;
      }
      framer_.feed(buf_.data(), n);
      process();
      read();
    });
  }

  // Handle buffered lines strictly in order; stop while a reply is pending.
  void process() {
    while (!waiting_ && !delaying_ && socket_.is_open()) {
      auto line = framer_.next();
      if (!line) return;
      Reply r = line->overflow ? session_.handle("\x01") : session_.handle(line->text);
      if (r.waiting) {
        waiting_ = true;
        return;
      }
      deliver(std::move(r));
    }
  }

  void deliver(Reply r) {
    if (!r.send) {
      process();
      return;
    }
    if (r.delay_ms <= 0.0) {
      writer_.write(shared_from_this(), r.text + "\n");
      process();
      return;
    }
    delaying_ = true;
    delay_.expires_after(std::chrono::microseconds(static_cast<long>(r.delay_ms * 1000.0)));
    auto self = shared_from_this();
    delay_.async_wait([this, self, text = std::move(r.text)](std::error_code ec) {
      delaying_ = false;
      if (ec || !socket_.is_open()) return;
      writer_.write(self, text + "\n");
      process();
    });
  }

  tcp::socket socket_;
  Writer writer_;
  Session session_;
  LineFramer framer_{Session::kMaxLine};
  std::array<char, 4096> buf_{};
  asio::steady_timer delay_;
  bool waiting_ = false;
  bool delaying_ = false;
};

class TelemetryConnection : public std::enable_shared_from_this<TelemetryConnection> {
 public:
  explicit TelemetryConnection(tcp::socket socket) : socket_(std::move(socket)), writer_(socket_) {}

  void start() {
    socket_.set_option(tcp::no_delay(true));
    // Detect the client going away; anything it sends is ignored.
    auto self = shared_from_this();
    socket_.async_read_some(asio::buffer(sink_), [this, self](std::error_code ec, std::size_t) {
      if (ec) close();
    });
  }

  void send(const std::string& frame) {
    // Slow consumer: drop frames instead of buffering without bound.
    if (writer_.pending() < 64) writer_.write(shared_from_this(), frame);
  }

  void close() {
    std::error_code ec;
    socket_.close(ec);
  }

  bool open() const { return socket_.is_open(); }

 private:
  tcp::socket socket_;
  Writer writer_;
  std::array<char, 256> sink_{};
};

Server::Server(asio::io_context& io, Cell& cell, const std::string& bind,
               std::uint16_t control_port, std::uint16_t telemetry_port)
    : io_(io),
      cell_(cell),
      control_(io, tcp::endpoint(asio::ip::make_address(bind), control_port)),
      telemetry_(io, tcp::endpoint(asio::ip::make_address(bind), telemetry_port)),
      timer_(io) {}

void Server::start() {
  last_tick_ = next_frame_ = std::chrono::steady_clock::now();
  accept_control();
  accept_telemetry();
  schedule_tick();
}

void Server::stop() {
  stopped_ = true;
  std::error_code ec;
  control_.close(ec);
  telemetry_.close(ec);
  timer_.cancel();
  for (auto& w : controls_) {
    if (auto c = w.lock()) c->close();
  }
  for (auto& w : listeners_) {
    if (auto l = w.lock()) l->close();
  }
}

void Server::accept_control() {
  control_.async_accept([this](std::error_code ec, tcp::socket socket) {
    if (ec) return;
    auto conn = std::make_shared<ControlConnection>(std::move(socket), cell_);
    controls_.push_back(conn);
    conn->start();
    accept_control();
  });
}

void Server::accept_telemetry() {
  telemetry_.async_accept([this](std::error_code ec, tcp::socket socket) {
    if (ec) return;
    auto conn = std::make_shared<TelemetryConnection>(std::move(socket));
    listeners_.push_back(conn);
    conn->start();
    accept_telemetry();
  });
}

void Server::schedule_tick() {
  if (stopped_) return;
  timer_.expires_after(kTick);
  timer_.async_wait([this](std::error_code ec) {
    if (ec) return;
    tick();
    schedule_tick();
  });
}

void Server::tick() {
  const auto now = std::chrono::steady_clock::now();
  const double wall = std::chrono::duration<double>(now - last_tick_).count();
  last_tick_ = now;

  if (cell_.mode == ClockMode::Realtime) {
    step_debt_ += wall * cell_.speed / Cell::kDt;
    // Never try to catch up more than one tick's worth (e.g. after a debugger pause).
    step_debt_ = std::min(step_debt_, static_cast<double>(kMaxStepsPerTick));
    while (step_debt_ >= 1.0) {
      cell_.step();
      step_debt_ -= 1.0;
    }
  } else {
    step_debt_ = 0.0;
  }

  controls_.erase(std::remove_if(controls_.begin(), controls_.end(),
                                 [](const auto& w) {
                                   auto c = w.lock();
                                   return !c || !c->open();
                                 }),
                  controls_.end());
  for (auto& w : controls_) {
    if (auto c = w.lock()) c->poll();
  }

  // Frames follow a fixed deadline grid, so a coarse OS timer (15.6 ms on Windows) still
  // averages out to the requested rate instead of rounding every period up to two ticks.
  if (cell_.tele_rate > 0.0 && now >= next_frame_) {
    const auto period = std::chrono::duration_cast<std::chrono::steady_clock::duration>(
        std::chrono::duration<double>(1.0 / cell_.tele_rate));
    next_frame_ += period;
    if (next_frame_ < now) next_frame_ = now + period;  // fell behind: resync, don't burst
    listeners_.erase(std::remove_if(listeners_.begin(), listeners_.end(),
                                    [](const auto& w) {
                                      auto l = w.lock();
                                      return !l || !l->open();
                                    }),
                     listeners_.end());
    if (!listeners_.empty()) {
      const std::string frame = cell_.telemetry_json() + "\n";
      for (auto& w : listeners_) {
        if (auto l = w.lock()) l->send(frame);
      }
    }
  }
}

}  // namespace teststand
