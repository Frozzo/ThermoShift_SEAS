# ============================================================================
# Ruolo nel sistema: impostazioni del Master, da due fonti:
#   - MasterConfig     <- variabili d'ambiente: RUN_ID, MASTER_STRATEGY, indirizzo e token di InfluxDB;
#   - ControllerConfig <- config/controller.yaml: periodo di decisione, limiti di sicurezza,
#                         soglie dell'Analyze, bande e isteresi della strategia reattiva, parametri
#                         del Fallback.
# Tutti i valori vengono controllati all'avvio: un file incoerente blocca il Master.
# ============================================================================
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

# Il RUN_ID finisce dentro le query a InfluxDB: si accettano solo caratteri sicuri.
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


# Le "bande" sono tabelle a soglie: es. "se T < 24 compressore 0.4, se T < 27 compressore 0.6, ...".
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
    fan_boost_on_suspect: float = 0.8
    max_healthy_utilization: float = 0.9


@dataclass(frozen=True)
class FanDiagnosticsConfig:
    min_v_fan: float
    rpm_ratio_min: float
    detect_samples: int
    thermal_slope: float
    w_rpm: float
    w_thermal: float
    suspect_confidence: float


@dataclass(frozen=True)
class AnalyzeConfig:
    trend_window_s: float
    min_trend_samples: int
    min_slope: float
    min_r2: float
    dh_warning_s: float
    dh_critical_s: float
    t_alert: float
    fan: FanDiagnosticsConfig


@dataclass(frozen=True)
class FallbackConfig:
    exit_calm_cycles: int
    hot_margin: float
    throttle_levels: tuple[float, ...]
    horizon_steps: int


@dataclass(frozen=True)
class ControllerConfig:
    timing: ControlTiming
    safety: SafetyLimits
    reactive: ReactiveConfig
    analyze: AnalyzeConfig
    fallback: FallbackConfig

    @classmethod
    def from_dict(cls, cfg: Mapping[str, Any]) -> ControllerConfig:
        try:
            c, s, r, a = cfg["control"], cfg["safety"], cfg["reactive"], cfg["analyze"]
            fb = cfg["fallback"]
            fallback = FallbackConfig(
                exit_calm_cycles=int(fb["exit_calm_cycles"]),
                hot_margin=float(fb["hot_margin"]),
                throttle_levels=tuple(float(x) for x in fb["throttle_levels"]),
                horizon_steps=int(fb["horizon_steps"]),
            )
            fan = a["fan"]
            analyze = AnalyzeConfig(
                trend_window_s=float(a["trend_window_s"]),
                min_trend_samples=int(a["min_trend_samples"]),
                min_slope=float(a["min_slope"]),
                min_r2=float(a["min_r2"]),
                dh_warning_s=float(a["dh_warning_s"]),
                dh_critical_s=float(a["dh_critical_s"]),
                t_alert=float(a["t_alert"]),
                fan=FanDiagnosticsConfig(
                    min_v_fan=float(fan["min_v_fan"]),
                    rpm_ratio_min=float(fan["rpm_ratio_min"]),
                    detect_samples=int(fan["detect_samples"]),
                    thermal_slope=float(fan["thermal_slope"]),
                    w_rpm=float(fan["w_rpm"]),
                    w_thermal=float(fan["w_thermal"]),
                    suspect_confidence=float(fan["suspect_confidence"]),
                ),
            )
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
                fan_boost_on_suspect=float(r.get("fan_boost_on_suspect", 0.8)),
                max_healthy_utilization=float(r["routing"].get("max_healthy_utilization", 0.9)),
            )
        except (KeyError, TypeError) as exc:
            raise ValueError(f"invalid controller configuration: {exc!r}") from exc
        config = cls(timing=timing, safety=safety, reactive=reactive, analyze=analyze, fallback=fallback)
        config._validate()
        return config

    def _validate(self) -> None:
        t, h, fc = self.timing, self.reactive.humidity, self.reactive.free_cooling
        a, fan = self.analyze, self.analyze.fan
        if a.min_trend_samples < 2 or a.trend_window_s <= 0 or a.min_slope <= 0 or not 0 <= a.min_r2 <= 1:
            raise ValueError("analyze: invalid trend parameters")
        if not 0 < a.dh_critical_s < a.dh_warning_s:
            raise ValueError("analyze: 0 < dh_critical_s < dh_warning_s required")
        if not a.t_alert < self.safety.t_critical:
            raise ValueError("analyze: t_alert must be below safety.t_critical")
        if abs(fan.w_rpm + fan.w_thermal - 1) > 1e-9 or fan.w_thermal >= fan.suspect_confidence:
            raise ValueError("analyze.fan: w_rpm + w_thermal must be 1 and thermal evidence alone "
                             "must not reach suspect_confidence (w_thermal < suspect_confidence)")
        if fan.detect_samples < 1 or not 0 < fan.rpm_ratio_min < 1:
            raise ValueError("analyze.fan: detect_samples >= 1 and 0 < rpm_ratio_min < 1 required")
        if not 0 <= self.reactive.fan_boost_on_suspect <= 1:
            raise ValueError("reactive.fan_boost_on_suspect must be in [0, 1]")
        if not 0 < self.reactive.max_healthy_utilization <= 1:
            raise ValueError("reactive.routing.max_healthy_utilization must be in (0, 1]")
        fb = self.fallback
        levels = list(fb.throttle_levels)
        if not levels or levels != sorted(levels, reverse=True) or levels[0] != 1.0 or levels[-1] <= 0:
            raise ValueError("fallback.throttle_levels must be decreasing, start at 1.0 and stay > 0")
        if fb.exit_calm_cycles < 1 or fb.horizon_steps < 1 or fb.hot_margin < 0:
            raise ValueError("fallback: exit_calm_cycles >= 1, horizon_steps >= 1, hot_margin >= 0 required")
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
