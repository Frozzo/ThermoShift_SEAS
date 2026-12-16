# ============================================================================
# Ruolo nel sistema: punto di ingresso della libreria condivisa "thermoshift_core".
# Cosa fa: espone i nomi principali (modelli dei dati, parametri fisici, funzione step)
#          cosi' gli altri servizi possono scrivere "from thermoshift_core import step".
# Chi la usa: sim-datacenter (per far avanzare la sala) e master-ap (per prevedere).
# Non comunica con nessuno: e' una libreria, non un processo.
# ============================================================================
"""ThermoShift DC shared core library.

Single Source of Truth for the physical model of the simulated Data Center
(Spec §1.2–1.3): it is installed both in ``sim-datacenter`` (real plant
evolution) and in ``master-ap`` (what-if predictions of the Planner).
"""

from thermoshift_core.models import (
    N_RACKS,
    ControlArrays,
    ControlVector,
    DisturbanceArrays,
    Disturbances,
    PlantArrays,
    PlantState,
)
from thermoshift_core.params import PhysicsParams, load_params
from thermoshift_core.physics import Observation, StepResult, step

__all__ = [
    "N_RACKS",
    "ControlArrays",
    "ControlVector",
    "DisturbanceArrays",
    "Disturbances",
    "Observation",
    "PhysicsParams",
    "PlantArrays",
    "PlantState",
    "StepResult",
    "load_params",
    "step",
]

__version__ = "0.1.0"
