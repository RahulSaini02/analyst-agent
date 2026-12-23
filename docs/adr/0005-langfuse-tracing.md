# ADR 0005: Langfuse SDK tracing at the model client and SQL runner

Date: 2026-12-23. Status: accepted.

## Context

T16 first sent raw OpenTelemetry spans to Langfuse's OTLP endpoint: one span per graph node,
with the tokens of all its model calls summed onto it. Langfuse's best practices
(https://langfuse.com/docs/observability/best-practices, read 2026-12-23) ask for one generation
per model call with its thinking, typed observations (tool, guardrail, agent), the user's
question and the answer as the trace input and output, and sessions for chats. The Langfuse SDK
(5.x) also exports only its own spans and known LLM spans by default, so the raw spans would
need a custom filter.

## Decision

Use the Langfuse Python SDK (langfuse 5.3.0), instrumenting at the seams the code already has
(`observability/tracing.py`):

- `TracedClient` wraps each model client, named by role (write-sql, narrate-answer, ...), so every
  call is a generation with the exact prompt, thinking, parameters, tokens by type and cost.
- `TracedRunner` wraps the SQL runner: each query is a `run-sql` tool with a masked 3-row preview.
- Graph nodes, the agent run and the app turn are observations; the turn carries session_id and
  user_id, and its trace id derives from the query id so feedback can become a score.
- `ThreadingInstrumentor` carries the context into the candidates thread pool (Langfuse docs).

Not chosen:

- **Langfuse's LangChain/LangGraph CallbackHandler.** Our model calls go through the Anthropic SDK,
  not LangChain models, so it would record only node runs, with whole graph states (including
  unmasked rows) as inputs and outputs, and no generations.
- **`opentelemetry-instrumentation-anthropic`** (the integration Langfuse recommends for the
  Anthropic SDK). It names every call alike, which loses the role, and the cost would rest on
  Langfuse's price table knowing the model; the thin model interface (design rule) already gives
  one place to record everything, and replays from the response cache stay out of the traces.

## Consequences

- Traces read as the app works: one per question, steps typed and nested, generations comparable
  across prompt versions (version and prompt_version on the run).
- Tracing is a no-op without keys, so tests and CI need nothing; tests export to memory.
- Self-hosted Langfuse v4 needs more Docker memory than the 2 GB default of some runtimes
  (ClickHouse restarts below that).
