# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: ogni regola della strategia reattiva (bande di CRAC e ventole, serranda, isteresi di
# umidificatore/deumidificatore, bilanciamento con esclusione dei rack guasti nei limiti di capacita').
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Reactive baseline: each rule of the fixed-threshold policy."""

from __future__ import annotations

import pytest

from master_ap.analyze import AnalysisResult
from master_ap.plan import build_strategy
from master_ap.plan.reactive import ReactiveThresholdStrategy


@pytest.fixture
def strategy(controller, params) -> ReactiveThresholdStrategy:
    return build_strategy("reactive", controller, params, safe=False)  # the bare baseline


def decide(strategy, s, analysis=None):
    return strategy.decide(s, analysis or AnalysisResult()).control


# --- CRAC and fans ----------------------------------------------------------
def test_hot_rack_drives_crac_to_max(strategy, snap):
    u = decide(strategy, snap(t_in=(24.0, 33.0, 24.0)))
    assert (u.p_comp, u.v_crac) == (1.0, 1.0)


def test_cool_room_keeps_crac_low(strategy, snap):
    u = decide(strategy, snap(t_in=(22.0, 22.5, 22.0)))
    assert u.p_comp == 0.2


def test_crac_monotonic_in_temperature(strategy, snap):
    levels = [decide(strategy, snap(t_in=(t, t, t))).p_comp for t in (22, 25, 28, 31, 34)]
    assert levels == sorted(levels)


def test_fan_follows_its_own_rack(strategy, snap):
    u = decide(strategy, snap(t_in=(22.0, 27.0, 30.0)))
    assert u.v_fan == (0.4, 0.8, 1.0)


def test_no_preventive_throttling_in_baseline(strategy, snap):
    assert decide(strategy, snap(t_in=(34.0, 34.0, 34.0))).f_cpu == (1.0, 1.0, 1.0)


# --- free cooling -----------------------------------------------------------
def test_free_cooling_opens_with_cold_outdoor_air(strategy, snap):
    assert decide(strategy, snap(t_in=(25, 25, 25), t_ext=10.0)).a_fc == 1.0


def test_free_cooling_proportional_opening(strategy, controller, snap):
    fc = controller.reactive.free_cooling
    mid = (fc.min_delta_t + fc.full_delta_t) / 2
    u = decide(strategy, snap(t_in=(25, 25, 25), t_ext=25 - mid))
    assert u.a_fc == pytest.approx(0.5, abs=0.01)


def test_free_cooling_closed_when_outdoor_is_warm(strategy, snap):
    assert decide(strategy, snap(t_in=(25, 25, 25), t_ext=24.0)).a_fc == 0.0


@pytest.mark.parametrize("rh_ext", [20.0, 80.0])
def test_free_cooling_closed_with_extreme_outdoor_humidity(strategy, snap, rh_ext):
    assert decide(strategy, snap(t_ext=10.0, rh_ext=rh_ext)).a_fc == 0.0


def test_free_cooling_closed_if_it_would_dry_the_room(strategy, snap):
    """Spec §4.1: RH_in < 40 and drier outdoor air -> close the dampers first."""
    assert decide(strategy, snap(t_ext=10.0, rh_in=38.0, rh_ext=32.0)).a_fc == 0.0


def test_free_cooling_closed_if_it_would_humidify_the_room(strategy, snap):
    assert decide(strategy, snap(t_ext=10.0, rh_in=57.0, rh_ext=62.0)).a_fc == 0.0


def _with_dampers(s, a_fc):
    from dataclasses import replace
    return replace(s, outdoor=replace(s.outdoor, a_fc=a_fc))


def test_damper_humidity_rule_has_hysteresis(strategy, snap):
    """Anti-chattering: RH_in = 54 with humid outdoor air.
    Dampers OPEN → stay open (54 < 55); dampers CLOSED → stay closed (54 > 55 - 2)."""
    s = snap(t_ext=10.0, rh_in=54.0, rh_ext=62.0)
    assert decide(strategy, _with_dampers(s, 1.0)).a_fc > 0
    assert decide(strategy, _with_dampers(s, 0.0)).a_fc == 0.0
    # once RH_in is back below 53, closed dampers reopen
    assert decide(strategy, _with_dampers(snap(t_ext=10.0, rh_in=52.5, rh_ext=62.0), 0.0)).a_fc > 0


def test_small_damper_adjustments_are_ignored(strategy, controller, snap):
    fc = controller.reactive.free_cooling
    mid_dt = (fc.min_delta_t + fc.full_delta_t) / 2           # → proportional target 0.5
    s = snap(t_in=(25, 25, 25), t_ext=25 - mid_dt)
    assert decide(strategy, _with_dampers(s, 0.55)).a_fc == 0.55   # |0.5-0.55| < 0.1 → keep
    assert decide(strategy, _with_dampers(s, 0.75)).a_fc == pytest.approx(0.5, abs=0.01)  # big → apply
    assert decide(strategy, _with_dampers(snap(t_ext=10.0), 0.95)).a_fc == 1.0  # full opening always


def test_damper_hysteresis_on_the_dry_side(strategy, snap):
    s = snap(t_ext=10.0, rh_in=41.0, rh_ext=32.0)
    assert decide(strategy, _with_dampers(s, 1.0)).a_fc > 0      # open: 41 > 40 → stays open
    assert decide(strategy, _with_dampers(s, 0.0)).a_fc == 0.0   # closed: 41 < 40 + 2 → stays closed


# --- humidity hysteresis (Spec §4.1) ----------------------------------------
def test_deadband_keeps_humidity_actuators_off(strategy, snap):
    u = decide(strategy, snap(rh_in=47.0))
    assert (u.u_hum, u.u_dehum) == (0.0, 0.0)


def test_humidifier_hysteresis(strategy, snap):
    assert decide(strategy, snap(rh_in=38.0)).u_hum == 0.0          # 37 < RH < 40, was off: stays off
    assert decide(strategy, snap(rh_in=36.0)).u_hum == 0.5          # below 37: switches on
    assert decide(strategy, snap(rh_in=38.5, u_hum=0.5)).u_hum == 0.5  # was on: stays on until 40
    assert decide(strategy, snap(rh_in=40.5, u_hum=0.5)).u_hum == 0.0  # back in dead band: off


def test_dehumidifier_hysteresis(strategy, snap):
    assert decide(strategy, snap(rh_in=57.0)).u_dehum == 0.0
    assert decide(strategy, snap(rh_in=59.0)).u_dehum == 0.5
    assert decide(strategy, snap(rh_in=56.0, u_dehum=0.5)).u_dehum == 0.5
    assert decide(strategy, snap(rh_in=54.5, u_dehum=0.5)).u_dehum == 0.0


def test_strong_level_near_critical_limits(strategy, snap):
    assert decide(strategy, snap(rh_in=25.0)).u_hum == 1.0
    assert decide(strategy, snap(rh_in=75.0)).u_dehum == 1.0


# --- routing ----------------------------------------------------------------
def test_weights_sum_to_one_and_follow_capacity(strategy, snap, params):
    u = decide(strategy, snap(t_in=(25.0, 25.0, 25.0), weights=(0.0, 0.0, 0.0)))
    assert sum(u.weights) == pytest.approx(1.0)
    expected = [m / sum(params.mu) for m in params.mu]  # same margin -> proportional to capacity
    assert list(u.weights) == pytest.approx(expected, abs=0.002)


def test_hotter_rack_gets_less_load(strategy, snap):
    u = decide(strategy, snap(t_in=(25.0, 33.0, 25.0), weights=(0.0, 0.0, 0.0)))
    assert u.weights[1] < u.weights[0]


def test_reported_fan_failure_excludes_rack(strategy, snap):
    u = decide(strategy, snap(fan_ok=(1, 0, 1), weights=(0.0, 0.0, 0.0), lambda_in=50.0))
    assert u.weights[1] == 0.0 and sum(u.weights) == pytest.approx(1.0)


def test_suspect_fan_from_analysis_excludes_rack(strategy, snap):
    s = snap(weights=(0.0, 0.0, 0.0))
    u = decide(strategy, s, AnalysisResult(suspect_fans=frozenset({3})))
    assert u.weights[2] == 0.0


def test_small_weight_changes_are_ignored(strategy, snap):
    current = (0.333, 0.417, 0.25)
    u = decide(strategy, snap(t_in=(25.0, 25.2, 25.0), weights=current))
    assert u.weights == current


def test_all_racks_at_limit_still_serve_traffic(strategy, snap):
    u = decide(strategy, snap(t_in=(36.0, 36.0, 36.0), weights=(0.0, 0.0, 0.0)))
    assert sum(u.weights) == pytest.approx(1.0)


def test_rationale_is_explained(strategy, snap):
    d = strategy.decide(snap(t_ext=10.0), AnalysisResult())
    assert d.strategy == "reactive" and not d.emergency
    assert any("CRAC" in r for r in d.rationale) and any("FC" in r for r in d.rationale)


def test_unknown_strategy_rejected(controller, params):
    with pytest.raises(ValueError):
        build_strategy("magic", controller, params)


def test_healthy_fans_boosted_when_a_fan_is_suspect(strategy, snap):
    s = snap(t_in=(22.0, 22.0, 22.0), weights=(0.0, 0.0, 0.0), lambda_in=50.0)
    u = decide(strategy, s, AnalysisResult(suspect_fans=frozenset({2})))
    assert u.v_fan[0] == 0.8 and u.v_fan[2] == 0.8      # healthy racks: boosted from 0.4
    assert u.v_fan[1] == 0.4                             # failed rack: unchanged (no effect anyway)
    assert u.weights[1] == 0.0


# --- Hard Goal 1 vs Hard Goal 2: capacity-aware exclusion ----------------------
def test_failed_rack_excluded_when_healthy_racks_can_absorb(strategy, snap):
    # healthy capacity = 0.9 × (40 + 30) = 63 job/s >= λ = 60
    u = decide(strategy, snap(fan_ok=(1, 0, 1), weights=(0.0, 0.0, 0.0), lambda_in=60.0))
    assert u.weights[1] == 0.0


def test_excess_traffic_spills_onto_failed_rack_instead_of_being_dropped(strategy, snap, params):
    lam = 70.0
    u = decide(strategy, snap(fan_ok=(1, 0, 1), weights=(0.0, 0.0, 0.0), lambda_in=lam))
    assert u.weights[1] == pytest.approx((lam - 63.0) / lam, abs=0.002)        # 10 %
    # healthy racks filled exactly to 90 % of THEIR capacity (never beyond it)
    assert u.weights[0] * lam == pytest.approx(0.9 * params.mu[0], abs=0.15)
    assert u.weights[2] * lam == pytest.approx(0.9 * params.mu[2], abs=0.15)
    assert sum(u.weights) == pytest.approx(1.0)


def test_spill_shared_by_capacity_among_failed_racks(strategy, snap, params):
    # racks 2 and 3 failed: healthy = rack 1 only (0.9 × 40 = 36 job/s), λ = 80
    u = decide(strategy, snap(fan_ok=(1, 0, 0), weights=(0.0, 0.0, 0.0), lambda_in=80.0))
    spill = (80.0 - 36.0) / 80.0
    assert u.weights[0] == pytest.approx(1 - spill, abs=0.002)
    assert u.weights[1] / u.weights[2] == pytest.approx(params.mu[1] / params.mu[2], rel=0.02)
