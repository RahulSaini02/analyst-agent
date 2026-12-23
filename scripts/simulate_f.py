"""Agent F (vote + clarification) at any threshold, from two runs and no new model calls.

  V        5 candidates and a vote, no hint (agent_v)
  V+hint   the same, with the evidence hint on every question (agent_v_hint)

F at threshold t: when V's agreement is at least t, F answers with V's result. Otherwise F asks a
clarifying question; the evaluation answers it with the hint, so F returns the V+hint result,
flagged low confidence when that run's agreement is also below t. This is the same flow as a live
agent_f run (the clarifying question's wording does not change the oracle's answer), except that
the samples are not drawn again. The clarify call itself (a few hundred tokens) is not counted.

Usage:
  uv run python -m scripts.simulate_f --tag sonnet55 [--threshold 1.0] [--write]

--write saves F at --threshold as evals/reports/agent_f_sim__<tag>.jsonl for the dashboard and the
report. --vu also saves agent_vu__<tag>.jsonl: V's own answers, flagged when agreement is below
--threshold (the deployed policy: never ask first). That one is exact, not a simulation: the SQL
and the agreement are V's, only the flag moves. Tuning questions only.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path

from evals.runners.records import EvalRecord, append_record, read_records
from evals.runners.report import wilson_interval
from evals.runners.split import load_split

REPORTS = Path(__file__).parents[1] / "evals/reports"
# Exact only at or above the flag threshold V was run with (0.8): below it, V's records do not say
# whether a low_confidence outcome came from the gate or from a rejected (empty) result.
GRID = [0.8, 1.0, 1.01]


def compose(base: EvalRecord, hint: EvalRecord, t: float) -> EvalRecord:
  """F's record for one question. t above 1 means: ask every question, flag below 1.0."""
  confidence = base.confidence if base.confidence is not None else 0.0
  flag_t = min(t, 1.0)
  if confidence >= t and base.outcome == "answered":
    return replace(base, prompt_version=f"agent_f_sim@{t:.2f}<-{base.prompt_version}")
  hint_conf = hint.confidence if hint.confidence is not None else 0.0
  outcome = "answered" if hint_conf >= flag_t and hint.outcome == "answered" else "low_confidence"
  if hint.outcome in ("failed", "abstained"):
    outcome = hint.outcome
  return replace(
    hint,
    outcome=outcome,
    clarified=True,
    latency_s=base.latency_s + hint.latency_s,
    input_tokens=base.input_tokens + hint.input_tokens,
    output_tokens=base.output_tokens + hint.output_tokens,
    cache_read_tokens=base.cache_read_tokens + hint.cache_read_tokens,
    cache_write_tokens=base.cache_write_tokens + hint.cache_write_tokens,
    prompt_version=f"agent_f_sim@{t:.2f}<-{hint.prompt_version}",
  )


def reflag(base: EvalRecord, t: float) -> EvalRecord:
  """V's record with the flag set at threshold t (exact for t at or above V's own 0.8)."""
  if base.outcome not in ("answered", "low_confidence"):
    return replace(base, prompt_version=f"agent_vu@{t:.2f}<-{base.prompt_version}")
  confidence = base.confidence if base.confidence is not None else 0.0
  outcome = "answered" if confidence >= t and base.outcome == "answered" else "low_confidence"
  return replace(base, outcome=outcome, prompt_version=f"agent_vu@{t:.2f}<-{base.prompt_version}")


def table(records: list[EvalRecord]) -> dict:
  n = len(records)
  unflagged = [r for r in records if r.outcome == "answered"]
  return {
    "n": n,
    "asked": sum(r.clarified for r in records) / n,
    "acc": sum(r.match for r in records) / n,
    "set": sum(bool(r.set_match) for r in records) / n,
    "silent": sum(not r.match for r in unflagged) / n,
    "coverage": len(unflagged) / n,
    "ans_acc": sum(r.match for r in unflagged) / len(unflagged) if unflagged else 0.0,
    "ans_set": sum(bool(r.set_match) for r in unflagged) / len(unflagged) if unflagged else 0.0,
    "answered": len(unflagged),
    "ans_correct": sum(r.match for r in unflagged),
  }


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  parser.add_argument("--tag", default="sonnet55")
  parser.add_argument("--base", default="agent_v")
  parser.add_argument("--hint", default="agent_v_hint")
  parser.add_argument("--threshold", type=float, default=1.0)
  parser.add_argument("--write", action="store_true")
  parser.add_argument("--vu", action="store_true", help="also write agent_vu (flag, never ask)")
  args = parser.parse_args()

  tuning = set(load_split().tuning)

  def load(name: str) -> dict[int, EvalRecord]:
    path = REPORTS / f"{name}__{args.tag}.jsonl"
    return {r.question_id: r for r in read_records(path) if r.db_id in tuning}

  base, hint = load(args.base), load(args.hint)
  ids = sorted(set(base) & set(hint))
  lines = [
    f"# Agent F simulated from {args.base} and {args.hint} ({args.tag}, {len(ids)} tuning "
    "questions)",
    "",
    "| threshold | asked | accuracy | BIRD set | silent wrong | answered unflagged | "
    "accuracy on answered (95% CI) | set accuracy on answered |",
    "|---|---|---|---|---|---|---|---|",
  ]
  for t in GRID:
    row = table([compose(base[i], hint[i], t) for i in ids])
    lo, hi = wilson_interval(row["ans_correct"], row["answered"])
    label = "ask every question" if t > 1 else f"{t:.1f}"
    lines.append(
      f"| {label} | {row['asked']:.1%} | {row['acc']:.1%} | {row['set']:.1%} | "
      f"{row['silent']:.1%} | {row['coverage']:.1%} | {row['ans_acc']:.1%} "
      f"({lo:.1%} to {hi:.1%}) | {row['ans_set']:.1%} |"
    )
  print("\n".join(lines))
  out_md = REPORTS / f"agent_f_sweep__{args.tag}.md"
  out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
  print(f"\nwritten: {out_md}")
  vu = table([reflag(base[i], args.threshold) for i in ids])
  print(
    f"\nflag only (agent_vu) at {args.threshold:.2f}: answered unflagged {vu['coverage']:.1%}, "
    f"accuracy on answered {vu['ans_acc']:.1%} strict, {vu['ans_set']:.1%} set; "
    f"silent wrong {vu['silent']:.1%}"
  )
  if args.vu:
    out = REPORTS / f"agent_vu__{args.tag}.jsonl"
    out.unlink(missing_ok=True)
    for i in ids:
      append_record(out, reflag(base[i], args.threshold))
    print(f"written: {out}")
  if args.write:
    out = REPORTS / f"agent_f_sim__{args.tag}.jsonl"
    out.unlink(missing_ok=True)
    for i in ids:
      append_record(out, compose(base[i], hint[i], args.threshold))
    print(f"written: {out} at threshold {args.threshold:.2f}")


if __name__ == "__main__":
  main()
