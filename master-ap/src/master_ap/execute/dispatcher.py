# ============================================================================
# Ruolo nel sistema: traduce la decisione in comandi MQTT, uno per risorsa.
# Cosa fa: divide il vettore di comandi in 6 messaggi (loadbalancer, crac, freecooling, rack/1-3),
#          li confronta con gli ultimi inviati e pubblica SOLO quelli cambiati (meno traffico, e
#          la stabilita' degli attuatori diventa misurabile). Periodicamente li rimanda tutti (resync).
# Ogni comando porta run_id, source, numero di sequenza e sim_time.
# Comunica con: Mosquitto (topic thermoshift/commands/...), ascoltati dagli Slave di sim-datacenter.
# ============================================================================
"""Execute dispatch: turn a ``ControlVector`` into per-resource commands (Spec §2.1).

The physical execution happens in the slaves' effectors (decentralized Execute);
the dispatcher only publishes the commands. It sends **only the commands that
changed** since the last dispatch (less traffic, and it makes actuator stability
measurable), plus a periodic full resync to recover slaves that restarted and
lost their state.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from thermoshift_core import ControlVector, topics
from thermoshift_core.messaging import encode
from thermoshift_core.models import N_RACKS

log = logging.getLogger(__name__)

Publisher = Callable[[str, bytes], None]
_TOL = 1e-3


# Vettore di comandi -> {topic: contenuto del comando}.
def commands_for(control: ControlVector) -> dict[str, dict[str, Any]]:
    """Map a control vector to the effector payloads of Spec §2.1 (topic -> command)."""
    cmds: dict[str, dict[str, Any]] = {
        topics.COMMANDS_LOADBALANCER: {"weights": [round(w, 4) for w in control.weights]},
        topics.COMMANDS_CRAC: {"p_comp": round(control.p_comp, 4), "v_crac": round(control.v_crac, 4),
                               "u_hum": round(control.u_hum, 4), "u_dehum": round(control.u_dehum, 4)},
        topics.COMMANDS_FREECOOLING: {"a_fc": round(control.a_fc, 4)},
    }
    for i in range(N_RACKS):
        cmds[topics.commands_rack(i + 1)] = {"f_cpu": round(control.f_cpu[i], 4),
                                             "v_fan": round(control.v_fan[i], 4)}
    return cmds


def _same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    def flat(d):
        out = []
        for k in sorted(d):
            v = d[k]
            out.extend(v if isinstance(v, list) else [v])
        return out
    fa, fb = flat(a), flat(b)
    return len(fa) == len(fb) and all(abs(x - y) <= _TOL for x, y in zip(fa, fb))


class CommandDispatcher:
    def __init__(self, publish: Publisher, run_id: str) -> None:
        self.publish = publish
        self.run_id = run_id
        self._last_sent: dict[str, dict[str, Any]] = {}
        self._seq = 0

    def dispatch(self, control: ControlVector, sim_time: float, force: bool = False) -> list[str]:
        """Publish the changed commands (all of them if ``force``); return the topics used."""
        sent = []
        for topic, cmd in commands_for(control).items():
            if not force and topic in self._last_sent and _same(cmd, self._last_sent[topic]):
                continue
            self._seq += 1
            payload = {**cmd, "run_id": self.run_id, "source": "master-ap",
                       "seq": self._seq, "sim_time": sim_time}
            self.publish(topic, encode(payload))
            self._last_sent[topic] = cmd
            sent.append(topic)
        if sent:
            log.info("dispatched %d command(s)%s: %s", len(sent), " [resync]" if force else "",
                     ", ".join(t.removeprefix("thermoshift/commands/") for t in sent))
        return sent
