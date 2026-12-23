"""Statistics for the results table (T18): bootstrap intervals, paired tests, plain verdicts.

  bootstrap_ci        percentile interval of a mean, by resampling questions with replacement
  paired_bootstrap    interval of the difference between two runs on the same questions,
                      resampling question ids so each pair stays together
  verdict             one sentence per comparison: real when McNemar p < 0.05 and the paired
                      interval excludes zero, otherwise "not shown to differ"

Bootstrap and Wilson intervals agree closely at n = 367; the bootstrap is used because it extends
to any metric (silent wrong, accuracy on answered) without a formula. A fixed seed makes every
report reproducible.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from evals.runners.records import EvalRecord
from evals.runners.report import mcnemar_exact_p

N_BOOT = 2000
SEED = 20261222


def bootstrap_ci(
  values: Sequence[float], n_boot: int = N_BOOT, seed: int = SEED, level: float = 0.95
) -> tuple[float, float]:
  """Percentile bootstrap interval of the mean of values."""
  if not values:
    return (0.0, 0.0)
  rng = random.Random(seed)
  n = len(values)
  means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
  lo = means[int((1 - level) / 2 * n_boot)]
  hi = means[min(n_boot - 1, int((1 + level) / 2 * n_boot))]
  return (lo, hi)


def metric_ci(
  records: list[EvalRecord],
  metric: Callable[[list[EvalRecord]], float],
  n_boot: int = N_BOOT,
  seed: int = SEED,
) -> tuple[float, float, float]:
  """(value, low, high) of any metric of a run, resampling its questions."""
  if not records:
    return (0.0, 0.0, 0.0)
  rng = random.Random(seed)
  n = len(records)
  samples = sorted(metric([records[rng.randrange(n)] for _ in range(n)]) for _ in range(n_boot))
  return (metric(records), samples[int(0.025 * n_boot)], samples[int(0.975 * n_boot)])


@dataclass(frozen=True)
class Comparison:
  name_a: str
  name_b: str
  n: int
  acc_a: float
  acc_b: float
  diff: float  # b minus a
  low: float
  high: float
  only_a: int  # right in a, wrong in b
  only_b: int
  p_value: float

  @property
  def real(self) -> bool:
    return self.p_value < 0.05 and (self.low > 0 or self.high < 0)

  def sentence(self) -> str:
    points = (
      f"{self.diff * 100:+.1f} points (95% CI {self.low * 100:+.1f} to {self.high * 100:+.1f})"
    )
    p = "p < 0.001" if self.p_value < 0.001 else f"p = {self.p_value:.2f}"
    if self.real:
      better = self.name_b if self.diff > 0 else self.name_a
      return (
        f"{self.name_b} vs {self.name_a}: {points}, {p}. The difference is real: {better} is "
        f"more accurate ({self.only_b} questions only {self.name_b} got right, {self.only_a} only "
        f"{self.name_a})."
      )
    return (
      f"{self.name_b} vs {self.name_a}: {points}, {p}. Not shown to differ: the interval "
      "includes zero or the test is not significant."
    )


def paired_bootstrap(
  a: list[EvalRecord],
  b: list[EvalRecord],
  *,
  name_a: str,
  name_b: str,
  correct: Callable[[EvalRecord], bool] = lambda r: r.match,
  n_boot: int = N_BOOT,
  seed: int = SEED,
) -> Comparison:
  """Compare two runs on the questions both answered (by question id)."""
  by_id = {r.question_id: r for r in b}
  pairs = [(correct(r), correct(by_id[r.question_id])) for r in a if r.question_id in by_id]
  n = len(pairs)
  if not n:
    return Comparison(name_a, name_b, 0, 0, 0, 0, 0, 0, 0, 0, 1.0)
  diffs = [int(y) - int(x) for x, y in pairs]
  low, high = bootstrap_ci(diffs, n_boot, seed)
  only_a = sum(x and not y for x, y in pairs)
  only_b = sum(y and not x for x, y in pairs)
  return Comparison(
    name_a,
    name_b,
    n,
    sum(x for x, _ in pairs) / n,
    sum(y for _, y in pairs) / n,
    sum(diffs) / n,
    low,
    high,
    only_a,
    only_b,
    mcnemar_exact_p(only_a, only_b),
  )
