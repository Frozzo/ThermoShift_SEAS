# ============================================================================
# Ruolo nel sistema: impacchetta i risultati dell'analisi in messaggi MQTT "piatti".
# Un messaggio di metriche + uno per ogni sintomo + uno per ogni allarme. Telegraf li scrive nel
# bucket "analysis" di InfluxDB; Grafana li mostra nella riga "Analyze".
# ============================================================================
"""Serialization of the analysis results towards the Knowledge (via MQTT → Telegraf, P5)."""

from __future__ import annotations

from typing import Any

from thermoshift_core import topics

from master_ap.analyze.analyzer import AnalysisResult


def analysis_messages(result: AnalysisResult, run_id: str, sim_time: float) -> list[tuple[str, dict[str, Any]]]:
    """(topic, flat payload) pairs: one metrics record, one message per symptom and per alert."""
    msgs: list[tuple[str, dict[str, Any]]] = [(topics.ANALYSIS_METRICS, result.metrics_record(run_id, sim_time))]
    for s in result.symptoms:
        msgs.append((topics.EVENTS_SYMPTOMS, {
            "run_id": run_id, "sim_time": sim_time, "type": s.type, "rack_id": s.rack_id,
            "severity": s.severity, "message": s.message, "active": 1,
            **{k: round(float(v), 4) for k, v in s.values.items()},
        }))
    for a in result.alerts:
        payload = {"run_id": run_id, "sim_time": sim_time, "kind": a.kind, "level": a.level,
                   "message": a.message, "active": 1,
                   **{k: round(float(v), 4) for k, v in a.values.items()}}
        if a.rack_id is not None:
            payload["rack_id"] = a.rack_id
        msgs.append((topics.ALERTS_SAFETY, payload))
    return msgs
