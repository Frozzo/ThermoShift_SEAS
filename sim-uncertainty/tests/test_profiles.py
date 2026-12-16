# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: i segnali dei disturbi. Il ciclo giornaliero ha il massimo all'ora giusta, i gradini e
# le rampe arrivano al valore previsto, il rumore e' riproducibile con lo stesso seed, i limiti sono
# rispettati.
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Signal profiles: daily cycle, steps, noise reproducibility, clipping."""

from __future__ import annotations

import numpy as np
import pytest

from sim_uncertainty.profiles import SignalGenerator, SignalProfile, StepChange


def test_daily_cycle_peaks_at_peak_hour():
    p = SignalProfile(mean=16.0, amplitude=5.0, peak_hour=15.0)
    # start at 08:00 → 15:00 is 7 h later, 03:00 is 19 h later
    assert p.deterministic(7 * 3600, start_hour=8.0) == pytest.approx(21.0)
    assert p.deterministic(19 * 3600, start_hour=8.0) == pytest.approx(11.0)


def test_daily_cycle_is_periodic():
    p = SignalProfile(mean=55.0, amplitude=12.0, peak_hour=4.0)
    for t in (0.0, 1234.0, 50_000.0):
        assert p.deterministic(t, 8.0) == pytest.approx(p.deterministic(t + 86400, 8.0))


def test_step_change_with_ramp():
    s = StepChange(at_s=100.0, delta=30.0, ramp_s=60.0)
    assert s.value(99.0) == 0.0
    assert s.value(130.0) == pytest.approx(15.0)
    assert s.value(500.0) == pytest.approx(30.0)
    assert StepChange(at_s=100.0, delta=-5.0).value(100.0) == -5.0


def test_same_seed_same_values_different_seed_different_values():
    p = SignalProfile(mean=70.0, noise_std=2.0, drift_std=4.0)
    a = [SignalGenerator(p, seed=42, stream=3, start_hour=8).value(5.0 * k, k) for k in range(200)]
    b = [SignalGenerator(p, seed=42, stream=3, start_hour=8).value(5.0 * k, k) for k in range(200)]
    c = [SignalGenerator(p, seed=7, stream=3, start_hour=8).value(5.0 * k, k) for k in range(200)]
    assert a == b
    assert a != c


def test_noise_does_not_depend_on_evaluation_order():
    """value(t, k) is a pure function: a restarted injector reproduces the same sample."""
    p = SignalProfile(mean=70.0, noise_std=2.0, drift_std=4.0)
    g = SignalGenerator(p, seed=1, stream=3, start_hour=0)
    forward = [g.value(5.0 * k, k) for k in range(50)]
    backward = [g.value(5.0 * k, k) for k in reversed(range(50))][::-1]
    assert forward == backward


def test_noise_statistics():
    p = SignalProfile(mean=0.0, noise_std=2.0)
    g = SignalGenerator(p, seed=3, stream=1, start_hour=0)
    x = np.array([g.value(0.0, k) for k in range(5000)])
    assert abs(x.mean()) < 0.15
    assert x.std() == pytest.approx(2.0, rel=0.08)


def test_drift_is_smooth_and_has_requested_spread():
    p = SignalProfile(mean=0.0, drift_std=4.0)
    g = SignalGenerator(p, seed=11, stream=2, start_hour=0)
    t = np.arange(0, 7 * 86400, 60.0)
    x = np.array([g.drift(v) for v in t])
    # smooth: consecutive 1-minute samples are almost perfectly correlated (white noise ≈ 0)
    lag1 = np.corrcoef(x[:-1], x[1:])[0, 1]
    assert lag1 > 0.98
    # analytic Lipschitz bound: |dx/dt| <= Σ a·2π/T_i  (a = per-component amplitude)
    bound = np.sum(g._drift_amp * 2 * np.pi / g._drift_periods) * 60.0
    assert np.max(np.abs(np.diff(x))) <= bound + 1e-9
    assert 2.0 < x.std() < 6.0


def test_clipping():
    p = SignalProfile(mean=95.0, noise_std=20.0, min_value=0.0, max_value=100.0)
    g = SignalGenerator(p, seed=5, stream=2, start_hour=0)
    values = [g.value(0.0, k) for k in range(500)]
    assert min(values) >= 0.0 and max(values) <= 100.0


@pytest.mark.parametrize("kwargs", [{"period_s": 0}, {"noise_std": -1}, {"min_value": 5, "max_value": 1}])
def test_invalid_profiles_rejected(kwargs):
    with pytest.raises(ValueError):
        SignalProfile(mean=0.0, **kwargs)
