"""Tests for confidence gating and the clarify node (T13.2, T13.3), with fakes."""

import json

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from analyst.agents.clarify import build_clarify_prompt, clean_question, make_clarify_node
from analyst.agents.dry_run import make_dry_run_node
from analyst.agents.execute import make_execute_node
from analyst.agents.gating import Gate, decide, load_threshold, make_gate_node
from analyst.agents.graph import RECURSION_LIMIT, build_graph
from analyst.agents.sql_node import make_sql_node
from analyst.agents.state import Attempt, CriticVerdict, Plan, new_state, summarize_rows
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


def st(outcome="answered", confidence=0.9):
  s = new_state("How many loans?", "shop", run_id="r1")
  s["outcome"], s["confidence"] = outcome, confidence
  return s


def test_a_confident_accepted_answer_is_answered_in_every_mode():
  for mode in ("ask", "abstain", "flag"):
    assert decide(st(confidence=0.8), Gate(0.7, mode))[0] == "answer"
  assert decide(st(confidence=0.7), Gate(0.7, "abstain"))[0] == "answer"  # the threshold itself


def test_below_the_threshold_the_mode_decides():
  assert decide(st(confidence=0.4), Gate(0.7, "ask"))[0] == "ask"
  assert decide(st(confidence=0.4), Gate(0.7, "abstain"))[0] == "abstain"
  action, reason = decide(st(confidence=0.4), Gate(0.7, "flag"))
  assert action == "answer" and "flagged" in reason


def test_a_run_the_critic_never_accepted_is_low_even_with_a_high_number():
  assert decide(st("low_confidence", 0.95), Gate(0.7, "ask"))[0] == "ask"


def test_a_failed_run_counts_as_zero_confidence():
  assert decide(st("failed", None), Gate(0.7, "ask"))[0] == "ask"
  assert decide(st("failed", None), Gate(0.7, "abstain"))[0] == "abstain"


def test_no_confidence_or_an_earlier_decision_is_left_alone():
  assert decide(st("answered", None), Gate(0.7, "ask"))[0] == "answer"  # no critic ran
  assert decide(st("abstained", None), Gate(0.7, "ask"))[0] == "answer"
  assert decide(st("clarify", None), Gate(0.7, "abstain"))[0] == "answer"


def test_a_gate_that_asks_needs_a_clarify_node():
  with pytest.raises(ValueError):
    make_gate_node(Gate(0.7, "ask"))


def test_gate_node_outcomes_and_trace():
  node = make_gate_node(Gate(0.7, "abstain"))
  update = node(st(confidence=0.2))
  assert update["outcome"] == "abstained" and update["trace"][0].data["action"] == "abstain"
  assert node(st(confidence=0.9)).get("outcome") is None  # answered: outcome left as it was

  flagged = make_gate_node(Gate(0.7, "flag"))(st(confidence=0.3))
  assert flagged["outcome"] == "low_confidence"
  assert make_gate_node(Gate(0.7, "flag"))(st(confidence=0.9)).get("outcome") is None


def test_threshold_comes_from_the_config_file(tmp_path):
  assert load_threshold(tmp_path / "missing.json", default=0.66) == 0.66
  path = tmp_path / "t.json"
  path.write_text(json.dumps({"answer_threshold": 0.55}))
  assert load_threshold(path) == 0.55


def test_clean_question_handles_none_and_whitespace():
  assert clean_question("  Which year\n do you mean? ") == "Which year do you mean?"
  assert clean_question("NONE") is None and clean_question(" none. ") is None
  assert clean_question("  ") is None


def test_clarify_prompt_carries_the_sql_the_doubts_and_the_plan():
  s = st("low_confidence", 0.3)
  s["plan"] = Plan(tables=["loan"], approach="Count loans.")
  verdict = CriticVerdict(
    accept=False, source="llm", issues=["ambiguous term"], feedback="Define it.", confidence=0.3
  )
  s["attempts"] = [
    Attempt(
      number=1,
      sql="SELECT COUNT(*) FROM loan;",
      executed=True,
      result=summarize_rows([(1,)], ["c"]),
      verdict=verdict,
    )
  ]
  prefix, tail = build_clarify_prompt(CTX, s)
  assert prefix.startswith("<schema>CREATE TABLE loan")
  assert tail.startswith("<question>How many loans?</question>")
  assert "SELECT COUNT(*) FROM loan;" in tail and "- ambiguous term" in tail
  assert "confidence: 0.3" in tail and "feedback: Define it." in tail
  assert "<plan>Count loans.</plan>" in tail


class FakeClient:
  def __init__(self, *replies):
    self.replies, self.calls = list(replies), []

  def complete(self, system, user, prefix=""):
    self.calls.append({"system": system, "user": user, "prefix": prefix})
    return Completion(self.replies.pop(0), 50, 10, 0.2, "fake", "end_turn", 30, 5)


def test_clarify_node_asks_or_abstains_when_no_question_could_help():
  s = st("low_confidence", 0.2)
  asked = make_clarify_node(
    FakeClient("Which loans do you mean: running or finished?"), lambda d: CTX
  )(s)
  assert asked["outcome"] == "clarify"
  assert asked["clarifying_question"] == "Which loans do you mean: running or finished?"
  assert asked["trace"][0].usage.cache_read_tokens == 30 and asked["trace"][0].data["clarify"]

  none = make_clarify_node(FakeClient("NONE"), lambda d: CTX)(s)
  assert none["outcome"] == "abstained" and "clarifying_question" not in none


# ---- the whole ask-then-answer flow through a graph, with fakes ----


class Writer:
  def __init__(self, *sqls):
    self.sqls, self.users = list(sqls), []

  def complete(self, system, user, prefix=""):
    self.users.append(user)
    return Completion(self.sqls.pop(0), 10, 5, 0.1, "fake")


class Db:
  def __call__(self, sql):
    if sql.startswith("EXPLAIN"):
      return RunResult([("Seq Scan on loan  (cost=0.00..1.00 rows=1 width=4)",)], None, None, 0.0)
    return RunResult([(682,)], None, None, 0.0, ["count"])


def critic_with(confidence, accept=True):
  def critic(state):
    verdict = CriticVerdict(accept=accept, source="llm", confidence=confidence)
    return {"attempts": [state["attempts"][-1].model_copy(update={"verdict": verdict})]}

  return critic


def app_for(writer, critic, gate_mode, clarify=None):
  return build_graph(
    write_sql=make_sql_node(writer, lambda d: CTX),
    dry_run=make_dry_run_node(Db()),
    execute=make_execute_node(Db()),
    critic=critic,
    gate=make_gate_node(Gate(0.7, gate_mode), clarify),
    checkpointer=InMemorySaver(),
  )


def invoke(app, evidence="", run_id="r1"):
  config = {"recursion_limit": RECURSION_LIMIT, "configurable": {"thread_id": run_id}}
  return app.invoke(new_state("How many loans?", "shop", evidence=evidence, run_id=run_id), config)


def test_a_low_confidence_run_ends_asking_then_the_answer_run_uses_the_evidence():
  clarify = make_clarify_node(FakeClient("Do you mean running loans only?"), lambda d: CTX)
  first_writer = Writer("SELECT COUNT(*) FROM loan;")
  first = invoke(app_for(first_writer, critic_with(0.3), "ask", clarify))
  assert first["outcome"] == "clarify"
  assert first["clarifying_question"] == "Do you mean running loans only?"
  assert [t.node for t in first["trace"]][-2:] == ["finish", "finish"]  # finish, then the gate step

  second_writer = Writer("SELECT COUNT(*) FROM loan WHERE status IN ('C', 'D');")
  second = invoke(
    app_for(second_writer, critic_with(0.9), "flag"),
    evidence="running means C or D",
    run_id="r1-r2",
  )
  assert "<evidence>running means C or D</evidence>" in second_writer.users[0]
  assert second["outcome"] == "answered" and second["confidence"] == 0.9


def test_an_abstaining_gate_returns_no_answer_and_a_flagging_gate_keeps_it_marked():
  abstained = invoke(app_for(Writer("SELECT 1;"), critic_with(0.2), "abstain"))
  assert abstained["outcome"] == "abstained"
  flagged = invoke(app_for(Writer("SELECT 1;"), critic_with(0.2), "flag"))
  assert flagged["outcome"] == "low_confidence" and flagged["final_sql"] == "SELECT 1;"


def test_the_trace_file_ends_with_the_gate_decision(tmp_path):
  from analyst.agents.trace import TraceDir, read_trace

  app = build_graph(
    write_sql=make_sql_node(Writer("SELECT 1;"), lambda d: CTX),
    dry_run=make_dry_run_node(Db()),
    execute=make_execute_node(Db()),
    critic=critic_with(0.2),
    gate=make_gate_node(Gate(0.7, "abstain")),
    traces=TraceDir(tmp_path),
  )
  invoke(app, run_id="qx")
  trace = read_trace(tmp_path / "qx.jsonl")
  assert trace["steps"][-1].summary.startswith("abstain: confidence 0.20 is below 0.70")
  assert trace["final"]["outcome"] == "abstained"


def test_flag_ask_keeps_the_answer_flagged_and_adds_a_question():
  def clarify(state):
    return {"outcome": "clarify", "clarifying_question": "Which year?", "trace": []}

  node = make_gate_node(Gate(0.9, "flag_ask"), clarify)
  low = node(st("answered", 0.6))
  assert low["outcome"] == "low_confidence" and low["clarifying_question"] == "Which year?"
  high = node(st("answered", 0.95))
  assert "outcome" not in high and "clarifying_question" not in high
  failed = node(st("failed", None))
  assert "clarifying_question" not in failed
  with pytest.raises(ValueError):
    make_gate_node(Gate(0.9, "flag_ask"))
