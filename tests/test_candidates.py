"""Tests for self-consistency voting (candidates.py) and the vote graph. All fakes, no network."""

import threading
from decimal import Decimal

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from analyst.agents.candidates import Candidate, make_candidates_node, result_key, vote
from analyst.agents.gating import Gate, make_gate_node
from analyst.agents.graph import RECURSION_LIMIT, build_vote_graph
from analyst.agents.state import new_state
from analyst.agents.tools import ToolContext
from analyst.connectors.sql_runner import RunResult
from analyst.llm.client import Completion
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


class FakeWriter:
  """Returns the queued SQL replies in order; safe to call from several threads."""

  def __init__(self, sqls):
    self.sqls = list(sqls)
    self.lock = threading.Lock()
    self.users = []

  def complete(self, system, user, prefix=""):
    with self.lock:
      self.users.append(user)
      return Completion(self.sqls.pop(0), 100, 20, 0.1, "fake", "end_turn", 60, 10)


class Db:
  def __init__(self, results):
    self.results = results  # sql -> rows, or an Exception message string for failures
    self.calls = []

  def __call__(self, sql):
    self.calls.append(sql)
    outcome = self.results.get(sql)
    if isinstance(outcome, str):
      return RunResult(None, outcome, "db_error", 0.01)
    return RunResult(outcome or [], None, None, 0.01, ["c"])


def test_result_key_ignores_order_duplicates_and_float_noise():
  a = [(1, 2.0000001), (3, 4.0)]
  b = [(3, Decimal("4")), (1, 2.0), (1, 2.0)]
  assert result_key(a) == result_key(b)
  assert result_key([(1,)]) != result_key([(2,)])


def test_vote_prefers_biggest_group_then_non_empty_then_fewer_columns():
  c = [
    Candidate(1, "a", rows=[(1,)], columns=["x"]),
    Candidate(2, "b", rows=[(2,)], columns=["x"]),
    Candidate(3, "c", rows=[(2,)], columns=["x"]),
    Candidate(4, "d", rows=None, error="boom"),
  ]
  result = vote(c, 4)
  assert result.winner == 2 and result.share == 0.5 and result.groups[0] == [2, 3]

  empty_vs_one = [Candidate(1, "a", rows=[], columns=["x"]), Candidate(2, "b", rows=[(5,)])]
  assert vote(empty_vs_one, 2).winner == 2  # a non-empty result beats an empty one on a tie

  narrow = [
    Candidate(1, "a", rows=[(1, "id")], columns=["x", "y"]),
    Candidate(2, "b", rows=[(1,)], columns=["x"]),
  ]
  assert vote(narrow, 2).winner == 2  # fewer columns wins a tie

  assert vote([Candidate(1, "a", rows=None, error="e")], 1).winner is None


def test_candidates_node_votes_repairs_and_records_attempts():
  writer = FakeWriter(
    [
      "SELECT 1;",
      "SELECT 1 AS one;",
      "SELECT bad;",
      "SELECT 2;",
      "SELECT 1;",
      "SELECT 1 AS fixed;",  # the repair of candidate 3
    ]
  )
  db = Db(
    {
      "SELECT 1;": [(1,)],
      "SELECT 1 AS one;": [(1,)],
      "SELECT bad;": 'column "bad" does not exist',
      "SELECT 2;": [(2,)],
      "SELECT 1 AS fixed;": [(1,)],
    }
  )
  node = make_candidates_node(writer, lambda _: CTX, db, k=5)
  update = node(new_state("How many?", "shop", run_id="r"))

  attempts = update["attempts"]
  assert len(attempts) == 5
  winner = [a for a in attempts if a.verdict is not None]
  assert len(winner) == 1 and winner[0].number == 1
  assert winner[0].verdict.source == "vote"
  assert winner[0].verdict.confidence == pytest.approx(0.8)  # 4 of 5 return 1 after the repair
  assert any("read the question differently" in i for i in winner[0].verdict.issues)
  assert db.calls.count("SELECT 1;") == 1  # the same SQL text runs once
  assert 'column "bad" does not exist' in writer.users[-1]  # the repair saw the error
  step = update["trace"][0]
  assert step.node == "candidates" and step.usage.input_tokens == 600
  assert step.data["groups"][0] == [1, 2, 3, 5]


def test_unsafe_candidate_is_blocked_without_running():
  writer = FakeWriter(["DROP TABLE loan;", "DELETE FROM loan;"])
  db = Db({})
  node = make_candidates_node(writer, lambda _: CTX, db, k=1)
  update = node(new_state("q", "shop", run_id="r"))
  assert db.calls == []
  assert update["attempts"][0].error_type == "not_select"
  assert update["trace"][0].data["winner"] is None


def test_empty_winner_is_rejected_with_half_confidence():
  writer = FakeWriter(["SELECT 0;", "SELECT 0;"])
  node = make_candidates_node(writer, lambda _: CTX, Db({"SELECT 0;": []}), k=2)
  verdict = node(new_state("q", "shop", run_id="r"))["attempts"][0].verdict
  assert verdict.accept is False and verdict.confidence == pytest.approx(0.5)


def test_vote_graph_answers_or_flags_by_agreement():
  def run(sqls, results, threshold):
    node = make_candidates_node(FakeWriter(sqls), lambda _: CTX, Db(results), k=3)
    app = build_vote_graph(
      candidates=node,
      gate=make_gate_node(Gate(threshold, "flag")),
      checkpointer=InMemorySaver(),
    )
    config = {"recursion_limit": RECURSION_LIMIT, "configurable": {"thread_id": "t"}}
    return app.invoke(new_state("q", "shop", run_id="t"), config)

  agree = run(["SELECT 1;"] * 3, {"SELECT 1;": [(1,)]}, 0.8)
  assert agree["outcome"] == "answered" and agree["confidence"] == 1.0
  assert agree["final_sql"] == "SELECT 1;"

  split = run(
    ["SELECT 1;", "SELECT 2;", "SELECT 3;"], {f"SELECT {i};": [(i,)] for i in (1, 2, 3)}, 0.8
  )
  assert split["outcome"] == "low_confidence"
  assert split["confidence"] == pytest.approx(1 / 3, abs=1e-3)


def test_k_must_be_positive():
  with pytest.raises(ValueError):
    make_candidates_node(FakeWriter([]), lambda _: CTX, Db({}), k=0)


def test_prediction_from_trace_matches_the_live_run(tmp_path):
  from dataclasses import replace

  from analyst.agents.factory import AGENT_CONFIGS, prediction_from_state, prediction_from_trace
  from analyst.agents.trace import TraceDir

  config = replace(AGENT_CONFIGS["agent_v"], k=3)
  node = make_candidates_node(
    FakeWriter(["SELECT 1;"] * 3), lambda _: CTX, Db({"SELECT 1;": [(1,)]}), k=3
  )
  app = build_vote_graph(
    candidates=node,
    gate=make_gate_node(Gate(0.8, "flag")),
    traces=TraceDir(tmp_path),
    checkpointer=InMemorySaver(),
  )
  config_ = {"recursion_limit": RECURSION_LIMIT, "configurable": {"thread_id": "q7"}}
  final = app.invoke(new_state("q", "shop", run_id="q7"), config_)
  live = prediction_from_state(final, "agent_v+sql_writer_v2+cache+k3@0.80")
  rebuilt = prediction_from_trace(tmp_path, "q7", config)
  assert rebuilt == live
  assert prediction_from_trace(tmp_path, "q8", config) is None  # no trace file
  other = replace(config, writer_prompt="sql_writer_v3")
  assert prediction_from_trace(tmp_path, "q7", other) is None  # written by another prompt
