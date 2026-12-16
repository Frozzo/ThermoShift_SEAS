# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: la costruzione della fotografia della sala dalle righe di InfluxDB. Dati completi ->
# fotografia corretta; un campo mancante -> KnowledgeUnavailable (il Master non decide).
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Knowledge snapshot construction from InfluxDB rows (pure, no database)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from master_ap.knowledge import KnowledgeUnavailable, build_history, build_snapshot
from master_ap.knowledge.snapshot import REQUIRED_FIELDS

NOW = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)


def rows_for(sim_time=100.0, ages=None, drop=None, overrides=None):
    """Rows as returned by a Flux last() query: one row per (measurement, rack_id, field)."""
    ages = ages or {}
    overrides = overrides or {}
    keys = [("rack", str(i)) for i in (1, 2, 3)] + [(m, None) for m in REQUIRED_FIELDS if m != "rack"]
    rows = []
    for measurement, rack_id in keys:
        key = f"rack{rack_id}" if rack_id else measurement
        for field in REQUIRED_FIELDS[measurement]:
            if drop == (key, field):
                continue
            value = sim_time if field == "sim_time" else overrides.get((key, field), 1.0)
            rows.append({"_measurement": measurement, "rack_id": rack_id, "_field": field,
                         "_value": value, "_time": NOW - timedelta(seconds=ages.get(key, 1.0))})
    return rows


def test_complete_rows_build_a_snapshot():
    s = build_snapshot(rows_for(overrides={("rack2", "t_in"): 27.5, ("crac", "rh_in"): 44.0,
                                           ("loadbalancer", "w_2"): 0.4}), NOW)
    assert s.racks[1].t_in == 27.5 and s.racks[1].rack_id == 2
    assert s.crac.rh_in == 44.0
    assert s.workload.weights[1] == 0.4
    assert s.sim_time == 100.0 and s.age_s == pytest.approx(1.0)


def test_missing_field_makes_knowledge_unavailable():
    with pytest.raises(KnowledgeUnavailable, match="rack3"):
        build_snapshot(rows_for(drop=("rack3", "t_in")), NOW)


def test_missing_resource_makes_knowledge_unavailable():
    rows = [r for r in rows_for() if r["_measurement"] != "facility"]
    with pytest.raises(KnowledgeUnavailable, match="facility"):
        build_snapshot(rows, NOW)


def test_age_is_the_oldest_resource():
    """If one probe stopped publishing, the whole snapshot is as old as that probe."""
    s = build_snapshot(rows_for(ages={"crac": 42.0}), NOW)
    assert s.age_s == pytest.approx(42.0)


def test_sim_time_is_conservative():
    rows = rows_for(sim_time=100.0)
    for r in rows:
        if r["_measurement"] == "freecooling" and r["_field"] == "sim_time":
            r["_value"] = 95.0
    assert build_snapshot(rows, NOW).sim_time == 95.0


def test_fan_flag_is_integer():
    s = build_snapshot(rows_for(overrides={("rack2", "fan_ok"): 0.0}), NOW)
    assert s.racks[1].fan_ok == 0 and isinstance(s.racks[1].fan_ok, int)


def test_history_is_sorted_per_rack():
    rows = [
        {"_measurement": "rack", "rack_id": "1", "sim_time": 10.0, "t_in": 24.2, "cpu_util": 0.5, "fan_rpm": 3000, "v_fan": 0.5},
        {"_measurement": "rack", "rack_id": "1", "sim_time": 5.0, "t_in": 24.1, "cpu_util": 0.5, "fan_rpm": 3000, "v_fan": 0.5},
        {"_measurement": "rack", "rack_id": "2", "sim_time": 5.0, "t_in": 25.0, "cpu_util": 0.4, "fan_rpm": 0, "v_fan": 0.5},
        {"_measurement": "crac", "sim_time": 5.0, "rh_in": 47.0},
    ]
    h = build_history(rows)
    assert list(h.racks[0].sim_time) == [5.0, 10.0]
    assert list(h.racks[0].t_in) == [24.1, 24.2]
    assert len(h.racks[2].sim_time) == 0
    assert list(h.rh_in) == [47.0]
