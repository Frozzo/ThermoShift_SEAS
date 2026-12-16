# ============================================================================
# Ruolo nel sistema: strumenti MQTT comuni a tutti i servizi.
# Cosa fa: trasforma i messaggi in JSON e viceversa (encode/decode), crea il client MQTT
#          e si collega al broker Mosquitto riprovando finche' non e' raggiungibile
#          (all'avvio dei container il broker potrebbe non essere ancora pronto).
# Chi lo usa: sim-datacenter, sim-uncertainty, master-ap.
# Indirizzo del broker: variabili MQTT_HOST / MQTT_BROKER_PORT (default "mosquitto":1883,
#                       il nome del servizio nella rete Docker).
# ============================================================================
"""MQTT helpers shared by all services: client factory and JSON (de)serialization."""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Mapping

import numpy as np
import paho.mqtt.client as mqtt

log = logging.getLogger(__name__)

ENV_MQTT_HOST = "MQTT_HOST"
ENV_MQTT_PORT = "MQTT_BROKER_PORT"
DEFAULT_MQTT_HOST = "mosquitto"   # service name inside the Docker network
DEFAULT_MQTT_PORT = 1883


def _json_default(obj: Any) -> Any:
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, tuple):
        return list(obj)
    raise TypeError(f"object of type {type(obj).__name__} is not JSON serializable")


def encode(payload: Mapping[str, Any]) -> bytes:
    """Serialize a payload to compact UTF-8 JSON (NumPy scalars/arrays supported)."""
    return json.dumps(payload, default=_json_default, separators=(",", ":")).encode("utf-8")


def decode(raw: bytes | str) -> dict[str, Any]:
    """Parse a JSON payload; the top-level value must be an object."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("payload must be a JSON object")
    return data


def broker_address() -> tuple[str, int]:
    """Broker host/port from env (``MQTT_HOST``, ``MQTT_BROKER_PORT``)."""
    host = os.environ.get(ENV_MQTT_HOST, DEFAULT_MQTT_HOST)
    port = int(os.environ.get(ENV_MQTT_PORT, DEFAULT_MQTT_PORT))
    return host, port


def create_client(client_id: str) -> mqtt.Client:
    """Create a paho-mqtt v2 client with automatic reconnection back-off."""
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=client_id,
        clean_session=True,
    )
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    return client


def connect_with_retry(
    client: mqtt.Client,
    host: str | None = None,
    port: int | None = None,
    *,
    attempts: int = 30,
    delay_s: float = 2.0,
    keepalive: int = 30,
) -> None:
    """Connect to the broker, retrying while it is not yet reachable (container start-up)."""
    default_host, default_port = broker_address()
    host, port = host or default_host, port or default_port
    for attempt in range(1, attempts + 1):
        try:
            client.connect(host, port, keepalive=keepalive)
            log.info("connected to MQTT broker %s:%s", host, port)
            return
        except OSError as exc:
            log.warning("MQTT connect %s:%s failed (%d/%d): %s", host, port, attempt, attempts, exc)
            time.sleep(delay_s)
    raise ConnectionError(f"cannot reach MQTT broker at {host}:{port}")
