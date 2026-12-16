# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: l'impianto. Il tempo avanza di dt a ogni tick, la fotografia di un passo e' coerente
# (stato, comandi e disturbi dello stesso passo), i comandi fuori scala vengono corretti.
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Plant: time advancement, snapshot consistency, control updates."""

from __future__ import annotations

import pytest

from thermoshift_core import Disturbances


def test_tick_advances_simulated_time(plant, params):
    first, second, third = plant.tick(), plant.tick(), plant.tick()
    assert (first.k, second.k, third.k) == (0, 1, 2)
    assert first.sim_time == 0.0
    assert third.sim_time == pytest.approx(2 * params.dt)


def test_snapshot_reports_state_of_its_own_step(plant):
    """The snapshot of step k carries T_in(k), not T_in(k+1)."""
    before = plant.state
    snap = plant.tick()
    assert snap.state == before
    assert plant.state != before  # the plant moved on to k+1


def test_command_takes_effect_from_next_tick(plant):
    plant.tick()
    plant.update_control(p_comp=1.0, v_crac=1.0)
    snap = plant.tick()
    assert snap.control.p_comp == 1.0 and snap.control.v_crac == 1.0


def test_max_cooling_lowers_temperatures(plant):
    plant.update_control(p_comp=1.0, v_crac=1.0, v_fan=(1.0, 1.0, 1.0))
    start = plant.state.t_in
    for _ in range(60):
        plant.tick()
    assert all(t1 < t0 for t1, t0 in zip(plant.state.t_in, start))


def test_update_control_reports_adjusted_fields(plant):
    upd = plant.update_control(p_comp=7.0, v_crac=0.5)
    assert upd.control.p_comp == 1.0
    assert upd.adjusted == ("p_comp",)


def test_update_control_rejects_unknown_fields(plant):
    with pytest.raises(ValueError):
        plant.update_control(turbo=1.0)


def test_disturbances_and_fan_fault_are_applied(plant):
    plant.set_disturbances(Disturbances(lambda_in=10.0, t_ext=35.0, rh_ext=80.0))
    plant.inject_fan_fault(2, "reported")
    snap = plant.tick()
    assert snap.disturbances.t_ext == 35.0
    assert snap.state.fan_ok == (1, 0, 1)
    assert snap.fan_ok_reported == (1, 0, 1)
    assert float(snap.obs.fan_rpm[1]) == 0.0


def test_dropped_jobs_accumulate(plant):
    plant.update_control(weights=(1.0, 0.0, 0.0), f_cpu=(0.1, 1.0, 1.0))
    plant.set_disturbances(Disturbances(lambda_in=200.0, t_ext=20.0, rh_ext=50.0))
    totals = [plant.tick().dropped_total[0] for _ in range(50)]
    assert totals[-1] > 0
    assert totals == sorted(totals)  # monotonic non-decreasing
