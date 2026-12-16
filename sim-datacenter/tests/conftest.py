# ============================================================================
# Ruolo nel sistema: test automatici.
# Ruolo: preparazione comune ai test della sala simulata. Crea un impianto (Plant), i 7 Slave e un
# runner collegato a un finto "publish" che registra i messaggi invece di inviarli (nessun broker).
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
from __future__ import annotations

import os
from pathlib import Path

import pytest

from thermoshift_core import ControlVector, Disturbances, PlantState, load_params
from thermoshift_core.params import ENV_CONFIG_PATH

from sim_datacenter.plant import Plant
from sim_datacenter.runner import SimulationRunner
from sim_datacenter.slaves import build_slaves

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = Path(os.environ.get(ENV_CONFIG_PATH, REPO_ROOT / "config" / "physics.yaml"))


@pytest.fixture(scope="session")
def params():
    return load_params(CONFIG_PATH)


@pytest.fixture
def plant(params) -> Plant:
    return Plant(
        params,
        PlantState(t_in=(24.0, 24.0, 24.0), queue=(0, 0, 0), fan_ok=(1, 1, 1), rh_in=47.0),
        ControlVector(),
        Disturbances(lambda_in=70.0, t_ext=20.0, rh_ext=50.0),
    )


@pytest.fixture
def slaves(plant):
    return {s.name: s for s in build_slaves(plant)}


class FakeBus:
    """Collects published messages instead of sending them to a broker."""

    def __init__(self) -> None:
        self.messages: list[tuple[str, bytes]] = []

    def __call__(self, topic: str, payload: bytes) -> None:
        self.messages.append((topic, payload))


@pytest.fixture
def bus() -> FakeBus:
    return FakeBus()


@pytest.fixture
def runner(plant, bus) -> SimulationRunner:
    return SimulationRunner(plant, build_slaves(plant), publish=bus, run_id="test-run")
