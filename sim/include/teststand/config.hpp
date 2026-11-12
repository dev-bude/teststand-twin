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

}  // namespace teststand
