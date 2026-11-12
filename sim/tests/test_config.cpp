#include <gtest/gtest.h>

#include <stdexcept>

#include "teststand/config.hpp"

using teststand::AxisParams;

TEST(Config, DefaultFileMatchesCompiledDefaults) {
  const auto cfg = teststand::load_config(TESTSTAND_DEFAULT_CONFIG);
  const AxisParams d;
  EXPECT_DOUBLE_EQ(cfg.axis.mass, d.mass);
  EXPECT_DOUBLE_EQ(cfg.axis.backlash, d.backlash);
  EXPECT_DOUBLE_EQ(cfg.axis.enc_scale_err, d.enc_scale_err);
  EXPECT_DOUBLE_EQ(cfg.axis.kp, d.kp);
  EXPECT_DOUBLE_EQ(cfg.axis.t_trip, d.t_trip);
  EXPECT_EQ(cfg.axis.feed_forward, d.feed_forward);
}

TEST(Config, OverridesAndComments) {
  const auto cfg = teststand::parse_config(
      R"({"_comment": "x", "axis": {"_note": 1, "backlash_m": 2e-5, "feed_forward": false}})");
  EXPECT_DOUBLE_EQ(cfg.axis.backlash, 2e-5);
  EXPECT_FALSE(cfg.axis.feed_forward);
  EXPECT_DOUBLE_EQ(cfg.axis.mass, AxisParams{}.mass);
}

TEST(Config, UnknownKeysThrow) {
  EXPECT_THROW(teststand::parse_config(R"({"axis": {"bcklash_m": 1}})"), std::runtime_error);
  EXPECT_THROW(teststand::parse_config(R"({"robot": {}})"), std::runtime_error);
}
