# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: la coerenza tra codice e configurazione dell'infrastruttura, SENZA avviare lo stack.
# Esempi: ogni topic di thermoshift_core.topics e' davvero ascoltato da Telegraf e finisce nel bucket
# giusto; i bucket creati da influxdb/init esistono; i pannelli Grafana usano la datasource esistente.
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Consistency checks between the code (thermoshift_core.topics) and the
infrastructure configuration (Telegraf, InfluxDB init, Grafana, compose).

They catch silent misconfigurations — e.g. a new topic that Telegraf would
never ingest, or a panel pointing to a non-existent datasource — without
starting the stack.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest
import yaml

from thermoshift_core import topics

ROOT = Path(__file__).resolve().parents[1]


def mqtt_match(pattern: str, topic: str) -> bool:
    """MQTT wildcard matching ('+' one level, '#' all remaining levels)."""
    p, t = pattern.split("/"), topic.split("/")
    for i, part in enumerate(p):
        if part == "#":
            return True
        if i >= len(t) or (part != "+" and part != t[i]):
            return False
    return len(p) == len(t)


@pytest.fixture(scope="module")
def telegraf() -> dict:
    return tomllib.loads((ROOT / "telegraf" / "telegraf.conf").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def test_mqtt_match_helper():
    assert mqtt_match("thermoshift/telemetry/#", "thermoshift/telemetry/rack/1")
    assert mqtt_match("thermoshift/telemetry/+/+", "thermoshift/telemetry/rack/1")
    assert not mqtt_match("thermoshift/telemetry/+", "thermoshift/telemetry/rack/1")


def test_telegraf_routing_matches_topics_module(telegraf):
    """Every topic filter of BUCKET_ROUTING is consumed by Telegraf and lands in the right bucket."""
    routed = {}
    for consumer in telegraf["inputs"]["mqtt_consumer"]:
        for topic in consumer["topics"]:
            routed[topic] = consumer["tags"]["bucket"]
    assert routed == topics.BUCKET_ROUTING


def test_every_telemetry_topic_gets_a_measurement(telegraf):
    """Each concrete telemetry topic matches exactly one topic_parsing rule."""
    telemetry_consumer = next(c for c in telegraf["inputs"]["mqtt_consumer"]
                              if topics.TELEMETRY_ALL in c["topics"])
    rules = [r["topic"] for r in telemetry_consumer["topic_parsing"]]
    concrete = [topics.TELEMETRY_LOADBALANCER, topics.TELEMETRY_CRAC, topics.TELEMETRY_FREECOOLING,
                topics.TELEMETRY_FACILITY, *(topics.telemetry_rack(i) for i in (1, 2, 3))]
    for topic in concrete:
        assert sum(mqtt_match(rule, topic) for rule in rules) == 1, topic


def test_buckets_exist(compose):
    """Buckets used by the routing = initial bucket of the setup + buckets of the init script."""
    init_bucket = compose["services"]["influxdb"]["environment"]["DOCKER_INFLUXDB_INIT_BUCKET"]
    script = (ROOT / "influxdb" / "init" / "01-create-buckets.sh").read_text(encoding="utf-8")
    created = set(re.search(r"for bucket in ([\w ]+);", script).group(1).split())
    assert set(topics.BUCKET_ROUTING.values()) == {init_bucket} | created


def test_init_script_has_unix_line_endings():
    raw = (ROOT / "influxdb" / "init" / "01-create-buckets.sh").read_bytes()
    assert b"\r\n" not in raw, "CRLF line endings break the script inside the Linux container"


def test_grafana_panels_use_provisioned_datasource():
    ds = yaml.safe_load((ROOT / "grafana" / "provisioning" / "datasources" / "influxdb.yml").read_text())
    uids = {d["uid"] for d in ds["datasources"]}
    for path in (ROOT / "grafana" / "dashboards").glob("*.json"):
        dashboard = json.loads(path.read_text(encoding="utf-8"))
        for panel in dashboard["panels"]:
            if panel["type"] == "row":
                continue
            assert panel["datasource"]["uid"] in uids, f"{path.name}: panel {panel['title']}"
            assert panel["targets"], f"{path.name}: panel {panel['title']} has no query"


def test_services_share_the_same_influx_token(compose):
    s = compose["services"]
    token = s["influxdb"]["environment"]["DOCKER_INFLUXDB_INIT_ADMIN_TOKEN"]
    assert s["telegraf"]["environment"]["INFLUX_TOKEN"] == token
    assert s["grafana"]["environment"]["INFLUX_TOKEN"] == token
