# ============================================================================
# Ruolo nel sistema: il "collante" tra impianto, Slave e MQTT.
# Cosa fa a ogni passo (tick):
#   1. fa avanzare l'impianto di un passo;
#   2. chiede a ciascuno dei 7 Slave la sua telemetria e la pubblica sul topic dello Slave;
#   3. pubblica l'orologio simulato (thermoshift/sim/clock): sim-uncertainty risponde con i
#      disturbi del passo successivo.
# Quando arriva un messaggio (handle_message):
#   - comandi del Master (commands/*)            -> all'effettore dello Slave giusto;
#   - disturbi/guasti di sim-uncertainty (sim/*) -> all'impianto.
# Non dipende direttamente dalla libreria MQTT: riceve una funzione "publish", cosi' e' testabile
# senza broker (vedi sim-datacenter/tests/test_runner_config.py).
# ============================================================================
"""Glue between plant, slaves and the message bus.

The runner is independent from paho-mqtt: it receives a ``publish(topic, payload)``
callable and is fed incoming messages through :meth:`handle_message`. This keeps
it unit-testable without a broker.

Per step it publishes the telemetry of every slave and then the simulated clock
(``thermoshift/sim/clock``), to which sim-uncertainty answers with the
disturbances of the next step (Spec §6.2).
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Sequence

from thermoshift_core import topics
from thermoshift_core.messaging import decode, encode

from sim_datacenter.plant import Plant, PlantSnapshot
from sim_datacenter.sim_inputs import SimInputError, apply_fault, parse_disturbances
from sim_datacenter.slaves import CommandResult, Slave

log = logging.getLogger(__name__)

Publisher = Callable[[str, bytes], None]

SIM_INPUT_TOPICS = (topics.SIM_DISTURBANCES, topics.SIM_FAULTS)


class SimulationRunner:
    def __init__(self, plant: Plant, slaves: Sequence[Slave], publish: Publisher, run_id: str) -> None:
        self.plant = plant
        self.slaves = list(slaves)
        self.publish = publish
        self.run_id = run_id
        self._by_command_topic = {s.command_topic: s for s in self.slaves if s.command_topic}
        self.malformed_messages = 0
        self.sim_inputs_rejected = 0

    @property
    def command_topics(self) -> list[str]:
        return list(self._by_command_topic)

    @property
    def subscriptions(self) -> list[str]:
        """Every topic the simulator listens to: effector commands + simulation inputs."""
        return [*self.command_topics, *SIM_INPUT_TOPICS]

    # ------------------------------------------------------------------ #
    def tick(self) -> PlantSnapshot:
        """Advance the plant by one step, publish every slave's telemetry and the clock."""
        snap = self.plant.tick()
        for slave in self.slaves:
            self.publish(slave.telemetry_topic, encode(slave.telemetry(snap, self.run_id)))
        # L'orologio: unico riferimento temporale di tutta la simulazione.
        self.publish(topics.SIM_CLOCK, encode({
            "run_id": self.run_id,
            "step": snap.k,
            "sim_time": snap.sim_time,
            "dt": self.plant.params.dt,
        }))
        return snap

    def handle_message(self, topic: str, raw: bytes) -> CommandResult | str | None:
        """Route an incoming message. Never raises.

        Returns the effector ``CommandResult`` for commands, a description string
        for accepted simulation inputs, ``None`` for ignored/rejected ones.
        """
        if topic in SIM_INPUT_TOPICS:
            return self._handle_sim_input(topic, raw)
        slave = self._by_command_topic.get(topic)
        if slave is None:
            log.debug("ignoring message on unexpected topic %s", topic)
            return None
        try:
            payload = decode(raw)
        except (ValueError, UnicodeDecodeError) as exc:
            self.malformed_messages += 1
            slave.cmd_rejected += 1
            log.warning("[%s] malformed command on %s: %s", slave.name, topic, exc)
            return CommandResult(status="rejected", applied={}, error=f"malformed JSON: {exc}")
        return slave.handle_command(payload)

    # Ingressi dall'ambiente simulato: NON sono comandi del Master, rappresentano cio' che
    # succede nel mondo (meteo, traffico, guasti).
    def _handle_sim_input(self, topic: str, raw: bytes) -> str | None:
        try:
            payload: dict[str, Any] = decode(raw)
            if topic == topics.SIM_DISTURBANCES:
                d = parse_disturbances(payload)
                self.plant.set_disturbances(d)
                log.debug("disturbances for t=%s: %s", payload.get("sim_time"), d)
                return f"disturbances {d}"
            description = apply_fault(self.plant, payload)
            log.warning("FAULT INJECTION at t=%s: %s", payload.get("sim_time"), description)
            return description
        except (SimInputError, ValueError, UnicodeDecodeError) as exc:
            self.sim_inputs_rejected += 1
            log.warning("rejected simulation input on %s: %s", topic, exc)
            return None

    # ------------------------------------------------------------------ #
    @staticmethod
    def summary(snap: PlantSnapshot) -> str:
        t = ", ".join(f"{v:.2f}" for v in snap.state.t_in)
        u = ", ".join(f"{v:.2f}" for v in snap.obs.util)
        d = snap.disturbances
        return (
            f"k={snap.k} t={snap.sim_time:.0f}s | T_in=[{t}] °C | RH_in={snap.state.rh_in:.1f}% "
            f"| U=[{u}] | P_tot={float(snap.obs.power.p_tot):.2f} kW | PUE={float(snap.obs.power.pue):.3f} "
            f"| d: λ={d.lambda_in:.1f} T_ext={d.t_ext:.1f} RH_ext={d.rh_ext:.1f}"
        )
