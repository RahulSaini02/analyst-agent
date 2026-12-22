"""Tests for the agent state (T11.1). Offline: no model, no database."""

import json
from datetime import date
from decimal import Decimal

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from analyst.agents.state import (
  MAX_RETRIES,
  SAMPLE_ROWS,
  AgentState,
  Attempt,
  CriticVerdict,
  Plan,
  ToolCall,
  TraceStep,
  best_attempt,
  merge_attempts,
  new_state,
  next_attempt_number,
  retries_left,
  summarize_rows,
)


def ok_result(n: int = 1):
  return summarize_rows([(1,)] * n, ["x"])


def attempt(number, sql="SELECT 1", ran=True, accept=None):
  verdict = None if accept is None else CriticVerdict(accept=accept, source="rules")
  return Attempt(
    number=number,
    sql=sql,
    dry_run_ok=True,
    executed=ran,
    error=None if ran else "boom",
    error_type=None if ran else "db_error",
    result=ok_result() if ran else None,
    verdict=verdict,
  )


def test_new_state_has_the_documented_defaults():
  s = new_state("How many?", "toy", run_id="r1")
  assert (s["run_id"], s["question"], s["db_id"], s["evidence"]) == ("r1", "How many?", "toy", "")
  assert s["plan"] is None and s["attempts"] == [] and s["trace"] == []
  assert (s["retries"], s["feedback"], s["outcome"], s["final_sql"]) == (0, "", None, None)


def test_new_state_makes_a_unique_run_id_when_none_is_given():
  assert new_state("q", "d")["run_id"] != new_state("q", "d")["run_id"]


def test_records_are_frozen_and_reject_unknown_fields():
  step = TraceStep(index=0, node="plan", summary="x")
  with pytest.raises(ValidationError):
    step.summary = "changed"
  with pytest.raises(ValidationError):
    Plan(route="answer", surprise=1)
  with pytest.raises(ValidationError):
    Plan(route="maybe")  # not one of answer, clarify, refuse


def test_retries_left_counts_down_and_stops_at_zero():
  s = new_state("q", "d")
  assert retries_left(s) == MAX_RETRIES == 3
  s["retries"] = 2
  assert retries_left(s) == 1
  s["retries"] = 7
  assert retries_left(s) == 0


def test_next_attempt_number_follows_the_attempts_so_far():
  s = new_state("q", "d")
  assert next_attempt_number(s) == 1
  s["attempts"] = [attempt(1), attempt(2)]
  assert next_attempt_number(s) == 3


def test_merge_attempts_appends_new_numbers_and_replaces_existing_ones():
  first = attempt(1, "SELECT 1", ran=False)
  updated = attempt(1, "SELECT 1", ran=True, accept=True)
  merged = merge_attempts([first], [updated, attempt(2)])
  assert [a.number for a in merged] == [1, 2]
  assert merged[0].verdict.accept is True  # the update replaced the first record
  assert merge_attempts([], []) == []


def test_best_attempt_prefers_accepted_then_latest_clean_then_latest():
  s = new_state("q", "d")
  assert best_attempt(s) is None

  s["attempts"] = [attempt(1, ran=False), attempt(2, ran=False)]
  assert best_attempt(s).number == 2  # nothing ran clean: the latest

  s["attempts"] = [attempt(1, accept=False), attempt(2, ran=False)]
  assert best_attempt(s).number == 1  # the latest that ran clean

  s["attempts"] = [attempt(1, accept=True), attempt(2, accept=False)]
  assert best_attempt(s).number == 1  # an accepted one beats a later rejected one


def test_ran_clean_needs_execution_no_error_and_a_result():
  assert attempt(1).ran_clean
  assert not attempt(1, ran=False).ran_clean
  assert not Attempt(number=1, sql="x", dry_run_ok=True).ran_clean  # never executed


def test_summarize_rows_is_json_safe_counts_nulls_and_truncates():
  rows = [(i, Decimal("1.50"), date(2020, 1, 2), None if i % 2 else "a") for i in range(30)]
  summary = summarize_rows(rows, ["id", "amount", "day", "tag"])
  assert summary.row_count == 30 and summary.truncated
  assert len(summary.sample_rows) == SAMPLE_ROWS
  assert summary.sample_rows[0] == [0, "1.50", "2020-01-02", "a"]
  assert summary.null_counts == [0, 0, 0, 15]  # counted over all 30 rows, not the sample
  json.dumps(summary.model_dump())  # nothing left that JSON cannot hold


def test_summarize_rows_handles_empty_and_small_results():
  empty = summarize_rows([], ["a", "b"])
  assert (empty.row_count, empty.sample_rows, empty.null_counts) == (0, [], [0, 0])
  assert not empty.truncated
  assert summarize_rows([(1, 2)]).null_counts == [0, 0]  # width taken from the first row


def test_trace_step_round_trips_through_json_with_tool_calls():
  step = TraceStep(
    index=3,
    node="plan",
    summary="chose 2 tables",
    tool_calls=[ToolCall(name="get_schema", arguments={"table": "loan"}, result_preview="CREATE")],
    data={"tables": ["loan", "account"]},
  )
  again = TraceStep.model_validate(json.loads(step.model_dump_json()))
  assert again == step


def test_the_state_works_in_a_langgraph_graph_with_the_in_memory_checkpointer():
  def plan_node(state: AgentState) -> dict:
    return {
      "plan": Plan(tables=["loan"]),
      "trace": [TraceStep(index=len(state["trace"]), node="plan", summary="planned")],
    }

  def write_node(state: AgentState) -> dict:
    return {
      "attempts": [attempt(1, ran=False)],
      "trace": [TraceStep(index=len(state["trace"]), node="write_sql", summary="wrote")],
    }

  def retry_node(state: AgentState) -> dict:
    return {
      "attempts": [attempt(1, ran=True, accept=True)],  # updates attempt 1, adds no new one
      "retries": state["retries"] + 1,
      "trace": [TraceStep(index=len(state["trace"]), node="critic", summary="accepted")],
    }

  graph = StateGraph(AgentState)
  graph.add_node("plan", plan_node)
  graph.add_node("write_sql", write_node)
  graph.add_node("critic", retry_node)
  graph.add_edge(START, "plan")
  graph.add_edge("plan", "write_sql")
  graph.add_edge("write_sql", "critic")
  graph.add_edge("critic", END)
  app = graph.compile(checkpointer=InMemorySaver())

  config = {"configurable": {"thread_id": "t1"}}
  final = app.invoke(new_state("How many loans?", "financial", run_id="r1"), config)

  assert [t.node for t in final["trace"]] == ["plan", "write_sql", "critic"]
  assert [t.index for t in final["trace"]] == [0, 1, 2]
  assert len(final["attempts"]) == 1 and final["attempts"][0].ran_clean
  assert final["retries"] == 1 and final["plan"].tables == ["loan"]
  assert app.get_state(config).values["run_id"] == "r1"  # the checkpointer holds the run
  assert len(list(app.get_state_history(config))) >= 4  # one checkpoint per step
