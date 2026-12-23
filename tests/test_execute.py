"""Tests for the execute node (T11.5). A fake SQL runner: no database."""

from datetime import date
from decimal import Decimal

from analyst.agents.execute import make_execute_node, route_after_execute
from analyst.agents.state import Attempt, new_state, summarize_rows
from analyst.connectors.sql_runner import RunResult


class FakeRunner:
  def __init__(self, result: RunResult):
    self.result = result
    self.statements = []

  def __call__(self, sql):
    self.statements.append(sql)
    return self.result


def state_with(sql="SELECT 1", **over):
  s = new_state("q", "shop", run_id="r1")
  s["attempts"] = [Attempt(number=1, sql=sql, dry_run_ok=True)]
  s.update(over)
  return s


def test_a_good_run_keeps_a_summary_not_the_rows():
  rows = [(1, Decimal("2.5"), date(2020, 1, 1))] * 3
  runner = FakeRunner(RunResult(rows, None, None, 0.2, ["a", "b", "c"]))
  update = make_execute_node(runner)(state_with("SELECT a, b, c FROM t"))

  assert runner.statements == ["SELECT a, b, c FROM t"]
  attempt = update["attempts"][0]
  assert attempt.executed and attempt.error is None and attempt.ran_clean
  assert attempt.result.row_count == 3 and attempt.result.columns == ["a", "b", "c"]
  assert attempt.result.sample_rows[0] == [1, "2.5", "2020-01-01"]
  assert attempt.result.duplicate_rows == 2  # three identical rows, one distinct
  step = update["trace"][0]
  assert (step.index, step.node, step.latency_s) == (0, "execute", 0.2)
  assert step.data["ok"] is True and step.data["row_count"] == 3
  assert step.summary == "attempt 1: 3 rows"


def test_a_run_time_error_is_saved_with_its_type_and_cut_to_length():
  err = RunResult(None, "[22012] division by zero " + "x" * 2000, "db_error", 0.1)
  update = make_execute_node(FakeRunner(err))(state_with())
  attempt = update["attempts"][0]
  assert attempt.executed and not attempt.ran_clean
  assert attempt.error.startswith("[22012] division by zero") and len(attempt.error) == 600
  assert attempt.error_type == "db_error" and attempt.result is None
  assert update["trace"][0].data == {"attempt": 1, "ok": False, "error_type": "db_error"}
  assert update["trace"][0].error == attempt.error


def test_a_timeout_without_text_still_gives_feedback():
  update = make_execute_node(FakeRunner(RunResult(None, None, "timeout", 30.0)))(state_with())
  assert update["attempts"][0].error == "The query failed."


def test_an_empty_result_is_a_clean_run_with_zero_rows():
  update = make_execute_node(FakeRunner(RunResult([], None, None, 0.0, ["a"])))(state_with())
  attempt = update["attempts"][0]
  assert attempt.ran_clean and attempt.result.row_count == 0


def test_routing_after_execute():
  ok = Attempt(number=1, sql="x", executed=True, result=summarize_rows([(1,)], ["a"]))
  bad = Attempt(number=1, sql="x", executed=True, error="boom", error_type="db_error")
  assert route_after_execute(state_with(attempts=[ok])) == "ok"
  assert route_after_execute(state_with(attempts=[bad], retries=0)) == "retry"
  assert route_after_execute(state_with(attempts=[bad], retries=2)) == "retry"
  assert route_after_execute(state_with(attempts=[bad], retries=3)) == "finish"


def test_duplicate_rows_are_counted_over_the_whole_result_not_the_sample():
  rows = [(i % 2,) for i in range(100)]
  summary = summarize_rows(rows, ["x"])
  assert summary.duplicate_rows == 98 and len(summary.sample_rows) == 20
  assert summarize_rows([(1,), (2,)], ["x"]).duplicate_rows == 0
