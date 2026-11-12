#include "teststand/robot.hpp"

#include <algorithm>
#include <cmath>

namespace teststand {

std::optional<Joints> Robot::ik(Point p) {
  const double r2 = p.x * p.x + p.y * p.y;
  const double c2 = (r2 - kL1 * kL1 - kL2 * kL2) / (2.0 * kL1 * kL2);
  if (c2 < -1.0 || c2 > 1.0) return std::nullopt;
  // Elbow up: negative elbow angle (the elbow points to the left of the reach direction).
  const double q2 = -std::acos(c2);
  const double q1 = std::atan2(p.y, p.x) - std::atan2(kL2 * std::sin(q2), kL1 + kL2 * std::cos(q2));
  if (std::abs(q2) > kQ2Limit) return std::nullopt;
  return Joints{std::remainder(q1, 2.0 * 3.14159265358979323846), q2};
}

Point Robot::fk(Joints q) {
  return {kL1 * std::cos(q.q1) + kL2 * std::cos(q.q1 + q.q2),
          kL1 * std::sin(q.q1) + kL2 * std::sin(q.q1 + q.q2)};
}

Robot::Robot() : q_(*ik({0.30, 0.20})) {}

bool Robot::run(std::deque<Action> program) {
  if (state_ != State::Idle) return false;
  queue_ = std::move(program);
  state_ = State::Moving;
  start_next();
  return true;
}

void Robot::abort() {
  queue_.clear();
  current_.reset();
  if (state_ == State::Moving) state_ = State::Idle;
}

void Robot::reset() {
  abort();
  state_ = State::Idle;
}

void Robot::start_next() {
  current_.reset();
  if (queue_.empty()) {
    state_ = State::Idle;
    return;
  }
  current_ = std::move(queue_.front());
  queue_.pop_front();
  elapsed_ = 0.0;
  collide_at_ = -1.0;
  switch (current_->kind) {
    case Action::Kind::Move: {
      const auto target = ik(current_->target);
      if (!target) {
        // Targets are validated before queueing; this is a programming error guard.
        state_ = State::Error;
        queue_.clear();
        current_.reset();
        if (on_error) on_error(3, "target unreachable");
        return;
      }
      p1_ = TrapezoidProfile(q_.q1, target->q1, kJointVmax, kJointAmax);
      p2_ = TrapezoidProfile(q_.q2, target->q2, kJointVmax, kJointAmax);
      duration_ = std::max(p1_.duration(), p2_.duration());
      if (collision_armed_) {
        collision_armed_ = false;
        collide_at_ = 0.5 * duration_;
      }
      break;
    }
    case Action::Kind::ZDown:
    case Action::Kind::ZUp:
      duration_ = kZTime;
      break;
    case Action::Kind::Close:
    case Action::Kind::Open:
      duration_ = kGripTime;
      break;
  }
}

double Robot::z_level() const {
  const double up = z_ == Z::Up ? 1.0 : 0.0;
  if (state_ != State::Moving || !current_) return up;
  const double p = std::clamp(elapsed_ / duration_, 0.0, 1.0);
  if (current_->kind == Action::Kind::ZDown) return 1.0 - p;
  if (current_->kind == Action::Kind::ZUp) return p;
  return up;
}

double Robot::grip_level() const {
  const double closed = closed_ ? 1.0 : 0.0;
  if (state_ != State::Moving || !current_) return closed;
  const double p = std::clamp(elapsed_ / duration_, 0.0, 1.0);
  if (current_->kind == Action::Kind::Close) return p;
  if (current_->kind == Action::Kind::Open) return 1.0 - p;
  return closed;
}

void Robot::step(double dt) {
  if (state_ != State::Moving || !current_) return;
  elapsed_ += dt;
  if (current_->kind == Action::Kind::Move) {
    q_ = {p1_.at(elapsed_).pos, p2_.at(elapsed_).pos};
    if (collide_at_ >= 0.0 && elapsed_ >= collide_at_) {
      state_ = State::Error;
      queue_.clear();
      current_.reset();
      if (on_error) on_error(17, "robot collision");
      return;
    }
  }
  if (elapsed_ + 1e-12 < duration_) return;
  switch (current_->kind) {
    case Action::Kind::ZDown:
      z_ = Z::Down;
      break;
    case Action::Kind::ZUp:
      z_ = Z::Up;
      break;
    case Action::Kind::Close:
      closed_ = true;
      break;
    case Action::Kind::Open:
      closed_ = false;
      break;
    case Action::Kind::Move:
      break;
  }
  if (current_->on_done) current_->on_done();
  start_next();
}

}  // namespace teststand
