#pragma once

#include <cstdint>
#include <deque>
#include <functional>
#include <optional>
#include <string>

#include "teststand/trajectory.hpp"

namespace teststand {

struct Point {
  double x;
  double y;
};

struct Joints {
  double q1;
  double q2;
};

// Planar 2-link arm with a timed z-lift and a gripper. Motion is a queue of elementary
// actions; PICK/PLACE are built from them by the Cell, which also moves the units.
class Robot {
 public:
  static constexpr double kL1 = 0.30;  // m
  static constexpr double kL2 = 0.25;  // m
  static constexpr double kQ2Limit = 2.8;   // rad, elbow joint limit
  static constexpr double kJointVmax = 1.5;  // rad/s
  static constexpr double kJointAmax = 5.0;  // rad/s^2
  static constexpr double kZTime = 0.3;      // s
  static constexpr double kGripTime = 0.2;   // s

  enum class State : std::uint8_t { Idle, Moving, Error };
  enum class Z : std::uint8_t { Up, Down };

  struct Action {
    enum class Kind : std::uint8_t { Move, ZDown, ZUp, Close, Open } kind;
    Point target{0.0, 0.0};
    std::function<void()> on_done{};
  };

  // Elbow-up analytic inverse kinematics; nullopt if out of reach or beyond the joint limits.
  static std::optional<Joints> ik(Point p);
  static Point fk(Joints q);

  Robot();

  void step(double dt);
  // Queue a program. Returns false if busy or in ERROR.
  bool run(std::deque<Action> program);
  void abort();
  void reset();
  // The next Move stops half way with a collision (ROBOT_COLLISION fault).
  void arm_collision() { collision_armed_ = true; }
  void disarm_collision() { collision_armed_ = false; }

  State state() const { return state_; }
  bool busy() const { return state_ == State::Moving; }
  Joints joints() const { return q_; }
  Point position() const { return fk(q_); }
  Z z() const { return z_; }
  bool gripper_closed() const { return closed_; }
  // Continuous positions for visualisation: Z lift 1 = up, 0 = down; gripper 1 = closed.
  double z_level() const;
  double grip_level() const;

  std::function<void(int, const std::string&)> on_error;

 private:
  void start_next();

  State state_ = State::Idle;
  Joints q_;
  Z z_ = Z::Up;
  bool closed_ = false;
  bool collision_armed_ = false;

  std::deque<Action> queue_;
  std::optional<Action> current_;
  double elapsed_ = 0.0;
  double duration_ = 0.0;
  TrapezoidProfile p1_, p2_;
  double collide_at_ = -1.0;
};

}  // namespace teststand
