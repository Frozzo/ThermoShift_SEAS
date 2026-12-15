"""Analyze phase.

Step 1.5: placeholder returning an empty result, so that the MAPE loop and the
strategy interface already carry an ``AnalysisResult``. Step 1.6 adds thermal
trends, disaster horizon and fan coherence diagnostics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from master_ap.knowledge.snapshot import KnowledgeSnapshot


@dataclass(frozen=True)
class AnalysisResult:
    symptoms: tuple[Any, ...] = field(default_factory=tuple)
    alerts: tuple[Any, ...] = field(default_factory=tuple)
    # racks the Plan must treat as having a failed fan (reported flag or diagnostics)
    suspect_fans: frozenset[int] = field(default_factory=frozenset)


class Analyzer:
    def analyze(self, snapshot: KnowledgeSnapshot) -> AnalysisResult:
        suspect = frozenset(r.rack_id for r in snapshot.racks if r.fan_ok == 0)
        return AnalysisResult(suspect_fans=suspect)
