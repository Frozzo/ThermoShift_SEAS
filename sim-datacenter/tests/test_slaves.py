# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: gli Slave. Le sonde pubblicano tutti i campi attesi; gli effettori accettano i comandi
# validi e rifiutano quelli malformati (campi sconosciuti, testo al posto di numeri, vettori sbagliati).
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Slaves: Probe payloads and Effector validation (Spec §2.1)."""

from __future__ import annotations

import json

import pytest

from thermoshift_core.messaging import encode

EXPECTED_FIELDS = {
    "loadbalancer": {"lambda_in", "global_queue", "served_total", "jobs_dropped_total", "w_1", "w_2", "w_3"},
    "rack1": {"rack_id", "t_in", "t_out", "cpu_util", "queue_len", "fan_rpm", "fan_ok", "f_cpu",
              "v_fan", "arrivals", "served", "jobs_dropped_total", "server_kw", "fan_kw", "power_kw"},
    "crac": {"power_kw", "t_supply", "rh_in", "compressor_on", "p_comp", "v_crac", "u_hum",
             "u_dehum", "u_hum_eff", "u_dehum_eff"},
    "freecooling": {"t_ext", "rh_ext", "a_fc", "power_kw"},
    "facility": {"p_it_kw", "p_cool_kw", "p_tot_kw", "pue"},
}


# --- Probe ------------------------------------------------------------------
def test_seven_touchpoints(slaves):
    assert set(slaves) == {"loadbalancer", "rack1", "rack2", "rack3", "crac", "freecooling", "facility"}


@pytest.mark.parametrize("name", list(EXPECTED_FIELDS))
def test_telemetry_fields(slaves, plant, name):
    payload = slaves[name].telemetry(plant.tick(), "run-x")
    assert EXPECTED_FIELDS[name] <= set(payload)
    assert payload["run_id"] == "run-x" and payload["resource"] == slaves[name].resource
    assert "sim_time" in payload and "step" in payload


def test_telemetry_is_flat_json(slaves, plant):
    """Flat payloads (no lists/objects) are required by the Telegraf json_v2 parser."""
    snap = plant.tick()
    for slave in slaves.values():
        decoded = json.loads(encode(slave.telemetry(snap, "r")))
        assert all(isinstance(v, (int, float, str)) for v in decoded.values()), slave.name


def test_rack_telemetry_matches_plant(slaves, plant):
    snap = plant.tick()
    payload = slaves["rack2"].telemetry(snap, "r")
    assert payload["rack_id"] == 2
    assert payload["t_in"] == pytest.approx(snap.state.t_in[1], abs=1e-3)
    assert payload["power_kw"] == pytest.approx(payload["server_kw"] + payload["fan_kw"], abs=1e-3)


def test_facility_meter_is_probe_only(slaves):
    assert slaves["facility"].command_topic is None
    assert slaves["facility"].handle_command({"pue": 1.0}).status == "rejected"


# --- Effector ---------------------------------------------------------------
def test_crac_command_applied(slaves, plant):
    res = slaves["crac"].handle_command({"p_comp": 0.9, "v_crac": 0.8})
    assert res.status == "ack" and res.adjusted == ()
    assert (plant.control.p_comp, plant.control.v_crac) == (0.9, 0.8)
    assert slaves["crac"].cmd_accepted == 1


def test_out_of_range_value_is_clamped_and_reported(slaves, plant):
    res = slaves["crac"].handle_command({"p_comp": 7})
    assert res.status == "ack" and res.adjusted == ("p_comp",)
    assert plant.control.p_comp == 1.0
    assert slaves["crac"].cmd_adjusted == 1


@pytest.mark.parametrize("payload", [
    {},                               # no command field
    {"p_comp": "high"},               # not a number
    {"p_comp": True},                 # bool is not a number
    {"p_comp": float("nan")},         # not finite
    {"p_comp": 0.5, "turbo": 1},      # unknown field
])
def test_malformed_crac_commands_are_rejected(slaves, plant, payload):
    before = plant.control
    res = slaves["crac"].handle_command(payload)
    assert res.status == "rejected" and res.error
    assert plant.control == before          # nothing applied
    assert slaves["crac"].cmd_rejected == 1


def test_metadata_fields_are_accepted(slaves):
    res = slaves["freecooling"].handle_command({"a_fc": 0.4, "run_id": "r", "source": "master-ap", "seq": 3})
    assert res.status == "ack"


def test_humidifier_latest_command_wins(slaves, plant):
    slaves["crac"].handle_command({"u_dehum": 0.8})
    slaves["crac"].handle_command({"u_hum": 0.3})  # weaker, but more recent
    assert (plant.control.u_hum, plant.control.u_dehum) == (0.3, 0.0)


def test_rack_command_changes_only_its_rack(slaves, plant):
    res = slaves["rack2"].handle_command({"f_cpu": 0.6, "v_fan": 0.9})
    assert res.status == "ack"
    assert plant.control.f_cpu == pytest.approx((1.0, 0.6, 1.0))
    assert plant.control.v_fan == pytest.approx((0.5, 0.9, 0.5))


def test_rack_f_cpu_lower_bound(slaves, plant, params):
    res = slaves["rack1"].handle_command({"f_cpu": 0.0})
    assert res.adjusted == ("f_cpu",)
    assert plant.control.f_cpu[0] == params.f_cpu_min


def test_routing_weights_normalized(slaves, plant):
    res = slaves["loadbalancer"].handle_command({"weights": [2, 1, 1]})
    assert res.status == "ack" and res.adjusted == ("weights",)
    assert plant.control.weights == pytest.approx((0.5, 0.25, 0.25))


@pytest.mark.parametrize("weights", [[1, 1], "1,1,1", [1, "a", 1]])
def test_bad_routing_weights_rejected(slaves, weights):
    assert slaves["loadbalancer"].handle_command({"weights": weights}).status == "rejected"


def test_free_cooling_damper(slaves, plant):
    slaves["freecooling"].handle_command({"a_fc": 0.75})
    assert plant.control.a_fc == 0.75
