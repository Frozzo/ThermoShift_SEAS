# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: il modello dei consumi. Totali coerenti (IT + raffreddamento = totale), server inattivi
# alla potenza minima, potenza delle ventole cubica nella velocita', ventola guasta a consumo zero,
# potenza massima entro la targa della sala.
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Power model and PUE tests (Spec §1.3)."""

from __future__ import annotations

import numpy as np
import pytest

from thermoshift_core.power import compute_power


def _power(params, **overrides):
    args = dict(
        util=np.full(3, 0.5), f_cpu=np.ones(3), v_fan=np.full(3, 0.5), fan_ok=np.ones(3),
        p_comp=0.5, v_crac=0.5, u_hum_eff=0.0, u_dehum_eff=0.0, a_fc=0.0,
    )
    args.update(overrides)
    return compute_power(params=params, **args)


def test_totals_are_consistent(params):
    p = _power(params, u_hum_eff=0.3, a_fc=0.4)
    assert float(p.p_it) == pytest.approx(float(np.sum(p.p_srv)))
    expected_cool = (np.sum(p.p_fan) + p.p_comp + p.p_cfan + p.p_hum + p.p_dehum + p.p_fc)
    assert float(p.p_cool) == pytest.approx(float(expected_cool))
    assert float(p.p_tot) == pytest.approx(float(p.p_it + p.p_cool))
    assert float(p.pue) == pytest.approx(float(p.p_tot / p.p_it))
    assert float(p.pue) > 1.0


def test_idle_servers_consume_idle_power(params):
    p = _power(params, util=np.zeros(3))
    np.testing.assert_allclose(p.p_srv, params.p_idle)


def test_fan_power_follows_cubic_law(params):
    half = _power(params, v_fan=np.full(3, 0.5))
    full = _power(params, v_fan=np.ones(3))
    np.testing.assert_allclose(half.p_fan, full.p_fan / 8)


def test_failed_fan_consumes_nothing(params):
    p = _power(params, fan_ok=np.array([1.0, 0.0, 1.0]))
    assert p.p_fan[1] == 0.0


def test_maximum_power_does_not_exceed_nameplate(params):
    """All actuators at 100 % (hum OR dehum, never both) stays within P_max."""
    p = _power(params, util=np.ones(3), v_fan=np.ones(3), p_comp=1.0, v_crac=1.0,
               u_dehum_eff=1.0, a_fc=1.0)
    assert float(p.p_tot) <= params.p_max + 1e-9
