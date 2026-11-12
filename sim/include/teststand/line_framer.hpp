#pragma once

#include <cstddef>
#include <optional>
#include <string>

namespace teststand {

// Splits a TCP byte stream into '\n'-terminated lines. Bytes may arrive in arbitrary
// chunks; '\r' before '\n' is dropped. A line longer than `max_line` is reported once
// as overflow and discarded up to its terminator.
class LineFramer {
 public:
  explicit LineFramer(std::size_t max_line = 1024) : max_(max_line) {}

  void feed(const char* data, std::size_t n) { buf_.append(data, n); }

  struct Line {
    std::string text;
    bool overflow = false;
  };

  std::optional<Line> next() {
    for (;;) {
      const auto nl = buf_.find('\n');
      if (nl == std::string::npos) {
        if (buf_.size() > max_) {
          // Keep discarding until the terminator shows up.
          buf_.clear();
          if (!discarding_) {
            discarding_ = true;
            return Line{"", true};
          }
        }
        return std::nullopt;
      }
      std::string line = buf_.substr(0, nl);
      buf_.erase(0, nl + 1);
      if (discarding_) {
        discarding_ = false;
        continue;
      }
      if (!line.empty() && line.back() == '\r') line.pop_back();
      if (line.size() > max_) return Line{"", true};
      return Line{std::move(line), false};
    }
  }

 private:
  std::size_t max_;
  std::string buf_;
  bool discarding_ = false;
};

}  // namespace teststand
