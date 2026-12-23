"""Tests for bootstrap intervals, paired comparisons and verdict sentences (T18)."""

from evals.runners.records import EvalRecord
from evals.runners.stats import bootstrap_ci, metric_ci, paired_bootstrap


def rec(qid, match):
  return EvalRecord(qid, "formula_1", "simple", "SELECT 1", match, None, None, 1.0, 0, 0)


def test_bootstrap_ci_brackets_the_mean_and_is_reproducible():
  values = [1.0] * 70 + [0.0] * 30
  low, high = bootstrap_ci(values)
  assert low < 0.7 < high and 0.55 < low and high < 0.85
  assert bootstrap_ci(values) == (low, high)  # fixed seed
  assert bootstrap_ci([1.0] * 10) == (1.0, 1.0)
  assert bootstrap_ci([]) == (0.0, 0.0)


def test_metric_ci_works_for_any_metric():
  records = [rec(i, i % 4 != 0) for i in range(200)]
  value, low, high = metric_ci(records, lambda rs: sum(r.match for r in rs) / len(rs))
  assert value == 0.75 and low < 0.75 < high


def test_paired_comparison_verdicts():
  a = [rec(i, i < 50) for i in range(100)]
  b = [rec(i, i < 80) for i in range(100)]
  real = paired_bootstrap(a, b, name_a="A", name_b="B")
  assert real.diff == 0.3 and real.only_b == 30 and real.only_a == 0 and real.real
  assert "The difference is real: B is more accurate" in real.sentence()

  same = paired_bootstrap(a, [rec(i, i < 51) for i in range(100)], name_a="A", name_b="B")
  assert not same.real and "Not shown to differ" in same.sentence()

  assert paired_bootstrap(a, [], name_a="A", name_b="B").n == 0
