# ============================================================================
# Ruolo nel sistema: punto di avvio del container master-ap ("python -m master_ap.main").
# Cosa fa, in ordine:
#   1. legge le impostazioni del run (variabili d'ambiente) e le regole del Master (controller.yaml);
#   2. carica la STESSA fisica del simulatore (physics.yaml), usata per le previsioni;
#   3. monta i pezzi del MAPE-K: lettore della Knowledge, Analyzer, strategia (avvolta dal
#      Fallback), dispatcher dei comandi;
#   4. ogni poll_interval_s secondi REALI (1 s) chiama loop.run_once(): sara' il ciclo stesso a
#      decidere se e' passato abbastanza tempo SIMULATO (15 s) per una nuova decisione.
# Comunica con: InfluxDB (lettura) e Mosquitto (pubblicazione di comandi, analisi, decisioni).
# ============================================================================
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
    # Montaggio del ciclo MAPE-K: ogni pezzo e' sostituibile (es. un'altra strategia in Iterazione 2).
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
