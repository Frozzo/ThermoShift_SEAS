# ============================================================================
# Ruolo nel sistema: il cuore della fase ANALYZE.
# Per ogni rack calcola: tendenza della temperatura, disaster horizon, diagnosi della ventola.
# Poi produce:
#   - SINTOMI (topic thermoshift/events/symptoms): THERMAL_RISE (si scalda verso il limite),
#     FAN_ANOMALY (ventola incoerente), FAN_FAILURE_REPORTED (guasto dichiarato dalla sonda);
#   - ALLARMI critici (topic thermoshift/alerts/safety): T_IN_HIGH (>= 33 gradi), DISASTER_HORIZON
#     (35 gradi entro 180 s), RH_CRITICAL (umidita' vicina ai limiti 20 % / 80 %).
#     Un allarme critico attiva il Fallback Safety-First nel Plan;
#   - METRICHE (topic thermoshift/analysis/metrics): pendenze, orizzonti, confidenze, per Grafana.
# Non ha memoria propria: la "persistenza" viene dalle finestre di storico.
# ============================================================================
"""Analyze phase of the MAPE-K loop (Spec §4.2).

Turns the raw Knowledge snapshot into information for the Plan:

* induced features per rack: heating rate dT/dt (regression), thermal disaster
  horizon DH_T, fan coherence diagnosis;
* **symptoms** (``thermoshift/events/symptoms``): THERMAL_RISE, FAN_ANOMALY,
  FAN_FAILURE_REPORTED;
* **alerts** (``thermoshift/alerts/safety``): critical conditions the safety
  fallback (step 1.7) must react to — T_in close to the threshold, a disaster
  horizon shorter than dh_critical_s, RH_in close to its critical limits.

The analyzer is a pure function of the snapshot (no hidden state): the time
windows of the history provide persistence and hysteresis.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping

from thermoshift_core import PhysicsParams

from master_ap.analyze.anomaly import FanDiagnosis, diagnose_fan
from master_ap.analyze.horizon import disaster_horizon
from master_ap.analyze.trends import Trend, linear_trend
from master_ap.config import ControllerConfig
from master_ap.knowledge.snapshot import KnowledgeSnapshot

DH_CAP_S = 3600.0          # horizons are published capped (InfluxDB cannot store inf)
RH_ALERT_MARGIN = 3.0      # RH alert this many points before the critical limits


@dataclass(frozen=True)
class Symptom:
    type: str                         # THERMAL_RISE | FAN_ANOMALY | FAN_FAILURE_REPORTED
    rack_id: int
    severity: str                     # warning | critical
    message: str
    values: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Alert:
    kind: str                         # T_IN_HIGH | DISASTER_HORIZON | RH_CRITICAL
    level: str                        # critical
    message: str
    rack_id: int | None = None
    values: Mapping[str, float] = field(default_factory=dict)


# Il risultato dell'analisi, passato al Plan. suspect_fans = rack da trattare come "ventola guasta".
@dataclass(frozen=True)
class AnalysisResult:
    symptoms: tuple[Symptom, ...] = field(default_factory=tuple)
    alerts: tuple[Alert, ...] = field(default_factory=tuple)
    # racks the Plan must treat as having a failed fan (reported flag or diagnostics)
    suspect_fans: frozenset[int] = field(default_factory=frozenset)
    trends: tuple[Trend | None, ...] = field(default_factory=tuple)
    horizons: tuple[float, ...] = field(default_factory=tuple)
    fans: tuple[FanDiagnosis, ...] = field(default_factory=tuple)

    @property
    def critical(self) -> bool:
        return any(a.level == "critical" for a in self.alerts)

    def metrics_record(self, run_id: str, sim_time: float) -> dict[str, Any]:
        """Metrics & Scores Data Model entry (flat, for Telegraf/InfluxDB)."""
        rec: dict[str, Any] = {"run_id": run_id, "sim_time": sim_time,
                               "n_symptoms": len(self.symptoms), "n_alerts": len(self.alerts),
                               "critical": int(self.critical)}
        for i, (trend, dh, fan) in enumerate(zip(self.trends, self.horizons, self.fans), start=1):
            rec[f"dtdt_{i}"] = round(trend.per_minute, 4) if trend else 0.0   # °C/min
            rec[f"r2_{i}"] = round(trend.r2, 4) if trend else 0.0
            rec[f"dh_{i}"] = round(min(dh, DH_CAP_S), 1)                      # s (capped)
            rec[f"fan_conf_{i}"] = fan.confidence
            rec[f"fan_suspect_{i}"] = int(fan.suspect)
        return rec


class Analyzer:
    def __init__(self, config: ControllerConfig, params: PhysicsParams) -> None:
        self.cfg = config.analyze
        self.safety = config.safety
        self.rpm_max = tuple(float(v) for v in params.rpm_max)

    def analyze(self, snapshot: KnowledgeSnapshot) -> AnalysisResult:
        cfg, t_crit = self.cfg, self.safety.t_critical
        symptoms: list[Symptom] = []
        alerts: list[Alert] = []
        trends, horizons, fans = [], [], []

        for i, rack in enumerate(snapshot.racks):
            hist = snapshot.history.racks[i] if snapshot.history else None
            # Le tre "feature indotte" del rack: tendenza, orizzonte, diagnosi ventola.
            trend = (linear_trend(hist.sim_time, hist.t_in, cfg.trend_window_s, cfg.min_trend_samples)
                     if hist is not None else None)
            dh = disaster_horizon(rack.t_in, trend, t_crit, cfg.min_slope, cfg.min_r2)
            fan = diagnose_fan(rack, hist, trend, self.rpm_max[i], cfg.fan)
            trends.append(trend)
            horizons.append(dh)
            fans.append(fan)

            # --- symptoms ----------------------------------------------------
            if dh < cfg.dh_warning_s:
                symptoms.append(Symptom(
                    "THERMAL_RISE", rack.rack_id, "critical" if dh < cfg.dh_critical_s else "warning",
                    f"rack {rack.rack_id} heating {trend.per_minute:+.2f} °C/min, "
                    f"{t_crit:.0f} °C in {dh:.0f}s" if trend else f"rack {rack.rack_id} at the limit",
                    {"t_in": rack.t_in, "dtdt": trend.per_minute if trend else 0.0, "dh_s": min(dh, DH_CAP_S)}))
            if fan.reported:
                symptoms.append(Symptom("FAN_FAILURE_REPORTED", rack.rack_id, "critical",
                                        f"rack {rack.rack_id}: fan failure reported by the probe",
                                        {"confidence": 1.0}))
            elif fan.suspect:
                symptoms.append(Symptom(
                    "FAN_ANOMALY", rack.rack_id, "critical",
                    f"rack {rack.rack_id}: fan incoherent (RPM {_fmt_ratio(fan.rpm_ratio)} of expected, "
                    f"confidence {fan.confidence:.2f})",
                    {"confidence": fan.confidence, "rpm_evidence": fan.rpm_evidence,
                     "thermal_evidence": fan.thermal_evidence}))

            # --- alerts ------------------------------------------------------
            if rack.t_in >= cfg.t_alert:
                alerts.append(Alert("T_IN_HIGH", "critical",
                                    f"rack {rack.rack_id}: T_in {rack.t_in:.1f} °C >= {cfg.t_alert:.0f} °C",
                                    rack.rack_id, {"t_in": rack.t_in}))
            elif dh < cfg.dh_critical_s:
                alerts.append(Alert("DISASTER_HORIZON", "critical",
                                    f"rack {rack.rack_id}: {t_crit:.0f} °C in {dh:.0f}s",
                                    rack.rack_id, {"t_in": rack.t_in, "dh_s": dh}))

        # Allarme di umidita' (una sola misura per tutta la sala).
        rh = snapshot.crac.rh_in
        if rh <= self.safety.rh_critical_low + RH_ALERT_MARGIN or rh >= self.safety.rh_critical_high - RH_ALERT_MARGIN:
            alerts.append(Alert("RH_CRITICAL", "critical",
                                f"RH_in {rh:.1f}% close to the critical limits "
                                f"({self.safety.rh_critical_low:.0f}-{self.safety.rh_critical_high:.0f}%)",
                                None, {"rh_in": rh}))

        return AnalysisResult(
            symptoms=tuple(symptoms),
            alerts=tuple(alerts),
            suspect_fans=frozenset(f.rack_id for f in fans if f.suspect),
            trends=tuple(trends),
            horizons=tuple(horizons),
            fans=tuple(fans),
        )


def _fmt_ratio(r: float) -> str:
    return "n/a" if math.isnan(r) else f"{100 * r:.0f}%"
