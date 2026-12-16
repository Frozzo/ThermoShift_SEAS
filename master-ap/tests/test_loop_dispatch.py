# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: il ciclo MAPE (una decisione ogni 15 s simulati, nessuna decisione con dati mancanti o
# vecchi, ripartenza se il tempo torna indietro), il dispatcher (invia solo i comandi cambiati, resync
# periodico) e la lettura di controller.yaml.
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""MAPE loop pacing on simulated time, dispatcher behaviour and configuration."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import yaml

from thermoshift_core import ControlVector, topics

from master_ap.analyze import Analyzer
from master_ap.config import ControllerConfig, MasterConfig
from master_ap.execute import CommandDispatcher, commands_for
from master_ap.knowledge import KnowledgeUnavailable
from master_ap.loop import MapeLoop
from master_ap.plan import build_strategy

REPO_ROOT = Path(__file__).resolve().parents[2]


class Bus:
    def __init__(self):
        self.messages = []

    def __call__(self, topic, payload):
        self.messages.append((topic, json.loads(payload)))

    def on(self, topic):
        return [p for t, p in self.messages if t == topic]

    def commands(self):
        return [(t, p) for t, p in self.messages if t.startswith("thermoshift/commands/")]


class FakeReader:
    """Returns the queued snapshots (or raises the queued exceptions) in order."""

    def __init__(self, items):
        self.items = list(items)

    def snapshot(self):
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make_loop(controller, params, reader, bus):
    return MapeLoop(reader, Analyzer(controller, params), build_strategy("reactive", controller, params),
                    CommandDispatcher(bus, "r"), bus, controller, "r")


# --- loop -------------------------------------------------------------------
def test_decides_once_per_control_period(controller, params, snap):
    period = controller.timing.period_s
    times = [0.0, 5.0, 10.0, period, period + 5.0, 2 * period]
    bus = Bus()
    loop = make_loop(controller, params, FakeReader([snap(sim_time=t) for t in times]), bus)
    decided = [loop.run_once() is not None for _ in times]
    assert decided == [True, False, False, True, False, True]
    assert [p["cycle"] for p in bus.on(topics.ADAPTATION_PLAN)] == [0, 1, 2]


def test_first_decision_sends_every_command(controller, params, snap):
    bus = Bus()
    make_loop(controller, params, FakeReader([snap()]), bus).run_once()
    assert len(bus.commands()) == 6  # LB + 3 racks + CRAC + FC


def test_unchanged_decision_sends_nothing(controller, params, snap):
    period = controller.timing.period_s
    bus = Bus()
    loop = make_loop(controller, params, FakeReader([snap(sim_time=0.0), snap(sim_time=period)]), bus)
    loop.run_once()
    n = len(bus.commands())
    loop.run_once()
    assert len(bus.commands()) == n
    assert bus.on(topics.ADAPTATION_PLAN)[-1]["n_commands"] == 0


def test_stale_or_missing_knowledge_means_no_decision(controller, params, snap):
    bus = Bus()
    stale = snap(age_s=controller.timing.stale_after_s + 1)
    loop = make_loop(controller, params, FakeReader([KnowledgeUnavailable("down"), stale]), bus)
    assert loop.run_once() is None and loop.run_once() is None
    assert bus.messages == []
    assert loop.skipped == {"unavailable": 1, "stale": 1}


def test_simulation_restart_resets_the_loop(controller, params, snap):
    bus = Bus()
    loop = make_loop(controller, params, FakeReader([snap(sim_time=900.0), snap(sim_time=5.0)]), bus)
    loop.run_once()
    assert loop.run_once() is not None  # time went back: new run, decide immediately
    assert loop.cycle == 1


def test_adaptation_record_content(controller, params, snap):
    bus = Bus()
    make_loop(controller, params, FakeReader([snap(t_ext=10.0)]), bus).run_once()
    [rec] = bus.on(topics.ADAPTATION_PLAN)
    assert rec["strategy"] == "reactive" and rec["emergency"] == 0 and rec["run_id"] == "r"
    assert {"p_comp", "a_fc", "w_1", "f_cpu_3", "v_fan_2", "decision_ms", "rationale"} <= set(rec)
    assert all(not isinstance(v, (list, dict)) for v in rec.values())  # flat for Telegraf


def test_periodic_resync_resends_everything(controller, params, snap):
    every = controller.timing.resync_every
    period = controller.timing.period_s
    bus = Bus()
    loop = make_loop(controller, params, FakeReader([snap(sim_time=i * period) for i in range(every + 1)]), bus)
    for _ in range(every + 1):
        loop.run_once()
    assert bus.on(topics.ADAPTATION_PLAN)[every]["n_commands"] == 6


# --- dispatcher -------------------------------------------------------------
def test_commands_match_effector_contract():
    cmds = commands_for(ControlVector(weights=(0.5, 0.3, 0.2), f_cpu=(1, 0.8, 1), v_fan=(0.4, 0.6, 0.8),
                                      p_comp=0.7, v_crac=0.6, u_hum=0.0, u_dehum=0.5, a_fc=0.25))
    assert cmds[topics.COMMANDS_LOADBALANCER] == {"weights": [0.5, 0.3, 0.2]}
    assert cmds[topics.commands_rack(2)] == {"f_cpu": 0.8, "v_fan": 0.6}
    assert cmds[topics.COMMANDS_CRAC] == {"p_comp": 0.7, "v_crac": 0.6, "u_hum": 0.0, "u_dehum": 0.5}
    assert cmds[topics.COMMANDS_FREECOOLING] == {"a_fc": 0.25}


def test_dispatcher_sends_only_changes_with_metadata():
    bus = Bus()
    d = CommandDispatcher(bus, "r")
    d.dispatch(ControlVector(), sim_time=0.0)
    sent = d.dispatch(ControlVector(p_comp=0.9), sim_time=15.0)
    assert sent == [topics.COMMANDS_CRAC]
    payload = bus.commands()[-1][1]
    assert payload["p_comp"] == 0.9 and payload["source"] == "master-ap" and payload["sim_time"] == 15.0


def test_dispatched_commands_are_accepted_by_the_slaves(params):
    """Contract test: the Master's payloads pass the slaves' effector validation unchanged."""
    from thermoshift_core import Disturbances, PlantState
    from sim_datacenter.plant import Plant
    from sim_datacenter.runner import SimulationRunner
    from sim_datacenter.slaves import build_slaves

    plant = Plant(params, PlantState(t_in=(24,) * 3, queue=(0,) * 3, fan_ok=(1,) * 3, rh_in=47),
                  ControlVector(), Disturbances(70, 20, 50))
    runner = SimulationRunner(plant, build_slaves(plant), publish=lambda t, p: None, run_id="r")
    target = ControlVector(weights=(0.5, 0.3, 0.2), f_cpu=(1, 0.8, 1), v_fan=(0.4, 0.6, 0.8),
                           p_comp=0.7, v_crac=0.6, u_hum=0.0, u_dehum=0.5, a_fc=0.25)
    raw = []
    CommandDispatcher(lambda t, p: raw.append((t, p)), "r").dispatch(target, 0.0)
    results = [runner.handle_message(t, p) for t, p in raw]
    assert all(r.status == "ack" and r.adjusted == () for r in results)
    assert plant.control == target


# --- config -----------------------------------------------------------------
def test_master_config_validation():
    assert MasterConfig.from_env({}).strategy == "reactive"
    with pytest.raises(ValueError):
        MasterConfig.from_env({"MASTER_STRATEGY": "random"})
    with pytest.raises(ValueError):
        MasterConfig.from_env({"RUN_ID": 'x") |> drop()'})  # Flux injection attempt


def test_controller_config_rejects_inconsistent_hysteresis():
    raw = yaml.safe_load((REPO_ROOT / "config" / "controller.yaml").read_text(encoding="utf-8"))
    bad = copy.deepcopy(raw)
    bad["reactive"]["humidity"]["hum_on_below"] = 41.0  # above hum_off_above
    with pytest.raises(ValueError, match="humidity"):
        ControllerConfig.from_dict(bad)
    bad = copy.deepcopy(raw)
    bad["reactive"]["crac_bands"][-1]["below"] = 40.0  # last band must be .inf
    with pytest.raises(ValueError, match="crac_bands"):
        ControllerConfig.from_dict(bad)


def test_analysis_results_are_published(controller, params, snap):
    bus = Bus()
    make_loop(controller, params, FakeReader([snap(t_in=(24.0, 33.5, 24.0), fan_ok=(1, 0, 1))]), bus).run_once()
    [metrics] = bus.on(topics.ANALYSIS_METRICS)
    assert metrics["fan_suspect_2"] == 1 and metrics["critical"] == 1
    assert [s["type"] for s in bus.on(topics.EVENTS_SYMPTOMS)] == ["FAN_FAILURE_REPORTED"]
    assert [a["kind"] for a in bus.on(topics.ALERTS_SAFETY)] == ["T_IN_HIGH"]
    [plan] = bus.on(topics.ADAPTATION_PLAN)
    assert plan["suspect_fans"] == 1 and plan["n_alerts"] == 1
    assert plan["w_2"] == pytest.approx(0.1, abs=0.002)  # λ=70 > 0.9×70 healthy capacity: 10 % spill
