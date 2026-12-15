"""Discrete thermo-hygrometric dynamics of the Data Center (Spec §1.2–1.3).

All functions are pure and vectorized: per-rack arrays have shape ``(..., 3)``,
room-level arrays have shape ``(...)``. The same :func:`step` advances the
single simulated plant (batch shape ``()``) or evaluates N candidate plans of
the Planner at once (batch shape ``(N,)``).

Thermal dynamics (P1, P9: cooling proportional to the gap towards T_mandata):

    T_in,i(k+1) = T_in,i + dt/tau_i * ( alpha_i U_i f_cpu,i
                                        - beta_i v_fan,i F_ok,i max(0, T_in,i - T_mandata)
                                        - gamma_crac p_comp v_crac max(0, T_in,i - T_mandata)
                                        - gamma_fc a_fc (T_in,i - T_ext) )

Hygrometric dynamics (P2: hygrostat interlock inside the dead band):

    RH_in(k+1) = RH_in + dt/tau_rh * ( eta_fc a_fc (RH_ext - RH_in)
                                       + eta_hum u_hum_eff - eta_dehum u_dehum_eff )
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from thermoshift_core.models import ControlArrays, DisturbanceArrays, PlantArrays
from thermoshift_core.params import PhysicsParams
from thermoshift_core.power import PowerBreakdown, compute_power
from thermoshift_core.workload import workload_step


def _per_rack(x) -> np.ndarray:
    """Add the trailing rack axis to a room-level array so it broadcasts with (..., 3)."""
    return np.asarray(x, dtype=float)[..., np.newaxis]


# --------------------------------------------------------------------------- #
# Elementary equations
# --------------------------------------------------------------------------- #
def effective_humidity_actuation(
    rh_in: np.ndarray, u_hum: np.ndarray, u_dehum: np.ndarray, params: PhysicsParams
) -> tuple[np.ndarray, np.ndarray]:
    """Hygrostat interlock (Spec §1.3).

    The humidifier acts only below the dead band, the dehumidifier only above it:
    inside ``[rh_band_low, rh_band_high]`` both have zero effect and zero power.
    """
    rh_in = np.asarray(rh_in, dtype=float)
    u_hum_eff = np.asarray(u_hum, dtype=float) * (rh_in < params.rh_band_low)
    u_dehum_eff = np.asarray(u_dehum, dtype=float) * (rh_in > params.rh_band_high)
    return u_hum_eff, u_dehum_eff


def thermal_step(
    t_in: np.ndarray,
    util: np.ndarray,
    f_cpu: np.ndarray,
    v_fan: np.ndarray,
    fan_ok: np.ndarray,
    p_comp: np.ndarray,
    v_crac: np.ndarray,
    a_fc: np.ndarray,
    t_ext: np.ndarray,
    params: PhysicsParams,
) -> np.ndarray:
    """Rack inlet temperature at k+1 [°C] (Spec §1.2)."""
    t_in = np.asarray(t_in, dtype=float)
    supply_gap = np.maximum(0.0, t_in - params.t_supply)

    heat = params.alpha * util * f_cpu
    fan_cooling = params.beta * v_fan * fan_ok * supply_gap
    crac_cooling = params.gamma_crac * _per_rack(p_comp) * _per_rack(v_crac) * supply_gap
    free_cooling = params.gamma_fc * _per_rack(a_fc) * (t_in - _per_rack(t_ext))

    return t_in + params.dt / params.tau * (heat - fan_cooling - crac_cooling - free_cooling)


def humidity_step(
    rh_in: np.ndarray,
    rh_ext: np.ndarray,
    a_fc: np.ndarray,
    u_hum_eff: np.ndarray,
    u_dehum_eff: np.ndarray,
    params: PhysicsParams,
) -> np.ndarray:
    """Room relative humidity at k+1 [%RH], clipped to [0, 100] (Spec §1.2)."""
    rh_in = np.asarray(rh_in, dtype=float)
    exchange = params.eta_fc * np.asarray(a_fc, dtype=float) * (np.asarray(rh_ext, dtype=float) - rh_in)
    treatment = params.eta_hum * u_hum_eff - params.eta_dehum * u_dehum_eff
    rh_next = rh_in + params.dt / params.tau_rh * (exchange + treatment)
    return np.clip(rh_next, 0.0, 100.0)


def outlet_temperature(
    t_in: np.ndarray, util: np.ndarray, f_cpu: np.ndarray,
    v_fan: np.ndarray, fan_ok: np.ndarray, params: PhysicsParams,
) -> np.ndarray:
    """T_out,i = min(T_out_max, T_in,i + kappa_i U_i f_cpu,i / max(v_fan,i F_ok,i, eps))."""
    airflow = np.maximum(v_fan * fan_ok, params.fan_eps)
    return np.minimum(params.t_out_max, t_in + params.kappa * util * f_cpu / airflow)


def fan_rpm(v_fan: np.ndarray, fan_ok: np.ndarray, params: PhysicsParams) -> np.ndarray:
    """RPM_i = RPM_max,i * v_fan,i * F_ok,i (physical speed, not the reported flag)."""
    return params.rpm_max * v_fan * fan_ok


def supply_temperature_reading(
    t_in: np.ndarray, p_comp: np.ndarray, params: PhysicsParams
) -> np.ndarray:
    """Value reported by ``getCracStatus()``: T_mandata if the compressor runs,
    otherwise the mean rack inlet temperature (air only recirculated)."""
    p_comp = np.asarray(p_comp, dtype=float)
    return np.where(p_comp > 0, params.t_supply, np.mean(t_in, axis=-1))


# --------------------------------------------------------------------------- #
# Full plant step
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, eq=False)
class Observation:
    """Quantities observed during step k (what the probes measure)."""

    arrivals: np.ndarray     # (..., 3) job/s
    served: np.ndarray       # (..., 3) job/s
    util: np.ndarray         # (..., 3) U_i
    dropped: np.ndarray      # (..., 3) job dropped during the step
    t_out: np.ndarray        # (..., 3) °C
    fan_rpm: np.ndarray      # (..., 3)
    t_supply: np.ndarray     # (...)    °C reported by the CRAC
    u_hum_eff: np.ndarray    # (...)
    u_dehum_eff: np.ndarray  # (...)
    power: PowerBreakdown


@dataclass(frozen=True, eq=False)
class StepResult:
    next_state: PlantArrays
    obs: Observation


def _sanitize(u: ControlArrays, params: PhysicsParams) -> ControlArrays:
    """Defensive clipping so the model never sees out-of-domain actuators.

    Routing weights are NOT renormalized here: that is the effectors' job
    (``ControlVector.sanitized``) and silently fixing them would hide bugs.
    """
    c01 = lambda x: np.clip(np.asarray(x, dtype=float), 0.0, 1.0)  # noqa: E731
    return ControlArrays(
        weights=c01(u.weights),
        f_cpu=np.clip(np.asarray(u.f_cpu, dtype=float), params.f_cpu_min, 1.0),
        v_fan=c01(u.v_fan),
        p_comp=c01(u.p_comp),
        v_crac=c01(u.v_crac),
        u_hum=c01(u.u_hum),
        u_dehum=c01(u.u_dehum),
        a_fc=c01(u.a_fc),
    )


def step(
    state: PlantArrays,
    control: ControlArrays,
    dist: DisturbanceArrays,
    params: PhysicsParams,
) -> StepResult:
    """Advance the whole plant by one step ``params.dt``.

    Order: workload (U_i at step k) → hygrostat interlock → thermal and
    hygrometric dynamics → derived observables and power at step k.
    """
    u = _sanitize(control, params)
    fan_ok = np.asarray(state.fan_ok, dtype=float)

    wl = workload_step(state.queue, u.weights, u.f_cpu, dist.lambda_in, params)
    u_hum_eff, u_dehum_eff = effective_humidity_actuation(state.rh_in, u.u_hum, u.u_dehum, params)

    t_in_next = thermal_step(
        state.t_in, wl.util, u.f_cpu, u.v_fan, fan_ok,
        u.p_comp, u.v_crac, u.a_fc, dist.t_ext, params,
    )
    rh_next = humidity_step(state.rh_in, dist.rh_ext, u.a_fc, u_hum_eff, u_dehum_eff, params)

    power = compute_power(
        wl.util, u.f_cpu, u.v_fan, fan_ok, u.p_comp, u.v_crac,
        u_hum_eff, u_dehum_eff, u.a_fc, params,
    )
    obs = Observation(
        arrivals=wl.arrivals,
        served=wl.served,
        util=wl.util,
        dropped=wl.dropped,
        t_out=outlet_temperature(np.asarray(state.t_in, dtype=float), wl.util, u.f_cpu, u.v_fan, fan_ok, params),
        fan_rpm=fan_rpm(u.v_fan, fan_ok, params),
        t_supply=supply_temperature_reading(state.t_in, u.p_comp, params),
        u_hum_eff=u_hum_eff,
        u_dehum_eff=u_dehum_eff,
        power=power,
    )
    next_state = PlantArrays(
        t_in=t_in_next,
        queue=wl.queue_next,
        fan_ok=np.broadcast_to(fan_ok, t_in_next.shape).copy(),
        rh_in=rh_next,
    )
    return StepResult(next_state=next_state, obs=obs)
