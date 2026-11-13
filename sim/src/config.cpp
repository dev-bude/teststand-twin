#include "teststand/config.hpp"

#include <fstream>
#include <map>
#include <nlohmann/json.hpp>
#include <sstream>
#include <stdexcept>

namespace teststand {

namespace {

std::map<std::string, double*> axis_fields(AxisParams& p) {
  return {
      {"stroke_m", &p.stroke},
      {"start_pos_m", &p.start_pos},
      {"home_vel_m_per_s", &p.home_vel},
      {"mass_kg", &p.mass},
      {"viscous_Ns_per_m", &p.viscous},
      {"coulomb_N", &p.coulomb},
      {"stribeck_vel_m_per_s", &p.stribeck_vel},
      {"stick_vel_m_per_s", &p.stick_vel},
      {"force_const_N_per_A", &p.force_const},
      {"load_force_N", &p.load_force},
      {"i_max_A", &p.i_max},
      {"tau_i_s", &p.tau_i},
      {"enc_res_m", &p.enc_res},
      {"enc_sigma_m", &p.enc_sigma},
      {"enc_scale_err", &p.enc_scale_err},
      {"ref_scale_err", &p.ref_scale_err},
      {"backlash_m", &p.backlash},
      {"winding_r_ohm", &p.winding_r},
      {"r_th_K_per_W", &p.r_th},
      {"c_th_J_per_K", &p.c_th},
      {"t_amb_C", &p.t_amb},
      {"t_trip_C", &p.t_trip},
      {"overcurrent_time_s", &p.overcurrent_time},
      {"kp_A_per_m", &p.kp},
      {"ki_A_per_m_s", &p.ki},
      {"kd_A_s_per_m", &p.kd},
      {"d_filter_tau_s", &p.d_filter_tau},
      {"i_zone_m", &p.i_zone},
      {"i_deadband_m", &p.i_deadband},
      {"in_pos_window_m", &p.in_pos_window},
      {"in_pos_time_s", &p.in_pos_time},
      {"settle_timeout_s", &p.settle_timeout},
      {"vmax_m_per_s", &p.vmax},
      {"amax_m_per_s2", &p.amax},
      {"idle_current_A", &p.idle_current},
      {"drive_efficiency", &p.drive_efficiency},
  };
}

bool is_comment(const std::string& key) { return key.rfind('_', 0) == 0; }

}  // namespace

SimConfig parse_config(const std::string& json_text) {
  SimConfig cfg;
  const auto j = nlohmann::json::parse(json_text);
  for (const auto& [section, body] : j.items()) {
    if (is_comment(section)) continue;
    if (section != "axis") throw std::runtime_error("unknown config section: " + section);
    auto fields = axis_fields(cfg.axis);
    for (const auto& [key, value] : body.items()) {
      if (is_comment(key)) continue;
      if (key == "feed_forward") {
        cfg.axis.feed_forward = value.get<bool>();
        continue;
      }
      const auto it = fields.find(key);
      if (it == fields.end()) throw std::runtime_error("unknown axis parameter: " + key);
      *it->second = value.get<double>();
    }
  }
  return cfg;
}

bool set_axis_param(AxisParams& p, const std::string& key, double value) {
  auto fields = axis_fields(p);
  const auto it = fields.find(key);
  if (it == fields.end()) return false;
  *it->second = value;
  return true;
}

SimConfig load_config(const std::string& path) {
  std::ifstream in(path);
  if (!in) throw std::runtime_error("cannot open config: " + path);
  std::stringstream ss;
  ss << in.rdbuf();
  return parse_config(ss.str());
}

}  // namespace teststand
