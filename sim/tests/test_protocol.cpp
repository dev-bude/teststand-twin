#include <gtest/gtest.h>

#include <string>

#include "teststand/cell.hpp"
#include "teststand/line_framer.hpp"
#include "teststand/protocol.hpp"

using teststand::Cell;
using teststand::ClockMode;
using teststand::LineFramer;
using teststand::Session;

TEST(LineFramer, AssemblesPartialChunks) {
  LineFramer f;
  auto feed = [&f](const std::string& s) { f.feed(s.data(), s.size()); };
  feed("PSU1:VO");
  EXPECT_FALSE(f.next());
  feed("LT 24\r\n*OPC?\nSIM:");
  auto a = f.next();
  ASSERT_TRUE(a);
  EXPECT_EQ(a->text, "PSU1:VOLT 24");
  auto b = f.next();
  ASSERT_TRUE(b);
  EXPECT_EQ(b->text, "*OPC?");
  EXPECT_FALSE(f.next());
  feed("TIME?\n");
  EXPECT_EQ(f.next()->text, "SIM:TIME?");
}

TEST(LineFramer, OverlongLineIsReportedOnceAndSkipped) {
  LineFramer f(8);
  const std::string junk(20, 'X');
  f.feed(junk.data(), junk.size());
  auto o = f.next();
  ASSERT_TRUE(o);
  EXPECT_TRUE(o->overflow);
  f.feed("XXXX\nOK?\n", 9);
  auto n = f.next();
  ASSERT_TRUE(n);
  EXPECT_FALSE(n->overflow);
  EXPECT_EQ(n->text, "OK?");
}

TEST(Session, RealtimeOpcWaitsUntilMotionEnds) {
  Cell cell;
  Session s(cell);
  for (const char* cmd :
       {"PSU1:VOLT 24", "PSU1:OUTP ON", "DUT:AXIS:ENABLE ON", "DUT:AXIS:HOME", "SIM:MODE REALTIME 1"}) {
    ASSERT_EQ(s.handle(cmd).text, "OK") << cmd;
  }
  auto r = s.handle("*OPC?");
  EXPECT_TRUE(r.waiting);
  EXPECT_FALSE(s.poll_wait());
  // The server advances the clock between polls.
  cell.advance(1.0);
  EXPECT_FALSE(s.poll_wait());
  cell.advance(5.0);
  auto done = s.poll_wait();
  ASSERT_TRUE(done);
  EXPECT_EQ(done->text, "1");
  EXPECT_FALSE(s.poll_wait());
}

TEST(Session, RealtimeOpcTimeoutReturnsZero) {
  Cell cell;
  Session s(cell);
  for (const char* cmd : {"PSU1:VOLT 24", "PSU1:OUTP ON", "DUT:AXIS:ENABLE ON", "DUT:AXIS:HOME",
                          "SIM:MODE REALTIME 1"}) {
    s.handle(cmd);
  }
  EXPECT_TRUE(s.handle("*OPC? 0.5").waiting);
  cell.advance(0.6);
  auto done = s.poll_wait();
  ASSERT_TRUE(done);
  EXPECT_EQ(done->text, "0");
}

TEST(Session, CommDelayIsReported) {
  Cell cell;
  Session s(cell);
  s.handle("FAULT:SET COMM_DELAY 150");
  EXPECT_DOUBLE_EQ(s.handle("SIM:TIME?").delay_ms, 150.0);
  s.handle("FAULT:CLEAR COMM_DELAY");
  EXPECT_DOUBLE_EQ(s.handle("SIM:TIME?").delay_ms, 0.0);
}

TEST(Session, EmptyLineGetsNoReply) {
  Cell cell;
  Session s(cell);
  EXPECT_FALSE(s.handle("").send);
  EXPECT_FALSE(s.handle("   \r").send);
}

TEST(Cell, SameSeedSameCommandsSameResults) {
  auto run = [](const char* seed_cmd) {
    Cell cell;
    Session s(cell);
    std::string out;
    for (const char* cmd :
         {seed_cmd, "PSU1:VOLT 24", "PSU1:OUTP ON", "DUT:AXIS:ENABLE ON", "DUT:AXIS:HOME", "*OPC?",
          "DUT:AXIS:MOVE:ABS 120", "*OPC?", "DUT:AXIS:POS?", "REF1:POS?", "DMM1:MEAS?",
          "LOAD1:FORCE?", "SIM:TIME?"}) {
      out += s.handle(cmd).text + "|";
    }
    return out;
  };
  EXPECT_EQ(run("SIM:SEED 3"), run("SIM:SEED 3"));
  EXPECT_NE(run("SIM:SEED 3"), run("SIM:SEED 4"));
}

TEST(Cell, SeedChangesNoise) {
  auto pos = [](const char* seed_cmd) {
    Cell cell;
    Session s(cell);
    s.handle(seed_cmd);
    for (const char* cmd : {"PSU1:VOLT 24", "PSU1:OUTP ON", "DMM1:CONF:CHAN 1"}) s.handle(cmd);
    return s.handle("DMM1:MEAS?").text + s.handle("DMM1:MEAS?").text;
  };
  EXPECT_EQ(pos("SIM:SEED 5"), pos("SIM:SEED 5"));
  EXPECT_NE(pos("SIM:SEED 5"), pos("SIM:SEED 6"));
}

TEST(Cell, OvertemperatureFaultReachesErrorQueue) {
  Cell cell;
  Session s(cell);
  for (const char* cmd : {"PSU1:VOLT 24", "PSU1:CURR:LIM 5", "PSU1:OUTP ON", "DUT:AXIS:ENABLE ON",
                          "DUT:AXIS:HOME", "*OPC?", "FAULT:SET OVERHEAT"}) {
    ASSERT_NE(s.handle(cmd).text.rfind("ERR", 0), 0u) << cmd;
  }
  // Idle electronics heat (~8.4 W) into a blocked cooling path trips in about 3 min.
  for (int k = 0; k < 60 && s.handle("DUT:AXIS:STATE?").text != "FAULT"; ++k) {
    s.handle("SIM:WAIT 10");
  }
  const double t_trip = std::stod(s.handle("SIM:TIME?").text);
  EXPECT_GT(t_trip, 120.0);
  EXPECT_LT(t_trip, 300.0);
  EXPECT_EQ(s.handle("DUT:AXIS:STATE?").text, "FAULT");
  EXPECT_EQ(s.handle("SYST:ERR?").text, "21,\"overtemperature trip\"");
  EXPECT_EQ(s.handle("DUT:AXIS:MOVE:ABS 50").text, "ERR 21 axis fault, send DUT:AXIS:RESET");
}

TEST(Session, DeviceScopedOpcWaitsOnlyForThatDevice) {
  Cell cell;  // bench mode, LOCKSTEP
  Session s(cell);
  for (const char* cmd : {"PSU1:VOLT 24", "PSU1:OUTP ON", "DUT:AXIS:ENABLE ON", "ROBOT1:PICK 1"}) {
    s.handle(cmd);
  }
  // Tray is empty, so give the robot something long to do instead: a free move.
  ASSERT_EQ(s.handle("ROBOT1:MOVE -200 300").text, "OK");
  const double t0 = cell.time();
  EXPECT_EQ(s.handle("DUT:AXIS:OPC? 5").text, "1");  // axis is idle: no time passes
  EXPECT_DOUBLE_EQ(cell.time(), t0);
  EXPECT_TRUE(cell.robot_busy());
  EXPECT_EQ(s.handle("ROBOT1:OPC? 10").text, "1");
  EXPECT_FALSE(cell.robot_busy());
  EXPECT_GT(cell.time(), t0 + 0.2);
  EXPECT_EQ(s.handle("FIXTURE1:OPC?").text, "1");
}

TEST(Session, BufferStationHoldsTheNextUnit) {
  Cell cell;
  Session s(cell);
  for (const char* cmd : {"SIM:BENCH OFF", "TRAY:LOAD 2 SN-NEXT", "ROBOT1:PICK 2", "*OPC?",
                          "ROBOT1:PLACE BUFFER", "*OPC?"}) {
    ASSERT_NE(s.handle(cmd).text.rfind("ERR", 0), 0u) << cmd;
  }
  EXPECT_EQ(s.handle("ROBOT1:HOLD?").text, "NONE");
  EXPECT_EQ(s.handle("ROBOT1:PLACE BUFFER").text, "ERR 12 gripper empty");
  ASSERT_EQ(s.handle("ROBOT1:PICK BUFFER").text, "OK");
  s.handle("*OPC?");
  EXPECT_EQ(s.handle("ROBOT1:HOLD?").text, "SN-NEXT");
  EXPECT_EQ(s.handle("ROBOT1:PICK BUFFER").text, "ERR 19 gripper already holding a unit");
}

TEST(Axis, ReferenceAlignmentScalesTheReference) {
  teststand::AxisParams p;
  p.ref_scale_err = 100e-6;
  teststand::Axis a(p, 1);
  a.home();
  a.enable(true);
  ASSERT_TRUE(a.move_abs(0.150));
  while (a.busy()) a.step();
  const teststand::AxisParams q;
  teststand::Axis b(q, 1);
  b.home();
  b.enable(true);
  ASSERT_TRUE(b.move_abs(0.150));
  while (b.busy()) b.step();
  EXPECT_NEAR(a.reference() - b.reference(), 0.150 * 100e-6, 1e-6);
}
