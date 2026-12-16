# ============================================================================
# Ruolo nel sistema: stima il "disaster horizon".
# DH = (35 gradi - temperatura attuale) / velocita' di riscaldamento
#    = secondi simulati che restano prima del limite se la tendenza continua.
# Infinito = nessuna salita affidabile (pendenza troppo piccola o retta poco attendibile).
# ============================================================================
"""Thermal disaster horizon (Spec §4.2):

    DH_T,i = (T_crit − T_in,i) / (dT_in,i/dt)      only when dT_in,i/dt > 0

i.e. how many simulated seconds remain before the critical threshold if the
current trend continues. ``inf`` = no reliable rise (no danger from the trend).
"""

from __future__ import annotations

import math

from master_ap.analyze.trends import Trend


def disaster_horizon(t_now: float, trend: Trend | None, t_critical: float,
                     min_slope: float, min_r2: float) -> float:
    if t_now >= t_critical:
        return 0.0
    if trend is None or trend.slope < min_slope or trend.r2 < min_r2:
        return math.inf
    return (t_critical - t_now) / trend.slope
