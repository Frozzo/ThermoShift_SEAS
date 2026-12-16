# ============================================================================
# Ruolo nel sistema: IL CICLO MAPE-K del Master. Qui le fasi vengono eseguite in ordine.
# Cosa fa a ogni chiamata di run_once():
#   1. legge la fotografia della sala dalla Knowledge (InfluxDB);
#      se i dati mancano o sono vecchi -> NON decide (meglio nessuna decisione che una alla cieca);
#   2. se dall'ultima decisione non sono passati 15 s SIMULATI -> aspetta;
#   3. altrimenti _decide():
#        Analyze  -> pubblica metriche, sintomi e allarmi (topic analysis/events/alerts);
#        Plan     -> la strategia sceglie il nuovo vettore di comandi;
#        Execute  -> il dispatcher spedisce i comandi cambiati (topic commands/*);
#        Knowledge-> pubblica il "registro di adattamento" della decisione (topic adaptation/plan).
# Il ritmo segue il tempo simulato, quindi il comportamento e' lo stesso a qualunque SIM_SPEEDUP.
# ============================================================================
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

from master_ap.analyze import AnalysisResult, Analyzer, analysis_messages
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
            # MONITOR (lato Master): ultima fotografia della sala + storico recente.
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
        # Una decisione ogni period_s secondi simulati (15 s = 3 passi della sala).
        if last is not None and snap.sim_time - last < self.timing.period_s:
            return None  # not yet time for a new decision
        return self._decide(snap)

    def _decide(self, snap: KnowledgeSnapshot) -> Decision:
        t0 = time.perf_counter()
        # ANALYZE: dai numeri alle diagnosi.
        analysis: AnalysisResult = self.analyzer.analyze(snap)
        analysis_ms = (time.perf_counter() - t0) * 1000.0
        # Analyze -> Plan / Knowledge: metrics, symptoms, alerts (Spec §2.2)
        for topic, payload in analysis_messages(analysis, self.run_id, snap.sim_time):
            self.publish(topic, encode(payload))
        for s in analysis.symptoms:
            log.warning("SYMPTOM %s: %s", s.type, s.message)
        for a in analysis.alerts:
            log.warning("ALERT %s [%s]: %s", a.kind, a.level, a.message)

        # PLAN: la strategia (oggi reattiva, avvolta dal Fallback Safety-First) sceglie i comandi.
        decision = self.strategy.decide(snap, analysis)
        decision_ms = (time.perf_counter() - t0) * 1000.0

        # EXECUTE: spedisce solo i comandi cambiati; ogni resync_every decisioni li rimanda tutti
        # (cosi' uno Slave riavviato ritrova lo stato giusto).
        force = self.cycle % self.timing.resync_every == 0  # first cycle and periodic resync
        sent = self.dispatcher.dispatch(decision.control, snap.sim_time, force=force)
        record = self._adaptation_record(snap, decision, decision_ms, len(sent))
        record.update(analysis_ms=round(analysis_ms, 3), n_alerts=len(analysis.alerts),
                      suspect_fans=len(analysis.suspect_fans),
                      emergency_activations=getattr(self.strategy, "activations", 0))
        # KNOWLEDGE: registro della decisione (cosa, chi, perche', quanto tempo di calcolo) -> bucket "adaptation".
        self.publish(topics.ADAPTATION_PLAN, encode(record))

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
