"""Configuration of the Autonomic Master.

* ``MasterConfig``: run-level settings from environment variables;
* ``ControllerConfig``: control policy from ``config/controller.yaml``
  (periods, safety thresholds, reactive baseline bands and hysteresis).
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import yaml

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")  # also prevents Flux injection
STRATEGIES = ("reactive",)  # "utility" arrives in step 2.4


@dataclass(frozen=True)
class MasterConfig:
    run_id: str
    strategy: str
    controller_config: str
    influx_url: str
    influx_token: str
    influx_org: str

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> MasterConfig:
        env = os.environ if env is None else env
        run_id = env.get("RUN_ID") or "dev"
        if not _RUN_ID_RE.match(run_id):
            raise ValueError(f"RUN_ID must match {_RUN_ID_RE.pattern}, got {run_id!r}")
        strategy = (env.get("MASTER_STRATEGY") or "reactive").lower()
        if strategy not in STRATEGIES:
            raise ValueError(f"MASTER_STRATEGY must be one of {STRATEGIES}, got {strategy!r}")
        return cls(
            run_id=run_id,
            strategy=strategy,
            controller_config=env.get("CONTROLLER_CONFIG") or "/app/config/controller.yaml",
            influx_url=env.get("INFLUX_URL") or "http://influxdb:8086",
            influx_token=env.get("INFLUX_TOKEN") or "",
            influx_org=env.get("INFLUX_ORG") or "thermoshift",
        )


# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Band:
    """First band whose ``below`` exceeds the measured temperature applies."""

    below: float
    values: Mapping[str, float]


def pick_band(bands: tuple[Band, ...], value: float) -> Mapping[str, float]:
    for band in bands:
        if value < band.below:
            return band.values
    return bands[-1].values


@dataclass(frozen=True)
class ControlTiming:
    period_s: float
    poll_interval_s: float
    stale_after_s: float
    history_window_s: float
    resync_every: int


@dataclass(frozen=True)
class SafetyLimits:
    t_critical: float
    rh_critical_low: float
    rh_critical_high: float


@dataclass(frozen=True)
class FreeCoolingRule:
    min_delta_t: float
    full_delta_t: float
    rh_ext_min: float
    rh_ext_max: float
    rh_hysteresis: float = 0.0
    min_change: float = 0.0


@dataclass(frozen=True)
class HumidityRule:
    hum_on_below: float
    hum_off_above: float
    dehum_on_above: float
    dehum_off_below: float
    level: float
    strong_level: float
    hum_strong_below: float
    dehum_strong_above: float


@dataclass(frozen=True)
class ReactiveConfig:
    crac_bands: tuple[Band, ...]
    fan_bands: tuple[Band, ...]
    free_cooling: FreeCoolingRule
    humidity: HumidityRule
    routing_min_change: float


@dataclass(frozen=True)
class ControllerConfig:
    timing: ControlTiming
    safety: SafetyLimits
    reactive: ReactiveConfig

    @classmethod
    def from_dict(cls, cfg: Mapping[str, Any]) -> ControllerConfig:
        try:
            c, s, r = cfg["control"], cfg["safety"], cfg["reactive"]
            timing = ControlTiming(
                period_s=float(c["period_s"]),
                poll_interval_s=float(c["poll_interval_s"]),
                stale_after_s=float(c["stale_after_s"]),
                history_window_s=float(c["history_window_s"]),
                resync_every=int(c["resync_every"]),
            )
            safety = SafetyLimits(**{k: float(v) for k, v in s.items()})
            reactive = ReactiveConfig(
                crac_bands=_bands(r["crac_bands"], ("p_comp", "v_crac")),
                fan_bands=_bands(r["fan_bands"], ("v_fan",)),
                free_cooling=FreeCoolingRule(**{k: float(v) for k, v in r["free_cooling"].items()}),
                humidity=HumidityRule(**{k: float(v) for k, v in r["humidity"].items()}),
                routing_min_change=float(r["routing"]["min_change"]),
            )
        except (KeyError, TypeError) as exc:
            raise ValueError(f"invalid controller configuration: {exc!r}") from exc
        config = cls(timing=timing, safety=safety, reactive=reactive)
        config._validate()
        return config

    def _validate(self) -> None:
        t, h, fc = self.timing, self.reactive.humidity, self.reactive.free_cooling
        if min(t.period_s, t.poll_interval_s, t.stale_after_s, t.history_window_s) <= 0 or t.resync_every < 1:
            raise ValueError("control timings must be > 0")
        if not self.safety.rh_critical_low < h.hum_on_below < h.hum_off_above <= h.dehum_off_below \
                < h.dehum_on_above < self.safety.rh_critical_high:
            raise ValueError("humidity thresholds must satisfy "
                             "rh_low < hum_on < hum_off <= dehum_off < dehum_on < rh_high")
        if not 0 <= fc.min_delta_t < fc.full_delta_t:
            raise ValueError("free_cooling: 0 <= min_delta_t < full_delta_t required")
        if not 0 <= fc.rh_hysteresis < (h.dehum_off_below - h.hum_off_above) / 2:
            raise ValueError("free_cooling: rh_hysteresis must be >= 0 and smaller than half the dead band")
        for name, bands in (("crac_bands", self.reactive.crac_bands), ("fan_bands", self.reactive.fan_bands)):
            limits = [b.below for b in bands]
            if limits != sorted(limits) or not math.isinf(limits[-1]):
                raise ValueError(f"{name}: 'below' must be increasing and end with .inf")
            if any(not 0 <= v <= 1 for b in bands for v in b.values.values()):
                raise ValueError(f"{name}: actuator values must be in [0, 1]")


def _bands(raw, keys: tuple[str, ...]) -> tuple[Band, ...]:
    bands = tuple(Band(below=float(b["below"]), values={k: float(b[k]) for k in keys}) for b in raw)
    if not bands:
        raise ValueError("at least one band is required")
    return bands


def load_controller_config(path: str | Path) -> ControllerConfig:
    with Path(path).open(encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    if not isinstance(cfg, Mapping):
        raise ValueError(f"{path}: expected a YAML mapping")
    return ControllerConfig.from_dict(cfg)
