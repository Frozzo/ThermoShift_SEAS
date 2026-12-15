"""The MAPE loop of the Autonomic Master (Spec §3).

One call to :meth:`MapeLoop.run_once` = one poll of the Knowledge. A decision is
taken only when the observed simulated time has advanced by at least one
control period since the previous decision (P4): the loop is paced by the
simulated world, not by the wall clock, so it behaves the same at any SIM_SPEEDUP.

    Knowledge (InfluxDB) ─► Analyze ─► Plan (Strategy) ─► Dispatcher ─► commands/#
                                                     └──► adaptation/plan (Knowledge, via Telegraf)
"""

from __future__ import annotations

import logging
import time
from typing import Callable, Protocol

from thermoshift_core import topics
from thermoshift_core.messaging import encode

from master_ap.analyze import AnalysisResult, Analyzer
from master_ap.config import ControllerConfig
from master_ap.execute import CommandDispatcher
from master_ap.knowledge import KnowledgeSnapshot, KnowledgeUnavailable
from master_ap.plan import ControlStrategy, Decision

log = logging.getLogger(__name__)

Publisher = Callable[[str, bytes], None]


class KnowledgeReader(Protocol):
    def snapshot(self) -> KnowledgeSnapshot: ...


class MapeLoop:
    def __init__(
        self,
        reader: KnowledgeReader,
        analyzer: Analyzer,
        strategy: ControlStrategy,
        dispatcher: CommandDispatcher,
        publish: Publisher,
        config: ControllerConfig,
        run_id: str,
    ) -> None:
        self.reader = reader
        self.analyzer = analyzer
        self.strategy = strategy
        self.dispatcher = dispatcher
        self.publish = publish
        self.timing = config.timing
        self.run_id = run_id
        self.cycle = 0
        self.last_decision_time: float | None = None
        self.skipped: dict[str, int] = {"unavailable": 0, "stale": 0}

    # ------------------------------------------------------------------ #
    def run_once(self) -> Decision | None:
        try:
            snap = self.reader.snapshot()
        except KnowledgeUnavailable as exc:
            self.skipped["unavailable"] += 1
            log.warning("no decision: Knowledge unavailable (%s)", exc)
            return None
        if snap.age_s > self.timing.stale_after_s:
            self.skipped["stale"] += 1
            log.warning("no decision: Knowledge stale (latest data %.1fs old > %.1fs)",
                        snap.age_s, self.timing.stale_after_s)
            return None

        last = self.last_decision_time
        if last is not None and snap.sim_time < last:
            log.warning("simulated time went back (%.0fs -> %.0fs): new run, resetting the loop",
                        last, snap.sim_time)
            self.last_decision_time = last = None
            self.cycle = 0
        if last is not None and snap.sim_time - last < self.timing.period_s:
            return None  # not yet time for a new decision
        return self._decide(snap)

    def _decide(self, snap: KnowledgeSnapshot) -> Decision:
        t0 = time.perf_counter()
        analysis: AnalysisResult = self.analyzer.analyze(snap)
        decision = self.strategy.decide(snap, analysis)
        decision_ms = (time.perf_counter() - t0) * 1000.0

        force = self.cycle % self.timing.resync_every == 0  # first cycle and periodic resync
        sent = self.dispatcher.dispatch(decision.control, snap.sim_time, force=force)
        self.publish(topics.ADAPTATION_PLAN, encode(self._adaptation_record(snap, decision, decision_ms, len(sent))))

        log.info("cycle %d t=%.0fs [%s%s] %s", self.cycle, snap.sim_time, decision.strategy,
                 " EMERGENCY" if decision.emergency else "", " | ".join(decision.rationale))
        self.last_decision_time = snap.sim_time
        self.cycle += 1
        return decision

    def _adaptation_record(self, snap: KnowledgeSnapshot, d: Decision, decision_ms: float,
                           n_commands: int) -> dict:
        """Adaptation Data Model entry (Spec §2.2): what was decided, by whom, why."""
        u = d.control
        record = {
            "run_id": self.run_id,
            "sim_time": snap.sim_time,
            "cycle": self.cycle,
            "strategy": d.strategy,
            "emergency": int(d.emergency),
            "decision_ms": round(decision_ms, 3),
            "n_commands": n_commands,
            "p_comp": u.p_comp, "v_crac": u.v_crac, "u_hum": u.u_hum, "u_dehum": u.u_dehum, "a_fc": u.a_fc,
            "rationale": "; ".join(d.rationale),
        }
        for i in range(3):
            record[f"w_{i + 1}"] = u.weights[i]
            record[f"f_cpu_{i + 1}"] = u.f_cpu[i]
            record[f"v_fan_{i + 1}"] = u.v_fan[i]
        return record
