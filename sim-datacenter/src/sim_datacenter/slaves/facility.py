# ============================================================================
# Ruolo nel sistema: contatore di energia della sala (solo sonda, nessun comando).
# Sonda -> thermoshift/telemetry/facility: potenza IT, potenza di raffreddamento, totale e PUE.
# ============================================================================
"""Facility energy meter: probe-only slave publishing P_IT, P_cool, P_tot and PUE (Spec §1.3, §2.2)."""

from __future__ import annotations

from typing import Any

from thermoshift_core import topics

from sim_datacenter.plant import PlantSnapshot
from sim_datacenter.slaves.base import Slave, rnd


class FacilityMeterSlave(Slave):
    resource = "facility"

    @property
    def telemetry_topic(self) -> str:
        return topics.TELEMETRY_FACILITY

    def get_facility_power(self, snap: PlantSnapshot) -> dict[str, Any]:
        pw = snap.obs.power
        return {
            "p_it_kw": rnd(pw.p_it),
            "p_cool_kw": rnd(pw.p_cool),
            "p_tot_kw": rnd(pw.p_tot),
            "pue": rnd(pw.pue),
        }

    probe = get_facility_power
