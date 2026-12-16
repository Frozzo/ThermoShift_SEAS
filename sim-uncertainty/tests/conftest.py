# ============================================================================
# Ruolo nel sistema: test automatici.
# Ruolo: preparazione comune ai test di sim-uncertainty (percorso della cartella config/scenarios).
# Si esegue con: docker compose --profile test run --rm tests
# ============================================================================
from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCENARIOS_DIR = REPO_ROOT / "config" / "scenarios"


@pytest.fixture
def scenarios_dir() -> Path:
    return SCENARIOS_DIR


class FakeBus:
    def __init__(self) -> None:
        self.messages: list[tuple[str, bytes]] = []

    def __call__(self, topic: str, payload: bytes) -> None:
        self.messages.append((topic, payload))

    def on(self, topic: str) -> list[bytes]:
        return [p for t, p in self.messages if t == topic]


@pytest.fixture
def bus() -> FakeBus:
    return FakeBus()
