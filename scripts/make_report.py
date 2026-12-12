"""Write the markdown report for a finished eval run (T4.5).

Usage:
    uv run python -m scripts.make_report --condition baseline_a \
        --price-in 3 --price-out 15      # USD per million tokens, check the current price list

Reads evals/reports/<condition>.jsonl and writes evals/reports/<condition>.md.
Without prices the cost column says n/a: prices are never guessed.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from evals.runners.loader import load_unstable_ids
from evals.runners.records import read_records
from evals.runners.report import Prices, build_report
from evals.runners.split import load_split

REPORTS = Path(__file__).parents[1] / "evals/reports"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the markdown report for one condition.")
    parser.add_argument("--condition", default="baseline_a")
    parser.add_argument("--price-in", type=float, help="USD per million input tokens")
    parser.add_argument("--price-out", type=float, help="USD per million output tokens")
    args = parser.parse_args()

    if (args.price_in is None) != (args.price_out is None):
        parser.error("give both --price-in and --price-out, or neither")
    prices = Prices(args.price_in, args.price_out) if args.price_in is not None else None

    src = REPORTS / f"{args.condition}.jsonl"
    records = read_records(src)
    text = build_report(
        records,
        load_split(),
        condition=args.condition,
        prices=prices,
        excluded=len(load_unstable_ids()),
    )
    dest = REPORTS / f"{args.condition}.md"
    dest.write_text(text, encoding="utf-8")
    print(text)
    print(f"written: {dest}")


if __name__ == "__main__":
    main()
