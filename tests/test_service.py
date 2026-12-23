"""Tests for the analyst service, the usage log and prices. Fake model and database throughout."""

import threading

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from analyst.agents.candidates import make_candidates_node
from analyst.agents.factory import AgentApps, AgentConfig
from analyst.agents.gating import Gate, make_gate_node
from analyst.agents.graph import build_vote_graph
from analyst.agents.narrator import make_narrator
from analyst.agents.state import Usage
from analyst.agents.tools import ToolContext
from analyst.connectors.sql_runner import RunResult
from analyst.llm.client import Completion
from analyst.memory.store import ClarificationStore
from analyst.observability.pricing import cost_usd, price_for
from analyst.observability.usage import QueryLog, UsageStore
from analyst.semantic.model import Table
from analyst.service.analyst import AnalystService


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


class Writer:
  """Answers SQL by what the prompt holds: with a clarification it agrees, without it splits."""

  def __init__(self):
    self.lock = threading.Lock()
    self.n = 0

  def complete(self, system, user, prefix=""):
    with self.lock:
      self.n += 1
      n = self.n
    if "<evidence>" in user or "agree" in user:
      sql = "SELECT 3;"
    else:
      sql = ["SELECT 1;", "SELECT 2;", "SELECT 3;"][n % 3]
    return Completion(sql, 1000, 50, 0.1, "claude-sonnet-5-5", "end_turn", 800, 0)


class Clarifier:
  def complete(self, system, user, prefix=""):
    return Completion("Do you mean active loans only?", 500, 20, 0.1, "claude-sonnet-5-5")


class Narrator:
  def complete(self, system, user, prefix=""):
    return Completion("There are 3 loans.", 300, 20, 0.1, "claude-haiku-5-5")


def db(sql):
  if sql.startswith("SELECT "):
    value = int(sql.split()[1].rstrip(";"))
    return RunResult([(value,)], None, None, 0.01, ["n"])
  return RunResult(None, "bad", "db_error", 0.01)


def make_service(tmp_path, mode="ask"):
  """mode "ask": the blocking question (agent_f); "flag_ask": a flagged answer plus an optional
  question (agent_vu, the deployed agent)."""
  from analyst.agents.clarify import make_clarify_node

  node = make_candidates_node(Writer(), lambda _: CTX, db, k=3)
  clarify = make_clarify_node(Clarifier(), lambda _: CTX)
  first = build_vote_graph(
    candidates=node,
    gate=make_gate_node(Gate(0.8, mode), clarify),
    checkpointer=InMemorySaver(),
  )
  flag = build_vote_graph(
    candidates=node, gate=make_gate_node(Gate(0.8, "flag")), checkpointer=InMemorySaver()
  )
  name = "agent_f" if mode == "ask" else "agent_vu"
  apps = AgentApps(
    AgentConfig(name, use_planner=False, k=3, ask=mode == "ask", gate_mode=mode),
    first,
    flag,
    {"shop": CTX},
    db,
    f"{name}+test",
    0.8,
    None,
    lambda effort: None,
  )
  store = UsageStore(tmp_path / "usage.sqlite")
  memory = ClarificationStore(tmp_path / "clar.jsonl")
  return AnalystService(apps, make_narrator(Narrator()), store, memory, model="claude-sonnet-5-5")


def test_prices_and_cost():
  assert price_for("claude-sonnet-5-5-20261001").input_per_m == 2.0
  assert price_for("unknown-model") is None
  assert cost_usd("unknown-model", 10, 10) is None
  # 1M uncached input + 1M output on Haiku 5.5 = 0.10 + 0.50
  assert cost_usd("claude-haiku-5-5", 1_000_000, 1_000_000) == pytest.approx(0.60)
  # cache reads are a part of input_tokens and are priced on their own
  assert cost_usd("claude-sonnet-5-5", 1_000_000, 0, cache_read_tokens=1_000_000) == pytest.approx(
    0.10
  )


def test_unsure_question_asks_then_answers_after_clarification(tmp_path):
  svc = make_service(tmp_path)
  first = svc.ask("shop", "How many loans?", session_id="s1")
  assert first.status == "clarify"
  assert first.clarifying_question == "Do you mean active loans only?"
  assert first.agreement == pytest.approx(1 / 3, abs=1e-3)

  second = svc.clarify(first.query_id, "Yes, active only")
  assert second.status == "answered" and second.parent_id == first.query_id
  assert second.rows == [[3]] and second.columns == ["n"] and second.row_count == 1
  assert second.text == "There are 3 loans."
  assert second.cost_usd is not None and second.cost_usd > 0

  logged = svc.store.get(second.query_id)
  assert logged["parent_id"] == first.query_id and logged["clarification"] == "Yes, active only"
  assert svc.store.get(first.query_id)["status"] == "clarify"
  assert svc.store.clarification_outcomes() == {"asked": 1, "answered_by_user": 1, "answered": 1}

  # The answer was saved: a close question uses it as evidence and is not asked again.
  third = svc.ask("shop", "How many loans are there?", session_id="s1")
  assert third.status == "answered"
  assert third.used_clarifications[0]["answer"] == "Yes, active only"


def test_answer_anyway_returns_the_best_attempt_flagged(tmp_path):
  svc = make_service(tmp_path)
  first = svc.ask("shop", "How many loans?")
  skipped = svc.answer_anyway(first.query_id)
  assert skipped.status == "low_confidence" and skipped.flagged
  assert skipped.sql and skipped.rows
  with pytest.raises(KeyError):
    svc.answer_anyway(first.query_id)  # a pending question is used once


def test_feedback_unknown_db_and_empty_question(tmp_path):
  svc = make_service(tmp_path)
  with pytest.raises(KeyError):
    svc.ask("nope", "q")
  with pytest.raises(ValueError):
    svc.ask("shop", "   ")
  answer = svc.ask("shop", "agree: how many loans?")
  assert answer.status == "answered"
  assert svc.feedback(answer.query_id, 1, "right")
  assert svc.store.get(answer.query_id)["feedback"] == 1
  assert not svc.feedback("missing", -1)
  assert svc.databases()[0]["db_id"] == "shop"
  assert svc.settings()["candidates"] == 3


def test_agent_crash_is_logged_as_error(tmp_path):
  svc = make_service(tmp_path)

  class Broken:
    def invoke(self, state, config):
      raise RuntimeError("model unavailable")

  svc.apps.app = Broken()
  answer = svc.ask("shop", "How many loans?")
  assert answer.status == "error"
  assert svc.store.get(answer.query_id)["error"] == "model unavailable"


def test_usage_store_stats_daily_and_filters(tmp_path):
  store = UsageStore(tmp_path / "u.sqlite")
  store.record(QueryLog("shop", "q1", "answered", cost_usd=0.02, latency_s=2.0, session_id="a"))
  store.record(QueryLog("shop", "q2", "low_confidence", cost_usd=0.03, latency_s=4.0))
  store.record(QueryLog("bank", "q3", "clarify", cost_usd=0.01, latency_s=1.0))
  first = store.recent(10)[0]
  store.set_feedback(first["id"], -1, "wrong year")
  s = store.stats()
  assert s["runs"] == 3 and s["questions"] == 3 and s["answered"] == 1 and s["clarify"] == 1
  assert s["cost_usd"] == pytest.approx(0.06) and s["thumbs_down"] == 1
  assert s["median_latency_s"] == 2.0 and s["helpful_rate"] == 0.0
  assert {r["db_id"] for r in store.by_database()} == {"shop", "bank"}
  assert sum(r["runs"] for r in store.daily(7)) == 3
  assert len(store.recent(10, db_id="shop")) == 2
  assert len(store.recent(10, status="clarify")) == 1
  with pytest.raises(ValueError):
    store.record(QueryLog("shop", "q", "weird"))
  with pytest.raises(ValueError):
    store.set_feedback(first["id"], 5)


def test_usage_rows_sum_tokens_from_usage_records(tmp_path):
  svc = make_service(tmp_path)
  answer = svc.ask("shop", "agree: how many loans?")
  row = svc.store.get(answer.query_id)
  assert row["input_tokens"] == 3 * 1000 + 300  # three candidates and the narrator
  assert row["candidates"] == 3 and row["agreement"] == 1.0
  assert isinstance(Usage().input_tokens, int)


def test_narrator_outage_falls_back_to_the_template(tmp_path):
  svc = make_service(tmp_path)

  def broken(*args, **kwargs):
    raise RuntimeError("narrator down")

  svc.narrate = broken
  answer = svc.ask("shop", "agree: how many loans?")
  assert answer.status == "answered" and answer.text == "The answer is 3."
  assert answer.narrator_fallback is True


def test_flag_ask_returns_flagged_answer_with_an_optional_question(tmp_path):
  svc = make_service(tmp_path, mode="flag_ask")
  first = svc.ask("shop", "How many loans?")
  assert first.status == "low_confidence" and first.flagged
  assert first.rows and first.clarifying_question == "Do you mean active loans only?"
  refined = svc.clarify(first.query_id, "active only")
  assert refined.status == "answered" and refined.parent_id == first.query_id
  assert refined.clarifying_question is None
