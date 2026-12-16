# ============================================================================
# Ruolo nel sistema: test automatici.
# Ruolo: preparazione comune ai test del Master. Costruisce "fotografie" della sala finte ma
# realistiche (make_snapshot, make_history), cosi' Analyze e Plan si testano senza InfluxDB.
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from thermoshift_core import load_params

from master_ap.config import load_controller_config
from master_ap.knowledge import (
    CracObs,
    FacilityObs,
    History,
    KnowledgeSnapshot,
    OutdoorObs,
    RackHistory,
    RackObs,
    WorkloadObs,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def controller():
    return load_controller_config(REPO_ROOT / "config" / "controller.yaml")


@pytest.fixture(scope="session")
def params():
    return load_params(REPO_ROOT / "config" / "physics.yaml")


def make_snapshot(
    t_in=(24.0, 24.0, 24.0), fan_ok=(1, 1, 1), fan_rpm=(3000.0, 3250.0, 2750.0), v_fan=(0.5, 0.5, 0.5),
    rh_in=47.0, t_ext=20.0, rh_ext=50.0, weights=(1 / 3, 1 / 3, 1 / 3),
    u_hum=0.0, u_dehum=0.0, sim_time=100.0, age_s=1.0, history=None, lambda_in=70.0,
) -> KnowledgeSnapshot:
    racks = tuple(
        RackObs(rack_id=i + 1, t_in=t_in[i], t_out=t_in[i] + 7, cpu_util=0.6, queue_len=0.0,
                fan_rpm=fan_rpm[i], fan_ok=fan_ok[i], f_cpu=1.0, v_fan=v_fan[i], power_kw=3.5)
        for i in range(3)
    )
    return KnowledgeSnapshot(
        sim_time=sim_time, age_s=age_s, racks=racks,
        crac=CracObs(rh_in=rh_in, t_supply=18.0, power_kw=6.0, p_comp=0.5, v_crac=0.5,
                     u_hum=u_hum, u_dehum=u_dehum),
        outdoor=OutdoorObs(t_ext=t_ext, rh_ext=rh_ext, a_fc=0.0),
        workload=WorkloadObs(lambda_in=lambda_in, global_queue=0.0, weights=tuple(weights), jobs_dropped_total=0.0),
        facility=FacilityObs(p_it_kw=11.0, p_tot_kw=17.5, pue=1.59),
        history=history,
    )


def make_history(t_in_fn, rpm_fn=None, v_fan=0.6, n=20, dt=5.0, rpm_max=(6000.0, 6500.0, 5500.0)):
    """Synthetic history of n samples ending at sim_time (n-1)*dt.

    t_in_fn(rack_id, t) -> T_in; rpm_fn(rack_id, k) -> measured RPM (default: healthy fan).
    """
    t = np.arange(n) * dt
    racks = []
    for rid in (1, 2, 3):
        rpm = np.array([rpm_fn(rid, k) if rpm_fn else rpm_max[rid - 1] * v_fan for k in range(n)], dtype=float)
        racks.append(RackHistory(sim_time=t, t_in=np.array([t_in_fn(rid, x) for x in t], dtype=float),
                                 cpu_util=np.full(n, 0.6), fan_rpm=rpm, v_fan=np.full(n, v_fan)))
    return History(racks=tuple(racks), rh_sim_time=t, rh_in=np.full(n, 47.0))


@pytest.fixture
def snap():
    return make_snapshot


@pytest.fixture
def hist():
    return make_history
