# ============================================================================
# Ruolo nel sistema: modello dei consumi elettrici e del PUE.
# Cosa fa: calcola la potenza di server, ventole, compressore, ventilatori CRAC, umidificatore,
#          deumidificatore e serranda; poi potenza IT, potenza di raffreddamento, totale e
#          PUE = totale / IT (piu' vicino a 1 = piu' efficiente).
# Chi lo usa: physics.step. I valori finiscono nella telemetria degli Slave crac/facility/rack.
# ============================================================================
"""Electrical power model and PUE (Spec §1.3).

Humidifier and dehumidifier power are computed on the **effective** intensities
(after the hygrostat interlock), so they are zero inside the RH dead band
whatever command was received.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from thermoshift_core.params import PhysicsParams


@dataclass(frozen=True, eq=False)
class PowerBreakdown:
    p_srv: np.ndarray    # (..., 3) server power [kW]
    p_fan: np.ndarray    # (..., 3) rack fan power [kW]
    p_comp: np.ndarray   # (...)    compressor [kW]
    p_cfan: np.ndarray   # (...)    CRAC fans [kW]
    p_hum: np.ndarray    # (...)    humidifier [kW]
    p_dehum: np.ndarray  # (...)    dehumidifier [kW]
    p_fc: np.ndarray     # (...)    free-cooling dampers [kW]
    p_it: np.ndarray     # (...)    IT power = sum of servers [kW]
    p_cool: np.ndarray   # (...)    cooling and air treatment power [kW]
    p_tot: np.ndarray    # (...)    total power [kW]
    pue: np.ndarray      # (...)    P_tot / P_IT


def compute_power(
    util: np.ndarray,
    f_cpu: np.ndarray,
    v_fan: np.ndarray,
    fan_ok: np.ndarray,
    p_comp: np.ndarray,
    v_crac: np.ndarray,
    u_hum_eff: np.ndarray,
    u_dehum_eff: np.ndarray,
    a_fc: np.ndarray,
    params: PhysicsParams,
) -> PowerBreakdown:
    """Compute the power breakdown (vectorized; rack arrays have a trailing axis of 3)."""
    # Server: consumo da inattivo + quota proporzionale al lavoro svolto.
    p_srv = params.p_idle + (params.p_peak - params.p_idle) * util * f_cpu
    p_fan = params.p_fan_max * np.power(v_fan, 3) * fan_ok  # fan affinity law
    p_comp_kw = params.p_comp_max * np.asarray(p_comp, dtype=float)
    p_cfan = params.p_cfan_max * np.power(np.asarray(v_crac, dtype=float), 3)
    # Umidificatore/deumidificatore: si usano le intensita' EFFETTIVE (zero nella banda morta).
    p_hum = params.p_hum_max * np.asarray(u_hum_eff, dtype=float)
    p_dehum = params.p_dehum_max * np.asarray(u_dehum_eff, dtype=float)
    p_fc = params.p_fc_max * np.asarray(a_fc, dtype=float)

    p_it = np.sum(p_srv, axis=-1)
    p_cool = np.sum(p_fan, axis=-1) + p_comp_kw + p_cfan + p_hum + p_dehum + p_fc
    p_tot = p_it + p_cool

    return PowerBreakdown(
        p_srv=p_srv,
        p_fan=p_fan,
        p_comp=p_comp_kw,
        p_cfan=p_cfan,
        p_hum=p_hum,
        p_dehum=p_dehum,
        p_fc=p_fc,
        p_it=p_it,
        p_cool=p_cool,
        p_tot=p_tot,
        pue=p_tot / p_it,
    )
