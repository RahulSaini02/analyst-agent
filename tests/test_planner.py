"""Tests for the planner node (T11.2). A scripted fake model: no network, no database."""

import pytest

from analyst.agents.planner import make_planner_node, plan_question
from analyst.agents.state import new_state
from analyst.agents.tools import ToolContext, split_schema
from analyst.llm.client import ModelTurn, ToolUse
from analyst.semantic.model import Table


def make_table(name: str, description: str) -> Table:
  return Table.model_validate(
    {
      "database": "shop",
      "table": name,
      "description": description,
      "confidence": "high",
      "source": "human_approved",
      "columns": {"id": {"description": "Key.", "confidence": "high", "source": "human_approved"}},
    }
  )


CTX = ToolContext(
  db_id="shop",
  tables={
    "customer": make_table("customer", "Customers."),
    "order": make_table("order", "Orders."),
  },
  schema=split_schema(
    'CREATE TABLE customer (\n  id bigint\n);\n\nCREATE TABLE "order" (\n  id bigint\n);'
  ),
  profile={
    "customer": {
      "id": {"column": "id", "type": "bigint", "top_values": [["1", 1]], "distinct_count": 1}
    }
  },
)


def turn(*uses: ToolUse, text: str = "", model: str = "fake", out: int = 10) -> ModelTurn:
  content = [{"type": "thinking", "thinking": "", "signature": "sig"}]
  if text:
    content.append({"type": "text", "text": text})
  content += [{"type": "tool_use", "id": u.id, "name": u.name, "input": u.input} for u in uses]
  return ModelTurn(
    text=text,
    tool_uses=list(uses),
    assistant_content=content,
    stop_reason="tool_use" if uses else "end_turn",
    input_tokens=100,
    output_tokens=out,
    latency_s=0.5,
    model=model,
    cache_read_tokens=60,
    cache_write_tokens=20,
  )


def use(id_: str, name: str, **args) -> ToolUse:
  return ToolUse(id_, name, args)


def submit(id_: str = "s1", **over) -> ToolUse:
  args = {"route": "answer", "tables": ["customer"], "approach": "Count the customers."}
  return use(id_, "submit_plan", **{**args, **over})


class FakeClient:
  """Returns the scripted turns in order and records every call."""

  def __init__(self, *turns: ModelTurn):
    self.turns = list(turns)
    self.calls = []

  def converse(self, system, messages, tools, tool_choice=None):
    self.calls.append(
      {
        "system": system,
        "messages": [dict(m) for m in messages],
        "tools": tools,
        "choice": tool_choice,
      }
    )
    return self.turns.pop(0)


def run(client, question="How many customers?", evidence="", **kw):
  return plan_question(client, CTX, question, evidence, system="SYS", **kw)


def test_tools_then_submit_records_calls_sums_usage_and_feeds_results_back():
  client = FakeClient(
    turn(
      use("a", "get_layer", tables=["customer"]),
      use("b", "get_column_values", table="customer", column="id"),
    ),
    turn(submit(), model="claude-haiku-5-5", out=7),
  )
  result = run(client)

  assert result.plan.route == "answer" and result.plan.tables == ["customer"]
  assert [c.name for c in result.tool_calls] == ["get_layer", "get_column_values"]
  assert result.tool_calls[0].result_preview.startswith("TABLE customer:")
  assert result.rounds == 2 and not result.forced and result.error is None
  assert (result.usage.input_tokens, result.usage.output_tokens) == (200, 17)
  assert (result.usage.cache_read_tokens, result.usage.cache_write_tokens) == (120, 40)
  assert result.usage.model == "claude-haiku-5-5" and result.latency_s == 1.0

  # the second call carries the assistant turn unchanged plus ONE user message with both results
  second = client.calls[1]["messages"]
  assert second[1]["role"] == "assistant" and second[1]["content"][0]["type"] == "thinking"
  assert second[2]["role"] == "user"
  assert [b["tool_use_id"] for b in second[2]["content"]] == ["a", "b"]
  assert all(b["type"] == "tool_result" for b in second[2]["content"])


def test_first_message_caches_the_table_list_and_ends_with_the_question():
  client = FakeClient(turn(submit()))
  run(client, evidence="'F' means female")
  blocks = client.calls[0]["messages"][0]["content"]
  assert blocks[0]["cache_control"] == {"type": "ephemeral"}
  assert (
    "customer: Customers." in blocks[0]["text"] and "<database>shop</database>" in blocks[0]["text"]
  )
  assert "<question>How many customers?</question>" in blocks[1]["text"]
  assert "<evidence>'F' means female</evidence>" in blocks[1]["text"]
  assert "cache_control" not in blocks[1]


def test_submit_in_the_first_turn_needs_no_tool_call():
  result = run(FakeClient(turn(submit())))
  assert result.tool_calls == [] and result.rounds == 1


def test_an_invalid_plan_is_sent_back_as_an_error_and_the_model_can_fix_it():
  client = FakeClient(turn(submit(tables=["nope"])), turn(submit("s2")))
  result = run(client)
  assert result.plan.tables == ["customer"] and result.rounds == 2
  reply = client.calls[1]["messages"][2]["content"][0]
  assert reply["is_error"] is True and "Unknown table 'nope'" in reply["content"]


@pytest.mark.parametrize(
  ("bad", "message"),
  [
    ({"tables": []}, "at least one table"),
    ({"route": "refuse"}, "refusal_reason"),
    ({"route": "clarify", "clarifying_question": "Which?"}, "route must be one of"),
    ({"route": "maybe"}, "route must be one of"),
  ],
)
def test_plan_validation_messages(bad, message):
  client = FakeClient(turn(submit(**bad)), turn(submit("s2")))
  run(client)
  assert message in client.calls[1]["messages"][2]["content"][0]["content"]


def test_a_text_only_reply_is_asked_to_call_submit_plan():
  client = FakeClient(turn(text="I think customers."), turn(submit()))
  result = run(client)
  assert result.plan.tables == ["customer"]
  nudge = client.calls[1]["messages"][-1]
  assert nudge["role"] == "user" and "submit_plan" in nudge["content"][0]["text"]


def test_a_bad_tool_call_is_recorded_as_an_error_and_the_loop_continues():
  client = FakeClient(
    turn(use("a", "get_schema", tables=["nope"]), use("b", "drop_everything")), turn(submit())
  )
  result = run(client)
  assert [c.error is not None for c in result.tool_calls] == [True, True]
  assert result.plan.route == "answer"


def test_the_round_cap_forces_submit_plan():
  looping = [turn(use(f"t{i}", "list_tables")) for i in range(2)]
  client = FakeClient(*looping, turn(submit("forced")))
  result = run(client, max_rounds=2)
  assert result.forced and result.rounds == 3 and result.plan.tables == ["customer"]
  assert client.calls[-1]["choice"] == {"type": "tool", "name": "submit_plan"}
  assert all(c["choice"] is None for c in client.calls[:-1])


def test_a_failed_forced_plan_gives_an_empty_best_effort_plan_and_an_error():
  client = FakeClient(turn(use("t", "list_tables")), turn(submit(tables=["nope"])))
  result = run(client, max_rounds=1)
  assert result.error and "forced plan was invalid" in result.error
  assert result.plan.route == "answer" and result.plan.tables == []

  client = FakeClient(turn(use("t", "list_tables")), turn(text="no"))
  assert "did not call submit_plan" in run(client, max_rounds=1).error


def test_clarify_is_only_accepted_when_allowed():
  clarify = submit(route="clarify", tables=[], clarifying_question="Which year?")
  result = run(FakeClient(turn(clarify)), allow_clarify=True)
  assert result.plan.route == "clarify" and result.plan.clarifying_question == "Which year?"

  client = FakeClient(turn(clarify), turn(submit("s2")))
  run(client, allow_clarify=False)
  assert "route must be one of" in client.calls[1]["messages"][2]["content"][0]["content"]
  names = [t["name"] for t in client.calls[0]["tools"]]
  assert names[-1] == "submit_plan"
  enum = client.calls[0]["tools"][-1]["input_schema"]["properties"]["route"]["enum"]
  assert "clarify" not in enum


def test_the_node_updates_plan_trace_and_outcome():
  client = FakeClient(turn(use("a", "list_tables")), turn(submit()))
  node = make_planner_node(client, lambda db: CTX)
  state = new_state("How many customers?", "shop", run_id="r1")
  update = node(state)

  assert update["plan"].tables == ["customer"] and "outcome" not in update
  step = update["trace"][0]
  assert (step.index, step.node) == (0, "plan")
  assert step.usage.input_tokens == 200 and [t.name for t in step.tool_calls] == ["list_tables"]
  assert step.data["tables"] == ["customer"] and step.data["prompt_version"] == "planner_v1"
  assert step.data["allow_clarify"] is False and step.error is None
  assert client.calls[0]["system"].startswith("You are the planning step")


def test_the_node_marks_refusals_as_abstained_and_numbers_the_trace_step():
  refuse = submit(route="refuse", tables=[], refusal_reason="Asks to delete rows.")
  node = make_planner_node(FakeClient(turn(refuse)), lambda db: CTX)
  state = new_state("Delete all orders", "shop")
  state["trace"] = [object(), object()]  # two earlier steps
  update = node(state)
  assert (
    update["outcome"] == "abstained" and update["plan"].refusal_reason == "Asks to delete rows."
  )
  assert update["trace"][0].index == 2


def test_the_node_marks_clarify_when_allowed():
  clarify = submit(route="clarify", tables=[], clarifying_question="Which year?")
  node = make_planner_node(FakeClient(turn(clarify)), lambda db: CTX, allow_clarify=True)
  assert node(new_state("q", "shop"))["outcome"] == "clarify"
