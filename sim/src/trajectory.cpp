#include "teststand/trajectory.hpp"

#include <algorithm>
#include <cmath>

namespace teststand {

TrapezoidProfile::TrapezoidProfile(double start, double target, double vmax, double amax)
    : start_(start), dir_(target >= start ? 1.0 : -1.0), amax_(amax) {
  distance_ = std::abs(target - start);
  // Triangular profile if the axis cannot reach vmax within half the distance.
  vpeak_ = std::min(vmax, std::sqrt(distance_ * amax));
  t_acc_ = vpeak_ / amax;
  const double d_acc = 0.5 * amax * t_acc_ * t_acc_;
  t_flat_ = vpeak_ > 0.0 ? (distance_ - 2.0 * d_acc) / vpeak_ : 0.0;
  t_total_ = 2.0 * t_acc_ + t_flat_;
}

TrapezoidProfile::Sample TrapezoidProfile::at(double t) const {
  double s = 0.0;
  double v = 0.0;
  double a = 0.0;
  if (t <= 0.0) {
    // at rest at start
  } else if (t < t_acc_) {
    a = amax_;
    v = amax_ * t;
    s = 0.5 * amax_ * t * t;
  } else if (t < t_acc_ + t_flat_) {
    v = vpeak_;
    s = 0.5 * amax_ * t_acc_ * t_acc_ + vpeak_ * (t - t_acc_);
  } else if (t < t_total_) {
    const double td = t_total_ - t;
    a = -amax_;
    v = amax_ * td;
    s = distance_ - 0.5 * amax_ * td * td;
  } else {
    s = distance_;
  }
  return {start_ + dir_ * s, dir_ * v, dir_ * a};
}

}  // namespace teststand
