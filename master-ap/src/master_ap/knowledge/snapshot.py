# ============================================================================
# Ruolo nel sistema: la "fotografia della sala" su cui ragionano Analyze e Plan.
# Cosa fa: trasforma le righe grezze lette da InfluxDB in oggetti ordinati:
#   - ultima misura di ogni rack, del CRAC, dell'esterno, del bilanciatore e del contatore;
#   - storico recente (ultimi 300 s simulati) di temperature, giri ventole e umidita'.
# Se manca anche un solo dato obbligatorio solleva KnowledgeUnavailable e il Master salta il turno:
# decidere con informazioni parziali e' peggio che non decidere (gli Slave mantengono l'ultimo comando).
# E' una funzione "pura" (nessun accesso alla rete): si testa senza InfluxDB.
# ============================================================================
"""Typed view of the Knowledge used by Analyze and Plan (Spec §3, P4).

``build_snapshot`` turns the raw rows of a Flux ``last()`` query into a
``KnowledgeSnapshot``. It is a pure function (no I/O), so it is unit-tested
without InfluxDB. It refuses to build a snapshot from incomplete data: deciding
on partial information is worse than not deciding (the slaves keep the last
valid command).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Mapping

import numpy as np

from thermoshift_core.models import N_RACKS

# fields that every probe must provide for a snapshot to be usable
# Campi che ogni sonda DEVE aver pubblicato perche' la fotografia sia utilizzabile.
REQUIRED_FIELDS: Mapping[str, tuple[str, ...]] = {
    "rack": ("sim_time", "t_in", "t_out", "cpu_util", "queue_len", "fan_rpm", "fan_ok",
             "f_cpu", "v_fan", "power_kw"),
    "crac": ("sim_time", "rh_in", "t_supply", "power_kw", "p_comp", "v_crac", "u_hum", "u_dehum"),
    "freecooling": ("sim_time", "t_ext", "rh_ext", "a_fc"),
    "loadbalancer": ("sim_time", "lambda_in", "global_queue", "w_1", "w_2", "w_3", "jobs_dropped_total"),
    "facility": ("sim_time", "p_it_kw", "p_tot_kw", "pue"),
}


class KnowledgeUnavailable(RuntimeError):
    """The Knowledge cannot provide a complete, consistent snapshot right now."""


@dataclass(frozen=True)
class RackObs:
    rack_id: int
    t_in: float
    t_out: float
    cpu_util: float
    queue_len: float
    fan_rpm: float
    fan_ok: int        # flag as REPORTED by the probe (may hide a silent fault, P8)
    f_cpu: float
    v_fan: float
    power_kw: float


@dataclass(frozen=True)
class CracObs:
    rh_in: float
    t_supply: float
    power_kw: float
    p_comp: float
    v_crac: float
    u_hum: float
    u_dehum: float


@dataclass(frozen=True)
class OutdoorObs:
    t_ext: float
    rh_ext: float
    a_fc: float


@dataclass(frozen=True)
class WorkloadObs:
    lambda_in: float
    global_queue: float
    weights: tuple[float, float, float]
    jobs_dropped_total: float


@dataclass(frozen=True)
class FacilityObs:
    p_it_kw: float
    p_tot_kw: float
    pue: float


@dataclass(frozen=True, eq=False)
class RackHistory:
    """Recent samples of one rack, sorted by simulated time."""

    sim_time: np.ndarray
    t_in: np.ndarray
    cpu_util: np.ndarray
    fan_rpm: np.ndarray
    v_fan: np.ndarray


@dataclass(frozen=True, eq=False)
class History:
    racks: tuple[RackHistory, ...]
    rh_sim_time: np.ndarray
    rh_in: np.ndarray


# La fotografia completa. sim_time e' quello della misura PIU' VECCHIA tra le ultime (scelta prudente);
# age_s dice quanti secondi reali ha quella misura (serve a scartare dati vecchi).
@dataclass(frozen=True)
class KnowledgeSnapshot:
    sim_time: float    # simulated time of the OLDEST latest sample (conservative)
    age_s: float       # real seconds since the oldest latest sample was ingested
    racks: tuple[RackObs, ...]
    crac: CracObs
    outdoor: OutdoorObs
    workload: WorkloadObs
    facility: FacilityObs
    history: History | None = None

    @property
    def t_in(self) -> tuple[float, ...]:
        return tuple(r.t_in for r in self.racks)

    @property
    def max_t_in(self) -> float:
        return max(self.t_in)

    @property
    def min_t_in(self) -> float:
        return min(self.t_in)


# --------------------------------------------------------------------------- #
def _key(row: Mapping[str, Any]) -> str:
    m = row["_measurement"]
    return f"rack{row['rack_id']}" if m == "rack" else m


# Righe dell'ultima misura di ogni sonda -> fotografia. Controlla che non manchi nulla.
def build_snapshot(rows: Iterable[Mapping[str, Any]], now: datetime,
                   history: History | None = None) -> KnowledgeSnapshot:
    """Build a snapshot from rows ``{_measurement, rack_id?, _field, _value, _time}``.

    Raises ``KnowledgeUnavailable`` if a resource or a required field is missing.
    """
    values: dict[str, dict[str, float]] = {}
    times: dict[str, datetime] = {}
    for row in rows:
        key = _key(row)
        values.setdefault(key, {})[row["_field"]] = row["_value"]
        t = row["_time"]
        times[key] = t if key not in times else min(times[key], t)

    expected = {f"rack{i}": "rack" for i in range(1, N_RACKS + 1)}
    expected.update({m: m for m in REQUIRED_FIELDS if m != "rack"})
    for key, measurement in expected.items():
        missing = [f for f in REQUIRED_FIELDS[measurement] if f not in values.get(key, {})]
        if missing:
            raise KnowledgeUnavailable(f"{key}: missing {missing}")

    f = lambda key, name: float(values[key][name])  # noqa: E731
    racks = tuple(
        RackObs(rack_id=i, t_in=f(k, "t_in"), t_out=f(k, "t_out"), cpu_util=f(k, "cpu_util"),
                queue_len=f(k, "queue_len"), fan_rpm=f(k, "fan_rpm"), fan_ok=int(round(f(k, "fan_ok"))),
                f_cpu=f(k, "f_cpu"), v_fan=f(k, "v_fan"), power_kw=f(k, "power_kw"))
        for i, k in ((i, f"rack{i}") for i in range(1, N_RACKS + 1))
    )
    oldest = min(times[k] for k in expected)
    return KnowledgeSnapshot(
        sim_time=min(f(k, "sim_time") for k in expected),
        age_s=max(0.0, (now - oldest).total_seconds()),
        racks=racks,
        crac=CracObs(**{n: f("crac", n) for n in ("rh_in", "t_supply", "power_kw", "p_comp",
                                                  "v_crac", "u_hum", "u_dehum")}),
        outdoor=OutdoorObs(t_ext=f("freecooling", "t_ext"), rh_ext=f("freecooling", "rh_ext"),
                           a_fc=f("freecooling", "a_fc")),
        workload=WorkloadObs(lambda_in=f("loadbalancer", "lambda_in"),
                             global_queue=f("loadbalancer", "global_queue"),
                             weights=(f("loadbalancer", "w_1"), f("loadbalancer", "w_2"), f("loadbalancer", "w_3")),
                             jobs_dropped_total=f("loadbalancer", "jobs_dropped_total")),
        facility=FacilityObs(p_it_kw=f("facility", "p_it_kw"), p_tot_kw=f("facility", "p_tot_kw"),
                             pue=f("facility", "pue")),
        history=history,
    )


# Righe dello storico -> serie temporali per rack (usate da trend e diagnosi ventole).
def build_history(rows: Iterable[Mapping[str, Any]]) -> History:
    """Build the history from pivoted rows (one row per sample, fields as columns)."""
    per_rack: dict[int, list[Mapping[str, Any]]] = {i: [] for i in range(1, N_RACKS + 1)}
    rh_rows: list[Mapping[str, Any]] = []
    for row in rows:
        if row.get("_measurement") == "rack" and row.get("rack_id") is not None:
            rid = int(row["rack_id"])
            if rid in per_rack and row.get("t_in") is not None:
                per_rack[rid].append(row)
        elif row.get("_measurement") == "crac" and row.get("rh_in") is not None:
            rh_rows.append(row)

    def arr(rs, name):
        return np.array([float(r.get(name, np.nan)) for r in rs], dtype=float)

    racks = []
    for rid in range(1, N_RACKS + 1):
        rs = sorted(per_rack[rid], key=lambda r: float(r["sim_time"]))
        racks.append(RackHistory(sim_time=arr(rs, "sim_time"), t_in=arr(rs, "t_in"),
                                 cpu_util=arr(rs, "cpu_util"), fan_rpm=arr(rs, "fan_rpm"),
                                 v_fan=arr(rs, "v_fan")))
    rh_rows.sort(key=lambda r: float(r["sim_time"]))
    return History(racks=tuple(racks), rh_sim_time=arr(rh_rows, "sim_time"), rh_in=arr(rh_rows, "rh_in"))
