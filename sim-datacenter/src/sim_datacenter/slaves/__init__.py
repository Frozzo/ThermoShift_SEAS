# ============================================================================
# Ruolo nel sistema: crea i 7 Slave della sala, uno per risorsa gestita:
#   loadbalancer, rack 1, rack 2, rack 3, crac, freecooling, facility (contatore di energia).
# Gli Slave sono le parti Monitor (sonde) ed Execute (effettori) locali del pattern Master/Slave.
# ============================================================================
"""Local slaves of the managed resources (Monitor + Execute, Spec §3)."""

from __future__ import annotations

from thermoshift_core.models import N_RACKS

from sim_datacenter.plant import Plant
from sim_datacenter.slaves.base import CommandResult, Slave
from sim_datacenter.slaves.crac import CracSlave
from sim_datacenter.slaves.facility import FacilityMeterSlave
from sim_datacenter.slaves.freecooling import FreeCoolingSlave
from sim_datacenter.slaves.loadbalancer import LoadBalancerSlave
from sim_datacenter.slaves.rack import RackSlave


def build_slaves(plant: Plant) -> list[Slave]:
    """One slave per managed resource: LB, Rack 1..3, CRAC, Free Cooling + energy meter."""
    return [
        LoadBalancerSlave(plant),
        *(RackSlave(plant, rack_id) for rack_id in range(1, N_RACKS + 1)),
        CracSlave(plant),
        FreeCoolingSlave(plant),
        FacilityMeterSlave(plant),
    ]


__all__ = [
    "CommandResult",
    "CracSlave",
    "FacilityMeterSlave",
    "FreeCoolingSlave",
    "LoadBalancerSlave",
    "RackSlave",
    "Slave",
    "build_slaves",
]
