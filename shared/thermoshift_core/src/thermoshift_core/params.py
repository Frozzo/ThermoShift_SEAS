# ============================================================================
# Ruolo nel sistema: legge config/physics.yaml e lo trasforma nei parametri usati dalle equazioni.
# Cosa fa: carica i numeri della sala (inerzie tau, potenze, capacita' dei rack, ...),
#          li rende di sola lettura e li controlla (valori positivi, banda di umidita' valida,
#          stabilita' numerica del calcolo a passi).
# Chi lo usa: sim-datacenter e master-ap caricano lo STESSO file -> stessa fisica (Single Source of Truth).
# Dove trova il file: variabile d'ambiente THERMOSHIFT_PHYSICS_CONFIG, altrimenti /app/config/physics.yaml
#                     (la cartella config/ del repository e' montata nei container da docker-compose.yml).
# ============================================================================
"""Physical parameters of the plant, loaded from ``config/physics.yaml``.

The parameters are part of the Knowledge (Spec §1.2): the very same object is
used by the simulator and by the Planner's what-if predictor.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import yaml

from thermoshift_core.models import N_RACKS

ENV_CONFIG_PATH = "THERMOSHIFT_PHYSICS_CONFIG"
DEFAULT_CONFIG_PATH = Path("/app/config/physics.yaml")

_RACK_FIELDS = (
    "tau", "alpha", "beta", "kappa", "mu", "q_max",
    "p_idle", "p_peak", "p_fan_max", "rpm_max",
)


def _ro(values) -> np.ndarray:
    arr = np.array(values, dtype=float)
    arr.setflags(write=False)
    return arr


# Contenitore di tutti i coefficienti fisici. I campi "per rack" sono array di 3 valori
# (rack 1, 2, 3) cosi' le equazioni li applicano a tutti i rack insieme.
@dataclass(frozen=True, eq=False)
class PhysicsParams:
    """Structural coefficients of the simulated Data Center (Spec §1.2–1.3).

    Per-rack fields are read-only arrays of shape ``(N_RACKS,)``.
    """

    dt: float
    # --- racks (shape (3,)) ---
    tau: np.ndarray
    alpha: np.ndarray
    beta: np.ndarray
    kappa: np.ndarray
    mu: np.ndarray
    q_max: np.ndarray
    p_idle: np.ndarray
    p_peak: np.ndarray
    p_fan_max: np.ndarray
    rpm_max: np.ndarray
    # --- CRAC ---
    t_supply: float
    gamma_crac: float
    eta_hum: float
    eta_dehum: float
    p_comp_max: float
    p_cfan_max: float
    p_hum_max: float
    p_dehum_max: float
    # --- free cooling ---
    gamma_fc: float
    eta_fc: float
    p_fc_max: float
    # --- room ---
    tau_rh: float
    rh_band_low: float
    rh_band_high: float
    t_out_max: float
    fan_eps: float
    # --- limits ---
    f_cpu_min: float

    def __post_init__(self) -> None:
        self._validate()

    # ------------------------------------------------------------------ #
    # Potenza massima di targa della sala: servira' al Planner (Iterazione 2) per normalizzare
    # il risparmio energetico nella funzione di utilita'.
    @property
    def p_max(self) -> float:
        """Nameplate maximum power P_max [kW] (Spec §1.3), used to normalize E_save."""
        return float(
            np.sum(self.p_peak + self.p_fan_max)
            + self.p_comp_max
            + self.p_cfan_max
            + max(self.p_hum_max, self.p_dehum_max)
            + self.p_fc_max
        )

    # ------------------------------------------------------------------ #
    # Traduce la struttura del file YAML (sezioni simulation/racks/crac/free_cooling/room/limits)
    # nei campi piatti di PhysicsParams.
    @classmethod
    def from_dict(cls, cfg: Mapping[str, Any]) -> PhysicsParams:
        try:
            racks = sorted(cfg["racks"], key=lambda r: int(r["id"]))
            ids = [int(r["id"]) for r in racks]
            if ids != list(range(1, N_RACKS + 1)):
                raise ValueError(f"racks must have ids 1..{N_RACKS}, got {ids}")
            rack_values = {f: _ro([r[f] for r in racks]) for f in _RACK_FIELDS}
            crac, fc, room = cfg["crac"], cfg["free_cooling"], cfg["room"]
            band = room["rh_deadband"]
            if len(band) != 2:
                raise ValueError("room.rh_deadband must be [low, high]")
            return cls(
                dt=float(cfg["simulation"]["dt"]),
                **rack_values,
                t_supply=float(crac["t_supply"]),
                gamma_crac=float(crac["gamma"]),
                eta_hum=float(crac["eta_hum"]),
                eta_dehum=float(crac["eta_dehum"]),
                p_comp_max=float(crac["p_comp_max"]),
                p_cfan_max=float(crac["p_fan_max"]),
                p_hum_max=float(crac["p_hum_max"]),
                p_dehum_max=float(crac["p_dehum_max"]),
                gamma_fc=float(fc["gamma"]),
                eta_fc=float(fc["eta"]),
                p_fc_max=float(fc["p_max"]),
                tau_rh=float(room["tau_rh"]),
                rh_band_low=float(band[0]),
                rh_band_high=float(band[1]),
                t_out_max=float(room["t_out_max"]),
                fan_eps=float(room["fan_eps"]),
                f_cpu_min=float(cfg["limits"]["f_cpu_min"]),
            )
        except KeyError as exc:
            raise ValueError(f"missing physics parameter: {exc}") from exc

    # ------------------------------------------------------------------ #
    # Controlli all'avvio: se physics.yaml contiene valori impossibili il servizio si ferma subito
    # invece di simulare una fisica sbagliata.
    def _validate(self) -> None:
        for name in _RACK_FIELDS:
            arr = getattr(self, name)
            if arr.shape != (N_RACKS,):
                raise ValueError(f"{name} must have shape ({N_RACKS},), got {arr.shape}")

        strictly_positive = {
            "dt": self.dt, "tau_rh": self.tau_rh, "fan_eps": self.fan_eps,
            "f_cpu_min": self.f_cpu_min,
            **{f"{f}[{i + 1}]": v for f in ("tau", "mu", "q_max", "rpm_max")
               for i, v in enumerate(getattr(self, f))},
        }
        for name, value in strictly_positive.items():
            if not value > 0:
                raise ValueError(f"{name} must be > 0, got {value}")

        non_negative = {
            "gamma_crac": self.gamma_crac, "gamma_fc": self.gamma_fc,
            "eta_fc": self.eta_fc, "eta_hum": self.eta_hum, "eta_dehum": self.eta_dehum,
            "p_comp_max": self.p_comp_max, "p_cfan_max": self.p_cfan_max,
            "p_hum_max": self.p_hum_max, "p_dehum_max": self.p_dehum_max,
            "p_fc_max": self.p_fc_max,
            **{f"{f}[{i + 1}]": v for f in ("alpha", "beta", "kappa", "p_idle", "p_fan_max")
               for i, v in enumerate(getattr(self, f))},
        }
        for name, value in non_negative.items():
            if value < 0:
                raise ValueError(f"{name} must be >= 0, got {value}")

        if np.any(self.p_peak < self.p_idle):
            raise ValueError("p_peak must be >= p_idle for every rack")
        if not 0 <= self.rh_band_low < self.rh_band_high <= 100:
            raise ValueError("rh_deadband must satisfy 0 <= low < high <= 100")
        if not self.f_cpu_min <= 1:
            raise ValueError("f_cpu_min must be in (0, 1]")

        # Numerical stability of the explicit (forward Euler) integration:
        # with every actuator at 100 % the relaxation factor per step must stay < 1,
        # otherwise the discrete dynamics overshoot and oscillate.
        thermal_gain = self.dt / self.tau * (self.beta + self.gamma_crac + self.gamma_fc)
        if np.any(thermal_gain >= 1):
            raise ValueError(
                "unstable thermal integration: dt/tau*(beta+gamma_crac+gamma_fc) "
                f"must be < 1, got {np.round(thermal_gain, 3).tolist()}"
            )
        if self.dt / self.tau_rh * self.eta_fc >= 1:
            raise ValueError("unstable humidity integration: dt/tau_rh*eta_fc must be < 1")


# Funzione chiamata all'avvio da sim-datacenter e master-ap.
def load_params(path: str | os.PathLike[str] | None = None) -> PhysicsParams:
    """Load physics parameters from YAML.

    Resolution order: explicit ``path`` → env ``THERMOSHIFT_PHYSICS_CONFIG`` →
    ``/app/config/physics.yaml`` (path mounted in the containers).
    """
    resolved = Path(path or os.environ.get(ENV_CONFIG_PATH) or DEFAULT_CONFIG_PATH)
    with resolved.open(encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    if not isinstance(cfg, Mapping):
        raise ValueError(f"{resolved}: expected a YAML mapping")
    return PhysicsParams.from_dict(cfg)
