#pragma once

namespace teststand {

// Trapezoidal (or triangular, for short moves) velocity profile from rest to rest.
class TrapezoidProfile {
 public:
  struct Sample {
    double pos;
    double vel;
    double acc;
  };

  TrapezoidProfile() = default;
  TrapezoidProfile(double start, double target, double vmax, double amax);

  Sample at(double t) const;
  double duration() const { return t_total_; }

 private:
  double start_ = 0.0;
  double dir_ = 1.0;
  double amax_ = 1.0;
  double vpeak_ = 0.0;
  double t_acc_ = 0.0;
  double t_flat_ = 0.0;
  double t_total_ = 0.0;
  double distance_ = 0.0;
};

}  // namespace teststand
