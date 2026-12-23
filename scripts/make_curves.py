"""Silent-wrong rates and coverage-accuracy curves for the agent conditions (T13.6, T13.7).

Usage:
  uv run python -m scripts.make_curves --tag haiku55 --price-in 0.10 --price-out 0.50 \
    --price-cache-write 0.125 --price-cache-read 0.01

Reads evals/reports/<run>__<tag>.jsonl for every run that exists and writes
evals/reports/t13_curves__<tag>.md and .svg. Only tuning questions that every shown run scored are
counted, so every row covers the same questions. Held-out questions are never read.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from evals.runners.curve import (
  CurvePoint,
  accuracy_at_coverage,
  coverage_curve,
  render_curve_svg,
  silent_wrong,
)
from evals.runners.records import read_records
from evals.runners.report import Prices, group_stats, paired_stats, split_records
from evals.runners.split import load_split

REPORTS = Path(__file__).parents[1] / "evals/reports"
RUNS = {
  "A": "baseline_a_v2",
  "B": "baseline_b_v2",
  "C": "baseline_c_v1",
  "C2": "baseline_c2_v1",
  "T11": "agent_t11",
  "noplan": "agent_noplan",
  "tables": "agent_tables",
  "P2": "agent_p2",
  "D+plan": "agent_d",
  "D": "agent_d_noplan",
  "D+hint": "agent_d_hint",
  "E": "agent_e",
}
PAIRS = [
  ("D vs C (the loop and critic)", "C", "D"),
  ("D vs no-critic loop", "noplan", "D"),
  ("E vs D (asking)", "D", "E"),
  ("E vs C", "C", "E"),
  ("E vs B (hint on every question)", "B", "E"),
  ("D+hint vs C2 (loop and critic with the hint)", "C2", "D+hint"),
]
COVERAGES = [1.0, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3]


def pct(x: float) -> str:
  return f"{x:.1%}"


def main() -> None:
  parser = argparse.ArgumentParser(description="Build the silent-wrong and curve report.")
  parser.add_argument("--tag", default="haiku55")
  parser.add_argument("--price-in", type=float, required=True)
  parser.add_argument("--price-out", type=float, required=True)
  parser.add_argument("--price-cache-write", type=float)
  parser.add_argument("--price-cache-read", type=float)
  parser.add_argument("--conditions", nargs="+", default=list(RUNS), choices=list(RUNS))
  args = parser.parse_args()
  prices = Prices(args.price_in, args.price_out, args.price_cache_write, args.price_cache_read)
  suffix = f"__{args.tag}" if args.tag else ""

  split = load_split()
  loaded = {}
  for key in args.conditions:
    path = REPORTS / f"{RUNS[key]}{suffix}.jsonl"
    if path.exists():
      loaded[key] = split_records(read_records(path), split)[0]
  common = set.intersection(*({r.question_id for r in recs} for recs in loaded.values()))
  runs = {k: [r for r in recs if r.question_id in common] for k, recs in loaded.items()}
  n = len(common)

  out = [
    f"# T13: silent-wrong rate and coverage-accuracy curves ({args.tag})",
    "",
    f"- Questions: {n} tuning questions scored in every run shown. Held-out is not used.",
    "- Silent wrong = an answer returned with no uncertainty flag (outcome answered, or a "
    "single-call run) that does not match the gold result. Low-confidence answers, abstentions, "
    "questions to the user and failed queries are visible to the user, so they are not silent.",
    "- Coverage = share of all questions answered at or above the confidence threshold. "
    "Accuracy = share of those answers that are right.",
    "",
    "## Silent-wrong rate",
    "",
    "| condition | accuracy | silent wrong (95% CI) | wrong share of unflagged answers | "
    "outcomes | asked | cost |",
    "|---|---|---|---|---|---|---|",
  ]
  for key, recs in runs.items():
    s = group_stats(recs)
    sw = silent_wrong(recs)
    lo, hi = sw.ci
    outcomes = {}
    for r in recs:
      label = r.outcome or "answered*"
      outcomes[label] = outcomes.get(label, 0) + 1
    shown = ", ".join(f"{k} {v}" for k, v in sorted(outcomes.items(), key=lambda kv: -kv[1]))
    asked = sum(r.clarified for r in recs)
    cost = s.cost(prices)
    out.append(
      f"| {key} | {pct(s.accuracy)} | {pct(sw.rate)} ({pct(lo)} to {pct(hi)}) | "
      f"{pct(sw.of_answers)} | {shown} | {asked} | "
      f"{f'${cost:.2f}' if cost is not None else 'n/a'} |"
    )
  out += ["", "*answered\\* = a single-call run, which always answers unflagged.", ""]

  out += ["## Paired comparisons", ""]
  out += ["| comparison | n | second minus first, points (95% CI) | only second / only first | p |"]
  out += ["|---|---|---|---|---|"]
  for label, first, second in PAIRS:
    if first in runs and second in runs:
      p = paired_stats(runs[first], runs[second])
      lo, hi = p.diff_ci
      pv = "<0.001" if p.p_value < 0.001 else f"{p.p_value:.3f}"
      out.append(
        f"| {label} | {p.n} | {p.diff * 100:+.1f} ({lo * 100:+.1f} to {hi * 100:+.1f}) | "
        f"{p.only_b} / {p.only_a} | {pv} |"
      )
  out += [""]

  curves: dict[str, list[CurvePoint]] = {}
  for key in ("D", "E"):
    if key in runs and any(r.confidence is not None for r in runs[key]):
      curves[key] = coverage_curve(runs[key])
  if curves:
    out += ["## Coverage and accuracy by confidence threshold", ""]
    out += ["| coverage | " + " | ".join(f"{k}: accuracy (threshold)" for k in curves) + " |"]
    out += ["|---|" + "---|" * len(curves)]
    for target in COVERAGES:
      cells = []
      for points in curves.values():
        p = accuracy_at_coverage(points, target)
        cells.append(f"{pct(p.accuracy)} ({p.threshold:.2f})" if p else "n/a")
      out.append(f"| {pct(target)} | " + " | ".join(cells) + " |")
    singles = {k: (1.0, group_stats(runs[k]).accuracy) for k in ("A", "B", "C", "C2") if k in runs}
    svg_path = REPORTS / f"t13_curves{suffix}.svg"
    svg_path.write_text(render_curve_svg(curves, singles), encoding="utf-8")
    out += ["", f"![coverage against accuracy](t13_curves{suffix}.svg)", ""]
    out += ["Dots are single-call conditions, which answer everything (coverage 100%)."]
    out += [""]

  dest = REPORTS / f"t13_curves{suffix}.md"
  dest.write_text("\n".join(out) + "\n", encoding="utf-8")
  print("\n".join(out))
  print(f"\nwritten: {dest}")


if __name__ == "__main__":
  main()
