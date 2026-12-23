"""Tests for the agent predictor factory (T11.7, T13.4): the ask-then-answer flow end to end."""

import json
from types import SimpleNamespace

import pytest

from analyst.agents import factory
from analyst.agents.factory import AGENT_CONFIGS, AgentConfig, build_agent_predictor
from analyst.agents.tools import ToolContext
from analyst.connectors.sql_runner import RunResult
from analyst.llm.client import Completion
from analyst.semantic.model import Table


def make_ctx() -> ToolContext:
  table = Table.model_validate(
    {
      "database": "shop",
      "table": "loan",
      "description": "Loans.",
      "confidence": "high",
      "source": "human_approved",
      "columns": {"id": {"description": "Key.", "confidence": "high", "source": "human_approved"}},
    }
  )
  return ToolContext("shop", {"loan": table}, {"loan": "CREATE TABLE loan (\n  id bigint\n);"}, {})


class Script:
  """One fake model for every role: replies come back in the order the calls are made."""

  def __init__(self, *replies):
    self.replies, self.users = list(replies), []

  def complete(self, system, user, prefix=""):
    self.users.append(user)
    return Completion(self.replies.pop(0), 100, 10, 0.1, "fake", "end_turn", 60, 5)


def db(sql):
  if sql.startswith("EXPLAIN"):
    return RunResult([("Seq Scan on loan  (cost=0.00..1.00 rows=1 width=4)",)], None, None, 0.0)
  return RunResult([(682,)], None, None, 0.0, ["count"])


def critic(accept=True, confidence=0.9):
  return json.dumps({"accept": accept, "confidence": confidence, "issues": [], "feedback": ""})


@pytest.fixture(autouse=True)
def no_database(monkeypatch):
  monkeypatch.setattr(factory, "connect_readonly", lambda: SimpleNamespace(close=lambda: None))
  monkeypatch.setattr(ToolContext, "load", classmethod(lambda cls, db_id, conn: make_ctx()))


QUESTION = SimpleNamespace(
  question_id=7, db_id="shop", question="How many loans?", evidence="loans means rows in loan"
)


def predictor(config, script, tmp_path):
  return build_agent_predictor(
    config,
    model="fake",
    db_ids=["shop"],
    trace_dir=tmp_path,
    client_factory=lambda effort: script,
    runner=db,
  )


def test_the_registered_conditions_are_what_the_report_expects():
  assert set(AGENT_CONFIGS) >= {"agent_t11", "agent_noplan", "agent_d", "agent_e"}
  assert AGENT_CONFIGS["agent_d"].critic and not AGENT_CONFIGS["agent_d"].ask
  assert AGENT_CONFIGS["agent_e"].critic and AGENT_CONFIGS["agent_e"].ask
  assert not AGENT_CONFIGS["agent_noplan"].use_planner
  assert AGENT_CONFIGS["agent_t11"].keep_approach and not AGENT_CONFIGS["agent_d"].keep_approach


def test_d_without_a_planner_answers_in_one_pass(tmp_path):
  script = Script("SELECT COUNT(*) FROM loan;", critic(True, 0.9))
  config = AgentConfig("t", use_planner=False, critic=True)
  prediction = predictor(config, script, tmp_path)(QUESTION)
  assert prediction.sql == "SELECT COUNT(*) FROM loan;" and prediction.outcome == "answered"
  assert prediction.confidence == 0.9 and not prediction.clarified
  assert prediction.input_tokens == 200 and prediction.cache_read_tokens == 120  # writer + critic
  assert "<evidence>" not in script.users[0]  # a plain run does not see the hint


def test_a_confident_e_run_never_asks(tmp_path):
  script = Script("SELECT COUNT(*) FROM loan;", critic(True, 0.95))
  config = AgentConfig("t", use_planner=False, critic=True, ask=True, threshold=0.7)
  prediction = predictor(config, script, tmp_path)(QUESTION)
  assert prediction.outcome == "answered" and not prediction.clarified
  assert script.replies == []  # no clarify call was made


def test_a_doubtful_e_run_asks_and_the_second_run_gets_the_hint_and_pays_for_both(tmp_path):
  script = Script(
    "SELECT COUNT(*) FROM loan;",  # run 1 writer
    critic(True, 0.3),  # run 1 critic: not confident
    "Which loans count?",  # clarify
    "SELECT COUNT(*) FROM loan WHERE id > 0;",  # run 2 writer
    critic(True, 0.9),  # run 2 critic
  )
  config = AgentConfig("t", use_planner=False, critic=True, ask=True, threshold=0.7)
  prediction = predictor(config, script, tmp_path)(QUESTION)

  assert prediction.clarified and prediction.outcome == "answered"
  assert prediction.sql == "SELECT COUNT(*) FROM loan WHERE id > 0;"
  assert "<evidence>loans means rows in loan</evidence>" in script.users[3]
  assert "<evidence>" not in script.users[0]
  assert prediction.input_tokens == 500  # all five model calls are counted
  assert "@0.70" in prediction.prompt_version
  assert (tmp_path / "q7.jsonl").exists() and (tmp_path / "q7-r2.jsonl").exists()


def test_when_no_question_could_help_the_run_abstains_and_returns_no_sql(tmp_path):
  script = Script("SELECT COUNT(*) FROM loan;", critic(True, 0.2), "NONE")
  config = AgentConfig("t", use_planner=False, critic=True, ask=True, threshold=0.7)
  prediction = predictor(config, script, tmp_path)(QUESTION)
  assert prediction.outcome == "abstained" and prediction.sql == "" and not prediction.clarified


def test_use_evidence_gives_the_hint_to_a_plain_run(tmp_path):
  script = Script("SELECT 1;")
  config = AgentConfig("t", use_planner=False, use_evidence=True)
  predictor(config, script, tmp_path)(QUESTION)
  assert "<evidence>loans means rows in loan</evidence>" in script.users[0]
