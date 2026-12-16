# ============================================================================
# Ruolo nel sistema: FALLBACK SAFETY-FIRST, la rete di sicurezza del Plan.
# SafeStrategy "avvolge" la strategia normale (pattern Decorator):
#   - in condizioni normali passa la decisione della strategia normale;
#   - al primo ALLARME CRITICO dell'Analyze entra in emergenza (SafetyFirstFallback.apply):
#       CRAC e ventole al 100 %, serranda aperta solo se l'aria esterna aiuta,
#       umidificatore/deumidificatore al 100 % se l'umidita' e' vicina ai limiti,
#       CPU rallentata sui rack piu' caldi;
#   - esce dall'emergenza solo dopo 3 decisioni consecutive senza allarmi (isteresi).
# Il livello di rallentamento CPU si sceglie con la FISICA CONDIVISA: si simulano i prossimi 30 s
# (6 passi) per ogni livello candidato {100, 80, 60, 40, 20 %} e si prende il livello piu' alto che
# tiene il rack sotto i 33 gradi. Le previsioni partono dalle misure e assumono disturbi costanti.
# ============================================================================
"""Safety-First fallback (Spec §5.1) and the ``SafeStrategy`` decorator.

``SafeStrategy`` wraps ANY ``ControlStrategy`` (reactive baseline today, utility
Planner in step 2.4). As soon as Analyze raises a critical alert, the inner
strategy is overridden by the emergency mode of ``SafetyFirstFallback``:

* CRAC compressor and fans at 100 %, all rack fans at 100 %;
* free-cooling dampers fully open only if the outdoor air is favourable
  (cold enough and with acceptable humidity), otherwise closed;
* humidifier / dehumidifier at 100 % when RH_in is close to its critical limits;
* preventive CPU throttling on the hottest racks, choosing the level that
  "minimizes the threshold exceedance": every candidate level is simulated with
  the SHARED physical model (thermoshift_core.step, vectorized over the
  candidates) and the highest level that keeps T_in below t_alert is chosen.

Exit with hysteresis: the emergency ends only after ``exit_calm_cycles``
consecutive decisions without critical alerts (no chattering in/out of it).
"""

from __future__ import annotations

import logging
from dataclasses import replace

import numpy as np

from thermoshift_core import ControlVector, PhysicsParams, step
from thermoshift_core.models import ControlArrays, DisturbanceArrays, PlantArrays

from master_ap.analyze import AnalysisResult
from master_ap.config import ControllerConfig
from master_ap.knowledge import KnowledgeSnapshot
from master_ap.plan.strategy import ControlStrategy, Decision

log = logging.getLogger(__name__)


class SafetyFirstFallback:
    def __init__(self, config: ControllerConfig, params: PhysicsParams) -> None:
        self.cfg = config.fallback
        self.safety = config.safety
        self.t_alert = config.analyze.t_alert
        self.fc = config.reactive.free_cooling
        self.hum = config.reactive.humidity
        self.params = params

    # ------------------------------------------------------------------ #
    # La decisione di emergenza completa.
    def apply(self, s: KnowledgeSnapshot, analysis: AnalysisResult,
              base: ControlVector) -> tuple[ControlVector, list[str]]:
        why = ["EMERGENCY: CRAC 100%, rack fans 100%"]
        why += [f"alert {a.kind}: {a.message}" for a in analysis.alerts]
        a_fc = self._dampers(s, why)
        u_hum, u_dehum = self._humidity(s, analysis, base, why)
        control = replace(base, v_fan=(1.0, 1.0, 1.0), p_comp=1.0, v_crac=1.0,
                          u_hum=u_hum, u_dehum=u_dehum, a_fc=a_fc)
        control = replace(control, f_cpu=self._throttle(s, analysis, control, why))
        return control, why

    # ------------------------------------------------------------------ #
    def _dampers(self, s: KnowledgeSnapshot, why: list[str]) -> float:
        fc, hum = self.fc, self.hum
        rh_in, rh_ext = s.crac.rh_in, s.outdoor.rh_ext
        favourable = (
            s.min_t_in - s.outdoor.t_ext >= fc.min_delta_t
            and fc.rh_ext_min <= rh_ext <= fc.rh_ext_max
            and not (rh_in < hum.hum_off_above and rh_ext < rh_in)
            and not (rh_in > hum.dehum_off_below and rh_ext > rh_in)
        )
        why.append("dampers fully OPEN (outdoor air favourable)" if favourable
                   else "dampers CLOSED (outdoor air unfavourable)")
        return 1.0 if favourable else 0.0

    def _humidity(self, s: KnowledgeSnapshot, analysis: AnalysisResult, base: ControlVector,
                  why: list[str]) -> tuple[float, float]:
        if not any(a.kind == "RH_CRITICAL" for a in analysis.alerts):
            return base.u_hum, base.u_dehum
        mid = (self.safety.rh_critical_low + self.safety.rh_critical_high) / 2
        if s.crac.rh_in < mid:
            why.append(f"humidifier 100% (RH_in={s.crac.rh_in:.1f}%)")
            return 1.0, 0.0
        why.append(f"dehumidifier 100% (RH_in={s.crac.rh_in:.1f}%)")
        return 0.0, 1.0

    # ------------------------------------------------------------------ #
    # Quali rack rallentare: quelli in allarme o vicini alla soglia.
    def hot_racks(self, s: KnowledgeSnapshot, analysis: AnalysisResult) -> list[int]:
        """Racks with a thermal alert or within hot_margin of t_alert (0-based indices)."""
        alerted = {a.rack_id for a in analysis.alerts if a.rack_id is not None}
        return [i for i, r in enumerate(s.racks)
                if r.rack_id in alerted or r.t_in >= self.t_alert - self.cfg.hot_margin]

    # Previsione "cosa succederebbe se...": tutti i livelli candidati simulati insieme (vettorizzato).
    def predict(self, s: KnowledgeSnapshot, analysis: AnalysisResult,
                control: ControlVector, hot: list[int]) -> np.ndarray:
        """Predicted FUTURE T_in for every throttle level: shape (levels, horizon_steps, racks).

        Candidate k applies throttle_levels[k] to all hot racks: rack dynamics are
        decoupled for given routing weights, so each hot rack can then pick its own level.
        """
        levels = np.array(self.cfg.throttle_levels)
        n = len(levels)
        f_cpu = np.tile(np.array(control.f_cpu, dtype=float), (n, 1))
        f_cpu[:, hot] = levels[:, None]
        base = control.to_arrays()
        batch = ControlArrays(
            weights=np.tile(base.weights, (n, 1)), f_cpu=f_cpu, v_fan=np.tile(base.v_fan, (n, 1)),
            p_comp=np.full(n, control.p_comp), v_crac=np.full(n, control.v_crac),
            u_hum=np.full(n, control.u_hum), u_dehum=np.full(n, control.u_dehum), a_fc=np.full(n, control.a_fc),
        )
        # physical fan state as BELIEVED by the Master: suspect fans are considered stopped
        fan_ok = np.array([0.0 if (r.fan_ok == 0 or r.rack_id in analysis.suspect_fans) else 1.0
                           for r in s.racks])
        state = PlantArrays(t_in=np.array(s.t_in), queue=np.array([r.queue_len for r in s.racks]),
                            fan_ok=fan_ok, rh_in=np.array(s.crac.rh_in))
        dist = DisturbanceArrays(lambda_in=np.array(s.workload.lambda_in), t_ext=np.array(s.outdoor.t_ext),
                                 rh_ext=np.array(s.outdoor.rh_ext))
        # 6 passi da 5 s con la stessa funzione step usata dal simulatore.
        trajectory = []
        for _ in range(self.cfg.horizon_steps):
            state = step(state, batch, dist, self.params).next_state
            trajectory.append(state.t_in)
        return np.stack(trajectory, axis=1)

    # Quanto (e per quanto) la temperatura prevista supera la soglia: 0 = mai.
    def exceedance(self, trajectory: np.ndarray) -> np.ndarray:
        """Threshold exceedance Σ_k max(0, T_in(k) − t_alert) over the future: shape (levels, racks)."""
        return np.sum(np.maximum(0.0, trajectory - self.t_alert), axis=1)

    def _throttle(self, s: KnowledgeSnapshot, analysis: AnalysisResult, control: ControlVector,
                  why: list[str]) -> tuple[float, float, float]:
        hot = self.hot_racks(s, analysis)
        if not hot:
            return control.f_cpu
        levels = self.cfg.throttle_levels
        trajectory = self.predict(s, analysis, control, hot)
        exceed = self.exceedance(trajectory)
        f_cpu = list(control.f_cpu)
        for i in hot:
            # "the action that minimizes the threshold exceedance" (Spec §5.1): the highest level
            # with zero predicted exceedance; otherwise the minimum exceedance (ties → highest level,
            # np.argmin returns the first index and levels are sorted from the highest)
            zero = np.flatnonzero(exceed[:, i] == 0)
            k = int(zero[0]) if zero.size else int(np.argmin(exceed[:, i]))
            f_cpu[i] = levels[k]
            why.append(f"rack {i + 1} f_cpu={levels[k]:.1f} (predicted max T_in "
                       f"{trajectory[k, :, i].max():.1f}°C, exceedance {exceed[k, i]:.2f}°C·step "
                       f"over {self.cfg.horizon_steps * self.params.dt:.0f}s)")
        return tuple(f_cpu)  # type: ignore[return-value]


# Il Decorator: decide quando usare la strategia normale e quando l'emergenza.
class SafeStrategy(ControlStrategy):
    """Decorator: inner strategy in normal operation, Safety-First fallback on critical alerts."""

    def __init__(self, inner: ControlStrategy, fallback: SafetyFirstFallback, exit_calm_cycles: int) -> None:
        self.inner = inner
        self.fallback = fallback
        self.exit_calm_cycles = exit_calm_cycles
        self.name = inner.name
        self.active = False
        self.calm_cycles = 0
        self.activations = 0

    def decide(self, snapshot: KnowledgeSnapshot, analysis: AnalysisResult) -> Decision:
        base = self.inner.decide(snapshot, analysis)
        if analysis.critical:
            if not self.active:
                self.activations += 1
                log.warning("EMERGENCY MODE ON (activation #%d): %s", self.activations,
                            "; ".join(a.message for a in analysis.alerts))
            self.active, self.calm_cycles = True, 0
        elif self.active:
            self.calm_cycles += 1
            if self.calm_cycles >= self.exit_calm_cycles:
                self.active = False
                log.warning("EMERGENCY MODE OFF after %d calm cycles", self.calm_cycles)
                return replace(base, rationale=(f"emergency cleared after {self.calm_cycles} calm cycles",)
                               + base.rationale)

        if not self.active:
            return base
        control, why = self.fallback.apply(snapshot, analysis, base.control)
        if not analysis.critical:
            why.insert(0, f"emergency hold ({self.calm_cycles}/{self.exit_calm_cycles} calm cycles)")
        return Decision(control=control, strategy=base.strategy, emergency=True, rationale=tuple(why))
