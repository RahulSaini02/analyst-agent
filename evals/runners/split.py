"""Tuning / held-out database split (T3.5).

The split is drawn once with a fixed seed and saved to evals/config/split.json. That file
is the source of truth: always load it, never redraw. The held-out databases must not be
inspected or tuned against before the final run (T19).
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path

SPLIT_PATH = Path(__file__).parents[2] / "evals/config/split.json"
DEFAULT_SEED = 20261208
N_HELD_OUT = 3


@dataclass(frozen=True)
class Split:
    seed: int
    tuning: tuple[str, ...]
    held_out: tuple[str, ...]

    def __post_init__(self) -> None:
        overlap = set(self.tuning) & set(self.held_out)
        if overlap:
            raise ValueError(f"databases in both tuning and held_out: {sorted(overlap)}")

    def role(self, db_id: str) -> str:
        """Return "tuning" or "held_out"; raise KeyError for an unknown database."""
        if db_id in self.tuning:
            return "tuning"
        if db_id in self.held_out:
            return "held_out"
        raise KeyError(f"database not in the split: {db_id}")


def make_split(db_ids: list[str], seed: int = DEFAULT_SEED, n_held_out: int = N_HELD_OUT) -> Split:
    """Pick n_held_out databases at random with a fixed seed; the rest are for tuning."""
    ordered = sorted(set(db_ids))  # sorted first, so the draw does not depend on input order
    held_out = sorted(random.Random(seed).sample(ordered, n_held_out))
    tuning = [d for d in ordered if d not in held_out]
    return Split(seed=seed, tuning=tuple(tuning), held_out=tuple(held_out))


def save_split(split: Split, path: Path = SPLIT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "seed": split.seed,
        "tuning": list(split.tuning),
        "held_out": list(split.held_out),
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def load_split(path: Path = SPLIT_PATH) -> Split:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return Split(
        seed=payload["seed"],
        tuning=tuple(payload["tuning"]),
        held_out=tuple(payload["held_out"]),
    )
