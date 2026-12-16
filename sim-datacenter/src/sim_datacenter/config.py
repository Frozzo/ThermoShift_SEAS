# ============================================================================
# Ruolo nel sistema: impostazioni del singolo run di sim-datacenter, lette dalle variabili d'ambiente
# (impostate in docker-compose.yml / .env).
# Cosa contiene: RUN_ID (nome dell'esperimento), SIM_SPEEDUP (velocita'), disturbi iniziali
#                (usati solo finche' sim-uncertainty non manda i suoi), stato iniziale della sala
#                (24 gradi, umidita' 47 %, code vuote), ogni quanti passi scrivere un riassunto nel log.
# NB: i parametri FISICI (dt, tau, ...) non sono qui ma in config/physics.yaml.
# ============================================================================
"""Runtime configuration of sim-datacenter, read from environment variables.

The physical parameters (including the simulated step dt) live in
``config/physics.yaml``; this module only holds run-level settings (Spec §6.2).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

from thermoshift_core import Disturbances, PlantState


def _float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc


@dataclass(frozen=True)
class SimConfig:
    run_id: str
    speedup: float                 # SIM_SPEEDUP: simulated seconds per real second
    disturbances: Disturbances     # constant disturbances until sim-uncertainty (step 1.4)
    initial_state: PlantState
    summary_every: int             # log a one-line plant summary every N ticks

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> SimConfig:
        env = os.environ if env is None else env
        speedup = _float(env, "SIM_SPEEDUP", 1.0)
        if not speedup > 0:
            raise ValueError(f"SIM_SPEEDUP must be > 0, got {speedup}")
        rh_ext = _float(env, "SIM_RH_EXT", 50.0)
        rh_init = _float(env, "SIM_RH_IN_INIT", 47.0)
        for name, value in (("SIM_RH_EXT", rh_ext), ("SIM_RH_IN_INIT", rh_init)):
            if not 0 <= value <= 100:
                raise ValueError(f"{name} must be in [0, 100], got {value}")
        t_init = _float(env, "SIM_T_IN_INIT", 24.0)
        summary_every = int(_float(env, "SIM_LOG_SUMMARY_EVERY", 12))
        return cls(
            run_id=env.get("RUN_ID", "dev") or "dev",
            speedup=speedup,
            disturbances=Disturbances(
                lambda_in=_float(env, "SIM_LAMBDA_IN", 70.0),
                t_ext=_float(env, "SIM_T_EXT", 20.0),
                rh_ext=rh_ext,
            ),
            initial_state=PlantState(
                t_in=(t_init, t_init, t_init), queue=(0.0, 0.0, 0.0),
                fan_ok=(1, 1, 1), rh_in=rh_init,
            ),
            summary_every=max(1, summary_every),
        )
