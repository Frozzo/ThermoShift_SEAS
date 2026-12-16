# ============================================================================
# Ruolo nel sistema: impostazioni del run di sim-uncertainty, lette dalle variabili d'ambiente.
# RUN_ID (nome dell'esperimento), SCENARIO (es. "stress_test" -> config/scenarios/stress_test.yaml),
# SCENARIOS_DIR (cartella degli scenari nel container), SEED (opzionale: sostituisce il seed
# dello scenario per ripetere lo stesso esperimento con un "caso" diverso).
# ============================================================================
"""Runtime configuration of sim-uncertainty, from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class UncertaintyConfig:
    run_id: str
    scenario: str              # name in SCENARIOS_DIR, or a path to a YAML file
    scenarios_dir: str
    seed: int | None           # overrides the scenario seed when set

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> UncertaintyConfig:
        env = os.environ if env is None else env
        raw_seed = (env.get("SEED") or "").strip()
        try:
            seed = int(raw_seed) if raw_seed else None
        except ValueError as exc:
            raise ValueError(f"SEED must be an integer, got {raw_seed!r}") from exc
        return cls(
            run_id=env.get("RUN_ID") or "dev",
            scenario=env.get("SCENARIO") or "baseline",
            scenarios_dir=env.get("SCENARIOS_DIR") or "/app/config/scenarios",
            seed=seed,
        )
