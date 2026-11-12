#include <gtest/gtest.h>

#include <cmath>

#include "teststand/cell.hpp"
#include "teststand/robot.hpp"

using teststand::Cell;
using teststand::FixtureState;
using teststand::Point;
using teststand::Robot;
using teststand::Unit;

namespace {

void settle(Cell& c, double max_s = 20.0) {
  c.advance_while([&c] { return c.busy(); }, max_s);
}

Cell handling_cell() {
  Cell c;
  c.set_bench(false);
  return c;
}

}  // namespace

TEST(Kinematics, InverseThenForwardRoundTripOnAGrid) {
  int checked = 0;
  for (double x = -0.55; x <= 0.55; x += 0.025) {
    for (double y = -0.55; y <= 0.55; y += 0.025) {
      const auto q = Robot::ik({x, y});
      const double r = std::hypot(x, y);
      if (r > Robot::kL1 + Robot::kL2 || r < Robot::kL1 - Robot::kL2) {
        EXPECT_FALSE(q) << x << "," << y;
        continue;
      }
      if (!q) continue;  // beyond the elbow joint limit
      const Point p = Robot::fk(*q);
      EXPECT_NEAR(p.x, x, 1e-9);
      EXPECT_NEAR(p.y, y, 1e-9);
      EXPECT_LE(q->q2, 0.0) << "elbow-up solution";
      ++checked;
    }
  }
  EXPECT_GT(checked, 1000);
}

TEST(Kinematics, UnreachableTargets) {
  EXPECT_FALSE(Robot::ik({0.60, 0.0}));
  EXPECT_FALSE(Robot::ik({0.01, 0.0}));
  EXPECT_FALSE(Robot::ik({0.0, 0.0}));
}

TEST(Kinematics, AllStationsReachable) {
  for (const auto& [name, p] : Cell::stations()) EXPECT_TRUE(Robot::ik(p)) << name;
}

TEST(Handling, FullUnitCycleAppliesUnitParameters) {
  Cell c = handling_cell();
  EXPECT_FALSE(c.dut_mounted());
  ASSERT_FALSE(c.tray_load(3, Unit{"SN000417", {{"backlash_m", 7e-6}, {"coulomb_N", 3.6}}}));

  ASSERT_FALSE(c.robot_pick("3"));
  settle(c);
  ASSERT_TRUE(c.held());
  EXPECT_EQ(c.held()->serial, "SN000417");
  EXPECT_FALSE(c.tray()[2]);

  ASSERT_FALSE(c.robot_place("FIXTURE"));
  settle(c);
  ASSERT_FALSE(c.fixture_clamp());
  settle(c);
  EXPECT_TRUE(c.dut_mounted());
  EXPECT_DOUBLE_EQ(c.axis().params().backlash, 7e-6);
  EXPECT_DOUBLE_EQ(c.axis().params().coulomb, 3.6);
  EXPECT_EQ(c.scan().first, "SN000417");

  ASSERT_FALSE(c.fixture_unclamp());
  settle(c);
  ASSERT_FALSE(c.robot_pick("FIXTURE"));
  settle(c);
  ASSERT_FALSE(c.robot_place("BIN_PASS"));
  settle(c);
  EXPECT_EQ(c.bin(true), std::vector<std::string>{"SN000417"});
  EXPECT_FALSE(c.fixture_unit());
  EXPECT_FALSE(c.held());
  // A pick-place-clamp-unclamp-pick-place cycle takes a few seconds of sim time.
  EXPECT_GT(c.time(), 5.0);
  EXPECT_LT(c.time(), 20.0);
}

TEST(Handling, Interlocks) {
  Cell c = handling_cell();
  c.tray_load(1, Unit{"A", {}});
  c.tray_load(2, Unit{"B", {}});
  c.robot_pick("1");
  EXPECT_EQ(c.robot_pick("2")->first, teststand::err::kBusy);
  settle(c);
  EXPECT_EQ(c.robot_pick("2")->first, teststand::err::kInterlock) << "gripper full";
  c.robot_place("FIXTURE");
  // Clamping while the robot is down in the fixture is refused.
  c.advance_while([&c] { return c.robot().z() != Robot::Z::Down; }, 5.0);
  EXPECT_EQ(c.fixture_clamp()->first, teststand::err::kInterlock);
  settle(c);
  c.fixture_clamp();
  settle(c);
  c.robot_pick("2");
  settle(c);
  EXPECT_EQ(c.robot_place("FIXTURE")->first, teststand::err::kInterlock) << "fixture clamped";
  c.psu().v_set = 24.0;
  c.psu().output = true;
  c.axis().enable(true);
  EXPECT_EQ(c.fixture_unclamp()->first, teststand::err::kInterlock) << "drive enabled";
  EXPECT_EQ(c.robot_place("ROOF")->first, teststand::err::kRange);
}

TEST(Handling, CollisionStopsTheRobotAndKeepsTheUnitInPlace) {
  Cell c = handling_cell();
  c.tray_load(5, Unit{"SN5", {}});
  c.set_fault("ROBOT_COLLISION", std::nullopt);
  ASSERT_FALSE(c.robot_pick("5"));
  settle(c);
  EXPECT_EQ(c.robot().state(), Robot::State::Error);
  EXPECT_TRUE(c.tray()[4]) << "never reached the gripper";
  const auto e = c.pop_error();
  ASSERT_TRUE(e);
  EXPECT_EQ(e->first, teststand::err::kCollision);
  EXPECT_EQ(c.robot_pick("5")->first, teststand::err::kCollision);
  EXPECT_TRUE(c.active_faults().empty());
  c.robot_reset();
  ASSERT_FALSE(c.robot_pick("5"));
  settle(c);
  EXPECT_EQ(c.held()->serial, "SN5");
}

TEST(Handling, ClampFaultAndScanFault) {
  Cell c;  // bench mode: unit already in the fixture
  ASSERT_FALSE(c.fixture_unclamp());
  settle(c);
  c.set_fault("CLAMP_FAIL", std::nullopt);
  ASSERT_FALSE(c.fixture_clamp());
  settle(c);
  EXPECT_EQ(c.fixture_state(), FixtureState::Fault);
  EXPECT_EQ(c.pop_error()->first, teststand::err::kClampFault);
  EXPECT_EQ(c.fixture_clamp()->first, teststand::err::kClampFault);
  c.fixture_reset();
  ASSERT_FALSE(c.fixture_clamp());
  settle(c);
  EXPECT_EQ(c.fixture_state(), FixtureState::Clamped);

  c.set_fault("SCAN_FAIL", 2.0);
  EXPECT_TRUE(c.scan().second);
  EXPECT_TRUE(c.scan().second);
  EXPECT_EQ(c.scan().first, Cell::kBenchSerial);
}

TEST(Handling, UnknownUnitParameterIsRejected) {
  Cell c = handling_cell();
  EXPECT_EQ(c.tray_load(1, Unit{"X", {{"bcklash_m", 1.0}}})->first, teststand::err::kRange);
  EXPECT_EQ(c.tray_load(0, Unit{"X", {}})->first, teststand::err::kRange);
}

TEST(Handling, SameUnitSameSeedSameDut) {
  auto measure = [](const char* serial) {
    Cell c;
    c.set_bench(false);
    c.tray_load(1, Unit{serial, {}});
    c.robot_pick("1");
    settle(c);
    c.robot_place("FIXTURE");
    settle(c);
    c.fixture_clamp();
    settle(c);
    c.psu().v_set = 24.0;
    c.psu().output = true;
    c.axis().enable(true);
    c.axis().start_homing();
    settle(c);
    return c.axis().encoder();
  };
  EXPECT_EQ(measure("SN1"), measure("SN1"));
}

TEST(Jog, FreeMoveZAndGripWithInterlocks) {
  Cell c;  // bench mode: unit clamped in the fixture
  ASSERT_FALSE(c.robot_move({0.10, 0.25}));
  settle(c);
  EXPECT_NEAR(c.robot().position().x, 0.10, 1e-6);
  EXPECT_NEAR(c.robot().position().y, 0.25, 1e-6);
  EXPECT_EQ(c.robot_move({0.70, 0.0})->first, teststand::err::kRange) << "out of reach";
  ASSERT_FALSE(c.robot_z(true));
  settle(c);
  EXPECT_EQ(c.robot().z(), Robot::Z::Down);
  EXPECT_EQ(c.robot_move({0.2, 0.2})->first, teststand::err::kInterlock) << "lift Z first";
  ASSERT_FALSE(c.robot_grip(true));
  settle(c);
  EXPECT_TRUE(c.robot().gripper_closed());
  ASSERT_FALSE(c.robot_z(false));
  settle(c);
  // Jog over the clamped fixture: lowering Z there is refused.
  ASSERT_FALSE(c.robot_move({0.40, 0.10}));
  settle(c);
  EXPECT_EQ(c.robot_z(true)->first, teststand::err::kInterlock);
}

TEST(Jog, ClampRefusedWhileRobotIsDownAtTheFixtureAfterAJog) {
  Cell c = handling_cell();
  ASSERT_FALSE(c.robot_move({0.40, 0.10}));
  settle(c);
  ASSERT_FALSE(c.robot_z(true));  // fixture is open: allowed
  settle(c);
  EXPECT_EQ(c.fixture_clamp()->first, teststand::err::kInterlock);
}
