"""Tests for the SQL writer node (T11.3). A fake model: no network, no database."""

from types import SimpleNamespace

from analyst.agents.sql_node import (
  build_prompt,
  focus_tables,
  make_sql_node,
  problem_text,
)
from analyst.agents.state import Attempt, CriticVerdict, Plan, new_state
from analyst.agents.tools import ToolContext
from analyst.llm.client import Completion
from analyst.semantic.model import Table


def make_table(name: str, description: str, joins=()) -> Table:
  return Table.model_validate(
    {
      "database": "shop",
      "table": name,
      "description": description,
      "confidence": "high",
      "source": "human_approved",
      "columns": {
        "id": {"description": f"{name} key.", "confidence": "high", "source": "human_approved"}
      },
      "joins": [
        {"column": c, "references": r, "confidence": "high", "source": "schema"} for c, r in joins
      ],
    }
  )


CTX = ToolContext(
  db_id="shop",
  tables={
    "customer": make_table("customer", "Customers."),
    "order": make_table("order", "Orders.", joins=[("customer_id", "customer.id")]),
    "invoice": make_table("invoice", "Invoices.", joins=[("order_id", "order.id")]),
    "warehouse": make_table("warehouse", "Sites."),
  },
  schema={
    "customer": "CREATE TABLE customer (\n  id bigint\n);",
    "order": 'CREATE TABLE "order" (\n  id bigint\n);',
    "invoice": "CREATE TABLE invoice (\n  id bigint\n);",
    "warehouse": "CREATE TABLE warehouse (\n  id bigint\n);",
  },
  profile={},
)


class FakeClient:
  def __init__(self, *replies: str):
    self.replies = list(replies)
    self.calls = []

  def complete(self, system, user, prefix=""):
    self.calls.append({"system": system, "user": user, "prefix": prefix})
    return Completion(self.replies.pop(0), 120, 30, 0.7, "fake-haiku", "end_turn", 80, 10)


def state(**over):
  s = new_state("How many customers ordered?", "shop", run_id="r1")
  s["plan"] = Plan(tables=["order"], approach="Count distinct customers in order.")
  s.update(over)
  return s


def test_focus_is_the_planner_tables_then_their_fk_neighbours_without_repeats():
  # order joins customer, and invoice joins order: both are neighbours of order
  assert focus_tables(CTX, Plan(tables=["order"])) == ["order", "customer", "invoice"]
  assert focus_tables(CTX, Plan(tables=["order", "customer"])) == ["order", "customer", "invoice"]
  assert focus_tables(CTX, Plan(tables=["warehouse"])) == ["warehouse"]


def test_focus_is_empty_without_a_plan_or_tables_and_ignores_unknown_names():
  assert focus_tables(CTX, None) == []
  assert focus_tables(CTX, Plan(route="refuse", refusal_reason="x")) == []
  assert focus_tables(CTX, Plan(tables=["ghost", "warehouse"])) == ["warehouse"]


def test_first_attempt_prompt_has_cached_prefix_then_plan_then_question_last():
  client = FakeClient('```sql\nSELECT COUNT(DISTINCT customer_id) FROM "order";\n```')
  update = make_sql_node(client, lambda db: CTX)(state())
  call = client.calls[0]

  assert call["prefix"].startswith("<schema>CREATE TABLE customer")
  assert "<semantic_layer>TABLE customer:" in call["prefix"]
  assert "warehouse" in call["prefix"]  # the whole schema, not only the focus
  user = call["user"]
  assert "Focus tables: order, customer, invoice" in user
  assert "Approach: Count distinct customers in order." in user
  assert "<previous_attempts>" not in user and "<evidence>" not in user
  assert user.endswith("<question>How many customers ordered?</question>")
  assert user.index("<plan>") < user.index("<question>")
  assert call["system"].startswith("You are a senior PostgreSQL analyst")

  attempt = update["attempts"][0]
  assert (attempt.number, attempt.sql) == (1, 'SELECT COUNT(DISTINCT customer_id) FROM "order";')
  assert attempt.dry_run_ok is None and not attempt.executed
  assert update["retries"] == 0 and update["feedback"] == ""


def test_the_prefix_is_identical_for_every_question_of_a_database():
  client = FakeClient("SELECT 1;", "SELECT 2;")
  node = make_sql_node(client, lambda db: CTX)
  node(state())
  node(state(question="Which orders?"))
  assert client.calls[0]["prefix"] == client.calls[1]["prefix"]  # so the cache can hit


def test_evidence_appears_only_when_set_and_before_the_question():
  client = FakeClient("SELECT 1;")
  make_sql_node(client, lambda db: CTX)(state(evidence="  big means total > 100  "))
  user = client.calls[0]["user"]
  assert "<evidence>big means total > 100</evidence>" in user
  assert user.index("<evidence>") < user.index("<question>")


def test_a_retry_shows_earlier_sql_with_each_problem_and_uses_the_new_attempt_number():
  failed = Attempt(
    number=1,
    sql="SELECT nope FROM customer;",
    dry_run_ok=False,
    dry_run_error='column "nope" does not exist',
  )
  empty = Attempt(
    number=2,
    sql="SELECT id FROM customer WHERE false;",
    dry_run_ok=True,
    executed=True,
    verdict=CriticVerdict(
      accept=False, source="rules", issues=["empty result"], feedback="Check the filter."
    ),
  )
  client = FakeClient("SELECT id FROM customer;")
  update = make_sql_node(client, lambda db: CTX)(
    state(attempts=[failed, empty], retries=1, feedback="Also: do not filter on status.")
  )
  user = client.calls[0]["user"]
  assert '<attempt number="1">' in user and 'column "nope" does not exist' in user
  assert '<attempt number="2">' in user
  assert "The checker rejected the result: empty result. Check the filter." in user
  assert "Also: do not filter on status." in user  # state feedback goes with the latest attempt
  assert user.index("<previous_attempts>") < user.index("<question>")
  assert update["attempts"][0].number == 3 and update["retries"] == 2
  assert update["feedback"] == ""  # consumed


def test_problem_text_covers_every_failure_kind_and_has_a_fallback():
  assert "EXPLAIN failed: bad" in problem_text(Attempt(number=1, sql="x", dry_run_error="bad"))
  assert "The query failed: timeout" in problem_text(Attempt(number=1, sql="x", error="timeout"))
  assert problem_text(Attempt(number=1, sql="x")) == "No problem was recorded."
  accepted = Attempt(number=1, sql="x", verdict=CriticVerdict(accept=True, source="llm"))
  assert "rejected" not in problem_text(accepted)


def test_without_a_plan_there_is_no_plan_block():
  client = FakeClient("SELECT 1;")
  make_sql_node(client, lambda db: CTX)(state(plan=None))
  assert "<plan>" not in client.calls[0]["user"]


def test_the_trace_step_records_usage_focus_and_the_sql():
  update = make_sql_node(FakeClient("SELECT 1;"), lambda db: CTX)(state())
  step = update["trace"][0]
  assert (step.index, step.node) == (0, "write_sql")
  assert step.usage.model == "fake-haiku"
  assert (step.usage.input_tokens, step.usage.output_tokens) == (120, 30)
  assert (step.usage.cache_read_tokens, step.usage.cache_write_tokens) == (80, 10)
  assert step.data["focus"] == ["order", "customer", "invoice"] and step.data["sql"] == "SELECT 1;"
  assert step.data["retry"] is False and step.data["prompt_version"] == "sql_writer_v1"
  assert step.summary.startswith("attempt 1: SELECT 1;")


def test_an_empty_model_reply_becomes_an_empty_attempt_not_a_crash():
  update = make_sql_node(FakeClient(""), lambda db: CTX)(state())
  assert update["attempts"][0].sql == ""
  assert "(empty reply)" in update["trace"][0].summary


def test_build_prompt_returns_the_focus_it_used():
  _, _, focus = build_prompt(CTX, state(), "S", "L")
  assert focus == ["order", "customer", "invoice"]


def test_a_fake_completion_without_cache_fields_still_works():
  class Plain:
    def complete(self, system, user, prefix=""):
      return SimpleNamespace(
        text="SELECT 1;", input_tokens=5, output_tokens=2, latency_s=0.1, model="m"
      )

  step = make_sql_node(Plain(), lambda db: CTX)(state())["trace"][0]
  assert step.usage.cache_read_tokens == 0 and step.data["stop_reason"] is None
