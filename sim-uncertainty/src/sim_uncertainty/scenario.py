# ============================================================================
# Ruolo nel sistema: legge gli scenari da config/scenarios/*.yaml.
# Uno scenario descrive: seed, ora di inizio, durata, meteo (t_ext, rh_ext), traffico (lambda_in)
# e una lista di eventi (guasto/riparazione della ventola di un rack, in modo "reported" o "silent").
# La lettura e' severa: una chiave sconosciuta (es. un errore di battitura) blocca l'avvio,
# cosi' non si esegue per sbaglio un esperimento diverso da quello voluto.
# DisturbanceModel, in fondo al file, restituisce i 3 disturbi a un dato istante.
# ============================================================================
"""Uncertainty scenarios (``UncertaintyScenario`` of Spec §6.2), loaded from YAML.

A scenario describes, as a function of the simulated time, the weather
(T_ext, RH_ext), the incoming traffic (lambda_in) and a list of discrete events
(fan faults and repairs). Parsing is strict: unknown keys are errors, so a typo
in a YAML file cannot silently produce a different experiment.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml

from thermoshift_core import Disturbances
from thermoshift_core.models import N_RACKS

from sim_uncertainty.profiles import SignalGenerator, SignalProfile, StepChange

FAULT_MODES = ("reported", "silent")
EVENT_TYPES = ("fan_fault", "fan_repair")

# physical bounds applied on top of the per-signal limits
_BOUNDS = {"t_ext": (-40.0, 55.0), "rh_ext": (0.0, 100.0), "lambda_in": (0.0, math.inf)}
# fixed stream ids: changing a signal's profile never changes another signal's noise
# Ogni segnale ha il suo "flusso" casuale: cambiare il traffico non cambia il meteo.
_STREAMS = {"t_ext": 1, "rh_ext": 2, "lambda_in": 3}


@dataclass(frozen=True)
class FaultEvent:
    at_s: float
    rack_id: int
    action: str            # "fail" | "repair"
    mode: str | None = None  # "reported" | "silent" for action == "fail"


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    seed: int
    start_hour: float
    t_ext: SignalProfile
    rh_ext: SignalProfile
    lambda_in: SignalProfile
    events: tuple[FaultEvent, ...] = field(default_factory=tuple)
    duration_s: float | None = None

    def generators(self) -> dict[str, SignalGenerator]:
        return {
            name: SignalGenerator(getattr(self, name), self.seed, _STREAMS[name], self.start_hour)
            for name in _STREAMS
        }


# --------------------------------------------------------------------------- #
# YAML parsing
# --------------------------------------------------------------------------- #
def _check_keys(section: Mapping[str, Any], allowed: set[str], where: str) -> None:
    unknown = set(section) - allowed
    if unknown:
        raise ValueError(f"{where}: unknown keys {sorted(unknown)} (allowed: {sorted(allowed)})")


def _signal(name: str, cfg: Mapping[str, Any]) -> SignalProfile:
    allowed = {"mean", "amplitude", "peak_hour", "period_s", "noise_std", "drift_std",
               "steps", "min_value", "max_value"}
    _check_keys(cfg, allowed, name)
    if "mean" not in cfg:
        raise ValueError(f"{name}: 'mean' is required")
    steps = []
    for i, s in enumerate(cfg.get("steps") or []):
        _check_keys(s, {"at_s", "delta", "ramp_s"}, f"{name}.steps[{i}]")
        steps.append(StepChange(at_s=float(s["at_s"]), delta=float(s["delta"]),
                                ramp_s=float(s.get("ramp_s", 0.0))))
    lo, hi = _BOUNDS[name]
    return SignalProfile(
        mean=float(cfg["mean"]),
        amplitude=float(cfg.get("amplitude", 0.0)),
        peak_hour=float(cfg.get("peak_hour", 15.0)),
        period_s=float(cfg.get("period_s", 86400.0)),
        noise_std=float(cfg.get("noise_std", 0.0)),
        drift_std=float(cfg.get("drift_std", 0.0)),
        steps=tuple(steps),
        min_value=max(lo, float(cfg.get("min_value", lo))),
        max_value=min(hi, float(cfg.get("max_value", hi))),
    )


def _event(i: int, cfg: Mapping[str, Any]) -> FaultEvent:
    where = f"events[{i}]"
    etype = cfg.get("type")
    if etype not in EVENT_TYPES:
        raise ValueError(f"{where}: 'type' must be one of {EVENT_TYPES}, got {etype!r}")
    allowed = {"type", "at_s", "rack_id"} | ({"mode"} if etype == "fan_fault" else set())
    _check_keys(cfg, allowed, where)
    rack_id = cfg.get("rack_id")
    if isinstance(rack_id, bool) or not isinstance(rack_id, int) or not 1 <= rack_id <= N_RACKS:
        raise ValueError(f"{where}: 'rack_id' must be an integer in 1..{N_RACKS}")
    at_s = float(cfg["at_s"])
    if at_s < 0:
        raise ValueError(f"{where}: 'at_s' must be >= 0")
    if etype == "fan_fault":
        mode = cfg.get("mode", "silent")
        if mode not in FAULT_MODES:
            raise ValueError(f"{where}: 'mode' must be one of {FAULT_MODES}")
        return FaultEvent(at_s=at_s, rack_id=rack_id, action="fail", mode=mode)
    return FaultEvent(at_s=at_s, rack_id=rack_id, action="repair")


def scenario_from_dict(cfg: Mapping[str, Any], seed_override: int | None = None) -> Scenario:
    _check_keys(cfg, {"name", "description", "seed", "start_hour", "duration_s",
                      "weather", "traffic", "events"}, "scenario")
    weather, traffic = cfg.get("weather") or {}, cfg.get("traffic") or {}
    _check_keys(weather, {"t_ext", "rh_ext"}, "weather")
    _check_keys(traffic, {"lambda_in"}, "traffic")
    for name, section in (("t_ext", weather), ("rh_ext", weather), ("lambda_in", traffic)):
        if name not in section:
            raise ValueError(f"missing signal '{name}'")
    events = tuple(sorted((_event(i, e) for i, e in enumerate(cfg.get("events") or [])),
                          key=lambda e: e.at_s))
    start_hour = float(cfg.get("start_hour", 0.0))
    if not 0 <= start_hour < 24:
        raise ValueError("start_hour must be in [0, 24)")
    duration = cfg.get("duration_s")
    return Scenario(
        name=str(cfg.get("name", "unnamed")),
        description=str(cfg.get("description", "")).strip(),
        seed=int(seed_override if seed_override is not None else cfg.get("seed", 0)),
        start_hour=start_hour,
        t_ext=_signal("t_ext", weather["t_ext"]),
        rh_ext=_signal("rh_ext", weather["rh_ext"]),
        lambda_in=_signal("lambda_in", traffic["lambda_in"]),
        events=events,
        duration_s=float(duration) if duration is not None else None,
    )


def load_scenario(name_or_path: str, scenarios_dir: str | Path, seed_override: int | None = None) -> Scenario:
    """Load ``<scenarios_dir>/<name>.yaml``, or an explicit path to a YAML file."""
    path = Path(name_or_path)
    if path.suffix not in (".yaml", ".yml"):
        path = Path(scenarios_dir) / f"{name_or_path}.yaml"
    with path.open(encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    if not isinstance(cfg, Mapping):
        raise ValueError(f"{path}: expected a YAML mapping")
    return scenario_from_dict(cfg, seed_override)


# Usato dall'injector: "dammi traffico, temperatura e umidita' esterne all'istante t".
class DisturbanceModel:
    """Evaluates the disturbances d(k) of a scenario at a given simulated time."""

    def __init__(self, scenario: Scenario) -> None:
        self.scenario = scenario
        self._gen = scenario.generators()

    def at(self, t: float, k: int) -> Disturbances:
        return Disturbances(
            lambda_in=self._gen["lambda_in"].value(t, k),
            t_ext=self._gen["t_ext"].value(t, k),
            rh_ext=self._gen["rh_ext"].value(t, k),
        )
