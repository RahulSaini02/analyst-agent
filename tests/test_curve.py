"""Tests for the silent-wrong rate and the coverage-accuracy curve (T13.6, T13.7)."""

import pytest

from evals.runners.curve import (
  accuracy_at_coverage,
  coverage_curve,
  render_curve_svg,
  silent_wrong,
)
from evals.runners.records import EvalRecord


def rec(match, outcome="answered", confidence=None, qid=1):
  return EvalRecord(
    question_id=qid,
    db_id="d",
    difficulty="simple",
    predicted_sql="SELECT 1",
    match=match,
    error=None,
    error_type=None,
    latency_s=1.0,
    input_tokens=1,
    output_tokens=1,
    outcome=outcome,
    confidence=confidence,
  )


def test_single_call_runs_answer_everything_unflagged_so_silent_wrong_is_the_miss_rate():
  stats = silent_wrong([rec(True, ""), rec(False, ""), rec(False, ""), rec(True, "")])
  assert (stats.n, stats.silent_wrong, stats.answered_unflagged) == (4, 2, 4)
  assert stats.rate == 0.5 and stats.of_answers == 0.5


def test_only_unflagged_answers_can_be_silently_wrong():
  stats = silent_wrong(
    [
      rec(False, "answered"),  # silent wrong
      rec(False, "low_confidence"),  # flagged: the user was warned
      rec(False, "abstained"),  # no answer given
      rec(False, "clarify"),  # the agent asked instead
      rec(False, "failed"),  # an error the user can see
      rec(True, "answered"),
    ]
  )
  assert stats.silent_wrong == 1 and stats.answered_unflagged == 2 and stats.n == 6
  assert stats.rate == pytest.approx(1 / 6) and stats.of_answers == 0.5
  lo, hi = stats.ci
  assert 0 < lo < stats.rate < hi < 1


def test_silent_wrong_handles_an_empty_list():
  stats = silent_wrong([])
  assert (stats.rate, stats.of_answers) == (0.0, 0.0)


def test_curve_has_one_point_per_confidence_from_strict_to_loose():
  records = [
    rec(True, confidence=0.9),
    rec(True, confidence=0.9),
    rec(False, confidence=0.5),
    rec(True, confidence=0.2),
    rec(False, outcome="failed", confidence=None),
  ]
  points = coverage_curve(records)
  assert [p.threshold for p in points] == [0.9, 0.5, 0.2]
  assert [(p.answered, p.correct) for p in points] == [(2, 2), (3, 2), (4, 3)]
  assert [round(p.coverage, 2) for p in points] == [0.4, 0.6, 0.8]  # of all 5, the failed one never
  assert [round(p.accuracy, 2) for p in points] == [1.0, 0.67, 0.75]
  assert points[0].correct_of_all == 0.4


def test_a_useful_confidence_makes_accuracy_rise_as_coverage_falls():
  records = (
    [rec(True, confidence=0.9) for _ in range(8)]
    + [rec(False, confidence=0.9) for _ in range(2)]
    + [rec(True, confidence=0.3) for _ in range(2)]
    + [rec(False, confidence=0.3) for _ in range(8)]
  )
  strict, loose = coverage_curve(records)
  assert strict.coverage < loose.coverage and strict.accuracy > loose.accuracy


def test_accuracy_at_coverage_picks_the_largest_coverage_not_above_the_request():
  records = [rec(True, confidence=c / 10, qid=c) for c in range(1, 11)]
  points = coverage_curve(records)
  chosen = accuracy_at_coverage(points, 0.5)
  assert chosen.coverage == 0.5 and chosen.threshold == 0.6
  assert accuracy_at_coverage(points, 0.05) is None
  assert coverage_curve([]) == []


def test_the_svg_has_one_line_per_curve_a_dot_per_single_run_and_a_legend():
  curves = {"D": coverage_curve([rec(True, confidence=0.8), rec(False, confidence=0.4)])}
  svg = render_curve_svg(curves, {"A": (1.0, 0.41)})
  assert svg.startswith("<svg") and svg.endswith("</svg>")
  assert svg.count("<polyline") == 1 and svg.count("<circle") == 1
  assert ">D</text>" in svg and ">A</text>" in svg and "coverage" in svg
