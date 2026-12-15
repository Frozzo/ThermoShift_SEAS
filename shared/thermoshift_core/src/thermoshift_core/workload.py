"""Fluid queue model of the computational workload (Spec §1.3).

    lambda_i = w_r,i * lambda_in                         arrivals routed to rack i [job/s]
    mu_eff_i = mu_i * f_cpu,i                            effective capacity [job/s]
    S_i      = min(mu_eff_i, lambda_i + Q_i / dt)        served jobs [job/s]
    U_i      = S_i / mu_eff_i                            utilization ∈ [0, 1]
    Q_i(k+1) = min(Q_max,i, Q_i + (lambda_i - S_i) dt)   queue [job]
    D_i      = max(0, Q_i + (lambda_i - S_i) dt - Q_max,i)  dropped jobs [job]

Job conservation holds at every step:
    lambda_i * dt == S_i * dt + (Q_i(k+1) - Q_i(k)) + D_i
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from thermoshift_core.params import PhysicsParams


@dataclass(frozen=True, eq=False)
class WorkloadResult:
    arrivals: np.ndarray    # (..., 3) job/s routed to each rack
    served: np.ndarray      # (..., 3) job/s actually processed
    util: np.ndarray        # (..., 3) utilization U_i ∈ [0, 1]
    queue_next: np.ndarray  # (..., 3) queue length at k+1 [job]
    dropped: np.ndarray     # (..., 3) jobs dropped during the step [job]


def workload_step(
    queue: np.ndarray,
    weights: np.ndarray,
    f_cpu: np.ndarray,
    lambda_in: np.ndarray,
    params: PhysicsParams,
) -> WorkloadResult:
    """Advance the rack queues by one step ``params.dt`` (vectorized)."""
    dt = params.dt
    queue = np.asarray(queue, dtype=float)
    arrivals = np.asarray(weights, dtype=float) * np.asarray(lambda_in, dtype=float)[..., np.newaxis]
    capacity = params.mu * np.asarray(f_cpu, dtype=float)

    served = np.minimum(capacity, arrivals + queue / dt)
    util = served / capacity
    # max(0, ·): when the queue is fully drained, floating-point rounding could
    # otherwise leave a tiny negative residue (~1e-14) that propagates over steps
    queue_raw = np.maximum(0.0, queue + (arrivals - served) * dt)
    queue_next = np.minimum(params.q_max, queue_raw)
    dropped = np.maximum(0.0, queue_raw - params.q_max)

    return WorkloadResult(
        arrivals=arrivals,
        served=served,
        util=util,
        queue_next=queue_next,
        dropped=dropped,
    )
