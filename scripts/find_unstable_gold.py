"""Find gold queries whose result differs between runs of the same SQL (T3.6, option 2).

Runs every gold query ROUNDS times and compares each run with the first, using the same
rules as the real comparer. Queries that disagree with themselves cannot be scored fairly
(usually ORDER BY on tied values), so their ids are saved to
evals/datasets/unstable_gold.json and excluded from scoring.

Usage:
    uv run python -m scripts.find_unstable_gold          # 10 rounds
    uv run python -m scripts.find_unstable_gold --rounds 20
"""

from __future__ import annotations

import argparse
import json
from datetime import date

from analyst.connectors.sql_runner import connect_readonly, run_sql
from evals.runners.comparer import compare_results, is_ordered_query
from evals.runners.loader import UNSTABLE_GOLD_PATH, load_questions

TIMEOUT_MS = 60_000


def find_unstable(rounds: int) -> list[dict]:
    conn = connect_readonly()
    unstable = []
    for q in load_questions():
        first = run_sql(conn, q.gold_sql, timeout_ms=TIMEOUT_MS)
        if first.error:
            raise SystemExit(f"gold Q{q.question_id} failed: {first.error_type}: {first.error}")
        ordered = is_ordered_query(q.gold_sql)
        for _ in range(rounds - 1):
            again = run_sql(conn, q.gold_sql, timeout_ms=TIMEOUT_MS)
            if not compare_results(again.rows, first.rows, ordered=ordered):
                unstable.append(
                    {
                        "question_id": q.question_id,
                        "db_id": q.db_id,
                        "ordered": ordered,
                        "reason": "gold result differs between runs of the same SQL",
                    }
                )
                break
    return unstable


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=10)
    args = parser.parse_args()

    unstable = find_unstable(args.rounds)
    payload = {
        "generated": date.today().isoformat(),
        "rounds": args.rounds,
        "unstable": unstable,
    }
    UNSTABLE_GOLD_PATH.parent.mkdir(parents=True, exist_ok=True)
    UNSTABLE_GOLD_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"{len(unstable)} unstable gold queries after {args.rounds} rounds:")
    for u in unstable:
        print(f"  Q{u['question_id']} {u['db_id']} ordered={u['ordered']}")
    print(f"Saved to {UNSTABLE_GOLD_PATH}")


if __name__ == "__main__":
    main()
