"""The EXPLAIN dry-run node (T11.4): reject bad SQL before it runs.

Two checks, in order, on the newest attempt:
1. the SELECT-only guard (one statement, a plain read query), with no database call;
2. EXPLAIN, which makes Postgres parse and plan the query without running it. It catches unknown
   tables and columns, type errors, bad function calls and ambiguous names.

Plain EXPLAIN is used, never EXPLAIN ANALYZE: ANALYZE would run the query. A failure is saved on
the attempt, and route_after_dry_run sends the run back to the SQL writer while retries remain.
The database error text becomes the feedback the writer sees.

The SQL runner is passed in, so tests run with a fake and no database.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Literal

from analyst.agents.state import AgentState, TraceStep, retries_left
from analyst.connectors.sql_runner import RunResult
from analyst.guardrails.sql_policy import check_select_only

ERROR_CHARS = 600  # longest database error kept as feedback for the writer
_COST = re.compile(r"cost=[\d.]+\.\.([\d.]+) rows=(\d+)")


def _plan_numbers(rows: list[tuple] | None) -> tuple[float | None, int | None]:
  """Total cost and row estimate from the first line of an EXPLAIN result."""
  if not rows:
    return None, None
  match = _COST.search(str(rows[0][0]))
  if not match:
    return None, None
  return float(match.group(1)), int(match.group(2))


def make_dry_run_node(
  run: Callable[[str], RunResult],
  *,
  max_cost: float | None = None,
):
  """Build the graph node. max_cost, when set, rejects queries the planner expects to be too big."""

  def dry_run_node(state: AgentState) -> dict:
    attempt = state["attempts"][-1]
    kind, error, cost, rows = "ok", None, None, None
    latency = 0.0

    error = check_select_only(attempt.sql)
    if error is not None:
      kind = "not_select"
    else:
      result = run(f"EXPLAIN {attempt.sql.strip().rstrip(';')}")
      latency = result.latency_s
      if result.rows is None:
        kind, error = "explain_error", (result.error or "EXPLAIN failed")[:ERROR_CHARS]
      else:
        cost, rows = _plan_numbers(result.rows)
        if max_cost is not None and cost is not None and cost > max_cost:
          kind = "too_expensive"
          error = (
            f"The planner estimates a cost of {cost:,.0f}, above the limit of {max_cost:,.0f}. "
            "Make the query cheaper: filter early, join on keys, avoid cross joins."
          )

    ok = error is None
    updated = attempt.model_copy(
      update={
        "dry_run_ok": ok,
        "dry_run_error": error,
        "estimated_cost": cost,
        "estimated_rows": rows,
      }
    )
    step = TraceStep(
      index=len(state.get("trace", [])),
      node="dry_run",
      summary=(
        f"attempt {attempt.number}: ok (cost {cost:,.0f}, about {rows:,} rows)"
        if ok and cost is not None
        else f"attempt {attempt.number}: ok"
        if ok
        else f"attempt {attempt.number}: {kind}"
      ),
      latency_s=latency,
      error=error,
      data={"attempt": attempt.number, "ok": ok, "kind": kind, "cost": cost, "rows": rows},
    )
    return {"attempts": [updated], "trace": [step]}

  return dry_run_node


def route_after_dry_run(state: AgentState) -> Literal["execute", "write_sql", "finish"]:
  """Run the query if it planned, else retry while retries remain, else finish."""
  if state["attempts"][-1].dry_run_ok:
    return "execute"
  return "write_sql" if retries_left(state) > 0 else "finish"
