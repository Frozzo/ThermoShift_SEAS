# ============================================================================
# Ruolo nel sistema: test automatici.
# Ruolo: preparazione comune ai test della libreria condivisa (pytest "fixture").
# Fornisce: i parametri fisici letti da config/physics.yaml, uno stato/comando/disturbo "nominale"
# e funzioni per creare varianti dei parametri (es. per verificare che valori errati vengano rifiutati).
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
from __future__ import annotations

import copy
import os
from pathlib import Path

import pytest
import yaml

from thermoshift_core import ControlVector, Disturbances, PlantState
from thermoshift_core.params import ENV_CONFIG_PATH, PhysicsParams, load_params

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = Path(os.environ.get(ENV_CONFIG_PATH, REPO_ROOT / "config" / "physics.yaml"))


@pytest.fixture(scope="session")
def raw_config() -> dict:
    with CONFIG_PATH.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@pytest.fixture
def config(raw_config) -> dict:
    """Mutable deep copy of the YAML config, for tests that alter parameters."""
    return copy.deepcopy(raw_config)


@pytest.fixture(scope="session")
def params() -> PhysicsParams:
    return load_params(CONFIG_PATH)


@pytest.fixture
def idle_control() -> ControlVector:
    """Every actuator off: no cooling, no air treatment, dampers closed."""
    return ControlVector(
        weights=(1 / 3, 1 / 3, 1 / 3), f_cpu=(1.0, 1.0, 1.0), v_fan=(0.0, 0.0, 0.0),
        p_comp=0.0, v_crac=0.0, u_hum=0.0, u_dehum=0.0, a_fc=0.0,
    )


@pytest.fixture
def nominal_control() -> ControlVector:
    return ControlVector(
        weights=(1 / 3, 1 / 3, 1 / 3), f_cpu=(1.0, 1.0, 1.0), v_fan=(0.6, 0.6, 0.6),
        p_comp=0.5, v_crac=0.6, u_hum=0.0, u_dehum=0.0, a_fc=0.0,
    )


@pytest.fixture
def warm_state() -> PlantState:
    return PlantState(t_in=(27.0, 28.0, 26.0), queue=(0.0, 0.0, 0.0), fan_ok=(1, 1, 1), rh_in=47.0)


@pytest.fixture
def no_load() -> Disturbances:
    return Disturbances(lambda_in=0.0, t_ext=15.0, rh_ext=50.0)
