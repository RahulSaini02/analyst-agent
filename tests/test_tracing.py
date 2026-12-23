"""Tests for Langfuse tracing (T16): settings, trace shape, generations, SQL tools, privacy.

Offline: spans go through an isolated TracerProvider to an in-memory exporter, never to a server.
"""

import json
import uuid

import pytest
from langfuse import Langfuse
from langgraph.checkpoint.memory import InMemorySaver
from opentelemetry.instrumentation.threading import ThreadingInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from analyst.agents.candidates import make_candidates_node
from analyst.agents.gating import Gate, make_gate_node
from analyst.agents.graph import RECURSION_LIMIT, build_vote_graph
from analyst.agents.state import new_state
from analyst.connectors.sql_runner import RunResult
from analyst.llm.client import Completion
from analyst.observability import tracing
from tests.test_candidates import CTX, Db, FakeWriter


@pytest.fixture
def spans(monkeypatch):
  """Route the tracing module to a client that exports to memory; returns a span getter."""
  exporter = InMemorySpanExporter()
  langfuse = Langfuse(
    public_key=f"pk-test-{uuid.uuid4().hex}",  # a new key: the client is a singleton per key
    secret_key="sk-test",
    base_url="http://127.0.0.1:9",
    span_exporter=exporter,
    tracer_provider=TracerProvider(),
    mask_otel_spans=tracing.mask_otel_spans,
  )
  monkeypatch.setattr(tracing, "_client", langfuse)
  instrumentor = ThreadingInstrumentor()
  started = not instrumentor.is_instrumented_by_opentelemetry
  if started:
    instrumentor.instrument()

  def finished():
    langfuse.flush()
    return exporter.get_finished_spans()

  yield finished
  if started:
    instrumentor.uninstrument()
  langfuse.shutdown()


def attr(span, key):
  value = span.attributes.get(key)
  try:
    return json.loads(value)
  except (TypeError, ValueError):
    return value


def clear_env(monkeypatch):
  for key in tracing.ENV_NAMES:
    monkeypatch.delenv(key, raising=False)


def test_settings_come_from_env_file_first_and_default_to_the_local_host(monkeypatch, tmp_path):
  clear_env(monkeypatch)
  env_file = tmp_path / ".env"
  env_file.write_text("LANGFUSE_PUBLIC_KEY=pk-test\nLANGFUSE_SECRET_KEY=sk-test\n")
  assert tracing.langfuse_settings(env_file) == ("http://localhost:3000", "pk-test", "sk-test")
  assert "LANGFUSE_PUBLIC_KEY" not in tracing.os.environ  # the file is read, not loaded
  monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "your-placeholder")  # .env beats a stale shell value
  monkeypatch.setenv("LANGFUSE_HOST", "http://other:3000/")
  assert tracing.langfuse_settings(env_file) == ("http://other:3000", "pk-test", "sk-test")
  env_file.write_text("LANGFUSE_BASE_URL=http://lf.test\nLANGFUSE_PUBLIC_KEY=pk-test\n")
  assert tracing.langfuse_settings(env_file) is None  # no secret key anywhere: tracing stays off
  monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-env")
  assert tracing.langfuse_settings(env_file) == ("http://lf.test", "pk-test", "sk-env")


def test_without_keys_tracing_is_off_and_the_wrappers_still_work(monkeypatch):
  clear_env(monkeypatch)
  monkeypatch.setattr(tracing, "_client", None)
  assert tracing.init_tracing(env_file=None) is False
  assert not tracing.tracing_enabled()
  writer = tracing.TracedClient(FakeWriter(["SELECT 1;"]), "write-sql")
  assert writer.complete("system", "question").text == "SELECT 1;"
  assert writer.users == ["question"]  # attributes pass through to the wrapped client


def test_a_model_call_is_a_generation_with_prompt_thinking_tokens_and_cost(spans):
  class Writer:
    model, max_tokens, thinking, effort = "claude-opus-5-5", 8000, {"type": "adaptive"}, "low"

    def complete(self, system, user, prefix=""):
      return Completion(
        "SELECT 1;", 1000, 100, 0.2, "claude-opus-5-5", "end_turn", 800, 100, "Count rows."
      )

  reply = tracing.TracedClient(Writer(), "write-sql").complete("rules", "question", "schema")
  assert reply.text == "SELECT 1;"
  (gen,) = spans()
  assert gen.name == "write-sql"
  assert attr(gen, "langfuse.observation.type") == "generation"
  assert attr(gen, "langfuse.observation.model.name") == "claude-opus-5-5"
  assert attr(gen, "langfuse.observation.usage_details") == {
    "input": 100,  # 1000 in total, less the 800 read from and 100 written to the cache
    "output": 100,
    "cache_read_input_tokens": 800,
    "cache_creation_input_tokens": 100,
  }
  cost = attr(gen, "langfuse.observation.cost_details")
  assert cost["input"] == pytest.approx(100 * 4 / 1e6)
  assert cost["cache_read_input_tokens"] == pytest.approx(800 * 0.2 / 1e6)
  prompt = attr(gen, "langfuse.observation.input")
  assert prompt[0] == {"role": "system", "content": "rules"}
  assert [part["text"] for part in prompt[1]["content"]] == ["schema", "question"]
  output = attr(gen, "langfuse.observation.output")
  assert output["content"] == [
    {"type": "thinking", "thinking": "Count rows."},
    {"type": "text", "text": "SELECT 1;"},
  ]
  assert attr(gen, "langfuse.observation.model.parameters")["effort"] == "low"


def test_a_query_is_a_tool_with_a_masked_preview_and_errors_are_flagged(spans):
  def runner(sql):
    if "boom" in sql:
      return RunResult(None, "syntax error at boom", "syntax", 0.01)
    rows = [("ann@example.org", 1, "likes SQL")] * 5
    return RunResult(rows, None, None, 0.02, ["email", "n", "aboutme"])

  traced = tracing.TracedRunner(runner, sensitive={"aboutme"})
  assert traced("SELECT email, n, aboutme FROM users").rows[0][1] == 1  # the result is unchanged
  traced("SELECT boom")
  ok, failed = spans()
  assert ok.name == "run-sql" and attr(ok, "langfuse.observation.type") == "tool"
  output = attr(ok, "langfuse.observation.output")
  assert output["row_count"] == 5 and len(output["preview"]) == 3
  assert output["masked_columns"] == ["email", "aboutme"]  # by name pattern, and listed
  assert output["preview"][0] == ["[masked]", 1, "[masked]"]
  assert attr(failed, "langfuse.observation.level") == "ERROR"


def test_an_app_turn_nests_the_agent_its_nodes_and_the_thread_pool_calls(spans):
  writer = tracing.TracedClient(FakeWriter(["SELECT 1;"] * 3), "write-sql")
  runner = tracing.TracedRunner(Db({"SELECT 1;": [(1,)]}), sensitive=set())
  node = make_candidates_node(writer, lambda _: CTX, runner, k=3, max_parallel=3)
  app = build_vote_graph(
    candidates=node, gate=make_gate_node(Gate(0.8, "flag")), checkpointer=InMemorySaver()
  )
  state = new_state("How many?", "shop", run_id="q1")
  config = {"recursion_limit": RECURSION_LIMIT, "configurable": {"thread_id": "q1"}}
  with tracing.answer_turn("q1", "How many?", "shop", session_id="s-1", user_id="ann") as turn:
    with tracing.agent_run(state, config="agent_vu", prompt_version="v1") as run:
      final = app.invoke(state, config)
      run.update(output=tracing.agent_output(final))
    tracing.end_turn(turn, text="There is 1.", status=final["outcome"])

  finished = spans()
  by_id = {s.context.span_id: s for s in finished}
  named = {s.name: s for s in finished}

  def parent(span):
    up = by_id.get(span.parent.span_id) if span.parent else None
    return up.name if up else None

  assert parent(named["run-agent"]) == "answer-question"
  for name in ("propose-sql-candidates", "finalize-answer", "gate-confidence"):
    assert parent(named[name]) == "run-agent"
  generations = [s for s in finished if s.name == "write-sql"]
  assert len(generations) == 3  # one per call, two of them from the thread pool
  assert {parent(g) for g in generations} == {"propose-sql-candidates"}
  assert parent(named["run-sql"]) == "propose-sql-candidates"
  assert attr(named["gate-confidence"], "langfuse.observation.type") == "guardrail"
  assert attr(named["run-agent"], "langfuse.observation.type") == "agent"

  root = named["answer-question"]
  assert format(root.context.trace_id, "032x") == tracing.trace_id_for("q1")
  assert {s.context.trace_id for s in finished} == {root.context.trace_id}
  assert attr(root, "langfuse.observation.output") == "There is 1."
  values = {str(v) for s in generations for v in s.attributes.values()}
  assert {"s-1", "ann", "answer-question"} <= values  # session, user and trace name propagate


def test_email_addresses_are_redacted_before_export(spans):
  with tracing.observation("answer-question", input={"question": "mail ann@example.org"}):
    pass
  (span,) = spans()
  assert "ann@example.org" not in json.dumps(dict(span.attributes))
  assert tracing.EMAIL_MASK in attr(span, "langfuse.observation.input")["question"]


def test_a_prompt_version_with_a_threshold_is_not_taken_for_an_email(spans):
  version = "agent_vu+sql_writer_v2+cache+k5@0.80"
  with tracing.observation("run-agent", as_type="agent", input={"v": version}, version=version):
    pass
  (span,) = spans()
  assert attr(span, "langfuse.observation.input") == {"v": version}
  assert version in json.dumps(dict(span.attributes))


def test_feedback_becomes_a_score_on_the_turns_trace(monkeypatch):
  calls = []

  class Recorder:
    def create_score(self, **kwargs):
      calls.append(kwargs)

  monkeypatch.setattr(tracing, "client", Recorder)
  tracing.score_feedback("q1", -1, "wrong table")
  (call,) = calls
  assert call["trace_id"] == tracing.trace_id_for("q1")
  assert (call["name"], call["value"], call["comment"]) == ("user-feedback", -1.0, "wrong table")


def test_an_eval_run_without_a_parent_is_its_own_trace_named_run_agent(spans):
  state = new_state("How many?", "shop", run_id="q7")
  with tracing.agent_run(state, config="agent_vu", prompt_version="v1") as run:
    run.update(output=tracing.agent_output({"outcome": "answered", "final_sql": "SELECT 1"}))
  (span,) = spans()
  assert span.name == "run-agent" and span.parent is None  # the root of its own trace
  assert attr(span, "langfuse.trace.name") == "run-agent"
  assert attr(span, "langfuse.trace.metadata.config") == "agent_vu"
  assert attr(span, "langfuse.observation.output")["final_sql"] == "SELECT 1"
