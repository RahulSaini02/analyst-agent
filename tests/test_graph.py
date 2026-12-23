"""Tests for the assembled graph, the trace file and replay (T11.5 to T11.7). All fakes."""

import json

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from analyst.agents.dry_run import make_dry_run_node
from analyst.agents.execute import make_execute_node
from analyst.agents.factory import prediction_from_state, summarize_run
from analyst.agents.graph import RECURSION_LIMIT, build_graph, make_finish_node
from analyst.agents.planner import make_planner_node
from analyst.agents.sql_node import make_sql_node
from analyst.agents.state import Attempt, CriticVerdict, new_state, summarize_rows
from analyst.agents.tools import ToolContext
from analyst.agents.trace import TraceDir, read_trace
from analyst.connectors.sql_runner import RunResult
from analyst.llm.cassette import (
  Cassette,
  RecordingClient,
  RecordingRunner,
  ReplayClient,
  ReplayMismatch,
  ReplayRunner,
)
from analyst.llm.client import Completion, ModelTurn, ToolUse
from analyst.semantic.model import Table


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


class FakeModel:
  """One fake for both the writer (complete) and the planner (converse)."""

  def __init__(self, sqls=(), turns=()):
    self.sqls, self.turns = list(sqls), list(turns)

  def complete(self, system, user, prefix=""):
    return Completion(self.sqls.pop(0), 100, 20, 0.3, "fake", "end_turn", 60, 10)

  def converse(self, system, messages, tools, tool_choice=None):
    return self.turns.pop(0)


def submit_turn(route="answer", tables=("loan",), **extra) -> ModelTurn:
  args = {"route": route, "tables": list(tables), "approach": "Count loans.", **extra}
  use = ToolUse("s1", "submit_plan", args)
  content = [{"type": "tool_use", "id": "s1", "name": "submit_plan", "input": args}]
  return ModelTurn("", [use], content, "tool_use", 200, 40, 0.5, "fake", 120, 20)


class Db:
  """Fake database: EXPLAIN results and query results by the SQL text."""

  def __init__(self, explain_errors=(), query_results=None):
    self.explain_errors = set(explain_errors)
    self.query_results = query_results or {}
    self.statements = []

  def __call__(self, sql):
    self.statements.append(sql)
    if sql.startswith("EXPLAIN"):
      body = sql[len("EXPLAIN ") :]
      if body in self.explain_errors:
        return RunResult(None, '[42703] column "nope" does not exist', "db_error", 0.01)
      return RunResult([("Seq Scan on loan  (cost=0.00..10.00 rows=5 width=8)",)], None, None, 0.01)
    return self.query_results.get(sql) or RunResult([(682,)], None, None, 0.02, ["count"])


def make_app(model, db, planner=True, traces=None, critic=None):
  nodes = {
    "write_sql": make_sql_node(model, lambda d: CTX),
    "dry_run": make_dry_run_node(db),
    "execute": make_execute_node(db),
  }
  if planner:
    nodes["planner"] = make_planner_node(model, lambda d: CTX)
  if critic is not None:
    nodes["critic"] = critic
  return build_graph(traces=traces, checkpointer=InMemorySaver(), **nodes)


def invoke(app, question="How many loans?", run_id="r1"):
  config = {"recursion_limit": RECURSION_LIMIT, "configurable": {"thread_id": run_id}}
  return app.invoke(new_state(question, "shop", run_id=run_id), config)


def test_the_happy_path_runs_every_node_once_and_answers():
  model = FakeModel(["SELECT COUNT(*) FROM loan;"], [submit_turn()])
  final = invoke(make_app(model, Db()))
  assert [t.node for t in final["trace"]] == ["plan", "write_sql", "dry_run", "execute", "finish"]
  assert final["outcome"] == "answered" and final["final_sql"] == "SELECT COUNT(*) FROM loan;"
  assert final["retries"] == 0 and final["attempts"][0].result.row_count == 1
  assert [t.index for t in final["trace"]] == [0, 1, 2, 3, 4]


def test_an_explain_failure_and_a_run_time_failure_both_retry_within_the_same_budget():
  model = FakeModel(
    ["SELECT nope FROM loan;", "SELECT 1/0 FROM loan;", "SELECT COUNT(*) FROM loan;"],
    [submit_turn()],
  )
  db = Db(
    explain_errors={"SELECT nope FROM loan"},
    query_results={
      "SELECT 1/0 FROM loan;": RunResult(None, "[22012] division by zero", "db_error", 0.0)
    },
  )
  final = invoke(make_app(model, db))
  assert [a.number for a in final["attempts"]] == [1, 2, 3] and final["retries"] == 2
  assert final["attempts"][0].dry_run_ok is False
  assert final["attempts"][1].error.startswith("[22012]")
  assert final["outcome"] == "answered" and final["final_sql"] == "SELECT COUNT(*) FROM loan;"


def test_after_three_retries_it_finishes_failed_with_the_last_attempt_and_stops():
  model = FakeModel([f"SELECT bad{i} FROM loan;" for i in range(4)], [submit_turn()])
  db = Db(explain_errors={f"SELECT bad{i} FROM loan" for i in range(4)})
  final = invoke(make_app(model, db))
  assert len(final["attempts"]) == 4 and final["retries"] == 3
  assert final["outcome"] == "failed" and final["final_sql"] == "SELECT bad3 FROM loan;"
  assert model.sqls == []  # all four writes were used, no fifth


def test_a_refusal_skips_the_writer_and_the_database():
  model = FakeModel([], [submit_turn("refuse", (), refusal_reason="Asks to delete rows.")])
  db = Db()
  final = invoke(make_app(model, db), "Delete all loans")
  assert [t.node for t in final["trace"]] == ["plan", "finish"]
  assert final["outcome"] == "abstained" and final["final_sql"] is None and db.statements == []


def test_without_a_planner_the_graph_starts_at_the_writer():
  final = invoke(make_app(FakeModel(["SELECT 1;"]), Db(), planner=False))
  assert [t.node for t in final["trace"]][:2] == ["write_sql", "dry_run"]


def test_a_rejecting_critic_retries_and_an_accepting_one_finishes():
  calls = []

  def critic(state):
    calls.append(len(state["attempts"]))
    ok = len(state["attempts"]) >= 2
    verdict = CriticVerdict(
      accept=ok, source="rules", feedback="" if ok else "try again", confidence=0.9 if ok else 0.2
    )
    return {"attempts": [state["attempts"][-1].model_copy(update={"verdict": verdict})]}

  model = FakeModel(["SELECT 1;", "SELECT 2;"], [submit_turn()])
  final = invoke(make_app(model, Db(), critic=critic))
  assert calls == [1, 2] and final["outcome"] == "answered" and final["confidence"] == 0.9
  assert final["final_sql"] == "SELECT 2;"


def test_a_critic_that_never_accepts_ends_low_confidence_with_the_best_attempt():
  def critic(state):
    verdict = CriticVerdict(accept=False, source="llm", feedback="still wrong", confidence=0.1)
    return {"attempts": [state["attempts"][-1].model_copy(update={"verdict": verdict})]}

  model = FakeModel([f"SELECT {i};" for i in range(4)], [submit_turn()])
  final = invoke(make_app(model, Db(), critic=critic))
  assert len(final["attempts"]) == 4 and final["outcome"] == "low_confidence"
  assert final["final_sql"] == "SELECT 3;"  # the latest clean attempt


def test_finish_labels_for_each_kind_of_ending():
  finish = make_finish_node()

  def label(state):
    update = finish(state)
    return update.get("outcome"), update.get("final_sql"), update["trace"][0].node

  ran = Attempt(number=1, sql="S", executed=True, result=summarize_rows([(1,)], ["a"]))
  assert label({"attempts": []}) == ("failed", None, "finish")
  broke = Attempt(number=1, sql="S", executed=True, error="e")
  assert label({"attempts": [broke]}) == ("failed", "S", "finish")
  assert label({"attempts": [ran]}) == ("answered", "S", "finish")
  rejected = ran.model_copy(update={"verdict": CriticVerdict(accept=False, source="llm")})
  assert label({"attempts": [rejected]}) == ("low_confidence", "S", "finish")
  kept = finish({"outcome": "abstained", "attempts": []})
  assert "outcome" not in kept and kept["trace"][0].summary == "abstained"


def test_the_trace_file_has_a_header_every_step_and_a_final_line(tmp_path):
  model = FakeModel(["SELECT COUNT(*) FROM loan;"], [submit_turn()])
  invoke(make_app(model, Db(), traces=TraceDir(tmp_path)), run_id="q7")
  lines = [json.loads(line) for line in (tmp_path / "q7.jsonl").read_text().splitlines()]
  assert [line["type"] for line in lines] == [
    "run",
    "step",
    "step",
    "step",
    "step",
    "step",
    "final",
  ]
  assert lines[0]["question"] == "How many loans?" and lines[0]["db_id"] == "shop"
  assert [line["node"] for line in lines[1:-1]] == [
    "plan",
    "write_sql",
    "dry_run",
    "execute",
    "finish",
  ]
  assert lines[-1]["outcome"] == "answered" and lines[-1]["attempts"][0]["rows"] == 1

  trace = read_trace(tmp_path / "q7.jsonl")
  assert [s.node for s in trace["steps"]] == ["plan", "write_sql", "dry_run", "execute", "finish"]
  assert trace["final"]["final_sql"] == "SELECT COUNT(*) FROM loan;"


def test_a_crash_still_leaves_the_steps_that_finished(tmp_path):
  def boom(state):
    raise RuntimeError("db down")

  nodes = {
    "write_sql": make_sql_node(FakeModel(["SELECT 1;"]), lambda d: CTX),
    "dry_run": make_dry_run_node(Db()),
    "execute": boom,
  }
  app = build_graph(traces=TraceDir(tmp_path), **nodes)
  with pytest.raises(RuntimeError):
    app.invoke(new_state("q", "shop", run_id="q1"), {"recursion_limit": RECURSION_LIMIT})
  assert [s.node for s in read_trace(tmp_path / "q1.jsonl")["steps"]] == ["write_sql", "dry_run"]


def test_a_run_replays_exactly_from_its_recording(tmp_path):
  cassette = Cassette(tmp_path / "q1.cassette.jsonl")
  model = RecordingClient(
    FakeModel(["SELECT nope FROM loan;", "SELECT COUNT(*) FROM loan;"], [submit_turn()]), cassette
  )
  db = RecordingRunner(Db(explain_errors={"SELECT nope FROM loan"}), cassette)
  first = invoke(make_app(model, db), run_id="q1")

  replay_model = ReplayClient(cassette)
  replay_db = ReplayRunner(cassette)
  # the recording holds model and database calls in one ordered list, so replay reads it twice
  replay_model.queue = [e for e in replay_model.queue if e["kind"] != "sql"]
  replay_db.queue = [e for e in replay_db.queue if e["kind"] == "sql"]
  second = invoke(make_app(replay_model, replay_db), run_id="q1")

  assert [t.summary for t in second["trace"]] == [t.summary for t in first["trace"]]
  assert [a.sql for a in second["attempts"]] == [a.sql for a in first["attempts"]]
  assert second["final_sql"] == first["final_sql"] and second["outcome"] == first["outcome"]
  assert [t.usage for t in second["trace"]] == [t.usage for t in first["trace"]]


def test_replay_refuses_a_request_that_differs_from_the_recording(tmp_path):
  cassette = Cassette(tmp_path / "c.jsonl")
  RecordingClient(FakeModel(["SELECT 1;"]), cassette).complete("sys", "user", prefix="p")
  with pytest.raises(ReplayMismatch):
    ReplayClient(cassette).complete("sys", "a different user message", prefix="p")
  with pytest.raises(ReplayMismatch):
    ReplayClient(Cassette(tmp_path / "empty.jsonl")).complete("sys", "user")


def test_prediction_from_state_sums_tokens_and_carries_the_outcome():
  model = FakeModel(["SELECT COUNT(*) FROM loan;"], [submit_turn()])
  final = invoke(make_app(model, Db()))
  total = summarize_run(final)
  assert (total["input"], total["output"]) == (300, 60)  # planner 200/40 plus writer 100/20
  assert (total["read"], total["write"]) == (180, 30)
  prediction = prediction_from_state(final, "agent_t11+cache")
  assert prediction.sql == "SELECT COUNT(*) FROM loan;" and prediction.outcome == "answered"
  assert prediction.prompt_version == "agent_t11+cache" and prediction.retries == 0
  assert prediction.model == "fake" and prediction.model_latency_s == pytest.approx(0.8)
