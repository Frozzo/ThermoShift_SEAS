# ============================================================================
# Ruolo nel sistema: lo "Strategy Pattern" del Plan.
# Ogni strategia espone lo stesso metodo decide(fotografia, analisi) -> Decision. Il ciclo MAPE
# non sa quale strategia sta usando: si sceglie con MASTER_STRATEGY. Cosi' la baseline reattiva e il
# Planner a utilita' (Iterazione 2) girano sulla stessa infrastruttura e il confronto e' equo.
# build_strategy avvolge sempre la strategia scelta con il Fallback Safety-First (SafeStrategy).
# ============================================================================
"""Plan phase: the Strategy Pattern (Spec §6.1).

Every decision policy implements ``ControlStrategy.decide(snapshot, analysis)``
and returns a ``Decision``. The MAPE loop does not know which policy it runs:
the reactive baseline (step 1.5) and the utility-based Planner (step 2.4) are
interchangeable through ``MASTER_STRATEGY``, on the same infrastructure — which
is what makes the comparison of Spec §7 fair.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from thermoshift_core import ControlVector, PhysicsParams

from master_ap.analyze import AnalysisResult
from master_ap.config import ControllerConfig
from master_ap.knowledge import KnowledgeSnapshot


# Una decisione: il vettore completo dei comandi + chi l'ha presa + se in emergenza + perche'.
@dataclass(frozen=True)
class Decision:
    control: ControlVector                   # the full control vector u(k)
    strategy: str                            # name of the policy that produced it
    emergency: bool = False                  # safety-first fallback active (step 1.7)
    rationale: tuple[str, ...] = field(default_factory=tuple)  # human-readable reasons


class ControlStrategy(ABC):
    name: str = ""

    @abstractmethod
    def decide(self, snapshot: KnowledgeSnapshot, analysis: AnalysisResult) -> Decision:
        """Compute the control vector u(k) from the observed state and the analysis."""


def build_strategy(name: str, config: ControllerConfig, params: PhysicsParams,
                   safe: bool = True) -> ControlStrategy:
    """Build the named strategy, wrapped by the Safety-First decorator (step 1.7) unless ``safe=False``."""
    from master_ap.plan.fallback import SafeStrategy, SafetyFirstFallback
    from master_ap.plan.reactive import ReactiveThresholdStrategy

    registry = {ReactiveThresholdStrategy.name: lambda: ReactiveThresholdStrategy(config, params)}
    if name not in registry:
        raise ValueError(f"unknown strategy {name!r}; available: {sorted(registry)}")
    inner = registry[name]()
    if not safe:
        return inner
    return SafeStrategy(inner, SafetyFirstFallback(config, params), config.fallback.exit_calm_cycles)
