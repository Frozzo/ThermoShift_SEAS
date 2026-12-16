# ============================================================================
# Ruolo nel sistema: pacchetto del container "master-ap" = IL CERVELLO (Autonomic Manager).
# Contiene le fasi centralizzate del MAPE-K, una sottocartella per fase:
#   knowledge/ -> lettura della Knowledge (InfluxDB)        [lato Master del Monitor/Knowledge]
#   analyze/   -> diagnosi: tendenze, tempo al limite, ventole anomale, allarmi   [Analyze]
#   plan/      -> strategie di decisione + Fallback Safety-First                  [Plan]
#   execute/   -> spedizione dei comandi agli Slave via MQTT                      [Execute]
#   loop.py    -> il ciclo che mette in fila le fasi; main.py -> avvio; config.py -> impostazioni.
# Regole: legge SOLO da InfluxDB, scrive SOLO su MQTT.
# ============================================================================
"""ThermoShift DC Autonomic Master (master-ap): centralized Analyze + Plan (Spec §3)."""

__version__ = "0.1.0"
