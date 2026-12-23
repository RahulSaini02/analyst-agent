"""The SQL writer node (T11.3): plan and feedback in, one SQL attempt out.

The schema and the whole semantic layer of the database go in a cached prefix, the same for every
question of that database. The experiments showed that sending the whole layer costs almost
nothing once it is cached, and that sending only some tables costs more and is no more accurate.
What changes per question goes after the prefix: the planner's focus, the hint if there is one,
the earlier attempts and what was wrong with them, and the question last.

The focus is the planner's tables plus their foreign-key neighbours. The planner finds the right
tables about 93% of the time and the neighbours lift that to about 99%, so the prompt calls the
focus a hint and not a limit.

The node only writes SQL. Checking it (EXPLAIN, running, the critic) belongs to later nodes.
"""

from __future__ import annotations

from collections.abc import Callable

from analyst.agents.state import (
  AgentState,
  Attempt,
  Plan,
  TraceStep,
  Usage,
  next_attempt_number,
)
from analyst.agents.tools import ToolContext
from analyst.llm.baseline import extract_sql, load_system_prompt
from analyst.semantic.render import render_table
from analyst.semantic.retrieve import fk_neighbours

PROMPT_VERSION = "sql_writer_v1"


def focus_tables(ctx: ToolContext, plan: Plan | None) -> list[str]:
  """The planner's tables first, then their foreign-key neighbours, without repeats."""
  if plan is None or not plan.tables:
    return []
  chosen = [t for t in plan.tables if t in ctx.tables]
  neighbours = fk_neighbours(chosen, list(ctx.tables.values())) & set(ctx.tables)
  return chosen + sorted(neighbours - set(chosen))


def schema_and_layer(ctx: ToolContext) -> tuple[str, str]:
  """The whole schema and the whole layer of a database as prompt text (the cached prefix)."""
  return (
    "\n\n".join(ctx.schema.values()),
    "\n\n".join(render_table(t) for t in ctx.tables.values()),
  )


def problem_text(attempt: Attempt, extra: str = "") -> str:
  """What was wrong with an attempt, in one short block of text."""
  parts = []
  if attempt.dry_run_error:
    parts.append(f"EXPLAIN failed: {attempt.dry_run_error}")
  if attempt.error:
    parts.append(f"The query failed: {attempt.error}")
  if attempt.verdict is not None and not attempt.verdict.accept:
    detail = "; ".join(attempt.verdict.issues) or "rejected"
    parts.append(f"The checker rejected the result: {detail}. {attempt.verdict.feedback}".strip())
  if extra and extra not in parts:
    parts.append(extra)
  return "\n".join(parts) or "No problem was recorded."


def build_prompt(
  ctx: ToolContext, state: AgentState, schema: str, layer: str
) -> tuple[str, str, list[str]]:
  """Return (cached prefix, per-question tail, focus tables)."""
  prefix = f"<schema>{schema}</schema>\n\n<semantic_layer>{layer}</semantic_layer>"

  focus = focus_tables(ctx, state.get("plan"))
  tail: list[str] = []
  plan = state.get("plan")
  if plan is not None and (focus or plan.approach):
    lines = []
    if focus:
      lines.append(f"Focus tables: {', '.join(focus)}")
    if plan.approach:
      lines.append(f"Approach: {plan.approach}")
    tail.append("<plan>\n" + "\n".join(lines) + "\n</plan>")

  attempts = state.get("attempts", [])
  if attempts:
    blocks = []
    for position, attempt in enumerate(attempts):
      extra = state.get("feedback", "") if position == len(attempts) - 1 else ""
      blocks.append(
        f'<attempt number="{attempt.number}">\n{attempt.sql}\nProblem: '
        f"{problem_text(attempt, extra)}\n</attempt>"
      )
    tail.append("<previous_attempts>\n" + "\n".join(blocks) + "\n</previous_attempts>")

  evidence = state.get("evidence", "").strip()
  if evidence:
    tail.append(f"<evidence>{evidence}</evidence>")
  tail.append(f"<question>{state['question']}</question>")
  return prefix, "\n\n".join(tail), focus


def make_sql_node(
  client,
  context_for: Callable[[str], ToolContext],
  *,
  prompt_version: str = PROMPT_VERSION,
):
  """Build the graph node. Uses client.complete(system, user, prefix=...)."""
  system = load_system_prompt(prompt_version)
  prompts: dict[str, tuple[str, str]] = {}  # db_id -> (schema text, layer text), built once

  def sql_node(state: AgentState) -> dict:
    ctx = context_for(state["db_id"])
    if state["db_id"] not in prompts:
      prompts[state["db_id"]] = schema_and_layer(ctx)
    schema, layer = prompts[state["db_id"]]
    prefix, tail, focus = build_prompt(ctx, state, schema, layer)

    completion = client.complete(system, tail, prefix=prefix)
    sql = extract_sql(completion.text)
    number = next_attempt_number(state)
    step = TraceStep(
      index=len(state.get("trace", [])),
      node="write_sql",
      summary=f"attempt {number}: {' '.join(sql.split())[:100] or '(empty reply)'}",
      usage=Usage(
        model=completion.model,
        input_tokens=completion.input_tokens,
        output_tokens=completion.output_tokens,
        cache_read_tokens=getattr(completion, "cache_read_tokens", 0),
        cache_write_tokens=getattr(completion, "cache_write_tokens", 0),
      ),
      latency_s=completion.latency_s,
      data={
        "attempt": number,
        "sql": sql,
        "focus": focus,
        "retry": number > 1,
        "prompt_version": prompt_version,
        "stop_reason": getattr(completion, "stop_reason", None),
      },
    )
    return {
      "attempts": [Attempt(number=number, sql=sql)],
      "retries": number - 1,  # how many times the writer has been sent back
      "feedback": "",  # consumed: the next checker sets it again if needed
      "trace": [step],
    }

  return sql_node
