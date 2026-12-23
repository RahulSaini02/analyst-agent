"""Tests for the eval summaries behind the admin dashboard."""

import json
from dataclasses import asdict

import pytest

from evals.runners import dashboard
from evals.runners.records import EvalRecord


def rec(qid, match, outcome="", confidence=None, latency=1.0, db="formula_1", set_match=None):
  return EvalRecord(
    question_id=qid,
    db_id=db,
    difficulty="simple",
    predicted_sql="SELECT 1",
    match=match,
    error=None,
    error_type=None,
    latency_s=latency,
    input_tokens=1_000_000,
    output_tokens=0,
    model="claude-haiku-5-5",
    outcome=outcome,
    confidence=confidence,
    set_match=set_match,
  )


def test_condition_of_parses_file_stems():
  assert dashboard.condition_of("baseline_b_v2__haiku55") == ("baseline_b", "haiku55")
  assert dashboard.condition_of("agent_v_hint__sonnet55") == ("agent_v_hint", "sonnet55")
  assert dashboard.condition_of("baseline_c_v1") == ("baseline_c", "")


def test_summary_counts_unflagged_answers_cost_and_median():
  records = [
    rec(1, True, "answered", 1.0, latency=1.0, set_match=True),
    rec(2, False, "answered", 1.0, latency=2.0, set_match=True),
    rec(3, False, "low_confidence", 0.4, latency=9.0, set_match=False),
    rec(4, True, "answered", 0.8, latency=3.0, set_match=True),
  ]
  s = dashboard.summarize("agent_v__haiku55", records)
  assert s.label == "V: 5 candidates + vote" and s.n == 4 and s.accuracy == 0.5
  assert s.set_accuracy == 0.75
  assert s.answered == 3 and s.answered_correct == 2
  assert s.answered_accuracy == pytest.approx(2 / 3)
  assert s.silent_wrong_rate == 0.25  # question 2: unflagged and wrong
  assert s.median_latency_s == 2.0
  assert s.cost_usd == pytest.approx(0.40)  # 4 x 1M Haiku input tokens at $0.10
  assert s.accuracy_low < 0.5 < s.accuracy_high


def test_set_accuracy_is_none_when_any_record_lacks_it():
  s = dashboard.summarize("baseline_a_v2", [rec(1, True, set_match=True), rec(2, False)])
  assert s.set_accuracy is None and s.answered_accuracy == 0.5


def test_summaries_read_tuning_records_only(tmp_path):
  path = tmp_path / "agent_v__x.jsonl"
  rows = [rec(1, True, db="formula_1"), rec(2, False, db="superhero")]  # superhero is held out
  path.write_text("\n".join(json.dumps(asdict(r)) for r in rows) + "\n")
  (tmp_path / "planner_recall_x.jsonl").write_text("{}\n")
  out = dashboard.summaries(tmp_path)
  assert len(out) == 1 and out[0].n == 1 and out[0].accuracy == 1.0


def test_breakdown_and_curve_points():
  records = [rec(1, True, "answered", 1.0), rec(2, False, "answered", 0.6, db="toxicology")]
  per_db = dashboard.breakdown(records, "db_id")
  assert [r["db_id"] for r in per_db] == ["formula_1", "toxicology"]
  points = dashboard.curve_points(records)
  assert points[0]["threshold"] == 1.0 and points[0]["accuracy"] == 1.0
  assert points[-1]["coverage"] == 1.0
