# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: il collante MQTT (ogni tick pubblica 7 telemetrie + orologio; i comandi arrivano allo
# Slave giusto; JSON malformato non blocca nulla) e la lettura delle variabili d'ambiente.
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Runner (MQTT glue) and environment configuration."""

from __future__ import annotations

import json

import pytest

from thermoshift_core import topics

from sim_datacenter.config import SimConfig


def test_tick_publishes_one_message_per_slave_then_clock(runner, bus):
    runner.tick()
    published = [t for t, _ in bus.messages]
    assert published == [
        topics.TELEMETRY_LOADBALANCER,
        topics.telemetry_rack(1), topics.telemetry_rack(2), topics.telemetry_rack(3),
        topics.TELEMETRY_CRAC, topics.TELEMETRY_FREECOOLING, topics.TELEMETRY_FACILITY,
        topics.SIM_CLOCK,
    ]
    assert all(json.loads(p)["run_id"] == "test-run" for _, p in bus.messages)


def test_command_topics(runner):
    assert set(runner.command_topics) == {
        topics.COMMANDS_LOADBALANCER, topics.COMMANDS_CRAC, topics.COMMANDS_FREECOOLING,
        topics.commands_rack(1), topics.commands_rack(2), topics.commands_rack(3),
    }


def test_message_routed_to_owning_slave(runner, plant):
    res = runner.handle_message(topics.COMMANDS_CRAC, b'{"p_comp": 1.0}')
    assert res.status == "ack"
    assert plant.control.p_comp == 1.0


def test_malformed_json_does_not_crash(runner):
    res = runner.handle_message(topics.COMMANDS_CRAC, b"{not json")
    assert res.status == "rejected"
    assert runner.malformed_messages == 1


def test_unexpected_topic_is_ignored(runner):
    assert runner.handle_message("thermoshift/commands/unknown", b"{}") is None


def test_summary_line(runner):
    line = runner.summary(runner.tick())
    assert "T_in=" in line and "PUE=" in line


# --- config -----------------------------------------------------------------
def test_config_defaults():
    cfg = SimConfig.from_env({})
    assert cfg.speedup == 1.0 and cfg.run_id == "dev"
    assert cfg.disturbances.lambda_in == 70.0


def test_config_from_env():
    cfg = SimConfig.from_env({"RUN_ID": "bench-1", "SIM_SPEEDUP": "20", "SIM_T_EXT": "31.5"})
    assert (cfg.run_id, cfg.speedup, cfg.disturbances.t_ext) == ("bench-1", 20.0, 31.5)


@pytest.mark.parametrize("env", [{"SIM_SPEEDUP": "0"}, {"SIM_SPEEDUP": "fast"}, {"SIM_RH_EXT": "120"}])
def test_config_rejects_invalid_values(env):
    with pytest.raises(ValueError):
        SimConfig.from_env(env)
