# ============================================================================
# Ruolo nel sistema: L'IMPIANTO, cioe' la "verita' fisica" della sala simulata.
# Cosa fa: custodisce lo stato vero (temperature, code, umidita', ventole integre) e i comandi
#          in vigore; a ogni tick lo fa avanzare di un passo chiamando thermoshift_core.physics.step.
#          Applica anche i guasti/le riparazioni delle ventole decisi da sim-uncertainty.
# Con chi parla: NON usa MQTT. Gli Slave leggono da qui le fotografie (sonde) e cambiano i
#                comandi (effettori); runner.py gli passa disturbi e guasti.
# Il Master non vede mai questo oggetto: vede solo cio' che gli Slave pubblicano.
# ============================================================================
"""The simulated physical plant (Managed System).

The ``Plant`` owns the "state of the world" and advances it with the shared
physics of ``thermoshift_core``. It does not talk to MQTT: slaves read
snapshots from it (Probe) and change its actuators (Effector).

Thread safety: MQTT commands arrive on the paho network thread while ticks run
on the main thread, so every access goes through a re-entrant lock. A command
received during step k takes effect from step k+1.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, fields, replace

import numpy as np

from thermoshift_core import ControlVector, Disturbances, PhysicsParams, PlantState, step
from thermoshift_core.models import N_RACKS
from thermoshift_core.physics import Observation

_TOL = 1e-9


# "Fotografia" di un passo: tutto cio' che le sonde degli Slave possono leggere per il passo k.
@dataclass(frozen=True)
class PlantSnapshot:
    """Everything observable about step k (consistent: state, inputs and outputs of the same k)."""

    k: int
    sim_time: float            # k * dt [s]
    state: PlantState          # state at step k
    control: ControlVector     # actuators applied during step k
    disturbances: Disturbances # disturbances during step k
    obs: Observation           # derived quantities of step k (unbatched arrays)
    dropped_total: tuple[float, float, float]  # cumulative dropped jobs per rack
    # fan integrity flag as REPORTED by the probe; differs from state.fan_ok
    # (physical) during a "silent" fault (Spec §6.2, P8)
    # Differenza chiave per il guasto silenzioso: state.fan_ok e' la ventola VERA (usata dalla fisica),
    # fan_ok_reported e' cio' che la sonda DICHIARA (puo' mentire).
    fan_ok_reported: tuple[int, int, int] = (1, 1, 1)


@dataclass(frozen=True)
class ControlUpdate:
    """Outcome of a control change: the control now active and what sanitization altered."""

    control: ControlVector
    adjusted: tuple[str, ...]  # names of requested fields whose value was clipped/normalized


# La sala vera e propria.
class Plant:
    def __init__(
        self,
        params: PhysicsParams,
        initial_state: PlantState,
        initial_control: ControlVector,
        disturbances: Disturbances,
    ) -> None:
        self.params = params
        self._lock = threading.RLock()
        self._state = initial_state.to_arrays()
        self._control = initial_control.sanitized(params.f_cpu_min)
        self._disturbances = disturbances
        self._k = 0
        self._dropped_total = np.zeros(N_RACKS)
        self._fan_reported = np.array(self._state.fan_ok, dtype=float)
        self._last: PlantSnapshot | None = None

    # ------------------------------------------------------------------ #
    # Read access
    # ------------------------------------------------------------------ #
    @property
    def control(self) -> ControlVector:
        with self._lock:
            return self._control

    @property
    def disturbances(self) -> Disturbances:
        with self._lock:
            return self._disturbances

    @property
    def state(self) -> PlantState:
        with self._lock:
            return PlantState.from_arrays(self._state)

    @property
    def last_snapshot(self) -> PlantSnapshot | None:
        with self._lock:
            return self._last

    # ------------------------------------------------------------------ #
    # Write access (effectors, uncertainty injector)
    # ------------------------------------------------------------------ #
    # Chiamato dagli effettori degli Slave quando arriva un comando dal Master.
    def update_control(self, **changes) -> ControlUpdate:
        """Merge ``changes`` into the current control vector and sanitize it.

        Unknown field names raise ``ValueError``. The returned ``adjusted`` lists the
        requested fields whose value had to be clipped or normalized.
        """
        valid = {f.name for f in fields(ControlVector)}
        unknown = set(changes) - valid
        if unknown:
            raise ValueError(f"unknown control fields: {sorted(unknown)}")
        with self._lock:
            requested = replace(self._control, **changes)
            sanitized = requested.sanitized(self.params.f_cpu_min)
            adjusted = tuple(
                name for name in changes
                if not np.allclose(getattr(requested, name), getattr(sanitized, name), atol=_TOL)
            )
            self._control = sanitized
            return ControlUpdate(control=sanitized, adjusted=adjusted)

    # Chiamato quando arrivano da sim-uncertainty i disturbi (meteo, traffico) del passo successivo.
    def set_disturbances(self, disturbances: Disturbances) -> None:
        with self._lock:
            self._disturbances = disturbances

    FAULT_MODES = ("reported", "silent")

    # Chiamato quando sim-uncertainty ordina un guasto ventola (es. stress_test: rack 2 a 600 s).
    def inject_fan_fault(self, rack_id: int, mode: str) -> None:
        """Block the fan of a rack (Spec §6.2, P8).

        Physically the fan stops in both modes (F_ok = 0 in the thermal equation,
        RPM = 0). ``reported``: the probe publishes fan_ok = 0. ``silent``: the
        probe keeps publishing fan_ok = 1, only the coherence diagnostics can tell.
        """
        if mode not in self.FAULT_MODES:
            raise ValueError(f"fault mode must be one of {self.FAULT_MODES}, got {mode!r}")
        self._set_fan(rack_id, physical=0.0, reported=0.0 if mode == "reported" else 1.0)

    def repair_fan(self, rack_id: int) -> None:
        """Restore both the physical fan and the reported flag."""
        self._set_fan(rack_id, physical=1.0, reported=1.0)

    def _set_fan(self, rack_id: int, physical: float, reported: float) -> None:
        if not 1 <= rack_id <= N_RACKS:
            raise ValueError(f"rack_id must be in 1..{N_RACKS}")
        with self._lock:
            fan_ok = np.array(self._state.fan_ok, dtype=float)
            fan_ok[rack_id - 1] = physical
            self._state = replace(self._state, fan_ok=fan_ok)
            self._fan_reported[rack_id - 1] = reported

    # ------------------------------------------------------------------ #
    # Simulation
    # ------------------------------------------------------------------ #
    # UN PASSO DI SIMULAZIONE: prende stato, comandi e disturbi attuali, applica la fisica condivisa,
    # salva la fotografia del passo e prepara lo stato successivo.
    def tick(self) -> PlantSnapshot:
        """Execute step k with the current inputs, store and return its snapshot."""
        with self._lock:
            state_k = self._state
            control_k = self._control
            dist_k = self._disturbances
            result = step(state_k, control_k.to_arrays(), dist_k.to_arrays(), self.params)

            self._dropped_total = self._dropped_total + result.obs.dropped
            snapshot = PlantSnapshot(
                k=self._k,
                sim_time=self._k * self.params.dt,
                state=PlantState.from_arrays(state_k),
                control=control_k,
                disturbances=dist_k,
                obs=result.obs,
                dropped_total=tuple(float(v) for v in self._dropped_total),
                fan_ok_reported=tuple(int(v) for v in self._fan_reported),
            )
            self._state = result.next_state
            self._k += 1
            self._last = snapshot
            return snapshot
