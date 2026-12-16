# ============================================================================
# Ruolo nel sistema: IL CUORE FISICO del progetto. Qui ci sono le equazioni della sala.
# Cosa fa: dato lo stato attuale, i comandi in vigore e i disturbi, calcola lo stato dopo dt secondi:
#   - temperatura di ogni rack   (thermal_step: calore prodotto - raffreddamenti, diviso l'inerzia tau);
#   - umidita' della sala        (humidity_step: scambio con l'esterno + umidificatore/deumidificatore);
#   - interblocco igrostato      (effective_humidity_actuation: spenti nella banda 40-55 %);
#   - grandezze misurabili       (temperatura in uscita, giri ventole, temperatura di mandata);
#   - il passo completo          (step: mette insieme carico, temperatura, umidita' e potenze).
# Chi lo usa:
#   - sim-datacenter (plant.py) per far avanzare la sala "vera" a ogni passo;
#   - master-ap (plan/fallback.py, e in Iterazione 2 il Planner) per simulare "cosa succederebbe se...".
# Tutte le funzioni sono "pure": non leggono ne' scrivono nulla fuori dai loro argomenti.
# ============================================================================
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
# Igrostato: un umidificatore acceso dentro la banda morta non ha effetto e non consuma.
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


# Equazione della temperatura in ingresso di ogni rack (Spec par. 1.2).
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
    # Ventola e CRAC raffreddano solo se il rack e' piu' caldo dell'aria di mandata (18 gradi).
    supply_gap = np.maximum(0.0, t_in - params.t_supply)

    # I quattro contributi: calore dei server (cresce con utilizzo e frequenza CPU),
    # ventola del rack (zero se guasta: fan_ok = 0), CRAC, free cooling (puo' anche scaldare
    # se fuori fa piu' caldo che dentro).
    heat = params.alpha * util * f_cpu
    fan_cooling = params.beta * v_fan * fan_ok * supply_gap
    crac_cooling = params.gamma_crac * _per_rack(p_comp) * _per_rack(v_crac) * supply_gap
    free_cooling = params.gamma_fc * _per_rack(a_fc) * (t_in - _per_rack(t_ext))

    # Inerzia termica: a ogni passo la temperatura compie solo la frazione dt/tau della "spinta" netta.
    return t_in + params.dt / params.tau * (heat - fan_cooling - crac_cooling - free_cooling)


# Equazione dell'umidita' della sala: tende a quella esterna se la serranda e' aperta,
# e viene spinta su/giu' da umidificatore e deumidificatore (gia' filtrati dall'igrostato).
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


# Temperatura dell'aria in uscita dal rack: piu' carico e meno flusso d'aria -> piu' calda.
def outlet_temperature(
    t_in: np.ndarray, util: np.ndarray, f_cpu: np.ndarray,
    v_fan: np.ndarray, fan_ok: np.ndarray, params: PhysicsParams,
) -> np.ndarray:
    """T_out,i = min(T_out_max, T_in,i + kappa_i U_i f_cpu,i / max(v_fan,i F_ok,i, eps))."""
    airflow = np.maximum(v_fan * fan_ok, params.fan_eps)
    return np.minimum(params.t_out_max, t_in + params.kappa * util * f_cpu / airflow)


# Giri REALI della ventola: e' cio' che la sonda misura. In un guasto "silenzioso" la ventola
# si dichiara ok ma qui fan_ok = 0 -> giri a zero: e' l'indizio che usa l'Analyze del Master.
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
# Cio' che le sonde possono misurare durante il passo (non lo stato interno).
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


# Protezione: le equazioni non devono mai ricevere comandi fuori da [0, 1].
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


# Il passo completo della sala. E' la funzione chiamata a ogni tick dal simulatore e,
# con molti piani in parallelo, dal Master per le previsioni.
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

    # 1) code di lavoro: quanti job arrivano, quanti vengono serviti, quanti persi -> utilizzo CPU
    wl = workload_step(state.queue, u.weights, u.f_cpu, dist.lambda_in, params)
    u_hum_eff, u_dehum_eff = effective_humidity_actuation(state.rh_in, u.u_hum, u.u_dehum, params)

    # 2) nuova temperatura e nuova umidita'
    t_in_next = thermal_step(
        state.t_in, wl.util, u.f_cpu, u.v_fan, fan_ok,
        u.p_comp, u.v_crac, u.a_fc, dist.t_ext, params,
    )
    rh_next = humidity_step(state.rh_in, dist.rh_ext, u.a_fc, u_hum_eff, u_dehum_eff, params)

    # 3) potenze assorbite e PUE, poi le grandezze misurabili dalle sonde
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
