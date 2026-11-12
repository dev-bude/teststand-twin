#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>

#include "teststand/axis.hpp"
#include "teststand/config.hpp"
#include "teststand/version.hpp"

namespace {

void usage() {
  std::cerr << "usage: teststand-sim step [options]\n"
               "  --target-mm <mm>    target position (default 1)\n"
               "  --profile           use the trapezoidal profile instead of a raw step\n"
               "  --duration <s>      simulated time to record (default 0.5)\n"
               "  --config <path>     model parameters (default: compiled-in)\n"
               "  --seed <n>          PRNG seed (default 1)\n"
               "  --csv <path>        output file (default stdout)\n"
               "       teststand-sim --version\n";
}

int run_step(int argc, char** argv) {
  double target_mm = 1.0;
  double duration = 0.5;
  bool profile = false;
  std::uint64_t seed = 1;
  std::string config_path;
  std::string csv_path;
  for (int k = 2; k < argc; ++k) {
    const std::string a = argv[k];
    const bool has_value = k + 1 < argc;
    if (a == "--profile") {
      profile = true;
    } else if (a == "--target-mm" && has_value) {
      target_mm = std::atof(argv[++k]);
    } else if (a == "--duration" && has_value) {
      duration = std::atof(argv[++k]);
    } else if (a == "--seed" && has_value) {
      seed = std::strtoull(argv[++k], nullptr, 10);
    } else if (a == "--config" && has_value) {
      config_path = argv[++k];
    } else if (a == "--csv" && has_value) {
      csv_path = argv[++k];
    } else {
      usage();
      return 2;
    }
  }

  const auto cfg = config_path.empty() ? teststand::SimConfig{} : teststand::load_config(config_path);
  teststand::Axis axis(cfg.axis, seed);
  axis.home();
  axis.enable(true);
  if (profile) {
    if (!axis.move_abs(target_mm * 1e-3)) {
      std::cerr << "target out of stroke\n";
      return 3;
    }
  } else {
    axis.set_setpoint(target_mm * 1e-3);
  }

  std::ofstream file;
  if (!csv_path.empty()) file.open(csv_path);
  std::ostream& out = csv_path.empty() ? std::cout : file;
  out << "t_s,setpoint_m,encoder_m,reference_m,current_A,temp_C\n";
  const auto steps = static_cast<long>(duration / teststand::Axis::kDt + 0.5);
  for (long n = 0; n < steps; ++n) {
    axis.step();
    out << axis.time() << ',' << axis.setpoint() << ',' << axis.encoder() << ','
        << axis.reference() << ',' << axis.state().i << ',' << axis.state().temp << '\n';
  }
  return 0;
}

}  // namespace

int main(int argc, char** argv) {
  const std::string cmd = argc > 1 ? argv[1] : "";
  if (cmd == "--version") {
    std::cout << "teststand-sim " << teststand::version() << '\n';
    return 0;
  }
  if (cmd == "step") {
    try {
      return run_step(argc, argv);
    } catch (const std::exception& e) {
      std::cerr << "error: " << e.what() << '\n';
      return 1;
    }
  }
  usage();
  return 2;
}
