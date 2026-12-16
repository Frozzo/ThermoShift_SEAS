# ============================================================================
# Ruolo nel sistema: misura QUANTO VELOCEMENTE si scalda un rack.
# Cosa fa: retta di regressione (SciPy) della temperatura negli ultimi trend_window_s secondi simulati.
#          Restituisce pendenza (gradi/s), bonta' dell'adattamento (r2) e numero di campioni.
#          Con troppi pochi campioni restituisce None = "non lo so" (diverso da "stabile").
# ============================================================================
"""Heating rate dT_in/dt by linear regression on a moving window (Spec §4.2).

The window is selected on the SIMULATED time of the samples, so it works with
non-uniform spacing (adaptive sampling, step 3.1) and at any SIM_SPEEDUP.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import stats


@dataclass(frozen=True)
class Trend:
    slope: float   # [unit/s] of simulated time
    r2: float      # coefficient of determination of the fit (0 = no linear trend)
    n: int         # samples used

    @property
    def per_minute(self) -> float:
        return self.slope * 60.0


def linear_trend(t: np.ndarray, y: np.ndarray, window_s: float, min_samples: int) -> Trend | None:
    """Least-squares slope of ``y(t)`` over the last ``window_s`` seconds.

    Returns ``None`` when there are too few samples (or no time span) to
    estimate a trend: the caller must treat it as "unknown", not as "flat".
    """
    t = np.asarray(t, dtype=float)
    y = np.asarray(y, dtype=float)
    ok = np.isfinite(t) & np.isfinite(y)
    t, y = t[ok], y[ok]
    if t.size == 0:
        return None
    mask = t >= t.max() - window_s
    t, y = t[mask], y[mask]
    if t.size < min_samples or np.ptp(t) == 0:
        return None
    if np.ptp(y) == 0:  # perfectly flat: slope 0, no linear relation to explain
        return Trend(slope=0.0, r2=0.0, n=int(t.size))
    res = stats.linregress(t, y)
    r2 = float(res.rvalue) ** 2
    return Trend(slope=float(res.slope), r2=r2 if math.isfinite(r2) else 0.0, n=int(t.size))
