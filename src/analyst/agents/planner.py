"""The planner node (T11.2): look things up with tools, then submit a Plan.

The planner is a small tool-use loop inside one graph node. The model calls the read-only tools
(tables, schema, layer notes, stored values) and finishes by calling submit_plan, whose
arguments become the Plan. The loop is capped. If the model does not finish in time, or ends
without submitting, one last call forces submit_plan. If that also fails the node returns a
best-effort plan with no tables and records the error in the trace, so the run goes on.

The model client is passed in, so tests run with a scripted fake and no network.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from analyst.agents.state import (
  PREVIEW_CHARS,
  AgentState,
  Plan,
  ToolCall,
  TraceStep,
  Usage,
)
from analyst.agents.tools import TOOL_SPECS, ToolContext, list_tables, run_tool, submit_plan_spec
from analyst.llm.baseline import load_system_prompt

MAX_ROUNDS = 6  # tool rounds before submit_plan is forced
PROMPT_VERSION = "planner_v1"


@dataclass
class PlannerResult:
  plan: Plan
  tool_calls: list[ToolCall] = field(default_factory=list)
  usage: Usage = field(default_factory=Usage)
  latency_s: float = 0.0
  rounds: int = 0
  forced: bool = False
  error: str | None = None


def _plan_from_args(args: Any, ctx: ToolContext, allow_clarify: bool) -> tuple[Plan | None, str]:
  """Turn submit_plan arguments into a Plan, or return (None, what is wrong)."""
  if not isinstance(args, dict):
    return None, "submit_plan needs an object with route and approach."
  route = args.get("route")
  allowed = ["answer", "clarify", "refuse"] if allow_clarify else ["answer", "refuse"]
  if route not in allowed:
    return None, f"route must be one of {allowed}."
  approach = args.get("approach")
  approach = approach.strip() if isinstance(approach, str) else ""

  tables: list[str] = []
  for name in args.get("tables") or []:
    key = str(name).strip().strip('"').lower()
    if key not in ctx.tables:
      return None, f"Unknown table {name!r}. Tables in this database: {', '.join(ctx.tables)}."
    if key not in tables:
      tables.append(key)

  question = args.get("clarifying_question")
  reason = args.get("refusal_reason")
  question = question.strip() if isinstance(question, str) and question.strip() else None
  reason = reason.strip() if isinstance(reason, str) and reason.strip() else None
  if route == "answer" and not tables:
    return None, "An answer plan needs at least one table."
  if route == "clarify" and not question:
    return None, "A clarify plan needs a clarifying_question."
  if route == "refuse" and not reason:
    return None, "A refuse plan needs a refusal_reason."
  return (
    Plan(
      route=route,
      tables=tables,
      approach=approach,
      clarifying_question=question if route == "clarify" else None,
      refusal_reason=reason if route == "refuse" else None,
    ),
    "",
  )


def _tool_result(tool_use_id: str, text: str, is_error: bool) -> dict:
  block = {"type": "tool_result", "tool_use_id": tool_use_id, "content": text}
  if is_error:
    block["is_error"] = True
  return block


def plan_question(
  client,
  ctx: ToolContext,
  question: str,
  evidence: str = "",
  *,
  system: str,
  allow_clarify: bool = False,
  max_rounds: int = MAX_ROUNDS,
) -> PlannerResult:
  """Run the planner loop for one question."""
  tools = [*TOOL_SPECS, submit_plan_spec(allow_clarify)]
  tail = f"<question>{question}</question>"
  if evidence.strip():
    tail += f"\n<evidence>{evidence.strip()}</evidence>"
  messages: list[dict] = [
    {
      "role": "user",
      "content": [
        {
          # Same for every question of this database, so it is cached across questions.
          "type": "text",
          "text": f"<database>{ctx.db_id}</database>\n<tables>\n{list_tables(ctx)}\n</tables>",
          "cache_control": {"type": "ephemeral"},
        },
        {"type": "text", "text": tail},
      ],
    }
  ]

  result = PlannerResult(plan=Plan(approach="The planner did not produce a plan."))
  totals = {"input": 0, "output": 0, "read": 0, "write": 0}
  model = ""

  def account(turn) -> None:
    nonlocal model
    totals["input"] += turn.input_tokens
    totals["output"] += turn.output_tokens
    totals["read"] += turn.cache_read_tokens
    totals["write"] += turn.cache_write_tokens
    result.latency_s += turn.latency_s
    model = turn.model or model

  def finish(plan: Plan | None, error: str | None = None) -> PlannerResult:
    if plan is not None:
      result.plan = plan
    result.error = error
    result.usage = Usage(
      model=model,
      input_tokens=totals["input"],
      output_tokens=totals["output"],
      cache_read_tokens=totals["read"],
      cache_write_tokens=totals["write"],
    )
    return result

  for _ in range(max_rounds):
    turn = client.converse(system, messages, tools)
    account(turn)
    result.rounds += 1
    messages.append({"role": "assistant", "content": turn.assistant_content})

    if not turn.tool_uses:  # the model replied in text only: ask it to finish properly
      messages.append(
        {"role": "user", "content": [{"type": "text", "text": "Call submit_plan now."}]}
      )
      continue

    replies = []
    submitted: Plan | None = None
    for use in turn.tool_uses:
      if use.name == "submit_plan":
        plan, problem = _plan_from_args(use.input, ctx, allow_clarify)
        if plan is not None and submitted is None:
          submitted = plan
          replies.append(_tool_result(use.id, "Plan accepted.", False))
        else:
          replies.append(_tool_result(use.id, problem or "Plan already submitted.", True))
        continue
      started = time.perf_counter()
      text, is_error = run_tool(ctx, use.name, use.input)
      result.tool_calls.append(
        ToolCall(
          name=use.name,
          arguments=use.input,
          result_preview=text[:PREVIEW_CHARS],
          error=text[:PREVIEW_CHARS] if is_error else None,
          latency_s=time.perf_counter() - started,
        )
      )
      replies.append(_tool_result(use.id, text, is_error))
    if submitted is not None:
      return finish(submitted)
    messages.append({"role": "user", "content": replies})

  # Out of rounds, or the model never submitted: one last call that must submit.
  messages.append(
    {
      "role": "user",
      "content": [{"type": "text", "text": "Submit your plan now with submit_plan."}],
    }
  )
  turn = client.converse(
    system, messages, tools, tool_choice={"type": "tool", "name": "submit_plan"}
  )
  account(turn)
  result.rounds += 1
  result.forced = True
  for use in turn.tool_uses:
    if use.name == "submit_plan":
      plan, problem = _plan_from_args(use.input, ctx, allow_clarify)
      if plan is not None:
        return finish(plan)
      return finish(None, f"forced plan was invalid: {problem}")
  return finish(None, "the model did not call submit_plan, even when forced")


def make_planner_node(
  client,
  context_for: Callable[[str], ToolContext],
  *,
  allow_clarify: bool = False,
  max_rounds: int = MAX_ROUNDS,
  prompt_version: str = PROMPT_VERSION,
  keep_approach: bool = True,
):
  """Build the graph node. allow_clarify stays off until T13, when a question can be answered."""
  system = load_system_prompt(prompt_version)

  def plan_node(state: AgentState) -> dict:
    ctx = context_for(state["db_id"])
    result = plan_question(
      client,
      ctx,
      state["question"],
      state.get("evidence", ""),
      system=system,
      allow_clarify=allow_clarify,
      max_rounds=max_rounds,
    )
    plan = result.plan
    if not keep_approach:  # keep only the table choice: the writer gets the focus, not the advice
      plan = plan.model_copy(update={"approach": ""})
    step = TraceStep(
      index=len(state.get("trace", [])),
      node="plan",
      summary=f"{plan.route}: {', '.join(plan.tables) or 'no tables'} "
      f"({len(result.tool_calls)} tool calls)",
      usage=result.usage,
      tool_calls=result.tool_calls,
      latency_s=result.latency_s,
      error=result.error,
      data={
        "route": plan.route,
        "tables": plan.tables,
        "approach": plan.approach,
        "rounds": result.rounds,
        "forced": result.forced,
        "prompt_version": prompt_version,
        "keep_approach": keep_approach,
        "allow_clarify": allow_clarify,
      },
    )
    update: dict = {"plan": plan, "trace": [step]}
    if plan.route == "refuse":
      update["outcome"] = "abstained"
    elif plan.route == "clarify":
      update["outcome"] = "clarify"
    return update

  return plan_node
