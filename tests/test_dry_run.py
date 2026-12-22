"""Tests for the EXPLAIN dry-run node (T11.4). A fake SQL runner: no database."""

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from analyst.agents.dry_run import make_dry_run_node, route_after_dry_run
from analyst.agents.sql_node import make_sql_node
from analyst.agents.state import AgentState, Attempt, new_state
from analyst.agents.tools import ToolContext
from analyst.connectors.sql_runner import RunResult
from analyst.llm.client import Completion
from analyst.semantic.model import Table


class FakeRunner:
  """Answers EXPLAIN calls from a script and records every statement it was given."""

  def __init__(self, *results: RunResult):
    self.results = list(results)
    self.statements: list[str] = []

  def __call__(self, sql: str) -> RunResult:
    self.statements.append(sql)
    return self.results.pop(0)


def plan_ok(cost="15.82", rows="682") -> RunResult:
  line = f"Seq Scan on loan  (cost=0.00..{cost} rows={rows} width=8)"
  return RunResult([(line,)], None, None, 0.01)


def plan_error(message='column "nope" does not exist') -> RunResult:
  return RunResult(None, f"[42703] {message}", "db_error", 0.01)


def state_with(sql: str, **over):
  s = new_state("How many loans?", "shop", run_id="r1")
  s["attempts"] = [Attempt(number=1, sql=sql)]
  s["retries"] = 0
  s.update(over)
  return s


def test_a_valid_query_is_planned_with_plain_explain_and_records_cost_and_rows():
  runner = FakeRunner(plan_ok())
  update = make_dry_run_node(runner)(state_with("SELECT COUNT(*) FROM loan;"))

  assert runner.statements == ["EXPLAIN SELECT COUNT(*) FROM loan"]  # never EXPLAIN ANALYZE
  attempt = update["attempts"][0]
  assert (attempt.number, attempt.dry_run_ok, attempt.dry_run_error) == (1, True, None)
  assert (attempt.estimated_cost, attempt.estimated_rows) == (15.82, 682)
  assert not attempt.executed  # nothing was run
  step = update["trace"][0]
  assert (step.index, step.node) == (0, "dry_run")
  assert step.data == {"attempt": 1, "ok": True, "kind": "ok", "cost": 15.82, "rows": 682}
  assert "ok (cost 16, about 682 rows)" in step.summary


def test_a_database_error_is_kept_as_feedback_for_the_writer():
  runner = FakeRunner(plan_error())
  update = make_dry_run_node(runner)(state_with("SELECT nope FROM loan"))
  attempt = update["attempts"][0]
  assert attempt.dry_run_ok is False and 'column "nope" does not exist' in attempt.dry_run_error
  assert update["trace"][0].data["kind"] == "explain_error"
  assert update["trace"][0].error == attempt.dry_run_error


def test_the_guard_runs_first_so_a_write_never_reaches_the_database():
  runner = FakeRunner()  # any call would pop from an empty list and fail the test
  update = make_dry_run_node(runner)(state_with("DELETE FROM loan"))
  assert runner.statements == []
  attempt = update["attempts"][0]
  assert attempt.dry_run_ok is False and "not DELETE" in attempt.dry_run_error
  assert update["trace"][0].data["kind"] == "not_select"


@pytest.mark.parametrize("sql", ["", "SELECT 1; SELECT 2", "EXPLAIN ANALYZE SELECT 1"])
def test_empty_multi_statement_and_explain_input_are_refused_without_a_call(sql):
  runner = FakeRunner()
  update = make_dry_run_node(runner)(state_with(sql))
  assert runner.statements == [] and update["attempts"][0].dry_run_ok is False


def test_long_database_errors_are_cut():
  update = make_dry_run_node(FakeRunner(plan_error("x" * 5000)))(state_with("SELECT 1"))
  assert len(update["attempts"][0].dry_run_error) == 600


def test_a_missing_error_text_still_gives_feedback():
  runner = FakeRunner(RunResult(None, None, "db_error", 0.0))
  assert make_dry_run_node(runner)(state_with("SELECT 1"))["attempts"][0].dry_run_error == (
    "EXPLAIN failed"
  )


def test_an_unreadable_plan_is_still_ok_with_no_numbers():
  runner = FakeRunner(RunResult([("Result",)], None, None, 0.0))
  attempt = make_dry_run_node(runner)(state_with("SELECT 1"))["attempts"][0]
  assert attempt.dry_run_ok is True and attempt.estimated_cost is None


def test_the_cost_ceiling_rejects_expensive_plans_only_when_set():
  expensive = plan_ok(cost="9000000.00", rows="1000000")
  off = make_dry_run_node(FakeRunner(expensive))(state_with("SELECT 1"))
  assert off["attempts"][0].dry_run_ok is True

  on = make_dry_run_node(FakeRunner(plan_ok(cost="9000000.00")), max_cost=1_000_000)(
    state_with("SELECT 1")
  )
  attempt = on["attempts"][0]
  assert attempt.dry_run_ok is False and "above the limit" in attempt.dry_run_error
  assert on["trace"][0].data["kind"] == "too_expensive"
  cheap = make_dry_run_node(FakeRunner(plan_ok(cost="10.0")), max_cost=1_000_000)(
    state_with("SELECT 1")
  )
  assert cheap["attempts"][0].dry_run_ok is True


def test_trace_index_follows_earlier_steps():
  s = state_with("SELECT 1")
  s["trace"] = [object(), object(), object()]
  assert make_dry_run_node(FakeRunner(plan_ok()))(s)["trace"][0].index == 3


def test_routing_after_the_dry_run():
  good = Attempt(number=1, sql="x", dry_run_ok=True)
  bad = Attempt(number=1, sql="x", dry_run_ok=False, dry_run_error="e")
  assert route_after_dry_run(state_with("x", attempts=[good])) == "execute"
  assert route_after_dry_run(state_with("x", attempts=[bad], retries=0)) == "write_sql"
  assert route_after_dry_run(state_with("x", attempts=[bad], retries=2)) == "write_sql"
  assert route_after_dry_run(state_with("x", attempts=[bad], retries=3)) == "finish"


# ---- the retry loop through a real LangGraph graph, with fake model and fake database ----


def make_table() -> Table:
  return Table.model_validate(
    {
      "database": "shop",
      "table": "loan",
      "description": "Loans.",
      "confidence": "high",
      "source": "human_approved",
      "columns": {"id": {"description": "Key.", "confidence": "high", "source": "human_approved"}},
    }
  )


CTX = ToolContext(
  "shop", {"loan": make_table()}, {"loan": "CREATE TABLE loan (\n  id bigint\n);"}, {}
)


class ScriptedWriter:
  def __init__(self, *sqls: str):
    self.sqls = list(sqls)
    self.users: list[str] = []

  def complete(self, system, user, prefix=""):
    self.users.append(user)
    return Completion(self.sqls.pop(0), 10, 5, 0.1, "fake")


def build_graph(writer, runner):
  graph = StateGraph(AgentState)
  graph.add_node("write_sql", make_sql_node(writer, lambda db: CTX))
  graph.add_node("dry_run", make_dry_run_node(runner))
  graph.add_node("execute", lambda s: {})  # stands in for T11.5
  graph.add_node("finish", lambda s: {"outcome": "failed"})
  graph.add_edge(START, "write_sql")
  graph.add_edge("write_sql", "dry_run")
  graph.add_conditional_edges("dry_run", route_after_dry_run)
  graph.add_edge("execute", END)
  graph.add_edge("finish", END)
  return graph.compile(checkpointer=InMemorySaver())


def run_graph(writer, runner):
  config = {"configurable": {"thread_id": "t"}}
  return build_graph(writer, runner).invoke(new_state("How many loans?", "shop"), config)


def test_a_failed_explain_sends_the_run_back_to_the_writer_with_the_error():
  writer = ScriptedWriter("SELECT nope FROM loan;", "SELECT COUNT(*) FROM loan;")
  runner = FakeRunner(plan_error(), plan_ok())
  final = run_graph(writer, runner)

  assert [a.dry_run_ok for a in final["attempts"]] == [False, True]
  assert [t.node for t in final["trace"]] == ["write_sql", "dry_run", "write_sql", "dry_run"]
  assert final["retries"] == 1
  assert 'column "nope" does not exist' in writer.users[1]  # the writer saw the database error
  assert "SELECT nope FROM loan;" in writer.users[1]
  assert "<previous_attempts>" not in writer.users[0]


def test_after_three_retries_the_run_ends_instead_of_looping():
  writer = ScriptedWriter(*[f"SELECT bad{i} FROM loan;" for i in range(4)])
  runner = FakeRunner(*[plan_error() for _ in range(4)])
  final = run_graph(writer, runner)

  assert len(final["attempts"]) == 4 and final["retries"] == 3  # the first try plus 3 retries
  assert final["outcome"] == "failed"
  assert runner.results == [] and writer.sqls == []  # every scripted step was used, no more


def test_a_write_attempt_is_refused_and_retried_without_touching_the_database():
  writer = ScriptedWriter("DELETE FROM loan;", "SELECT COUNT(*) FROM loan;")
  runner = FakeRunner(plan_ok())  # only the second attempt may reach the database
  final = run_graph(writer, runner)
  assert runner.statements == ["EXPLAIN SELECT COUNT(*) FROM loan"]
  assert "not DELETE" in final["attempts"][0].dry_run_error
  assert final["attempts"][1].dry_run_ok is True
