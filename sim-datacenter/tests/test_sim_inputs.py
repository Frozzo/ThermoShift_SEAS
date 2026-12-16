# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: gli ingressi da sim-uncertainty. Disturbi applicati dal passo successivo; guasto
# "reported" (la sonda dice fan_ok = 0) e "silent" (la sonda dice ancora 1 ma i giri vanno a zero);
# riparazione; messaggi non validi scartati senza modificare la sala.
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Simulation inputs from sim-uncertainty: disturbances, fan faults (P8), simulated clock."""

from __future__ import annotations

import json

import pytest

from thermoshift_core import topics


def _rack2(slaves, plant):
    return slaves["rack2"].telemetry(plant.tick(), "r")


# --- fault modes (P8) ---------------------------------------------------------
def test_silent_fault_hides_flag_but_stops_fan(plant, slaves):
    plant.inject_fan_fault(2, "silent")
    t = _rack2(slaves, plant)
    assert t["fan_ok"] == 1            # reported flag unchanged...
    assert t["fan_rpm"] == 0.0         # ...but the fan is not spinning
    assert plant.state.fan_ok[1] == 0  # physical integrity used by the thermal equation


def test_reported_fault_shows_flag(plant, slaves):
    plant.inject_fan_fault(2, "reported")
    t = _rack2(slaves, plant)
    assert (t["fan_ok"], t["fan_rpm"]) == (0, 0.0)


def test_repair_restores_fan_and_flag(plant, slaves):
    plant.inject_fan_fault(2, "silent")
    plant.tick()
    plant.repair_fan(2)
    t = _rack2(slaves, plant)
    assert t["fan_ok"] == 1 and t["fan_rpm"] > 0


def test_silent_and_reported_faults_have_same_physics(params):
    """The two modes differ only in what the probe reports, not in the thermal behaviour."""
    from thermoshift_core import ControlVector, Disturbances, PlantState
    from sim_datacenter.plant import Plant

    def run(mode):
        p = Plant(params, PlantState(t_in=(24,) * 3, queue=(0,) * 3, fan_ok=(1,) * 3, rh_in=47),
                  ControlVector(), Disturbances(70, 20, 50))
        p.inject_fan_fault(2, mode)
        for _ in range(100):
            p.tick()
        return p.state.t_in

    assert run("silent") == run("reported")


def test_unknown_fault_mode_rejected(plant):
    with pytest.raises(ValueError):
        plant.inject_fan_fault(2, "loud")


# --- runner: messages from sim-uncertainty ------------------------------------
def test_runner_subscribes_to_sim_inputs(runner):
    assert topics.SIM_DISTURBANCES in runner.subscriptions
    assert topics.SIM_FAULTS in runner.subscriptions
    assert topics.SIM_CLOCK not in runner.subscriptions  # published, not consumed


def test_tick_publishes_clock(runner, bus, params):
    runner.tick()
    runner.tick()
    clocks = [json.loads(p) for t, p in bus.messages if t == topics.SIM_CLOCK]
    assert [(c["step"], c["sim_time"], c["dt"]) for c in clocks] == [(0, 0.0, params.dt), (1, params.dt, params.dt)]


def test_disturbances_message_applied(runner, plant):
    msg = b'{"run_id":"r","step":1,"sim_time":5.0,"lambda_in":95.5,"t_ext":31.0,"rh_ext":72.0}'
    assert runner.handle_message(topics.SIM_DISTURBANCES, msg)
    d = plant.disturbances
    assert (d.lambda_in, d.t_ext, d.rh_ext) == (95.5, 31.0, 72.0)


def test_fault_message_applied(runner, plant):
    runner.handle_message(topics.SIM_FAULTS, b'{"action":"fail","rack_id":3,"mode":"reported","sim_time":600}')
    assert plant.state.fan_ok == (1, 1, 0)
    runner.handle_message(topics.SIM_FAULTS, b'{"action":"repair","rack_id":3}')
    assert plant.state.fan_ok == (1, 1, 1)


@pytest.mark.parametrize("topic, payload", [
    (topics.SIM_DISTURBANCES, b'{"lambda_in":-1,"t_ext":20,"rh_ext":50}'),
    (topics.SIM_DISTURBANCES, b'{"lambda_in":70,"t_ext":20,"rh_ext":150}'),
    (topics.SIM_DISTURBANCES, b'{"lambda_in":70,"t_ext":"hot","rh_ext":50}'),
    (topics.SIM_DISTURBANCES, b'{"lambda_in":70,"rh_ext":50}'),
    (topics.SIM_FAULTS, b'{"action":"fail","rack_id":2}'),            # missing mode
    (topics.SIM_FAULTS, b'{"action":"fail","rack_id":9,"mode":"silent"}'),
    (topics.SIM_FAULTS, b'{"action":"melt","rack_id":2}'),
    (topics.SIM_FAULTS, b'not json'),
])
def test_invalid_sim_inputs_rejected(runner, plant, topic, payload):
    before_d, before_state = plant.disturbances, plant.state
    assert runner.handle_message(topic, payload) is None
    assert runner.sim_inputs_rejected == 1
    assert plant.disturbances == before_d and plant.state == before_state
