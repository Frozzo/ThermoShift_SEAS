"""Entry point of the ``sim-datacenter`` container: ``python -m sim_datacenter.main``.

Fixed-rate simulation loop: one physical step of ``dt`` simulated seconds every
``dt / SIM_SPEEDUP`` real seconds (Spec §6.2). The schedule follows a monotonic
clock, so a slow step does not accumulate drift.
"""

from __future__ import annotations

import logging
import os
import signal
import threading
import time

from thermoshift_core import ControlVector, load_params, topics
from thermoshift_core.messaging import connect_with_retry, create_client

from sim_datacenter.config import SimConfig
from sim_datacenter.plant import Plant
from sim_datacenter.runner import SimulationRunner
from sim_datacenter.slaves import build_slaves

log = logging.getLogger("sim_datacenter")


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    cfg = SimConfig.from_env()
    params = load_params()
    plant = Plant(params, cfg.initial_state, ControlVector(), cfg.disturbances)
    slaves = build_slaves(plant)

    client = create_client(f"sim-datacenter-{cfg.run_id}")
    runner = SimulationRunner(
        plant, slaves,
        # QoS 1 for the simulated clock (a lost tick would skip a disturbance update),
        # QoS 0 for telemetry (the next sample supersedes a lost one)
        publish=lambda topic, payload: client.publish(
            topic, payload, qos=1 if topic == topics.SIM_CLOCK else 0),
        run_id=cfg.run_id,
    )

    def on_connect(c, _userdata, _flags, reason_code, _properties):
        if reason_code.is_failure:
            log.error("MQTT connection refused: %s", reason_code)
            return
        # (re)subscribe on every (re)connection: subscriptions do not survive a clean session
        for topic in runner.subscriptions:
            c.subscribe(topic, qos=1)
        log.info("subscribed to %d command topics + simulation inputs (disturbances, faults)",
                 len(runner.command_topics))

    client.on_connect = on_connect
    client.on_message = lambda _c, _u, msg: runner.handle_message(msg.topic, msg.payload)

    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    connect_with_retry(client)
    client.loop_start()

    period = params.dt / cfg.speedup
    log.info("run_id=%s dt=%.1fs speedup=%.1fx -> one step every %.3fs real time | d=%s",
             cfg.run_id, params.dt, cfg.speedup, period, cfg.disturbances)

    next_tick = time.monotonic()
    try:
        while not stop.is_set():
            snap = runner.tick()
            if snap.k % cfg.summary_every == 0:
                log.info(runner.summary(snap))
            next_tick += period
            delay = next_tick - time.monotonic()
            if delay < 0:  # we are late: do not try to catch up with a burst of steps
                log.debug("tick %d late by %.3fs", snap.k, -delay)
                next_tick = time.monotonic()
                delay = 0.0
            stop.wait(delay)
    finally:
        log.info("shutting down")
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
