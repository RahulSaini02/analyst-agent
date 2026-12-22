"""Write the markdown report for a finished eval run (T4.5).

Usage:
    uv run python -m scripts.make_report --condition baseline_a \
        --price-in 3 --price-out 15      # USD per million tokens, check the current price list

Reads evals/reports/<condition>.jsonl and writes evals/reports/<condition>.md.

Paired comparison of two runs (T5.3), same price flags:
    uv run python -m scripts.make_report --compare baseline_a_v2 baseline_b_v2 \
        --price-in 2 --price-out 10
writes evals/reports/compare_<a>_vs_<b>.md.
Without prices the cost column says n/a: prices are never guessed.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from evals.runners.loader import load_unstable_ids
from evals.runners.records import read_records
from evals.runners.report import Prices, build_comparison, build_report
from evals.runners.split import load_split

REPORTS = Path(__file__).parents[1] / "evals/reports"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the markdown report for one condition.")
    parser.add_argument("--condition", default="baseline_a")
    parser.add_argument("--compare", nargs=2, metavar=("A", "B"), help="two run names to compare")
    parser.add_argument("--price-in", type=float, help="USD per million input tokens")
    parser.add_argument("--price-out", type=float, help="USD per million output tokens")
    parser.add_argument("--price-cache-write", type=float, help="USD per million cache writes")
    parser.add_argument("--price-cache-read", type=float, help="USD per million cache reads")
    args = parser.parse_args()

    if (args.price_in is None) != (args.price_out is None):
        parser.error("give both --price-in and --price-out, or neither")
    prices = (
        Prices(args.price_in, args.price_out, args.price_cache_write, args.price_cache_read)
        if args.price_in is not None
        else None
    )

    if args.compare:
        a_name, b_name = args.compare
        text = build_comparison(
            read_records(REPORTS / f"{a_name}.jsonl"),
            read_records(REPORTS / f"{b_name}.jsonl"),
            load_split(),
            a_name=a_name,
            b_name=b_name,
            prices=prices,
        )
        dest = REPORTS / f"compare_{a_name}_vs_{b_name}.md"
        dest.write_text(text, encoding="utf-8")
        print(text)
        print(f"written: {dest}")
        return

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
