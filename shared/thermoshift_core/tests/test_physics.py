# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: che le equazioni fisiche si comportino come la fisica vera.
# Esempi: piu' carico -> piu' caldo; piu' ventola -> piu' fresco; ventola guasta -> si scalda;
# igrostato spento nella banda 40-55 %; calcolo di 1 sala e di N piani in parallelo danno lo stesso
# risultato; la calibrazione (guasto + pieno carico -> oltre 35 gradi) e' rispettata.
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Physical-property tests of the thermo-hygrometric dynamics (ROADMAP step 1.1)."""

from __future__ import annotations

from dataclasses import fields, replace

import numpy as np
import pytest

from thermoshift_core import ControlVector, Disturbances, PlantState, step
from thermoshift_core.models import ControlArrays, PlantArrays


def simulate(state: PlantState, control: ControlVector, dist: Disturbances, params, n_steps: int):
    """Run n_steps with constant inputs; return the list of (state, obs) per step."""
    s = state.to_arrays()
    u, d = control.to_arrays(), dist.to_arrays()
    trajectory = []
    for _ in range(n_steps):
        res = step(s, u, d, params)
        trajectory.append(res)
        s = res.next_state
    return trajectory


def test_equilibrium_without_load_and_actuators(params, idle_control, no_load):
    """Zero load, fans/CRAC off, dampers closed: nothing moves T_in or RH_in."""
    state = PlantState(t_in=(24.0, 26.0, 22.0), queue=(0, 0, 0), fan_ok=(1, 1, 1), rh_in=48.0)
    final = simulate(state, idle_control, no_load, params, 500)[-1].next_state
    np.testing.assert_allclose(final.t_in, state.t_in)
    assert float(final.rh_in) == pytest.approx(state.rh_in)


def test_more_load_heats_more(params, nominal_control, warm_state):
    s = warm_state.to_arrays()
    u = nominal_control.to_arrays()
    low = step(s, u, Disturbances(30.0, 15.0, 50.0).to_arrays(), params).next_state.t_in
    high = step(s, u, Disturbances(90.0, 15.0, 50.0).to_arrays(), params).next_state.t_in
    assert np.all(high > low)


def test_more_compressor_cools_more(params, nominal_control, warm_state):
    s = warm_state.to_arrays()
    d = Disturbances(60.0, 15.0, 50.0).to_arrays()
    weak = step(s, replace(nominal_control, p_comp=0.2).to_arrays(), d, params).next_state.t_in
    strong = step(s, replace(nominal_control, p_comp=1.0).to_arrays(), d, params).next_state.t_in
    assert np.all(strong < weak)


def test_free_cooling_converges_to_outdoor_air(params, idle_control):
    """Dampers fully open and nothing else: T_in → T_ext and RH_in → RH_ext."""
    state = PlantState(t_in=(30.0, 32.0, 28.0), queue=(0, 0, 0), fan_ok=(1, 1, 1), rh_in=50.0)
    dist = Disturbances(lambda_in=0.0, t_ext=12.0, rh_ext=70.0)
    final = simulate(state, replace(idle_control, a_fc=1.0), dist, params, 3000)[-1].next_state
    np.testing.assert_allclose(final.t_in, 12.0, atol=1e-3)
    assert float(final.rh_in) == pytest.approx(70.0, abs=1e-3)


def test_failed_fan_provides_no_cooling(params, nominal_control, warm_state):
    """F_ok = 0 cancels the beta term: same result as a stopped fan."""
    d = Disturbances(60.0, 15.0, 50.0).to_arrays()
    failed = replace(warm_state, fan_ok=(1, 0, 1)).to_arrays()
    stopped_ctrl = replace(nominal_control, v_fan=(0.6, 0.0, 0.6)).to_arrays()
    t_failed = step(failed, nominal_control.to_arrays(), d, params).next_state.t_in
    t_stopped = step(warm_state.to_arrays(), stopped_ctrl, d, params).next_state.t_in
    np.testing.assert_allclose(t_failed, t_stopped)


def test_failed_fan_reports_zero_rpm(params, nominal_control, warm_state):
    res = step(replace(warm_state, fan_ok=(1, 0, 1)).to_arrays(), nominal_control.to_arrays(),
               Disturbances(60.0, 15.0, 50.0).to_arrays(), params)
    assert res.obs.fan_rpm[1] == 0.0
    assert res.obs.fan_rpm[0] > 0.0 and res.obs.fan_rpm[2] > 0.0


def test_supply_temperature_is_a_floor(params, idle_control):
    """P1 + P9: with CRAC and fans at 100 % and no load, T_in converges to
    T_mandata and never goes below it."""
    full = replace(idle_control, v_fan=(1.0, 1.0, 1.0), p_comp=1.0, v_crac=1.0)
    state = PlantState(t_in=(34.0, 34.0, 34.0), queue=(0, 0, 0), fan_ok=(1, 1, 1), rh_in=47.0)
    traj = simulate(state, full, Disturbances(0.0, 30.0, 50.0), params, 3000)
    temps = np.array([r.next_state.t_in for r in traj])
    assert temps.min() >= params.t_supply - 1e-9
    np.testing.assert_allclose(temps[-1], params.t_supply, atol=1e-3)


def test_fan_alone_cannot_cool_below_supply(params, idle_control):
    """P9: an idle rack with only its fan running stops at T_mandata."""
    fans_only = replace(idle_control, v_fan=(1.0, 1.0, 1.0))
    state = PlantState(t_in=(30.0, 30.0, 30.0), queue=(0, 0, 0), fan_ok=(1, 1, 1), rh_in=47.0)
    traj = simulate(state, fans_only, Disturbances(0.0, 30.0, 50.0), params, 3000)
    temps = np.array([r.next_state.t_in for r in traj])
    assert temps.min() >= params.t_supply - 1e-9


@pytest.mark.parametrize("rh_in", [40.0, 47.5, 55.0])
def test_hygrostat_interlock_inside_deadband(params, idle_control, rh_in):
    """P2: inside [40, 55] hum/dehum have no effect and no power, whatever the command."""
    ctrl = replace(idle_control, u_hum=1.0, u_dehum=1.0)
    state = PlantState(t_in=(24.0, 24.0, 24.0), queue=(0, 0, 0), fan_ok=(1, 1, 1), rh_in=rh_in)
    res = step(state.to_arrays(), ctrl.to_arrays(), Disturbances(0.0, 20.0, 50.0).to_arrays(), params)
    assert float(res.next_state.rh_in) == pytest.approx(rh_in)
    assert float(res.obs.power.p_hum) == 0.0
    assert float(res.obs.power.p_dehum) == 0.0


def test_hygrostat_outside_deadband(params, idle_control):
    """Below the band the humidifier works and consumes proportionally to the command;
    above it the same holds for the dehumidifier."""
    dist = Disturbances(0.0, 20.0, 50.0).to_arrays()
    dry = PlantState(t_in=(24.0,) * 3, queue=(0, 0, 0), fan_ok=(1, 1, 1), rh_in=30.0)
    res = step(dry.to_arrays(), replace(idle_control, u_hum=0.5).to_arrays(), dist, params)
    assert float(res.next_state.rh_in) > 30.0
    assert float(res.obs.power.p_hum) == pytest.approx(0.5 * params.p_hum_max)

    humid = replace(dry, rh_in=65.0)
    res = step(humid.to_arrays(), replace(idle_control, u_dehum=0.25).to_arrays(), dist, params)
    assert float(res.next_state.rh_in) < 65.0
    assert float(res.obs.power.p_dehum) == pytest.approx(0.25 * params.p_dehum_max)


def test_humidity_is_clipped_to_physical_range(params, idle_control):
    state = PlantState(t_in=(24.0,) * 3, queue=(0, 0, 0), fan_ok=(1, 1, 1), rh_in=0.05)
    res = step(state.to_arrays(), replace(idle_control, a_fc=1.0).to_arrays(),
               Disturbances(0.0, 20.0, 0.0).to_arrays(), params)
    assert 0.0 <= float(res.next_state.rh_in) <= 100.0


def test_outlet_temperature_bounded_with_stopped_fan(params, nominal_control, warm_state):
    res = step(replace(warm_state, fan_ok=(0, 0, 0)).to_arrays(), nominal_control.to_arrays(),
               Disturbances(90.0, 15.0, 50.0).to_arrays(), params)
    assert np.all(res.obs.t_out <= params.t_out_max)
    assert np.all(res.obs.t_out >= np.asarray(warm_state.t_in))


def test_supply_reading_depends_on_compressor(params, nominal_control, warm_state):
    d = Disturbances(60.0, 15.0, 50.0).to_arrays()
    on = step(warm_state.to_arrays(), nominal_control.to_arrays(), d, params)
    off = step(warm_state.to_arrays(), replace(nominal_control, p_comp=0.0).to_arrays(), d, params)
    assert float(on.obs.t_supply) == params.t_supply
    assert float(off.obs.t_supply) == pytest.approx(np.mean(warm_state.t_in))


def test_vectorized_step_matches_scalar_steps(params, warm_state):
    """One batched call over N plans == N scalar calls (single source of truth for the Planner)."""
    rng = np.random.default_rng(42)
    n = 64
    w = rng.random((n, 3))
    plans = [
        ControlVector(
            weights=tuple(w[i] / w[i].sum()), f_cpu=tuple(rng.uniform(0.1, 1.0, 3)),
            v_fan=tuple(rng.random(3)), p_comp=rng.random(), v_crac=rng.random(),
            u_hum=rng.random(), u_dehum=0.0, a_fc=rng.random(),
        )
        for i in range(n)
    ]
    dist = Disturbances(75.0, 22.0, 35.0)  # dry air: humidifier interlock active
    state = replace(warm_state, rh_in=38.0, queue=(10.0, 0.0, 25.0))

    batched_ctrl = ControlArrays(
        **{f.name: np.stack([getattr(p.to_arrays(), f.name) for p in plans])
           for f in fields(ControlArrays)}
    )
    # the single state broadcasts against the N plans
    batched = step(state.to_arrays(), batched_ctrl, dist.to_arrays(), params)
    assert batched.next_state.t_in.shape == (n, 3)
    assert batched.next_state.rh_in.shape == (n,)

    for i, plan in enumerate(plans):
        single = step(state.to_arrays(), plan.to_arrays(), dist.to_arrays(), params)
        np.testing.assert_allclose(batched.next_state.t_in[i], single.next_state.t_in)
        np.testing.assert_allclose(batched.next_state.rh_in[i], single.next_state.rh_in)
        np.testing.assert_allclose(batched.next_state.queue[i], single.next_state.queue)
        np.testing.assert_allclose(batched.obs.power.p_tot[i], single.obs.power.p_tot)


def test_nominal_operating_point_is_sane(params, nominal_control):
    """Calibration check of config/physics.yaml: nominal load and cooling
    settle to a realistic operating point."""
    state = PlantState(t_in=(25.0, 25.0, 25.0), queue=(0, 0, 0), fan_ok=(1, 1, 1), rh_in=47.0)
    traj = simulate(state, nominal_control, Disturbances(70.0, 20.0, 50.0), params, 3000)
    final, obs = traj[-1].next_state, traj[-1].obs
    assert np.all((final.t_in > 20.0) & (final.t_in < 30.0)), final.t_in
    assert 1.1 < float(obs.power.pue) < 2.0, float(obs.power.pue)
    assert float(np.sum([r.obs.dropped for r in traj])) == 0.0


def test_fan_fault_at_full_load_is_dangerous(params):
    """Calibration check: on the dense rack 2, a failed fan at full load cannot be
    compensated by the CRAC alone (the controller must reduce load)."""
    ctrl = ControlVector(weights=(0.0, 1.0, 0.0), f_cpu=(1, 1, 1), v_fan=(1, 1, 1),
                         p_comp=1.0, v_crac=1.0)
    state = PlantState(t_in=(25.0,) * 3, queue=(0, 0, 0), fan_ok=(1, 0, 1), rh_in=47.0)
    final = simulate(state, ctrl, Disturbances(60.0, 20.0, 50.0), params, 3000)[-1].next_state
    assert final.t_in[1] >= 35.0


def test_step_does_not_mutate_inputs(params, nominal_control, warm_state):
    s = warm_state.to_arrays()
    before = PlantArrays(s.t_in.copy(), s.queue.copy(), s.fan_ok.copy(), s.rh_in.copy())
    step(s, nominal_control.to_arrays(), Disturbances(60.0, 15.0, 50.0).to_arrays(), params)
    np.testing.assert_array_equal(s.t_in, before.t_in)
    np.testing.assert_array_equal(s.queue, before.queue)
