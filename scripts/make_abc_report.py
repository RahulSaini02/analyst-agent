"""Side-by-side report of conditions A, B, C, C2 and C3 on the same questions (T10).

Usage (the original Sonnet runs, no cache):
  uv run python -m scripts.make_abc_report --price-in 2 --price-out 10 --conditions A B C C2

Usage (the Haiku 5.5 runs with prompt caching, records saved with --tag haiku55):
  uv run python -m scripts.make_abc_report --tag haiku55 --price-in 0.10 --price-out 0.50 \
    --price-cache-write 0.125 --price-cache-read 0.01

Reads evals/reports/<run>[__tag].jsonl for each condition and writes
evals/reports/t10_comparison[__tag].md. Only tuning questions that every listed run scored are
counted, so every column covers the same questions. Held-out questions are not shown: their
failures stay unread until the final run (T19).
"""

from __future__ import annotations

import argparse
from pathlib import Path

from evals.runners.records import read_records
from evals.runners.report import (
  Prices,
  _pp,
  _pval,
  group_stats,
  paired_stats,
  split_records,
)
from evals.runners.split import load_split

REPORTS = Path(__file__).parents[1] / "evals/reports"
RUNS = {
  "A": "baseline_a_v2",
  "B": "baseline_b_v2",
  "C": "baseline_c_v1",
  "C2": "baseline_c2_v1",
  "C3": "baseline_c3_v1",
}
DESCRIPTIONS = {
  "A": "schema only",
  "B": "A plus the BIRD evidence hint",
  "C": "A plus the whole reviewed semantic layer, no hint",
  "C2": "C plus the evidence hint (an ablation, not a deployable condition)",
  "C3": "C with only the tables the question needs, in lean form, no hint",
}
LEVELS = ["simple", "moderate", "challenging"]
# (label, first, second): the second minus the first. Shown only when both runs are present.
PAIRS = [
  ("B vs A (the hint)", "A", "B"),
  ("C vs A (the whole layer)", "A", "C"),
  ("C vs B (layer vs hint)", "B", "C"),
  ("C2 vs C (the hint, given the layer)", "C", "C2"),
  ("C2 vs B (the layer, given the hint)", "B", "C2"),
  ("C3 vs C (retrieval and trimming)", "C", "C3"),
  ("C3 vs A (the lean layer)", "A", "C3"),
]


def _cell(records) -> str:
  s = group_stats(records)
  lo, hi = s.ci
  return f"{s.accuracy:.1%} ({lo:.1%} to {hi:.1%})"


def _pair_row(label: str, first, second) -> str:
  p = paired_stats(first, second)
  lo, hi = p.diff_ci
  return (
    f"| {label} | {p.n} | {_pp(p.diff)} ({_pp(lo)} to {_pp(hi)}) | "
    f"{p.only_b} / {p.only_a} | {_pval(p.p_value)} |"
  )


def main() -> None:
  parser = argparse.ArgumentParser(description="Build the side-by-side condition report.")
  parser.add_argument("--price-in", type=float, required=True, help="USD per million input tokens")
  parser.add_argument("--price-out", type=float, required=True, help="USD per million output")
  parser.add_argument("--price-cache-write", type=float, help="USD per million cache writes")
  parser.add_argument("--price-cache-read", type=float, help="USD per million cache reads")
  parser.add_argument("--tag", default="", help="suffix of the records files, e.g. haiku55")
  parser.add_argument("--conditions", nargs="+", default=list(RUNS), choices=list(RUNS))
  args = parser.parse_args()
  prices = Prices(args.price_in, args.price_out, args.price_cache_write, args.price_cache_read)
  suffix = f"__{args.tag}" if args.tag else ""
  order = [k for k in args.conditions if (REPORTS / f"{RUNS[k]}{suffix}.jsonl").exists()]
  skipped = [k for k in args.conditions if k not in order]

  split = load_split()
  tuning = {
    k: split_records(read_records(REPORTS / f"{RUNS[k]}{suffix}.jsonl"), split)[0] for k in order
  }
  common = set.intersection(*({r.question_id for r in recs} for recs in tuning.values()))
  runs = {
    k: sorted((r for r in recs if r.question_id in common), key=lambda r: r.question_id)
    for k, recs in tuning.items()
  }
  dropped = {k: len(tuning[k]) - len(runs[k]) for k in runs}
  models = sorted({r.model for recs in runs.values() for r in recs if r.model})
  versions = sorted({f"{k}: {runs[k][0].prompt_version}" for k in order if runs[k]})

  out = [
    f"# T10: conditions {', '.join(order)} side by side" + (f" ({args.tag})" if args.tag else ""),
    "",
    f"- Questions: {len(common)} tuning questions scored in every run "
    f"(dropped per run: {dropped}).",
    *[f"- {k} = {DESCRIPTIONS[k]}." for k in order],
    f"- Model: {', '.join(models) or 'none'}. Prompt versions: {'; '.join(versions)}.",
    "- Accuracy is execution accuracy with a 95% Wilson interval. Paired intervals and McNemar p "
    "use the questions where the two runs disagree.",
    "- Leakage caveat: the drafts for loan.status and examination.thrombosis used outside "
    "knowledge of the public dataset, so the layer conditions may be slightly flattered.",
    "- Held-out databases are not in this report (no layer, and unread until T19).",
  ]
  if skipped:
    out.append(f"- Not run, so not shown: {', '.join(skipped)}.")
  out += [
    "",
    "## Accuracy",
    "",
    "| condition | accuracy (95% CI) | SQL errors | tokens in / out | cached read | cost | "
    "per question |",
    "|---|---|---|---|---|---|---|",
  ]
  for k in order:
    s = group_stats(runs[k])
    cost = s.cost(prices)
    cost_cell = f"${cost:.2f}" if cost is not None else "n/a"
    per_q = f"${cost / s.n:.4f}" if cost is not None else "n/a"
    share = f"{s.cache_read_tokens / s.input_tokens:.0%}" if s.input_tokens else "0%"
    out.append(
      f"| {k} | {_cell(runs[k])} | {s.errored} | {s.input_tokens:,} / {s.output_tokens:,} | "
      f"{share} | {cost_cell} | {per_q} |"
    )

  head = (
    "| comparison | n | second minus first, points (95% CI) "
    "| only second right / only first right | McNemar p |"
  )
  out += ["", "## Paired comparisons", "", head, "|---|---|---|---|---|"]
  for label, first, second in PAIRS:
    if first in runs and second in runs:
      out.append(_pair_row(label, runs[first], runs[second]))

  columns = " | ".join(order)
  sep = "|---|---|" + "---|" * len(order)
  out += ["", "## By difficulty", "", f"| difficulty | n | {columns} |", sep]
  for lv in LEVELS:
    part = {k: [r for r in runs[k] if r.difficulty == lv] for k in runs}
    first = order[0]
    out.append(f"| {lv} | {len(part[first])} | " + " | ".join(_cell(part[k]) for k in order) + " |")

  dbs = sorted({r.db_id for r in runs[order[0]]})
  out += ["", "## By database", "", f"| database | n | {columns} |", sep]
  for db in dbs:
    part = {k: [r for r in runs[k] if r.db_id == db] for k in runs}
    first = order[0]
    out.append(f"| {db} | {len(part[first])} | " + " | ".join(_cell(part[k]) for k in order) + " |")

  dest = REPORTS / f"t10_comparison{suffix}.md"
  dest.write_text("\n".join(out) + "\n", encoding="utf-8")
  print("\n".join(out))
  print(f"\nwritten: {dest}")


if __name__ == "__main__":
  main()
