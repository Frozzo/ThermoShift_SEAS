# ============================================================================
# Ruolo nel sistema: L'UNICO PUNTO in cui il Master legge dati.
# Cosa fa: interroga il bucket "telemetry" di InfluxDB (linguaggio Flux), solo per il proprio run_id:
#   - query 1: l'ultima misura di ogni campo di ogni sonda;
#   - query 2: lo storico recente, selezionato sul tempo SIMULATO.
# Non legge mai il bucket "simulation" (ground truth): il Master conosce la sala solo dalle sonde.
# Comunica con: InfluxDB (porta 8086 nella rete Docker).
# ============================================================================
"""Knowledge reader: the ONLY place where the Master reads data (Spec §3, P4).

Reads the ``telemetry`` bucket of InfluxDB (filtered by ``run_id``) and returns
a ``KnowledgeSnapshot``. The ``simulation`` bucket (ground truth) is never read.
"""

from __future__ import annotations

import logging
import math
from dataclasses import replace
from datetime import datetime, timezone

from influxdb_client import InfluxDBClient

from master_ap.knowledge.snapshot import (
    KnowledgeSnapshot,
    KnowledgeUnavailable,
    build_history,
    build_snapshot,
)

log = logging.getLogger(__name__)

BUCKET = "telemetry"


class InfluxKnowledgeReader:
    def __init__(self, url: str, token: str, org: str, run_id: str,
                 history_window_s: float, latest_lookback_s: float = 120.0) -> None:
        self.run_id = run_id  # validated by MasterConfig (no Flux injection possible)
        self.history_window_s = history_window_s
        self.latest_lookback_s = latest_lookback_s
        self._client = InfluxDBClient(url=url, token=token, org=org, timeout=10_000)
        self._query = self._client.query_api()

    def close(self) -> None:
        self._client.close()

    # ------------------------------------------------------------------ #
    def snapshot(self) -> KnowledgeSnapshot:
        """Latest value of every probe + recent history. Raises KnowledgeUnavailable."""
        try:
            latest_rows = self._rows(self._latest_flux())
            now = datetime.now(timezone.utc)
            snap = build_snapshot(latest_rows, now)
            history = build_history(self._rows(self._history_flux(snap.sim_time)))
        except KnowledgeUnavailable:
            raise
        except Exception as exc:  # network errors, InfluxDB down, ...
            raise KnowledgeUnavailable(f"InfluxDB query failed: {exc}") from exc
        return replace(snap, history=history)

    def _rows(self, flux: str) -> list[dict]:
        tables = self._query.query(flux)
        return [record.values for table in tables for record in table.records]

    # ------------------------------------------------------------------ #
    # Query Flux: "per questo run_id, l'ultimo valore di ogni campo negli ultimi 2 minuti reali".
    def _latest_flux(self) -> str:
        return f'''
from(bucket: "{BUCKET}")
  |> range(start: -{int(self.latest_lookback_s)}s)
  |> filter(fn: (r) => r.run_id == "{self.run_id}")
  |> last()
'''

    # Query Flux: storico di t_in, utilizzo, giri e velocita' ventole (rack) e umidita' (CRAC),
    # messi in colonna (pivot) e filtrati sulla finestra di tempo simulato.
    def _history_flux(self, sim_time_now: float) -> str:
        # The real-time range must cover the simulated window: SIM_SPEEDUP >= 1 means
        # real duration <= simulated duration, so 1.2 x window (+ margin) is enough.
        real_range = int(math.ceil(self.history_window_s * 1.2)) + 30
        t_min = sim_time_now - self.history_window_s
        return f'''
from(bucket: "{BUCKET}")
  |> range(start: -{real_range}s)
  |> filter(fn: (r) => r.run_id == "{self.run_id}")
  |> filter(fn: (r) =>
       (r._measurement == "rack" and
         (r._field == "sim_time" or r._field == "t_in" or r._field == "cpu_util" or
          r._field == "fan_rpm" or r._field == "v_fan")) or
       (r._measurement == "crac" and (r._field == "sim_time" or r._field == "rh_in")))
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
  |> filter(fn: (r) => r.sim_time >= {t_min:.3f} and r.sim_time <= {sim_time_now + 1e-6:.3f})
'''
