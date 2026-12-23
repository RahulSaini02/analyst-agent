"""The critic node (T12.3, T12.4): does the result answer the question?

Two judges, in order:
1. the rule checks (checks.py). A hard rejection, such as an empty result, sends the writer back
   at once with no model call.
2. an LLM critic with its own prompt (critic_v1). It sees the schema and layer in the same cached
   prefix the writer uses, the question, the SQL, a summary of the result and the rule warnings,
   and replies with accept or reject, a confidence from 0 to 1, the issues and feedback.

The verdict is saved on the attempt. route_after_critic (graph.py) sends a rejection back to the
SQL writer with the feedback while retries remain. Garbled critic output never blocks a run: it is
treated as an accept with no confidence, and the trace step records the parse error.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from analyst.agents.checks import Issue, run_checks
from analyst.agents.sql_node import schema_and_layer
from analyst.agents.state import AgentState, Attempt, CriticVerdict, TraceStep, Usage
from analyst.agents.tools import ToolContext
from analyst.llm.baseline import load_system_prompt

PROMPT_VERSION = "critic_v1"
SAMPLE_ROWS_SHOWN = 10


def describe_result(attempt: Attempt) -> str:
  result = attempt.result
  if result is None:
    return "No result."
  lines = [
    f"row_count: {result.row_count}",
    f"columns: {', '.join(result.columns) if result.columns else '(names unavailable)'}",
    f"null_counts per column: {result.null_counts}",
    f"duplicate_rows: {result.duplicate_rows}",
    "first rows:",
  ]
  lines += [json.dumps(row, default=str) for row in result.sample_rows[:SAMPLE_ROWS_SHOWN]]
  if result.row_count > SAMPLE_ROWS_SHOWN:
    lines.append(f"... ({result.row_count - SAMPLE_ROWS_SHOWN} more rows)")
  return "\n".join(lines)


def build_critic_prompt(
  ctx: ToolContext, state: AgentState, attempt: Attempt, warnings: list[Issue]
) -> tuple[str, str]:
  schema, layer = schema_and_layer(ctx)
  prefix = f"<schema>{schema}</schema>\n\n<semantic_layer>{layer}</semantic_layer>"
  parts = [f"<question>{state['question']}</question>"]
  evidence = state.get("evidence", "").strip()
  if evidence:
    parts.append(f"<evidence>{evidence}</evidence>")
  plan = state.get("plan")
  if plan is not None and plan.approach:
    parts.append(f"<plan>{plan.approach}</plan>")
  parts.append(f"<sql>\n{attempt.sql}\n</sql>")
  parts.append(f"<result>\n{describe_result(attempt)}\n</result>")
  if warnings:
    parts.append(
      "<automatic_checks>\n"
      + "\n".join(f"- {w.message}" for w in warnings)
      + "\n</automatic_checks>"
    )
  return prefix, "\n\n".join(parts)


def parse_verdict(text: str) -> tuple[CriticVerdict | None, str | None]:
  """Read the critic's JSON reply. Returns (verdict, None) or (None, why it failed)."""
  start, end = text.find("{"), text.rfind("}")
  if start < 0 or end <= start:
    return None, "no JSON object in the critic reply"
  try:
    data = json.loads(text[start : end + 1])
  except json.JSONDecodeError as error:
    return None, f"critic JSON did not parse: {error.msg}"
  if not isinstance(data, dict) or not isinstance(data.get("accept"), bool):
    return None, "critic JSON has no boolean 'accept'"
  confidence = data.get("confidence")
  confidence = (
    min(1.0, max(0.0, float(confidence)))
    if isinstance(confidence, (int, float)) and not isinstance(confidence, bool)
    else None
  )
  issues = [str(i) for i in data.get("issues") or [] if str(i).strip()]
  feedback = str(data.get("feedback") or "").strip()
  if not data["accept"] and not feedback:
    feedback = "; ".join(issues) or "The reviewer rejected this result."
  return (
    CriticVerdict(
      accept=data["accept"],
      source="llm",
      issues=issues,
      feedback="" if data["accept"] else feedback,
      confidence=confidence,
    ),
    None,
  )


def make_critic_node(
  client, context_for: Callable[[str], ToolContext], *, prompt_version: str = PROMPT_VERSION
):
  system = load_system_prompt(prompt_version)

  def critic_node(state: AgentState) -> dict:
    attempt = state["attempts"][-1]
    issues = run_checks(state["question"], attempt)
    rejects = [i for i in issues if i.severity == "reject"]
    warnings = [i for i in issues if i.severity == "warn"]
    usage, latency, error = None, 0.0, None

    if rejects:
      verdict = CriticVerdict(
        accept=False,
        source="rules",
        issues=[i.code for i in rejects],
        feedback=" ".join(i.message for i in rejects),
        confidence=0.0,
      )
    else:
      prefix, tail = build_critic_prompt(context_for(state["db_id"]), state, attempt, warnings)
      completion = client.complete(system, tail, prefix=prefix)
      latency = completion.latency_s
      usage = Usage(
        model=completion.model,
        input_tokens=completion.input_tokens,
        output_tokens=completion.output_tokens,
        cache_read_tokens=getattr(completion, "cache_read_tokens", 0),
        cache_write_tokens=getattr(completion, "cache_write_tokens", 0),
      )
      verdict, error = parse_verdict(completion.text)
      if verdict is None:  # never block a run on a garbled reply
        verdict = CriticVerdict(accept=True, source="llm", issues=[error or "unparsed"])

    updated = attempt.model_copy(update={"verdict": verdict})
    chance = f", confidence {verdict.confidence:.2f}" if verdict.confidence is not None else ""
    step = TraceStep(
      index=len(state.get("trace", [])),
      node="critic",
      summary=f"attempt {attempt.number}: {'accept' if verdict.accept else 'reject'} "
      f"({verdict.source}{chance})",
      usage=usage,
      latency_s=latency,
      error=error,
      data={
        "attempt": attempt.number,
        "source": verdict.source,
        "accept": verdict.accept,
        "confidence": verdict.confidence,
        "issues": verdict.issues,
        "feedback": verdict.feedback,
        "rule_warnings": [w.code for w in warnings],
        "prompt_version": prompt_version,
      },
    )
    # The feedback lives on the verdict: the SQL writer reads it from the attempt's problem text.
    return {"attempts": [updated], "trace": [step]}

  return critic_node
