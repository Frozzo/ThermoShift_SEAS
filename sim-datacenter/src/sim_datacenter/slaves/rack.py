# ============================================================================
# Ruolo nel sistema: Slave di un rack di server (ne esistono 3, rack_id 1..3).
# Sonda    -> topic thermoshift/telemetry/rack/<id>: temperature in/out, utilizzo CPU, coda,
#             giri ventola, stato ventola DICHIARATO, job persi, potenze.
# Effettore <- topic thermoshift/commands/rack/<id>: frequenza CPU (f_cpu) e velocita' ventola (v_fan).
# ============================================================================
"""Rack slave: getRackTelemetry(rackId) / setRackControls(rackId, f_cpu, v_fan) (Spec §2.1)."""

from __future__ import annotations

from typing import Any, Mapping

from thermoshift_core import topics

from sim_datacenter.plant import ControlUpdate, Plant, PlantSnapshot
from sim_datacenter.slaves.base import SCALAR, Slave, rnd


class RackSlave(Slave):
    resource = "rack"
    COMMAND_FIELDS = {"f_cpu": SCALAR, "v_fan": SCALAR}

    def __init__(self, plant: Plant, rack_id: int) -> None:
        super().__init__(plant)
        self.rack_id = rack_id
        self._i = rack_id - 1
        self._telemetry_topic = topics.telemetry_rack(rack_id)
        self._command_topic = topics.commands_rack(rack_id)

    @property
    def name(self) -> str:
        return f"rack{self.rack_id}"

    @property
    def telemetry_topic(self) -> str:
        return self._telemetry_topic

    @property
    def command_topic(self) -> str:
        return self._command_topic

    # --- Probe ----------------------------------------------------------
    def get_rack_telemetry(self, snap: PlantSnapshot) -> dict[str, Any]:
        i, obs = self._i, snap.obs
        server_kw = float(obs.power.p_srv[i])
        fan_kw = float(obs.power.p_fan[i])
        return {
            "rack_id": self.rack_id,
            "t_in": rnd(snap.state.t_in[i], 3),
            "t_out": rnd(obs.t_out[i], 3),
            "cpu_util": rnd(obs.util[i]),
            "queue_len": rnd(snap.state.queue[i], 3),
            "fan_rpm": rnd(obs.fan_rpm[i], 1),
            # the probe publishes the REPORTED flag: during a "silent" fault it stays 1
            # while fan_rpm drops to 0 (Spec §6.2, P8)
            "fan_ok": int(snap.fan_ok_reported[i]),
            "f_cpu": rnd(snap.control.f_cpu[i]),
            "v_fan": rnd(snap.control.v_fan[i]),
            "arrivals": rnd(obs.arrivals[i]),
            "served": rnd(obs.served[i]),
            "jobs_dropped_total": rnd(snap.dropped_total[i], 3),
            "server_kw": rnd(server_kw),
            "fan_kw": rnd(fan_kw),
            "power_kw": rnd(server_kw + fan_kw),
        }

    probe = get_rack_telemetry

    # --- Effector -------------------------------------------------------
    def set_rack_controls(self, f_cpu: float | None = None, v_fan: float | None = None) -> ControlUpdate:
        current = self.plant.control
        changes: dict[str, Any] = {}
        if f_cpu is not None:
            vec = list(current.f_cpu)
            vec[self._i] = f_cpu
            changes["f_cpu"] = tuple(vec)
        if v_fan is not None:
            vec = list(current.v_fan)
            vec[self._i] = v_fan
            changes["v_fan"] = tuple(vec)
        return self.plant.update_control(**changes)

    def _apply(self, values: Mapping[str, Any]) -> ControlUpdate:
        return self.set_rack_controls(**values)
