# ============================================================================
# Ruolo nel sistema: Slave del condizionatore di sala (CRAC) con umidificatore e deumidificatore.
# Sonda    -> thermoshift/telemetry/crac: potenza, temperatura di mandata, umidita' della sala,
#             comandi in vigore e intensita' effettive dopo l'igrostato.
# Effettore <- thermoshift/commands/crac: compressore (p_comp), ventilatori (v_crac),
#             umidificatore (u_hum), deumidificatore (u_dehum).
# ============================================================================
"""CRAC slave: getCracStatus() / setCracActuators(p_comp, v_crac, u_hum, u_dehum) (Spec §2.1)."""

from __future__ import annotations

from typing import Any, Mapping

from thermoshift_core import topics

from sim_datacenter.plant import ControlUpdate, PlantSnapshot
from sim_datacenter.slaves.base import SCALAR, Slave, rnd


class CracSlave(Slave):
    resource = "crac"
    COMMAND_FIELDS = {"p_comp": SCALAR, "v_crac": SCALAR, "u_hum": SCALAR, "u_dehum": SCALAR}

    @property
    def telemetry_topic(self) -> str:
        return topics.TELEMETRY_CRAC

    @property
    def command_topic(self) -> str:
        return topics.COMMANDS_CRAC

    # --- Probe ----------------------------------------------------------
    def get_crac_status(self, snap: PlantSnapshot) -> dict[str, Any]:
        pw, u = snap.obs.power, snap.control
        power_kw = float(pw.p_comp + pw.p_cfan + pw.p_hum + pw.p_dehum)
        return {
            "power_kw": rnd(power_kw),
            "t_supply": rnd(snap.obs.t_supply, 3),
            "rh_in": rnd(snap.state.rh_in, 3),
            "compressor_on": int(u.p_comp > 0),
            "p_comp": rnd(u.p_comp),
            "v_crac": rnd(u.v_crac),
            "u_hum": rnd(u.u_hum),
            "u_dehum": rnd(u.u_dehum),
            "u_hum_eff": rnd(snap.obs.u_hum_eff),
            "u_dehum_eff": rnd(snap.obs.u_dehum_eff),
        }

    probe = get_crac_status

    # --- Effector -------------------------------------------------------
    def set_crac_actuators(
        self,
        p_comp: float | None = None,
        v_crac: float | None = None,
        u_hum: float | None = None,
        u_dehum: float | None = None,
    ) -> ControlUpdate:
        changes = {k: v for k, v in
                   {"p_comp": p_comp, "v_crac": v_crac, "u_hum": u_hum, "u_dehum": u_dehum}.items()
                   if v is not None}
        # Humidifier and dehumidifier are mutually exclusive and the LATEST command wins:
        # turning one on implicitly turns the other off, unless both are set explicitly.
        if u_hum is not None and u_hum > 0 and u_dehum is None:
            changes["u_dehum"] = 0.0
        if u_dehum is not None and u_dehum > 0 and u_hum is None:
            changes["u_hum"] = 0.0
        return self.plant.update_control(**changes)

    def _apply(self, values: Mapping[str, Any]) -> ControlUpdate:
        return self.set_crac_actuators(**values)
