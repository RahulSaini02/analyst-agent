"""Langfuse tracing (T16): one trace per question, one generation per model call.

Built on the Langfuse Python SDK (5.x, OpenTelemetry under the hood), following
https://langfuse.com/docs/observability/best-practices. Call init_tracing() once per process
before building agents (the app and scripts/run_eval.py do). It turns tracing on when
LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are found, in the repository's .env or the
environment (.env wins, as for the API key, so a stale or placeholder shell value cannot hide the
real keys). The host is LANGFUSE_BASE_URL or LANGFUSE_HOST, else the local stack
(http://localhost:3000, deploy/langfuse): traces never go to a cloud host by default. Without
keys every helper below is a no-op.

Trace shape. Names are verb first and stable, because dashboards, evaluators and saved views
select on them; run-specific values go in metadata.

  answer-question            span, root of one app turn; session_id = chat session, user_id
    refuse-request           guardrail, when the request policy refuses (no model call)
    run-agent                agent, the LangGraph run (the trace root in evals)
      propose-sql-candidates span: K write-sql generations, a run-sql tool per distinct query,
                             the vote in its output
      finalize-answer        span
      gate-confidence        guardrail; holds the ask-clarifying-question generation if any
    run-sql                  tool, the chosen query run again for the rows shown
    mask-sensitive-columns   guardrail, when columns were masked
    narrate-answer           generation
    check-cited-numbers      guardrail, the narrator's number check
  User feedback is the score user-feedback on the turn's trace (its id derives from the query id).

Generations carry the exact prompt as role-labelled messages, the reply with its thinking, the
model, max_tokens/thinking/effort, tokens by type (input, output, cache_read_input_tokens,
cache_creation_input_tokens) and the dollar cost from observability/pricing.py.

Privacy: run-sql outputs keep a 3-row preview with sensitive columns masked (guardrails/pii.py),
and mask_otel_spans redacts e-mail addresses in every exported attribute as a safety net.
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any

from dotenv import dotenv_values
from langfuse import Langfuse, propagate_attributes
from langfuse.types import MaskOtelSpansParams, MaskOtelSpansResult, OtelSpanPatch
from opentelemetry import trace as otel_trace

from analyst.guardrails.pii import load_sensitive, mask_rows, masked_columns
from analyst.llm.client import ENV_PATH
from analyst.observability.pricing import price_for

ENV_NAMES = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL", "LANGFUSE_HOST")
DEFAULT_HOST = "http://localhost:3000"
DEFAULT_ENVIRONMENT = "development"
PREVIEW_ROWS = 3
CELL_CHARS = 200
FLAGGED = ("low_confidence", "failed", "abstained")

# Graph node -> (observation name, observation type).
NODE_OBSERVATIONS: dict[str, tuple[str, str]] = {
  "candidates": ("propose-sql-candidates", "span"),
  "finish": ("finalize-answer", "span"),
  "gate": ("gate-confidence", "guardrail"),
  "plan": ("plan-question", "span"),
  "write_sql": ("draft-sql", "span"),
  "dry_run": ("dry-run-sql", "span"),
  "execute": ("execute-sql", "span"),
  "critic": ("review-sql", "evaluator"),
}

_client: Langfuse | None = None
_disabled: Langfuse | None = None
_lock = threading.Lock()

# ---- setup ---------------------------------------------------------------------------------


def langfuse_settings(env_file: Path | None = ENV_PATH) -> tuple[str, str, str] | None:
  """(host, public key, secret key), or None when a key is missing.

  Each value comes from env_file first, then the environment. Only these names are read from the
  file and nothing is put in os.environ. The host defaults to the local stack.
  """
  from_file = dotenv_values(env_file) if env_file is not None and env_file.exists() else {}

  def value(name: str) -> str:
    return (from_file.get(name) or os.getenv(name) or "").strip()

  public, secret = value("LANGFUSE_PUBLIC_KEY"), value("LANGFUSE_SECRET_KEY")
  if not (public and secret):
    return None
  host = value("LANGFUSE_BASE_URL") or value("LANGFUSE_HOST") or DEFAULT_HOST
  return host.rstrip("/"), public, secret


# The domain must end in letters (.org, .co.uk), so a version like "k5@0.80" is left alone.
_EMAIL = re.compile(r"[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
EMAIL_MASK = "[email]"


def mask_otel_spans(*, params: MaskOtelSpansParams) -> MaskOtelSpansResult | None:
  """Redact e-mail addresses in every exported string attribute, before export.

  A safety net under the column masking: a prompt, a result preview or an answer can still
  quote an address. Runs on the export thread, so it stays a single regex pass.
  """
  patches = {}
  for identifier, span in params.spans.items():
    replacements = {}
    for key, value in (span.attributes or {}).items():
      if isinstance(value, str) and "@" in value:
        masked = _EMAIL.sub(EMAIL_MASK, value)
        if masked != value:
          replacements[key] = masked
    if replacements:
      patches[identifier] = OtelSpanPatch(set_attributes=replacements)
  return MaskOtelSpansResult(span_patches=patches) if patches else None


def _release() -> str | None:
  try:
    return importlib_metadata.version("analyst")
  except importlib_metadata.PackageNotFoundError:
    return None


def init_tracing(
  env_file: Path | None = ENV_PATH, *, environment: str | None = None, **options: Any
) -> bool:
  """Create the process's Langfuse client. Returns True when traces are exported.

  environment separates app traffic from eval runs in Langfuse ("development" unless
  LANGFUSE_TRACING_ENVIRONMENT or the argument says otherwise). options go to Langfuse().
  Calls after the first enabled one change nothing.
  """
  global _client
  with _lock:
    if _client is not None:
      return True
    settings = langfuse_settings(env_file)
    if settings is None:
      return False
    host, public, secret = settings
    _client = Langfuse(
      public_key=public,
      secret_key=secret,
      base_url=host,
      environment=environment or os.getenv("LANGFUSE_TRACING_ENVIRONMENT") or DEFAULT_ENVIRONMENT,
      release=_release(),
      mask_otel_spans=mask_otel_spans,
      **options,
    )
    # The K candidate calls run in a thread pool; this carries the trace context into it, so
    # their generations nest under the node instead of starting traces of their own.
    from opentelemetry.instrumentation.threading import ThreadingInstrumentor

    instrumentor = ThreadingInstrumentor()
    if not instrumentor.is_instrumented_by_opentelemetry:
      instrumentor.instrument()
    return True


def client() -> Langfuse:
  """The process's Langfuse client: a disabled one (every call a no-op) until tracing is on."""
  global _disabled
  if _client is not None:
    return _client
  if _disabled is None:
    _disabled = Langfuse(
      public_key="tracing-off",
      secret_key="tracing-off",
      base_url=DEFAULT_HOST,
      tracing_enabled=False,
    )
  return _disabled


def tracing_enabled() -> bool:
  return _client is not None


def flush() -> None:
  """Send what is queued. Scripts call it before exiting; the app's process keeps running."""
  if _client is not None:
    _client.flush()


# ---- building blocks -----------------------------------------------------------------------


def observation(name: str, as_type: str = "span", **fields: Any):
  """Start an observation as the current one: a context manager that yields it."""
  return client().start_as_current_observation(name=name, as_type=as_type, **fields)


def trace_id_for(query_id: str) -> str:
  """The trace id of an app turn, derived from its query id so feedback can find the trace."""
  return Langfuse.create_trace_id(seed=f"analyst-query:{query_id}")


def _in_trace() -> bool:
  return otel_trace.get_current_span().get_span_context().is_valid


def _attrs(**values: Any) -> dict[str, str]:
  """Propagated metadata: strings of at most 200 characters, None left out."""
  return {k: str(v)[:200] for k, v in values.items() if v not in (None, "")}


def _jsonable(value: Any) -> Any:
  try:
    return json.loads(json.dumps(value, default=str))
  except (TypeError, ValueError):
    return str(value)


def _cell(value: Any) -> Any:
  if value is None or isinstance(value, bool | int | float):
    return value
  text = str(value)
  return text if len(text) <= CELL_CHARS else text[:CELL_CHARS] + "..."


def _record_errors(obs, fn: Callable, *args: Any, **kwargs: Any) -> Any:
  """Call fn; on an exception mark the observation as an error before re-raising."""
  try:
    return fn(*args, **kwargs)
  except Exception as exc:
    obs.update(level="ERROR", status_message=f"{type(exc).__name__}: {exc}"[:500])
    raise


def record_guardrail(
  name: str,
  *,
  input: Any = None,
  output: Any = None,
  level: str | None = None,
  status_message: str | None = None,
) -> None:
  """A guardrail check that already ran, as a zero-length observation under the current one."""
  fields: dict[str, Any] = {"output": output}
  if level is not None:
    fields.update(level=level, status_message=status_message)
  with observation(name, as_type="guardrail", input=input) as obs:
    obs.update(**fields)


# ---- roots ---------------------------------------------------------------------------------


@contextmanager
def answer_turn(
  query_id: str,
  question: str,
  db_id: str,
  *,
  session_id: str | None = None,
  user_id: str | None = None,
  metadata: dict[str, Any] | None = None,
) -> Iterator[Any]:
  """Root of one app turn. Its trace id derives from the query id (see score_feedback)."""
  with observation(
    "answer-question",
    input={"question": question, "db_id": db_id},
    trace_context={"trace_id": trace_id_for(query_id)},
  ) as root:
    with propagate_attributes(
      session_id=session_id or None,
      user_id=user_id or None,
      trace_name="answer-question",
      metadata=_attrs(db_id=db_id, query_id=query_id, **(metadata or {})),
    ):
      yield root


def end_turn(root, *, text: str, status: str, **details: Any) -> None:
  """Set the turn's output (the answer the user saw) and its status."""
  fields: dict[str, Any] = {
    "output": text,
    "metadata": _jsonable({"status": status, **{k: v for k, v in details.items() if v}}),
  }
  if status == "error":
    fields.update(level="ERROR", status_message=status)
  elif status in FLAGGED:
    fields.update(level="WARNING", status_message=status)
  root.update(**fields)


@contextmanager
def agent_run(state: dict, *, config: str, prompt_version: str) -> Iterator[Any]:
  """The LangGraph run: nested in answer-question in the app, the trace root in evals."""
  root = not _in_trace()
  question = {
    "question": state.get("question"),
    "db_id": state.get("db_id"),
    "evidence": state.get("evidence") or None,
  }
  with observation(
    "run-agent",
    as_type="agent",
    input={k: v for k, v in question.items() if v is not None},
    version=prompt_version,
  ) as obs:
    with propagate_attributes(
      trace_name="run-agent" if root else None,
      version=prompt_version,
      metadata=_attrs(
        db_id=state.get("db_id"),
        run_id=state.get("run_id"),
        config=config,
        prompt_version=prompt_version,
      ),
    ):
      yield obs


def agent_output(final: dict) -> dict:
  keys = ("outcome", "final_sql", "confidence", "clarifying_question", "retries")
  return _jsonable({k: final[k] for k in keys if final.get(k) is not None})


def score_feedback(query_id: str, value: int, comment: str = "") -> None:
  """User feedback (1 helpful, -1 wrong) as the score user-feedback on the turn's trace."""
  client().create_score(
    name="user-feedback",
    value=float(value),
    trace_id=trace_id_for(query_id),
    data_type="NUMERIC",
    comment=comment or None,
  )


# ---- graph nodes ---------------------------------------------------------------------------


def _node_input(state: dict) -> dict:
  values = {
    "question": state.get("question"),
    "attempts": len(state.get("attempts") or []),
    "outcome": state.get("outcome"),
    "confidence": state.get("confidence"),
  }
  return {k: v for k, v in values.items() if v is not None}


def _node_output(update: dict) -> dict:
  keys = ("outcome", "confidence", "final_sql", "clarifying_question", "retries")
  out: dict[str, Any] = {k: update[k] for k in keys if update.get(k) is not None}
  steps = update.get("trace") or []
  if steps:
    out["steps"] = [{"summary": s.summary, "data": s.data} for s in steps]
  return _jsonable(out)


def observed_node(fn: Callable[[dict], dict], node: str) -> Callable[[dict], dict]:
  """Wrap a graph node as an observation; its model and SQL calls nest inside it."""
  name, as_type = NODE_OBSERVATIONS.get(node, (node.replace("_", "-"), "span"))

  def wrapper(state: dict) -> dict:
    with observation(name, as_type=as_type, input=_node_input(state)) as obs:
      update = fn(state)
      obs.update(output=_node_output(update))
      return update

  wrapper.__name__ = getattr(fn, "__name__", node)
  return wrapper


# ---- model calls ---------------------------------------------------------------------------


def _model_parameters(inner: Any) -> dict[str, Any]:
  thinking = getattr(inner, "thinking", None)
  params = {
    "max_tokens": getattr(inner, "max_tokens", None),
    "thinking": thinking.get("type") if isinstance(thinking, dict) else None,
    "effort": getattr(inner, "effort", None),
  }
  return {k: v for k, v in params.items() if isinstance(v, str | int | float | bool)}


def usage_fields(reply: Any) -> dict[str, Any]:
  """model, usage_details and cost_details of one reply (input_tokens there is the total)."""
  read = getattr(reply, "cache_read_tokens", 0) or 0
  write = getattr(reply, "cache_write_tokens", 0) or 0
  usage = {
    "input": max(0, reply.input_tokens - read - write),
    "output": reply.output_tokens,
    "cache_read_input_tokens": read,
    "cache_creation_input_tokens": write,
  }
  fields: dict[str, Any] = {"usage_details": usage}
  model = getattr(reply, "model", "") or ""
  if model:
    fields["model"] = model
  price = price_for(model)
  if price is not None:  # explicit, so the cost matches the app's own (pricing.py)
    fields["cost_details"] = {
      "input": usage["input"] * price.input_per_m / 1e6,
      "output": usage["output"] * price.output_per_m / 1e6,
      "cache_read_input_tokens": read * price.cache_read_per_m / 1e6,
      "cache_creation_input_tokens": write * price.cache_write_per_m / 1e6,
    }
  return fields


class TracedClient:
  """A model client that records each call as a generation named after its role.

  Wrap the real client inside any response cache (CachedClient), so a cached reply is not
  counted as a model call. Everything else passes through to the inner client.
  """

  def __init__(self, inner: Any, name: str):
    self.inner = inner
    self.name = name

  def __getattr__(self, attr: str) -> Any:
    return getattr(self.inner, attr)

  def _generation(self, messages: list[dict]):
    return observation(
      self.name,
      as_type="generation",
      input=messages,
      model=getattr(self.inner, "model", None) or None,
      model_parameters=_model_parameters(self.inner),
      metadata={"client": type(self.inner).__name__},
    )

  def complete(self, system: str, user: str, prefix: str = ""):
    content: Any = user
    if prefix:  # as sent: the cached prefix first, then the question
      content = [
        {"type": "text", "text": prefix, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": user},
      ]
    messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]
    with self._generation(messages) as gen:
      reply = _record_errors(gen, self.inner.complete, system, user, prefix=prefix)
      blocks = []
      if getattr(reply, "thinking", ""):
        blocks.append({"type": "thinking", "thinking": reply.thinking})
      blocks.append({"type": "text", "text": reply.text})
      gen.update(
        output={"role": "assistant", "content": blocks},
        metadata={
          "client": type(self.inner).__name__,
          "stop_reason": getattr(reply, "stop_reason", None),
        },
        **usage_fields(reply),
      )
      return reply

  def converse(self, system: str, messages: list[dict], tools: list[dict], tool_choice=None):
    extra = {"tool_choice": tool_choice} if tool_choice else {}
    with self._generation([{"role": "system", "content": system}, *messages]) as gen:
      turn = _record_errors(gen, self.inner.converse, system, messages, tools, **extra)
      gen.update(
        output={"role": "assistant", "content": turn.assistant_content},
        metadata={
          "client": type(self.inner).__name__,
          "stop_reason": getattr(turn, "stop_reason", None),
          "tools": [t.get("name") for t in tools],
        },
        **usage_fields(turn),
      )
      return turn


# ---- SQL -----------------------------------------------------------------------------------


def _run_fields(sql: str, result: Any, sensitive: set[str]) -> dict[str, Any]:
  if result.rows is None:
    return {
      "output": {"error": result.error, "error_type": result.error_type},
      "level": "ERROR",
      "status_message": (result.error or "query failed")[:300],
      "metadata": {"latency_s": round(result.latency_s, 4)},
    }
  columns = list(result.columns or [])
  hidden = masked_columns(sql, columns, sensitive)
  preview = mask_rows(result.rows[:PREVIEW_ROWS], hidden)
  return {
    "output": {
      "columns": columns,
      "row_count": len(result.rows),
      "truncated": bool(getattr(result, "truncated", False)),
      "preview": [[_cell(v) for v in row] for row in preview],
      "masked_columns": [columns[i] for i in hidden],
    },
    "metadata": {"latency_s": round(result.latency_s, 4)},
  }


class TracedRunner:
  """The SQL runner, recording each query as a run-sql tool observation.

  Records the SQL, the columns, the row count, any error, and a 3-row preview in which the
  sensitive columns of every database are masked (the runner does not know the database).
  """

  def __init__(self, inner: Callable, sensitive: set[str] | None = None):
    self.inner = inner
    self.sensitive = sensitive if sensitive is not None else set().union(*load_sensitive().values())

  def __getattr__(self, attr: str) -> Any:
    return getattr(self.inner, attr)

  def __call__(self, sql: str):
    with observation("run-sql", as_type="tool", input={"sql": sql}) as obs:
      result = _record_errors(obs, self.inner, sql)
      obs.update(**_run_fields(sql, result, self.sensitive))
      return result
