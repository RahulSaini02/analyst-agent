"""OpenTelemetry tracing into Langfuse (T16.2, T16.3): one span per agent step, tokens and cost.

init_tracing() turns tracing on when LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY
are set, in the repository's .env or in the environment (.env wins, as for the API key, so a
stale or placeholder shell value cannot hide the real keys). Spans go by OTLP
over HTTP to <host>/api/public/otel/v1/traces with Basic auth (Langfuse 3.22 or later; the local
stack is deploy/langfuse, make langfuse-up). Without the keys nothing is exported and the spans
cost almost nothing (the OpenTelemetry no-op).

Spans:
  agent.run        one per agent run: run id, database, config, prompt version, outcome, confidence
  agent.<node>     one per graph node (candidates, finish, gate, ...): latency, and for model
                   calls the model, input, output and cached tokens, and the dollar cost
  analyst.narrate  the narrator's call, from the service
"""

from __future__ import annotations

import base64
import os
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from dotenv import dotenv_values
from opentelemetry import trace

from analyst.llm.client import ENV_PATH
from analyst.observability.pricing import cost_usd

TRACER_NAME = "analyst"
_initialized = False


LANGFUSE_KEYS = ("LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")


def langfuse_settings(env_file: Path | None = ENV_PATH) -> tuple[str, str, str] | None:
  """(host, public key, secret key) from env_file, else from the environment; None if any is
  missing. Only these three names are read from the file, and nothing is put in os.environ."""
  from_file = dotenv_values(env_file) if env_file is not None and env_file.exists() else {}
  values = tuple(from_file.get(key) or os.getenv(key) or "" for key in LANGFUSE_KEYS)
  return values if all(values) else None


def init_tracing(service_name: str = "analyst-agent", env_file: Path | None = ENV_PATH) -> bool:
  """Export spans to Langfuse when its keys are set. Returns True when export is on."""
  global _initialized
  settings = None if _initialized else langfuse_settings(env_file)
  if settings is None:
    return _initialized
  host, public, secret = settings
  from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
  from opentelemetry.sdk.resources import Resource
  from opentelemetry.sdk.trace import TracerProvider
  from opentelemetry.sdk.trace.export import BatchSpanProcessor

  auth = base64.b64encode(f"{public}:{secret}".encode()).decode()
  exporter = OTLPSpanExporter(
    endpoint=f"{host.rstrip('/')}/api/public/otel/v1/traces",
    headers={"Authorization": f"Basic {auth}", "x-langfuse-ingestion-version": "4"},
  )
  provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
  provider.add_span_processor(BatchSpanProcessor(exporter))
  trace.set_tracer_provider(provider)
  _initialized = True
  return True


def tracer():
  return trace.get_tracer(TRACER_NAME)


def usage_attributes(usage) -> dict:
  """Span attributes for one model usage record (GenAI semantic convention names)."""
  attributes = {
    "gen_ai.request.model": usage.model or "",
    "gen_ai.usage.input_tokens": usage.input_tokens,
    "gen_ai.usage.output_tokens": usage.output_tokens,
    "analyst.cache_read_tokens": usage.cache_read_tokens,
    "analyst.cache_write_tokens": usage.cache_write_tokens,
    "langfuse.observation.type": "generation",
  }
  cost = cost_usd(
    usage.model or "",
    usage.input_tokens,
    usage.output_tokens,
    usage.cache_read_tokens,
    usage.cache_write_tokens,
  )
  if cost is not None:
    attributes["analyst.cost_usd"] = round(cost, 6)
  return attributes


def spanned(fn: Callable[[dict], dict], node: str, tracer_=None) -> Callable[[dict], dict]:
  """Wrap a graph node so each call is a span with its latency, tokens, cost and outcome."""

  def wrapper(state: dict) -> dict:
    with (tracer_ or tracer()).start_as_current_span(f"agent.{node}") as span:
      span.set_attribute("analyst.run_id", str(state.get("run_id", "")))
      span.set_attribute("analyst.db_id", str(state.get("db_id", "")))
      update = fn(state)
      steps = update.get("trace", [])
      span.set_attribute("analyst.latency_s", round(sum(s.latency_s for s in steps), 4))
      for step in steps:
        if step.usage is not None:
          span.set_attributes(usage_attributes(step.usage))
        if step.data.get("k"):
          span.set_attribute("analyst.candidates", step.data["k"])
          span.set_attribute("analyst.agreement", float(step.data.get("share") or 0.0))
      for key in ("outcome", "confidence"):
        if update.get(key) is not None:
          span.set_attribute(f"analyst.{key}", update[key])
      return update

  return wrapper


@contextmanager
def run_span(state: dict, config_name: str, prompt_version: str):
  """The parent span of one agent run; the caller sets the outcome on it when the run ends."""
  with tracer().start_as_current_span("agent.run") as span:
    span.set_attribute("analyst.run_id", str(state.get("run_id", "")))
    span.set_attribute("analyst.db_id", str(state.get("db_id", "")))
    span.set_attribute("analyst.config", config_name)
    span.set_attribute("analyst.prompt_version", prompt_version)
    yield span
