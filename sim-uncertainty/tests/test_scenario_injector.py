# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: lettura degli scenari YAML (anche quelli veri in config/scenarios: errori di battitura
# rifiutati) e comportamento dell'injector (a ogni battito d'orologio pubblica i disturbi del passo
# successivo; ogni guasto scatta una sola volta e all'istante giusto; ripartenza da zero gestita).
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Scenario loading/validation, injector behaviour and configuration."""

from __future__ import annotations

import copy
import json

import pytest
import yaml

from thermoshift_core import topics

from sim_uncertainty.config import UncertaintyConfig
from sim_uncertainty.injector import UncertaintyInjector
from sim_uncertainty.scenario import DisturbanceModel, load_scenario, scenario_from_dict


@pytest.fixture
def fan_fault_cfg(scenarios_dir) -> dict:
    return yaml.safe_load((scenarios_dir / "fan_fault.yaml").read_text(encoding="utf-8"))


# --- shipped scenarios ------------------------------------------------------
@pytest.mark.parametrize("name", ["baseline", "fan_fault", "stress_test"])
def test_shipped_scenarios_load(scenarios_dir, name):
    s = load_scenario(name, scenarios_dir)
    assert s.name == name
    d = DisturbanceModel(s).at(0.0, 0)
    assert d.lambda_in > 0 and 0 <= d.rh_ext <= 100


def test_baseline_stays_in_mild_band_for_a_day(scenarios_dir):
    """Spec §6.2: mild climate, stationary load."""
    model = DisturbanceModel(load_scenario("baseline", scenarios_dir))
    samples = [model.at(5.0 * k, k) for k in range(0, 17280, 12)]  # 24 h, one sample/min
    t = [d.t_ext for d in samples]
    rh = [d.rh_ext for d in samples]
    lam = [d.lambda_in for d in samples]
    assert 5 < min(t) and max(t) < 27
    assert 30 < min(rh) and max(rh) < 80
    assert 50 < min(lam) and max(lam) < 90


def test_fan_fault_events(scenarios_dir):
    s = load_scenario("fan_fault", scenarios_dir)
    assert [(e.at_s, e.rack_id, e.action, e.mode) for e in s.events] == [
        (600.0, 2, "fail", "silent"), (3600.0, 2, "repair", None)]


def test_seed_override(scenarios_dir):
    assert load_scenario("baseline", scenarios_dir, seed_override=99).seed == 99


# --- strict validation ------------------------------------------------------
@pytest.mark.parametrize("mutate, match", [
    (lambda c: c["weather"]["t_ext"].update(amplitde=3), "unknown keys"),          # typo
    (lambda c: c.update(wether={}), "unknown keys"),
    (lambda c: c["traffic"].pop("lambda_in"), "lambda_in"),
    (lambda c: c["events"][0].update(rack_id=4), "rack_id"),
    (lambda c: c["events"][0].update(mode="loud"), "mode"),
    (lambda c: c["events"][0].update(type="fan_explosion"), "type"),
    (lambda c: c["events"][1].update(mode="silent"), "unknown keys"),             # repair has no mode
    (lambda c: c.update(start_hour=25), "start_hour"),
])
def test_invalid_scenarios_rejected(fan_fault_cfg, mutate, match):
    cfg = copy.deepcopy(fan_fault_cfg)
    mutate(cfg)
    with pytest.raises(ValueError, match=match):
        scenario_from_dict(cfg)


# --- injector ---------------------------------------------------------------
def clock(step: int, dt: float = 5.0) -> dict:
    return {"run_id": "r", "step": step, "sim_time": step * dt, "dt": dt}


def test_clock_produces_disturbances_for_next_step(scenarios_dir, bus):
    s = load_scenario("baseline", scenarios_dir)
    inj = UncertaintyInjector(s, bus, run_id="r")
    inj.on_clock(clock(10))
    [msg] = bus.on(topics.SIM_DISTURBANCES)
    payload = json.loads(msg)
    assert payload["step"] == 11 and payload["sim_time"] == 55.0
    expected = DisturbanceModel(s).at(55.0, 11)
    assert payload["t_ext"] == pytest.approx(expected.t_ext, abs=1e-3)
    assert payload["run_id"] == "r" and payload["scenario"] == "baseline"


def test_fault_events_fire_once_at_the_right_time(scenarios_dir, bus):
    inj = UncertaintyInjector(load_scenario("fan_fault", scenarios_dir), bus, run_id="r")
    fired_at = {}
    for k in range(0, 800):                      # 4000 s simulated
        for ev in inj.on_clock(clock(k)):
            fired_at[ev.action] = (k + 1) * 5.0  # events apply to the next step
    assert fired_at == {"fail": 600.0, "repair": 3600.0}
    faults = [json.loads(p) for p in bus.on(topics.SIM_FAULTS)]
    assert [(f["action"], f.get("mode"), f["fan_failed"]) for f in faults] == [
        ("fail", "silent", 1), ("repair", None, 0)]


def test_simulator_restart_replays_events(scenarios_dir, bus):
    inj = UncertaintyInjector(load_scenario("fan_fault", scenarios_dir), bus, run_id="r")
    for k in range(130):
        inj.on_clock(clock(k))
    inj.on_clock(clock(0))                       # sim-datacenter restarted
    for k in range(1, 130):
        inj.on_clock(clock(k))
    assert len(bus.on(topics.SIM_FAULTS)) == 2   # the fault fired once per run


def test_malformed_clock_is_ignored(scenarios_dir, bus):
    inj = UncertaintyInjector(load_scenario("baseline", scenarios_dir), bus, run_id="r")
    assert inj.on_clock({"step": "x"}) == []
    assert bus.messages == []


def test_describe(scenarios_dir, bus):
    text = UncertaintyInjector(load_scenario("fan_fault", scenarios_dir), bus, "r").describe()
    assert "fan_fault" in text and "fail@600s rack2[silent]" in text


# --- config -----------------------------------------------------------------
def test_config_defaults_and_override():
    assert UncertaintyConfig.from_env({}).scenario == "baseline"
    assert UncertaintyConfig.from_env({}).seed is None
    cfg = UncertaintyConfig.from_env({"SCENARIO": "fan_fault", "SEED": "7", "RUN_ID": "x"})
    assert (cfg.scenario, cfg.seed, cfg.run_id) == ("fan_fault", 7, "x")
    with pytest.raises(ValueError):
        UncertaintyConfig.from_env({"SEED": "abc"})
