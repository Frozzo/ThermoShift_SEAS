# ============================================================================
# Ruolo nel sistema: fase PLAN del MAPE-K, cioe' le strategie che decidono i comandi.
# strategy.py -> interfaccia comune (Strategy Pattern) e costruzione della strategia scelta;
# reactive.py -> strategia reattiva a soglie (la baseline di confronto);
# fallback.py -> Fallback Safety-First, che "avvolge" qualunque strategia e prende il comando in emergenza.
# ============================================================================
"""Plan phase of the MAPE-K loop (decision strategies)."""

from master_ap.plan.strategy import ControlStrategy, Decision, build_strategy

__all__ = ["ControlStrategy", "Decision", "build_strategy"]
