"""Tests for the critic node (T12.3, T12.4). A fake model: no network."""

import json

from langgraph.checkpoint.memory import InMemorySaver

from analyst.agents.critic import (
  build_critic_prompt,
  describe_result,
  make_critic_node,
  parse_verdict,
)
from analyst.agents.dry_run import make_dry_run_node
from analyst.agents.execute import make_execute_node
from analyst.agents.graph import RECURSION_LIMIT, build_graph
from analyst.agents.sql_node import make_sql_node
from analyst.agents.state import Attempt, Plan, new_state, summarize_rows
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


class FakeClient:
  def __init__(self, *replies):
    self.replies, self.calls = list(replies), []

  def complete(self, system, user, prefix=""):
    self.calls.append({"system": system, "user": user, "prefix": prefix})
    return Completion(self.replies.pop(0), 400, 60, 0.9, "fake", "end_turn", 300, 20)


def executed(sql="SELECT COUNT(*) FROM loan;", rows=None, columns=("count",)):
  rows = [(682,)] if rows is None else rows
  return Attempt(
    number=1, sql=sql, dry_run_ok=True, executed=True, result=summarize_rows(rows, list(columns))
  )


def state_with(attempt):
  s = new_state("How many loans?", "shop", run_id="r1")
  s["plan"] = Plan(tables=["loan"], approach="Count the loans.")
  s["attempts"] = [attempt]
  return s


def reply(accept=True, confidence=0.9, issues=(), feedback=""):
  return json.dumps(
    {"accept": accept, "confidence": confidence, "issues": list(issues), "feedback": feedback}
  )


def test_parse_verdict_reads_a_clean_reply_and_clamps_confidence():
  verdict, error = parse_verdict(reply(True, 1.7))
  assert error is None and verdict.accept and verdict.confidence == 1.0
  verdict, _ = parse_verdict(reply(False, -2, ["wrong table"], "Use order."))
  assert not verdict.accept and verdict.confidence == 0.0
  assert verdict.issues == ["wrong table"] and verdict.feedback == "Use order."


def test_parse_verdict_finds_json_inside_extra_text_and_fills_missing_feedback():
  text = "Here is my review:\n```json\n" + reply(False, 0.2, ["no filter on year"]) + "\n```"
  verdict, error = parse_verdict(text)
  assert error is None and verdict.feedback == "no filter on year"
  verdict, _ = parse_verdict('{"accept": false}')
  assert verdict.feedback == "The reviewer rejected this result." and verdict.confidence is None
  accepted, _ = parse_verdict('{"accept": true, "feedback": "ignored"}')
  assert accepted.feedback == ""


def test_parse_verdict_rejects_garbage_with_a_reason():
  for text in ["", "no json here", "{broken", '{"accept": "yes"}', "[1, 2]"]:
    verdict, error = parse_verdict(text)
    assert verdict is None and error


def test_the_prompt_has_the_cached_prefix_then_question_plan_sql_result_and_warnings():
  attempt = executed(rows=[(i,) for i in range(25)])
  prefix, tail = build_critic_prompt(CTX, state_with(attempt), attempt, [])
  assert prefix.startswith("<schema>CREATE TABLE loan") and "<semantic_layer>TABLE loan:" in prefix
  assert tail.startswith("<question>How many loans?</question>")
  assert (
    "<plan>Count the loans.</plan>" in tail and "<sql>\nSELECT COUNT(*) FROM loan;\n</sql>" in tail
  )
  assert "row_count: 25" in tail and "... (15 more rows)" in tail
  assert "<evidence>" not in tail and "<automatic_checks>" not in tail
  assert describe_result(Attempt(number=1, sql="x")) == "No result."


def test_evidence_and_warnings_appear_when_present():
  attempt = executed()
  s = state_with(attempt)
  s["evidence"] = "big means over 100"
  from analyst.agents.checks import Issue

  _, tail = build_critic_prompt(CTX, s, attempt, [Issue("w", "warn", "Check the join.")])
  assert "<evidence>big means over 100</evidence>" in tail
  assert "<automatic_checks>\n- Check the join.\n</automatic_checks>" in tail


def test_a_hard_rule_rejects_without_calling_the_model():
  client = FakeClient()
  node = make_critic_node(client, lambda db: CTX)
  update = node(state_with(executed(rows=[], columns=("count",))))
  verdict = update["attempts"][0].verdict
  assert client.calls == []  # no model call
  assert not verdict.accept and verdict.source == "rules" and verdict.confidence == 0.0
  assert verdict.issues == ["empty_result"] and "no rows" in verdict.feedback
  step = update["trace"][0]
  assert step.usage is None and step.data["source"] == "rules" and step.node == "critic"


def test_the_llm_verdict_is_saved_on_the_attempt_with_usage_and_warnings_in_the_trace():
  client = FakeClient(reply(True, 0.85))
  update = make_critic_node(client, lambda db: CTX)(
    state_with(executed("SELECT COUNT(*) FROM a JOIN b ON a.id = b.id"))
  )
  verdict = update["attempts"][0].verdict
  assert verdict.accept and verdict.source == "llm" and verdict.confidence == 0.85
  step = update["trace"][0]
  assert step.usage.input_tokens == 400 and step.usage.cache_read_tokens == 300
  assert step.data["rule_warnings"] == ["aggregate_over_join"]
  assert step.summary == "attempt 1: accept (llm, confidence 0.85)"
  assert client.calls[0]["system"].startswith("You are a careful reviewer")
  assert "<automatic_checks>" in client.calls[0]["user"]
  assert "feedback" not in update  # the writer reads feedback from the verdict


def test_a_garbled_reply_accepts_without_blocking_and_records_the_error():
  update = make_critic_node(FakeClient("I think it is fine."), lambda db: CTX)(
    state_with(executed())
  )
  verdict = update["attempts"][0].verdict
  assert verdict.accept and verdict.confidence is None
  assert update["trace"][0].error == "no JSON object in the critic reply"


# ---- the writer-critic loop through a real graph, with fakes ----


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
    if "WHERE status" in sql:
      return RunResult([], None, None, 0.0, ["count"])
    return RunResult([(682,)], None, None, 0.0, ["count"])


def test_a_rejection_sends_the_writer_back_with_the_critic_feedback():
  writer = Writer("SELECT COUNT(*) FROM loan WHERE status = 'X';", "SELECT COUNT(*) FROM loan;")
  critic_client = FakeClient(reply(True, 0.8))
  app = build_graph(
    write_sql=make_sql_node(writer, lambda d: CTX),
    dry_run=make_dry_run_node(Db()),
    execute=make_execute_node(Db()),
    critic=make_critic_node(critic_client, lambda d: CTX),
    checkpointer=InMemorySaver(),
  )
  config = {"recursion_limit": RECURSION_LIMIT, "configurable": {"thread_id": "t"}}
  final = app.invoke(new_state("How many loans?", "shop", run_id="r1"), config)

  assert [a.verdict.source for a in final["attempts"]] == ["rules", "llm"]
  assert [a.verdict.accept for a in final["attempts"]] == [False, True]
  assert "no rows" in writer.users[1] and "WHERE status = 'X'" in writer.users[1]
  assert final["outcome"] == "answered" and final["confidence"] == 0.8
  assert final["final_sql"] == "SELECT COUNT(*) FROM loan;" and final["retries"] == 1
  assert len(critic_client.calls) == 1  # only the second attempt needed the model critic
