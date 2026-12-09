"""Run the eval harness against the local Postgres.

Usage:
    uv run python -m scripts.run_eval                 # gold-as-predictions self-check (T3.6)
    uv run python -m scripts.run_eval --fresh         # delete the output file first
    uv run python -m scripts.run_eval --out some/path.jsonl

Only the gold predictor exists so far. Model-based predictors arrive in T4.

This script prints overall counts and the ids of mismatches. It does not print per-split
accuracy: tuning and held-out numbers are reported separately by the report script (T4.5),
and held-out failures must not be read before the final run (T19).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from analyst.connectors.sql_runner import connect_readonly, run_sql
from evals.runners.harness import gold_predictor, run_eval
from evals.runners.loader import load_questions, load_unstable_ids
from evals.runners.records import read_records

DEFAULT_OUT = Path(__file__).parents[1] / "evals/reports/gold_selfcheck.jsonl"
TIMEOUT_MS = 60_000


def main() -> None:
    parser = argparse.ArgumentParser(description="Score predictions against BIRD Mini-Dev gold.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--fresh", action="store_true", help="delete the output file first")
    args = parser.parse_args()

    if args.fresh and args.out.exists():
        args.out.unlink()

    conn = connect_readonly()
    summary = run_eval(
        load_questions(),
        gold_predictor,
        lambda sql: run_sql(conn, sql, timeout_ms=TIMEOUT_MS),
        args.out,
        excluded_ids=load_unstable_ids(),
    )

    print(f"scored {summary.scored}, matched {summary.matched}, accuracy {summary.accuracy:.1%}")
    print(f"excluded (unstable gold) {summary.excluded}, resumed from file {summary.resumed}")
    print(f"records: {args.out}")

    misses = [r.question_id for r in read_records(args.out) if not r.match]
    if misses:
        print(f"mismatches: {misses}")
        sys.exit(1)


if __name__ == "__main__":
    main()
