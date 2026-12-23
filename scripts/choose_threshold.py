"""Choose the confidence threshold for asking (T13.2) from two runs, with no new model calls.

  D        the agent with the critic, no hint (agent_d_noplan)
  D+hint   the same agent given the evidence hint for every question (agent_d_hint)

E at threshold t is: keep D's answer when its confidence is at least t, otherwise ask and use the
D+hint answer (the evaluation answers every clarifying question with the hint). This is exact for
any t, so the whole trade-off can be tabulated at once.

Usage:
  uv run python -m scripts.choose_threshold --tag haiku55 [--write]

Rule for the choice: the highest accuracy among thresholds that ask about at most --max-ask of the
questions (default 50%), because every question asked costs a real user some effort. The cap is a
product decision. --write saves the result to evals/config/thresholds.json, which agent_e reads.
Tuning questions only.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from evals.runners.records import read_records
from evals.runners.report import wilson_interval
from evals.runners.split import load_split

REPORTS = Path(__file__).parents[1] / "evals/reports"
CONFIG = Path(__file__).parents[1] / "evals/config/thresholds.json"


def main() -> None:
  parser = argparse.ArgumentParser(description="Tabulate and choose the ask threshold.")
  parser.add_argument("--tag", default="haiku55")
  parser.add_argument("--base", default="agent_d_noplan")
  parser.add_argument("--hint", default="agent_d_hint")
  parser.add_argument("--max-ask", type=float, default=0.5, help="most questions it may ask")
  parser.add_argument("--write", action="store_true")
  args = parser.parse_args()

  tuning = set(load_split().tuning)
  load = lambda name: {  # noqa: E731
    r.question_id: r
    for r in read_records(REPORTS / f"{name}__{args.tag}.jsonl")
    if r.db_id in tuning
  }
  base, hint = load(args.base), load(args.hint)
  ids = sorted(set(base) & set(hint))
  n = len(ids)

  def at(threshold: float) -> dict:
    asked = silent = correct = 0
    for i in ids:
      confidence = base[i].confidence if base[i].confidence is not None else 0.0
      if confidence >= threshold and base[i].outcome == "answered":
        correct += base[i].match
        silent += not base[i].match
      else:
        asked += 1
        correct += hint[i].match
    return {"t": threshold, "asked": asked / n, "acc": correct / n, "silent": silent / n}

  grid = [0.0, 0.5, 0.6, 0.7, 0.75, 0.78, 0.8, 0.82, 0.85, 0.88, 0.9, 0.95, 1.01]
  rows = [at(t) for t in grid]
  none, everything = rows[0], rows[-1]
  gain = everything["acc"] - none["acc"]
  lines = [
    f"# Ask threshold ({args.tag}, {n} tuning questions)",
    "",
    f"- D = {args.base}: accuracy {none['acc']:.1%}. Asking about everything = {args.hint}: "
    f"accuracy {everything['acc']:.1%}.",
    "- E(t): keep D's answer if its confidence is at least t, else ask and use the hinted answer.",
    "- silent wrong = an unflagged answer from D that is wrong, as a share of all questions.",
    "",
    "| threshold | asked | accuracy | silent wrong (95% CI) |",
    "|---|---|---|---|",
  ]
  for row in rows:
    lo, hi = wilson_interval(round(row["silent"] * n), n)
    label = (
      "0.00 (ask only when the critic never accepted)"
      if row["t"] == 0.0
      else "ask always"
      if row["t"] > 1
      else f"{row['t']:.2f}"
    )
    lines.append(
      f"| {label} | {row['asked']:.1%} | {row['acc']:.1%} | {row['silent']:.1%} "
      f"({lo:.1%} to {hi:.1%}) |"
    )
  eligible = [r for r in rows if r["asked"] <= args.max_ask and r["t"] <= 1]
  chosen = max(eligible, key=lambda r: (r["acc"], -r["asked"])) if eligible else rows[0]
  lines += [
    "",
    f"Rule: the highest accuracy asking at most {args.max_ask:.0%} of questions.",
    f"Chosen threshold: **{chosen['t']:.2f}**. It asks about {chosen['asked']:.1%} of questions "
    f"and reaches {chosen['acc']:.1%} accuracy with {chosen['silent']:.1%} silent wrong, which is "
    f"{(chosen['acc'] - none['acc']) / gain:.0%} of the gain from asking everything.",
  ]
  print("\n".join(lines))
  (REPORTS / f"t13_threshold__{args.tag}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
  if args.write:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(
      json.dumps(
        {
          "answer_threshold": chosen["t"],
          "chosen_on": f"{n} tuning questions, {args.base} and {args.hint}, tag {args.tag}",
          "rule": f"highest accuracy asking at most {args.max_ask:.0%} of questions",
        },
        indent=2,
      )
      + "\n",
      encoding="utf-8",
    )
    print(f"\nwritten: {CONFIG}")


if __name__ == "__main__":
  main()
