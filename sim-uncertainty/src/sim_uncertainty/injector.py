# ============================================================================
# Ruolo nel sistema: il "regista" che, a ogni battito d'orologio, dice alla sala cosa succede fuori.
# Cosa fa: quando sim-datacenter pubblica "fine del passo k, istante t":
#   1. calcola i disturbi del passo k+1 (traffico, temperatura e umidita' esterne) e li pubblica
#      su thermoshift/sim/disturbances;
#   2. se e' arrivato il momento di un evento dello scenario (guasto o riparazione ventola),
#      lo pubblica su thermoshift/sim/faults (una sola volta).
# Essendo guidato dall'orologio simulato, gli eventi accadono all'istante simulato esatto
# qualunque sia SIM_SPEEDUP. Telegraf archivia questi messaggi nel bucket "simulation"
# (ground truth per valutare il Master, che non li legge mai).
# ============================================================================
"""The uncertainty injector: reacts to the simulated clock of sim-datacenter.

On every ``thermoshift/sim/clock`` message (end of step k at time t_k) it
publishes the disturbances of step k+1 (time t_k + dt) and fires the fault
events whose time has come. Being driven by the simulated clock, scenarios are
exact in ``sim_time`` whatever the speed-up or the container start-up order.

Independent from paho-mqtt (a ``publish`` callable is injected) for testability.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Mapping

from thermoshift_core import topics
from thermoshift_core.messaging import encode

from sim_uncertainty.scenario import DisturbanceModel, FaultEvent, Scenario

log = logging.getLogger(__name__)

Publisher = Callable[[str, bytes], None]


class UncertaintyInjector:
    def __init__(self, scenario: Scenario, publish: Publisher, run_id: str) -> None:
        self.scenario = scenario
        self.model = DisturbanceModel(scenario)
        self.publish = publish
        self.run_id = run_id
        self._fired: set[int] = set()
        self._last_time: float | None = None

    def on_clock(self, clock: Mapping[str, Any]) -> list[FaultEvent]:
        """Handle a clock tick; return the fault events fired at this tick."""
        try:
            step, t, dt = int(clock["step"]), float(clock["sim_time"]), float(clock["dt"])
        except (KeyError, TypeError, ValueError) as exc:
            log.warning("ignoring malformed clock message %s: %s", dict(clock), exc)
            return []

        # Se la sala e' ripartita da zero, si riparte anche con lo scenario (eventi rigiocati).
        if self._last_time is not None and t < self._last_time:
            # the simulator restarted from k = 0: replay the scenario from the beginning
            log.warning("simulated time went back (%.0fs -> %.0fs): scenario restarted", self._last_time, t)
            self._fired.clear()
        self._last_time = t

        # 1) disturbi del passo successivo
        k_next, t_next = step + 1, t + dt
        d = self.model.at(t_next, k_next)
        self.publish(topics.SIM_DISTURBANCES, encode({
            "run_id": self.run_id,
            "scenario": self.scenario.name,
            "step": k_next,
            "sim_time": t_next,
            "lambda_in": round(d.lambda_in, 4),
            "t_ext": round(d.t_ext, 4),
            "rh_ext": round(d.rh_ext, 4),
        }))

        # 2) eventi dello scenario (guasti/riparazioni) arrivati a scadenza
        fired = []
        for i, ev in enumerate(self.scenario.events):
            if i in self._fired or ev.at_s > t_next:
                continue
            self._fired.add(i)
            fired.append(ev)
            payload = {
                "run_id": self.run_id,
                "scenario": self.scenario.name,
                "sim_time": t_next,
                "at_s": ev.at_s,
                "rack_id": ev.rack_id,
                "action": ev.action,
                "fan_failed": 1 if ev.action == "fail" else 0,  # numeric field for Grafana/KPI
            }
            if ev.mode:
                payload["mode"] = ev.mode
            self.publish(topics.SIM_FAULTS, encode(payload))
            log.warning("t=%.0fs: %s fan of rack %d%s", t_next, ev.action.upper(), ev.rack_id,
                        f" (mode={ev.mode})" if ev.mode else "")
        return fired

    def describe(self) -> str:
        s = self.scenario
        events = ", ".join(f"{e.action}@{e.at_s:.0f}s rack{e.rack_id}" + (f"[{e.mode}]" if e.mode else "")
                           for e in s.events) or "none"
        return (f"scenario '{s.name}' seed={s.seed} start_hour={s.start_hour:g} | "
                f"T_ext≈{s.t_ext.mean:g}±{s.t_ext.amplitude:g} RH_ext≈{s.rh_ext.mean:g}±{s.rh_ext.amplitude:g} "
                f"λ≈{s.lambda_in.mean:g} | events: {events}")
