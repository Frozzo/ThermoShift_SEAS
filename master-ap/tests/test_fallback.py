# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: il Fallback Safety-First. Entra in emergenza al primo allarme critico, esce solo dopo 3
# decisioni calme, rallenta la CPU solo se il modello fisico prevede che serva, e sceglie il livello piu' alto
# che tiene il rack sotto soglia.
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Safety-First fallback (Spec §5.1) and the SafeStrategy decorator."""

from __future__ import annotations

import pytest

from master_ap.analyze import Alert, AnalysisResult
from master_ap.plan import build_strategy
from master_ap.plan.fallback import SafeStrategy, SafetyFirstFallback

CALM = AnalysisResult()


def critical(kind="T_IN_HIGH", rack_id=2):
    return AnalysisResult(alerts=(Alert(kind, "critical", f"test {kind}", rack_id),))


@pytest.fixture
def safe(controller, params) -> SafeStrategy:
    return build_strategy("reactive", controller, params)


@pytest.fixture
def fallback(controller, params) -> SafetyFirstFallback:
    return SafetyFirstFallback(controller, params)


# --- decorator: enter / hold / exit ------------------------------------------
def test_no_alert_passes_through_the_inner_strategy(safe, controller, params, snap):
    s = snap()
    inner = build_strategy("reactive", controller, params, safe=False).decide(s, CALM)
    d = safe.decide(s, CALM)
    assert d == inner and not d.emergency


def test_critical_alert_triggers_emergency(safe, snap):
    d = safe.decide(snap(t_in=(24.0, 33.5, 24.0)), critical())
    assert d.emergency and safe.activations == 1
    u = d.control
    assert (u.p_comp, u.v_crac) == (1.0, 1.0)
    assert u.v_fan == (1.0, 1.0, 1.0)
    assert d.rationale[0].startswith("EMERGENCY")


def test_exit_only_after_calm_cycles(safe, controller, snap):
    s = snap(t_in=(24.0, 32.5, 24.0))
    safe.decide(s, critical())
    n = controller.fallback.exit_calm_cycles
    holds = [safe.decide(s, CALM).emergency for _ in range(n)]
    assert holds == [True] * (n - 1) + [False]
    assert not safe.active


def test_new_alert_during_hold_resets_the_counter(safe, controller, snap):
    s = snap()
    safe.decide(s, critical())
    safe.decide(s, CALM)
    safe.decide(s, critical())                    # alert again: counter back to 0
    n = controller.fallback.exit_calm_cycles
    assert all(safe.decide(s, CALM).emergency for _ in range(n - 1))
    assert safe.activations == 1                  # still the same emergency episode


def test_build_strategy_wraps_by_default(controller, params):
    assert isinstance(build_strategy("reactive", controller, params), SafeStrategy)
    assert build_strategy("reactive", controller, params).name == "reactive"


# --- emergency actions ---------------------------------------------------------
def test_dampers_open_only_with_favourable_outdoor_air(fallback, snap):
    base = build_inner_control(snap)
    cold = snap(t_in=(30.0, 33.5, 30.0), t_ext=12.0, rh_ext=50.0)
    hot = snap(t_in=(30.0, 33.5, 30.0), t_ext=36.0, rh_ext=50.0)
    humid = snap(t_in=(30.0, 33.5, 30.0), t_ext=12.0, rh_ext=90.0)
    assert fallback.apply(cold, critical(), base)[0].a_fc == 1.0
    assert fallback.apply(hot, critical(), base)[0].a_fc == 0.0
    assert fallback.apply(humid, critical(), base)[0].a_fc == 0.0


@pytest.mark.parametrize("rh_in, expected", [(22.0, (1.0, 0.0)), (78.0, (0.0, 1.0))])
def test_humidity_actuators_full_near_critical_limits(fallback, snap, rh_in, expected):
    s = snap(rh_in=rh_in)
    u, _ = fallback.apply(s, critical("RH_CRITICAL", None), build_inner_control(snap))
    assert (u.u_hum, u.u_dehum) == expected


def test_only_hot_racks_are_throttled_when_cooling_is_insufficient(fallback, snap):
    # rack 2: failed fan, hot outdoor air (dampers closed), heavy load routed to it
    s = snap(t_in=(24.0, 34.5, 24.0), fan_ok=(1, 0, 1), t_ext=36.0, lambda_in=110.0)
    u, why = fallback.apply(s, critical(), build_inner_control(snap, weights=(0.2, 0.6, 0.2)))
    assert u.f_cpu[0] == 1.0 and u.f_cpu[2] == 1.0
    assert u.f_cpu[1] < 1.0
    assert any("rack 2 f_cpu" in w for w in why)


def test_no_needless_throttling_when_emergency_cooling_suffices(fallback, snap):
    """34.5 °C but healthy fan and cold outdoor air: the model predicts the rack drops below
    33 °C within the first step with CRAC + fans + dampers at 100 % → no slowdown."""
    s = snap(t_in=(24.0, 34.5, 24.0), t_ext=12.0)
    u, why = fallback.apply(s, critical(), build_inner_control(snap))
    assert u.f_cpu == (1.0, 1.0, 1.0)
    assert any("exceedance 0.00" in w for w in why)


def _chosen_vs_predicted(fallback, controller, s, analysis, base):
    from dataclasses import replace
    u, _ = fallback.apply(s, analysis, base)
    ctrl = replace(u, f_cpu=(1.0, 1.0, 1.0))  # same emergency actuators, throttling re-evaluated
    exceed = fallback.exceedance(fallback.predict(s, analysis, ctrl, [1]))[:, 1]
    return controller.fallback.throttle_levels.index(u.f_cpu[1]), exceed


def test_rack_below_alert_gets_highest_level_with_zero_exceedance(fallback, snap, controller):
    # 32.5 °C (within hot_margin of 33) heating hard: some levels would cross 33 °C, others not
    s = snap(t_in=(24.0, 32.5, 24.0), fan_ok=(1, 0, 1), lambda_in=110.0)
    k, exceed = _chosen_vs_predicted(fallback, controller, s, critical(), build_inner_control(snap, (0.2, 0.6, 0.2)))
    assert exceed[k] == 0.0
    assert k == 0 or exceed[k - 1] > 0.0          # the next higher level would exceed


def test_rack_above_alert_gets_minimum_exceedance(fallback, snap, controller):
    """Already above 33 °C: no level has zero exceedance → the one that minimizes it."""
    s = snap(t_in=(24.0, 34.5, 24.0), fan_ok=(1, 0, 1), lambda_in=110.0)
    k, exceed = _chosen_vs_predicted(fallback, controller, s, critical(), build_inner_control(snap, (0.2, 0.6, 0.2)))
    assert exceed.min() > 0.0
    assert exceed[k] == exceed.min()
    assert k > 0                                   # it does throttle (regression of the first version)


def test_prediction_is_monotonic_in_throttling(fallback, snap):
    s = snap(t_in=(24.0, 34.0, 24.0), fan_ok=(1, 0, 1), lambda_in=110.0)
    traj = fallback.predict(s, critical(), build_inner_control(snap, weights=(0.2, 0.6, 0.2)), [1])
    final = traj[:, -1, 1]
    assert list(final) == sorted(final, reverse=True)   # less frequency → cooler


def test_routing_weights_are_kept_from_the_inner_strategy(fallback, snap):
    base = build_inner_control(snap, weights=(0.5, 0.1, 0.4))
    u, _ = fallback.apply(snap(t_in=(24.0, 33.5, 24.0)), critical(), base)
    assert u.weights == (0.5, 0.1, 0.4)


def build_inner_control(snap, weights=(1 / 3, 1 / 3, 1 / 3)):
    from thermoshift_core import ControlVector
    return ControlVector(weights=weights, f_cpu=(1.0, 1.0, 1.0), v_fan=(0.6, 0.6, 0.6),
                         p_comp=0.5, v_crac=0.5, u_hum=0.0, u_dehum=0.0, a_fc=0.0)
