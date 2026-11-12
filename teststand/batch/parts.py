"""Part-to-part variation for Monte Carlo batches.

Each unit draws its parameters from a generator seeded with ``(batch seed, unit index)``, so a
unit's parameters do not depend on how many workers run the batch or in which order.
Keys are simulator axis config keys (see docs/MODEL.md).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Normal:
    mean: float
    sigma: float
    min: float | None = None

    def draw(self, rng: np.random.Generator) -> float:
        v = float(rng.normal(self.mean, self.sigma))
        return max(v, self.min) if self.min is not None else v


# Chosen so a nominal process yields roughly 90-95 %: the tails of backlash and encoder scale
# error cross the position-accuracy limits, friction and thermal stay inside.
PART_VARIATION: dict[str, Normal] = {
    "coulomb_N": Normal(3.0, 0.3, min=0.5),  # guide friction ±20 % at 2 sigma
    "backlash_m": Normal(5e-6, 2e-6, min=0.0),  # drive-train play
    "enc_scale_err": Normal(20e-6, 15e-6),  # encoder scale error
    "r_th_K_per_W": Normal(1.5, 0.1, min=0.8),  # thermal resistance to ambient
    "idle_current_A": Normal(0.35, 0.01, min=0.1),  # DUT electronics supply current
}


def unit_seed(batch_seed: int, index: int) -> int:
    """Simulator seed for one unit (fits the protocol's 32-bit range)."""
    return (batch_seed * 1_000_003 + index * 7919 + 1) % 4_294_967_291


def draw_params(
    batch_seed: int, index: int, variation: dict[str, Normal] = PART_VARIATION
) -> dict[str, float]:
    rng = np.random.default_rng([batch_seed, index])
    return {key: float(f"{dist.draw(rng):.6g}") for key, dist in sorted(variation.items())}
