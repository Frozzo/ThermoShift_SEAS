# ============================================================================
# Ruolo nel sistema: genera l'andamento nel tempo di un disturbo (temperatura esterna, umidita'
# esterna o traffico).
# Un segnale e' la somma di:
#   - valore medio;
#   - ciclo giornaliero (es. piu' caldo alle 15);
#   - gradini, anche con rampa (es. ondata di calore, picco di traffico);
#   - deriva lenta casuale (variazioni di minuti/ore);
#   - rumore bianco a ogni passo.
# Riproducibilita': la parte casuale dipende solo da (seed, segnale, passo k). Stesso seed ->
# stesso meteo e stesso traffico, anche se il container riparte. Cosi' strategie diverse si
# confrontano a parita' di condizioni.
# ============================================================================
"""Time profiles of the exogenous disturbances (Spec §6.2).

A signal is the sum of independent, configurable components:

    x(t, k) = mean
            + amplitude * cos(2π (hour(t) - peak_hour) / period)   daily cycle
            + Σ step changes (optionally ramped)                   e.g. traffic peak, heat wave
            + drift(t)                                              slow smooth random variation
            + white(k)                                              per-step measurement-like noise

and is finally clipped to [min_value, max_value].

Reproducibility: the random parts are deterministic functions of the seed —
``drift`` from sinusoids whose periods/phases are drawn once from
``rng(seed, stream)``, ``white`` from ``rng(seed, stream, k)``. The same
(seed, k) always yields the same value, even if the injector restarts.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

SECONDS_PER_HOUR = 3600.0
_DRIFT_COMPONENTS = 4
_DRIFT_PERIOD_RANGE_S = (1200.0, 7200.0)  # 20 min .. 2 h


# Un cambiamento a gradino (es. +16 gradi a 900 s raggiunti in 600 s di rampa).
@dataclass(frozen=True)
class StepChange:
    """A change of ``delta`` starting at ``at_s``, reached linearly over ``ramp_s`` seconds."""

    at_s: float
    delta: float
    ramp_s: float = 0.0

    def value(self, t: float) -> float:
        if t < self.at_s:
            return 0.0
        if self.ramp_s <= 0:
            return self.delta
        return self.delta * min(1.0, (t - self.at_s) / self.ramp_s)


# La "ricetta" di un segnale, letta dallo scenario YAML.
@dataclass(frozen=True)
class SignalProfile:
    mean: float
    amplitude: float = 0.0          # daily cycle amplitude
    peak_hour: float = 15.0         # hour of day of the maximum of the daily cycle
    period_s: float = 86400.0
    noise_std: float = 0.0          # white noise, independent at every step
    drift_std: float = 0.0          # standard deviation of the slow random drift
    steps: tuple[StepChange, ...] = field(default_factory=tuple)
    min_value: float = -math.inf
    max_value: float = math.inf

    def __post_init__(self) -> None:
        if self.period_s <= 0:
            raise ValueError("period_s must be > 0")
        if self.noise_std < 0 or self.drift_std < 0 or self.amplitude < 0:
            raise ValueError("amplitude, noise_std and drift_std must be >= 0")
        if self.min_value > self.max_value:
            raise ValueError("min_value must be <= max_value")

    def deterministic(self, t: float, start_hour: float) -> float:
        """Noise-free part of the signal at simulated time ``t`` [s]."""
        hour = start_hour + t / SECONDS_PER_HOUR
        cycle = self.amplitude * math.cos(
            2 * math.pi * (hour - self.peak_hour) * SECONDS_PER_HOUR / self.period_s
        )
        return self.mean + cycle + sum(s.value(t) for s in self.steps)


# Calcola il valore del segnale a un dato istante, con la parte casuale riproducibile.
class SignalGenerator:
    """Evaluates a :class:`SignalProfile` with seeded, reproducible randomness."""

    def __init__(self, profile: SignalProfile, seed: int, stream: int, start_hour: float) -> None:
        self.profile = profile
        self.seed = seed
        self.stream = stream
        self.start_hour = start_hour
        rng = np.random.default_rng([seed, stream])
        lo, hi = _DRIFT_PERIOD_RANGE_S
        self._drift_periods = rng.uniform(lo, hi, _DRIFT_COMPONENTS)
        self._drift_phases = rng.uniform(0.0, 2 * math.pi, _DRIFT_COMPONENTS)
        # each sinusoid of amplitude a has variance a²/2 → K components give std = drift_std
        self._drift_amp = profile.drift_std * math.sqrt(2.0 / _DRIFT_COMPONENTS)

    def drift(self, t: float) -> float:
        if self._drift_amp == 0:
            return 0.0
        return float(self._drift_amp * np.sum(np.sin(2 * math.pi * t / self._drift_periods + self._drift_phases)))

    def white(self, k: int) -> float:
        if self.profile.noise_std == 0:
            return 0.0
        return float(np.random.default_rng([self.seed, self.stream, k]).normal(0.0, self.profile.noise_std))

    def value(self, t: float, k: int) -> float:
        p = self.profile
        x = p.deterministic(t, self.start_hour) + self.drift(t) + self.white(k)
        return min(p.max_value, max(p.min_value, x))
