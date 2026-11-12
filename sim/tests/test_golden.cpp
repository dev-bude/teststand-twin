// Runs every tests/golden/*.txt transcript against a fresh Cell in LOCKSTEP mode.
//
// Transcript format (shared with the Python tests):
//   # comment
//   -> COMMAND            line sent to the simulator
//   <- exact reply        expected reply, {VERSION} is substituted
//   <~ regex              expected reply matching an ECMAScript regex (full match)
//   <!                    no reply expected (COMM_TIMEOUT)

#include <gtest/gtest.h>

#include <filesystem>
#include <fstream>
#include <regex>
#include <string>
#include <vector>

#include "teststand/cell.hpp"
#include "teststand/protocol.hpp"
#include "teststand/version.hpp"

namespace fs = std::filesystem;
using teststand::Cell;
using teststand::Session;

namespace {

std::vector<fs::path> transcripts() {
  std::vector<fs::path> out;
  for (const auto& e : fs::directory_iterator(TESTSTAND_GOLDEN_DIR)) {
    if (e.path().extension() == ".txt") out.push_back(e.path());
  }
  std::sort(out.begin(), out.end());
  return out;
}

std::string substitute(std::string s) {
  const std::string key = "{VERSION}";
  for (auto p = s.find(key); p != std::string::npos; p = s.find(key)) {
    s.replace(p, key.size(), teststand::version());
  }
  return s;
}

class Golden : public ::testing::TestWithParam<fs::path> {};

}  // namespace

TEST_P(Golden, Transcript) {
  std::ifstream in(GetParam());
  ASSERT_TRUE(in) << GetParam();
  Cell cell;
  Session session(cell);
  teststand::Reply last;
  bool have_reply = false;
  std::string sent;
  int lineno = 0;
  for (std::string line; std::getline(in, line);) {
    ++lineno;
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.empty() || line[0] == '#') continue;
    const std::string tag = line.substr(0, 2);
    const std::string body = line.size() > 3 ? substitute(line.substr(3)) : "";
    const std::string where = GetParam().filename().string() + ":" + std::to_string(lineno) +
                              " after '" + sent + "'";
    if (tag == "->") {
      ASSERT_FALSE(have_reply) << where << ": previous reply not checked";
      sent = body;
      last = session.handle(body);
      ASSERT_FALSE(last.waiting) << where << ": LOCKSTEP must not wait";
      have_reply = true;
    } else if (tag == "<-" || tag == "<~" || tag == "<!") {
      ASSERT_TRUE(have_reply) << where << ": expectation without command";
      have_reply = false;
      if (tag == "<!") {
        EXPECT_FALSE(last.send) << where << ": got '" << last.text << "'";
        continue;
      }
      ASSERT_TRUE(last.send) << where << ": no reply";
      if (tag == "<-") {
        EXPECT_EQ(last.text, body) << where;
      } else {
        EXPECT_TRUE(std::regex_match(last.text, std::regex(body)))
            << where << ": '" << last.text << "' !~ /" << body << "/";
      }
    } else {
      FAIL() << where << ": bad line '" << line << "'";
    }
  }
  EXPECT_FALSE(have_reply) << "last reply not checked";
}

INSTANTIATE_TEST_SUITE_P(Protocol, Golden, ::testing::ValuesIn(transcripts()),
                         [](const auto& info) { return info.param.stem().string(); });
