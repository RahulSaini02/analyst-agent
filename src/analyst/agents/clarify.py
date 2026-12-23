"""The clarify node (T13.3): write one question for the user when confidence is low.

The model sees the same cached schema and layer prefix as the writer and critic, the question, the
best SQL so far and the critic's doubts. It replies with one short question, or NONE if no
question could help. A NONE or empty reply means the run abstains instead of asking.

The run then ends with outcome "clarify" and the question in state["clarifying_question"]. The
caller gets the user's answer and starts a new run with it as evidence.
"""

from __future__ import annotations

from collections.abc import Callable

from analyst.agents.sql_node import schema_and_layer
from analyst.agents.state import AgentState, TraceStep, Usage, best_attempt
from analyst.agents.tools import ToolContext
from analyst.llm.baseline import load_system_prompt

PROMPT_VERSION = "clarify_v1"


def build_clarify_prompt(ctx: ToolContext, state: AgentState) -> tuple[str, str]:
  schema, layer = schema_and_layer(ctx)
  prefix = f"<schema>{schema}</schema>\n\n<semantic_layer>{layer}</semantic_layer>"
  parts = [f"<question>{state['question']}</question>"]
  best = best_attempt(state)
  if best is not None:
    parts.append(f"<sql>\n{best.sql}\n</sql>")
    review = []
    if best.verdict is not None:
      review.append(f"confidence: {best.verdict.confidence}")
      review += [f"- {issue}" for issue in best.verdict.issues]
      if best.verdict.feedback:
        review.append(f"feedback: {best.verdict.feedback}")
    if best.dry_run_error or best.error:
      review.append(f"problem: {best.dry_run_error or best.error}")
    parts.append("<review>\n" + "\n".join(review or ["no details"]) + "\n</review>")
  plan = state.get("plan")
  if plan is not None and plan.approach:
    parts.append(f"<plan>{plan.approach}</plan>")
  return prefix, "\n\n".join(parts)


def clean_question(text: str) -> str | None:
  question = " ".join(text.strip().split())
  if not question or question.upper().strip(".") == "NONE":
    return None
  return question


def make_clarify_node(
  client, context_for: Callable[[str], ToolContext], *, prompt_version: str = PROMPT_VERSION
):
  system = load_system_prompt(prompt_version)

  def clarify_node(state: AgentState) -> dict:
    prefix, tail = build_clarify_prompt(context_for(state["db_id"]), state)
    completion = client.complete(system, tail, prefix=prefix)
    question = clean_question(completion.text)
    step = TraceStep(
      index=len(state.get("trace", [])),
      node="finish",
      summary=f"asks: {question}" if question else "no question could help: abstains",
      usage=Usage(
        model=completion.model,
        input_tokens=completion.input_tokens,
        output_tokens=completion.output_tokens,
        cache_read_tokens=getattr(completion, "cache_read_tokens", 0),
        cache_write_tokens=getattr(completion, "cache_write_tokens", 0),
      ),
      latency_s=completion.latency_s,
      data={"clarify": True, "question": question, "prompt_version": prompt_version},
    )
    if question is None:
      return {"outcome": "abstained", "trace": [step]}
    return {"outcome": "clarify", "clarifying_question": question, "trace": [step]}

  return clarify_node
