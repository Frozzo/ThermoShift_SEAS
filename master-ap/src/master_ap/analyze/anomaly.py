# ============================================================================
# Ruolo nel sistema: scopre le ventole guaste anche quando la sonda dichiara "ok" (guasto silenzioso).
# Combina due indizi indipendenti:
#   - giri: negli ultimi campioni la ventola gira molto meno di quanto dovrebbe per la velocita'
#           comandata (giri attesi = giri massimi x velocita', dal modello fisico) -> peso 0.7;
#   - calore: il rack si scalda anche se la ventola e' comandata accesa -> peso 0.3.
# confidenza = 0.7 x indizio_giri + 0.3 x indizio_calore; sospetto se confidenza >= 0.6.
# Il solo calore (es. ondata di calore) non basta MAI a segnalare una ventola: serve l'indizio dei giri.
# Una ventola dichiarata guasta dalla sonda (fan_ok = 0) ha confidenza 1.
# ============================================================================
"""Fan coherence diagnostics (Spec §4.2, P8).

A fan flag can lie (``silent`` fault: the probe keeps reporting fan_ok = 1).
The diagnosis therefore combines two independent pieces of evidence:

* **RPM evidence** (weight w_rpm): over the last ``detect_samples`` samples, the
  fraction in which the measured RPM is below ``rpm_ratio_min`` × the RPM
  expected from the commanded speed (RPM_max,i · v_fan,i, from the shared
  physical model). Samples with the fan commanded almost off are not informative.
* **Thermal evidence** (weight w_thermal): the rack heats at a rate
  ≥ ``thermal_slope`` although its fan is commanded on.

confidence = w_rpm · rpm_evidence + w_thermal · thermal_evidence.
The configuration enforces w_thermal < suspect_confidence: heating alone (e.g. a
heat wave) can never flag a fan, it can only make an RPM anomaly detected sooner.
A fan reported as failed (fan_ok = 0) has confidence 1.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from master_ap.analyze.trends import Trend
from master_ap.config import FanDiagnosticsConfig
from master_ap.knowledge import RackHistory, RackObs


@dataclass(frozen=True)
class FanDiagnosis:
    rack_id: int
    confidence: float
    rpm_evidence: float
    thermal_evidence: float
    rpm_ratio: float     # last measured / expected RPM (nan if the fan is commanded off)
    reported: bool       # the probe itself reports the failure (fan_ok = 0)
    suspect: bool


def _incoherent(rpm: np.ndarray, v_fan: np.ndarray, rpm_max: float, cfg: FanDiagnosticsConfig) -> np.ndarray:
    expected = rpm_max * v_fan
    informative = v_fan >= cfg.min_v_fan
    return informative & (rpm < cfg.rpm_ratio_min * expected)


def diagnose_fan(rack: RackObs, history: RackHistory | None, trend: Trend | None,
                 rpm_max: float, cfg: FanDiagnosticsConfig) -> FanDiagnosis:
    expected_now = rpm_max * rack.v_fan
    rpm_ratio = rack.fan_rpm / expected_now if rack.v_fan >= cfg.min_v_fan and expected_now > 0 else float("nan")

    if rack.fan_ok == 0:
        return FanDiagnosis(rack.rack_id, 1.0, 1.0, 0.0, rpm_ratio, reported=True, suspect=True)

    if history is not None and history.sim_time.size > 0:
        rpm = history.fan_rpm[-cfg.detect_samples:]
        v_fan = history.v_fan[-cfg.detect_samples:]
    else:  # no history: only the current sample is available
        rpm, v_fan = np.array([rack.fan_rpm]), np.array([rack.v_fan])
    # missing samples count as coherent (conservative: no evidence without data)
    # Indizio "giri": frazione dei campioni recenti in cui la ventola e' incoerente.
    rpm_evidence = float(np.sum(_incoherent(rpm, v_fan, rpm_max, cfg))) / cfg.detect_samples

    # Indizio "calore": quanto e' ripida la salita di temperatura con ventola accesa.
    thermal_evidence = 0.0
    if trend is not None and rack.v_fan >= cfg.min_v_fan and trend.slope > 0:
        thermal_evidence = float(min(1.0, trend.slope / cfg.thermal_slope))

    confidence = cfg.w_rpm * rpm_evidence + cfg.w_thermal * thermal_evidence
    return FanDiagnosis(rack.rack_id, round(confidence, 4), rpm_evidence, thermal_evidence,
                        rpm_ratio, reported=False, suspect=confidence >= cfg.suspect_confidence)
