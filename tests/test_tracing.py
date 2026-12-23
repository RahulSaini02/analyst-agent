"""Tests for OpenTelemetry spans (T16): per node, per run, with tokens and cost."""

from langgraph.checkpoint.memory import InMemorySaver
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from analyst.agents.candidates import make_candidates_node
from analyst.agents.gating import Gate, make_gate_node
from analyst.agents.graph import RECURSION_LIMIT, build_vote_graph
from analyst.agents.state import TraceStep, Usage, new_state
from analyst.observability import tracing
from tests.test_candidates import CTX, Db, FakeWriter

EXPORTER = InMemorySpanExporter()
PROVIDER = TracerProvider()
PROVIDER.add_span_processor(SimpleSpanProcessor(EXPORTER))


def test_init_tracing_is_off_without_langfuse_keys(monkeypatch):
  for key in tracing.LANGFUSE_KEYS:
    monkeypatch.delenv(key, raising=False)
  assert tracing.init_tracing(env_file=None) is False


def test_langfuse_settings_env_file_wins_over_environment(monkeypatch, tmp_path):
  for key in tracing.LANGFUSE_KEYS:
    monkeypatch.delenv(key, raising=False)
  env_file = tmp_path / ".env"
  env_file.write_text(
    "LANGFUSE_HOST=http://localhost:3000\nLANGFUSE_PUBLIC_KEY=pk-test\nLANGFUSE_SECRET_KEY=sk-test\n"
  )
  assert tracing.langfuse_settings(env_file) == ("http://localhost:3000", "pk-test", "sk-test")
  assert "LANGFUSE_HOST" not in tracing.os.environ  # the file is read, not loaded
  monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "your-placeholder")
  assert tracing.langfuse_settings(env_file)[1] == "pk-test"  # .env beats a stale shell value
  env_file.write_text("LANGFUSE_HOST=http://localhost:3000\n")
  assert tracing.langfuse_settings(env_file) is None  # no secret key anywhere: tracing stays off
  monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-env")
  expected = ("http://localhost:3000", "your-placeholder", "sk-env")
  assert tracing.langfuse_settings(env_file) == expected  # each key: .env first, then environment
  assert tracing.langfuse_settings(None) is None  # no file and no LANGFUSE_HOST in the environment


def test_spanned_records_tokens_cost_and_outcome():
  EXPORTER.clear()

  def node(state):
    usage = Usage(model="claude-opus-5-5", input_tokens=1000, output_tokens=100)
    step = TraceStep(index=0, node="finish", summary="", usage=usage, latency_s=1.5)
    return {"trace": [step], "outcome": "answered", "confidence": 1.0}

  tracing.spanned(node, "finish", PROVIDER.get_tracer("t"))({"run_id": "r1", "db_id": "shop"})
  (span,) = EXPORTER.get_finished_spans()
  assert span.name == "agent.finish"
  attrs = dict(span.attributes)
  assert (
    attrs["gen_ai.usage.input_tokens"] == 1000
    and attrs["gen_ai.request.model"] == "claude-opus-5-5"
  )
  assert attrs["analyst.cost_usd"] == 0.006  # 1000 x 4 + 100 x 20 dollars per million
  assert attrs["analyst.outcome"] == "answered" and attrs["analyst.run_id"] == "r1"


def test_graph_nodes_emit_spans_under_the_global_provider():
  trace.set_tracer_provider(PROVIDER)  # first set wins; this test owns it
  EXPORTER.clear()
  node = make_candidates_node(
    FakeWriter(["SELECT 1;"] * 3), lambda _: CTX, Db({"SELECT 1;": [(1,)]}), k=3
  )
  app = build_vote_graph(
    candidates=node, gate=make_gate_node(Gate(0.8, "flag")), checkpointer=InMemorySaver()
  )
  config = {"recursion_limit": RECURSION_LIMIT, "configurable": {"thread_id": "t"}}
  app.invoke(new_state("q", "shop", run_id="t"), config)
  names = [s.name for s in EXPORTER.get_finished_spans()]
  assert {"agent.candidates", "agent.finish", "agent.gate"} <= set(names)
  candidates = next(s for s in EXPORTER.get_finished_spans() if s.name == "agent.candidates")
  assert candidates.attributes["analyst.candidates"] == 3
  assert candidates.attributes["analyst.agreement"] == 1.0
