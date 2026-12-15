"""Glue between plant, slaves and the message bus.

The runner is independent from paho-mqtt: it receives a ``publish(topic, payload)``
callable and is fed incoming messages through :meth:`handle_message`. This keeps
it unit-testable without a broker.
"""

from __future__ import annotations

import logging
from typing import Callable, Sequence

from thermoshift_core.messaging import decode, encode

from sim_datacenter.plant import Plant, PlantSnapshot
from sim_datacenter.slaves import CommandResult, Slave

log = logging.getLogger(__name__)

Publisher = Callable[[str, bytes], None]


class SimulationRunner:
    def __init__(self, plant: Plant, slaves: Sequence[Slave], publish: Publisher, run_id: str) -> None:
        self.plant = plant
        self.slaves = list(slaves)
        self.publish = publish
        self.run_id = run_id
        self._by_command_topic = {s.command_topic: s for s in self.slaves if s.command_topic}
        self.malformed_messages = 0

    @property
    def command_topics(self) -> list[str]:
        return list(self._by_command_topic)

    # ------------------------------------------------------------------ #
    def tick(self) -> PlantSnapshot:
        """Advance the plant by one step and publish every slave's telemetry."""
        snap = self.plant.tick()
        for slave in self.slaves:
            self.publish(slave.telemetry_topic, encode(slave.telemetry(snap, self.run_id)))
        return snap

    def handle_message(self, topic: str, raw: bytes) -> CommandResult | None:
        """Route an incoming command to the owning slave. Never raises."""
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

    # ------------------------------------------------------------------ #
    @staticmethod
    def summary(snap: PlantSnapshot) -> str:
        t = ", ".join(f"{v:.2f}" for v in snap.state.t_in)
        u = ", ".join(f"{v:.2f}" for v in snap.obs.util)
        return (
            f"k={snap.k} t={snap.sim_time:.0f}s | T_in=[{t}] °C | RH_in={snap.state.rh_in:.1f}% "
            f"| U=[{u}] | P_tot={float(snap.obs.power.p_tot):.2f} kW | PUE={float(snap.obs.power.pue):.3f}"
        )
