# ============================================================================
# Ruolo nel sistema: pacchetto del container "sim-uncertainty" = L'AMBIENTE E GLI IMPREVISTI.
# Non simula la sala: decide meteo esterno, traffico in arrivo e guasti, secondo uno scenario YAML.
# Contiene: profili dei segnali (profiles.py), lettura degli scenari (scenario.py),
#           logica di invio sincronizzata con l'orologio della sala (injector.py), avvio (main.py).
# ============================================================================
"""ThermoShift DC uncertainty injector: exogenous disturbances d(k) and fan faults (Spec §1.1, §6.2)."""

__version__ = "0.1.0"
