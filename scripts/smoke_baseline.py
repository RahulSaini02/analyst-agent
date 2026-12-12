"""Print the predicted SQL for 20 tuning questions (T4.3 smoke test). Calls the API.

Usage:
    uv run python -m scripts.smoke_baseline --condition baseline_a

Tuning databases only: held-out questions must not be looked at before the final run (T19).
"""

from __future__ import annotations

import argparse
import random

from analyst.connectors.sql_runner import connect_readonly
from analyst.llm.baseline import CONDITIONS, make_single_call_predictor
from analyst.llm.client import AnthropicClient
from evals.runners.loader import load_questions
from evals.runners.split import load_split

N_QUESTIONS = 20
SEED = 0  # fixed so every run draws the same 20 questions


def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke test a single-call condition.")
    parser.add_argument("--condition", choices=sorted(CONDITIONS), default="baseline_a")
    parser.add_argument("--model", default="claude-sonnet-5-5")
    parser.add_argument("--max-tokens", type=int, default=2000)
    args = parser.parse_args()

    client = AnthropicClient(model=args.model, max_tokens=args.max_tokens)
    predictor = make_single_call_predictor(client, connect_readonly(), CONDITIONS[args.condition])

    tuning = set(load_split().tuning)
    pool = [q for q in load_questions() if q.db_id in tuning]
    for q in random.Random(SEED).sample(pool, N_QUESTIONS):
        print(f"[{q.question_id}] {q.db_id}: {q.question}")
        print(predictor(q).sql, end="\n\n")


if __name__ == "__main__":
    main()
