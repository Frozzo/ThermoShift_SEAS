# ============================================================================
# Ruolo nel sistema: il "vocabolario" dei dati della sala, condiviso da tutti i servizi.
# Cosa fa: definisce le strutture che descrivono
#   - lo STATO della sala      (temperature dei rack, code, ventole integre, umidita');
#   - i COMANDI agli attuatori (quote di traffico, CPU, ventole, CRAC, serranda);
#   - i DISTURBI esterni       (traffico in arrivo, temperatura e umidita' esterne).
# Ogni concetto esiste in due forme:
#   - "scalare" (PlantState, ControlVector, Disturbances): oggetti leggibili, usati nei messaggi;
#   - "array"   (PlantArrays, ...): contenitori NumPy usati dalle equazioni in physics.py,
#     che permettono di calcolare in un colpo solo 1 sala o N piani alternativi.
# Chi lo usa: tutti (simulatore, Slave, Master, test).
# ============================================================================
"""Typed data model of the plant (Spec §1.2).

Two representations of the same concepts coexist:

* **scalar dataclasses** (``PlantState``, ``ControlVector``, ``Disturbances``):
  immutable, readable objects used by the services (slaves, strategies, payloads);
* **array dataclasses** (``PlantArrays``, ``ControlArrays``, ``DisturbanceArrays``):
  NumPy containers consumed by :func:`thermoshift_core.physics.step`.

Array shape convention: every field has arbitrary *batch* dimensions ``(...)``;
per-rack fields have an extra trailing axis of size ``N_RACKS``. A single plant
has batch shape ``()``; N candidate plans evaluated by the Planner have batch
shape ``(N,)``. NumPy broadcasting lets a single state be combined with N plans.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

N_RACKS = 3

Vec3 = tuple[float, float, float]


def _vec3(values, name: str) -> Vec3:
    vals = tuple(float(v) for v in values)
    if len(vals) != N_RACKS:
        raise ValueError(f"{name} must have {N_RACKS} elements, got {len(vals)}")
    return vals  # type: ignore[return-value]


def _clip01(x: float) -> float:
    return min(1.0, max(0.0, float(x)))


# --------------------------------------------------------------------------- #
# Array containers (vector form)
# --------------------------------------------------------------------------- #
# Stato della sala in forma vettoriale: l'input/output delle equazioni fisiche.
@dataclass(frozen=True, eq=False)
class PlantArrays:
    """Plant state x(k) in vector form.

    t_in   (..., 3)  rack inlet temperature [°C]
    queue  (..., 3)  local queue length [job]
    fan_ok (..., 3)  physical fan integrity F_ok ∈ {0, 1}
    rh_in  (...)     room relative humidity [%RH]
    """

    t_in: np.ndarray
    queue: np.ndarray
    fan_ok: np.ndarray
    rh_in: np.ndarray


# Comandi in forma vettoriale: valori tra 0 (spento) e 1 (massimo).
@dataclass(frozen=True, eq=False)
class ControlArrays:
    """Control vector u(k) in vector form (all values normalized in [0, 1]).

    weights (..., 3)  routing weights w_r,i (sum = 1)
    f_cpu   (..., 3)  CPU frequency scaling
    v_fan   (..., 3)  rack fan speed
    p_comp, v_crac, u_hum, u_dehum, a_fc  (...)  CRAC and free-cooling actuators
    """

    weights: np.ndarray
    f_cpu: np.ndarray
    v_fan: np.ndarray
    p_comp: np.ndarray
    v_crac: np.ndarray
    u_hum: np.ndarray
    u_dehum: np.ndarray
    a_fc: np.ndarray


# Disturbi esterni in forma vettoriale: decisi da sim-uncertainty, mai dal Master.
@dataclass(frozen=True, eq=False)
class DisturbanceArrays:
    """Exogenous disturbances d(k): lambda_in [job/s], t_ext [°C], rh_ext [%RH]."""

    lambda_in: np.ndarray
    t_ext: np.ndarray
    rh_ext: np.ndarray


# --------------------------------------------------------------------------- #
# Scalar dataclasses (object form)
# --------------------------------------------------------------------------- #
# Stato "leggibile" di un'unica sala (usato dal simulatore per lo stato iniziale e nei test).
@dataclass(frozen=True, slots=True)
class PlantState:
    """Observable internal state of the Data Center at step k."""

    t_in: Vec3
    queue: Vec3
    fan_ok: tuple[int, int, int]
    rh_in: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "t_in", _vec3(self.t_in, "t_in"))
        object.__setattr__(self, "queue", _vec3(self.queue, "queue"))
        fan_ok = tuple(int(bool(v)) for v in self.fan_ok)
        if len(fan_ok) != N_RACKS:
            raise ValueError(f"fan_ok must have {N_RACKS} elements")
        object.__setattr__(self, "fan_ok", fan_ok)
        object.__setattr__(self, "rh_in", float(self.rh_in))

    def to_arrays(self) -> PlantArrays:
        return PlantArrays(
            t_in=np.array(self.t_in, dtype=float),
            queue=np.array(self.queue, dtype=float),
            fan_ok=np.array(self.fan_ok, dtype=float),
            rh_in=np.array(self.rh_in, dtype=float),
        )

    @classmethod
    def from_arrays(cls, arr: PlantArrays) -> PlantState:
        """Build a scalar state from arrays with batch shape ``()``."""
        if np.shape(arr.rh_in) != ():
            raise ValueError("from_arrays requires a single (unbatched) state")
        return cls(
            t_in=tuple(np.asarray(arr.t_in, dtype=float).tolist()),
            queue=tuple(np.asarray(arr.queue, dtype=float).tolist()),
            fan_ok=tuple(int(round(v)) for v in np.asarray(arr.fan_ok).tolist()),
            rh_in=float(arr.rh_in),
        )


# Il set completo di comandi in vigore. I valori di default sono quelli con cui parte la sala
# prima che il Master mandi il primo comando.
@dataclass(frozen=True, slots=True)
class ControlVector:
    """Control vector u(k) sent to the effectors (Spec §1.2, §2.1)."""

    weights: Vec3 = (1 / 3, 1 / 3, 1 / 3)
    f_cpu: Vec3 = (1.0, 1.0, 1.0)
    v_fan: Vec3 = (0.5, 0.5, 0.5)
    p_comp: float = 0.5
    v_crac: float = 0.5
    u_hum: float = 0.0
    u_dehum: float = 0.0
    a_fc: float = 0.0

    def __post_init__(self) -> None:
        for name in ("weights", "f_cpu", "v_fan"):
            object.__setattr__(self, name, _vec3(getattr(self, name), name))
        for name in ("p_comp", "v_crac", "u_hum", "u_dehum", "a_fc"):
            object.__setattr__(self, name, float(getattr(self, name)))

    # Usato dagli Slave (effettori) prima di applicare un comando: rende il comando
    # fisicamente possibile invece di rifiutarlo.
    def sanitized(self, f_cpu_min: float = 0.1) -> ControlVector:
        """Return a physically admissible copy of this control vector.

        * every actuator is clipped to [0, 1], ``f_cpu`` to ``[f_cpu_min, 1]``;
        * routing weights: negatives become 0, then they are renormalized to sum 1
          preserving their proportions (uniform if all are zero);
        * humidifier and dehumidifier are never active together: if both are
          requested, only the stronger command is kept.
        """
        w = [max(0.0, float(v)) for v in self.weights]
        total = sum(w)
        w = [v / total for v in w] if total > 0 else [1 / N_RACKS] * N_RACKS
        u_hum, u_dehum = _clip01(self.u_hum), _clip01(self.u_dehum)
        if u_hum > 0 and u_dehum > 0:
            if u_hum >= u_dehum:
                u_dehum = 0.0
            else:
                u_hum = 0.0
        return replace(
            self,
            weights=tuple(w),
            f_cpu=tuple(min(1.0, max(f_cpu_min, float(v))) for v in self.f_cpu),
            v_fan=tuple(_clip01(v) for v in self.v_fan),
            p_comp=_clip01(self.p_comp),
            v_crac=_clip01(self.v_crac),
            u_hum=u_hum,
            u_dehum=u_dehum,
            a_fc=_clip01(self.a_fc),
        )

    def to_arrays(self) -> ControlArrays:
        return ControlArrays(
            weights=np.array(self.weights, dtype=float),
            f_cpu=np.array(self.f_cpu, dtype=float),
            v_fan=np.array(self.v_fan, dtype=float),
            p_comp=np.array(self.p_comp, dtype=float),
            v_crac=np.array(self.v_crac, dtype=float),
            u_hum=np.array(self.u_hum, dtype=float),
            u_dehum=np.array(self.u_dehum, dtype=float),
            a_fc=np.array(self.a_fc, dtype=float),
        )


# Disturbi di un singolo passo: arrivano a sim-datacenter da sim-uncertainty via MQTT.
@dataclass(frozen=True, slots=True)
class Disturbances:
    """Exogenous disturbances d(k) (Spec §1.2)."""

    lambda_in: float
    t_ext: float
    rh_ext: float

    def __post_init__(self) -> None:
        for name in ("lambda_in", "t_ext", "rh_ext"):
            object.__setattr__(self, name, float(getattr(self, name)))
        if self.lambda_in < 0:
            raise ValueError("lambda_in must be >= 0")

    def to_arrays(self) -> DisturbanceArrays:
        return DisturbanceArrays(
            lambda_in=np.array(self.lambda_in, dtype=float),
            t_ext=np.array(self.t_ext, dtype=float),
            rh_ext=np.array(self.rh_ext, dtype=float),
        )
