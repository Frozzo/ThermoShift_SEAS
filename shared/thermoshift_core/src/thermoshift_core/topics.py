# ============================================================================
# Ruolo nel sistema: l'elenco ufficiale degli "indirizzi" MQTT (topic) e della loro destinazione in InfluxDB.
# Cosa fa: definisce in un solo posto i nomi dei topic, cosi' nessun servizio li scrive a mano:
#   - telemetry/... : misure delle sonde degli Slave           (Slave  -> Knowledge)
#   - commands/...  : comandi agli effettori degli Slave        (Master -> Slave)
#   - events/alerts/analysis : sintomi, allarmi, metriche       (Analyze del Master -> Knowledge)
#   - adaptation/plan        : registro di ogni decisione       (Plan del Master -> Knowledge)
#   - sim/...       : messaggi interni della simulazione (orologio, disturbi, guasti)
# BUCKET_ROUTING dice in quale bucket InfluxDB finisce ogni gruppo di topic: deve corrispondere
# a telegraf/telegraf.conf (lo verifica tests/test_infrastructure.py).
# Chi lo usa: tutti i servizi.
# ============================================================================
"""MQTT topic hierarchy (Spec §2.2 + extensions decided in ROADMAP P5).

Every component must build topic names through this module, never by hand.
"""

from __future__ import annotations

from thermoshift_core.models import N_RACKS

ROOT = "thermoshift"

# --- Telemetry: Slave (Probe) -> Knowledge -----------------------------------
TELEMETRY_ALL = f"{ROOT}/telemetry/#"
TELEMETRY_LOADBALANCER = f"{ROOT}/telemetry/loadbalancer"
TELEMETRY_CRAC = f"{ROOT}/telemetry/crac"
TELEMETRY_FREECOOLING = f"{ROOT}/telemetry/freecooling"
TELEMETRY_FACILITY = f"{ROOT}/telemetry/facility"  # room energy meter (probe only)
_TELEMETRY_RACK = f"{ROOT}/telemetry/rack/{{rack_id}}"

# --- Commands: Master (Execute dispatch) -> Slave (Effector) ------------------
COMMANDS_ALL = f"{ROOT}/commands/#"
COMMANDS_LOADBALANCER = f"{ROOT}/commands/loadbalancer"
COMMANDS_CRAC = f"{ROOT}/commands/crac"
COMMANDS_FREECOOLING = f"{ROOT}/commands/freecooling"
_COMMANDS_RACK = f"{ROOT}/commands/rack/{{rack_id}}"

# --- Analyze -> Plan / Knowledge (bucket "analysis") --------------------------
EVENTS_ALL = f"{ROOT}/events/#"
ALERTS_ALL = f"{ROOT}/alerts/#"
ANALYSIS_ALL = f"{ROOT}/analysis/#"
EVENTS_SYMPTOMS = f"{ROOT}/events/symptoms"
ALERTS_SAFETY = f"{ROOT}/alerts/safety"
ANALYSIS_METRICS = f"{ROOT}/analysis/metrics"

# --- Plan -> Knowledge (Adaptation Data Model, bucket "adaptation") -----------
ADAPTATION_ALL = f"{ROOT}/adaptation/#"
ADAPTATION_PLAN = f"{ROOT}/adaptation/plan"

# --- Simulation-internal topics (the Master must NOT subscribe to these) -----
SIM_CLOCK = f"{ROOT}/sim/clock"                  # sim-datacenter -> sim-uncertainty, every step
SIM_DISTURBANCES = f"{ROOT}/sim/disturbances"    # sim-uncertainty -> sim-datacenter
SIM_FAULTS = f"{ROOT}/sim/faults"                # sim-uncertainty -> sim-datacenter
SIM_CONTROL = f"{ROOT}/sim/control"              # run control (step 3.2)

# --- Knowledge routing (P5): Telegraf is the only writer of InfluxDB ---------
# topic filter -> InfluxDB bucket (Spec §2.2). Checked against telegraf.conf by tests.
BUCKET_ROUTING = {
    TELEMETRY_ALL: "telemetry",
    EVENTS_ALL: "analysis",
    ALERTS_ALL: "analysis",
    ANALYSIS_ALL: "analysis",
    ADAPTATION_ALL: "adaptation",
    # ground truth of the simulation, for evaluation only (the Master never reads it)
    SIM_DISTURBANCES: "simulation",
    SIM_FAULTS: "simulation",
}


def _check_rack(rack_id: int) -> int:
    rack_id = int(rack_id)
    if not 1 <= rack_id <= N_RACKS:
        raise ValueError(f"rack_id must be in 1..{N_RACKS}, got {rack_id}")
    return rack_id


def telemetry_rack(rack_id: int) -> str:
    return _TELEMETRY_RACK.format(rack_id=_check_rack(rack_id))


def commands_rack(rack_id: int) -> str:
    return _COMMANDS_RACK.format(rack_id=_check_rack(rack_id))
