# ============================================================================
# Ruolo nel sistema: interpreta i messaggi che arrivano da sim-uncertainty.
# Cosa fa: controlla e traduce
#   - thermoshift/sim/disturbances -> nuovi disturbi (traffico, temperatura e umidita' esterne);
#   - thermoshift/sim/faults       -> guasto ("fail", modo "reported" o "silent") o riparazione ("repair")
#                                     della ventola di un rack.
# Messaggi malformati vengono scartati e la sala resta invariata.
# Questi NON sono punti di contatto del MAPE-K: il Master non li vede.
# ============================================================================
"""Simulation-internal inputs coming from sim-uncertainty (Spec §6.2).

* ``thermoshift/sim/disturbances``: new exogenous disturbances d(k) for the next step;
* ``thermoshift/sim/faults``: fan fault injection / repair (P8).

These are NOT MAPE-K touchpoints: they model what happens in the world, which
the Master can only observe through the probes.
"""

from __future__ import annotations

import math
from typing import Any, Mapping

from thermoshift_core import Disturbances
from thermoshift_core.models import N_RACKS

from sim_datacenter.plant import Plant

FAULT_ACTIONS = ("fail", "repair")


class SimInputError(ValueError):
    """Malformed simulation input: rejected, the plant is left unchanged."""


def _number(payload: Mapping[str, Any], key: str) -> float:
    raw = payload.get(key)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
        raise SimInputError(f"'{key}' must be a finite number, got {raw!r}")
    return float(raw)


def parse_disturbances(payload: Mapping[str, Any]) -> Disturbances:
    lam, t_ext, rh_ext = (_number(payload, k) for k in ("lambda_in", "t_ext", "rh_ext"))
    if lam < 0:
        raise SimInputError(f"lambda_in must be >= 0, got {lam}")
    if not 0 <= rh_ext <= 100:
        raise SimInputError(f"rh_ext must be in [0, 100], got {rh_ext}")
    return Disturbances(lambda_in=lam, t_ext=t_ext, rh_ext=rh_ext)


def apply_fault(plant: Plant, payload: Mapping[str, Any]) -> str:
    """Apply a fault event; return a short description for the log."""
    action = payload.get("action")
    if action not in FAULT_ACTIONS:
        raise SimInputError(f"'action' must be one of {FAULT_ACTIONS}, got {action!r}")
    rack_id = payload.get("rack_id")
    if isinstance(rack_id, bool) or not isinstance(rack_id, int) or not 1 <= rack_id <= N_RACKS:
        raise SimInputError(f"'rack_id' must be an integer in 1..{N_RACKS}, got {rack_id!r}")
    if action == "fail":
        mode = payload.get("mode")
        if mode not in Plant.FAULT_MODES:
            raise SimInputError(f"'mode' must be one of {Plant.FAULT_MODES}, got {mode!r}")
        plant.inject_fan_fault(rack_id, mode)
        return f"fan fault on rack {rack_id} (mode={mode})"
    plant.repair_fan(rack_id)
    return f"fan repaired on rack {rack_id}"
