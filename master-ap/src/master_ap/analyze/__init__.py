# ============================================================================
# Ruolo nel sistema: fase ANALYZE del MAPE-K. Trasforma le misure in diagnosi.
# trends.py   -> velocita' di riscaldamento (regressione lineare sugli ultimi 60 s);
# horizon.py  -> "disaster horizon": tra quanti secondi si arriva a 35 gradi a questo ritmo;
# anomaly.py  -> diagnosi di coerenza delle ventole (scopre i guasti silenziosi);
# analyzer.py -> mette tutto insieme e produce sintomi e allarmi;
# messages.py -> prepara i messaggi MQTT con i risultati (verso la Knowledge).
# ============================================================================
"""Analyze phase of the MAPE-K loop (induced features, symptoms, alerts — Spec §4.2)."""

from master_ap.analyze.analyzer import Alert, AnalysisResult, Analyzer, Symptom
from master_ap.analyze.messages import analysis_messages

__all__ = ["Alert", "AnalysisResult", "Analyzer", "Symptom", "analysis_messages"]
