# ============================================================================
# Ruolo nel sistema: STRATEGIA REATTIVA a soglie fisse = la baseline di riferimento.
# Guarda solo lo stato ATTUALE (non prevede nulla) e applica regole semplici:
#   - CRAC: piu' alta la temperatura massima, piu' forte il compressore (bande);
#   - ventole dei rack: in base alla temperatura di ciascun rack (bande);
#   - serranda free cooling: aperta in proporzione a quanto fuori e' piu' fresco, chiusa se
#     l'aria esterna peggiorerebbe l'umidita';
#   - umidificatore/deumidificatore: accensione/spegnimento con isteresi (es. on < 37 %, off >= 40 %);
#   - bilanciatore: piu' traffico ai rack con piu' capacita' e piu' margine termico; i rack con
#     ventola guasta/sospetta vengono esclusi, ma solo finche' i rack sani riescono ad assorbire
#     il traffico (altrimenti si perderebbero job);
#   - CPU sempre al 100 % (il rallentamento spetta al Fallback).
# Le soglie sono in config/controller.yaml. Non ha memoria: l'isteresi usa lo stato degli attuatori
# misurato dalle sonde.
# ============================================================================
"""Reactive baseline with fixed thresholds (Spec §7: reference for the benchmark).

Purely reactive: it looks only at the CURRENT observed state, never predicts.
It is also stateless — the hysteresis uses the actuator state observed through
the probes (e.g. ``u_hum`` reported by the CRAC), so a restart of the Master
does not lose it.

Rules (thresholds in ``config/controller.yaml``):

* CRAC (p_comp, v_crac): steps on max_i T_in,i;
* rack fans v_fan,i: steps on T_in,i;
* free-cooling dampers: proportional to ΔT = min_i T_in,i − T_ext, closed if the
  outdoor air is too dry/humid or would push RH_in away from the dead band;
* humidifier / dehumidifier: hysteresis of Spec §4.1 (objective 3);
* routing weights ∝ capacity μ_i × thermal margin (T_crit − T_in,i), zero for
  racks with a failed/suspect fan;
* f_cpu = 1 (preventive throttling belongs to the safety fallback, step 1.7).
"""

from __future__ import annotations

from thermoshift_core import ControlVector, PhysicsParams

from master_ap.analyze import AnalysisResult
from master_ap.config import ControllerConfig, pick_band
from master_ap.knowledge import KnowledgeSnapshot
from master_ap.plan.strategy import ControlStrategy, Decision


def _clip01(x: float) -> float:
    return min(1.0, max(0.0, x))


class ReactiveThresholdStrategy(ControlStrategy):
    name = "reactive"

    def __init__(self, config: ControllerConfig, params: PhysicsParams) -> None:
        self.cfg = config.reactive
        self.safety = config.safety
        self.capacity = tuple(float(m) for m in params.mu)

    # ------------------------------------------------------------------ #
    def decide(self, snapshot: KnowledgeSnapshot, analysis: AnalysisResult) -> Decision:
        why: list[str] = []
        crac = pick_band(self.cfg.crac_bands, snapshot.max_t_in)
        why.append(f"CRAC p_comp={crac['p_comp']:.2f} v_crac={crac['v_crac']:.2f} (max T_in={snapshot.max_t_in:.1f})")
        v_fan = [pick_band(self.cfg.fan_bands, r.t_in)["v_fan"] for r in snapshot.racks]
        failed = set(analysis.suspect_fans) | {r.rack_id for r in snapshot.racks if r.fan_ok == 0}
        if failed:  # healthy racks absorb the load of the failed one: raise their fans
            boost = self.cfg.fan_boost_on_suspect
            v_fan = [v if r.rack_id in failed else max(v, boost) for v, r in zip(v_fan, snapshot.racks)]
            why.append(f"fan boost >= {boost:.1f} on healthy racks")
        v_fan = tuple(v_fan)
        a_fc = self._dampers(snapshot, why)
        u_hum, u_dehum = self._humidity(snapshot, why)
        weights = self._routing(snapshot, analysis, why)

        control = ControlVector(
            weights=weights,
            f_cpu=(1.0, 1.0, 1.0),
            v_fan=v_fan,
            p_comp=crac["p_comp"],
            v_crac=crac["v_crac"],
            u_hum=u_hum,
            u_dehum=u_dehum,
            a_fc=a_fc,
        )
        return Decision(control=control, strategy=self.name, rationale=tuple(why))

    # ------------------------------------------------------------------ #
    # Serranda del free cooling.
    def _dampers(self, s: KnowledgeSnapshot, why: list[str]) -> float:
        fc, hum = self.cfg.free_cooling, self.cfg.humidity
        rh_in, rh_ext, t_ext = s.crac.rh_in, s.outdoor.rh_ext, s.outdoor.t_ext
        delta_t = s.min_t_in - t_ext
        a = _clip01((delta_t - fc.min_delta_t) / (fc.full_delta_t - fc.min_delta_t))
        if a == 0:
            return 0.0
        if not fc.rh_ext_min <= rh_ext <= fc.rh_ext_max:
            why.append(f"FC closed: RH_ext={rh_ext:.0f}% outside [{fc.rh_ext_min:.0f},{fc.rh_ext_max:.0f}]")
            return 0.0
        # first hygrometric lever (Spec §4.1): never let outdoor air push RH_in further out.
        # Hysteresis (anti-chattering): dampers currently closed reopen only once RH_in has
        # moved back inside the dead band by rh_hysteresis points (uses the OBSERVED position).
        margin = fc.rh_hysteresis if s.outdoor.a_fc == 0 else 0.0
        if rh_in < hum.hum_off_above + margin and rh_ext < rh_in:
            why.append(f"FC closed: RH_in={rh_in:.1f}% low and outdoor air drier")
            return 0.0
        if rh_in > hum.dehum_off_below - margin and rh_ext > rh_in:
            why.append(f"FC closed: RH_in={rh_in:.1f}% high and outdoor air more humid")
            return 0.0
        current = s.outdoor.a_fc
        if 0 < current and a < 1 and abs(a - current) < fc.min_change:
            a = current  # anti-thrashing: ignore small proportional adjustments
        why.append(f"FC a_fc={a:.2f} (ΔT={delta_t:.1f}°C)")
        return round(a, 3)

    # Umidificatore/deumidificatore con isteresi: la soglia di spegnimento e' diversa da quella di
    # accensione, cosi' non si accende e spegne di continuo.
    def _humidity(self, s: KnowledgeSnapshot, why: list[str]) -> tuple[float, float]:
        h = self.cfg.humidity
        rh = s.crac.rh_in
        hum_active, dehum_active = s.crac.u_hum > 0, s.crac.u_dehum > 0

        hum_on = rh < h.hum_off_above if hum_active else rh < h.hum_on_below
        dehum_on = rh > h.dehum_off_below if dehum_active else rh > h.dehum_on_above
        u_hum = (h.strong_level if rh < h.hum_strong_below else h.level) if hum_on else 0.0
        u_dehum = (h.strong_level if rh > h.dehum_strong_above else h.level) if dehum_on else 0.0
        if u_hum:
            why.append(f"humidifier {u_hum:.1f} (RH_in={rh:.1f}%)")
        if u_dehum:
            why.append(f"dehumidifier {u_dehum:.1f} (RH_in={rh:.1f}%)")
        return u_hum, u_dehum

    # Quote di traffico per i 3 rack (bilanciatore).
    def _routing(self, s: KnowledgeSnapshot, analysis: AnalysisResult, why: list[str]) -> tuple[float, float, float]:
        t_crit = self.safety.t_critical
        excluded = set(analysis.suspect_fans) | {r.rack_id for r in s.racks if r.fan_ok == 0}
        raw = [
            0.0 if r.rack_id in excluded else mu * max(0.0, t_crit - r.t_in)
            for r, mu in zip(s.racks, self.capacity)
        ]
        if sum(raw) == 0:  # every rack at the limit: spread evenly over the healthy ones
            raw = [0.0 if r.rack_id in excluded else 1.0 for r in s.racks]
        if sum(raw) == 0:  # no healthy rack at all: keep serving (Hard Goal 2)
            raw = [1.0, 1.0, 1.0]
        total = sum(raw)
        shares = [w / total for w in raw]

        # Hard Goal 1 vs Hard Goal 2 (Spec §4.1): racks with a failed fan are excluded only as far
        # as the healthy racks can absorb the traffic; the excess spills onto the excluded racks
        # (in proportion to their capacity) instead of being dropped.
        spill = self._spill_share(s, excluded)
        if spill > 0:
            # healthy racks are saturated: each one takes exactly max_util × its own capacity
            # (a margin-weighted split could push a single rack beyond its capacity)
            lam, util = s.workload.lambda_in, self.cfg.max_healthy_utilization
            ex_cap = sum(mu for r, mu in zip(s.racks, self.capacity) if r.rack_id in excluded)
            shares = [
                spill * mu / ex_cap if r.rack_id in excluded else util * mu / lam
                for r, mu in zip(s.racks, self.capacity)
            ]
            why.append(f"routing spills {100 * spill:.0f}% to racks {sorted(excluded)} "
                       f"(healthy capacity insufficient for λ={s.workload.lambda_in:.0f} job/s)")
        elif excluded:
            why.append(f"routing excludes racks {sorted(excluded)} (fan failure)")

        weights = [round(w, 3) for w in shares]
        # rounding residual goes to the largest weight (never makes a zero weight non-zero)
        biggest = max(range(len(weights)), key=lambda i: weights[i])
        weights[biggest] = round(weights[biggest] + 1.0 - sum(weights), 3)

        current = s.workload.weights
        if max(abs(w - c) for w, c in zip(weights, current)) < self.cfg.routing_min_change:
            weights = list(current)  # anti-oscillation: ignore small changes
        return tuple(weights)  # type: ignore[return-value]

    # Quanta parte del traffico i rack sani NON riescono ad assorbire (va comunque servita).
    def _spill_share(self, s: KnowledgeSnapshot, excluded: set[int]) -> float:
        """Share of the traffic the healthy racks cannot take at max_healthy_utilization."""
        if not excluded or len(excluded) == len(s.racks):
            return 0.0
        lam = s.workload.lambda_in
        if lam <= 0:
            return 0.0
        healthy_cap = self.cfg.max_healthy_utilization * sum(
            mu for r, mu in zip(s.racks, self.capacity) if r.rack_id not in excluded)
        return max(0.0, min(1.0, (lam - healthy_cap) / lam))
