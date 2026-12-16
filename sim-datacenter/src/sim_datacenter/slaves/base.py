# ============================================================================
# Ruolo nel sistema: comportamento comune a tutti gli Slave.
# Uno Slave ha due compiti:
#   - SONDA (Monitor locale): trasforma la fotografia dell'impianto in un messaggio JSON di
#     telemetria, con run_id, sim_time e i campi della propria risorsa;
#   - EFFETTORE (Execute locale): riceve un comando JSON dal Master, lo valida (campi ammessi,
#     numeri finiti, vettori di 3 elementi) e lo applica all'impianto.
# Gli Slave NON decidono nulla. La validazione sta qui perche' e' l'ultima barriera prima
# dell'impianto: nemmeno un Master difettoso puo' portare un attuatore fuori dai limiti fisici.
# ============================================================================
"""Base class of the local slaves (Spec §2, §3).

A slave is the touchpoint of one managed resource and has two duties:

* **Probe (local Monitor):** turn a ``PlantSnapshot`` into a flat JSON telemetry
  payload for its own topic;
* **Effector (local Execute):** validate a JSON command and apply it to the plant.

Slaves never decide anything: they observe and execute. Validation lives here
because this is the last barrier before the plant: even a faulty Master cannot
drive an actuator outside its physical domain.
"""

from __future__ import annotations

import logging
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Mapping

from sim_datacenter.plant import ControlUpdate, Plant, PlantSnapshot

log = logging.getLogger(__name__)

# Optional metadata a command may carry; accepted and ignored by the effector.
METADATA_KEYS = frozenset({"run_id", "issued_at", "source", "seq", "sim_time"})

SCALAR = "scalar"
VEC3 = "vec3"


class CommandError(ValueError):
    """The command payload is malformed and has been rejected as a whole."""


@dataclass(frozen=True)
class CommandResult:
    status: str                          # "ack" | "rejected"
    applied: Mapping[str, Any]           # values requested (after parsing)
    adjusted: tuple[str, ...] = ()       # fields clipped/normalized by sanitization
    error: str | None = None


def rnd(x: Any, nd: int = 4) -> float:
    return round(float(x), nd)


class Slave(ABC):
    #: short resource name, used in telemetry (``resource`` field) and logs
    resource: str = ""
    #: accepted command fields and their kind (SCALAR or VEC3); empty = probe-only slave
    COMMAND_FIELDS: Mapping[str, str] = {}

    def __init__(self, plant: Plant) -> None:
        self.plant = plant
        self.cmd_accepted = 0
        self.cmd_rejected = 0
        self.cmd_adjusted = 0

    # ------------------------------------------------------------------ #
    # Topics
    # ------------------------------------------------------------------ #
    @property
    @abstractmethod
    def telemetry_topic(self) -> str: ...

    @property
    def command_topic(self) -> str | None:
        """MQTT topic of the effector, ``None`` for probe-only slaves."""
        return None

    @property
    def name(self) -> str:
        return self.resource

    # ------------------------------------------------------------------ #
    # Probe
    # ------------------------------------------------------------------ #
    @abstractmethod
    def probe(self, snap: PlantSnapshot) -> dict[str, Any]:
        """Resource-specific telemetry fields (flat: no nested objects or lists)."""

    # Messaggio di telemetria completo: intestazione comune + campi specifici della risorsa
    # + contatori dei comandi accettati/rifiutati/corretti (utili per il debug in Grafana).
    def telemetry(self, snap: PlantSnapshot, run_id: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "run_id": run_id,
            "sim_time": rnd(snap.sim_time, 3),
            "step": snap.k,
            "resource": self.resource,
        }
        payload.update(self.probe(snap))
        if self.command_topic is not None:
            payload.update(
                cmd_accepted=self.cmd_accepted,
                cmd_rejected=self.cmd_rejected,
                cmd_adjusted=self.cmd_adjusted,
            )
        return payload

    # ------------------------------------------------------------------ #
    # Effector
    # ------------------------------------------------------------------ #
    # Percorso di un comando: parse (validazione) -> _apply (modifica dell'impianto) -> esito.
    def handle_command(self, payload: Mapping[str, Any]) -> CommandResult:
        """Validate and apply a command; never raises on bad input."""
        try:
            values = self._parse(payload)
            update = self._apply(values)
        except CommandError as exc:
            self.cmd_rejected += 1
            log.warning("[%s] command rejected: %s | payload=%s", self.name, exc, dict(payload))
            return CommandResult(status="rejected", applied={}, error=str(exc))

        self.cmd_accepted += 1
        if update.adjusted:
            self.cmd_adjusted += 1
            log.warning("[%s] command adjusted to physical domain: %s requested=%s",
                        self.name, ", ".join(update.adjusted), values)
        else:
            log.info("[%s] command applied: %s", self.name, values)
        return CommandResult(status="ack", applied=values, adjusted=update.adjusted)

    def _parse(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not self.COMMAND_FIELDS:
            raise CommandError(f"{self.name} is a probe-only resource")
        if not isinstance(payload, Mapping):
            raise CommandError("payload must be a JSON object")
        unknown = set(payload) - set(self.COMMAND_FIELDS) - METADATA_KEYS
        if unknown:
            raise CommandError(f"unknown fields {sorted(unknown)}; allowed {sorted(self.COMMAND_FIELDS)}")
        values: dict[str, Any] = {}
        for field, kind in self.COMMAND_FIELDS.items():
            if field not in payload:
                continue
            raw = payload[field]
            if kind == VEC3:
                if not isinstance(raw, (list, tuple)) or len(raw) != 3:
                    raise CommandError(f"'{field}' must be a list of 3 numbers")
                values[field] = tuple(self._number(field, v) for v in raw)
            else:
                values[field] = self._number(field, raw)
        if not values:
            raise CommandError(f"no command field among {sorted(self.COMMAND_FIELDS)}")
        return values

    @staticmethod
    def _number(field: str, raw: Any) -> float:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise CommandError(f"'{field}' must be a number, got {raw!r}")
        if not math.isfinite(raw):
            raise CommandError(f"'{field}' must be finite")
        return float(raw)

    def _apply(self, values: Mapping[str, Any]) -> ControlUpdate:
        raise CommandError(f"{self.name} has no effector")
