# ============================================================================
# Ruolo nel sistema: test automatici.
# Cosa verifica: il modello delle code. I job si conservano (arrivati = serviti + in coda + persi),
# la coda non supera il massimo, i job persi compaiono solo quando la coda trabocca.
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
"""Fluid queue model tests (Spec §1.3)."""

from __future__ import annotations

import numpy as np
import pytest

from thermoshift_core.workload import workload_step


def test_job_conservation_random_batch(params):
    """arrived = served + queue variation + dropped, for every rack and plan."""
    rng = np.random.default_rng(7)
    n = 500
    w = rng.random((n, 3))
    w /= w.sum(axis=-1, keepdims=True)
    queue = rng.uniform(0, params.q_max, (n, 3))
    f_cpu = rng.uniform(params.f_cpu_min, 1.0, (n, 3))
    lam = rng.uniform(0, 400, n)  # includes heavy overload → drops

    r = workload_step(queue, w, f_cpu, lam, params)
    dt = params.dt
    np.testing.assert_allclose(r.arrivals * dt, r.served * dt + (r.queue_next - queue) + r.dropped)
    assert np.any(r.dropped > 0)  # the overload case is actually exercised
    assert np.all(r.queue_next >= 0) and np.all(r.queue_next <= params.q_max)
    assert np.all((r.util >= 0) & (r.util <= 1 + 1e-12))


def test_light_load_is_fully_served(params):
    r = workload_step(np.zeros(3), np.full(3, 1 / 3), np.ones(3), np.array(30.0), params)
    np.testing.assert_allclose(r.served, 10.0)
    np.testing.assert_allclose(r.queue_next, 0.0)
    np.testing.assert_allclose(r.util, 10.0 / params.mu)
    assert np.all(r.dropped == 0)


def test_overload_builds_queue_then_drops(params):
    """Everything routed to rack 1 above its capacity: queue grows, then jobs are dropped."""
    w, f = np.array([1.0, 0.0, 0.0]), np.ones(3)
    lam = np.array(params.mu[0] * 2)  # twice the capacity
    q = np.zeros(3)
    dropped_total = 0.0
    for _ in range(200):
        r = workload_step(q, w, f, lam, params)
        assert r.util[0] == pytest.approx(1.0)
        q = r.queue_next
        dropped_total += r.dropped[0]
    assert q[0] == pytest.approx(params.q_max[0])
    assert dropped_total > 0


def test_cpu_throttling_reduces_capacity(params):
    w, q = np.array([1.0, 0.0, 0.0]), np.zeros(3)
    lam = np.array(params.mu[0] * 0.8)
    full = workload_step(q, w, np.ones(3), lam, params)
    throttled = workload_step(q, w, np.array([0.5, 1.0, 1.0]), lam, params)
    assert throttled.served[0] < full.served[0]
    assert throttled.queue_next[0] > 0
    assert throttled.util[0] == pytest.approx(1.0)


def test_queue_drains_when_load_stops(params):
    q = np.array([100.0, 50.0, 0.0])
    r = workload_step(q, np.full(3, 1 / 3), np.ones(3), np.array(0.0), params)
    np.testing.assert_allclose(r.served, np.minimum(params.mu, q / params.dt))
    assert np.all(r.queue_next <= q)
