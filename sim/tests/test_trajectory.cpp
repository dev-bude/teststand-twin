#include <gtest/gtest.h>

#include <cmath>

#include "teststand/trajectory.hpp"

using teststand::TrapezoidProfile;

TEST(Trajectory, TrapezoidReachesTargetAndRespectsLimits) {
  const TrapezoidProfile p(0.01, 0.15, 0.2, 2.0);
  // 0.1 s accel, 0.01 m each ramp, 0.12 m flat at 0.2 m/s -> 0.6 s flat
  EXPECT_NEAR(p.duration(), 0.8, 1e-12);
  double vmax = 0.0;
  for (double t = 0.0; t <= p.duration(); t += 1e-3) vmax = std::max(vmax, std::abs(p.at(t).vel));
  EXPECT_LE(vmax, 0.2 + 1e-12);
  EXPECT_DOUBLE_EQ(p.at(p.duration() + 1.0).pos, 0.15);
  EXPECT_DOUBLE_EQ(p.at(p.duration() + 1.0).vel, 0.0);
  EXPECT_DOUBLE_EQ(p.at(-1.0).pos, 0.01);
}

TEST(Trajectory, ShortMoveIsTriangular) {
  const TrapezoidProfile p(0.0, 0.002, 0.2, 2.0);
  const double vpeak = std::sqrt(0.002 * 2.0);
  EXPECT_NEAR(p.duration(), 2.0 * vpeak / 2.0, 1e-12);
  EXPECT_NEAR(p.at(p.duration() / 2.0).vel, vpeak, 1e-9);
}

TEST(Trajectory, NegativeDirection) {
  const TrapezoidProfile p(0.1, 0.05, 0.2, 2.0);
  EXPECT_LT(p.at(0.05).vel, 0.0);
  EXPECT_DOUBLE_EQ(p.at(10.0).pos, 0.05);
}

TEST(Trajectory, ZeroDistance) {
  const TrapezoidProfile p(0.05, 0.05, 0.2, 2.0);
  EXPECT_DOUBLE_EQ(p.duration(), 0.0);
  EXPECT_DOUBLE_EQ(p.at(0.1).pos, 0.05);
}
