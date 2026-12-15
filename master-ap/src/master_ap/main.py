"""Entry point of the ``master-ap`` container: ``python -m master_ap.main``."""

from __future__ import annotations

import logging
import os
import signal
import threading

from thermoshift_core import load_params
from thermoshift_core.messaging import connect_with_retry, create_client

from master_ap.analyze import Analyzer
from master_ap.config import MasterConfig, load_controller_config
from master_ap.execute import CommandDispatcher
from master_ap.knowledge.influx_reader import InfluxKnowledgeReader
from master_ap.loop import MapeLoop
from master_ap.plan import build_strategy

log = logging.getLogger("master_ap")


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    cfg = MasterConfig.from_env()
    controller = load_controller_config(cfg.controller_config)
    params = load_params()  # same physics.yaml as the simulator (Single Source of Truth)

    client = create_client(f"master-ap-{cfg.run_id}")
    # QoS 1: a lost command would leave an actuator in the previous state until the next resync
    publish = lambda topic, payload: client.publish(topic, payload, qos=1)  # noqa: E731

    reader = InfluxKnowledgeReader(cfg.influx_url, cfg.influx_token, cfg.influx_org, cfg.run_id,
                                   history_window_s=controller.timing.history_window_s)
    loop = MapeLoop(
        reader=reader,
        analyzer=Analyzer(controller, params),
        strategy=build_strategy(cfg.strategy, controller, params),
        dispatcher=CommandDispatcher(publish, cfg.run_id),
        publish=publish,
        config=controller,
        run_id=cfg.run_id,
    )

    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    connect_with_retry(client)
    client.loop_start()
    log.info("run_id=%s strategy=%s | decision every %.0fs simulated, Knowledge polled every %.1fs real",
             cfg.run_id, cfg.strategy, controller.timing.period_s, controller.timing.poll_interval_s)
    try:
        while not stop.is_set():
            loop.run_once()
            stop.wait(controller.timing.poll_interval_s)
    finally:
        log.info("shutting down (decisions: %d, skipped: %s)", loop.cycle, loop.skipped)
        reader.close()
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
