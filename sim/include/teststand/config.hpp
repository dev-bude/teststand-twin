#pragma once

#include <string>

#include "teststand/axis.hpp"

namespace teststand {

struct SimConfig {
  AxisParams axis;
};

// Values in the file override the compiled-in defaults. Unknown keys throw
// std::runtime_error so a typo never silently falls back to a default.
SimConfig load_config(const std::string& path);
SimConfig parse_config(const std::string& json_text);

// Set one axis parameter by its config key (e.g. "coulomb_N"). False for an unknown key.
bool set_axis_param(AxisParams& p, const std::string& key, double value);

}  // namespace teststand
