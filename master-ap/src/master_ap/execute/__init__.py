# ============================================================================
# Ruolo nel sistema: fase EXECUTE (lato Master): spedizione dei comandi agli Slave.
# L'esecuzione fisica avviene negli effettori degli Slave, dentro sim-datacenter.
# ============================================================================
"""Execute dispatch: commands towards the slaves' effectors."""

from master_ap.execute.dispatcher import CommandDispatcher, commands_for

__all__ = ["CommandDispatcher", "commands_for"]
