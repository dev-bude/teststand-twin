"""Built-in test steps for the linear-axis end-of-line test. Importing registers them."""

from teststand.steps import (
    home,
    identify,
    position_accuracy,
    power_off,
    power_on,
    speed_force,
    thermal_soak,
)

__all__ = [
    "home",
    "identify",
    "position_accuracy",
    "power_off",
    "power_on",
    "speed_force",
    "thermal_soak",
]
