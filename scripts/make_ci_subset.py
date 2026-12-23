"""Choose the fixed CI subset and record its baseline (T17.1, T17.4).

Usage: uv run python -m scripts.make_ci_subset

Picks 50 tuning questions, stratified by database and difficulty with a fixed seed, so a pull
request is checked on a small slice that looks like the whole tuning split. Writes:
  evals/config/ci_subset.json     the question ids
  evals/config/ci_baseline.json   the deployed agent's accuracy on them, from its recorded run,
                                  and the allowed drop before CI fails

The allowed drop is provisional (3 questions of 50) until the run-to-run spread is measured with
repeated live runs; see docs/ci.md. Held-out questions are never picked.
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from pathlib import Path

from evals.runners.dashboard import tuning_records
from evals.runners.loader import load_questions, load_unstable_ids
from evals.runners.split import load_split

ROOT = Path(__file__).parents[1]
CONFIG = ROOT / "evals/config"
SIZE = 50
SEED = 20261223
BASELINE_RUN = "agent_vu__opus55"
MAX_DROP = 0.06  # 3 of 50 questions; provisional


def pick(size: int = SIZE, seed: int = SEED) -> list[int]:
  tuning, unstable = set(load_split().tuning), load_unstable_ids()
  pool = [q for q in load_questions() if q.db_id in tuning and q.question_id not in unstable]
  strata: dict[tuple[str, str], list[int]] = defaultdict(list)
  for q in pool:
    strata[(q.db_id, q.difficulty)].append(q.question_id)
  rng = random.Random(seed)
  chosen: list[int] = []
  remainders = []
  for key in sorted(strata):
    ids = sorted(strata[key])
    rng.shuffle(ids)
    exact = size * len(ids) / len(pool)
    take = int(exact)
    chosen += ids[:take]
    remainders.append((exact - take, key, ids[take:]))
  for _, _, ids in sorted(remainders, reverse=True):  # largest remainders fill the last places
    if len(chosen) >= size:
      break
    if ids:
      chosen.append(ids[0])
  return sorted(chosen[:size])


def main() -> None:
  ids = pick()
  CONFIG.mkdir(parents=True, exist_ok=True)
  (CONFIG / "ci_subset.json").write_text(
    json.dumps({"seed": SEED, "size": len(ids), "question_ids": ids}, indent=2) + "\n",
    encoding="utf-8",
  )
  records = {r.question_id: r for r in tuning_records(ROOT / f"evals/reports/{BASELINE_RUN}.jsonl")}
  subset = [records[i] for i in ids if i in records]
  accuracy = sum(r.match for r in subset) / len(subset)
  baseline = {
    "run": BASELINE_RUN,
    "condition": "agent_vu",
    "model": "claude-opus-5-5",
    "questions": len(subset),
    "accuracy": round(accuracy, 4),
    "max_drop": MAX_DROP,
    "note": "provisional max_drop until the run-to-run spread is measured (docs/ci.md)",
  }
  (CONFIG / "ci_baseline.json").write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
  print(f"subset: {len(ids)} questions; baseline accuracy {accuracy:.1%} from {BASELINE_RUN}")


if __name__ == "__main__":
  main()
