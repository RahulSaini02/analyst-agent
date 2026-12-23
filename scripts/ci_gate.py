"""Fail CI when the subset's accuracy drops below the baseline (T17.3, T17.4).

Usage: uv run python -m scripts.ci_gate evals/reports/ci_subset.jsonl

Reads the records of a subset run, compares strict accuracy with evals/config/ci_baseline.json and
exits 1 when it is more than max_drop below. Prints one line a CI log can show.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from evals.runners.records import read_records

ROOT = Path(__file__).parents[1]
BASELINE = ROOT / "evals/config/ci_baseline.json"
SUBSET = ROOT / "evals/config/ci_subset.json"


def gate(records_path: Path, baseline_path: Path = BASELINE, subset_path: Path = SUBSET) -> int:
  baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
  wanted = set(json.loads(subset_path.read_text(encoding="utf-8"))["question_ids"])
  records = [r for r in read_records(records_path) if r.question_id in wanted]
  if len(records) < len(wanted) * 0.9:
    print(f"FAIL: only {len(records)} of {len(wanted)} subset questions were scored")
    return 1
  accuracy = sum(r.match for r in records) / len(records)
  floor = baseline["accuracy"] - baseline["max_drop"]
  verdict = "PASS" if accuracy >= floor - 1e-9 else "FAIL"  # 0.8 - 0.1 is 0.7000000000000001
  print(
    f"{verdict}: subset accuracy {accuracy:.1%} on {len(records)} questions; baseline "
    f"{baseline['accuracy']:.1%}, floor {floor:.1%} ({baseline['run']})"
  )
  return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
  sys.exit(gate(Path(sys.argv[1])))
