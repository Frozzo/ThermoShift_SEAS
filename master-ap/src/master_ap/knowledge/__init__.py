# ============================================================================
# Ruolo nel sistema: accesso del Master alla Knowledge (sola lettura).
# snapshot.py      -> forma "tipizzata" dei dati letti (la fotografia della sala) e controlli di completezza;
# influx_reader.py -> le query a InfluxDB che producono quella fotografia.
# ============================================================================
"""Knowledge access of the Master (read-only, InfluxDB)."""

from master_ap.knowledge.snapshot import (
    CracObs,
    FacilityObs,
    History,
    KnowledgeSnapshot,
    KnowledgeUnavailable,
    OutdoorObs,
    RackHistory,
    RackObs,
    WorkloadObs,
    build_history,
    build_snapshot,
)

__all__ = [
    "CracObs", "FacilityObs", "History", "KnowledgeSnapshot", "KnowledgeUnavailable",
    "OutdoorObs", "RackHistory", "RackObs", "WorkloadObs", "build_history", "build_snapshot",
]
