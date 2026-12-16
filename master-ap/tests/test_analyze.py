# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: la fase Analyze. Pendenze esatte su serie note, disaster horizon, diagnosi ventole
# (guasto silenzioso riconosciuto; il solo calore di un'ondata di calore NON basta), sintomi e allarmi.
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Analyze v1: trends, disaster horizon, fan coherence diagnostics, symptoms and alerts."""

from __future__ import annotations

import math

import numpy as np
import pytest

from thermoshift_core import topics

from master_ap.analyze import Analyzer, analysis_messages
from master_ap.analyze.anomaly import diagnose_fan
from master_ap.analyze.horizon import disaster_horizon
from master_ap.analyze.trends import Trend, linear_trend

RPM_MAX = (6000.0, 6500.0, 5500.0)


@pytest.fixture
def analyzer(controller, params):
    return Analyzer(controller, params)


# --- trends -----------------------------------------------------------------
def test_linear_series_gives_exact_slope():
    t = np.arange(0, 100, 5.0)
    tr = linear_trend(t, 20 + 0.02 * t, window_s=60, min_samples=4)
    assert tr.slope == pytest.approx(0.02) and tr.r2 == pytest.approx(1.0)
    assert tr.per_minute == pytest.approx(1.2)
    assert tr.n == 13  # samples within the last 60 s (inclusive)


def test_window_uses_only_recent_samples():
    t = np.arange(0, 200, 5.0)
    y = np.where(t < 140, 30.0, 30.0 + 0.05 * (t - 140))   # flat, then rising
    assert linear_trend(t, y, 50, 4).slope == pytest.approx(0.05)


def test_flat_series_and_too_few_samples():
    t = np.arange(0, 60, 5.0)
    assert linear_trend(t, np.full(t.size, 24.0), 60, 4).slope == 0.0
    assert linear_trend(t[:3], t[:3], 60, 4) is None
    assert linear_trend(np.array([]), np.array([]), 60, 4) is None


def test_non_uniform_sampling():
    t = np.array([0.0, 2.0, 3.0, 11.0, 12.5, 20.0])
    assert linear_trend(t, 25 + 0.1 * t, 60, 4).slope == pytest.approx(0.1)


# --- disaster horizon --------------------------------------------------------
def test_disaster_horizon_formula():
    assert disaster_horizon(30.0, Trend(0.01, 0.9, 12), 35.0, 0.001, 0.5) == pytest.approx(500.0)


@pytest.mark.parametrize("trend", [None, Trend(0.0, 0.0, 12), Trend(-0.02, 0.9, 12),
                                   Trend(0.0005, 0.9, 12), Trend(0.02, 0.1, 12)])
def test_no_reliable_rise_means_infinite_horizon(trend):
    assert math.isinf(disaster_horizon(30.0, trend, 35.0, 0.001, 0.5))


def test_already_above_threshold_is_zero():
    assert disaster_horizon(35.5, None, 35.0, 0.001, 0.5) == 0.0


# --- fan diagnostics ---------------------------------------------------------
def _rack(snap, **kw):
    return snap(**kw).racks[1]   # rack 2


def test_healthy_fan_has_no_evidence(snap, hist, controller):
    s = snap(history=hist(lambda r, t: 24.0))
    d = diagnose_fan(s.racks[1], s.history.racks[1], None, RPM_MAX[1], controller.analyze.fan)
    assert (d.confidence, d.suspect, d.reported) == (0.0, False, False)
    assert d.rpm_ratio == pytest.approx(1.0, abs=0.01)


def test_silent_fault_detected_from_rpm(snap, hist, controller):
    """fan_ok still 1, but RPM 0 while v_fan = 0.6 for the last 3 samples."""
    h = hist(lambda r, t: 24.0, rpm_fn=lambda r, k: 0.0 if (r == 2 and k >= 17) else RPM_MAX[r - 1] * 0.6)
    s = snap(history=h, fan_rpm=(3600.0, 0.0, 3300.0), v_fan=(0.6, 0.6, 0.6))
    d = diagnose_fan(s.racks[1], h.racks[1], None, RPM_MAX[1], controller.analyze.fan)
    assert d.rpm_evidence == 1.0 and d.suspect and not d.reported
    assert d.rpm_ratio == 0.0


def test_two_incoherent_samples_are_not_enough_without_thermal_evidence(snap, hist, controller):
    h = hist(lambda r, t: 24.0, rpm_fn=lambda r, k: 0.0 if (r == 2 and k >= 18) else RPM_MAX[r - 1] * 0.6)
    s = snap(history=h)
    d = diagnose_fan(s.racks[1], h.racks[1], None, RPM_MAX[1], controller.analyze.fan)
    assert d.rpm_evidence == pytest.approx(2 / 3) and not d.suspect


def test_thermal_evidence_speeds_up_detection(snap, hist, controller):
    h = hist(lambda r, t: 24.0, rpm_fn=lambda r, k: 0.0 if (r == 2 and k >= 18) else RPM_MAX[r - 1] * 0.6)
    s = snap(history=h)
    d = diagnose_fan(s.racks[1], h.racks[1], Trend(0.02, 0.95, 12), RPM_MAX[1], controller.analyze.fan)
    assert d.thermal_evidence == 1.0 and d.suspect


def test_heating_alone_never_flags_a_fan(snap, hist, controller):
    """A heat wave heats every rack: without RPM evidence no fan is suspected."""
    h = hist(lambda r, t: 24.0 + 0.05 * t)
    s = snap(history=h)
    d = diagnose_fan(s.racks[1], h.racks[1], Trend(0.05, 0.99, 12), RPM_MAX[1], controller.analyze.fan)
    assert d.confidence == pytest.approx(controller.analyze.fan.w_thermal) and not d.suspect


def test_fan_commanded_off_is_not_informative(snap, hist, controller):
    h = hist(lambda r, t: 24.0, rpm_fn=lambda r, k: 0.0, v_fan=0.0)
    s = snap(history=h, v_fan=(0.0, 0.0, 0.0), fan_rpm=(0.0, 0.0, 0.0))
    d = diagnose_fan(s.racks[1], h.racks[1], None, RPM_MAX[1], controller.analyze.fan)
    assert d.rpm_evidence == 0.0 and not d.suspect and math.isnan(d.rpm_ratio)


def test_repaired_fan_is_released(snap, hist, controller):
    """Fault for 15 samples, then 3 healthy samples: the window clears the suspicion."""
    h = hist(lambda r, t: 24.0, rpm_fn=lambda r, k: 0.0 if (r == 2 and 2 <= k < 17) else RPM_MAX[r - 1] * 0.6)
    s = snap(history=h)
    assert not diagnose_fan(s.racks[1], h.racks[1], None, RPM_MAX[1], controller.analyze.fan).suspect


def test_reported_failure_has_full_confidence(snap, controller):
    s = snap(fan_ok=(1, 0, 1))
    d = diagnose_fan(s.racks[1], None, None, RPM_MAX[1], controller.analyze.fan)
    assert (d.confidence, d.reported, d.suspect) == (1.0, True, True)


# --- full analyzer ------------------------------------------------------------
def test_nominal_state_produces_no_symptoms(analyzer, snap, hist):
    r = analyzer.analyze(snap(history=hist(lambda rid, t: 24.0)))
    assert r.symptoms == () and r.alerts == () and r.suspect_fans == frozenset()
    assert all(math.isinf(dh) for dh in r.horizons)


def test_rising_rack_gives_thermal_rise_and_horizon(analyzer, snap, hist):
    # rack 3 at 30 °C rising 1.2 °C/min -> 35 °C in 250 s
    h = hist(lambda rid, t: 30.0 - 0.02 * (95 - t) if rid == 3 else 24.0)
    r = analyzer.analyze(snap(t_in=(24.0, 24.0, 30.0), history=h))
    assert r.horizons[2] == pytest.approx(250.0, rel=0.01)
    [sym] = r.symptoms
    assert (sym.type, sym.rack_id, sym.severity) == ("THERMAL_RISE", 3, "warning")
    assert r.alerts == ()


def test_short_horizon_is_a_critical_alert(analyzer, snap, hist):
    h = hist(lambda rid, t: 32.0 - 0.05 * (95 - t) if rid == 1 else 24.0)   # 3 °C at 3 °C/min = 60 s
    r = analyzer.analyze(snap(t_in=(32.0, 24.0, 24.0), history=h))
    assert r.critical
    assert [a.kind for a in r.alerts] == ["DISASTER_HORIZON"]


def test_high_temperature_alert(analyzer, snap, hist):
    r = analyzer.analyze(snap(t_in=(24.0, 33.5, 24.0), history=hist(lambda rid, t: 33.5 if rid == 2 else 24.0)))
    assert [(a.kind, a.rack_id) for a in r.alerts] == [("T_IN_HIGH", 2)]


@pytest.mark.parametrize("rh_in", [22.0, 78.0])
def test_humidity_alert(analyzer, snap, hist, rh_in):
    r = analyzer.analyze(snap(rh_in=rh_in, history=hist(lambda rid, t: 24.0)))
    assert [a.kind for a in r.alerts] == ["RH_CRITICAL"]


def test_silent_fan_fault_end_to_end(analyzer, snap, hist):
    h = hist(lambda rid, t: 24.0 + (0.02 * (t - 80) if rid == 2 and t > 80 else 0.0),
             rpm_fn=lambda rid, k: 0.0 if (rid == 2 and k >= 16) else RPM_MAX[rid - 1] * 0.6)
    r = analyzer.analyze(snap(fan_rpm=(3600.0, 0.0, 3300.0), v_fan=(0.6, 0.6, 0.6), history=h))
    assert r.suspect_fans == frozenset({2})
    assert "FAN_ANOMALY" in [s.type for s in r.symptoms]


def test_analysis_messages_are_flat(analyzer, snap, hist):
    h = hist(lambda rid, t: 30.0 - 0.02 * (95 - t) if rid == 3 else 24.0)
    r = analyzer.analyze(snap(t_in=(24.0, 24.0, 30.0), fan_ok=(1, 0, 1), history=h))
    msgs = analysis_messages(r, "run", 95.0)
    by_topic = {}
    for topic, payload in msgs:
        by_topic.setdefault(topic, []).append(payload)
        assert all(isinstance(v, (int, float, str)) for v in payload.values())
        assert all(not (isinstance(v, float) and math.isinf(v)) for v in payload.values())
    [metrics] = by_topic[topics.ANALYSIS_METRICS]
    assert metrics["dh_1"] == 3600.0 and metrics["fan_suspect_2"] == 1
    assert {p["type"] for p in by_topic[topics.EVENTS_SYMPTOMS]} == {"THERMAL_RISE", "FAN_FAILURE_REPORTED"}
