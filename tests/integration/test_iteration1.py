# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: il TEST DI ACCETTAZIONE dell'Iterazione 1, su dati veri.
# Non avvia nulla: legge da InfluxDB i risultati dei 3 scenari (baseline, fan_fault, stress_test)
# eseguiti da tools/run_acceptance.ps1 e controlla i criteri (temperature sotto soglia, guasto scoperto
# in tempo, nessun falso allarme, emergenza attivata e rientrata, ...).
# Senza la variabile ACCEPTANCE_RUN_PREFIX viene saltato (nei normali test unitari).
# ============================================================================
"""Acceptance test of Iteration 1 (ROADMAP step 1.7, tag v0.1.0).

These tests do NOT start the stack: they verify, in InfluxDB, the outcome of the
three scenario runs executed by ``tools/run_acceptance.ps1``, which then runs:

    docker compose --profile test run --rm -e ACCEPTANCE_RUN_PREFIX=<prefix> tests pytest tests/integration -v

Run ids: ``<prefix>-baseline``, ``<prefix>-fan_fault``, ``<prefix>-stress_test``.
Without ACCEPTANCE_RUN_PREFIX the whole module is skipped (normal unit-test runs).
The ground truth (fault times) comes from the ``simulation`` bucket.
"""

from __future__ import annotations

import os

import pytest

PREFIX = os.environ.get("ACCEPTANCE_RUN_PREFIX", "")
pytestmark = [
    pytest.mark.acceptance,
    pytest.mark.skipif(not PREFIX, reason="set ACCEPTANCE_RUN_PREFIX (see tools/run_acceptance.ps1)"),
]

T_CRITICAL = 35.0
RH_LOW, RH_HIGH = 20.0, 80.0
MAX_DETECTION_DELAY_S = 60.0   # silent fan fault must be detected within 1 minute simulated
DURATIONS = {"baseline": 1800.0, "fan_fault": 2400.0, "stress_test": 3300.0}


# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def influx():
    from influxdb_client import InfluxDBClient

    client = InfluxDBClient(url=os.environ.get("INFLUX_URL", "http://influxdb:8086"),
                            token=os.environ.get("INFLUX_TOKEN", "thermoshift-dev-token"),
                            org=os.environ.get("INFLUX_ORG", "thermoshift"), timeout=30_000)
    yield client.query_api()
    client.close()


def rows(influx, flux: str) -> list[dict]:
    return [rec.values for table in influx.query(flux) for rec in table.records]


def values(influx, bucket: str, run: str, measurement: str, field: str, extra: str = "") -> list[float]:
    flux = f'''
from(bucket: "{bucket}") |> range(start: -6h)
  |> filter(fn: (r) => r.run_id == "{run}" and r._measurement == "{measurement}" and r._field == "{field}"{extra})
  |> keep(columns: ["_value"])'''
    return [float(r["_value"]) for r in rows(influx, flux)]


def pivoted(influx, bucket: str, run: str, measurement: str, fields: list[str], extra: str = "") -> list[dict]:
    cond = " or ".join(f'r._field == "{f}"' for f in fields)
    flux = f'''
from(bucket: "{bucket}") |> range(start: -6h)
  |> filter(fn: (r) => r.run_id == "{run}" and r._measurement == "{measurement}"{extra})
  |> filter(fn: (r) => {cond})
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
  |> group() |> sort(columns: ["sim_time"])'''
    return rows(influx, flux)


def run_id(scenario: str) -> str:
    return f"{PREFIX}-{scenario}"


def assert_run_completed(influx, scenario: str) -> None:
    sim_times = values(influx, "telemetry", run_id(scenario), "facility", "sim_time")
    assert sim_times, f"no telemetry for run {run_id(scenario)}: did the runner execute it?"
    assert max(sim_times) >= DURATIONS[scenario] - 30, f"{scenario}: run stopped at {max(sim_times):.0f}s"


def assert_hard_goal_1(influx, scenario: str) -> None:
    run = run_id(scenario)
    t_in = values(influx, "telemetry", run, "rack", "t_in")
    rh = values(influx, "telemetry", run, "crac", "rh_in")
    assert t_in and rh
    assert max(t_in) < T_CRITICAL, f"{scenario}: T_in reached {max(t_in):.2f} °C (>= {T_CRITICAL})"
    assert RH_LOW < min(rh) and max(rh) < RH_HIGH, f"{scenario}: RH_in in [{min(rh):.1f}, {max(rh):.1f}] %"


def dropped_jobs(influx, scenario: str) -> float:
    return max(values(influx, "telemetry", run_id(scenario), "loadbalancer", "jobs_dropped_total"), default=0.0)


def emergency_records(influx, scenario: str) -> list[dict]:
    return pivoted(influx, "adaptation", run_id(scenario), "plan", ["sim_time", "emergency"])


# --------------------------------------------------------------------------- #
# Scenario baseline: safe, no drops, no emergency
# --------------------------------------------------------------------------- #
def test_baseline(influx):
    assert_run_completed(influx, "baseline")
    assert_hard_goal_1(influx, "baseline")
    assert dropped_jobs(influx, "baseline") == 0, "Hard Goal 2: jobs dropped in nominal conditions"
    assert not any(r["emergency"] == 1 for r in emergency_records(influx, "baseline")), \
        "the Safety-First fallback must not trigger in nominal conditions"


# --------------------------------------------------------------------------- #
# Scenario fan_fault: silent fault detected quickly, no false positives, safe, no drops
# --------------------------------------------------------------------------- #
def test_fan_fault(influx):
    run = run_id("fan_fault")
    assert_run_completed(influx, "fan_fault")
    assert_hard_goal_1(influx, "fan_fault")
    assert dropped_jobs(influx, "fan_fault") == 0, "Hard Goal 2: faulty rack must be excluded only within residual capacity"

    fault_times = values(influx, "simulation", run, "faults", "sim_time", ' and r.action == "fail"')
    assert fault_times, "ground truth: fault event not found in the simulation bucket"
    t_fault = min(fault_times)

    detections = values(influx, "analysis", run, "symptoms", "sim_time",
                        ' and r.type == "FAN_ANOMALY" and r.rack_id == "2"')
    assert detections, "the silent fan fault on rack 2 was never detected"
    delay = min(detections) - t_fault
    assert 0 <= delay <= MAX_DETECTION_DELAY_S, f"detection delay {delay:.0f}s (max {MAX_DETECTION_DELAY_S:.0f}s)"

    false_positives = values(influx, "analysis", run, "symptoms", "sim_time",
                             ' and r.type == "FAN_ANOMALY" and r.rack_id != "2"')
    assert not false_positives, f"FAN_ANOMALY on healthy racks at {false_positives}"
    early = [t for t in detections if t < t_fault]
    assert not early, f"FAN_ANOMALY before the fault at {early}"

    plans = pivoted(influx, "adaptation", run, "plan", ["sim_time", "w_2"])
    after = [p["w_2"] for p in plans if p["sim_time"] > min(detections) + 30]
    assert after and max(after) <= 0.2, f"rack 2 still receives up to {max(after):.2f} of the traffic"


# --------------------------------------------------------------------------- #
# Scenario stress_test: the fallback activates and then the system returns to normal
# --------------------------------------------------------------------------- #
def test_stress_test(influx):
    assert_run_completed(influx, "stress_test")
    assert_hard_goal_1(influx, "stress_test")
    recs = emergency_records(influx, "stress_test")
    emergency_times = [r["sim_time"] for r in recs if r["emergency"] == 1]
    assert emergency_times, "the Safety-First fallback never activated under stress"
    normal_after = [r["sim_time"] for r in recs if r["emergency"] == 0 and r["sim_time"] > max(emergency_times)]
    assert normal_after, "the system never returned to normal operation after the emergency"
