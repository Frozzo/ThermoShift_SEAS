# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: modelli dei dati (correzione dei comandi fuori scala, quote che sommano a 1),
# validazione di physics.yaml (valori impossibili rifiutati), nomi dei topic, codifica JSON.
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Data model, parameter validation, topics and messaging tests."""

from __future__ import annotations

import numpy as np
import pytest

from thermoshift_core import ControlVector, Disturbances, PlantState, topics
from thermoshift_core.messaging import create_client, decode, encode
from thermoshift_core.params import PhysicsParams


# --- ControlVector ----------------------------------------------------------
def test_sanitized_clips_and_normalizes():
    u = ControlVector(weights=(2.0, 1.0, 1.0), f_cpu=(0.0, 1.5, 0.5), v_fan=(-1, 0.5, 2),
                      p_comp=7.0, v_crac=-3.0, u_hum=0.0, u_dehum=0.0, a_fc=1.2).sanitized()
    assert sum(u.weights) == pytest.approx(1.0)
    assert u.weights == pytest.approx((0.5, 0.25, 0.25))  # proportions preserved
    assert u.f_cpu == pytest.approx((0.1, 1.0, 0.5))
    assert u.v_fan == pytest.approx((0.0, 0.5, 1.0))
    assert (u.p_comp, u.v_crac, u.a_fc) == (1.0, 0.0, 1.0)


def test_sanitized_zero_weights_become_uniform():
    u = ControlVector(weights=(0, 0, 0)).sanitized()
    assert u.weights == pytest.approx((1 / 3, 1 / 3, 1 / 3))


def test_sanitized_never_humidifies_and_dehumidifies_together():
    u = ControlVector(u_hum=0.3, u_dehum=0.8).sanitized()
    assert (u.u_hum, u.u_dehum) == (0.0, 0.8)


def test_wrong_vector_length_is_rejected():
    with pytest.raises(ValueError):
        ControlVector(f_cpu=(1.0, 1.0))


def test_negative_arrival_rate_is_rejected():
    with pytest.raises(ValueError):
        Disturbances(lambda_in=-1.0, t_ext=20.0, rh_ext=50.0)


def test_plant_state_roundtrip():
    s = PlantState(t_in=(24.1, 25.2, 23.3), queue=(1.0, 0.0, 3.0), fan_ok=(1, 0, 1), rh_in=46.0)
    assert PlantState.from_arrays(s.to_arrays()) == s


# --- PhysicsParams validation -----------------------------------------------
def test_config_file_loads(params):
    assert params.tau.shape == (3,)
    assert params.rh_band_low == 40.0 and params.rh_band_high == 55.0
    assert params.p_max > 0
    with pytest.raises(ValueError):
        params.tau[0] = 1.0  # read-only arrays


def test_unstable_timestep_is_rejected(config):
    config["simulation"]["dt"] = 200.0
    with pytest.raises(ValueError, match="unstable"):
        PhysicsParams.from_dict(config)


def test_wrong_rack_count_is_rejected(config):
    config["racks"] = config["racks"][:2]
    with pytest.raises(ValueError):
        PhysicsParams.from_dict(config)


def test_negative_coefficient_is_rejected(config):
    config["crac"]["gamma"] = -0.1
    with pytest.raises(ValueError):
        PhysicsParams.from_dict(config)


def test_missing_parameter_is_reported(config):
    del config["crac"]["t_supply"]
    with pytest.raises(ValueError, match="t_supply"):
        PhysicsParams.from_dict(config)


def test_peak_below_idle_is_rejected(config):
    config["racks"][0]["p_peak"] = 0.5
    with pytest.raises(ValueError):
        PhysicsParams.from_dict(config)


# --- topics -----------------------------------------------------------------
def test_topic_names():
    assert topics.telemetry_rack(2) == "thermoshift/telemetry/rack/2"
    assert topics.commands_rack(3) == "thermoshift/commands/rack/3"
    with pytest.raises(ValueError):
        topics.telemetry_rack(4)


# --- messaging --------------------------------------------------------------
def test_encode_decode_numpy_payload():
    payload = {"t_in": np.float64(24.5), "fan_ok": np.int64(1), "v": np.array([0.1, 0.2]), "w": (1, 2)}
    assert decode(encode(payload)) == {"t_in": 24.5, "fan_ok": 1, "v": [0.1, 0.2], "w": [1, 2]}


def test_decode_rejects_non_object():
    with pytest.raises(ValueError):
        decode(b"[1, 2, 3]")


def test_create_client_does_not_connect():
    client = create_client("unit-test")
    assert client is not None
