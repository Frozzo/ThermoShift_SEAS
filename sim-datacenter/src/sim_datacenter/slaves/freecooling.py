# ============================================================================
# Ruolo nel sistema: Slave della serranda di free cooling (aria esterna).
# Sonda    -> thermoshift/telemetry/freecooling: temperatura e umidita' ESTERNE, apertura, potenza.
#             E' da qui che il Master "vede" il meteo.
# Effettore <- thermoshift/commands/freecooling: apertura della serranda (a_fc).
# ============================================================================
"""Free-cooling slave: getOutdoorEnvironment() / setFreeCoolingDamper(a_fc) (Spec §2.1)."""

from __future__ import annotations

from typing import Any, Mapping

from thermoshift_core import topics

from sim_datacenter.plant import ControlUpdate, PlantSnapshot
from sim_datacenter.slaves.base import SCALAR, Slave, rnd


class FreeCoolingSlave(Slave):
    resource = "freecooling"
    COMMAND_FIELDS = {"a_fc": SCALAR}

    @property
    def telemetry_topic(self) -> str:
        return topics.TELEMETRY_FREECOOLING

    @property
    def command_topic(self) -> str:
        return topics.COMMANDS_FREECOOLING

    # --- Probe ----------------------------------------------------------
    def get_outdoor_environment(self, snap: PlantSnapshot) -> dict[str, Any]:
        return {
            "t_ext": rnd(snap.disturbances.t_ext, 3),
            "rh_ext": rnd(snap.disturbances.rh_ext, 3),
            "a_fc": rnd(snap.control.a_fc),
            "power_kw": rnd(snap.obs.power.p_fc),
        }

    probe = get_outdoor_environment

    # --- Effector -------------------------------------------------------
    def set_free_cooling_damper(self, a_fc: float) -> ControlUpdate:
        return self.plant.update_control(a_fc=a_fc)

    def _apply(self, values: Mapping[str, Any]) -> ControlUpdate:
        return self.set_free_cooling_damper(**values)
