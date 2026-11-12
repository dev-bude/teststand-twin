#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <vector>

#include "teststand/axis.hpp"

using teststand::Axis;
using teststand::AxisFault;
using teststand::AxisParams;

namespace {

void run(Axis& a, double seconds) {
  const auto n = static_cast<long>(seconds / Axis::kDt + 0.5);
  for (long k = 0; k < n; ++k) a.step();
}

Axis ready_axis(const AxisParams& p = {}, std::uint64_t seed = 1) {
  Axis a(p, seed);
  a.home();
  a.enable(true);
  return a;
}

// Profiled move to `target`, then hold; returns mean reference position while holding.
double settle_at(Axis& a, double target) {
  EXPECT_TRUE(a.move_abs(target));
  while (a.busy()) a.step();
  run(a, 0.3);
  double sum = 0.0;
  const int n = 100;
  for (int k = 0; k < n; ++k) {
    a.step();
    sum += a.reference();
  }
  return sum / n;
}

double bidirectional_error(double backlash) {
  AxisParams p;
  p.backlash = backlash;
  Axis a = ready_axis(p);
  settle_at(a, 0.040);
  const double from_below = settle_at(a, 0.050);
  settle_at(a, 0.060);
  const double from_above = settle_at(a, 0.050);
  return from_above - from_below;
}

}  // namespace

TEST(Axis, StepResponseSettlesWithBoundedOvershoot) {
  Axis a = ready_axis();
  const double target = 1e-3;
  a.set_setpoint(target);
  double peak = 0.0;
  double settled_at = -1.0;
  for (int k = 0; k < 500; ++k) {
    a.step();
    const double x = a.reference();
    peak = std::max(peak, x);
    if (std::abs(x - target) > 10e-6) settled_at = -1.0;
    else if (settled_at < 0.0) settled_at = a.time();
  }
  const double overshoot = (peak - target) / target;
  EXPECT_LT(overshoot, 0.05);
  ASSERT_GT(settled_at, 0.0);
  EXPECT_LT(settled_at, 0.12);
}

TEST(Axis, ProfiledMoveEndsOnTarget) {
  Axis a = ready_axis();
  ASSERT_TRUE(a.move_abs(0.150));
  while (a.busy()) a.step();
  run(a, 0.3);
  EXPECT_NEAR(a.encoder(), 0.150, 3e-6);
  EXPECT_EQ(a.fault(), AxisFault::None);
}

TEST(Axis, MoveRejectedOutsideStrokeOrDisabled) {
  Axis a = ready_axis();
  EXPECT_FALSE(a.move_abs(0.250));
  EXPECT_FALSE(a.move_abs(-0.001));
  a.enable(false);
  EXPECT_FALSE(a.move_abs(0.050));
}

TEST(Axis, BacklashProducesBidirectionalError) {
  EXPECT_NEAR(bidirectional_error(5e-6), 5e-6, 1.5e-6);
  EXPECT_NEAR(bidirectional_error(20e-6), 20e-6, 1.5e-6);
  // Tolerance: one encoder count plus the integrator deadband.
  EXPECT_NEAR(bidirectional_error(0.0), 0.0, 1.5e-6);
}

TEST(Axis, HigherFrictionIncreasesFollowingError) {
  auto peak_following_error = [](double coulomb) {
    AxisParams p;
    p.coulomb = coulomb;
    p.feed_forward = false;
    Axis a = ready_axis(p);
    EXPECT_TRUE(a.move_abs(0.100));
    double peak = 0.0;
    while (a.busy()) {
      a.step();
      peak = std::max(peak, std::abs(a.setpoint() - a.encoder()));
    }
    return peak;
  };
  EXPECT_GT(peak_following_error(15.0), 1.5 * peak_following_error(3.0));
}

TEST(Axis, ThermalReachesAnalyticSteadyState) {
  AxisParams p;
  p.load_force = 60.0;  // holding current 3 A
  Axis a = ready_axis(p);
  run(a, 10.0 * p.r_th * p.c_th);
  const double i = p.load_force / p.force_const;
  const double rise = p.winding_r * i * i * p.r_th;
  EXPECT_NEAR(a.state().temp - p.t_amb, rise, 0.01 * rise);
}

TEST(Axis, OvertemperatureTripsAndDisables) {
  AxisParams p;
  p.load_force = 60.0;
  p.r_th = 10.0;
  Axis a = ready_axis(p);
  run(a, 2000.0);
  EXPECT_EQ(a.fault(), AxisFault::Overtemperature);
  EXPECT_FALSE(a.enabled());
  a.enable(true);
  EXPECT_FALSE(a.enabled()) << "enable must be refused until the fault is cleared";
}

TEST(Axis, OvercurrentTripsWhenSaturatedTooLong) {
  AxisParams p;
  p.load_force = 120.0;  // more than Kf * I_max = 100 N
  Axis a = ready_axis(p);
  run(a, 1.0);
  EXPECT_EQ(a.fault(), AxisFault::Overcurrent);
  EXPECT_FALSE(a.enabled());
}

TEST(Axis, SameSeedGivesBitIdenticalTrajectory) {
  auto trace = [](std::uint64_t seed) {
    Axis a = ready_axis({}, seed);
    a.move_abs(0.080);
    std::vector<double> out;
    for (int k = 0; k < 1500; ++k) {
      a.step();
      out.push_back(a.encoder());
      out.push_back(a.state().i);
    }
    return out;
  };
  EXPECT_EQ(trace(7), trace(7));
  EXPECT_NE(trace(7), trace(8));
}

TEST(Axis, HomingRunFindsSwitchAndZeroesFrames) {
  Axis a(AxisParams{}, 3);
  a.enable(true);
  EXPECT_FALSE(a.homed());
  ASSERT_TRUE(a.start_homing());
  EXPECT_TRUE(a.busy());
  while (a.busy() && a.time() < 10.0) a.step();
  // 50 mm at 20 mm/s
  EXPECT_NEAR(a.time(), 2.5, 0.1);
  EXPECT_TRUE(a.homed());
  run(a, 0.3);
  // Small overtravel after the switch while the carriage decelerates.
  EXPECT_NEAR(a.encoder(), 0.0, 10e-6);
  EXPECT_NEAR(a.reference(), 0.0, 10e-6);
  ASSERT_TRUE(a.move_abs(0.020));
  while (a.busy()) a.step();
  run(a, 0.3);
  EXPECT_NEAR(a.encoder(), 0.020, 3e-6);
  // Both frames were zeroed while moving down (carriage +bl/2 relative to the motor);
  // approaching from below puts it at -bl/2, so REF reads one full play band short.
  EXPECT_NEAR(a.reference(), 0.020 - a.params().backlash, 2.5e-6);
}

TEST(Axis, LoadCellReadsExternalLoadAtRest) {
  AxisParams p;
  p.load_force = 7.0;
  Axis a = ready_axis(p);
  run(a, 0.5);
  EXPECT_NEAR(a.load_cell(), 7.0, 0.5);
  AxisParams q;
  Axis b = ready_axis(q);
  run(b, 0.5);
  EXPECT_NEAR(b.load_cell(), 0.0, 0.5);
}

TEST(Axis, AuxPowerRaisesSteadyStateTemperature) {
  AxisParams p;
  p.aux_power = 8.0;
  Axis a(p, 1);
  run(a, 10.0 * p.r_th * p.c_th);
  EXPECT_NEAR(a.state().temp, p.t_amb + 8.0 * p.r_th, 0.01 * 8.0 * p.r_th);
}

TEST(Axis, SupplyCurrentIsIdleAtRest) {
  Axis a(AxisParams{}, 1);
  EXPECT_DOUBLE_EQ(a.supply_current(24.0), 0.35);
  EXPECT_DOUBLE_EQ(a.supply_current(0.0), 0.0);
}

TEST(Axis, SupplyCurrentRisesWhileMoving) {
  Axis a = ready_axis();
  a.move_abs(0.100);
  double peak = 0.0;
  while (a.busy()) {
    a.step();
    peak = std::max(peak, a.supply_current(24.0));
  }
  EXPECT_GT(peak, 0.40);
}
