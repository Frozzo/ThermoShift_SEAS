# ============================================================================
# Ruolo nel sistema: Slave del bilanciatore di carico.
# Sonda    -> thermoshift/telemetry/loadbalancer: traffico in arrivo, coda globale, job serviti
#             e persi, quote attuali per rack. E' da qui che il Master "vede" il traffico.
# Effettore <- thermoshift/commands/loadbalancer: quote di traffico per i 3 rack (sommano a 1).
# ============================================================================
"""Load balancer slave: getWorkloadMetrics() / setRoutingWeights(w1, w2, w3) (Spec §2.1).

``migrateActiveJobs(src, dst, n)`` is added in step 2.6.
"""

from __future__ import annotations

from typing import Any, Mapping

from thermoshift_core import topics

from sim_datacenter.plant import ControlUpdate, PlantSnapshot
from sim_datacenter.slaves.base import VEC3, Slave, rnd


class LoadBalancerSlave(Slave):
    resource = "loadbalancer"
    COMMAND_FIELDS = {"weights": VEC3}

    @property
    def telemetry_topic(self) -> str:
        return topics.TELEMETRY_LOADBALANCER

    @property
    def command_topic(self) -> str:
        return topics.COMMANDS_LOADBALANCER

    # --- Probe ----------------------------------------------------------
    def get_workload_metrics(self, snap: PlantSnapshot) -> dict[str, Any]:
        w = snap.control.weights
        return {
            "lambda_in": rnd(snap.disturbances.lambda_in),
            "global_queue": rnd(sum(snap.state.queue), 3),
            "served_total": rnd(float(snap.obs.served.sum())),
            "jobs_dropped_total": rnd(sum(snap.dropped_total), 3),
            "w_1": rnd(w[0]),
            "w_2": rnd(w[1]),
            "w_3": rnd(w[2]),
        }

    probe = get_workload_metrics

    # --- Effector -------------------------------------------------------
    def set_routing_weights(self, w1: float, w2: float, w3: float) -> ControlUpdate:
        return self.plant.update_control(weights=(w1, w2, w3))

    def _apply(self, values: Mapping[str, Any]) -> ControlUpdate:
        return self.set_routing_weights(*values["weights"])
