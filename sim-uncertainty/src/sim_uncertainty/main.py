# ============================================================================
# Ruolo nel sistema: punto di avvio del container sim-uncertainty ("python -m sim_uncertainty.main").
# Cosa fa: carica lo scenario, si collega a Mosquitto, si iscrive all'orologio della sala
#          (thermoshift/sim/clock) e poi resta in attesa: NON ha un tempo proprio.
#          Ogni volta che arriva un battito d'orologio, l'injector risponde con disturbi e guasti.
# Comunica con: Mosquitto (riceve sim/clock; pubblica sim/disturbances e sim/faults).
# ============================================================================
"""Entry point of the ``sim-uncertainty`` container: ``python -m sim_uncertainty.main``."""

from __future__ import annotations

import logging
import os
import signal
import threading

from thermoshift_core import topics
from thermoshift_core.messaging import connect_with_retry, create_client, decode

from sim_uncertainty.config import UncertaintyConfig
from sim_uncertainty.injector import UncertaintyInjector
from sim_uncertainty.scenario import load_scenario

log = logging.getLogger("sim_uncertainty")


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    cfg = UncertaintyConfig.from_env()
    scenario = load_scenario(cfg.scenario, cfg.scenarios_dir, cfg.seed)

    client = create_client(f"sim-uncertainty-{cfg.run_id}")
    injector = UncertaintyInjector(
        scenario,
        publish=lambda topic, payload: client.publish(topic, payload, qos=1),
        run_id=cfg.run_id,
    )
    log.info("run_id=%s | %s", cfg.run_id, injector.describe())

    def on_connect(c, _userdata, _flags, reason_code, _properties):
        if reason_code.is_failure:
            log.error("MQTT connection refused: %s", reason_code)
            return
        c.subscribe(topics.SIM_CLOCK, qos=1)
        log.info("waiting for the simulated clock on %s", topics.SIM_CLOCK)

    # Unico messaggio atteso: il battito dell'orologio di sim-datacenter.
    def on_message(_c, _u, msg):
        try:
            injector.on_clock(decode(msg.payload))
        except ValueError as exc:
            log.warning("malformed clock message: %s", exc)

    client.on_connect = on_connect
    client.on_message = on_message

    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    connect_with_retry(client)
    client.loop_start()
    try:
        stop.wait()
    finally:
        log.info("shutting down")
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
