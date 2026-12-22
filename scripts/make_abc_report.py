"""Side-by-side report of conditions A, B and C on the same questions (T10.3).

Usage:
  uv run python -m scripts.make_abc_report --price-in 2 --price-out 10

Reads evals/reports/<run>.jsonl for the three runs and writes evals/reports/t10_abc_comparison.md.
Only tuning questions that all three runs scored are counted, so every column covers the same
questions. Held-out questions are not shown: C has no layer for them, and their failures stay
unread until the final run (T19).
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
}
ORDER = list(RUNS)
LEVELS = ["simple", "moderate", "challenging"]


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
  parser = argparse.ArgumentParser(description="Build the A, B and C side-by-side report.")
  parser.add_argument("--price-in", type=float, required=True, help="USD per million input tokens")
  parser.add_argument("--price-out", type=float, required=True, help="USD per million output")
  args = parser.parse_args()
  prices = Prices(args.price_in, args.price_out)

  split = load_split()
  tuning = {
    k: split_records(read_records(REPORTS / f"{v}.jsonl"), split)[0] for k, v in RUNS.items()
  }

  common = set.intersection(*({r.question_id for r in recs} for recs in tuning.values()))
  runs = {
    k: sorted((r for r in recs if r.question_id in common), key=lambda r: r.question_id)
    for k, recs in tuning.items()
  }
  dropped = {k: len(tuning[k]) - len(runs[k]) for k in runs}

  out = [
    "# T10.3: conditions A, B and C side by side",
    "",
    f"- Questions: {len(common)} tuning questions scored in all three runs "
    f"(dropped per run: {dropped}).",
    "- A = schema only. B = A plus the BIRD evidence hint. "
    "C = A plus the reviewed semantic layer, no hint. C2 = C plus the evidence hint "
    "(a layer ablation, not a deployable condition).",
    f"- Runs: {', '.join(f'{k} = {v}' for k, v in RUNS.items())}. Model claude-sonnet-5-5.",
    "- A and B share one system prompt. C uses baseline_c_v1, so the A to C gap is the layer "
    "plus that prompt text.",
    "- Accuracy is execution accuracy with a 95% Wilson interval. "
    "Paired intervals and McNemar p use only the discordant questions.",
    "- Leakage caveat: the drafts for loan.status and examination.thrombosis used outside "
    "knowledge of the public dataset, so C may be slightly flattered on those entries.",
    "- Held-out databases are not in this report (no layer, and unread until T19).",
    "",
    "## Accuracy",
    "",
    "| condition | accuracy (95% CI) | SQL errors | tokens in / out | cost | per question |",
    "|---|---|---|---|---|---|",
  ]
  for k in ORDER:
    s = group_stats(runs[k])
    cost = s.cost(prices)
    out.append(
      f"| {k} | {_cell(runs[k])} | {s.errored} | {s.input_tokens:,} / {s.output_tokens:,} | "
      f"${cost:.2f} | ${cost / s.n:.4f} |"
    )

  head = (
    "| comparison | n | second minus first, points (95% CI) "
    "| only second right / only first right | McNemar p |"
  )
  sep = "|---|---|---|---|---|"
  out += ["", "## Paired comparisons", "", head, sep]
  out.append(_pair_row("B vs A (the hint)", runs["A"], runs["B"]))
  out.append(_pair_row("C vs A (the layer)", runs["A"], runs["C"]))
  out.append(_pair_row("C vs B (layer vs hint)", runs["B"], runs["C"]))
  out.append(_pair_row("C2 vs C (the hint, given the layer)", runs["C"], runs["C2"]))
  out.append(_pair_row("C2 vs B (the layer, given the hint)", runs["B"], runs["C2"]))
  out.append(_pair_row("C2 vs A (hint and layer)", runs["A"], runs["C2"]))

  out += [
    "",
    "## By difficulty",
    "",
    "| difficulty | n | A | B | C | C2 |",
    "|---|---|---|---|---|---|",
  ]
  for lv in LEVELS:
    part = {k: [r for r in runs[k] if r.difficulty == lv] for k in runs}
    out.append(f"| {lv} | {len(part['A'])} | " + " | ".join(_cell(part[k]) for k in ORDER) + " |")

  dbs = sorted({r.db_id for r in runs["A"]})
  out += [
    "",
    "## By database",
    "",
    "| database | n | A | B | C | C2 |",
    "|---|---|---|---|---|---|",
  ]
  for db in dbs:
    part = {k: [r for r in runs[k] if r.db_id == db] for k in runs}
    out.append(f"| {db} | {len(part['A'])} | " + " | ".join(_cell(part[k]) for k in ORDER) + " |")

  dest = REPORTS / "t10_abc_comparison.md"
  dest.write_text("\n".join(out) + "\n", encoding="utf-8")
  print("\n".join(out))
  print(f"\nwritten: {dest}")


if __name__ == "__main__":
  main()
