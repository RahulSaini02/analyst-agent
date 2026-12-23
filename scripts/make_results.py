"""The results table with intervals and verdicts (T18.3, T18.4). Tuning questions only.

Usage: uv run python -m scripts.make_results     -> evals/reports/results__tuning.md

Every number gets a 95% bootstrap interval (2,000 resamples of the questions, fixed seed). Each
planned comparison gets one sentence saying whether the difference is real: McNemar p < 0.05 and
a paired bootstrap interval that excludes zero. Strict accuracy is the headline; BIRD's set
comparison is shown where the records carry it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from evals.runners.dashboard import LABELS, condition_of, tuning_records
from evals.runners.records import EvalRecord
from evals.runners.stats import metric_ci, paired_bootstrap

ROOT = Path(__file__).parents[1]
REPORTS = ROOT / "evals/reports"
OUT = REPORTS / "results__tuning.md"

RUNS = [
  "baseline_a_v2__haiku55",
  "baseline_b_v2__haiku55",
  "baseline_c_v1__haiku55",
  "baseline_c2_v1__haiku55",
  "agent_d_noplan__haiku55",
  "agent_e__haiku55",
  "baseline_a_v2",
  "baseline_b_v2",
  "baseline_c_v1",
  "baseline_c2_v1",
  "agent_v__sonnet55",
  "agent_v_hint__sonnet55",
  "agent_f_sim__sonnet55",
  "agent_v__opus55",
  "agent_v_hint__opus55",
  "agent_f_sim__opus55",
  "agent_vu__opus55",
]
COMPARISONS = [
  ("baseline_a_v2", "baseline_b_v2", "what the BIRD hint buys (Sonnet)"),
  ("baseline_a_v2", "baseline_c_v1", "what the semantic layer buys (Sonnet)"),
  ("baseline_b_v2", "baseline_c_v1", "layer vs hint (Sonnet)"),
  ("baseline_c_v1__haiku55", "agent_d_noplan__haiku55", "the critic loop (D) over C (Haiku)"),
  ("agent_d_noplan__haiku55", "agent_e__haiku55", "asking first (E) over D (Haiku)"),
  ("baseline_c_v1", "agent_v__sonnet55", "the vote agent over C (Sonnet)"),
  ("agent_v__sonnet55", "agent_f_sim__sonnet55", "asking first (F) over V (Sonnet)"),
  ("agent_v__sonnet55", "agent_v__opus55", "Opus over Sonnet, same vote agent"),
  ("agent_v_hint__opus55", "agent_v__opus55", "layer only vs layer + hint (Opus)"),
  ("agent_v__opus55", "agent_f_sim__opus55", "asking first (F) over V (Opus)"),
]
SHORT = {
  "claude-haiku-5-5": "Haiku 5.5",
  "claude-sonnet-5-5": "Sonnet 5.5",
  "claude-opus-5-5": "Opus 5.5",
}


def accuracy(rs: list[EvalRecord]) -> float:
  return sum(r.match for r in rs) / len(rs) if rs else 0.0


def set_accuracy(rs: list[EvalRecord]) -> float:
  return sum(bool(r.set_match) for r in rs) / len(rs) if rs else 0.0


def silent_wrong(rs: list[EvalRecord]) -> float:
  return sum(r.outcome in ("", "answered") and not r.match for r in rs) / len(rs) if rs else 0.0


def unflagged_accuracy(rs: list[EvalRecord]) -> float:
  answered = [r for r in rs if r.outcome in ("", "answered")]
  return sum(r.match for r in answered) / len(answered) if answered else 0.0


def ci_text(value: float, low: float, high: float) -> str:
  return f"{value * 100:.1f}% ({low * 100:.1f} to {high * 100:.1f})"


def name_of(stem: str, rs: list[EvalRecord]) -> str:
  condition, _ = condition_of(stem)
  model = SHORT.get(rs[0].model, rs[0].model) if rs else ""
  return f"{LABELS.get(condition, condition)}, {model}"


def main() -> None:
  loaded = {}
  for stem in RUNS:
    path = REPORTS / f"{stem}.jsonl"
    if path.exists():
      loaded[stem] = tuning_records(path)
  lines = [
    f"# Results with intervals, tuning split ({datetime.now(UTC).date().isoformat()})",
    "",
    "BIRD Mini-Dev, PostgreSQL, 8 tuning databases (367 scored questions). Held-out databases",
    "are sealed until the final run. 95% bootstrap intervals (2,000 resamples, fixed seed) in",
    "brackets.",
    "Strict accuracy is the headline. Silent wrong = answered with no flag and wrong.",
    "",
    "| run | n | accuracy | BIRD set | silent wrong | unflagged | accuracy of unflagged |",
    "|---|---|---|---|---|---|---|",
  ]
  for stem, rs in loaded.items():
    has_set = all(r.set_match is not None for r in rs)
    unflagged = sum(r.outcome in ("", "answered") for r in rs) / len(rs)
    lines.append(
      f"| {name_of(stem, rs)} | {len(rs)} | {ci_text(*metric_ci(rs, accuracy))} | "
      f"{ci_text(*metric_ci(rs, set_accuracy)) if has_set else 'n/a'} | "
      f"{ci_text(*metric_ci(rs, silent_wrong))} | {unflagged * 100:.1f}% | "
      f"{ci_text(*metric_ci(rs, unflagged_accuracy))} |"
    )
  lines += ["", "## Comparisons (paired, same questions, strict accuracy)", ""]
  for a, b, what in COMPARISONS:
    if a not in loaded or b not in loaded:
      continue
    comparison = paired_bootstrap(
      loaded[a], loaded[b], name_a=name_of(a, loaded[a]), name_b=name_of(b, loaded[b])
    )
    lines.append(f"- **{what}.** {comparison.sentence()}")
  OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
  print("\n".join(lines))
  print(f"\nwritten: {OUT}")


if __name__ == "__main__":
  main()
